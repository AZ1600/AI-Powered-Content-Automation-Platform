#!/bin/zsh
# Runs locally after Codex has written today's plan, where the AWS profile is available.
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export TZ="Europe/London"

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
: "${ONE_PIECE_PLAN_DIR:?Set ONE_PIECE_PLAN_DIR}" "${ONE_PIECE_X_PLATFORM_BASE_URL:?Set ONE_PIECE_X_PLATFORM_BASE_URL}" "${AWS_PROFILE:?Set AWS_PROFILE}"
PLAN_FILE="$ONE_PIECE_PLAN_DIR/$(date +%F)-one-piece-x-plan.json"
MAX_WAIT_MINUTES=45
RETRY_SECONDS=180

for ((attempt = 0; attempt <= MAX_WAIT_MINUTES * 60 / RETRY_SECONDS; attempt++)); do
  [[ -f "$PLAN_FILE" ]] && break
  [[ "$attempt" -eq $((MAX_WAIT_MINUTES * 60 / RETRY_SECONDS)) ]] && break
  echo "$(date -Iseconds) plan not ready; retrying in ${RETRY_SECONDS}s: $PLAN_FILE"
  sleep "$RETRY_SECONDS"
done

if [[ ! -f "$PLAN_FILE" ]]; then
  message="One Piece bridge stopped: today's plan was not available after ${MAX_WAIT_MINUTES} minutes."
  echo "$(date -Iseconds) $message"
  /usr/bin/osascript -e "display notification \"$message\" with title \"One Piece X Platform\"" || true
  exit 1
fi

export ONE_PIECE_X_PLATFORM_API_KEY="$(aws secretsmanager get-secret-value \
  --secret-id one-piece-x-platform/automation/api-key \
  --region eu-west-2 \
  --query SecretString \
  --output text)"

python3 "$PROJECT_DIR/automation/one_piece_x_platform_client.py" \
  --base-url "$ONE_PIECE_X_PLATFORM_BASE_URL" \
  --plan-file "$PLAN_FILE"

echo "$(date -Iseconds) daily plan queued successfully: $PLAN_FILE"
