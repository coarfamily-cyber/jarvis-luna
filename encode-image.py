#!/usr/bin/env python3
import base64
import os
import sys
from pathlib import Path

# H-7: 구 경로는 특정 머신의 Claude 세션 UUID 경로라 다른 머신에서 재현 불가.
# 저장소의 images/111.jpg를 기본값으로 쓰고, 필요하면 첫 인자로 경로를 받는다.
REPO_PATH = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent)
image_path = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO_PATH / "images" / "111.jpg"

# H-7: 이미지 파일이 없으면 open() 크래시 대신 명확히 알리고 중단한다.
if not image_path.exists():
    print(f"❌ 이미지 파일 없음: {image_path}")
    sys.exit(1)

try:
    with open(image_path, 'rb') as f:
        image_data = f.read()
        base64_str = base64.b64encode(image_data).decode('utf-8')

    # 결과 출력
    data_uri = f"data:image/jpeg;base64,{base64_str}"

    print("✅ Image encoded successfully!")
    print(f"Length: {len(base64_str)} characters")
    print(f"\nData URI (first 100 chars):")
    print(data_uri[:100] + "...")

    # 전체 data URI를 파일에 저장
    with open(REPO_PATH / "image-base64.txt", 'w') as f:
        f.write(data_uri)

    print("\n✅ Full data URI saved to image-base64.txt")
    print(f"Ready to use in HTML!")

except Exception as e:
    print(f"❌ Error: {e}")
    sys.exit(1)
