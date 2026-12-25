"""제품 선별 — 저장소의 실제 수집 데이터를 쓴다.

입력 (실제 데이터만):
- data/daiso_real/candidate_pool.json — 다이소몰 실측 수집 후보.
  items 딕셔너리: pd_no -> {name, price_krw, sold_out, rating,
  review_count, site_category, bucket, url, ...}
- data/daiso_real/shopify_demand_score.json — 수요 점수/등급.
  all_scored 리스트: {pd_no, shopify_score(0-100), grade(S/A/B/C),
  us_market_hits, us_median_price_usd, ...}
- data/daiso_real/excluded_products.json — 규칙으로 제외된 상품.
  items 딕셔너리: pd_no -> {name, 뺀_규칙, 걸린_낱말, ...}
- data/daiso_real/profitability_rule.json — 마진 바닥(min 15%).
- supplier_prices.csv — 공급처 확정 단가 (supplier.py의 로더 사용).
  없으면 다이소 가격(price_krw)을 참고값으로만 쓰고, 해당 상품은
  자동 등록하지 않고 awaiting_supply_price 목록으로 남긴다.

쓰지 않는 것:
- archive/daiso_placeholder/* 의 발굴 스크립트는 무작위로 가짜 상품을
  만들어낸다. 선별 입력으로 절대 쓰지 않는다. 이 모듈은 위 5개
  입력만 읽는다.

공급가 결정 순서:
1. supplier_prices.csv에 확정 단가가 있으면 그것을 쓴다.
2. 없으면 다이소 가격(price_krw)을 참고 공급가로 쓰고
   supply_price_source="daiso_retail_provisional"로 표시한다.
   이 상품은 기본적으로 자동 등록 대상에서 빠진다
   (rules.listing.allow_provisional_supply_price가 true일 때만 포함).

판매가 산정:
  판매가 = 공급가 / (1 - 목표마진율 - 수수료율), 하한·상한으로 자른다.
  마진율 = (판매가 - 공급가 - 판매가*수수료율) / 판매가.
  min_margin_pct와 min_margin_krw 둘 다 넘겨야 선별한다.
  단, 이 검사는 공식으로 역산한 판매가 기준이라 시장에서 실제로
  팔 가격(경쟁가·묶음가)과 다를 수 있다. 실제 판매가의 마진은
  check_margin_gate()로 따로 본다. 리서치·묶음 검증이 같은 게이트를 쓴다.

출력: selected_products.json — 선별 상품 + 제외 사유 + 공급가 미확정 목록.
"""

from __future__ import annotations

import json
import re
import unicodedata
import math
import os
from datetime import datetime, timezone

GRADE_ORDER = {"S": 4, "A": 3, "B": 2, "C": 1}

DEFAULT_RULES_PATH = "marketplace/selection_rules.yaml"


# ---------------------------------------------------------------------------
# 규칙 파일 로딩 (PyYAML이 있으면 쓰고, 없으면 제한된 부분집합 파서 사용)
# ---------------------------------------------------------------------------

def _scalar(value: str):
    value = value.strip()
    if value in ("true", "True"):
        return True
    if value in ("false", "False"):
        return False
    if value in ("null", "None", "~"):
        return None
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    return value


def _strip_comment(line: str) -> str:
    # 따옴표 안의 #은 주석이 아니다. 간단히 처리한다.
    in_single = in_double = False
    for i, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            return line[:i].rstrip()
    return line.rstrip()


