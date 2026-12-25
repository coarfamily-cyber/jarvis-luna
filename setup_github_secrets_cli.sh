#!/bin/bash
# GitHub Secrets 자동 설정 (GitHub CLI 사용)
# 보안 규칙 (C-1): 이메일·비밀번호는 코드에 적지 않고 환경변수에서만 읽습니다.
# 사용:
#   SENDER_EMAIL="your@email.com" EMAIL_PASSWORD="your-app-password" ./setup_github_secrets_cli.sh
set -euo pipefail

if ! command -v gh &> /dev/null; then
    echo "GitHub CLI가 설치되지 않았습니다: https://cli.github.com" >&2
    exit 1
fi

if ! gh auth status &> /dev/null; then
    echo "GitHub에 로그인되어 있지 않습니다. 먼저 'gh auth login'을 실행하세요." >&2
    exit 1
fi

REPO="${JARVIS_REPO:-coarfamily-cyber/jarvis-luna}"
: "${SENDER_EMAIL:?환경변수 SENDER_EMAIL을 먼저 설정하세요.}"
: "${EMAIL_PASSWORD:?환경변수 EMAIL_PASSWORD를 먼저 설정하세요.}"

echo "Repository: $REPO"
printf '%s' "$SENDER_EMAIL" | gh secret set SENDER_EMAIL --repo "$REPO" --body-from -
printf '%s' "$EMAIL_PASSWORD" | gh secret set EMAIL_PASSWORD --repo "$REPO" --body-from -

gh secret list --repo "$REPO"
echo "GitHub Secrets 설정 완료."
