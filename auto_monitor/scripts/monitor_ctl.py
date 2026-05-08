#!/usr/bin/env python3
import argparse
import json
import os
import re
import signal
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._:-]+$")
ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY_PATH = ROOT_DIR / "monitor_sessions.json"
DEFAULT_STATE_DIR = ROOT_DIR / ".monitor_states"


@dataclass
class StartArgs:
    profile_name: str
    chat_id: str
    tmux_name: str
    guard_minutes: int
    cron_minutes: int

    @property
    def session_key(self) -> str:
        return build_session_key(self.chat_id, self.profile_name, self.tmux_name)


@dataclass
class GuardMatch:
    pid: int
    command: str


def emit(payload: dict, exit_code: int = 0) -> int:
    print(json.dumps(payload, ensure_ascii=False))
    return exit_code


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def registry_path() -> Path:
    raw = os.environ.get("MONITOR_REGISTRY_PATH")
    if raw:
        return Path(raw)
    return DEFAULT_REGISTRY_PATH


def state_dir() -> Path:
    raw = os.environ.get("MONITOR_STATE_DIR")
    if raw:
        return Path(raw)
    return DEFAULT_STATE_DIR


def state_json_path(tmux_name: str) -> Path:
    return state_dir() / f"{tmux_name}.json"


def load_registry() -> dict:
    path = registry_path()
    if not path.exists():
        return {"sessions": []}
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        return {"sessions": []}
    sessions = data.get("sessions")
    if not isinstance(sessions, list):
        data["sessions"] = []
    return data


def save_registry(data: dict) -> None:
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def build_session_key(chat_id: str, profile_name: str, tmux_name: str) -> str:
    return f"{chat_id}|{profile_name}|{tmux_name}"


def parse_minutes(raw: str, field_name: str) -> int:
    if not raw.isdigit():
        raise ValueError(f"{field_name} must be pure digits")
    value = int(raw)
    if value <= 0:
        raise ValueError(f"{field_name} must be > 0")
    return value


def parse_optional_int(raw: str | None, field_name: str) -> int | None:
    if raw is None:
        return None
    if not raw.isdigit():
        raise ValueError(f"{field_name} must be pure digits")
    return int(raw)


def validate_name(value: str, field_name: str) -> str:
    if not value:
        raise ValueError(f"{field_name} is required")
    if not SAFE_NAME_RE.fullmatch(value):
        raise ValueError(f"{field_name} contains unsafe characters")
    return value


def validate_start_args(profile_name: str, chat_id: str, tmux_name: str, guard_minutes: str, cron_minutes: str) -> StartArgs:
    return StartArgs(
        profile_name=validate_name(profile_name, "profile_name"),
        chat_id=validate_name(chat_id, "chat_id"),
        tmux_name=validate_name(tmux_name, "tmux_name"),
        guard_minutes=parse_minutes(guard_minutes, "guard_minutes"),
        cron_minutes=parse_minutes(cron_minutes, "cron_minutes"),
    )


def validate_guard_args(profile_name: str, chat_id: str, tmux_name: str, guard_minutes: str) -> tuple[str, str, str, int]:
    return (
        validate_name(profile_name, "profile_name"),
        validate_name(chat_id, "chat_id"),
        validate_name(tmux_name, "tmux_name"),
        parse_minutes(guard_minutes, "guard_minutes"),
    )


def find_session(data: dict, session_key: str) -> dict | None:
    for item in data.get("sessions", []):
        if item.get("session_key") == session_key:
            return item
    return None


def iter_process_lines() -> list[str]:
    override = os.environ.get("MONITOR_GUARD_PS_TEXT")
    if override is not None:
        return [line.strip() for line in override.splitlines() if line.strip()]

    lines = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        cmdline_path = Path("/proc") / pid / "cmdline"
        try:
            raw = cmdline_path.read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        parts = [part for part in raw.decode(errors="ignore").split("\x00") if part]
        if parts:
            lines.append(f"{pid} {' '.join(parts)}")
    return lines


