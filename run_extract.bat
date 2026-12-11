@echo off
cd /d "%~dp0"
if not exist "extract_and_copy.py" (
    echo ❌ 파일을 찾을 수 없습니다: extract_and_copy.py
    pause
    exit /b 1
)
python extract_and_copy.py
pause
