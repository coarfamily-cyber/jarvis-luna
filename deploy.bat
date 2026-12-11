@echo off
REM H-7: 저장소 경로는 스크립트 자신의 위치(%~dp0)로 구한다. 하드코딩 절대경로 금지.
cd /d "%~dp0"

echo Step 1: Fetch remote...
git fetch origin

echo Step 2: Reset to remote...
git reset --hard origin/main

echo Step 3: Add changes...
git add jarvis_luna_complete.py requirements.txt .github/workflows/jarvis-luna-deploy.yml

echo Step 4: Commit...
git commit -m "JARVIS LUNA Groq Edition"

echo Step 5: Force push...
git push -f origin main

echo COMPLETE!
echo Add GROQ_API_KEY to GitHub Secrets
pause
