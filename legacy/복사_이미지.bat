@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo 🐕 자비스 - 업로드된 이미지를 복사하는 중...
echo.
python 복사_이미지.py
echo.
pause