def _mini_yaml_load(text: str) -> dict:
    """이 규칙 파일에만 쓰는 제한된 YAML 부분집합 파서.

    지원하는 것: 들여쓰기 2칸의 중첩 맵, "- " 스칼라 리스트, 스칼라,
    # 주석, 빈 줄, "[]" 빈 리스트. 지원하지 않는 것이 나오면
    ValueError를 낸다. (리스트 항목이 맵인 경우 등)
    """
    lines: list[tuple[int, str]] = []
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent % 2 != 0:
            raise ValueError(f"YAML 들여쓰기 오류 (2칸 단위가 아님): {raw!r}")
        lines.append((indent, line.strip()))

    pos = 0

    def parse_block(indent: int):
        nonlocal pos
        if pos >= len(lines):
            return {}
        if lines[pos][1].startswith("- "):
            result: list = []
            while (
                pos < len(lines)
                and lines[pos][0] == indent
                and lines[pos][1].startswith("- ")
            ):
                item = lines[pos][1][2:]
                if ": " in item or item.endswith(":"):
                    raise ValueError(
                        "YAML 부분집합 파서는 맵 형태의 리스트 항목을 지원하지 않는다: "
                        f"{lines[pos][1]!r}"
                    )
                result.append(_scalar(item))
                pos += 1
            return result
        result_dict: dict = {}
        while (
            pos < len(lines)
            and lines[pos][0] == indent
            and not lines[pos][1].startswith("- ")
        ):
            key, _, value = lines[pos][1].partition(":")
            key = key.strip().strip("'\"")
            value = value.strip()
            pos += 1
            if value == "":
                if pos < len(lines) and lines[pos][0] > indent:
                    result_dict[key] = parse_block(lines[pos][0])
                else:
                    result_dict[key] = {}
            elif value == "[]":
                result_dict[key] = []
            else:
                result_dict[key] = _scalar(value)
        return result_dict

    parsed = parse_block(0)
    if pos != len(lines):
        raise ValueError(f"YAML 파싱 후 남은 줄이 있다: {lines[pos]!r}")
    if not isinstance(parsed, dict):
        raise ValueError("YAML 최상위가 맵이 아니다.")
    return parsed


