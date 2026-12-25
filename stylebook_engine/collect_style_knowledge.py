"""Real credential-free public collectors for My style book.

Iron rules:
- Zero fake or synthetic rows.
- Every collected item carries a real upstream source_url and UTC collected_at.
- Network/parse failures are recorded explicitly as error status (never hidden).
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Callable

USER_AGENT = "JARVIS-LUNA-StyleBook/2.0 (+https://github.com/coarfamily-cyber/jarvis-luna)"
HTTP_TIMEOUT = 20

WMO_WEATHER_KO = {
    0: "맑음",
    1: "대체로 맑음",
    2: "구름 조금",
    3: "흐림",
    45: "안개",
    48: "서리 안개",
    51: "가벼운 이슬비",
    53: "이슬비",
    55: "짙은 이슬비",
    61: "약한 비",
    63: "비",
    65: "강한 비",
    71: "약한 눈",
    73: "눈",
    75: "강한 눈",
    80: "소나기",
    81: "강한 소나기",
    95: "뇌우",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def clean_text(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def http_get_bytes(url: str, timeout: int = HTTP_TIMEOUT) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _parse_retry_after(exc: BaseException, fallback: float) -> float:
    if isinstance(exc, urllib.error.HTTPError) and exc.headers is not None:
        raw = exc.headers.get("Retry-After")
        if raw:
            try:
                return max(0.5, min(60.0, float(raw.strip())))
            except ValueError:
                pass
    return fallback


def _is_retryable_error(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in {429, 500, 502, 503, 504}
    return isinstance(exc, (urllib.error.URLError, TimeoutError))


def derive_weather_style_rule(temp_c: float, weather_code: int, humidity: float | None = None, wind_kmh: float | None = None) -> dict[str, Any]:
    """Deterministic styling rule from real meteorological measurements."""
    is_rain = weather_code in {51, 53, 55, 61, 63, 65, 80, 81, 95}
    is_snow = weather_code in {71, 73, 75}
    is_wet = is_rain or is_snow

    if temp_c <= 4:
        layer_tier = "한파·보온"
        outerwear = "울 롱코트 또는 숏패딩 + 니트 레이어드"
        fabric = "캐시미어·울·기모 소재"
        base_shoe = "방한 앵클부츠 또는 두꺼운 솔 첼시부츠"
    elif temp_c <= 11:
        layer_tier = "쌀쌀·간절기"
        outerwear = "트렌치코트·블레이저·가죽 재킷"
        fabric = "트위드·헤비 코튼·울 혼방"
        base_shoe = "레더 로퍼 또는 앵클부츠"
    elif temp_c <= 19:
        layer_tier = "선선·가벼운 아우터"
        outerwear = "가디건·얇은 자켓·셔츠 레이어드"
        fabric = "코튼·데님·라이트 니트"
        base_shoe = "로퍼·미니멀 스니커즈·메리제인"
    elif temp_c <= 25:
        layer_tier = "쾌적·단품 코디"
        outerwear = "아우터 생략 또는 얇은 린넨 셔츠"
        fabric = "포플린 코튼·린넨 블렌드"
        base_shoe = "슬링백·캔버스 스니커즈·로퍼"
    else:
        layer_tier = "여름·통기"
        outerwear = "민소매·반팔 단품 + 자외선 차단 얇은 셔츠"
        fabric = "시어서커·린넨·쿨링 코튼"
        base_shoe = "스트랩 샌들·통기 메쉬 스니커즈"

    if is_rain:
        shoe_rec = "방수 첼시 레인부츠 또는 워터프루프 로퍼 (스웨이드 회피)"
        bag_note = "코팅 나일론·사피아노 가죽 등 생활방수 백 추천"
        item_tags = ["비·눈 OK", layer_tier]
    elif is_snow:
        shoe_rec = "미끄럼 방지 러그솔 방한 부츠 (가죽·스웨이드 보호)"
        bag_note = "지퍼 클로저 크로스백으로 양손 자유 확보"
        item_tags = ["비·눈 OK", "한파·보온"]
    else:
        shoe_rec = base_shoe
        bag_note = "의상 메인 컬러와 톤온톤 또는 블랙·브라운 포인트 백"
        item_tags = [layer_tier, "데일리"]

    if humidity is not None and humidity >= 70:
        makeup_finish = "세미매트 픽싱 베이스 + 유분 파우더 T존 마감"
    elif humidity is not None and humidity <= 35:
        makeup_finish = "수분 글로우 베이스 + 크림 블러셔로 건조 방지"
    else:
        makeup_finish = "내추럴 새틴 베이스 + 롱웨어 립 틴트"

    return {
        "condition_ko": WMO_WEATHER_KO.get(weather_code, f"기상코드 {weather_code}"),
        "is_wet": is_wet,
        "layer_tier": layer_tier,
        "outerwear": outerwear,
        "fabric": fabric,
        "shoe_recommendation": shoe_rec,
        "bag_note": bag_note,
        "makeup_finish": makeup_finish,
        "item_tags": item_tags,
        "wind_note": "강풍 주의 — 헤어 고정 및 여밈 있는 아우터 권장" if (wind_kmh is not None and wind_kmh >= 25) else "바람 보통",
    }


def collect_korea_weather(
    cities: list[dict[str, Any]],
    fetcher: Callable[[str], bytes] = http_get_bytes,
    *,
    max_retries: int = 3,
    base_backoff_sec: float = 2.0,
    inter_city_delay_sec: float = 0.6,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Fetch real current weather for configured South Korean cities via Open-Meteo with 429 retry/backoff."""
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for idx, city in enumerate(cities):
        if idx > 0 and fetcher is http_get_bytes and inter_city_delay_sec > 0:
            sleeper(inter_city_delay_sec)

        lat = city["lat"]
        lon = city["lon"]
        url = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}"
            "&current=temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m"
            "&timezone=Asia%2FSeoul"
        )
        last_exc: BaseException | None = None
        raw: bytes | None = None
        for attempt in range(max_retries + 1):
            try:
                raw = fetcher(url)
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < max_retries and _is_retryable_error(exc):
                    delay = _parse_retry_after(exc, base_backoff_sec * (2 ** attempt))
                    sleeper(delay)
                    continue
                break

        if last_exc is not None or raw is None:
            exc_label = f"{type(last_exc).__name__}: {last_exc}" if last_exc else "RuntimeError: empty response"
            errors.append({"city_id": city["id"], "url": url, "error": exc_label})
            continue

        try:
            payload = json.loads(raw.decode("utf-8"))
            cur = payload.get("current") or {}
            temp_c = float(cur["temperature_2m"])
            weather_code = int(cur["weather_code"])
            humidity = float(cur["relative_humidity_2m"]) if cur.get("relative_humidity_2m") is not None else None
            wind_kmh = float(cur["wind_speed_10m"]) if cur.get("wind_speed_10m") is not None else None
            captured = utc_now_iso()
            style_rule = derive_weather_style_rule(temp_c, weather_code, humidity, wind_kmh)
            results.append(
                {
                    "city_id": city["id"],
                    "city_name": city["name"],
                    "lat": lat,
                    "lon": lon,
                    "observed_local_time": cur.get("time"),
                    "temperature_c": round(temp_c, 1),
                    "humidity_pct": round(humidity, 1) if humidity is not None else None,
                    "wind_kmh": round(wind_kmh, 1) if wind_kmh is not None else None,
                    "weather_code": weather_code,
                    "style_rule": style_rule,
                    "source_url": url,
                    "collected_at": captured,
                }
            )
        except Exception as exc:  # noqa: BLE001
            errors.append({"city_id": city["id"], "url": url, "error": f"{type(exc).__name__}: {exc}"})

    return {
        "source": "open-meteo",
        "status": "ok" if results and not errors else ("partial" if results else "error"),
        "count": len(results),
        "cities": results,
        "errors": errors,
        "collected_at": utc_now_iso() if results else None,
    }


