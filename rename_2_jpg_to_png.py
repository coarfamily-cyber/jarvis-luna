#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import shutil
from pathlib import Path

# H-7: 하드코딩 Windows 절대경로 제거. 파일 위치 기준으로 저장소 루트를 구한다.
REPO_PATH = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent)
images_dir = REPO_PATH / "images"
source = os.path.join(images_dir, "2.jpg")
target = os.path.join(images_dir, "2.png")

if os.path.exists(source):
    shutil.move(source, target)
    print(f"✅ 완료: 2.jpg → 2.png로 변경되었습니다!")
else:
    print(f"❌ 오류: 2.jpg 파일을 찾을 수 없습니다")
