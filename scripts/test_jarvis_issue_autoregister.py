"""Unit tests for scripts/jarvis_issue_autoregister.py (0원 · 표준 라이브러리 · 오프라인).

검증 범위
- YouTube / GitHub URL 추출·정규화·중복 방지
- 무료 공개 API(oEmbed / GitHub REST) 조회 성공·실패 폴백 (fetch 주입, 실제 네트워크 없음)
- data/registered-tools.json 스키마·KST 등록일시·중복 건너뜀
- 악성 셸 문자열 인젝션 미실행 + shell=True/셸 보간 금지
- 오너가 아닌 이슈 스킵, jarvis-done 라벨 스킵, 드라이런 무변경
- PR 생성 실패 시 브랜치 푸시 + 수동 머지 링크 폴백
- 워크플로 YAML 보안 가드(정적 검사)
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import jarvis_issue_autoregister as autoreg  # noqa: E402

WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "jarvis-issue-autoregister.yml"


def fake_fetch_ok(url, headers=None, timeout=None):
    if "youtube.com/oembed" in url:
        return True, {"title": "Rick Astley - Never Gonna Give You Up (Official Video)", "author_name": "Rick Astley"}
    if "api.github.com/repos/" in url:
        return True, {
            "full_name": "coarfamily-cyber/jarvis-luna",
            "html_url": "https://github.com/coarfamily-cyber/jarvis-luna",
            "description": "JARVIS LUNA AI automation repository",
            "stargazers_count": 7,
            "language": "Python",
            "license": {"spdx_id": "MIT", "name": "MIT License"},
            "archived": False,
        }
    return False, "unexpected url " + url


def fake_fetch_fail(url, headers=None, timeout=None):
    return False, "network unavailable (simulated)"


def run_main(argv, env=None):
    """워크플로 실행 환경변수(JARVIS_*)가 테스트 결과를 바꾸지 않도록 격리해서 main()을 호출한다."""
    stdout = io.StringIO()
    clean = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_")}
    clean.pop("GITHUB_EVENT_PATH", None)
    clean.update(env or {})
    with mock.patch.dict(os.environ, clean, clear=True):
        with redirect_stdout(stdout):
            rc = autoreg.main(argv)
    return rc, stdout.getvalue()


class LinkExtractionTests(unittest.TestCase):
    def test_extract_youtube_and_github_in_order_with_dedupe(self):
        text = (
            "YouTube: https://youtu.be/dQw4w9WgXcQ 그리고 https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10s "
            "shorts https://youtube.com/shorts/abcdefghijk\n"
            "GitHub: https://github.com/coarfamily-cyber/jarvis-luna.git, "
            "그리고 https://github.com/coarfamily-cyber/jarvis-luna/ 다시\n"
        )
        links = autoreg.extract_links(text)
        urls = [l["url"] for l in links]
        self.assertEqual(urls, [
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=abcdefghijk",
            "https://github.com/coarfamily-cyber/jarvis-luna",
        ])
        self.assertEqual([l["type"] for l in links], ["youtube", "youtube", "github"])

    def test_extract_links_skips_reserved_github_paths(self):
        text = (
            "https://github.com/orgs/foo https://github.com/login https://github.com/topics/ai "
            "https://github.com/settings/profile https://github.com/coarfamily-cyber/jarvis-luna/issues/1"
        )
        links = autoreg.extract_links(text)
        self.assertEqual([l["url"] for l in links], ["https://github.com/coarfamily-cyber/jarvis-luna"])

    def test_normalize_url_equivalence(self):
        same = {
            autoreg.normalize_url("https://youtu.be/dQw4w9WgXcQ"),
            autoreg.normalize_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&feature=youtu.be"),
            autoreg.normalize_url("http://youtube.com/watch?v=dQw4w9WgXcQ"),
        }
        self.assertEqual(same, {"https://www.youtube.com/watch?v=dqw4w9wgxcq"})
        self.assertEqual(
            autoreg.normalize_url("http://www.github.com/CoarFamily-Cyber/Jarvis-Luna/"),
            "https://github.com/coarfamily-cyber/jarvis-luna")

    def test_parse_labels_json_and_csv_and_null(self):
        self.assertEqual(autoreg.parse_labels('["jarvis-auto","jarvis-done"]'), ["jarvis-auto", "jarvis-done"])
        self.assertEqual(autoreg.parse_labels("jarvis-auto, jarvis-done"), ["jarvis-auto", "jarvis-done"])
        self.assertEqual(autoreg.parse_labels("null"), [])
        self.assertEqual(autoreg.parse_labels(""), [])


class CandidateResolutionTests(unittest.TestCase):
    def test_build_candidates_with_mocked_free_apis(self):
        body = (
            "YouTube: https://www.youtube.com/watch?v=dQw4w9WgXcQ\n"
            "GitHub: https://github.com/coarfamily-cyber/jarvis-luna\n"
        )
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "dummy-token-for-header-test"}, clear=False):
            cands = autoreg.build_candidates("요청: 등록해줘", body, fetch=fake_fetch_ok,
                                             issue_url="https://github.com/coarfamily-cyber/jarvis-luna/issues/5")
        self.assertEqual(len(cands), 2)
        yt, gh = cands
        self.assertEqual(yt["type"], "youtube")
        self.assertEqual(yt["url"], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIn("Rick Astley", yt["title"])
        self.assertEqual(yt["metadata"]["channel"], "Rick Astley")
        self.assertEqual(yt["metadata"]["lookup"], "oembed")
        self.assertEqual(gh["type"], "github")
        self.assertEqual(gh["title"], "coarfamily-cyber/jarvis-luna")
        self.assertIn("⭐ 7", gh["summary"])
        self.assertIn("Python", gh["summary"])
        self.assertIn("MIT", gh["summary"])
        self.assertEqual(gh["metadata"]["stars"], 7)
        self.assertEqual(gh["metadata"]["license"], "MIT")

    def test_github_api_uses_token_header_when_available(self):
        captured = {}

        def capture_fetch(url, headers=None, timeout=None):
            captured["headers"] = dict(headers or {})
            return True, {"full_name": "coarfamily-cyber/jarvis-luna",
                          "html_url": "https://github.com/coarfamily-cyber/jarvis-luna",
                          "description": "d", "stargazers_count": 1, "language": "Python",
                          "license": {"spdx_id": "MIT"}, "archived": False}

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "dummy-token-for-header-test"}, clear=False):
            out = autoreg.resolve_github("coarfamily-cyber", "jarvis-luna", fetch=capture_fetch)
        self.assertEqual(captured["headers"].get("Authorization"), "Bearer dummy-token-for-header-test")
        self.assertEqual(out["metadata"]["lookup"], "github-api")

    def test_github_api_retries_public_when_token_rejected(self):
        seen = []

        def reject_then_allow(url, headers=None, timeout=None):
            seen.append(dict(headers or {}))
            if (headers or {}).get("Authorization"):
                return False, "HTTP Error 401: Unauthorized"
            return fake_fetch_ok(url)

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "bad-token"}, clear=False):
            out = autoreg.resolve_github("coarfamily-cyber", "jarvis-luna", fetch=reject_then_allow)
        self.assertEqual(len(seen), 2)
        self.assertIn("Authorization", seen[0])
        self.assertNotIn("Authorization", seen[1])
        self.assertEqual(out["metadata"]["lookup"], "github-api")

    def test_build_candidates_fallback_when_fetch_fails(self):
        body = "https://youtu.be/dQw4w9WgXcQ https://github.com/coarfamily-cyber/jarvis-luna"
        cands = autoreg.build_candidates("t", body, fetch=fake_fetch_fail)
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0]["metadata"]["lookup"], "fallback")
        self.assertEqual(cands[0]["title"], "YouTube 영상 dQw4w9WgXcQ")
        self.assertEqual(cands[0]["url"], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(cands[1]["metadata"]["lookup"], "fallback")
        self.assertEqual(cands[1]["title"], "coarfamily-cyber/jarvis-luna")
        self.assertEqual(cands[1]["url"], "https://github.com/coarfamily-cyber/jarvis-luna")

    def test_request_entry_when_issue_has_no_links(self):
        body = (
            "## 사용자 요청\n등록해줘 사용할수있게\n\n"
            "## 직전 맥락 (유튜브 링크·제목 / 최근 대화)\n• 참조 링크: 없음 (직전 대화 기준)\n"
        )
        cands = autoreg.build_candidates("요청: 등록해줘 사용할수있게", body, fetch=fake_fetch_fail,
                                         issue_url="https://github.com/coarfamily-cyber/jarvis-luna/issues/12")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["type"], "request")
        self.assertEqual(cands[0]["url"], "https://github.com/coarfamily-cyber/jarvis-luna/issues/12")
        self.assertIn("등록해줘 사용할수있게", cands[0]["summary"])


class CatalogTests(unittest.TestCase):
    def test_catalog_schema_and_kst_registered_at(self):
        catalog = autoreg.new_catalog()
        cands = [{"type": "github", "url": "https://github.com/coarfamily-cyber/jarvis-luna",
                  "title": "coarfamily-cyber/jarvis-luna", "summary": "GitHub 저장소", "metadata": {"stars": 7}}]
        added, dups = autoreg.merge_catalog(
            catalog, cands, 12, "https://github.com/coarfamily-cyber/jarvis-luna/issues/12",
            "github-issue", "2026-12-27T18:05:00+09:00")
        self.assertEqual(len(added), 1)
        self.assertEqual(dups, [])
        self.assertTrue(autoreg.validate_catalog(catalog))
        entry = catalog["tools"][0]
        for key in ("registered_at", "title", "url", "type", "summary", "issue_number", "source"):
            self.assertIn(key, entry)
        self.assertTrue(entry["registered_at"].endswith("+09:00"))
        self.assertEqual(entry["issue_number"], 12)
        self.assertEqual(entry["source"], "github-issue")
        self.assertEqual(entry["id"], "issue-12-" + entry["id"].rsplit("-", 1)[1])
        self.assertEqual(catalog["count"], 1)
        self.assertEqual(catalog["updated_at"], "2026-12-27T18:05:00+09:00")

    def test_merge_dedupes_existing_urls(self):
        catalog = autoreg.new_catalog()
        cands = [
            {"type": "youtube", "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "title": "yt", "summary": "s"},
            {"type": "github", "url": "https://github.com/coarfamily-cyber/jarvis-luna", "title": "gh", "summary": "s"},
        ]
        added, dups = autoreg.merge_catalog(catalog, cands, 1, "", "github-issue", "2026-12-27T18:05:00+09:00")
        self.assertEqual((len(added), len(dups)), (2, 0))
        # 같은 링크가 다른 표기(youtu.be)로 다시 들어와도 중복으로 건너뛴다.
        again = [
            {"type": "youtube", "url": "https://youtu.be/dQw4w9WgXcQ", "title": "yt2", "summary": "s"},
            {"type": "github", "url": "https://github.com/coarfamily-cyber/jarvis-luna/", "title": "gh2", "summary": "s"},
        ]
        added2, dups2 = autoreg.merge_catalog(catalog, again, 2, "", "github-issue", "2026-12-27T18:06:00+09:00")
        self.assertEqual(len(added2), 0)
        self.assertEqual(len(dups2), 2)
        self.assertEqual(catalog["count"], 2)

    def test_validate_catalog_rejects_bad_entry(self):
        catalog = autoreg.new_catalog()
        catalog["tools"].append({
            "registered_at": "2026-12-27T18:05:00Z", "title": "t", "url": "http://insecure",
            "type": "weird", "summary": "s", "issue_number": "12", "source": "github-issue",
        })
        catalog["count"] = 1
        with self.assertRaises(ValueError):
            autoreg.validate_catalog(catalog)

    def test_write_and_reload_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog = autoreg.new_catalog()
            autoreg.merge_catalog(catalog, [{"type": "request", "url": "https://github.com/coarfamily-cyber/jarvis-luna/issues/3",
                                             "title": "요청", "summary": "요약"}],
                                  3, "", "github-issue", "2026-12-27T18:07:00+09:00")
            path = autoreg.write_catalog(tmp, catalog)
            self.assertTrue(path.exists())
            reloaded = autoreg.load_catalog(tmp)
            self.assertEqual(reloaded["count"], 1)
            self.assertEqual(reloaded["tools"][0]["issue_url"], "https://github.com/coarfamily-cyber/jarvis-luna/issues/3")


class GuardAndDryRunTests(unittest.TestCase):
    def test_dry_run_writes_nothing_and_runs_no_subprocess(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(subprocess, "run", side_effect=AssertionError("subprocess must not run in dry-run")):
                rc, out = run_main([
                    "--root", tmp, "--dry-run", "--offline-catalog",
                    "--issue-title", "요청: 등록해줘",
                    "--issue-body", "YouTube: https://youtu.be/dQw4w9WgXcQ GitHub: https://github.com/coarfamily-cyber/jarvis-luna",
                    "--issue-labels", "jarvis-auto",
                ])
            self.assertEqual(rc, 0)
            result = json.loads(out.strip().splitlines()[-1])
            self.assertEqual(result["mode"], "dry-run")
            self.assertEqual(result["candidate_count"], 2)
            self.assertEqual(result["new_count"], 2)
            self.assertEqual(result["duplicate_count"], 0)
            self.assertFalse((Path(tmp) / "data" / "registered-tools.json").exists())

    def test_dispatch_dry_run_uses_test_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = run_main(["--root", tmp, "--dry-run", "--offline-catalog"], env={
                "JARVIS_EVENT_NAME": "workflow_dispatch",
                "JARVIS_TEST_TITLE": "드라이런 제목",
                "JARVIS_TEST_BODY": "https://github.com/coarfamily-cyber/jarvis-luna",
                "JARVIS_DRY_RUN": "true",
            })
            self.assertEqual(rc, 0)
            result = json.loads(out.strip().splitlines()[-1])
            self.assertEqual(result["event"], "workflow_dispatch")
            self.assertEqual(result["mode"], "dry-run")
            self.assertEqual(result["new_count"], 1)
            self.assertEqual(result["new_entries"][0]["source"], "workflow_dispatch-dry-run")
            self.assertFalse((Path(tmp) / "data" / "registered-tools.json").exists())

    def test_author_guard_blocks_third_party_issue(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(autoreg, "fetch_json", side_effect=AssertionError("no network for foreign issue")):
                rc, out = run_main(["--root", tmp, "--offline-catalog"], env={
                    "JARVIS_EVENT_NAME": "issues",
                    "JARVIS_ISSUE_TITLE": "악성 이슈",
                    "JARVIS_ISSUE_BODY": "https://github.com/attacker/evil",
                    "JARVIS_ISSUE_NUMBER": "77",
                    "JARVIS_ISSUE_AUTHOR": "mallory",
                    "JARVIS_ISSUE_LABELS": "[]",
                })
            self.assertEqual(rc, 0)
            result = json.loads(out.strip().splitlines()[-1])
            self.assertTrue(result["skipped"])
            self.assertEqual(result["reason"], "issue_author_not_repository_owner")
            self.assertFalse((Path(tmp) / "data" / "registered-tools.json").exists())

    def test_done_label_skips_reprocessing(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = run_main(["--root", tmp, "--offline-catalog"], env={
                "JARVIS_EVENT_NAME": "issues",
                "JARVIS_ISSUE_TITLE": "이미 처리됨",
                "JARVIS_ISSUE_BODY": "https://github.com/coarfamily-cyber/jarvis-luna",
                "JARVIS_ISSUE_NUMBER": "78",
                "JARVIS_ISSUE_AUTHOR": "coarfamily-cyber",
                "JARVIS_ISSUE_LABELS": '["jarvis-auto","jarvis-done"]',
            })
            self.assertEqual(rc, 0)
            result = json.loads(out.strip().splitlines()[-1])
            self.assertTrue(result["skipped"])
            self.assertEqual(result["reason"], "already_processed_label")

    def test_unexpected_repository_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = run_main(["--root", tmp, "--dry-run", "--offline-catalog"], env={
                "JARVIS_REPO": "attacker/other-repo",
            })
            self.assertEqual(rc, 1)
            result = json.loads(out.strip().splitlines()[-1])
            self.assertEqual(result["reason"], "unexpected_repository")

    def test_shell_injection_payload_is_treated_as_plain_text(self):
        """셸 메타문자가 들어와도 실행되지 않고 글자로만 저장된다."""
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "pwned_marker"
            payload = (
                "등록해줘 $(touch " + str(marker) + ") `touch " + str(marker) + "` ; rm -rf / \"$(echo hi)\" "
                "${{ github.event.issue.body }}\n"
            )
            with mock.patch.object(subprocess, "run", side_effect=AssertionError("subprocess must not run")):
                rc, out = run_main([
                    "--root", tmp, "--offline-catalog", "--no-comment", "--no-publish",
                    "--issue-title", "요청: $(touch " + str(marker) + ")",
                    "--issue-body", payload,
                ])
            self.assertEqual(rc, 0)
            self.assertFalse(marker.exists(), "shell payload must never execute")
            catalog = json.loads((Path(tmp) / "data" / "registered-tools.json").read_text(encoding="utf-8"))
            self.assertEqual(catalog["count"], 1)
            self.assertEqual(catalog["tools"][0]["type"], "request")
            self.assertIn("$(touch", catalog["tools"][0]["title"])
            self.assertIn("$(touch", catalog["tools"][0]["summary"])
            self.assertNotIn("\n", catalog["tools"][0]["title"])

    def test_request_only_issue_registers_request_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = run_main([
                "--root", tmp, "--offline-catalog", "--no-comment", "--no-publish",
                "--issue-title", "요청: 등록해줘 사용할수있게",
                "--issue-body", "## 사용자 요청\n등록해줘 사용할수있게\n\n## 직전 맥락\n• 참조 링크: 없음",
                "--issue-number", "21",
            ], env={"JARVIS_EVENT_NAME": "issues", "JARVIS_ISSUE_AUTHOR": "coarfamily-cyber",
                    "JARVIS_ISSUE_LABELS": '["jarvis-auto"]'})
            self.assertEqual(rc, 0)
            result = json.loads(out.strip().splitlines()[-1])
            self.assertEqual(result["new_count"], 1)
            self.assertEqual(result["new_entries"][0]["type"], "request")
            self.assertEqual(result["new_entries"][0]["issue_number"], 21)
            catalog = autoreg.load_catalog(tmp)
            self.assertTrue(autoreg.validate_catalog(catalog))


def _completed(cmd, rc=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(cmd, rc, stdout, stderr)


class PublishFlowTests(unittest.TestCase):
    def _fake_run_factory(self, calls, pr_rc=0, pr_stdout="https://github.com/coarfamily-cyber/jarvis-luna/pull/99\n",
                           pr_stderr="", pr_list_stdout=""):
        def fake_run(cmd, cwd=None, env=None, timeout=90, check=False, **kwargs):
            cmd_list = list(cmd)
            captured = {"cmd": cmd_list, "cwd": cwd, "shell": None}
            calls.append(captured)
            if cmd_list[:3] == ["git", "diff", "--cached"]:
                return _completed(cmd_list, 1)
            if cmd_list[:3] == ["gh", "pr", "create"]:
                return _completed(cmd_list, pr_rc, pr_stdout, pr_stderr)
            if cmd_list[:3] == ["gh", "pr", "list"]:
                return _completed(cmd_list, 0 if pr_list_stdout else 1, pr_list_stdout, "")
            if cmd_list[:3] == ["gh", "issue", "comment"]:
                body_file = cmd_list[cmd_list.index("--body-file") + 1]
                captured["comment_body"] = Path(body_file).read_text(encoding="utf-8")
                return _completed(cmd_list, 0, "https://github.com/coarfamily-cyber/jarvis-luna/issues/7#issuecomment-1", "")
            return _completed(cmd_list, 0)
        return fake_run

    def test_full_apply_creates_branch_pr_comment_and_label_without_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            with mock.patch.object(subprocess, "run", side_effect=self._fake_run_factory(calls)):
                rc, out = run_main([
                    "--root", tmp, "--offline-catalog",
                    "--issue-title", "요청: 등록해줘 $(id)",
                    "--issue-body", "YouTube: https://www.youtube.com/watch?v=dQw4w9WgXcQ\nGitHub: https://github.com/coarfamily-cyber/jarvis-luna",
                    "--issue-number", "7", "--issue-author", "coarfamily-cyber", "--issue-labels", "jarvis-auto",
                ], env={"JARVIS_EVENT_NAME": "issues", "GITHUB_TOKEN": "dummy", "GH_TOKEN": "dummy"})
            self.assertEqual(rc, 0)
            result = json.loads(out.strip().splitlines()[-1])
            self.assertTrue(result["ok"])
            self.assertEqual(result["branch"], "auto/issue-7")
            self.assertEqual(result["pr_mode"], "created")
            self.assertEqual(result["pr_url"], "https://github.com/coarfamily-cyber/jarvis-luna/pull/99")
            self.assertTrue(result["comment_ok"])
            self.assertTrue(result["label_ok"])

            cmds = [c["cmd"] for c in calls]
            self.assertTrue(all(isinstance(cmd, list) for cmd in cmds))
            # 모든 명령이 인자 리스트로만 전달된다(셸 파싱 없음).
            flat = [" ".join(cmd) for cmd in cmds]
            self.assertTrue(any(s.startswith("git checkout -B auto/issue-7") for s in flat))
            self.assertTrue(any(s.startswith("git push origin HEAD:refs/heads/auto/issue-7") for s in flat))
            self.assertTrue(any(s.startswith("gh pr create --repo coarfamily-cyber/jarvis-luna --base main --head auto/issue-7") for s in flat))
            self.assertTrue(any(s.startswith("gh issue comment 7 ") for s in flat))
            self.assertTrue(any(s.startswith("gh issue edit 7 --repo coarfamily-cyber/jarvis-luna --add-label jarvis-done") for s in flat))
            # PR 본문 파일에는 항목·이슈 참조가 들어간다.
            pr_call = [c for c in calls if c["cmd"][:3] == ["gh", "pr", "create"]][0]
            self.assertTrue(pr_call["cmd"][-2] == "--body-file")
            # 댓글 본문에는 PR 링크·등록 항목·다음 사용법이 들어간다.
            comment = [c for c in calls if "comment_body" in c][0]["comment_body"]
            self.assertIn("https://github.com/coarfamily-cyber/jarvis-luna/pull/99", comment)
            self.assertIn("https://www.youtube.com/watch?v=dQw4w9WgXcQ", comment)
            self.assertIn("다음 사용법", comment)
            catalog = autoreg.load_catalog(tmp)
            self.assertEqual(catalog["count"], 2)
            self.assertTrue(autoreg.validate_catalog(catalog))

    def test_pr_disabled_falls_back_to_branch_compare_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            fake = self._fake_run_factory(
                calls, pr_rc=1, pr_stdout="",
                pr_stderr="GraphQL: GitHub Actions is not permitted to create or approve pull requests.")
            with mock.patch.object(subprocess, "run", side_effect=fake):
                rc, out = run_main([
                    "--root", tmp, "--offline-catalog",
                    "--issue-title", "요청: 등록해줘",
                    "--issue-body", "https://github.com/coarfamily-cyber/jarvis-luna",
                    "--issue-number", "8", "--issue-author", "coarfamily-cyber", "--issue-labels", "jarvis-auto",
                ], env={"JARVIS_EVENT_NAME": "issues"})
            self.assertEqual(rc, 0)
            result = json.loads(out.strip().splitlines()[-1])
            self.assertEqual(result["pr_mode"], "fallback")
            self.assertIn("compare/main...auto/issue-8", result["pr_url"])
            comment = [c for c in calls if "comment_body" in c][0]["comment_body"]
            self.assertIn("compare/main...auto/issue-8", comment)
            self.assertIn("수동 머지 링크", comment)

    def test_all_duplicates_comments_and_labels_without_new_pr(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog = autoreg.new_catalog()
            autoreg.merge_catalog(catalog, [{"type": "github", "url": "https://github.com/coarfamily-cyber/jarvis-luna",
                                             "title": "gh", "summary": "s"}], 1, "", "github-issue",
                                  "2026-12-27T18:05:00+09:00")
            autoreg.write_catalog(tmp, catalog)
            calls = []
            with mock.patch.object(subprocess, "run", side_effect=self._fake_run_factory(calls)):
                rc, out = run_main([
                    "--root", tmp, "--offline-catalog",
                    "--issue-title", "요청: 다시 등록",
                    "--issue-body", "https://github.com/coarfamily-cyber/jarvis-luna",
                    "--issue-number", "9", "--issue-author", "coarfamily-cyber", "--issue-labels", "jarvis-auto",
                ], env={"JARVIS_EVENT_NAME": "issues"})
            self.assertEqual(rc, 0)
            result = json.loads(out.strip().splitlines()[-1])
            self.assertEqual(result["new_count"], 0)
            self.assertEqual(result["duplicate_count"], 1)
            cmds = [" ".join(c["cmd"]) for c in calls]
            self.assertFalse(any(s.startswith("gh pr create") for s in cmds))
            self.assertTrue(any(s.startswith("gh issue comment 9 ") for s in cmds))
            self.assertTrue(any(s.startswith("gh issue edit 9 ") and "jarvis-done" in s for s in cmds))
            comment = [c for c in calls if "comment_body" in c][0]["comment_body"]
            self.assertIn("중복 건너뜀", comment)

    def test_run_cmd_never_uses_shell(self):
        captured = {}

        def fake_run(cmd, cwd=None, env=None, timeout=90, check=False, **kwargs):
            captured["cmd"] = cmd
            return _completed(list(cmd), 0, "ok", "")

        with mock.patch.object(subprocess, "run", side_effect=fake_run) as patched:
            rc, out, err = autoreg.run_cmd(["git", "status"], cwd=".")
        self.assertEqual(rc, 0)
        kwargs = patched.call_args.kwargs
        self.assertNotIn("shell", kwargs)
        self.assertIsInstance(captured["cmd"], list)


class WorkflowYamlGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW_PATH.read_text(encoding="utf-8")
        cls.lines = cls.text.splitlines()

    def test_triggers_issues_and_workflow_dispatch(self):
        self.assertIn("name: JARVIS LUNA Issue Auto-Register", self.text)
        self.assertIn("issues:", self.text)
        self.assertIn("types: [opened, labeled]", self.text)
        self.assertIn("workflow_dispatch:", self.text)
        self.assertIn("dry_run:", self.text)

    def test_owner_only_guard_present(self):
        self.assertIn("github.event.issue.user.login == github.repository_owner", self.text)
        self.assertIn("github.event_name == 'workflow_dispatch' && github.actor == github.repository_owner", self.text)
        self.assertIn("github.repository == 'coarfamily-cyber/jarvis-luna'", self.text)
        self.assertIn("github.repository_id == '1431541717'", self.text)

    def test_minimal_permissions_and_no_secrets(self):
        self.assertIn("permissions: {}", self.text)
        self.assertIn("contents: write", self.text)
        self.assertIn("issues: write", self.text)
        self.assertIn("pull-requests: write", self.text)
        self.assertNotIn("secrets.", self.text)
        self.assertNotIn("pull_request_target", self.text)
        self.assertNotIn("shell: true", self.text.lower())

    def test_no_event_expressions_inside_run_blocks(self):
        """run: 스텝 본문에 ${{ }} 보간이 단 한 줄도 없어야 한다(셸 인젝션 차단)."""
        in_run_block = False
        run_indent = -1
        offenders = []
        for idx, line in enumerate(self.lines, 1):
            stripped = line.strip()
            indent = len(line) - len(line.lstrip(" "))
            if in_run_block:
                if stripped and indent <= run_indent:
                    in_run_block = False
            if not in_run_block and stripped.startswith("run:"):
                if "${{" in stripped:
                    offenders.append((idx, stripped))
                if stripped in ("run: |", "run: >", "run: |-", "run: >-"):
                    in_run_block = True
                    run_indent = indent
            elif in_run_block and "${{" in line:
                offenders.append((idx, stripped))
        self.assertEqual(offenders, [], f"run block interpolation found: {offenders}")

    def test_actions_pinned_to_full_sha(self):
        uses = [line.split("uses:", 1)[1].strip() for line in self.lines if line.strip().startswith("uses:")]
        self.assertGreaterEqual(len(uses), 2)
        for use in uses:
            self.assertRegex(use, r"^[^@\s]+@[0-9a-f]{40}$")
        self.assertIn("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", uses)
        self.assertIn("actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97", uses)

    def test_concurrency_and_done_label_loop_guard_present(self):
        self.assertIn("concurrency:", self.text)
        self.assertIn("cancel-in-progress: false", self.text)
        self.assertIn("jarvis-auto", self.text)
        script = (SCRIPTS_DIR / "jarvis_issue_autoregister.py").read_text(encoding="utf-8")
        self.assertIn("LABEL_DONE = \"jarvis-done\"", script)
        self.assertIn("LABEL_AUTO = \"jarvis-auto\"", script)
        self.assertIn("shell=True", script)  # docstring 경고 문구에만 존재
        self.assertNotIn("shell=True)", script)
        self.assertNotIn("shell=True,", script)


if __name__ == "__main__":
    unittest.main()
