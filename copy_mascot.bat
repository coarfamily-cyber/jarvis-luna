@echo off
REM H-7: 저장소 경로는 스크립트 자신의 위치(%~dp0)로 구한다. 하드코딩 절대경로 금지.
REM 원본 이미지는 Claude 세션 업로드 폴더에 있으며, 세션마다 UUID 경로가 바뀐다.
REM 아래 경로는 해당 세션의 업로드 파일이다. 새 세션이면 UUID 부분을 바꿀 것.
REM (기존 ..\AppData 상대경로는 kms 기준이라 세션 폴더에 닿지 않았음. %USERPROFILE% 기준이 맞다.)
cd /d "%~dp0"
set "SRC=%USERPROFILE%\AppData\Roaming\Claude\local-agent-mode-sessions\ab2eb384-63dc-4ae8-905a-71460e9ab5d4\f0933c22-8c2d-42bf-80b4-5a7cd933feaf\local_062e88da-5cc1-4a51-a825-03661f67e32c\uploads\111.png"
if not exist "%SRC%" (
    echo ❌ 원본 이미지를 찾을 수 없습니다: %SRC%
    echo    새 Claude 세션의 업로드 경로로 SRC를 바꿔주세요.
    pause
    exit /b 1
)
copy /Y "%SRC%" "images\mascot-main.png"
echo ✅ 개 이미지 복사 완료!
pause
