@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo 🤖 자비스 - 이미지 파일 검증
echo.
python verify_images.py
echo.
pause
