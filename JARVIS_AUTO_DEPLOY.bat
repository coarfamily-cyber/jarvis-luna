@echo off
REM H-7: 저장소 경로는 스크립트 자신의 위치(%~dp0)로 구한다. 하드코딩 절대경로 금지.
set "REPO=%~dp0"
set JARVIS_MSG=JARVIS: cumulative ledger for records/notes/links - show 기존 + 신규
cd /d "%REPO%"
python "%REPO%scripts\generate_dashboard_runtime.py" >"%TEMP%\jarvis_runtime.log" 2>&1
python "%REPO%JARVIS_AUTO_DEPLOY.py" >"%TEMP%\jarvis_deploy.log" 2>&1
