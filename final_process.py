#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# 배경 투명화 처리 최종 버전
import os
import sys
from pathlib import Path
from PIL import Image
import numpy as np

# H-7: 하드코딩 Windows 경로를 파일 위치 기준으로 교체한다.
REPO_PATH = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent)
mascot_path = REPO_PATH / "images" / "mascot-main.png"

# H-7: 이미지 파일이 없으면 open() 크래시 대신 명확히 알리고 중단한다.
if not mascot_path.exists():
    print(f"❌ 이미지 파일 없음: {mascot_path}")
    sys.exit(1)

# 이미지 로드
img = Image.open(mascot_path)
img_rgba = img.convert('RGBA')
data = np.array(img_rgba)

# 흰색 배경 감지 및 투명화
white_pixels = (data[:,:,0] > 200) & (data[:,:,1] > 200) & (data[:,:,2] > 200)
data[white_pixels, 3] = 0

# 저장
result = Image.fromarray(data, 'RGBA')
result.save(mascot_path, 'PNG')

print("배경 투명화 완료!")
