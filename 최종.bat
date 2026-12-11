@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo 🐕 최종 배경 제거
echo.
python final_cleanup.py
echo.
pause
