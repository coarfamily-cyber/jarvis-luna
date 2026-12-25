"""제품 시장 리서치·경쟁력 검토 — 선별 후보가 쿠팡·토스쇼핑에서 팔릴지 본다.

입력: product_selection.select_products()가 뽑은 선별 후보
  (이름, 예상 판매가, 공급가, 카테고리, 키워드, 수요 등급·점수, 마진).

확인하는 것 (마켓별):
  1. 자기 스토어 등록 여부 — 파이프라인 상태 파일(data/dropship_state.json)의
     등록 기록 기준. 키가 있고 마켓 상품 ID가 기록돼 있으면 WING/Direct
     API로도 확인한다. WING 상품 목록 조회 엔드포인트는 아직 공식 문서
     대조 전이라, 목록 조회로는 확인하지 않는다 (TODO).
  2. 경쟁 리스팅 존재 여부 — 공개 검색 기반 best-effort. 공식 API에는
     경쟁사 검색이 없다. 검색이 막히거나 파싱이 실패하면 데이터를
     지어내지 않고 "unknown + 사유"로 표시한다.
  3. 경쟁력 — 경쟁 리스팅 수, 경쟁 최저가·중앙값 대비 우리 판매가 위치,
     리뷰 수·평점 신호(가져올 수 있을 때만), 수수료·공급가 반영 마진,
     중복 등록 위험, 제한 카테고리·브랜드 플래그, 수요 등급(선별 점수 재사용).
     우리 판매가가 경쟁 최저가보다 높으면, 경쟁가로 맞춰 팔 때의
     마진을 check_margin_gate()로 다시 본다 (실효가 게이트).
     그 가격에서 마진 바닥을 못 넘기면 팔수록 손해라 SKIP이다.

판정 (마켓별): LIST(등록 추천) / SKIP(포화·가격 열위·중복) /
  REVIEW(불확실·직접 확인 필요). 판정 근거는 항목별로 기록한다.
  모르는 값은 "unknown"으로 표시하고 추정하지 않는다.

규칙:
- 기본값은 드라이런이다. 드라이런에서는 네트워크를 일절 호출하지 않는다.
  공개 검색은 --live-search를 줬을 때만, 자기 스토어 API 확인은
  --confirm(키 있음)일 때만 한다.
- 목업·추정 데이터를 실제 시장 데이터처럼 표시하지 않는다.
  테스트용 픽스처는 "MOCK" 표시를 하고 실제 데이터가 아님을 명시한다.

TODO(verify):
- 토스쇼핑 API 기본 주소·인증 방식은 검증 전이다.
- 토스쇼핑 공개 검색 URL(https://shopping.toss.im/search)은 검증 전이다.
  첫 실조회 전 파트너스 공식 문서·실제 페이지로 대조할 것.
- 쿠팡 WING 상품 목록 조회 엔드포인트는 미확인이다. 자기 스토어
  등록 여부는 상태 파일 + 개별 상품 조회로만 확인한다.
"""

from __future__ import annotations

import json
import math
import os
import re
import statistics
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

VERDICTS = ("LIST", "SKIP", "REVIEW")
MARKETS = ("coupang", "toss")

# 공개 검색 페이지 (best-effort 전용 — 공식 경쟁사 검색 API는 없다).
# 쿠팡 검색 URL은 공개 검색 페이지다. 토스쇼핑 검색 URL은 검증 전(TODO)이다.
SEARCH_URLS = {
    "coupang": "https://www.coupang.com/np/search?q={query}",
    "toss": "https://shopping.toss.im/search?keyword={query}",
}

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


class SearchUnavailableError(RuntimeError):
    """공개 검색을 쓸 수 없을 때. 값은 unknown으로 표시한다."""


# ---------------------------------------------------------------------------
# 경쟁 리스팅 파싱 (공개 검색 HTML — best-effort, 실패하면 unknown)
# ---------------------------------------------------------------------------

