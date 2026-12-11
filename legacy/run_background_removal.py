from PIL import Image
import os
from pathlib import Path

# H-7: 하드코딩된 Windows 절대경로를 저장소 루트 기준으로 바꾼다.
IMAGE_PATH = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent.parent) / "images" / "mascot-main.png"

if not os.path.exists(IMAGE_PATH):
    print(f'❌ 파일 없음: {IMAGE_PATH}')
    raise SystemExit(1)

img = Image.open(IMAGE_PATH)
img_rgba = img.convert('RGBA')
pixels = img_rgba.getdata()
# *a는 리스트이므로 알파는 a[0]으로 꺼낸다.
# 기존 (r, g, b, a if len(p)==4 else 255)는 흰색 아닌 첫 픽셀에서
# (r, g, b, [alpha]) 튜플이 되어 putdata()가 크래시했다.
new_data = [(r, g, b, 0) if r > 240 and g > 240 and b > 240 else (r, g, b, a[0] if len(p) == 4 else 255) for p in pixels for r, g, b, *a in [p]]
img_rgba.putdata(new_data)
# 원본 제자리 덮어쓰기 금지: 임시 파일에 저장 후 교체한다.
# (IMAGE_PATH가 Path라 문자열 덧셈 대신 f-string으로 만든다.)
tmp_path = f"{IMAGE_PATH}.tmp.png"
img_rgba.save(tmp_path, 'PNG')
os.replace(tmp_path, IMAGE_PATH)
print('완료!')
