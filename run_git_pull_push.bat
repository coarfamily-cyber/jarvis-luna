@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo.
echo ========================================
echo 🚀 JARVIS: Git Pull + Push 실행 중...
echo ========================================
echo.
git pull origin main
echo.
git push origin main
echo.
echo ========================================
echo 🎉 배포 완료!
echo ========================================
pause