def _extract_prices(html: str) -> list[int]:
    """HTML에서 가격 후보를 뽑는다. JSON 형태의 salePrice/price를 먼저 본다."""
    found: list[int] = []
    for pattern in (
        r'"salePrice"\s*:\s*(\d+)',
        r'"discountedPrice"\s*:\s*(\d+)',
        r'"price"\s*:\s*(\d+)',
    ):
        for match in re.findall(pattern, html):
            try:
                value = int(match)
            except ValueError:
                continue
            if 100 <= value <= 10_000_000:
                found.append(value)
    if found:
        return found
    # JSON 패턴이 없으면 "12,900원" 같은 표시 가격을 본다 (정확도가 낮다).
    for match in re.findall(r"(\d{1,3}(?:,\d{3})+)\s*원", html):
        try:
            value = int(match.replace(",", ""))
        except ValueError:
            continue
        if 100 <= value <= 10_000_000:
            found.append(value)
    return found


def _extract_review_counts(html: str) -> list[int]:
    found: list[int] = []
    for pattern in (
        r'"reviewCount"\s*:\s*(\d+)',
        r'"ratingCount"\s*:\s*(\d+)',
    ):
        for match in re.findall(pattern, html):
            try:
                found.append(int(match))
            except ValueError:
                continue
    return found


def _extract_ratings(html: str) -> list[float]:
    found: list[float] = []
    for match in re.findall(r'"rating"\s*:\s*(\d+(?:\.\d+)?)', html):
        try:
            value = float(match)
        except ValueError:
            continue
        if 0.0 <= value <= 5.0:
            found.append(value)
    return found


def parse_search_html(html: str, max_results: int) -> dict:
    """검색 HTML을 경쟁 리스팅 요약으로 바꾼다.

    파싱에 성공한 항목만 센다. 하나도 못 뽑으면 status=unknown이다.
    count는 파싱된 가격 항목 수(추정치)이며, 정확한 전체 리스팅 수가 아니다.
    """
    prices = _extract_prices(html)[:max_results]
    if not prices:
        return {
            "status": "unknown",
            "reason": "검색 페이지에서 가격 정보를 파싱하지 못했다 "
                      "(페이지 구조 변경·차단·빈 결과 가능)",
            "count": None,
            "price_min": None,
            "price_median": None,
            "price_max": None,
            "top_review_count": None,
            "avg_rating": None,
        }
    reviews = _extract_review_counts(html)
    ratings = _extract_ratings(html)
    return {
        "status": "ok",
        "reason": "",
        "count": len(prices),
        "price_min": min(prices),
        "price_median": int(statistics.median(prices)),
        "price_max": max(prices),
        "top_review_count": max(reviews) if reviews else None,
        "avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
    }


# ---------------------------------------------------------------------------
# 공개 검색 백엔드
# ---------------------------------------------------------------------------

class PublicSearchBackend:
    """공개 검색 백엔드 인터페이스. 실패하면 SearchUnavailableError."""

    market: str = ""

    def search(self, query: str, max_results: int = 20,
               timeout_sec: int = 15) -> dict:
        raise NotImplementedError


class HttpPublicSearchBackend(PublicSearchBackend):
    """실제 공개 검색 페이지를 가져온다. 차단·실패 시 unknown 사유를 낸다."""

    def __init__(self, market: str):
        if market not in SEARCH_URLS:
            raise ValueError(f"지원하지 않는 마켓: {market}")
        self.market = market

    def search(self, query: str, max_results: int = 20,
               timeout_sec: int = 15) -> dict:
        url = SEARCH_URLS[self.market].format(
            query=urllib.parse.quote(query))
        request = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "ko-KR,ko;q=0.9",
            "Accept": "text/html,application/xhtml+xml",
        })
        try:
            with urllib.request.urlopen(request, timeout=timeout_sec) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raise SearchUnavailableError(
                f"{self.market} 공개 검색 HTTP {e.code} "
                "(차단·속도 제한 가능 — 직접 검색해 확인할 것)") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise SearchUnavailableError(
                f"{self.market} 공개 검색 연결 실패: {e}") from e
        try:
            html = raw.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001 — 디코딩 실패도 unknown이다
            raise SearchUnavailableError(
                f"{self.market} 공개 검색 응답 디코딩 실패: {e}") from e
        return parse_search_html(html, max_results)


