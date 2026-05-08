#!/usr/bin/env python3
"""tmux_guard.py — Rule-based tmux monitor (daemon mode)

Rule-layer state machine summary:
- 3-hash sliding window
- E/C first occurrence pushes immediately
- persistent E/C re-pushes on dedup interval
- stall first occurrence pushes immediately
- persistent stall re-pushes on dedup interval
- running stays silent
- recovery may push an extra notification
- oscillation (A-B-A) may push a notification

Usage:
  python3 tmux_guard.py <profile_name> <tmux_session_name> <feishu_chat_id> <poll_minutes>
"""

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

# --- Paths ---
SKILL_DIR = Path(__file__).resolve().parents[1]
STATE_DIR = SKILL_DIR / ".monitor_states"

# --- Config ---
CAPTURE_LINES = 50
POLL_SECONDS = 120          # default 2 minutes between checks (overridable via CLI arg)
DEDUP_THRESHOLD = 10        # suppress identical alerts for this many polls, then re-notify
WINDOW_SIZE = 3             # hash window for state detection

ANSI_ESCAPE = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")

ERROR_MARKERS = [
    "Traceback",
    "Exception",
    "ERROR",
    "Error",
    "Failed",
    "FATAL",
    "panic",
]

CHOOSE_MARKERS = [
    "Enter to select",
    "to navigate",
    "Esc to cancel",
    "↑/↓",
]

PROMPT_MARKERS = [
    "(Y/n)",
    "(y/N)",
    "Continue?",
    "Approve",
    "Press Enter",
    "Waiting",
]

CURSOR_SUFFIXES = ("❯", ">")

running = True


def handle_signal(signum, frame):
    global running
    running = False


signal.signal(signal.SIGTERM, handle_signal)
signal.signal(signal.SIGINT, handle_signal)


def _clean(lines):
    return [ANSI_ESCAPE.sub("", ln).rstrip("\n") for ln in lines]


def _sha1(lines):
    return hashlib.sha1("\n".join(lines).encode("utf-8")).hexdigest()


def state_file(session):
    return STATE_DIR / f"{session}.json"


