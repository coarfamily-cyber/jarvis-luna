@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "analyze_image.py" (
    echo ❌ 파일을 찾을 수 없습니다: analyze_image.py
    pause
    exit /b 1
)
echo.
echo 🔍 이미지 배경 색상 분석 중...
echo.
python analyze_image.py
echo.
pause