class MockSearchBackend(PublicSearchBackend):
    """테스트용 목업 검색. fixture dict: 검색어 -> 리스팅 목록.

    fixture에 없는 검색어는 unknown이다. 빈 목록은 "경쟁 리스팅 0건"이다.
    픽스처 데이터는 실제 시장 데이터가 아니다 (MOCK 표시).
    """

    def __init__(self, market: str, fixture: dict[str, list[dict]]):
        self.market = market
        self.fixture = fixture or {}

    def search(self, query: str, max_results: int = 20,
               timeout_sec: int = 15) -> dict:
        if query not in self.fixture:
            return {
                "status": "unknown",
                "reason": "목업 픽스처에 없는 검색어 (실제 검색 아님)",
                "count": None,
                "price_min": None,
                "price_median": None,
                "price_max": None,
                "top_review_count": None,
                "avg_rating": None,
            }
        listings = self.fixture[query][:max_results]
        if not listings:
            return {
                "status": "ok",
                "reason": "",
                "count": 0,
                "price_min": None,
                "price_median": None,
                "price_max": None,
                "top_review_count": None,
                "avg_rating": None,
            }
        prices = [int(item["price"]) for item in listings
                  if item.get("price") is not None]
        reviews = [int(item["review_count"]) for item in listings
                   if item.get("review_count") is not None]
        ratings = [float(item["rating"]) for item in listings
                   if item.get("rating") is not None]
        return {
            "status": "ok",
            "reason": "",
            "count": len(listings),
            "price_min": min(prices) if prices else None,
            "price_median": int(statistics.median(prices)) if prices else None,
            "price_max": max(prices) if prices else None,
            "top_review_count": max(reviews) if reviews else None,
            "avg_rating": (round(sum(ratings) / len(ratings), 2)
                           if ratings else None),
        }


# ---------------------------------------------------------------------------
# 자기 스토어 등록 여부
# ---------------------------------------------------------------------------

def check_own_registration(item: dict, market: str,
                           state_listed: list[dict] | None = None,
                           client=None) -> dict:
    """자기 스토어에 이미 등록됐는지 확인한다.

    1. 파이프라인 상태 파일의 등록 기록(state["listed"])을 먼저 본다.
    2. 마켓 상품 ID가 기록돼 있고 키가 있는 클라이언트가 있으면
       개별 상품 조회(get_product)로 확인한다.
    3. 둘 다 없으면 unknown이다. WING 상품 목록 조회 엔드포인트는
       아직 공식 문서 대조 전이라 목록 조회로는 확인하지 않는다.
    """
    pd_no = str(item.get("pd_no", ""))
    for entry in state_listed or []:
        if not isinstance(entry, dict):
            continue
        if (str(entry.get("pd_no", "")) == pd_no
                and str(entry.get("marketplace", "")) == market):
            return {"status": "registered",
                    "reason": "파이프라인 상태 파일에 등록 기록이 있다"}
    product_ids = item.get("marketplace_product_ids") or {}
    seller_id = ""
    if isinstance(product_ids, dict):
        seller_id = str(product_ids.get(market, ""))
    if not seller_id:
        seller_id = str(item.get(f"seller_product_id_{market}", ""))
    if client is not None and seller_id:
        try:
            client.get_product(seller_id)
            return {"status": "registered",
                    "reason": f"{market} API 개별 상품 조회로 확인됨"}
        except Exception as e:  # noqa: BLE001 — 404면 미등록, 그 외는 unknown
            message = str(e)
            if "404" in message or "not found" in message.lower():
                return {"status": "not_registered",
                        "reason": f"{market} API 조회 결과 없음(404)"}
            return {"status": "unknown",
                    "reason": f"{market} API 상품 조회 실패: {message[:200]}"}
    return {"status": "unknown",
            "reason": "등록 기록 없음 + 상품 목록 조회 미확인 — "
                      "실등록 전 해당 마켓에서 직접 검색해 확인할 것"}


# ---------------------------------------------------------------------------
# 리서치 기준 (rules["research"]에서 읽는다)
# ---------------------------------------------------------------------------

