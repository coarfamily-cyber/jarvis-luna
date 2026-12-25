@echo off
REM JARVIS Gemini API Key 등록 (GitHub CLI)
REM 보안 규칙 (C-1): API 키는 코드에 적지 않고 환경변수 GEMINI_API_KEY에서만 읽습니다.
REM 사용: set GEMINI_API_KEY=... && auto_setup_gemini.bat

setlocal enabledelayedexpansion

gh --version >nul 2>&1
if errorlevel 1 (
    echo GitHub CLI가 설치되지 않았습니다: https://cli.github.com/
    exit /b 1
)

gh auth status >nul 2>&1
if errorlevel 1 (
    echo GitHub 인증이 필요합니다. 먼저 'gh auth login'을 실행하세요.
    exit /b 1
)

if "%GEMINI_API_KEY%"=="" (
    echo 환경변수 GEMINI_API_KEY를 먼저 설정하세요.
    exit /b 1
)

set REPO=%JARVIS_REPO%
if "%REPO%"=="" set REPO=coarfamily-cyber/jarvis-luna

echo Repository: %REPO%
<nul set /p ="!GEMINI_API_KEY!" | gh secret set GEMINI_API_KEY -R "%REPO%"
if errorlevel 1 (
    echo GEMINI_API_KEY 등록 실패
    exit /b 1
)

echo GEMINI_API_KEY 등록 완료
exit /b 0
