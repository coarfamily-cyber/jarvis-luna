#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
from pathlib import Path
from PIL import Image

# H-7: 하드코딩 Windows 경로를 파일 위치 기준으로 교체한다.
REPO_PATH = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent)
path = REPO_PATH / "images" / "mascot-main.png"

# H-7: 이미지 파일이 없으면 open() 크래시 대신 명확히 알리고 중단한다.
if not path.exists():
    print(f"❌ 이미지 파일 없음: {path}")
    sys.exit(1)

# 이미지 열기
img = Image.open(path)

# 이미지를 RGBA로 변환 (투명도 채널 추가)
img = img.convert('RGBA')

# 픽셀 데이터를 리스트로 변환
pixdata = img.getdata()

# 새로운 픽셀 데이터 리스트
newdata = []

# 각 픽셀 처리
for item in pixdata:
    # RGB 값 확인
    if len(item) == 4:
        r, g, b, a = item
    else:
        r, g, b = item[:3]
        a = 255

    # 흰색(R,G,B > 240) 감지 및 투명화
    if r > 240 and g > 240 and b > 240:
        newdata.append((r, g, b, 0))
    else:
        newdata.append((r, g, b, a))

# 새 이미지에 픽셀 데이터 설정
img.putdata(newdata)

# PNG로 저장 (투명도 유지)
img.save(path, 'PNG')

print("완료!")
