@echo off
set PYTHONUTF8=1
cd /d "%~dp0.."
python scripts/obsidian_realtime_sync.py > sync_log.txt 2>&1
