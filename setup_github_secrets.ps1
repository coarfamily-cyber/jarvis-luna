# GitHub Secrets 자동 설정 (PowerShell)
# 보안 규칙 (C-1): 이메일·비밀번호는 절대 코드에 적지 않고 환경변수에서만 읽습니다.
# 사용:
#   $env:SENDER_EMAIL = "your@email.com"
#   $env:EMAIL_PASSWORD = "your-app-password"
#   .\setup_github_secrets.ps1

$ErrorActionPreference = "Stop"

Write-Host "GitHub Secrets 설정 시작..." -ForegroundColor Cyan

$ghPath = & where.exe gh 2>$null
if (-not $ghPath) {
    Write-Host "GitHub CLI가 설치되지 않았습니다. https://cli.github.com" -ForegroundColor Red
    exit 1
}

& gh auth status 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "GitHub에 로그인되어 있지 않습니다. 먼저 'gh auth login'을 실행하세요." -ForegroundColor Red
    exit 1
}

$REPO = if ($env:JARVIS_REPO) { $env:JARVIS_REPO } else { "coarfamily-cyber/jarvis-luna" }
$SENDER_EMAIL = $env:SENDER_EMAIL
$EMAIL_PASSWORD = $env:EMAIL_PASSWORD

if (-not $SENDER_EMAIL -or -not $EMAIL_PASSWORD) {
    Write-Host "환경변수 SENDER_EMAIL과 EMAIL_PASSWORD를 먼저 설정하세요." -ForegroundColor Red
    exit 1
}

Write-Host "Repository: $REPO" -ForegroundColor White
$SENDER_EMAIL | & gh secret set SENDER_EMAIL --repo $REPO
if ($LASTEXITCODE -ne 0) { exit 1 }

$EMAIL_PASSWORD | & gh secret set EMAIL_PASSWORD --repo $REPO
if ($LASTEXITCODE -ne 0) { exit 1 }

& gh secret list --repo $REPO
Write-Host "GitHub Secrets 설정 완료." -ForegroundColor Green
