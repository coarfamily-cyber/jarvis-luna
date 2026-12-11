#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import shutil
import os
from pathlib import Path

# H-7: 하드코딩된 Windows 절대경로를 저장소 루트 기준으로 바꾼다.
# legacy/ 안에 있으므로 parent.parent가 저장소 루트다.
# (포즈 복사 동작 자체는 건드리지 않는다.)
base_dir = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent.parent)
images_dir = os.path.join(base_dir, "images")

print("🐕 자비스 - mascot-1.png를 사용해서 1.png ~ 16.png 생성\n")

# mascot-1.png를 1.png로 복사
src = os.path.join(images_dir, "mascot-1.png")

if not os.path.exists(src):
    print(f"❌ mascot-1.png 없음")
else:
    # 1.png ~ 16.png 생성
    for i in range(1, 17):
        dst = os.path.join(images_dir, f"{i}.png")
        try:
            shutil.copy2(src, dst)
            print(f"✅ {i}.png 생성 완료")
        except Exception as e:
            print(f"❌ {i}.png 생성 실패: {e}")

print("\n" + "=" * 60)
print("✨ 이미지 생성 완료!")
print("=" * 60)
print("\nlocalhost:5000 새로고침! (Ctrl+Shift+Delete 후 F5)")