def load_rules(path: str = DEFAULT_RULES_PATH) -> dict:
    """선별 규칙 YAML을 읽는다. PyYAML이 있으면 쓰고, 없으면 부분집합 파서."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        import yaml  # type: ignore

        rules = yaml.safe_load(text)
    except ImportError:
        rules = _mini_yaml_load(text)
    if not isinstance(rules, dict):
        raise ValueError(f"규칙 파일이 맵이 아니다: {path}")
    for section in ("margin", "pricing", "exclude", "weights", "demand", "listing"):
        if section not in rules:
            raise ValueError(f"규칙 파일에 '{section}' 섹션이 없다: {path}")
    return rules


# ---------------------------------------------------------------------------
# 입력 로딩
# ---------------------------------------------------------------------------

def _load_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_candidate_pool(path: str) -> dict[str, dict]:
    """candidate_pool.json -> {pd_no: 후보 dict}. items가 없으면 빈 dict."""
    data = _load_json(path)
    items = data.get("items", {}) if isinstance(data, dict) else {}
    out: dict[str, dict] = {}
    for pd_no, raw in items.items():
        if not isinstance(raw, dict):
            continue
        out[str(pd_no)] = {
            "pd_no": str(raw.get("pd_no", pd_no)),
            "name": str(raw.get("name", "")),
            "brand": str(raw.get("brand", "")),
            # C7-1: 출처를 버리지 않는다. brand만으로는 출처 제외(C7-2)를
            # 판정할 수 없다(다이소 브랜드 96건 vs daisomall 출처 367건).
            "source": str(raw.get("source", "")),
            "site_category": str(raw.get("site_category", "")),
            "bucket": str(raw.get("bucket", "")),
            "price_krw": raw.get("price_krw"),
            "sold_out": bool(raw.get("sold_out", False)),
            "rating": raw.get("rating"),
            "review_count": raw.get("review_count"),
            "image_url": str(raw.get("image_url", "")),
            "url": str(raw.get("url", "")),
        }
    return out


def load_demand_scores(path: str) -> dict[str, dict]:
    """shopify_demand_score.json -> {pd_no: {shopify_score, grade, ...}}."""
    data = _load_json(path)
    scored = data.get("all_scored", []) if isinstance(data, dict) else []
    out: dict[str, dict] = {}
    for entry in scored:
        if not isinstance(entry, dict):
            continue
        pd_no = str(entry.get("pd_no", ""))
        if not pd_no:
            continue
        out[pd_no] = {
            "shopify_score": entry.get("shopify_score"),
            "grade": str(entry.get("grade", "")),
            "us_market_hits": entry.get("us_market_hits"),
            "us_median_price_usd": entry.get("us_median_price_usd"),
            # 상품명 조인 폴백용: 원본 이름 그대로 보존한다.
            "name": str(entry.get("name", "")),
        }
    return out


def load_excluded_products(path: str) -> dict[str, str]:
    """excluded_products.json -> {pd_no: 제외 사유}."""
    data = _load_json(path)
    items = data.get("items", {}) if isinstance(data, dict) else {}
    out: dict[str, str] = {}
    for pd_no, raw in items.items():
        if not isinstance(raw, dict):
            continue
        reason = raw.get("뺀_규칙") or raw.get("reason") or "제외 목록에 있음"
        out[str(pd_no)] = str(reason)
    return out


# ---------------------------------------------------------------------------
# 상품명 조인 폴백 (패치 01)
# ---------------------------------------------------------------------------

_PUNCT_RE = re.compile(r"[\s·•.,()\[\]{}*\"'’\"/_\\\-–—:;!?]+")

def _normalize_name(name: str) -> str:
    """엄격한 상품명 정규화: 공백·구두점·대괄호 태그만 제거한다.

    숫자·단위(g/ml/매/개입)는 그대로 남겨 변형 상품(310ml vs 110ml,
    30매 vs 50매)이 섞이지 않게 한다. 대괄호 태그([피부결케어] 등)는
    마케팅 표기라 제거한다.
    """
    text = unicodedata.normalize("NFKC", str(name or ""))
    text = re.sub(r"\[[^\]]*\]", "", text)
    return _PUNCT_RE.sub("", text.lower())


def build_demand_name_index(demand: dict[str, dict]) -> tuple[dict[str, dict], list[str]]:
    """정규화 상품명 -> 수요 항목 인덱스.

    한 정규화 이름에 수요 항목이 2개 이상이면(모호함) 그 이름은
    인덱스에서 빼고 ambiguous 목록에 기록한다. 모호한 이름으로는
    절대 조인하지 않는다.
    """
    counts: dict[str, int] = {}
    for entry in demand.values():
        key = _normalize_name(entry.get("name", ""))
        if key:
            counts[key] = counts.get(key, 0) + 1
    index: dict[str, dict] = {}
    ambiguous: list[str] = []
    for entry in demand.values():
        key = _normalize_name(entry.get("name", ""))
        if not key:
            continue
        if counts[key] > 1:
            if key not in ambiguous:
                ambiguous.append(key)
            continue
        index[key] = entry
    return index, ambiguous


# ---------------------------------------------------------------------------
# 점수·선별
# ---------------------------------------------------------------------------

def _sale_price(supply_price: int, target_margin_pct: float, fee_rate: float,
                price_min: int, price_max: int, shipping_krw: int = 0) -> int:
    """목표 마진을 맞추는 판매가(배송·포장비 포함). 분모가 0 이하면 하한가를 쓴다."""
    denom = 1.0 - (target_margin_pct / 100.0) - fee_rate
    if denom <= 0:
        return int(price_min)
    total_cost = int(supply_price) + max(0, int(shipping_krw or 0))
    price = total_cost / denom
    return max(int(price_min), min(int(price_max), int(round(price))))


def _margin(sale_price: int, supply_price: int, fee_rate: float,
            shipping_krw: int = 0) -> tuple[float, int]:
    """(마진율 %, 개당 순익 원). 배송·포장비(C8-2)를 순익에서 뺀다."""
    fee = sale_price * fee_rate
    profit = sale_price - supply_price - fee - max(0, int(shipping_krw or 0))
    pct = (profit / sale_price * 100.0) if sale_price else 0.0
    return pct, int(round(profit))


def max_supply_price(sale_price: int, fee_rate: float,
                     min_margin_pct: float, min_margin_krw: int,
                     shipping_krw: int = 0) -> int:
    """게이트를 통과하는 공급가 상한 (C8-1).

    마진율 바닥과 개당 순익 바닥 중 더 낮은 쪽을 적용한다.
    sale_price는 대표 리스팅 가격이 아니라 확인된 최저 경쟁가
    (단위가격·등급 하한 포함)여야 한다 — lowest_unit_price_basis() 참고.
    """
    shipping = max(0, int(shipping_krw or 0))
    by_pct = int(sale_price * (1.0 - fee_rate - min_margin_pct / 100.0)) - shipping
    by_krw = sale_price - int(sale_price * fee_rate) - int(min_margin_krw) - shipping
    return min(by_pct, by_krw)


def lowest_unit_price_basis(listings: list[dict],
                            target_weight_kg: float) -> dict | None:
    """경쟁 리스팅 목록에서 목표 중량 기준 최저 단위가격 환산가를 고른다 (C8-1).

    listings: [{"channel", "price_krw", "weight_kg", "grade"(선택)}, ...]
    중량이 다른 리스팅(예: 3kg 10,410원)은 단위가격으로 환산해
    목표 중량(예: 2kg) 가격으로 바꿔 비교한다. 대표 리스팅 하나만
    보고 상한을 잡으면 최저 단위가격·저등급 리스팅을 놓친다.
    반환: 가장 낮은 환산가의 리스팅 + 환산가. 유효한 리스팅이 없으면 None.
    """
    best: dict | None = None
    for listing in listings or []:
        try:
            price = float(listing.get("price_krw"))
            weight = float(listing.get("weight_kg"))
        except (TypeError, ValueError):
            continue
        if price <= 0 or weight <= 0 or not target_weight_kg:
            continue
        converted = int(round(price / weight * float(target_weight_kg)))
        if best is None or converted < best["converted_price_krw"]:
            best = {**listing, "converted_price_krw": converted,
                    "unit_price_krw_per_kg": round(price / weight, 1)}
    return best


def check_margin_gate(sale_price: int, supply_price: int, fee_rate: float,
                      min_margin_pct: float, min_margin_krw: int,
                      shipping_krw: int = 0) -> dict:
    """마진 게이트 — 실제로 팔 가격에서 마진이 남는지 본다.

    판매가는 공식으로 역산한 값이 아니라 실제로 팔 가격이어야 한다
    (경쟁가로 맞춘 가격, 묶음 가격 등). 공급가는 확정 단가가 있으면
    그 값, 없으면 다이소 소매가(보수적 기준)를 쓴다.
    마진율과 개당 순익 둘 다 바닥을 넘어야 통과한다.
    반환: {"ok", "margin_pct", "margin_krw", "reason"}.
    reason은 통과하면 빈 문자열, 미달이면 사유다.
    선별·리서치·묶음 검증이 모두 이 게이트 하나를 쓴다.
    """
    shipping = max(0, int(shipping_krw or 0))
    pct, profit = _margin(sale_price, supply_price, fee_rate, shipping)
    base = {"margin_pct": round(pct, 2), "margin_krw": profit,
            "shipping_krw": shipping,
            "max_supply_price": max_supply_price(
                sale_price, fee_rate, min_margin_pct, min_margin_krw, shipping)}
    if pct < min_margin_pct:
        return {**base, "ok": False,
                "reason": f"마진율 미달: {pct:.1f}% < {min_margin_pct}%"}
    if profit < min_margin_krw:
        return {**base, "ok": False,
                "reason": f"개당 순익 미달: {profit}원 < {min_margin_krw}원"}
    return {**base, "ok": True, "reason": ""}


def _review_component(review_count) -> float:
    if review_count is None:
        return 0.0
    try:
        count = int(review_count)
    except (TypeError, ValueError):
        return 0.0
    if count <= 0:
        return 0.0
    return min(1.0, math.log10(count + 1) / math.log10(10000))


def _rating_component(rating) -> float:
    if rating is None:
        return 0.5
    try:
        return max(0.0, min(1.0, float(rating) / 5.0))
    except (TypeError, ValueError):
        return 0.5


def score_candidate(
    candidate: dict,
    demand: dict | None,
    supply_price: int | None,
    supply_price_source: str,
    rules: dict,
) -> dict:
    """후보 1건의 점수·마진·판매가를 계산한다. 제외 사유가 있으면 포함한다."""
    margin_cfg = rules["margin"]
    pricing_cfg = rules["pricing"]
    weights = rules["weights"]
    demand_cfg = rules["demand"]
    exclude_cfg = rules["exclude"]

    reasons: list[str] = []
    excluded_reason = ""

    name = candidate.get("name", "")
    price_krw = candidate.get("price_krw")
    if price_krw is None:
        return {"excluded_reason": "다이소 가격 없음", "score": 0.0}
    try:
        price_krw = int(price_krw)
    except (TypeError, ValueError):
        return {"excluded_reason": "다이소 가격 형식 오류", "score": 0.0}

    if exclude_cfg.get("require_in_stock") and candidate.get("sold_out"):
        excluded_reason = "품절"
    # C7-2: 출처 기준 제외. brand가 아니라 source로 판정한다
    # (예: daisomall 출처는 brand가 달라도 전부 범위 밖).
    cand_source = str(candidate.get("source", "")).strip().lower()
    if not excluded_reason and cand_source:
        for src in exclude_cfg.get("sources", []) or []:
            if src and str(src).strip().lower() in cand_source:
                excluded_reason = f"제외 출처: {candidate.get('source', '')}"
                break
    for keyword in exclude_cfg.get("keywords", []) or []:
        if keyword and keyword in name:
            excluded_reason = f"제외 키워드 포함: {keyword}"
            break
    if not excluded_reason:
        for category in exclude_cfg.get("categories", []) or []:
            if category and category in (candidate.get("site_category", ""), candidate.get("bucket", "")):
                excluded_reason = f"제외 카테고리: {category}"
                break

    demand_score = None
    grade = ""
    us_median_price_usd = None
    if demand:
        demand_score = demand.get("shopify_score")
        grade = str(demand.get("grade", ""))
        us_median_price_usd = demand.get("us_median_price_usd")
    min_grade = str(demand_cfg.get("min_grade", "B"))
    if not excluded_reason and grade:
        if GRADE_ORDER.get(grade, 0) < GRADE_ORDER.get(min_grade, 2):
            excluded_reason = f"수요 등급 미달: {grade} < {min_grade}"
    min_score = demand_cfg.get("min_shopify_score", 0)
    if not excluded_reason and demand_score is not None and demand_score < min_score:
        excluded_reason = f"수요 점수 미달: {demand_score} < {min_score}"

    # 공급가·판매가·마진 (마켓별)
    provisional = supply_price is None
    cost = int(supply_price) if supply_price is not None else price_krw
    # C8-2: 배송·포장비. 규칙에 없으면 0(기존 동작 유지).
    shipping_krw = max(0, int(margin_cfg.get("shipping_krw", 0) or 0))
    sale_prices: dict[str, int] = {}
    margins: dict[str, dict] = {}
    for market in ("coupang", "toss"):
        fee_rate = float(margin_cfg[f"fee_rate_{market}"])
        sale = _sale_price(
            cost,
            float(margin_cfg["target_margin_pct"]),
            fee_rate,
            int(pricing_cfg["price_min_krw"]),
            int(pricing_cfg["price_max_krw"]),
            shipping_krw=shipping_krw,
        )
        pct, profit = _margin(sale, cost, fee_rate, shipping_krw)
        sale_prices[market] = sale
        margins[market] = {"margin_pct": round(pct, 2), "margin_krw": profit}
        if not excluded_reason:
            gate = check_margin_gate(
                sale, cost, fee_rate,
                float(margin_cfg["min_margin_pct"]),
                int(margin_cfg["min_margin_krw"]),
                shipping_krw=shipping_krw,
            )
            if not gate["ok"]:
                excluded_reason = f"{gate['reason']}({market})"

    # 미국 시장가 비교 (경고만 — 제외 사유는 아니다)
    us_price_flag = ""
    if us_median_price_usd:
        try:
            us_krw = float(us_median_price_usd) * float(
                pricing_cfg["exchange_rate_krw_per_usd"]
            )
            cap = us_krw * float(pricing_cfg["us_median_cap_ratio"])
            if sale_prices["coupang"] > cap:
                us_price_flag = (
                    f"판매가가 미국 중앙값({us_median_price_usd} USD)의 "
                    f"{pricing_cfg['us_median_cap_ratio']}배를 넘는다"
                )
        except (TypeError, ValueError):
            pass

    # 점수 (0-100)
    worst_pct = min(m["margin_pct"] for m in margins.values())
    margin_comp = max(0.0, min(1.0, (
        worst_pct - float(margin_cfg["min_margin_pct"])
    ) / max(1.0, float(margin_cfg["target_margin_pct"]) - float(margin_cfg["min_margin_pct"]))))
    demand_comp = 0.0
    if demand_score is not None:
        try:
            demand_comp = max(0.0, min(1.0, float(demand_score) / 100.0))
        except (TypeError, ValueError):
            demand_comp = 0.0
    score = 100.0 * (
        float(weights["margin"]) * margin_comp
        + float(weights["demand"]) * demand_comp
        + float(weights["reviews"]) * _review_component(candidate.get("review_count"))
        + float(weights["rating"]) * _rating_component(candidate.get("rating"))
    )

    if provisional:
        reasons.append("공급가 미확정 — 다이소 가격을 참고값으로만 사용")
    if us_price_flag:
        reasons.append(us_price_flag)
    if grade:
        reasons.append(f"수요 등급 {grade} (점수 {demand_score})")

    return {
        "pd_no": candidate.get("pd_no", ""),
        "name": name,
        # C7-1: 선별 출력에 brand/source를 남긴다.
        "brand": candidate.get("brand", ""),
        "source": candidate.get("source", ""),
        "shipping_krw": shipping_krw,
        "bucket": candidate.get("bucket", ""),
        "site_category": candidate.get("site_category", ""),
        "price_krw": price_krw,
        "supply_price": cost,
        "supply_price_source": supply_price_source,
        "provisional_supply_price": provisional,
        "sale_price_coupang": sale_prices["coupang"],
        "sale_price_toss": sale_prices["toss"],
        "margin_coupang": margins["coupang"],
        "margin_toss": margins["toss"],
        "shopify_score": demand_score,
        "grade": grade,
        "score": round(score, 2),
        "reasons": reasons,
        "excluded_reason": excluded_reason,
        "url": candidate.get("url", ""),
        "image_url": candidate.get("image_url", ""),
    }


def select_products(
    pool_path: str,
    demand_path: str,
    excluded_path: str | None,
    rules: dict,
    supply_prices: dict[str, dict] | None = None,
    max_listings: int | None = None,
) -> dict:
    """선별 전체 실행. 결과 dict를 반환한다 (파일 쓰기는 write_selection)."""
    pool = load_candidate_pool(pool_path)
    demand = load_demand_scores(demand_path)
    excluded = load_excluded_products(excluded_path) if excluded_path else {}
    supply_prices = supply_prices or {}
    allow_provisional = bool(
        rules.get("listing", {}).get("allow_provisional_supply_price", False)
    )
    limit = max_listings if max_listings is not None else int(
        rules.get("listing", {}).get("max_listings_per_run", 5)
    )

    selected: list[dict] = []
    awaiting: list[dict] = []
    excluded_list: list[dict] = []

    # 상품명 조인 폴백용 인덱스 (pd_no 매칭 실패 시에만 사용)
    name_index, ambiguous_names = build_demand_name_index(demand)
    join_stats = {"pd_no": 0, "name_exact": 0, "none": 0,
                  "ambiguous_names": len(ambiguous_names)}

    for pd_no, candidate in pool.items():
        if pd_no in excluded:
            excluded_list.append({
                "pd_no": pd_no,
                "name": candidate.get("name", ""),
                "brand": candidate.get("brand", ""),
                "source": candidate.get("source", ""),
                "reason": f"제외 목록: {excluded[pd_no]}",
            })
            continue
        quote = supply_prices.get(pd_no)
        if quote and quote.get("supply_price_krw") is not None:
            supply_price = int(quote["supply_price_krw"])
            source = "supplier_prices.csv"
        else:
            supply_price = None
            source = "daiso_retail_provisional"
        demand_entry = demand.get(pd_no)
        join_source = "pd_no"
        if demand_entry is None:
            demand_entry = name_index.get(
                _normalize_name(candidate.get("name", "")))
            join_source = "name_exact" if demand_entry is not None else "none"
        join_stats[join_source] += 1
        result = score_candidate(
            candidate, demand_entry, supply_price, source, rules
        )
        result["join_source"] = join_source
        if result.get("excluded_reason"):
            excluded_list.append({
                "pd_no": pd_no,
                "name": candidate.get("name", ""),
                "brand": candidate.get("brand", ""),
                "source": candidate.get("source", ""),
                "reason": result["excluded_reason"],
            })
            continue
        if result["provisional_supply_price"] and not allow_provisional:
            awaiting.append(result)
            continue
        selected.append(result)

    selected.sort(key=lambda item: item["score"], reverse=True)
    selected = selected[:limit]
    awaiting.sort(key=lambda item: item["score"], reverse=True)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "rules_version": rules.get("version"),
        "join_stats": join_stats,
        "pool_size": len(pool),
        "counts": {
            "selected": len(selected),
            "awaiting_supply_price": len(awaiting),
            "excluded": len(excluded_list),
        },
        "selected": selected,
        "awaiting_supply_price": awaiting,
        "excluded": excluded_list,
    }


def write_selection(result: dict, out_path: str) -> str:
    """선별 결과를 JSON으로 저장한다. 저장 경로를 반환한다."""
    directory = os.path.dirname(out_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return out_path


def main(argv: list[str] | None = None) -> int:
    """CLI: 제품 선별만 실행한다 (드라이런 산출물)."""
    import argparse

    from .supplier import load_supply_prices

    parser = argparse.ArgumentParser(description="제품 선별 (드라이런)")
    parser.add_argument("--pool", default="data/daiso_real/candidate_pool.json")
    parser.add_argument("--demand", default="data/daiso_real/shopify_demand_score.json")
    parser.add_argument("--excluded", default="data/daiso_real/excluded_products.json")
    parser.add_argument("--rules", default=DEFAULT_RULES_PATH)
    parser.add_argument("--supply-prices", default="marketplace/supplier_prices.csv")
    parser.add_argument("--out", default="out/dropship/selected_products.json")
    parser.add_argument("--max-listings", type=int, default=None)
    args = parser.parse_args(argv)

    rules = load_rules(args.rules)
    supply_prices: dict[str, dict] = {}
    if args.supply_prices and os.path.exists(args.supply_prices):
        supply_prices = load_supply_prices(args.supply_prices)
    else:
        print(f"[알림] 공급가 파일이 없어 참고값으로 선별한다: {args.supply_prices}")

    result = select_products(
        args.pool, args.demand, args.excluded, rules,
        supply_prices=supply_prices, max_listings=args.max_listings,
    )
    write_selection(result, args.out)
    counts = result["counts"]
    print(f"선별: {counts['selected']}개 / 공급가 미확정: "
          f"{counts['awaiting_supply_price']}개 / 제외: {counts['excluded']}개")
    print(f"저장: {args.out}")
    for item in result["selected"]:
        print(f"  - {item['score']:>5} {item['name']} "
              f"(쿠팡 {item['sale_price_coupang']}원 / 토스 {item['sale_price_toss']}원)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
