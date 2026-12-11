# -*- coding: utf-8 -*-
"""JARVIS AUTO DEPLOY - commit, push to origin/main, verify remote"""
import os, subprocess, json, datetime, urllib.request, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
MSG = os.environ.get("JARVIS_MSG") or "JARVIS: cumulative ledger for records/notes/links"
R = {"time": datetime.datetime.now().isoformat(), "steps": []}


def run(*args):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    R["steps"].append({"cmd": " ".join(args), "rc": p.returncode,
                       "out": (p.stdout or "")[-600:], "err": (p.stderr or "")[-600:]})
    return p


def fail(msg):
    """H-2: 실패한 단계에서 중단한다. deploy_result.json에 FAILED를 남긴다."""
    R["error"] = msg
    R["SUCCESS"] = False
    with open(os.path.join(ROOT, "deploy_result.json"), "w", encoding="utf-8") as f:
        json.dump(R, f, ensure_ascii=False, indent=2)
    print("FAILED")
    raise SystemExit(1)


add = run("git", "add", "-A")
if add.returncode != 0:
    fail("git add 실패")
commit = run("git", "commit", "-m", MSG)
if commit.returncode != 0 and "nothing to commit" not in (commit.stdout or "") + (commit.stderr or ""):
    fail("git commit 실패")
fetch = run("git", "fetch", "origin", "main")
if fetch.returncode != 0:
    fail("git fetch 실패")
merge = run("git", "merge", "--no-edit", "origin/main")
if merge.returncode != 0:
    # H-2: merge 실패(충돌 포함) 시 push를 시도하지 않는다.
    fail("git merge 실패(충돌 가능): push를 시도하지 않음")
push = run("git", "push", "origin", "HEAD:main")
if push.returncode != 0:
    fail("git push 실패")
run("git", "fetch", "origin", "main")

R["push_returncode"] = push.returncode
R["branch"] = run("git", "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
R["local_head"] = run("git", "rev-parse", "HEAD").stdout.strip()
R["remote_head"] = run("git", "rev-parse", "origin/main").stdout.strip()
R["status"] = run("git", "status", "--short", "-b").stdout[:600]

try:
    u = "https://raw.githubusercontent.com/coar0000-wq/jarvis-luna/%s/index.html" % R["local_head"]
    html = urllib.request.urlopen(u, timeout=30).read().decode("utf-8", "replace")
    R["remote_has_hero_bg"] = "hero-bg.jpg" in html
    R["remote_reads_runtime_json"] = "data/dashboard_runtime.json" in html
    R["remote_canvas_removed"] = "knowledge-graph" not in html
    R["remote_broken_glyphs"] = html.count("�")
except Exception as e:
    R["remote_check_error"] = str(e)

R["SUCCESS"] = (R.get("push_returncode") == 0
                and R.get("branch") == "main"
                and R.get("local_head") == R.get("remote_head")
                and R.get("remote_has_hero_bg") is True
                and R.get("remote_reads_runtime_json") is True
                and R.get("remote_broken_glyphs") == 0)

with open(os.path.join(ROOT, "deploy_result.json"), "w", encoding="utf-8") as f:
    json.dump(R, f, ensure_ascii=False, indent=2)
print("SUCCESS" if R["SUCCESS"] else "FAILED")
