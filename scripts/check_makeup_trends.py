"""Validate my-style-book/data/makeup_trends.json schema & integrity."""
import json, sys
from pathlib import Path

VALID_CATS = {"base", "eye", "cheek", "lip", "tone_tip"}
VALID_TONES = {"warm", "cool", "neutral", "all"}

p = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("my-style-book/data/makeup_trends.json")
data = json.loads(p.read_text(encoding="utf-8"))
issues = []
for req in ("schemaVersion", "updatedAt", "source", "totalCount", "trendingColors", "items"):
    if req not in data:
        issues.append(f"missing top-level key: {req}")

seen = set()
missing_fields = 0
for i, it in enumerate(data.get("items") or []):
    for k in ("category", "tone", "source", "title", "url", "summary"):
        if not it.get(k):
            missing_fields += 1
            issues.append(f"items[{i}] missing {k}")
    if it.get("category") not in VALID_CATS:
        issues.append(f"items[{i}] invalid category: {it.get('category')}")
    if it.get("tone") not in VALID_TONES:
        issues.append(f"items[{i}] invalid tone: {it.get('tone')}")
    u = str(it.get("url") or "").strip().rstrip("/").lower()
    if not u.startswith(("http://", "https://")):
        issues.append(f"items[{i}] invalid url: {u}")
    elif u in seen:
        issues.append(f"duplicate url: {u}")
    seen.add(u)

print(json.dumps({
    "passed": len(issues) == 0,
    "total_items": len(data.get("items") or []),
    "trending_colors": len(data.get("trendingColors") or []),
    "missing_fields": missing_fields,
    "issues": issues,
}, ensure_ascii=False, indent=2))
raise SystemExit(0 if not issues else 1)
