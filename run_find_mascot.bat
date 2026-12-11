@echo off
chcp 65001 >nul
cd /d "%~dp0"
python find_and_copy_mascot.py
pause
