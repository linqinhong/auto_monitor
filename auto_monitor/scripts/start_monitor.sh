#!/usr/bin/env bash
set -euo pipefail

PROFILE_NAME="${1:-}"
CHAT_ID="${2:-}"
TMUX_NAME="${3:-}"
GUARD_MINUTES="${4:-}"
CRON_MINUTES="${5:-}"
RAW_CRON_SPEC_STRING="${6:-}"
CRON_SOURCE_TAG="【source:agent_cron】"
CRON_SPEC_STRING="$(printf '%s\n\n%s\n%s\n' \
  "$RAW_CRON_SPEC_STRING" \
  "Hook source identifier: agent_cron" \
  "If you send any user-visible monitoring update or alert, prefix the first line with $CRON_SOURCE_TAG")"

SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MONITOR_CTL="$SKILL_DIR/scripts/monitor_ctl.py"
STATE_DIR="$SKILL_DIR/.monitor_states"
LOG_PATH="$STATE_DIR/${TMUX_NAME}.log"
TMUX_GUARD="$SKILL_DIR/scripts/tmux_guard.py"

json_get() {
  local expr="$1"
  python3 -c 'import json,sys; data=json.load(sys.stdin); print(eval(sys.argv[1], {"__builtins__": {}}, {"data": data}))' "$expr"
}

validate_json="$(python3 "$MONITOR_CTL" validate-start \
  --profile-name "$PROFILE_NAME" \
  --chat-id "$CHAT_ID" \
  --tmux-name "$TMUX_NAME" \
  --guard-minutes "$GUARD_MINUTES" \
  --cron-minutes "$CRON_MINUTES")"

if [ "$(printf '%s' "$validate_json" | json_get 'data["ok"]')" != "True" ]; then
  printf '%s\n' "$validate_json"
  exit 1
fi

existing_json="$(python3 "$MONITOR_CTL" session get \
  --chat-id "$CHAT_ID" \
  --profile-name "$PROFILE_NAME" \
  --tmux-name "$TMUX_NAME")"

existing_tag="$(printf '%s' "$existing_json" | json_get 'data.get("tag")')"
if [ "$existing_tag" = "SESSION_FOUND" ]; then
  existing_guard_pid="$(printf '%s' "$existing_json" | json_get 'data["data"].get("guard_pid", "")')"
  if [ -n "$existing_guard_pid" ] && [ "$existing_guard_pid" != "None" ]; then
    kill "$existing_guard_pid" 2>/dev/null || true
  fi
  python3 "$MONITOR_CTL" session delete \
    --chat-id "$CHAT_ID" \
    --profile-name "$PROFILE_NAME" \
    --tmux-name "$TMUX_NAME" >/dev/null
fi

python3 "$MONITOR_CTL" guard preflight-start \
  --chat-id "$CHAT_ID" \
  --profile-name "$PROFILE_NAME" \
  --tmux-name "$TMUX_NAME" \
  --guard-minutes "$GUARD_MINUTES" >/dev/null

mkdir -p "$STATE_DIR"
nohup python3 "$TMUX_GUARD" "$PROFILE_NAME" "$TMUX_NAME" "$CHAT_ID" "$GUARD_MINUTES" > "$LOG_PATH" 2>&1 &
GUARD_PID=$!

sleep 1

verify_json="$(python3 "$MONITOR_CTL" guard verify-start \
  --chat-id "$CHAT_ID" \
  --profile-name "$PROFILE_NAME" \
  --tmux-name "$TMUX_NAME" \
  --guard-minutes "$GUARD_MINUTES" \
  --expected-pid "$GUARD_PID")"

if [ "$(printf '%s' "$verify_json" | json_get 'data["ok"]')" != "True" ]; then
  kill "$GUARD_PID" 2>/dev/null || true
  printf '%s\n' "$verify_json"
  exit 1
fi

cron_add_json="$(python3 "$MONITOR_CTL" cron add \
  --profile-name "$PROFILE_NAME" \
  --job-name "tmux-monitor-$TMUX_NAME" \
  --every "${CRON_MINUTES}m" \
  --message "$CRON_SPEC_STRING")"

if [ "$(printf '%s' "$cron_add_json" | json_get 'data["ok"]')" != "True" ]; then
  kill "$GUARD_PID" 2>/dev/null || true
  python3 "$MONITOR_CTL" session delete \
    --chat-id "$CHAT_ID" \
    --profile-name "$PROFILE_NAME" \
    --tmux-name "$TMUX_NAME" >/dev/null || true
  printf '%s\n' "$cron_add_json"
  exit 1
fi

CRON_JOB_ID="$(printf '%s' "$cron_add_json" | json_get 'data["data"].get("cron_job_id", "")')"

upsert_json="$(python3 "$MONITOR_CTL" session upsert \
  --chat-id "$CHAT_ID" \
  --profile-name "$PROFILE_NAME" \
  --tmux-name "$TMUX_NAME" \
  --guard-minutes "$GUARD_MINUTES" \
  --cron-minutes "$CRON_MINUTES" \
  --guard-pid "$GUARD_PID" \
  --cron-job-id "$CRON_JOB_ID")"

printf '%s' "$upsert_json" | python3 -c '
import json,sys
payload=json.load(sys.stdin)
data=payload["data"]
out={
  "ok": True,
  "tag": "STARTED",
  "message": "guard and cron started",
  "data": {
    "session_key": data["session_key"],
    "profile_name": data["profile_name"],
    "chat_id": data["chat_id"],
    "tmux_name": data["tmux_name"],
    "guard_minutes": data["guard_minutes"],
    "cron_minutes": data["cron_minutes"],
    "guard_pid": data["guard_pid"],
    "cron_job_id": data.get("cron_job_id"),
    "cron_spec_string": sys.argv[1],
  }
}
print(json.dumps(out, ensure_ascii=False))
' "$RAW_CRON_SPEC_STRING"
