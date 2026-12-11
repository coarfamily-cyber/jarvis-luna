@echo off
chcp 65001 >nul
REM H-7: 저장소 경로는 스크립트 자신의 위치(%~dp0)로 구한다. 하드코딩 절대경로 금지.
cd /d "%~dp0"

echo 🚀 JARVIS LUNA 대시보드 배포 중...
git add -A
git commit -m "📋 대시보드 복구: 작업 상세 로그 + 팀원 상태 + 프로젝트 진행도"
git push origin main

echo ✅ 배포 완료! (1-2분 후 사이트에 반영됨)
pause