def research_defaults(rules: dict) -> dict:
    cfg = rules.get("research", {}) if isinstance(rules, dict) else {}
    return {
        "max_competitors": int(cfg.get("max_competitors", 20)),
        "min_competitor_reviews": int(cfg.get("min_competitor_reviews", 100)),
        "price_disadvantage_pct": float(cfg.get("price_disadvantage_pct", 10.0)),
        "price_advantage_pct": float(cfg.get("price_advantage_pct", 0.0)),
        # C6-2 안전 기본값: 경쟁 데이터가 unknown이면 LIST로 확정하지
        # 않는다(REVIEW). 규칙에서 명시적으로 false로 바꿀 때만 예외다.
        "require_competitor_data": bool(cfg.get("require_competitor_data", True)),
        "max_search_results": int(cfg.get("max_search_results", 20)),
        "search_timeout_sec": int(cfg.get("search_timeout_sec", 15)),
        "block_search_in_dry_run": bool(cfg.get("block_search_in_dry_run", True)),
    }


def _restricted_hit(item: dict, rules: dict) -> str:
    """제한 키워드·카테고리 재검사. 걸리면 사유를, 아니면 빈 문자열을 반환."""
    exclude = rules.get("exclude", {}) if isinstance(rules, dict) else {}
    name = str(item.get("name", ""))
    site_category = str(item.get("site_category", ""))
    bucket = str(item.get("bucket", ""))
    for keyword in exclude.get("keywords", []) or []:
        if keyword and keyword in name:
            return f"제한 키워드 포함: {keyword}"
    for category in exclude.get("categories", []) or []:
        if category and category in (site_category, bucket):
            return f"제한 카테고리: {category}"
    return ""


# ---------------------------------------------------------------------------
# 마켓별 판정
# ---------------------------------------------------------------------------

