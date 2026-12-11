@echo off
chcp 65001 >nul
REM H-7: 저장소 경로는 스크립트 자신의 위치(%~dp0)로 구한다. 하드코딩 절대경로 금지.
cd /d "%~dp0"

echo 🔍 Git 이전 버전들 추출 중...

for /l %%i in (1,1,20) do (
    echo ✅ HEAD~%%i 확인 중...
    git show HEAD~%%i:index.html > temp_index_%%i.html 2>nul
    if exist temp_index_%%i.html (
        echo HEAD~%%i 추출됨 >> git_extraction_log.txt
    )
)

echo ✅ 완료!
dir temp_index_*.html
pause
