"""Credential-free official YouTube channel RSS collector with retry/backoff & global URL dedupe."""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Callable

from .collect_style_knowledge import (
    _is_retryable_error,
    _parse_retry_after,
    clean_text,
    http_get_bytes,
    utc_now_iso,
)

CHANNEL_ID_RE = re.compile(r"^UC[0-9A-Za-z_-]{20,}$")
ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}


def build_youtube_rss_url(channel_id: str) -> str:
    return f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"


def parse_youtube_atom_rss(
    xml_bytes: bytes,
    channel_name: str,
    channel_id: str,
    limit: int = 5,
) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_bytes)
    captured = utc_now_iso()
    items: list[dict[str, Any]] = []

    for entry in root.findall("atom:entry", ATOM_NS):
        video_id = clean_text(entry.findtext("yt:videoId", default="", namespaces=ATOM_NS))
        title = clean_text(entry.findtext("atom:title", default="", namespaces=ATOM_NS))
        published = clean_text(entry.findtext("atom:published", default="", namespaces=ATOM_NS))
        author_el = entry.find("atom:author", ATOM_NS)
        author = clean_text(author_el.findtext("atom:name", default="", namespaces=ATOM_NS)) if author_el is not None else ""

        link = ""
        for link_el in entry.findall("atom:link", ATOM_NS):
            if link_el.attrib.get("rel") == "alternate" and link_el.attrib.get("href"):
                link = clean_text(link_el.attrib["href"])
                break
        if not link and video_id:
            link = f"https://www.youtube.com/watch?v={video_id}"

        if not title or not link.startswith(("http://", "https://")):
            continue

        items.append(
            {
                "category": "youtube_trends",
                "source_kind": "youtube_rss",
                "channel_id": channel_id,
                "channel_name": channel_name or author or channel_id,
                "video_id": video_id or None,
                "title": title,
                "published_at": published or None,
                "source_url": link,
                "collected_at": captured,
            }
        )
        if len(items) >= limit:
            break
    return items


def collect_youtube_channel_feeds(
    channels: list[dict[str, Any]],
    *,
    limit_per_channel: int = 4,
    dry_run: bool = False,
    max_retries: int = 2,
    base_backoff_sec: float = 1.5,
    seen_urls: set[str] | None = None,
    fetcher: Callable[[str], bytes] = http_get_bytes,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Collect latest videos from verified official YouTube channel RSS feeds."""
    active = [c for c in channels if c.get("enabled", True)]
    if not active:
        return {
            "source": "youtube-rss",
            "status": "skipped_no_channels",
            "channel_count": 0,
            "count": 0,
            "duplicates_dropped": 0,
            "items": [],
            "errors": [],
            "collected_at": None,
        }

    if dry_run:
        return {
            "source": "youtube-rss",
            "status": "dry_run",
            "channel_count": len(active),
            "count": 0,
            "duplicates_dropped": 0,
            "items": [],
            "errors": [],
            "collected_at": None,
        }

    global_seen = seen_urls if seen_urls is not None else set()
    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    dropped = 0

    for ch in active:
        cid = str(ch.get("channel_id") or "").strip()
        cname = str(ch.get("name") or cid).strip()
        if not CHANNEL_ID_RE.match(cid):
            errors.append({"channel_id": cid, "error": f"Invalid YouTube channel_id format: {cid!r}"})
            continue

        url = build_youtube_rss_url(cid)
        raw: bytes | None = None
        last_exc: BaseException | None = None
        for attempt in range(max_retries + 1):
            try:
                raw = fetcher(url)
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < max_retries and _is_retryable_error(exc):
                    sleeper(_parse_retry_after(exc, base_backoff_sec * (2 ** attempt)))
                    continue
                break

        if last_exc is not None or raw is None:
            errors.append(
                {
                    "channel_id": cid,
                    "url": url,
                    "error": f"{type(last_exc).__name__}: {last_exc}" if last_exc else "Empty response",
                }
            )
            continue

        try:
            parsed = parse_youtube_atom_rss(raw, channel_name=cname, channel_id=cid, limit=limit_per_channel)
            for item in parsed:
                norm = item["source_url"].strip().rstrip("/").lower()
                if norm in global_seen:
                    dropped += 1
                    continue
                global_seen.add(norm)
                items.append({**item, "domain_teams": list(ch.get("domain_teams") or [])})
        except Exception as exc:  # noqa: BLE001
            errors.append({"channel_id": cid, "url": url, "error": f"{type(exc).__name__}: {exc}"})

    status = "ok" if items and not errors else ("partial" if items else "error")
    return {
        "source": "youtube-rss",
        "status": status,
        "channel_count": len(active),
        "count": len(items),
        "duplicates_dropped": dropped,
        "items": items,
        "errors": errors,
        "collected_at": utc_now_iso() if items else None,
    }
