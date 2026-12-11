@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo 🐕 자비스 - mascot-1.png를 사용해서 1.png~16.png 생성
echo.
python 이미지재생성.py
echo.
pause
