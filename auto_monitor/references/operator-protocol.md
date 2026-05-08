# Operator Protocol

Follow this protocol for all monitor lifecycle and tmux-forwarding work.

## Runtime layout

All paths are relative to this skill folder:

```text
.
├── SKILL.md
├── monitor_sessions.json
├── .monitor_states/
├── references/
└── scripts/
    ├── monitor_ctl.py
    ├── start_monitor.sh
    ├── stop_monitor.sh
    ├── test_monitor_ctl.py
    └── tmux_guard.py
```

## Identity key

The monitor task identity is always:

```text
(chat_id, profile_name, tmux_name)
```

`guard_minutes` and `cron_minutes` are config, not identity.

## Supported user commands

### Start monitor

Format:

```text
开始监控 <tmux_name> <guard_minutes> <cron_minutes>
```

Requirements:

- Extract `profile_name` from current OpenClaw context.
- Extract `chat_id` from inbound metadata.
- Reject missing or non-digit `guard_minutes` / `cron_minutes`.
- Build one `cron_spec_string` using `references/cron-prompt-template.md`.
- Invoke:

```bash
bash scripts/start_monitor.sh \
  "<profile_name>" \
  "<chat_id>" \
  "<tmux_name>" \
  "<guard_minutes>" \
  "<cron_minutes>" \
  "<cron_spec_string>"
```

Let the script handle validation, exact-instance cleanup, guard start, guard verify, cron add, and registry upsert.

### Stop monitor

Format:

```text
停止监控 <tmux_name>
```

Requirements:

- Extract `profile_name` from current OpenClaw context.
- Extract `chat_id` from inbound metadata.
- Resolve the existing monitor session by identity `(chat_id, profile_name, tmux_name)`.
- Reuse stored registry config for cleanup; do not ask the user to repeat minutes.

Invoke:

```bash
bash scripts/stop_monitor.sh \
  "<profile_name>" \
  "<chat_id>" \
  "<tmux_name>"
```

### Forward tmux command

Format:

```text
> <command>
```

Behavior:

1. Look up the bound `tmux_name` with `(chat_id, profile_name)`.
2. Send:

```bash
tmux send-keys -t <tmux_name> "<command>" C-m
```

Special keys:

- `^C` → `Ctrl+C`
- `^D` → `Ctrl+D`
- `up/down/left/right` → arrow keys

Reply rules:

- Success → stay silent
- Only reply on failure / missing binding / missing tmux target

## Natural-language replies to monitor alerts

If a natural-language reply clearly maps to one tmux action, forward it directly.

Examples:

- “确认删除” → Enter
- “继续” → Enter
- “停止吧” → `^C`
- “选 yes” → `y`
- “确认 enter” → Enter

If mapping is unclear, do not guess. Ask one clarifying question.

## Hard constraints

- Do not broad-kill all `tmux_guard.py` processes.
- Do not hand-edit `monitor_sessions.json`; use `scripts/monitor_ctl.py` via the start/stop scripts.
- Do not construct ad-hoc cron add/remove flows outside `scripts/monitor_ctl.py`.
- Keep user-visible source identifiers intact:
  - guard → `【source:guard】`
  - agent cron → `【source:agent_cron】`
