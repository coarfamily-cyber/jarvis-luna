#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import shutil
import os
from pathlib import Path

# 경로 설정
# H-7: 하드코딩된 경로를 이식성 있게 바꾼다.
# uploads_dir은 일회성 Claude 세션 UUID 경로라 어떤 머신에서도 재현이 안 된다.
# 환경변수 JARVIS_UPLOADS_DIR로 지정하거나, 기본값은 저장소 루트 아래 uploads/다.
uploads_dir = Path(os.environ.get("JARVIS_UPLOADS_DIR") or Path(__file__).resolve().parent.parent / "uploads")
images_dir = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent.parent) / "images"

# H-7: 원본 폴더가 없으면 파일마다 "없음"만 찍고 "완료"로 끝내는 대신
# 명확한 메시지를 남기고 종료한다.
if not uploads_dir.is_dir():
    print(f"❌ 업로드 폴더 없음: {uploads_dir}")
    print("   환경변수 JARVIS_UPLOADS_DIR에 업로드 폴더를 지정하세요.")
    raise SystemExit(1)
images_dir.mkdir(parents=True, exist_ok=True)

print("🐕 업로드된 이미지 복사 시작\n")

# 1.png ~ 16.png 복사
for i in range(1, 17):
    src = os.path.join(uploads_dir, f"{i}.png")
    dst = os.path.join(images_dir, f"{i}.png")

    if os.path.exists(src):
        try:
            shutil.copy2(src, dst)
            print(f"✅ {i}.png 복사 완료")
        except Exception as e:
            print(f"❌ {i}.png 복사 실패: {e}")
    else:
        print(f"⚠️  {i}.png 없음 (uploads)")

print("\n" + "=" * 60)
print("✨ 모든 이미지 복사 완료!")
print("=" * 60)
print("\nlocalhost:8000 새로고침하세요! (Ctrl+Shift+Delete 후)")
