#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from PIL import Image
import numpy as np
import os
from pathlib import Path

# H-7: 하드코딩 Windows 절대경로 제거. 파일 위치 기준으로 저장소 루트를 구한다.
REPO_PATH = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent)

# 이미지 경로
mascot_path = REPO_PATH / "images" / "mascot-main.png"

# H-7: 참조 파일이 저장소에 없으면(현재 images/mascot-main.png 없음)
# Image.open 크래시 대신 명확한 메시지로 중단한다.
if not mascot_path.exists():
    print(f"❌ 마스코트 이미지 없음: {mascot_path}")
    raise SystemExit(1)

print("🐕 배경 제거 처리 중...")

try:
    # 이미지 로드
    img = Image.open(mascot_path)
    print(f"✅ 로드 - 모드: {img.mode}, 크기: {img.size}")

    # RGBA로 변환
    img = img.convert('RGBA')

    # NumPy 배열로 변환
    data = np.array(img)

    # 흰색 배경 감지 (R>200, G>200, B>200)
    white_mask = (data[:,:,0] > 200) & (data[:,:,1] > 200) & (data[:,:,2] > 200)

    # 알파 채널 투명화
    data[white_mask, 3] = 0

    # 이미지로 변환 후 저장
    result = Image.fromarray(data, 'RGBA')
    result.save(mascot_path, 'PNG')

    print(f"✨ 완료!")
    print(f"📊 {np.sum(white_mask):,}개 픽셀 투명화됨")
    print(f"📁 저장됨: {mascot_path}")

    # 처리된 이미지 확인
    img_check = Image.open(mascot_path)
    data_check = np.array(img_check)
    transparent_pixels = np.sum(data_check[:,:,3] == 0)
    total_pixels = data_check.shape[0] * data_check.shape[1]
    transparency_percent = (transparent_pixels / total_pixels) * 100

    print(f"\n처리된 이미지 정보:")
    print(f"  - 투명한 픽셀: {transparent_pixels:,}개 ({transparency_percent:.1f}%)")
    print(f"  - 불투명한 픽셀: {total_pixels - transparent_pixels:,}개 ({100-transparency_percent:.1f}%)")

except Exception as e:
    print(f"❌ 오류: {e}")
    import traceback
    traceback.print_exc()