def parse_google_news_rss(xml_bytes: bytes, query: str, category: str, limit: int = 8) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_bytes)
    captured = utc_now_iso()
    items: list[dict[str, Any]] = []
    seen_links: set[str] = set()

    for node in root.findall("./channel/item"):
        title = clean_text(node.findtext("title"))
        link = clean_text(node.findtext("link"))
        pub_date = clean_text(node.findtext("pubDate"))
        source_el = node.find("source")
        publisher = clean_text(source_el.text if source_el is not None else "")
        if not title or not link or not link.startswith(("http://", "https://")):
            continue
        if link in seen_links:
            continue
        seen_links.add(link)
        items.append(
            {
                "category": category,
                "query": query,
                "title": title,
                "publisher": publisher or "Google News RSS",
                "published_at": pub_date or None,
                "source_url": link,
                "collected_at": captured,
            }
        )
        if len(items) >= limit:
            break
    return items


def collect_google_news_queries(
    queries: list[str],
    category: str,
    limit_per_query: int = 6,
    fetcher: Callable[[str], bytes] = http_get_bytes,
) -> dict[str, Any]:
    all_items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for query in queries:
        encoded = urllib.parse.quote(query)
        feed_url = f"https://news.google.com/rss/search?q={encoded}&hl=ko&gl=KR&ceid=KR:ko"
        try:
            raw = fetcher(feed_url)
            parsed = parse_google_news_rss(raw, query=query, category=category, limit=limit_per_query)
            for item in parsed:
                if item["source_url"] not in seen_urls:
                    seen_urls.add(item["source_url"])
                    all_items.append(item)
        except Exception as exc:  # noqa: BLE001
            errors.append({"query": query, "url": feed_url, "error": f"{type(exc).__name__}: {exc}"})

    return {
        "source": "google-news-rss",
        "category": category,
        "status": "ok" if all_items and not errors else ("partial" if all_items else "error"),
        "count": len(all_items),
        "items": all_items,
        "errors": errors,
        "collected_at": utc_now_iso() if all_items else None,
    }