def find_guard_matches(chat_id: str, tmux_name: str, guard_minutes: int) -> list[GuardMatch]:
    matches: list[GuardMatch] = []
    minute_token = str(guard_minutes)
    for line in iter_process_lines():
        parts = line.split(maxsplit=1)
        if len(parts) != 2:
            continue
        pid_text, command = parts
        if not pid_text.isdigit():
            continue
        if "tmux_guard.py" not in command:
            continue
        if tmux_name not in command or chat_id not in command:
            continue
        tokens = command.split()
        if minute_token not in tokens:
            continue
        matches.append(GuardMatch(pid=int(pid_text), command=command))
    return matches


def kill_pid(pid: int) -> bool:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    except PermissionError:
        return False
    return True


def remove_state_json(tmux_name: str) -> bool:
    path = state_json_path(tmux_name)
    if not path.exists():
        return False
    path.unlink()
    return True


def cmd_session_key(args: argparse.Namespace) -> int:
    return emit({
        "ok": True,
        "session_key": build_session_key(args.chat_id, args.profile_name, args.tmux_name),
    })


def cmd_validate_start(args: argparse.Namespace) -> int:
    try:
        validated = validate_start_args(
            args.profile_name,
            args.chat_id,
            args.tmux_name,
            args.guard_minutes,
            args.cron_minutes,
        )
    except ValueError as exc:
        return emit({
            "ok": False,
            "tag": "INVALID_ARGS",
            "message": str(exc),
        }, exit_code=1)

    return emit({
        "ok": True,
        "tag": "VALID",
        "data": {
            "profile_name": validated.profile_name,
            "chat_id": validated.chat_id,
            "tmux_name": validated.tmux_name,
            "guard_minutes": validated.guard_minutes,
            "cron_minutes": validated.cron_minutes,
            "session_key": validated.session_key,
        },
    })


def cmd_session_get(args: argparse.Namespace) -> int:
    session_key = build_session_key(args.chat_id, args.profile_name, args.tmux_name)
    data = load_registry()
    session = find_session(data, session_key)
    if session is None:
        return emit({
            "ok": True,
            "tag": "SESSION_NOT_FOUND",
            "session_key": session_key,
        })
    return emit({
        "ok": True,
        "tag": "SESSION_FOUND",
        "data": session,
    })


def cmd_session_upsert(args: argparse.Namespace) -> int:
    try:
        validated = validate_start_args(
            args.profile_name,
            args.chat_id,
            args.tmux_name,
            args.guard_minutes,
            args.cron_minutes,
        )
        guard_pid = parse_optional_int(args.guard_pid, "guard_pid")
    except ValueError as exc:
        return emit({
            "ok": False,
            "tag": "INVALID_ARGS",
            "message": str(exc),
        }, exit_code=1)

    data = load_registry()
    session = find_session(data, validated.session_key)
    timestamp = now_iso()
    if session is None:
        session = {
            "session_key": validated.session_key,
            "chat_id": validated.chat_id,
            "profile_name": validated.profile_name,
            "tmux_name": validated.tmux_name,
            "started_at": timestamp,
        }
        data.setdefault("sessions", []).append(session)

    session.update(
        {
            "guard_minutes": validated.guard_minutes,
            "cron_minutes": validated.cron_minutes,
            "updated_at": timestamp,
        }
    )
    if guard_pid is not None:
        session["guard_pid"] = guard_pid
    if args.cron_job_id is not None:
        session["cron_job_id"] = args.cron_job_id

    save_registry(data)
    return emit({
        "ok": True,
        "tag": "SESSION_UPSERTED",
        "data": session,
    })


def cmd_session_delete(args: argparse.Namespace) -> int:
    session_key = build_session_key(args.chat_id, args.profile_name, args.tmux_name)
    data = load_registry()
    sessions = data.get("sessions", [])
    remaining = [item for item in sessions if item.get("session_key") != session_key]
    if len(remaining) == len(sessions):
        return emit({
            "ok": True,
            "tag": "SESSION_NOT_FOUND",
            "session_key": session_key,
        })
    data["sessions"] = remaining
    save_registry(data)
    return emit({
        "ok": True,
        "tag": "SESSION_DELETED",
        "session_key": session_key,
    })


