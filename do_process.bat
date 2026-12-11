@echo off
chcp 65001 > nul
REM H-7: 저장소 경로는 스크립트 자신의 위치(%~dp0)로 구한다. 하드코딩 절대경로 금지.
cd /d "%~dp0"
python.exe inline_process.py
pause
