@echo off
REM H-7: 저장소 경로는 스크립트 자신의 위치(%~dp0)로 구한다. 하드코딩 절대경로 금지.
set "REPO=%~dp0"
cd /d "%REPO%"
python "%REPO%scripts\repair_conflicts.py" >"%TEMP%\jarvis_repair.log" 2>&1
