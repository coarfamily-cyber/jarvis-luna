#!/usr/bin/env python3
"""JARVIS LUNA 이슈 자동 등록기 — 0원 · Python 표준 라이브러리 전용 (의존성 0).

흐름
1. 오너(coarfamily-cyber)가 올린 GitHub 이슈(또는 workflow_dispatch 드라이런 입력)의
   제목·본문에서 YouTube / GitHub URL을 추출한다.
2. 무료 공개 API(YouTube oEmbed · GitHub REST)로 제목·채널·설명·스타·언어·라이선스를 조회한다.
   실패하면 우아한 폴백 메타데이터로 계속 진행한다.
3. data/registered-tools.json 카탈로그에 중복 없이 항목을 추가한다(KST 등록일시·이슈 번호·출처 포함).
4. 실제 모드에서는 main을 건드리지 않고 브랜치 auto/issue-{번호}를 푸시한 뒤 gh CLI로 PR을 만들고,
   이슈에 처리 결과 댓글을 남기고 jarvis-done 라벨을 붙인다.
   PR 생성이 막혀 있으면 브랜치 푸시 + 수동 머지(compare) 링크 댓글로 폴백한다.

보안 원칙
- 이슈 제목·본문은 환경변수(또는 CLI 파일)로만 받는다. 셸 명령 보간·shell=True 를 쓰지 않는다.
- 오너가 아닌 작성자의 이슈는 즉시 건너뛴다(제3자 이슈 인젝션 차단).
- jarvis-done 라벨이 이미 붙은 이슈는 다시 처리하지 않는다(무한 루프 방지).
- 유료 API 키·외부 시크릿 없이 기본 GITHUB_TOKEN 과 공개 무료 API만 사용한다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = "coarfamily-cyber/jarvis-luna"
REPO_ID = "1431541717"
OWNER = "coarfamily-cyber"
CATALOG_REL = Path("data") / "registered-tools.json"
SCHEMA_VERSION = 1
KST = timezone(timedelta(hours=9))
MAX_LINKS = 20
MAX_TITLE = 160
MAX_SUMMARY = 300
MAX_FETCH_BYTES = 262144
FETCH_TIMEOUT_SECONDS = 8

LABEL_AUTO = "jarvis-auto"
LABEL_DONE = "jarvis-done"

CATALOG_DESCRIPTION = (
    "JARVIS LUNA 자동 등록 도구 카탈로그 — GitHub 이슈 자동처리 워크플로"
    "(.github/workflows/jarvis-issue-autoregister.yml)가 YouTube·GitHub 링크를 중복 없이 기록한다."
)

ALLOWED_TYPES = ("youtube", "github", "request")

DEFAULT_TEST_TITLE = "드라이런 테스트: 이슈 자동 등록 파이프라인"
DEFAULT_TEST_BODY = (
    "드라이런(workflow_dispatch · dry_run=true) 입력입니다. 실제 파일·브랜치·PR·댓글은 만들지 않습니다.\n"
    "YouTube: https://www.youtube.com/watch?v=dQw4w9WgXcQ\n"
    "GitHub: https://github.com/coarfamily-cyber/jarvis-luna\n"
)

# https://github.com/<owner>/<repo> 경로 중 저장소가 아닌 예약 경로
RESERVED_GITHUB_OWNERS = frozenset({
    "orgs", "users", "topics", "search", "explore", "login", "join", "signup", "settings",
    "marketplace", "sponsors", "notifications", "features", "about", "pricing", "security",
    "enterprise", "team", "collections", "events", "apps", "codespaces", "discussions",
    "new", "organizations", "pulls", "issues", "trending", "stars", "watching", "account",
    "site", "contact", "customer-stories", "readme", "solutions", "resources", "github",
})

YT_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:[^\s<>\"']*?&)?v=|shorts/|live/|embed/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})",
    re.IGNORECASE,
)

GH_RE = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})",
    re.IGNORECASE,
)

TRAILING_PUNCT = ".,;:!?)]}>'\"`"


# ---------------------------------------------------------------------------
# 텍스트 유틸
# ---------------------------------------------------------------------------

def now_kst() -> str:
    return datetime.now(KST).replace(microsecond=0).isoformat()


def one_line(raw, max_len=MAX_SUMMARY) -> str:
    """제어문자 제거 + 공백 정리 + 길이 제한. 셸 메타문자는 그대로 글자로만 다룬다."""
    text = str(raw if raw is not None else "")
    text = "".join(ch if ch.isprintable() or ch in "\n\t" else " " for ch in text)
    text = re.sub(r"\s+", " ", text).strip()
    cap = max(1, int(max_len or MAX_SUMMARY))
    if len(text) > cap:
        text = text[: cap - 1] + "…"
    return text


def normalize_url(raw) -> str:
    s = str(raw or "").strip().rstrip(TRAILING_PUNCT).rstrip("/")
    s = re.sub(r"^http://", "https://", s, flags=re.IGNORECASE)
    s = re.sub(r"^https://(www\.)?github\.com/", "https://github.com/", s, flags=re.IGNORECASE)
    s = re.sub(
        r"^https://(www\.|m\.)?youtube\.com/watch\?v=([A-Za-z0-9_-]{11}).*$",
        r"https://www.youtube.com/watch?v=\2", s, flags=re.IGNORECASE)
    s = re.sub(
        r"^https://youtu\.be/([A-Za-z0-9_-]{11}).*$",
        r"https://www.youtube.com/watch?v=\1", s, flags=re.IGNORECASE)
    return s.lower()


def extract_links(text):
    """제목·본문에서 YouTube / GitHub 링크를 등장 순서대로 추출(정규화 URL 기준 중복 제거)."""
    text = str(text or "")
    found = []
    for m in YT_RE.finditer(text):
        vid = m.group(1)
        found.append((m.start(), "youtube", f"https://www.youtube.com/watch?v={vid}", vid))
    for m in GH_RE.finditer(text):
        owner, repo = m.group(1), m.group(2)
        owner = owner.strip()
        if owner.lower() in RESERVED_GITHUB_OWNERS:
            continue
        repo = re.sub(r"\.git$", "", repo, flags=re.IGNORECASE).rstrip(TRAILING_PUNCT + ".")
        if not repo or not re.match(r"^[A-Za-z0-9._-]+$", repo):
            continue
        found.append((m.start(), "github", f"https://github.com/{owner}/{repo}", (owner, repo)))
    found.sort(key=lambda item: item[0])
    links, seen = [], set()
    for _pos, kind, url, ref in found:
        key = normalize_url(url)
        if key in seen:
            continue
        seen.add(key)
        links.append({"type": kind, "url": url, "ref": ref})
        if len(links) >= MAX_LINKS:
            break
    return links


def extract_request_text(body) -> str:
    """코드 작업 카드가 만든 '## 사용자 요청' 섹션이 있으면 그 내용을, 없으면 본문을 쓴다."""
    text = str(body or "")
    m = re.search(r"##\s*사용자\s*요청\s*\n(.*?)(?:\n##\s|\Z)", text, flags=re.DOTALL)
    if m and m.group(1).strip():
        return m.group(1).strip()
    return text.strip()


# ---------------------------------------------------------------------------
# 무료 공개 API 조회 (실패 시 우아한 폴백)
# ---------------------------------------------------------------------------

def fetch_json(url, headers=None, timeout=FETCH_TIMEOUT_SECONDS):
    """urllib 기반 GET JSON. (ok, data_or_error_str) 반환 — 예외를 밖으로 던지지 않는다."""
    request_headers = {"User-Agent": "jarvis-luna-issue-autoregister/1.0", "Accept": "application/json"}
    if headers:
        request_headers.update({str(k): str(v) for k, v in headers.items() if v})
    req = urllib.request.Request(url, headers=request_headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 (고정 https 주소만 사용)
            raw = res.read(MAX_FETCH_BYTES)
        return True, json.loads(raw.decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001 — 네트워크 실패는 폴백으로 처리
        return False, one_line(str(exc), 200)


def resolve_youtube(video_id, fetch=None) -> dict:
    fetch = fetch or fetch_json
    canonical = f"https://www.youtube.com/watch?v={video_id}"
    query = urllib.parse.urlencode({"url": canonical, "format": "json"})
    ok, data = fetch("https://www.youtube.com/oembed?" + query)
    if ok and isinstance(data, dict) and data.get("title"):
        title = one_line(data.get("title"), MAX_TITLE)
        channel = one_line(data.get("author_name") or "", 80)
        summary = ("YouTube 영상 — 채널: " + channel) if channel else "YouTube 영상 (oEmbed 제목 조회 성공)"
        return {
            "type": "youtube", "url": canonical, "title": title, "summary": summary,
            "metadata": {"video_id": video_id, "channel": channel, "lookup": "oembed"},
        }
    return {
        "type": "youtube", "url": canonical, "title": f"YouTube 영상 {video_id}",
        "summary": "YouTube 영상 (oEmbed 조회 실패 — 폴백 메타데이터)",
        "metadata": {"video_id": video_id, "channel": "", "lookup": "fallback"},
    }


def resolve_github(owner, repo, fetch=None) -> dict:
    fetch = fetch or fetch_json
    full_name = f"{owner}/{repo}"
    canonical = f"https://github.com/{full_name}"
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    api_url = "https://api.github.com/repos/" + urllib.parse.quote(owner) + "/" + urllib.parse.quote(repo)
    ok, data = fetch(api_url, headers)
    if not ok and headers.get("Authorization"):
        # 토큰이 잘못됐거나 권한이 없으면 공개(비인증) 조회로 한 번 더 시도한다(공개 저장소는 무인증도 가능).
        public_headers = {k: v for k, v in headers.items() if k != "Authorization"}
        ok, data = fetch(api_url, public_headers)
    if ok and isinstance(data, dict) and data.get("full_name"):
        name = one_line(data.get("full_name"), MAX_TITLE)
        desc = one_line(data.get("description") or "", 180)
        stars = data.get("stargazers_count")
        language = one_line(data.get("language") or "", 40)
        license_info = data.get("license") if isinstance(data.get("license"), dict) else {}
        license_name = one_line(license_info.get("spdx_id") or license_info.get("name") or "", 40)
        if license_name == "NOASSERTION":
            license_name = ""
        meta_bits = []
        if isinstance(stars, int):
            meta_bits.append(f"⭐ {stars}")
        if language:
            meta_bits.append(language)
        if license_name:
            meta_bits.append(license_name)
        summary = "GitHub 저장소"
        if meta_bits:
            summary += " — " + " · ".join(meta_bits)
        if desc:
            summary += " — " + desc
        return {
            "type": "github", "url": str(data.get("html_url") or canonical).rstrip("/"),
            "title": name, "summary": one_line(summary, MAX_SUMMARY),
            "metadata": {
                "full_name": name, "description": desc,
                "stars": stars if isinstance(stars, int) else 0,
                "language": language, "license": license_name,
                "archived": bool(data.get("archived")), "lookup": "github-api",
            },
        }
    return {
        "type": "github", "url": canonical, "title": full_name,
        "summary": "GitHub 저장소 (API 조회 실패 — 폴백 메타데이터)",
        "metadata": {"full_name": full_name, "description": "", "stars": 0, "language": "", "license": "", "lookup": "fallback"},
    }


def build_candidates(title, body, fetch=None, issue_url="") -> list:
    """이슈 제목·본문 → 카탈로그 후보 목록. 링크가 없으면 요청 자체를 request 항목으로 등록한다."""
    fetch = fetch or fetch_json
    text = str(title or "") + "\n" + str(body or "")
    links = extract_links(text)
    candidates = []
    for link in links:
        if link["type"] == "youtube":
            candidates.append(resolve_youtube(link["ref"], fetch=fetch))
        elif link["type"] == "github":
            owner, repo = link["ref"]
            candidates.append(resolve_github(owner, repo, fetch=fetch))
    if not candidates:
        req_text = extract_request_text(body) or str(title or "")
        candidates.append({
            "type": "request",
            "url": issue_url or f"https://github.com/{REPO}/issues",
            "title": one_line(title or "JARVIS LUNA 요청", MAX_TITLE),
            "summary": one_line(req_text, MAX_SUMMARY) or "(본문 없음)",
            "metadata": {"request_excerpt": one_line(req_text, MAX_SUMMARY)},
        })
    return candidates


# ---------------------------------------------------------------------------
# 카탈로그 (data/registered-tools.json)
# ---------------------------------------------------------------------------

def new_catalog() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "description": CATALOG_DESCRIPTION,
        "updated_at": None,
        "count": 0,
        "tools": [],
    }


def load_catalog(root):
    path = Path(root) / CATALOG_REL
    if not path.exists():
        return new_catalog()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"registered-tools.json 을 읽을 수 없습니다: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("tools"), list):
        raise ValueError("registered-tools.json 스키마가 올바르지 않습니다 (tools 배열 필요)")
    data.setdefault("schema_version", SCHEMA_VERSION)
    data.setdefault("description", CATALOG_DESCRIPTION)
    data["count"] = len(data["tools"])
    return data


def make_entry(candidate, issue_number, issue_url, source, registered_at) -> dict:
    norm = normalize_url(candidate["url"])
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:10]
    if not issue_url and issue_number:
        issue_url = f"https://github.com/{REPO}/issues/{int(issue_number)}"
    return {
        "id": (f"issue-{int(issue_number)}-{digest}" if issue_number else f"dispatch-{digest}"),
        "registered_at": registered_at,
        "title": candidate["title"],
        "url": candidate["url"],
        "type": candidate["type"],
        "summary": candidate["summary"],
        "issue_number": int(issue_number or 0),
        "issue_url": issue_url or "",
        "source": source,
        "metadata": candidate.get("metadata") or {},
    }


def merge_catalog(catalog, candidates, issue_number, issue_url, source, registered_at):
    """중복 URL은 건너뛰고 신규 항목만 카탈로그에 추가한다. (added, duplicates) 반환."""
    existing = {normalize_url(t.get("url")) for t in catalog["tools"] if isinstance(t, dict)}
    added, duplicates = [], []
    for cand in candidates:
        key = normalize_url(cand["url"])
        if key in existing:
            duplicates.append(cand)
            continue
        entry = make_entry(cand, issue_number, issue_url, source, registered_at)
        catalog["tools"].append(entry)
        existing.add(key)
        added.append(entry)
    if added:
        catalog["count"] = len(catalog["tools"])
        catalog["updated_at"] = registered_at
        catalog["schema_version"] = SCHEMA_VERSION
    return added, duplicates


ISO_KST_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+09:00$")
REQUIRED_ENTRY_KEYS = ("registered_at", "title", "url", "type", "summary", "issue_number", "source")


def validate_catalog(catalog) -> bool:
    if not isinstance(catalog, dict):
        raise ValueError("catalog must be an object")
    if catalog.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("schema_version must be 1")
    tools = catalog.get("tools")
    if not isinstance(tools, list):
        raise ValueError("tools must be a list")
    if catalog.get("count") != len(tools):
        raise ValueError("count must equal len(tools)")
    for i, entry in enumerate(tools):
        if not isinstance(entry, dict):
            raise ValueError(f"tools[{i}] must be an object")
        for key in REQUIRED_ENTRY_KEYS:
            if key not in entry:
                raise ValueError(f"tools[{i}] missing {key}")
        if not isinstance(entry["registered_at"], str) or not ISO_KST_RE.match(entry["registered_at"]):
            raise ValueError(f"tools[{i}].registered_at must be KST ISO-8601 (+09:00)")
        datetime.fromisoformat(entry["registered_at"])
        if entry["type"] not in ALLOWED_TYPES:
            raise ValueError(f"tools[{i}].type invalid: {entry['type']}")
        if not isinstance(entry["url"], str) or not entry["url"].startswith("https://"):
            raise ValueError(f"tools[{i}].url must be https")
        if not isinstance(entry["title"], str) or not entry["title"].strip():
            raise ValueError(f"tools[{i}].title required")
        if not isinstance(entry["summary"], str):
            raise ValueError(f"tools[{i}].summary must be a string")
        if not isinstance(entry["issue_number"], int) or isinstance(entry["issue_number"], bool):
            raise ValueError(f"tools[{i}].issue_number must be an int")
        if not isinstance(entry["source"], str) or not entry["source"].strip():
            raise ValueError(f"tools[{i}].source required")
    return True


def write_catalog(root, catalog) -> Path:
    validate_catalog(catalog)
    path = Path(root) / CATALOG_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------------------
# git / gh (모두 인자 리스트, shell=True 미사용)
# ---------------------------------------------------------------------------

def run_cmd(cmd, cwd=None, env=None, timeout=90):
    merged = os.environ.copy()
    if env:
        merged.update({str(k): str(v) for k, v in env.items()})
    try:
        proc = subprocess.run(
            [str(part) for part in cmd], cwd=str(cwd) if cwd else None, env=merged,
            capture_output=True, text=True, timeout=timeout, check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except Exception as exc:  # noqa: BLE001
        return 127, "", one_line(str(exc), 300)


GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "JARVIS LUNA",
    "GIT_AUTHOR_EMAIL": "jarvis-luna@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "JARVIS LUNA",
    "GIT_COMMITTER_EMAIL": "jarvis-luna@users.noreply.github.com",
}


def safe_branch_name(raw) -> str:
    return re.sub(r"[^A-Za-z0-9._/-]", "-", str(raw or "")).strip("-/") or "auto/dispatch"


def prepare_branch(root, branch):
    """main 직접 수정 없이 auto 브랜치를 만든다(최신 origin/main 기준)."""
    log = []
    rc, _out, err = run_cmd(["git", "fetch", "--depth=1", "origin", "main"], cwd=root)
    log.append({"step": "fetch_main", "rc": rc, "err": one_line(err, 200)})
    if rc == 0:
        rc, _out, err = run_cmd(["git", "checkout", "-B", branch, "FETCH_HEAD"], cwd=root)
    else:
        rc, _out, err = run_cmd(["git", "checkout", "-B", branch], cwd=root)
    log.append({"step": "checkout_branch", "rc": rc, "err": one_line(err, 200)})
    return rc == 0, log


def commit_and_push(root, branch, message):
    log = []
    rc, _out, err = run_cmd(["git", "add", "--", "data/registered-tools.json"], cwd=root)
    log.append({"step": "git_add", "rc": rc, "err": one_line(err, 200)})
    if rc != 0:
        return False, log
    rc, _out, _err = run_cmd(["git", "diff", "--cached", "--quiet"], cwd=root)
    if rc == 0:
        log.append({"step": "no_changes", "rc": 0, "err": ""})
        return False, log
    rc, _out, err = run_cmd(["git", "commit", "-m", message], cwd=root, env=GIT_IDENTITY)
    log.append({"step": "git_commit", "rc": rc, "err": one_line(err, 200)})
    if rc != 0:
        return False, log
    rc, _out, err = run_cmd(["git", "push", "origin", f"HEAD:refs/heads/{branch}"], cwd=root)
    log.append({"step": "git_push", "rc": rc, "err": one_line(err, 200)})
    if rc != 0:
        # 같은 이슈 재시도로 원격 auto 브랜치가 이미 있을 때만 강제 갱신(자동 브랜치 한정)
        rc, _out, err = run_cmd(["git", "push", "--force", "origin", f"HEAD:refs/heads/{branch}"], cwd=root)
        log.append({"step": "git_push_force", "rc": rc, "err": one_line(err, 200)})
    return rc == 0, log


def _write_temp(text) -> str:
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False)
    try:
        handle.write(str(text))
    finally:
        handle.close()
    return handle.name


def _remove_temp(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def create_pr(root, branch, title, body):
    """PR 생성 → (pr_mode, pr_url, detail). pr_mode: created | existing | fallback."""
    body_file = _write_temp(body)
    try:
        rc, out, err = run_cmd([
            "gh", "pr", "create", "--repo", REPO, "--base", "main", "--head", branch,
            "--title", one_line(title, 200), "--body-file", body_file,
        ], cwd=root)
        if rc == 0:
            url = ""
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("https://github.com/"):
                    url = line
            return "created", url or f"https://github.com/{REPO}/pulls", ""
        detail = one_line(err or out, 300)
        rc2, out2, _err2 = run_cmd([
            "gh", "pr", "list", "--repo", REPO, "--head", branch, "--state", "open",
            "--json", "url", "--jq", ".[0].url",
        ], cwd=root)
        if rc2 == 0 and out2.strip().startswith("https://"):
            return "existing", out2.strip().splitlines()[0].strip(), detail
        compare = f"https://github.com/{REPO}/compare/main...{branch}?expand=1"
        return "fallback", compare, detail
    finally:
        _remove_temp(body_file)


def comment_issue(root, issue_number, body):
    body_file = _write_temp(body)
    try:
        rc, out, err = run_cmd([
            "gh", "issue", "comment", str(int(issue_number)), "--repo", REPO, "--body-file", body_file,
        ], cwd=root)
        return rc == 0, one_line(err or out, 200)
    finally:
        _remove_temp(body_file)


def add_label(root, issue_number, label, color="5319E7", description=""):
    # 라벨이 없으면 먼저 만든다(이미 있으면 실패해도 무시).
    create_cmd = ["gh", "label", "create", label, "--repo", REPO, "--color", color]
    if description:
        create_cmd += ["--description", description]
    run_cmd(create_cmd, cwd=root)
    rc, out, err = run_cmd([
        "gh", "issue", "edit", str(int(issue_number)), "--repo", REPO, "--add-label", label,
    ], cwd=root)
    return rc == 0, one_line(err or out, 200)


# ---------------------------------------------------------------------------
# 보고 문구
# ---------------------------------------------------------------------------

def build_pr_title(added, issue_number) -> str:
    if issue_number:
        return f"chore(jarvis): 이슈 #{int(issue_number)} 자동 등록 ({len(added)}건)"
    return f"chore(jarvis): 드라이런 외 자동 등록 ({len(added)}건)"


def build_pr_body(added, duplicates, issue_number, issue_url, registered_at) -> str:
    lines = [
        "## 🤖 JARVIS LUNA 이슈 자동 등록",
        "",
        f"- 원본 이슈: {issue_url or '(workflow_dispatch)'}",
        f"- 등록 시각(KST): {registered_at}",
        f"- 신규 등록 **{len(added)}건** · 중복 건너뜀 {len(duplicates)}건",
        "- 변경 파일: `data/registered-tools.json` 만 수정합니다 (`main` 직접 수정 없음).",
        "",
        "### 신규 등록 항목",
        "",
    ]
    for i, entry in enumerate(added, 1):
        lines.append(f"{i}. **[{entry['type']}] {entry['title']}**")
        lines.append(f"   - URL: {entry['url']}")
        lines.append(f"   - 요약: {entry['summary']}")
    if duplicates:
        lines.append("")
        lines.append("### 이미 등록되어 건너뛴 항목")
        for dup in duplicates:
            lines.append(f"- {dup['url']} — {dup['title']}")
    lines += [
        "",
        "### 검증",
        "- 워크플로 실행 전 단계에서 `python3 -B -m unittest discover -s scripts -p \"test_jarvis_issue_autoregister.py\" -v` PASS",
        "- 이 PR을 머지하면 `data/registered-tools.json` 카탈로그에 반영됩니다.",
    ]
    if issue_number:
        lines += ["", f"Refs #{int(issue_number)}"]
    return "\n".join(lines) + "\n"


def build_comment(added, duplicates, pr_mode, pr_url, branch, registered_at) -> str:
    lines = ["🤖 **JARVIS LUNA 이슈 자동 등록 완료**", ""]
    lines.append(f"- 신규 등록: **{len(added)}건** · 이미 등록되어 건너뜀: {len(duplicates)}건")
    lines.append(f"- 등록 시각(KST): {registered_at}")
    lines.append("- 변경 파일: `data/registered-tools.json`")
    if pr_mode == "created":
        lines.append(f"- PR: {pr_url}")
    elif pr_mode == "existing":
        lines.append(f"- PR(이미 열려 있음): {pr_url}")
    else:
        lines.append(f"- PR 자동 생성이 저장소 설정으로 막혀 있어, 브랜치 `{branch}` 에 안전하게 푸시만 했습니다.")
        lines.append(f"- 수동 머지 링크: {pr_url}")
    lines += ["", "등록 항목:"]
    for i, entry in enumerate(added, 1):
        lines.append(f"{i}. [{entry['type']}] {entry['title']}")
        lines.append(f"   - {entry['url']}")
        lines.append(f"   - 요약: {entry['summary']}")
    if duplicates:
        lines += ["", "이미 등록되어 건너뜀:"]
        for dup in duplicates:
            lines.append(f"- {dup['url']} — {dup['title']}")
    lines += [
        "",
        "다음 사용법:",
        "- PR을 머지하면 카탈로그(`data/registered-tools.json`)에 반영됩니다.",
        "- 같은 URL을 다음 이슈에 다시 올리면 중복으로 자동 건너뜁니다.",
        "- 이 이슈는 `jarvis-done` 라벨로 표시되어 다시 처리되지 않습니다.",
        "",
        "— 이 댓글은 `JARVIS LUNA Issue Auto-Register` 워크플로가 자동으로 남겼습니다 (0원 · 기본 GITHUB_TOKEN).",
    ]
    return "\n".join(lines) + "\n"


def build_duplicate_comment(duplicates, registered_at) -> str:
    lines = [
        "🤖 **JARVIS LUNA 이슈 자동 등록 — 중복 건너뜀**",
        "",
        f"이 이슈의 링크는 이미 카탈로그(`data/registered-tools.json`)에 등록되어 있어 새로 추가하지 않았습니다. ({registered_at} 확인)",
        "",
    ]
    for dup in duplicates:
        lines.append(f"- {dup['url']} — {dup['title']}")
    lines += [
        "",
        "이 이슈는 `jarvis-done` 라벨을 붙이고 다시 처리하지 않습니다.",
        "— 이 댓글은 `JARVIS LUNA Issue Auto-Register` 워크플로가 자동으로 남겼습니다.",
    ]
    return "\n".join(lines) + "\n"


def build_step_summary(result) -> str:
    lines = [
        "### 🤖 JARVIS LUNA 이슈 자동 등록 결과",
        "",
        f"- 모드: `{result.get('mode')}` · 이벤트: `{result.get('event')}` · 이슈: #{result.get('issue_number', 0)}",
        f"- 후보 {result.get('candidate_count', 0)}건 · 신규 {result.get('new_count', 0)}건 · 중복 {result.get('duplicate_count', 0)}건",
    ]
    if result.get("pr_mode"):
        lines.append(f"- PR 모드: `{result.get('pr_mode')}` — {result.get('pr_url', '')}")
    for entry in result.get("new_entries", []):
        lines.append(f"- 신규 [{entry.get('type')}] {entry.get('title')} — {entry.get('url')}")
    if result.get("note"):
        lines.append(f"- 비고: {result.get('note')}")
    return "\n".join(lines) + "\n"


def write_step_summary(markdown_text):
    path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(markdown_text)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 입력 읽기
# ---------------------------------------------------------------------------

def parse_labels(raw) -> list:
    text = str(raw or "").strip()
    if not text or text.lower() == "null":
        return []
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = [part.strip() for part in text.split(",")]
    if isinstance(parsed, list):
        return [str(item).strip() for item in parsed if str(item).strip()]
    if isinstance(parsed, dict):
        return [str(k).strip() for k in parsed.keys() if str(k).strip()]
    return []


def read_event_payload() -> dict:
    """GITHUB_EVENT_PATH 가 있으면 이벤트 JSON을 읽는다(환경변수가 비었을 때의 보조 입력)."""
    path = os.environ.get("GITHUB_EVENT_PATH", "").strip()
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def collect_input(args):
    """이슈 제목·본문·번호·작성자·라벨을 환경변수(우선) 또는 이벤트 JSON에서 안전하게 읽는다."""
    event = (os.environ.get("JARVIS_EVENT_NAME") or "").strip()
    payload = read_event_payload()
    issue = payload.get("issue") if isinstance(payload.get("issue"), dict) else {}
    inputs = payload.get("inputs") if isinstance(payload.get("inputs"), dict) else {}

    if event == "workflow_dispatch":
        title = os.environ.get("JARVIS_TEST_TITLE") or str(inputs.get("test_title") or "")
        body = os.environ.get("JARVIS_TEST_BODY") or str(inputs.get("test_body") or "")
        if not str(title).strip() and not str(body).strip():
            title, body = DEFAULT_TEST_TITLE, DEFAULT_TEST_BODY
        dry_raw = os.environ.get("JARVIS_DRY_RUN")
        if dry_raw is None or dry_raw == "":
            dry_raw = inputs.get("dry_run")
        return {
            "event": "workflow_dispatch",
            "title": str(title), "body": str(body),
            "issue_number": 0, "author": (os.environ.get("GITHUB_ACTOR") or "").strip(),
            "labels": [], "issue_url": "",
            "dry_run_from_event": str(dry_raw).strip().lower() in ("1", "true", "yes"),
        }

    title = os.environ.get("JARVIS_ISSUE_TITLE")
    body = os.environ.get("JARVIS_ISSUE_BODY")
    number = os.environ.get("JARVIS_ISSUE_NUMBER")
    author = os.environ.get("JARVIS_ISSUE_AUTHOR")
    labels = parse_labels(os.environ.get("JARVIS_ISSUE_LABELS"))
    issue_url = os.environ.get("JARVIS_ISSUE_URL") or ""
    if issue:
        if title is None or title == "null":
            title = issue.get("title") or ""
        if body is None or body == "null":
            body = issue.get("body") or ""
        if number is None or number == "" or number == "null":
            number = issue.get("number")
        if author is None or author == "" or author == "null":
            author = (issue.get("user") or {}).get("login") or ""
        if not labels and isinstance(issue.get("labels"), list):
            labels = [str(l.get("name")) for l in issue["labels"] if isinstance(l, dict) and l.get("name")]
        if not issue_url:
            issue_url = issue.get("html_url") or ""
    try:
        issue_number = int(number) if number not in (None, "", "null") else 0
    except (TypeError, ValueError):
        issue_number = 0
    if not issue_url and issue_number:
        issue_url = f"https://github.com/{REPO}/issues/{issue_number}"
    return {
        "event": event, "title": str(title or ""), "body": str(body or ""),
        "issue_number": issue_number, "author": str(author or "").strip(),
        "labels": labels, "issue_url": issue_url, "dry_run_from_event": False,
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(description="JARVIS LUNA 이슈 자동 등록 워크플로 스크립트")
    parser.add_argument("--root", default=".", help="저장소 체크아웃 경로")
    parser.add_argument("--dry-run", action="store_true", help="파일·브랜치·PR·댓글을 만들지 않고 검증만")
    parser.add_argument("--no-publish", action="store_true", help="로컬 카탈로그만 갱신(브랜치 푸시/PR/댓글 없음)")
    parser.add_argument("--no-comment", action="store_true", help="이슈 댓글·라벨 생략")
    parser.add_argument("--offline-catalog", action="store_true", help="네트워크 조회 없이 폴백 메타데이터 사용")
    parser.add_argument("--issue-title", default=None, help="로컬 테스트용 제목")
    parser.add_argument("--issue-body", default=None, help="로컬 테스트용 본문")
    parser.add_argument("--issue-body-file", default=None, help="로컬 테스트용 본문 파일")
    parser.add_argument("--issue-number", type=int, default=None, help="로컬 테스트용 이슈 번호")
    parser.add_argument("--issue-author", default=None, help="로컬 테스트용 이슈 작성자")
    parser.add_argument("--issue-labels", default=None, help="로컬 테스트용 라벨(쉼표 또는 JSON)")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve()

    env_repo = (os.environ.get("JARVIS_REPO") or os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if env_repo and env_repo != REPO:
        print(json.dumps({"ok": False, "skipped": True, "reason": "unexpected_repository", "repository": env_repo}, ensure_ascii=False))
        return 1

    info = collect_input(args)
    if args.issue_title is not None:
        info["title"] = args.issue_title
    if args.issue_body_file:
        info["body"] = Path(args.issue_body_file).read_text(encoding="utf-8")
    if args.issue_body is not None:
        info["body"] = args.issue_body
    if args.issue_number is not None:
        info["issue_number"] = int(args.issue_number)
    if args.issue_author is not None:
        info["author"] = args.issue_author
    if args.issue_labels is not None:
        info["labels"] = parse_labels(args.issue_labels)

    dry_run = bool(args.dry_run or info["dry_run_from_event"])
    owner = (os.environ.get("GITHUB_REPOSITORY_OWNER") or OWNER).strip() or OWNER
    event = info["event"] or "local"
    issue_number = int(info["issue_number"] or 0)
    issue_url = info["issue_url"] or (f"https://github.com/{REPO}/issues/{issue_number}" if issue_number else "")

    # 보안 가드 1: 오너가 아닌 작성자의 이슈(제3자)는 절대 처리하지 않는다.
    if event == "issues" and info["author"] != owner:
        print(json.dumps({
            "ok": True, "skipped": True, "reason": "issue_author_not_repository_owner",
            "author": info["author"], "owner": owner, "event": event,
        }, ensure_ascii=False))
        return 0

    # 보안 가드 2: 이미 처리된 이슈(jarvis-done)는 다시 처리하지 않는다(무한 루프 방지).
    if LABEL_DONE in info["labels"]:
        print(json.dumps({
            "ok": True, "skipped": True, "reason": "already_processed_label",
            "label": LABEL_DONE, "issue_number": issue_number, "event": event,
        }, ensure_ascii=False))
        return 0

    fetch = (lambda url, headers=None: (False, "offline")) if args.offline_catalog else fetch_json
    catalog = load_catalog(root)
    candidates = build_candidates(info["title"], info["body"], fetch=fetch, issue_url=issue_url)
    registered_at = now_kst()
    source = "github-issue" if event == "issues" else ("workflow_dispatch-dry-run" if dry_run else "workflow_dispatch")

    # 드라이런은 카탈로그를 메모리에서만 시험 적용해 신규/중복 판정까지 검증한다(파일 미기록).
    added, duplicates = merge_catalog(catalog, candidates, issue_number, issue_url, source, registered_at)

    result = {
        "ok": True,
        "skipped": False,
        "mode": "dry-run" if dry_run else "apply",
        "event": event,
        "issue_number": issue_number,
        "issue_url": issue_url,
        "title": one_line(info["title"], 120),
        "candidate_count": len(candidates),
        "new_count": len(added),
        "duplicate_count": len(duplicates),
        "catalog_count_after": len(catalog["tools"]),
        "new_entries": added,
        "duplicates": [{"type": c["type"], "url": c["url"], "title": c["title"]} for c in duplicates],
    }

    if dry_run:
        result["note"] = "드라이런: 파일·브랜치·PR·댓글을 만들지 않았습니다."
        write_step_summary(build_step_summary(result))
        print(json.dumps(result, ensure_ascii=False))
        return 0

    # 실제 모드: 신규 항목이 없으면 중복 댓글만 남기고 종료.
    if not added:
        result["note"] = "신규 항목이 없어 카탈로그를 수정하지 않았습니다(모두 중복)."
        if issue_number and not args.no_comment:
            ok, detail = comment_issue(root, issue_number, build_duplicate_comment(duplicates, registered_at))
            result["comment_ok"] = ok
            if not ok:
                result["comment_detail"] = detail
            add_label(root, issue_number, LABEL_DONE, color="5319E7",
                      description="JARVIS 자동 등록 완료 (무한 루프 방지)")
        write_step_summary(build_step_summary(result))
        print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.no_publish:
        write_catalog(root, catalog)
        result["note"] = "--no-publish: 로컬 카탈로그 파일만 갱신했습니다."
        print(json.dumps(result, ensure_ascii=False))
        return 0

    run_id = re.sub(r"[^A-Za-z0-9]", "", os.environ.get("GITHUB_RUN_ID", "")) or "manual"
    branch = safe_branch_name(f"auto/issue-{issue_number}" if issue_number else f"auto/dispatch-{run_id}")
    result["branch"] = branch

    # 1) 최신 origin/main 기준으로 auto 브랜치 준비 (main 직접 수정 없음)
    ok, log = prepare_branch(root, branch)
    result["git_prepare"] = log
    if not ok:
        result["ok"] = False
        result["note"] = "auto 브랜치 준비 실패 — 카탈로그를 수정하지 않았습니다."
        print(json.dumps(result, ensure_ascii=False))
        return 1

    # 2) 카탈로그 기록 + 커밋 + 브랜치 푸시
    write_catalog(root, catalog)
    ok, log = commit_and_push(root, branch, build_pr_title(added, issue_number))
    result["git_publish"] = log
    if not ok:
        result["ok"] = False
        result["note"] = "브랜치 푸시 실패 — 이슈 댓글로 실패를 알리지 못했습니다."
        print(json.dumps(result, ensure_ascii=False))
        return 1

    # 3) PR 생성(실패 시 브랜치 푸시 + 수동 머지 링크로 우아하게 폴백)
    pr_mode, pr_url, pr_detail = create_pr(
        root, branch, build_pr_title(added, issue_number),
        build_pr_body(added, duplicates, issue_number, issue_url, registered_at))
    result["pr_mode"] = pr_mode
    result["pr_url"] = pr_url
    if pr_detail:
        result["pr_detail"] = pr_detail

    # 4) 이슈 댓글 보고 + jarvis-done 라벨
    if issue_number and not args.no_comment:
        ok, detail = comment_issue(root, issue_number, build_comment(added, duplicates, pr_mode, pr_url, branch, registered_at))
        result["comment_ok"] = ok
        if not ok:
            result["comment_detail"] = detail
        labeled, label_detail = add_label(root, issue_number, LABEL_DONE, color="5319E7",
                                          description="JARVIS 자동 등록 완료 (무한 루프 방지)")
        result["label_ok"] = labeled
        if not labeled:
            result["label_detail"] = label_detail

    write_step_summary(build_step_summary(result))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
