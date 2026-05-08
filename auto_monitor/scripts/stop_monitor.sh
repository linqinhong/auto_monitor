#!/usr/bin/env bash
set -euo pipefail

PROFILE_NAME="${1:-}"
CHAT_ID="${2:-}"
TMUX_NAME="${3:-}"

SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MONITOR_CTL="$SKILL_DIR/scripts/monitor_ctl.py"

json_get() {
  local expr="$1"
  python3 -c 'import json,sys; data=json.load(sys.stdin); print(eval(sys.argv[1], {"__builtins__": {}}, {"data": data}))' "$expr"
}

session_json="$(python3 "$MONITOR_CTL" session get \
  --chat-id "$CHAT_ID" \
  --profile-name "$PROFILE_NAME" \
  --tmux-name "$TMUX_NAME")"

tag="$(printf '%s' "$session_json" | json_get 'data.get("tag")')"
if [ "$tag" != "SESSION_FOUND" ]; then
  printf '%s\n' '{"ok": true, "tag": "NO_ACTIVE_SESSION", "message": "当前无匹配监控任务"}'
  exit 0
fi

guard_pid="$(printf '%s' "$session_json" | json_get 'data["data"].get("guard_pid", "")')"
guard_minutes="$(printf '%s' "$session_json" | json_get 'data["data"].get("guard_minutes", "")')"
cron_job_id="$(printf '%s' "$session_json" | json_get 'data["data"].get("cron_job_id", "")')"
if [ -n "$guard_pid" ] && [ "$guard_pid" != "None" ]; then
  kill "$guard_pid" 2>/dev/null || true
fi

preflight_json='{"ok": true, "tag": "PREFLIGHT_SKIPPED", "data": {"matched_pids": [], "killed_pids": [], "state_json_removed": false}}'
if [ -n "$guard_minutes" ] && [ "$guard_minutes" != "None" ]; then
  preflight_json="$(python3 "$MONITOR_CTL" guard preflight-start \
    --chat-id "$CHAT_ID" \
    --profile-name "$PROFILE_NAME" \
    --tmux-name "$TMUX_NAME" \
    --guard-minutes "$guard_minutes")"
fi

cron_remove_json='{"ok": true, "tag": "CRON_NOT_FOUND"}'
if [ -n "$cron_job_id" ] && [ "$cron_job_id" != "None" ]; then
  cron_remove_json="$(python3 "$MONITOR_CTL" cron remove --cron-job-id "$cron_job_id")"
  if [ "$(printf '%s' "$cron_remove_json" | json_get 'data["ok"]')" != "True" ]; then
    printf '%s\n' "$cron_remove_json"
    exit 1
  fi
fi

python3 "$MONITOR_CTL" session delete \
  --chat-id "$CHAT_ID" \
  --profile-name "$PROFILE_NAME" \
  --tmux-name "$TMUX_NAME" >/dev/null

printf '%s' "$preflight_json" | python3 -c '
import json,sys
payload=json.load(sys.stdin)
out={
  "ok": True,
  "tag": "STOPPED",
  "message": "guard and cron stopped",
  "data": payload.get("data", {})
}
print(json.dumps(out, ensure_ascii=False))
'