def cmd_guard_preflight_start(args: argparse.Namespace) -> int:
    try:
        _, chat_id, tmux_name, guard_minutes = validate_guard_args(
            args.profile_name,
            args.chat_id,
            args.tmux_name,
            args.guard_minutes,
        )
    except ValueError as exc:
        return emit({"ok": False, "tag": "INVALID_ARGS", "message": str(exc)}, exit_code=1)

    matches = find_guard_matches(chat_id, tmux_name, guard_minutes)
    killed_pids = [match.pid for match in matches if kill_pid(match.pid)]
    state_removed = remove_state_json(tmux_name)
    return emit(
        {
            "ok": True,
            "tag": "PREFLIGHT_READY",
            "data": {
                "matched_pids": [match.pid for match in matches],
                "killed_pids": killed_pids,
                "state_json_removed": state_removed,
            },
        }
    )


def cmd_guard_verify_start(args: argparse.Namespace) -> int:
    try:
        _, chat_id, tmux_name, guard_minutes = validate_guard_args(
            args.profile_name,
            args.chat_id,
            args.tmux_name,
            args.guard_minutes,
        )
        expected_pid = parse_optional_int(args.expected_pid, "expected_pid")
    except ValueError as exc:
        return emit({"ok": False, "tag": "INVALID_ARGS", "message": str(exc)}, exit_code=1)

    matches = find_guard_matches(chat_id, tmux_name, guard_minutes)
    if expected_pid is not None:
        for match in matches:
            if match.pid == expected_pid:
                return emit(
                    {
                        "ok": True,
                        "tag": "GUARD_VERIFIED",
                        "data": {
                            "guard_pid": match.pid,
                            "command": match.command,
                        },
                    }
                )

    if len(matches) == 1:
        match = matches[0]
        return emit(
            {
                "ok": True,
                "tag": "GUARD_VERIFIED",
                "data": {"guard_pid": match.pid, "command": match.command},
            }
        )

    return emit(
        {
            "ok": False,
            "tag": "GUARD_NOT_VERIFIED",
            "message": "no unique matching guard process found",
            "data": {
                "matched_pids": [match.pid for match in matches],
            },
        },
        exit_code=1,
    )