def judge_market(item: dict, market: str, rules: dict, cfg: dict,
                 own: dict, competitors: dict) -> dict:
    """마켓 1곳에 대한 판정. 근거를 항목별로 기록한다."""
    try:
        from .product_selection import check_margin_gate
    except ImportError:  # 직접 실행 시
        from product_selection import check_margin_gate  # type: ignore
    reasons: list[str] = []
    margin = item.get(f"margin_{market}") or {}
    margin_pct = margin.get("margin_pct")
    sale_price = item.get(f"sale_price_{market}")
    grade = str(item.get("grade", ""))
    # C6-2: 모의·예시·참고 공급가는 확정 단가가 아니다. provisional
    # 플래그가 빠져 있어도 출처 이름으로 한 번 더 막는다.
    supply_source = str(item.get("supply_price_source", "")).lower()
    supply_confirmed = (
        not item.get("provisional_supply_price", True)
        and not any(tag in supply_source
                    for tag in ("mock", "example", "provisional", "참고", "예시"))
    )
    margin_cfg = rules.get("margin", {}) if isinstance(rules, dict) else {}
    min_margin_pct = float(margin_cfg.get("min_margin_pct", 15.0))
    target_margin_pct = float(margin_cfg.get("target_margin_pct", 40.0))

    # 1) 이미 등록됐으면 중복 — SKIP
    if own.get("status") == "registered":
        reasons.append(f"중복 등록 위험: 자기 스토어에 이미 있음 ({own['reason']})")
        return {"verdict": "SKIP", "reasons": reasons,
                "competitor_data": competitors.get("status", "unknown"),
                "competitor_data_unknown": competitors.get("status") != "ok"}

    # 2) 제한 키워드·카테고리 — SKIP
    hit = _restricted_hit(item, rules)
    if hit:
        reasons.append(hit)
        return {"verdict": "SKIP", "reasons": reasons,
                "competitor_data": competitors.get("status", "unknown"),
                "competitor_data_unknown": competitors.get("status") != "ok"}

    # 3) 마진 바닥 미달 — SKIP (선별에서 걸러져야 하지만 방어적으로 재검사)
    if margin_pct is not None and margin_pct < min_margin_pct:
        reasons.append(
            f"마진율 미달: {margin_pct}% < {min_margin_pct}%")
        return {"verdict": "SKIP", "reasons": reasons,
                "competitor_data": competitors.get("status", "unknown"),
                "competitor_data_unknown": competitors.get("status") != "ok"}
    if margin_pct is not None:
        reasons.append(f"마진 {margin_pct}% (개당 "
                       f"{margin.get('margin_krw', '?')}원)")

    # 4) 경쟁 데이터가 있으면 가격·포화·리뷰로 판정
    if competitors.get("status") == "ok":
        count = competitors.get("count") or 0
        comp_min = competitors.get("price_min")
        comp_median = competitors.get("price_median")
        top_reviews = competitors.get("top_review_count")
        if count == 0:
            reasons.append("경쟁 리스팅 0건 — 직접 진입 가능")
        else:
            reasons.append(
                f"경쟁 리스팅 {count}건 "
                f"(최저 {comp_min}원 / 중앙 {comp_median}원)")
        if count > cfg["max_competitors"]:
            reasons.append(
                f"경쟁 포화: {count}건 > 상한 {cfg['max_competitors']}건")
            return {"verdict": "SKIP", "reasons": reasons,
                    "competitor_data": "ok", "competitor_data_unknown": False}
        if comp_min is not None and sale_price is not None:
            disadvantage_line = comp_min * (1.0 + cfg["price_disadvantage_pct"] / 100.0)
            advantage_line = comp_min * (1.0 + cfg["price_advantage_pct"] / 100.0)
            if sale_price > disadvantage_line:
                reasons.append(
                    f"가격 열위: 우리 판매가 {sale_price}원이 경쟁 최저가 "
                    f"{comp_min}원보다 {cfg['price_disadvantage_pct']}% 이상 비쌈")
                return {"verdict": "SKIP", "reasons": reasons,
                        "competitor_data": "ok", "competitor_data_unknown": False}
            # 실효가 게이트 — 경쟁가로 맞춰 팔 때 마진이 남는지 본다.
            # 우리 판매가가 경쟁 최저가보다 높으면 실제 거래가는 경쟁가
            # 수준으로 내려가야 한다. 그 가격에서 마진 바닥(15%/1,500원)을
            # 못 넘기면 팔수록 손해라 SKIP이다. 공급가는 확정 단가가
            # 있으면 그 값, 없으면 다이소 소매가(보수적 기준)를 쓴다.
            if sale_price > comp_min:
                supply_cost = item.get("supply_price")
                if supply_cost is not None:
                    fee_rate = float(
                        margin_cfg.get(f"fee_rate_{market}", 0.0))
                    gate = check_margin_gate(
                        int(comp_min), int(supply_cost), fee_rate,
                        min_margin_pct,
                        int(margin_cfg.get("min_margin_krw", 1500)),
                        shipping_krw=int(item.get(
                            "shipping_krw",
                            margin_cfg.get("shipping_krw", 0)) or 0),
                    )
                    if not gate["ok"]:
                        reasons.append(
                            f"경쟁가 마진 미달: 경쟁 최저가 {comp_min}원에 "
                            f"맞춰 팔면 마진 {gate['margin_pct']}% "
                            f"({gate['margin_krw']}원) — {gate['reason']}")
                        return {"verdict": "SKIP", "reasons": reasons,
                                "competitor_data": "ok",
                                "competitor_data_unknown": False}
                    reasons.append(
                        f"경쟁가로 맞춰도 마진 {gate['margin_pct']}% "
                        f"({gate['margin_krw']}원) 남음")
            if sale_price <= advantage_line:
                reasons.append(
                    f"가격 우위: 우리 판매가 {sale_price}원이 경쟁 최저가 "
                    f"{comp_min}원 이하")
            else:
                reasons.append(
                    f"가격 중위: 우리 판매가 {sale_price}원, 경쟁 최저가 "
                    f"{comp_min}원")
        if top_reviews is not None and top_reviews >= cfg["min_competitor_reviews"]:
            reasons.append(
                f"리뷰 장벽: 경쟁사 최다 리뷰 {top_reviews}건 "
                f"(임계 {cfg['min_competitor_reviews']}건 이상) — "
                "신규 리스팅은 노출에 시간이 걸릴 수 있음")
            # 리뷰 장벽만으로는 SKIP하지 않는다. 아래 종합 판정에서 REVIEW로 간다.
            return {"verdict": "REVIEW", "reasons": reasons,
                    "competitor_data": "ok", "competitor_data_unknown": False}
        if grade:
            reasons.append(f"수요 등급 {grade} (점수 {item.get('shopify_score')})")
        if not supply_confirmed:
            reasons.append("공급가 미확정 — 마진은 참고값이다")
            return {"verdict": "REVIEW", "reasons": reasons,
                    "competitor_data": "ok", "competitor_data_unknown": False}
        if margin_pct is not None and margin_pct >= target_margin_pct * 0.75:
            return {"verdict": "LIST", "reasons": reasons,
                    "competitor_data": "ok", "competitor_data_unknown": False}
        reasons.append("내부 신호가 약해 직접 확인이 필요하다")
        return {"verdict": "REVIEW", "reasons": reasons,
                "competitor_data": "ok", "competitor_data_unknown": False}

    # 5) 경쟁 데이터가 없으면 (unknown)
    reason_unknown = competitors.get("reason", "경쟁 데이터 없음")
    reasons.append(f"경쟁 데이터 없음: {reason_unknown}")
    if cfg["require_competitor_data"]:
        return {"verdict": "REVIEW", "reasons": reasons,
                "competitor_data": "unknown", "competitor_data_unknown": True}
    strong_internal = (
        supply_confirmed
        and grade in ("S", "A", "B")
        and margin_pct is not None
        and margin_pct >= target_margin_pct * 0.75
    )
    if strong_internal:
        reasons.append(
            "경쟁 리스팅 미확인 — 내부 신호(마진·수요·공급가 확정)는 강함. "
            "실등록 전 해당 마켓에서 직접 검색해 확인할 것")
        return {"verdict": "LIST", "reasons": reasons,
                "competitor_data": "unknown", "competitor_data_unknown": True}
    reasons.append("내부 신호가 약하고 경쟁 데이터도 없어 직접 확인이 필요하다")
    return {"verdict": "REVIEW", "reasons": reasons,
            "competitor_data": "unknown", "competitor_data_unknown": True}


