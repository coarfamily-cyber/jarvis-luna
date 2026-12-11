#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
from pathlib import Path
from PIL import Image

# H-7: 하드코딩 Windows 절대경로 제거. 파일 위치 기준으로 저장소 루트를 구한다.
REPO_PATH = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent)
mascot_path = REPO_PATH / "images" / "mascot-main.png"

# H-7: 참조 파일이 저장소에 없으면(현재 images/mascot-main.png 없음)
# Image.open 크래시 대신 명확한 메시지로 중단한다.
if not mascot_path.exists():
    print(f"❌ 마스코트 이미지 없음: {mascot_path}")
    raise SystemExit(1)

img = Image.open(mascot_path)
img = img.convert('RGBA')

pixels = img.load()
width, height = img.size
transparent_count = 0

for y in range(height):
    for x in range(width):
        r, g, b, a = pixels[x, y]
        if r > 200 and g > 200 and b > 200:
            pixels[x, y] = (r, g, b, 0)
            transparent_count += 1

img.save(mascot_path, 'PNG')
print(f"처리 완료! {transparent_count} 픽셀 투명화됨")