def capture_tmux(session):
    try:
        r = subprocess.run(
            ["tmux", "capture-pane", "-t", session, "-p"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        lines = r.stdout.splitlines()[-CAPTURE_LINES:]
        return _clean(lines)
    except subprocess.CalledProcessError:
        return []


def detect_markers(lines):
    """Detect E/C markers in text. Returns 'E', 'C', or None."""
    text = "\n".join(lines)
    text_lower = text.lower()
    if any(m.lower() in text_lower for m in ERROR_MARKERS):
        return "E"
    if any(m.lower() in text_lower for m in CHOOSE_MARKERS):
        return "C"
    if any(m.lower() in text_lower for m in PROMPT_MARKERS):
        return "C"
    last = lines[-1].strip() if lines else ""
    if last and last.endswith(CURSOR_SUFFIXES):
        return "C"
    return None


def load_state(session):
    sf = state_file(session)
    if not sf.exists():
        return {
            "hashes": [],       # sliding window, max WINDOW_SIZE
            "markers": [],      # corresponding marker for each hash ('E','C',None)
            "dedup_count": 0,
            "last_marker": None,  # last pushed marker type
        }
    try:
        with open(sf, "r") as f:
            data = json.load(f)
        data.setdefault("hashes", [])
        data.setdefault("markers", [])
        data.setdefault("dedup_count", 0)
        data.setdefault("last_marker", None)
        return data
    except Exception:
        return {
            "hashes": [],
            "markers": [],
            "dedup_count": 0,
            "last_marker": None,
        }


def save_state(session, s):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    sf = state_file(session)
    tmp = str(sf) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=2, ensure_ascii=False)
    os.replace(tmp, str(sf))


def format_message(session, marker, pattern, lines):
    """Format push message."""
    if marker == "E":
        tag = "❌ ERROR"
    elif marker == "C":
        tag = "⏳ CHOICE/PROMPT"
    elif pattern == "stall":
        tag = "⏸️ STALL"
    elif pattern == "recovery":
        tag = "▶️ RECOVERY"
    else:
        tag = "📋 UPDATE"
    body = "\n".join(lines[-20:])
    return f"【source:guard】【tmux: {session}】{tag}\n\n```\n{body}\n```"


def send_message(profile_name, chat_id, text):
    """Send message via OpenClaw CLI."""
    try:
        r = subprocess.run(
            [
                "openclaw", "message", "send",
                "--channel", "feishu",
                "--target", chat_id,
                "--message", text,
                "--profile", profile_name,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )
        if r.returncode != 0:
            print(f"[WARN] openclaw message send failed: {r.stderr}", file=sys.stderr)
        else:
            print(f"[INFO] Message sent to {chat_id}")
    except Exception as e:
        print(f"[ERROR] Failed to send message: {e}", file=sys.stderr)


def decide(state, cur_hash, cur_marker):
    """Decide whether to push. Returns (should_push, reason, new_state)."""
    hashes = state["hashes"]
    dedup = state["dedup_count"]
    last_marker = state["last_marker"]

    # Warmup: window not full yet → always push
    if len(hashes) < WINDOW_SIZE - 1:  # need at least 2 previous hashes
        return True, "warmup", cur_marker or "warmup"

    # --- From here, we have [H1, H2] in history + H3 (current) ---
    h1, h2 = hashes[-2], hashes[-1]
    h3 = cur_hash

    # Rule 1: E/C detected on current text
    if cur_marker:
        if cur_marker != last_marker:
            # New marker type (e.g., None→E, E→C, C→E) → push immediately
            return True, f"marker_{cur_marker}_new", cur_marker
        # Same marker type persists → dedup
        if dedup >= DEDUP_THRESHOLD:
            return True, f"marker_{cur_marker}_dedup_reset", cur_marker
        return False, f"marker_{cur_marker}_dedup({dedup}/{DEDUP_THRESHOLD})", cur_marker

    # --- No E/C markers from here ---

    # If previous state had a marker but now cleared → push recovery
    if last_marker in ("E", "C"):
        return True, "marker_cleared", None

    # Rule 2: Check hash patterns
    all_diff = (h1 != h2 and h2 != h3 and h1 != h3)
    if all_diff:
        # Running: all different → silent
        return False, "running", None

    if h2 == h3 and h1 != h2:
        # Transition: running → stall
        return True, "stall_start", "S"

    if h1 == h2 == h3:
        # Persistent stall → dedup
        if dedup >= DEDUP_THRESHOLD:
            return True, "stall_dedup_reset", "S"
        return False, f"stall_dedup({dedup}/{DEDUP_THRESHOLD})", "S"

    if h1 == h2 and h2 != h3:
        # Transition: stall → running (recovery)
        return True, "recovery", None

    if h1 == h3 and h1 != h2:
        # Oscillation
        return True, "oscillation", None

    # Fallback (shouldn't reach here)
    return False, "unknown", None


def run(profile_name, session, chat_id):
    print(f"[INFO] tmux_guard started: profile={profile_name}, session={session}, chat_id={chat_id}, poll={POLL_SECONDS}s")

    while running:
        state = load_state(session)
        lines = capture_tmux(session)
        if not lines:
            print(f"[WARN] No output from tmux session '{session}', skipping")
            time.sleep(POLL_SECONDS)
            continue

        cur_hash = _sha1(lines)
        cur_marker = detect_markers(lines)

        should_push, reason, new_marker_state = decide(state, cur_hash, cur_marker)

        ts = time.strftime('%H:%M:%S')
        hashes = state["hashes"]
        prev_hash_short = hashes[-1][:8] if hashes else "none"
        print(f"[{ts}] hash={cur_hash[:8]} prev={prev_hash_short} "
              f"marker={cur_marker} push={should_push} reason={reason} "
              f"dedup={state['dedup_count']}")

        if should_push:
            pattern = None
            if "stall" in reason:
                pattern = "stall"
            elif "recovery" in reason or "cleared" in reason:
                pattern = "recovery"

            msg = format_message(session, cur_marker, pattern, lines)
            send_message(profile_name, chat_id, msg)
            state["dedup_count"] = 0
        else:
            state["dedup_count"] = state["dedup_count"] + 1

        # Update sliding window
        state["hashes"].append(cur_hash)
        state["markers"].append(cur_marker)
        if len(state["hashes"]) > WINDOW_SIZE:
            state["hashes"] = state["hashes"][-WINDOW_SIZE:]
            state["markers"] = state["markers"][-WINDOW_SIZE:]

        state["last_marker"] = new_marker_state

        save_state(session, state)

        # Sleep in small increments for responsive shutdown
        for _ in range(POLL_SECONDS):
            if not running:
                break
            time.sleep(1)

    print(f"[INFO] tmux_guard stopped: session={session}")


if __name__ == "__main__":
    if len(sys.argv) != 5:
        print("Usage: python3 tmux_guard.py <profile_name> <tmux_session_name> <feishu_chat_id> <poll_minutes>")
        print("  poll_minutes: required numeric minutes, e.g. 2 or 60")
        sys.exit(2)

    profile_name = sys.argv[1]
    session_name = sys.argv[2]
    chat_id = sys.argv[3]
    raw_poll = sys.argv[4].strip()

    if not raw_poll.isdigit():
        print(f"[ERROR] Invalid poll_minutes: {sys.argv[4]} (must be pure digits)")
        sys.exit(2)

    POLL_SECONDS = int(raw_poll) * 60
    if POLL_SECONDS < 30:
        print("[WARN] poll interval too small, clamping to 30s")
        POLL_SECONDS = 30

    run(profile_name, session_name, chat_id)
