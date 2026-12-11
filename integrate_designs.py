#!/usr/bin/env python3
"""
Stuffed Dog Digital 디자인을 JARVIS LUNA에 통합
"""
import zipfile
import os
from datetime import datetime
from pathlib import Path

# H-7: 하드코딩 Windows 절대경로 제거. 파일 위치 기준으로 저장소 루트를 구한다.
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

# 1. ZIP 파일 추출
print("=" * 70)
print("📦 ZIP 파일 추출 중...")
print("=" * 70)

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
            print(f"✅ {zip_name}")
        except FileNotFoundError:
            print(f"❌ {zip_name}: ZIP 파일을 찾을 수 없음")
        except zipfile.BadZipFile as e:
            print(f"❌ {zip_name}: 손상된 ZIP: {e}")
        except ValueError as e:
            print(f"❌ {zip_name}: {e}")
        except Exception as e:
            print(f"❌ {zip_name}: {e}")

# 2. 폴더 구조 분석
print("\n" + "=" * 70)
print("📋 폴더 구조 분석")
print("=" * 70)

for folder_name in ["stuffed-dog-digital-clone", "stuffed-dog-digital-1to1-style-v2"]:
    folder_path = os.path.join(base_dir, folder_name)

    if os.path.exists(folder_path):
        print(f"\n📂 {folder_name}/")

        for root, dirs, files in os.walk(folder_path):
            level = root.replace(folder_path, '').count(os.sep)
            indent = "  " * (level + 1)

            # 폴더 출력
            for dir_name in sorted(dirs):
                print(f"{indent}📁 {dir_name}/")

            # 파일 출력
            for file_name in sorted(files):
                file_path = os.path.join(root, file_name)
                file_size = os.path.getsize(file_path)

                if file_name.endswith(('.html', '.css', '.js', '.json', '.md')):
                    icon = "🌐" if file_name.endswith('.html') else "🎨" if file_name.endswith('.css') else "⚙️"
                    print(f"{indent}{icon} {file_name} ({file_size:,}B)")

print("\n✨ 분석 완료!")
print(f"\n💡 다음 단계: 각 프로젝트의 index.html과 스타일을 검토하세요.")
