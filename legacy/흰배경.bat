@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo 🐕 배경을 전부 흰색으로 변경
echo.
python white_background.py
echo.
pause
