@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 2.jpg를 2.png로 변경 중...
python rename_2_jpg_to_png.py
pause
