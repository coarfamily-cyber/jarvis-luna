#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
JARVIS 자동 Git Push 스크립트
작업: index.html을 kms에서 jarvis-agi-repo로 복사 후 GitHub에 푸시
"""

import shutil
import subprocess
import shlex
import os
import sys
from pathlib import Path

# H-7: 하드코딩 Windows 절대경로 제거. 파일 위치 기준으로 저장소 루트를 구한다.
REPO_PATH = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent)
# jarvis-agi-repo는 이 저장소와 같은 부모 폴더에 있는 별도 저장소
PAGES_REPO = REPO_PATH.parent / "jarvis-agi-repo"


def run_command(cmd, description):
    """명령 실행 및 상태 출력 (셸을 거치지 않고 인자 리스트로 실행)"""
    argv = shlex.split(cmd) if isinstance(cmd, str) else list(cmd)
    try:
        print(f"⏳ {description}...")
        result = subprocess.run(argv, shell=False, cwd=PAGES_REPO,
                              capture_output=True, text=True, encoding='utf-8')

        if result.returncode == 0:
            print(f"✅ {description} 완료")
            if result.stdout:
                print(f"   출력: {result.stdout.strip()[:100]}")
            return True
        else:
            print(f"❌ {description} 실패")
            if result.stderr:
                print(f"   에러: {result.stderr.strip()[:100]}")
            return False
    except Exception as e:
        print(f"❌ {description} 중 오류: {str(e)}")
        return False

def main():
    print("=" * 60)
    print("🤖 JARVIS 자동 Git Push 시작!")
    print("=" * 60)

    # 1. 파일 복사
    # H-7: 참조 파일이 없으면 복사·git 단계 전에 명확한 메시지로 중단한다.
    src = REPO_PATH / "index.html"
    dst = PAGES_REPO / "index.html"
    if not src.exists():
        print(f"❌ 원본 파일 없음: {src}")
        return False
    if not PAGES_REPO.exists():
        print(f"❌ 대상 저장소 없음: {PAGES_REPO}")
        return False
    try:
        shutil.copy2(src, dst)
        print("✅ index.html 파일 복사 완료")
    except Exception as e:
        print(f"❌ 파일 복사 실패: {str(e)}")
        return False

    # 2. Git Add
    if not run_command("git add index.html", "git add"):
        return False

    # 3. Git Commit
    if not run_command('git commit -m "🎨 Fix: 박스창 고정, 이미지는 cover로 꽉 채우기"', "git commit"):
        return False

    # 4. Git Push
    if not run_command("git push origin main", "git push"):
        return False

    print("=" * 60)
    print("🎉 모든 작업 완료! GitHub에 배포되었습니다!")
    print("=" * 60)
    return True

if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
