#!/usr/bin/env python3
"""
Stuffed Dog Digital 디자인 자동 통합
"""
import zipfile
import os
import re
from datetime import datetime
from pathlib import Path

# H-7: 하드코딩 Windows 경로를 파일 위치 기준으로 교체한다.
base_dir = Path(os.environ.get("JARVIS_REPO_PATH") or Path(__file__).resolve().parent)


def safe_extract(zip_file, extract_dir):
    """Zip Slip 방지: 모든 멤버 경로가 extract_dir 안에 있는지 검사한 뒤 추출한다."""
    base = os.path.realpath(extract_dir)
    for member in zip_file.infolist():
        target = os.path.realpath(os.path.join(base, member.filename))
        if os.path.commonpath([base, target]) != base:
            raise ValueError(f"ZIP 멤버 경로 이탈: {member.filename}")
        zip_file.extract(member, extract_dir)


def backup_dir(path):
    """삭제 대신 타임스탬프 백업 이름으로 이동한다. 실패하면 False를 반환한다."""
    if not os.path.exists(path):
        return True
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = f"{path}.bak-{stamp}"
    try:
        os.rename(path, backup_path)
    except OSError as e:
        print(f"⚠️ 백업 실패({path} -> {backup_path}): {e}")
        return False
    print(f"📦 기존 폴더 백업: {backup_path}")
    return True

# Step 1: ZIP 파일 추출
print("=" * 80)
print("🔄 Step 1: ZIP 파일 압축 해제")
print("=" * 80)

for zip_name in ["stuffed-dog-digital-clone.zip", "stuffed-dog-digital-1to1-style-v2.zip"]:
    zip_path = os.path.join(base_dir, zip_name)
    extract_dir = os.path.join(base_dir, zip_name.replace('.zip', ''))

    if os.path.exists(zip_path):
        if not backup_dir(extract_dir):
            print(f"⏭️ {zip_name}: 기존 폴더 백업 실패로 추출 중단")
            continue

        try:
            with zipfile.ZipFile(zip_path, 'r') as z:
                safe_extract(z, extract_dir)
        except FileNotFoundError:
            print(f"❌ {zip_name}: ZIP 파일을 찾을 수 없음")
            continue
        except zipfile.BadZipFile as e:
            print(f"❌ {zip_name}: 손상된 ZIP: {e}")
            continue
        except ValueError as e:
            print(f"❌ {zip_name}: {e}")
            continue
        print(f"✅ {zip_name}")
    else:
        # H-7: ZIP이 없으면 조용히 넘어가지 않고 명확히 알린다.
        print(f"⏭️ {zip_name}: ZIP 파일 없음 — 건너뜁니다.")

# Step 2: 주요 파일 찾기
print("\n" + "=" * 80)
print("🔍 Step 2: 주요 파일 분석")
print("=" * 80)

def find_html_css(directory):
    """HTML과 CSS 파일 찾기"""
    html_files = []
    css_files = []

    for root, dirs, files in os.walk(directory):
        for file in files:
            if file.endswith('.html'):
                html_files.append(os.path.join(root, file))
            elif file.endswith('.css'):
                css_files.append(os.path.join(root, file))

    return html_files, css_files

designs = {}

for project in ["stuffed-dog-digital-clone", "stuffed-dog-digital-1to1-style-v2"]:
    project_path = os.path.join(base_dir, project)

    if os.path.exists(project_path):
        html_files, css_files = find_html_css(project_path)
        designs[project] = {
            'html': html_files,
            'css': css_files,
            'path': project_path
        }
        print(f"\n📁 {project}:")
        print(f"  HTML: {len(html_files)} 파일")
        print(f"  CSS: {len(css_files)} 파일")

# Step 3: 색상 팔레트 추출
print("\n" + "=" * 80)
print("🎨 Step 3: 색상 팔레트 분석")
print("=" * 80)

def extract_colors(css_content):
    """CSS에서 색상 추출"""
    color_pattern = r'#[0-9a-fA-F]{6}|rgb\([^)]+\)|rgba\([^)]+\)'
    colors = set(re.findall(color_pattern, css_content))
    return colors

all_colors = {}

for project_name, project_data in designs.items():
    project_colors = set()

    for css_file in project_data['css']:
        try:
            with open(css_file, 'r', encoding='utf-8') as f:
                content = f.read()
                colors = extract_colors(content)
                project_colors.update(colors)
        except:
            pass

    all_colors[project_name] = list(project_colors)[:10]  # 상위 10개
    print(f"\n{project_name}:")
    for color in all_colors[project_name]:
        print(f"  • {color}")

# Step 4: 현재 JARVIS 색상
print("\n" + "=" * 80)
print("🎯 Step 4: JARVIS LUNA 현재 설정")
print("=" * 80)

jarvis_colors = {
    'bg-dark': '#0a0e27',
    'bg-darker': '#050810',
    'color-primary': '#64e5ff',
    'color-accent': '#ff6b35',
    'text': '#ffffff',
    'text-muted': '#888888'
}

print("\n현재 색상:")
for key, color in jarvis_colors.items():
    print(f"  {key}: {color}")

print("\n✨ 분석 완료!")
print("\n💡 다음: index.html 업데이트 준비...")
