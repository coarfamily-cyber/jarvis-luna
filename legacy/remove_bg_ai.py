#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
from pathlib import Path

# rembg 설치 확인
try:
    from rembg import remove
    from PIL import Image
    import io
except ImportError:
    # 의존성은 requirements.txt로 관리한다. 코드에서 pip install을 실행하지 않는다.
    # requirements.txt에 rembg, pillow를 추가한 뒤 pip install -r requirements.txt로 설치할 것.
    print("❌ rembg 또는 pillow가 설치되지 않았습니다.")
    print("   requirements.txt에 rembg, pillow를 추가한 뒤")
    print("   pip install -r requirements.txt 로 설치하고 다시 실행하세요.")
    sys.exit(1)

# H-7: 하드코딩된 Windows 절대경로를 저장소 루트 기준으로 바꾼다.
# legacy/ 안에 있으므로 parent.parent가 저장소 루트다.
base_dir = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent.parent)
images_dir = os.path.join(base_dir, "images")

print("🐕 AI 기반 배경 제거 시작...\n")

# 1.png ~ 16.png 처리
for i in range(1, 17):
    image_path = os.path.join(images_dir, f"{i}.png")

    if not os.path.exists(image_path):
        print(f"❌ {i}.png 없음")
        continue

    try:
        print(f"🔄 {i}.png 처리 중...")

        # 이미지 로드
        input_img = Image.open(image_path)

        # rembg로 배경 제거
        output_img = remove(input_img)

        # RGBA로 변환 후 저장 (원본 제자리 덮어쓰기 금지: 임시 파일 후 교체)
        if output_img.mode != 'RGBA':
            output_img = output_img.convert('RGBA')

        tmp_path = image_path + ".tmp.png"
        output_img.save(tmp_path, 'PNG')
        os.replace(tmp_path, image_path)
        print(f"✅ {i}.png 완료!\n")

    except Exception as e:
        print(f"❌ {i}.png 오류: {e}\n")

print("=" * 50)
print("✨ 모든 이미지 배경 제거 완료!")
print("=" * 50)
