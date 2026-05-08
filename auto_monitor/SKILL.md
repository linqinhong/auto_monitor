---
name: auto-monitor
description: Operate chat-bound tmux auto-monitoring. Use when the user asks to start a monitor with a command like `开始监控 my_tmux 2 60`, stop one with a command like `停止监控 my_tmux`, sends a tmux command with a leading greater-than prefix, asks about tmux monitor status/lifecycle/binding, or replies in natural language to a tmux monitor alert that maps to one key action. Manage the dual guard+cron monitor, exact identity `(chat_id, profile_name, tmux_name)`, and required source tags `【source:guard】` / `【source:agent_cron】`.
---

# Auto Monitor

Use only bundled files from this skill folder.

## Workflow

1. Read `references/operator-protocol.md` before any start/stop/status/forwarding work.
2. Read `references/cron-prompt-template.md` before composing `cron_spec_string`.
3. Treat `(chat_id, profile_name, tmux_name)` as identity; `guard_minutes` and `cron_minutes` are config only.
4. Use `bash scripts/start_monitor.sh ...` and `bash scripts/stop_monitor.sh ...`. Do not hand-roll process cleanup, registry edits, or cron flows.
5. Preserve source tags exactly:
   - `【source:guard】`
   - `【source:agent_cron】`

## Validation

- `python3 -m py_compile scripts/monitor_ctl.py scripts/tmux_guard.py`
- `bash -n scripts/start_monitor.sh scripts/stop_monitor.sh`
- `python3 -m unittest scripts/test_monitor_ctl.py` when lifecycle behavior changes
