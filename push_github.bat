@echo off
REM Obsidian 실시간 동기화 함수 추가 후 GitHub에 푸시하는 배치 파일
cd /d "%~dp0"
python git_push.py
pause
