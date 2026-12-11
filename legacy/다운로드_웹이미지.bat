@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo 🐕 자비스 - Stuffed Dog Digital에서 이미지 다운로드 중...
echo.
python 다운로드_웹이미지.py
echo.
pause
