@echo off
chcp 65001 > nul
REM H-7: 저장소 경로는 스크립트 자신의 위치(%~dp0)로 구한다. 하드코딩 절대경로 금지.
cd /d "%~dp0"
echo.
echo ========================================
echo 🔧 Git 상태 복구 중...
echo ========================================
echo.
echo [1/4] Merge 충돌 해제...
git merge --abort
echo [2/4] 로컬 상태 초기화...
git reset --hard HEAD
echo [3/4] 원격 변경사항 동기화...
git pull origin main
echo [4/4] 로컬 변경사항 업로드...
git push origin main
echo.
echo ========================================
echo ✅ 모든 작업 완료!
echo ========================================
pause
