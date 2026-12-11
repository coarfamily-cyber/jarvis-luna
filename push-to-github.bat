@echo off
REM ========================================
REM JARVIS LUNA GitHub 자동 푸시 스크립트
REM ========================================

setlocal enabledelayedexpansion

REM 변수 설정
REM H-7: 저장소 경로는 스크립트 자신의 위치(%~dp0)로 구한다. 하드코딩 절대경로 금지.
REM (%~dp0는 끝에 백슬래시를 포함하므로, 뒤에 \를 붙이지 않는다.)
set "REPO_PATH=%~dp0"
set "COMMIT_MESSAGE=Complete: JSON.parse + array order + date format + background unified"
set "BRANCH=main"

echo ========================================
echo 🚀 JARVIS LUNA GitHub 푸시 시작
echo ========================================
echo.

REM 디렉토리 이동
echo 📁 저장소 경로: %REPO_PATH%
cd /d "%REPO_PATH%"

if not exist ".git" (
    echo ❌ Git 저장소가 아닙니다!
    exit /b 1
)

REM Git 상태 확인
echo.
echo 📊 Git 상태 확인 중...
git status

REM 모든 변경사항 스테이징
echo.
echo 📝 변경사항 스테이징...
git add .

REM 커밋
echo.
echo 💾 커밋 생성: %COMMIT_MESSAGE%
git commit -m "%COMMIT_MESSAGE%"

if !errorlevel! equ 0 (
    echo ✅ 커밋 성공
) else (
    echo ⚠️ 커밋 실패 (변경사항 없음일 수 있음)
)

REM 푸시
echo.
echo 🚀 %BRANCH% 브랜치로 푸시 중...
git push origin %BRANCH%

if !errorlevel! equ 0 (
    echo ✅ 푸시 성공!
    echo.
    echo 📊 최종 상태:
    git log --oneline -n 3
) else (
    echo ❌ 푸시 실패
    echo.
    echo 💡 해결 방법:
    echo   1. git pull --rebase origin %BRANCH%
    echo   2. 충돌 해결
    echo   3. git push origin %BRANCH%
)

echo.
echo ========================================
echo ✨ 완료!
echo ========================================
echo.
pause
