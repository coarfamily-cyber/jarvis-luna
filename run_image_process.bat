@echo off
cd /d "%~dp0"
if not exist "process_image_now.py" (
    echo ❌ 파일을 찾을 수 없습니다: process_image_now.py
    pause
    exit /b 1
)
python process_image_now.py
pause