def run_openclaw(args: list[str]) -> dict:
    result = subprocess.run(
        ["openclaw", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or f"openclaw {' '.join(args)} failed")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid openclaw json output: {exc}") from exc


def cmd_cron_add(args: argparse.Namespace) -> int:
    try:
        validate_name(args.profile_name, "profile_name")
        validate_name(args.job_name, "job_name")
        if not args.every:
            raise ValueError("every is required")
        if not args.message:
            raise ValueError("message is required")
    except ValueError as exc:
        return emit({"ok": False, "tag": "INVALID_ARGS", "message": str(exc)}, exit_code=1)

    cli_args = [
        "cron",
        "add",
        "--json",
        "--profile",
        args.profile_name,
        "--name",
        args.job_name,
        "--every",
        args.every,
        "--session",
        "isolated",
        "--message",
        args.message,
        "--no-deliver",
    ]
    if args.description:
        cli_args.extend(["--description", args.description])
    if args.tools:
        cli_args.extend(["--tools", args.tools])
    if args.model:
        cli_args.extend(["--model", args.model])
    if args.thinking:
        cli_args.extend(["--thinking", args.thinking])

    try:
        payload = run_openclaw(cli_args)
    except RuntimeError as exc:
        return emit({"ok": False, "tag": "CRON_ADD_FAILED", "message": str(exc)}, exit_code=1)

    cron_job_id = payload.get("id") or payload.get("job", {}).get("id")
    return emit(
        {
            "ok": True,
            "tag": "CRON_ADDED",
            "data": {
                "cron_job_id": cron_job_id,
                "raw": payload,
            },
        }
    )


def cmd_cron_remove(args: argparse.Namespace) -> int:
    try:
        validate_name(args.cron_job_id, "cron_job_id")
    except ValueError as exc:
        return emit({"ok": False, "tag": "INVALID_ARGS", "message": str(exc)}, exit_code=1)

    try:
        payload = run_openclaw(["cron", "rm", "--json", args.cron_job_id])
    except RuntimeError as exc:
        return emit({"ok": False, "tag": "CRON_REMOVE_FAILED", "message": str(exc)}, exit_code=1)

    return emit(
        {
            "ok": True,
            "tag": "CRON_REMOVED",
            "data": {
                "cron_job_id": args.cron_job_id,
                "raw": payload,
            },
        }
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    session_key = subparsers.add_parser("session-key")
    session_key.add_argument("--chat-id", required=True)
    session_key.add_argument("--profile-name", required=True)
    session_key.add_argument("--tmux-name", required=True)
    session_key.set_defaults(func=cmd_session_key)

    validate_start = subparsers.add_parser("validate-start")
    validate_start.add_argument("--profile-name", required=True)
    validate_start.add_argument("--chat-id", required=True)
    validate_start.add_argument("--tmux-name", required=True)
    validate_start.add_argument("--guard-minutes", required=True)
    validate_start.add_argument("--cron-minutes", required=True)
    validate_start.set_defaults(func=cmd_validate_start)

    session = subparsers.add_parser("session")
    session_subparsers = session.add_subparsers(dest="session_command", required=True)

    session_get = session_subparsers.add_parser("get")
    session_get.add_argument("--chat-id", required=True)
    session_get.add_argument("--profile-name", required=True)
    session_get.add_argument("--tmux-name", required=True)
    session_get.set_defaults(func=cmd_session_get)

    session_upsert = session_subparsers.add_parser("upsert")
    session_upsert.add_argument("--chat-id", required=True)
    session_upsert.add_argument("--profile-name", required=True)
    session_upsert.add_argument("--tmux-name", required=True)
    session_upsert.add_argument("--guard-minutes", required=True)
    session_upsert.add_argument("--cron-minutes", required=True)
    session_upsert.add_argument("--guard-pid")
    session_upsert.add_argument("--cron-job-id")
    session_upsert.set_defaults(func=cmd_session_upsert)

    session_delete = session_subparsers.add_parser("delete")
    session_delete.add_argument("--chat-id", required=True)
    session_delete.add_argument("--profile-name", required=True)
    session_delete.add_argument("--tmux-name", required=True)
    session_delete.set_defaults(func=cmd_session_delete)

    guard = subparsers.add_parser("guard")
    guard_subparsers = guard.add_subparsers(dest="guard_command", required=True)

    guard_preflight = guard_subparsers.add_parser("preflight-start")
    guard_preflight.add_argument("--chat-id", required=True)
    guard_preflight.add_argument("--profile-name", required=True)
    guard_preflight.add_argument("--tmux-name", required=True)
    guard_preflight.add_argument("--guard-minutes", required=True)
    guard_preflight.set_defaults(func=cmd_guard_preflight_start)

    guard_verify = guard_subparsers.add_parser("verify-start")
    guard_verify.add_argument("--chat-id", required=True)
    guard_verify.add_argument("--profile-name", required=True)
    guard_verify.add_argument("--tmux-name", required=True)
    guard_verify.add_argument("--guard-minutes", required=True)
    guard_verify.add_argument("--expected-pid")
    guard_verify.set_defaults(func=cmd_guard_verify_start)

    cron = subparsers.add_parser("cron")
    cron_subparsers = cron.add_subparsers(dest="cron_command", required=True)

    cron_add = cron_subparsers.add_parser("add")
    cron_add.add_argument("--profile-name", required=True)
    cron_add.add_argument("--job-name", required=True)
    cron_add.add_argument("--every", required=True)
    cron_add.add_argument("--message", required=True)
    cron_add.add_argument("--description")
    cron_add.add_argument("--tools")
    cron_add.add_argument("--model")
    cron_add.add_argument("--thinking")
    cron_add.set_defaults(func=cmd_cron_add)

    cron_remove = cron_subparsers.add_parser("remove")
    cron_remove.add_argument("--cron-job-id", required=True)
    cron_remove.set_defaults(func=cmd_cron_remove)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