def parse_arxiv_atom(xml_bytes: bytes, query: str, limit: int = 6) -> list[dict[str, Any]]:
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(xml_bytes)
    captured = utc_now_iso()
    papers: list[dict[str, Any]] = []

    for entry in root.findall("atom:entry", ns):
        title = clean_text(entry.findtext("atom:title", default="", namespaces=ns))
        summary = clean_text(entry.findtext("atom:summary", default="", namespaces=ns))
        url = clean_text(entry.findtext("atom:id", default="", namespaces=ns))
        published = clean_text(entry.findtext("atom:published", default="", namespaces=ns))
        authors = [
            clean_text(a.findtext("atom:name", default="", namespaces=ns))
            for a in entry.findall("atom:author", ns)
        ]
        authors = [a for a in authors if a]
        if not title or not url.startswith(("http://", "https://")):
            continue
        papers.append(
            {
                "category": "arxiv_research",
                "query": query,
                "title": title,
                "summary": summary[:260] + ("..." if len(summary) > 260 else ""),
                "authors": authors[:4],
                "published_at": published or None,
                "source_url": url,
                "collected_at": captured,
            }
        )
        if len(papers) >= limit:
            break
    return papers


def collect_arxiv_papers(
    queries: list[str],
    limit_per_query: int = 5,
    fetcher: Callable[[str], bytes] = http_get_bytes,
) -> dict[str, Any]:
    papers: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    seen: set[str] = set()

    for query in queries:
        encoded = urllib.parse.quote(f"all:{query}")
        url = f"https://export.arxiv.org/api/query?search_query={encoded}&start=0&max_results={limit_per_query}&sortBy=submittedDate&sortOrder=descending"
        try:
            raw = fetcher(url)
            parsed = parse_arxiv_atom(raw, query=query, limit=limit_per_query)
            for p in parsed:
                if p["source_url"] not in seen:
                    seen.add(p["source_url"])
                    papers.append(p)
        except Exception as exc:  # noqa: BLE001
            errors.append({"query": query, "url": url, "error": f"{type(exc).__name__}: {exc}"})

    return {
        "source": "arxiv-api",
        "category": "arxiv_research",
        "status": "ok" if papers and not errors else ("partial" if papers else "error"),
        "count": len(papers),
        "items": papers,
        "errors": errors,
        "collected_at": utc_now_iso() if papers else None,
    }
