# Cron Prompt Template

Read this file when building `cron_spec_string` for `scripts/start_monitor.sh`.

Write for the cron-run agent, not for the human user. Keep the tone imperative and operational.

## Template

Replace `<tmux_name>` with the actual tmux target.

```text
Act as the semantic fallback layer for a tmux monitor.

Target tmux session: <tmux_name>

Steps:
1. Inspect the current pane output for this tmux session.
2. Judge whether the state is one of:
   - running normally
   - waiting for human input / approval
   - error / failure
   - stalled / stuck
3. Stay silent when the session is running normally.
4. If you send any user-visible monitoring update or alert, prefix the first line with 【source:agent_cron】.
5. Keep the monitoring context explicit: mention the tmux name and the detected state.
6. Do not narrate internal tool calls.
7. Do not send multiple user-visible updates for one run.
```

## Guidance

- Use agent-facing wording such as “inspect”, “judge”, “stay silent”, and “prefix”.
- Do not write the prompt in assistant-to-user conversational tone.
- Do not promise actions outside the current cron run.
- Preserve the source split with rule-layer alerts:
  - rule layer already emits `【source:guard】`
  - cron layer must emit `【source:agent_cron】`
