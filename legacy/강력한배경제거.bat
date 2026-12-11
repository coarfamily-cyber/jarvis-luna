@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo 🐕 자비스 - 강력한 배경 제거 (OpenCV 기반)
echo.
python 강력한_배경제거.py
echo.
pause