# ---------------------------------------------------------------------------
# 제품별 리서치
# ---------------------------------------------------------------------------

def research_product(item: dict, rules: dict, cfg: dict | None = None,
                     state_listed: list[dict] | None = None,
                     clients: dict | None = None,
                     search_backends: dict | None = None,
                     live_search: bool = False) -> dict:
    """후보 1건의 마켓별 리서치 + 종합 판정."""
    cfg = cfg or research_defaults(rules)
    clients = clients or {}
    backends = search_backends or {}
    name = str(item.get("name", ""))
    markets_result: dict[str, dict] = {}
    all_reasons: list[str] = []

    for market in MARKETS:
        own = check_own_registration(
            item, market, state_listed,
            client=clients.get(market))
        backend = backends.get(market)
        use_mock_backend = isinstance(backend, MockSearchBackend)
        if not live_search and not use_mock_backend:
            competitors = {
                "status": "unknown",
                "reason": "드라이런 — 네트워크 미호출 (공개 검색 안 함)",
                "count": None,
                "price_min": None,
                "price_median": None,
                "price_max": None,
                "top_review_count": None,
                "avg_rating": None,
            }
        else:
            if backend is None:
                backend = HttpPublicSearchBackend(market)
            try:
                competitors = backend.search(
                    name, max_results=cfg["max_search_results"],
                    timeout_sec=cfg["search_timeout_sec"])
            except SearchUnavailableError as e:
                competitors = {
                    "status": "unknown",
                    "reason": str(e),
                    "count": None,
                    "price_min": None,
                    "price_median": None,
                    "price_max": None,
                    "top_review_count": None,
                    "avg_rating": None,
                }
            except Exception as e:  # noqa: BLE001 — 검색 실패는 unknown이다
                competitors = {
                    "status": "unknown",
                    "reason": f"공개 검색 실패: {e}",
                    "count": None,
                    "price_min": None,
                    "price_median": None,
                    "price_max": None,
                    "top_review_count": None,
                    "avg_rating": None,
                }
        judged = judge_market(item, market, rules, cfg, own, competitors)
        markets_result[market] = {
            "verdict": judged["verdict"],
            "reasons": judged["reasons"],
            "own_registration": own,
            "competitors": competitors,
            "sale_price": item.get(f"sale_price_{market}"),
            "margin": item.get(f"margin_{market}"),
        }
        all_reasons.extend(f"[{market}] {r}" for r in judged["reasons"])

    verdicts = [m["verdict"] for m in markets_result.values()]
    if any(v == "LIST" for v in verdicts):
        verdict = "LIST"
    elif all(v == "SKIP" for v in verdicts):
        verdict = "SKIP"
    else:
        verdict = "REVIEW"
    return {
        "pd_no": item.get("pd_no", ""),
        "name": name,
        "brand": item.get("brand", ""),
        "source": item.get("source", ""),
        "score": item.get("score"),
        "grade": item.get("grade", ""),
        "supply_price": item.get("supply_price"),
        "supply_price_source": item.get("supply_price_source", ""),
        "verdict": verdict,
        "verdicts_by_market": {m: markets_result[m]["verdict"]
                               for m in MARKETS},
        "reasons": all_reasons,
        "competitor_data_unknown": any(
            markets_result[m]["competitors"].get("status") != "ok"
            for m in MARKETS),
        "markets": markets_result,
    }


