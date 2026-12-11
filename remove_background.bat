@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "remove_white_background.py" (
    echo ❌ 파일을 찾을 수 없습니다: remove_white_background.py
    pause
    exit /b 1
)
echo 🐕 이미지 배경 제거 중...
python remove_white_background.py
pause