def research_products(selected: list[dict], rules: dict,
                      state: dict | None = None,
                      clients: dict | None = None,
                      search_backends: dict | None = None,
                      live_search: bool = False) -> dict:
    """선별 후보 전체를 리서치한다. 결과 dict를 반환한다."""
    cfg = research_defaults(rules)
    state_listed = []
    if isinstance(state, dict):
        state_listed = state.get("listed", []) or []
    items = [research_product(item, rules, cfg, state_listed, clients,
                              search_backends, live_search)
             for item in selected]
    counts = {v: sum(1 for i in items if i["verdict"] == v) for v in VERDICTS}
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "live" if live_search else "dry_run",
        "rules_version": rules.get("version"),
        "counts": counts,
        "items": items,
        "list_targets": [i for i in items if i["verdict"] == "LIST"],
        "review_list": [i for i in items if i["verdict"] == "REVIEW"],
        "skipped": [i for i in items if i["verdict"] == "SKIP"],
    }


# ---------------------------------------------------------------------------
# 보고서 저장 (JSON + Markdown 요약)
# ---------------------------------------------------------------------------

def write_research_report(report: dict, json_path: str,
                          md_path: str | None = None) -> dict:
    """리서치 결과를 JSON으로 저장하고, md_path가 있으면 요약도 저장한다."""
    directory = os.path.dirname(json_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    written = {"json": json_path}
    if md_path:
        directory = os.path.dirname(md_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        lines = [
            "# 시장 리서치 보고서",
            "",
            f"- 생성: {report.get('generated_at', '')}",
            f"- 모드: {report.get('mode', '')} "
            "(live가 아니면 경쟁 데이터는 unknown이다)",
            f"- 판정: LIST {report['counts'].get('LIST', 0)}개 / "
            f"REVIEW {report['counts'].get('REVIEW', 0)}개 / "
            f"SKIP {report['counts'].get('SKIP', 0)}개",
            "",
            "## 판정 기준",
            "",
            "- LIST: 등록 추천 (가격 우위 또는 경쟁 없음 + 마진·수요·공급가 양호)",
            "- SKIP: 포화·가격 열위·중복·제한 항목 (등록하지 않는다)",
            "- REVIEW: 불확실 — 직접 확인 필요 (경쟁 데이터 없음·리뷰 장벽·공급가 미확정 등)",
            "",
            "## 제품별 결과",
            "",
            "| 제품 | 종합 | 쿠팡 | 토스 | 경쟁 가격 범위 | 근거 |",
            "|---|---|---|---|---|---|",
        ]
        for item in report["items"]:
            markets = item["markets"]
            ranges = []
            for market in MARKETS:
                comp = markets[market]["competitors"]
                if comp.get("status") == "ok" and comp.get("count"):
                    ranges.append(
                        f"{market}: {comp.get('price_min')}~"
                        f"{comp.get('price_max')}원({comp.get('count')}건)")
                else:
                    ranges.append(f"{market}: unknown")
            def _md_cell(text: str) -> str:
                return str(text).replace("|", "\\|").replace("\r", " ").replace("\n", " ")

            reasons = "<br>".join(_md_cell(r) for r in item["reasons"])
            lines.append(
                f"| {_md_cell(item['name'])} | {item['verdict']} | "
                f"{item['verdicts_by_market']['coupang']} | "
                f"{item['verdicts_by_market']['toss']} | "
                f"{'; '.join(ranges)} | {reasons} |")
        lines += [
            "",
            "## 한계",
            "",
            "- 공식 API에는 경쟁사 검색이 없다. 공개 검색은 best-effort이며, "
            "차단·속도 제한·페이지 구조 변경으로 실패할 수 있다. "
            "실패하면 unknown으로 표시하고 데이터를 지어내지 않는다.",
            "- 경쟁 리스팅 수는 파싱된 가격 항목 수(추정치)이며, 정확한 전체 수가 아니다.",
            "- 자기 스토어 등록 여부는 상태 파일 기준이다. WING 상품 목록 조회 "
            "엔드포인트는 아직 공식 문서 대조 전이다.",
            "- 토스쇼핑 API 기본 주소·인증 방식은 검증 전(TODO)이다.",
        ]
        with open(md_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        written["md"] = md_path
    return written


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    """CLI: 선별 결과 JSON을 읽어 리서치한다. 기본값은 드라이런."""
    import argparse

    from .product_selection import load_rules

    parser = argparse.ArgumentParser(
        description="제품 시장 리서치·경쟁력 검토 (기본값 드라이런)")
    parser.add_argument("--selected", required=True,
                        help="선별 결과 JSON (selected_products.json)")
    parser.add_argument("--rules",
                        default="marketplace/selection_rules.yaml")
    parser.add_argument("--out", default="out/dropship",
                        help="보고서 저장 디렉터리")
    parser.add_argument("--state", default="data/dropship_state.json",
                        help="파이프라인 상태 파일 (자기 스토어 등록 기록)")
    parser.add_argument("--mock-search", default="",
                        help="목업 검색 픽스처 JSON (테스트용, 실제 검색 아님)")
    parser.add_argument("--live-search", action="store_true",
                        help="공개 검색을 실제로 호출한다 (네트워크 사용)")
    parser.add_argument("--confirm", action="store_true",
                        help="키가 있으면 자기 스토어 API 확인을 한다")
    args = parser.parse_args(argv)

    rules = load_rules(args.rules)
    with open(args.selected, encoding="utf-8") as f:
        selection = json.load(f)
    selected = selection.get("selected", []) if isinstance(selection, dict) else []

    state: dict = {}
    if args.state and os.path.exists(args.state):
        try:
            with open(args.state, encoding="utf-8") as f:
                state = json.load(f)
        except (json.JSONDecodeError, OSError):
            state = {}

    clients: dict = {}
    if args.confirm:
        try:
            from .coupang_client import CoupangClient

            clients["coupang"] = CoupangClient()
        except (ValueError, ImportError):
            clients["coupang"] = None
        try:
            from .toss_client import TossShoppingClient

            clients["toss"] = TossShoppingClient()
        except (ValueError, ImportError):
            clients["toss"] = None

    search_backends = None
    if args.mock_search:
        with open(args.mock_search, encoding="utf-8") as f:
            fixture = json.load(f)
        search_backends = {
            market: MockSearchBackend(market, fixture.get(market, {}))
            for market in MARKETS
        }

    report = research_products(
        selected, rules, state=state, clients=clients,
        search_backends=search_backends,
        live_search=bool(args.live_search))
    paths = write_research_report(
        report,
        os.path.join(args.out, "research_report.json"),
        os.path.join(args.out, "research_report.md"))
    print(f"판정: LIST {report['counts']['LIST']}개 / "
          f"REVIEW {report['counts']['REVIEW']}개 / "
          f"SKIP {report['counts']['SKIP']}개")
    for item in report["items"]:
        print(f"  - [{item['verdict']}] {item['name']} "
              f"(쿠팡 {item['verdicts_by_market']['coupang']} / "
              f"토스 {item['verdicts_by_market']['toss']})")
    print(f"저장: {paths['json']}")
    if "md" in paths:
        print(f"저장: {paths['md']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
