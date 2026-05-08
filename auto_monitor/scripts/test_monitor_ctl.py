import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve().with_name("monitor_ctl.py")


def run_ctl(*args, env=None):
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=merged_env,
    )


class MonitorCtlCliTests(unittest.TestCase):
    def test_session_key_generation(self):
        result = run_ctl(
            "session-key",
            "--chat-id",
            "chat:abc",
            "--profile-name",
            "adaptive_rag",
            "--tmux-name",
            "ada_rag_2",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(
            payload,
            {
                "ok": True,
                "session_key": "chat:abc|adaptive_rag|ada_rag_2",
            },
        )

    def test_validate_start_args_rejects_non_numeric_minutes(self):
        result = run_ctl(
            "validate-start",
            "--profile-name",
            "adaptive_rag",
            "--chat-id",
            "chat:abc",
            "--tmux-name",
            "ada_rag_2",
            "--guard-minutes",
            "2m",
            "--cron-minutes",
            "60",
        )

        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["tag"], "INVALID_ARGS")
        self.assertIn("guard_minutes", payload["message"])

    def test_validate_start_args_accepts_valid_payload(self):
        result = run_ctl(
            "validate-start",
            "--profile-name",
            "adaptive_rag",
            "--chat-id",
            "chat:abc",
            "--tmux-name",
            "ada_rag_2",
            "--guard-minutes",
            "2",
            "--cron-minutes",
            "60",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(
            payload,
            {
                "ok": True,
                "tag": "VALID",
                "data": {
                    "profile_name": "adaptive_rag",
                    "chat_id": "chat:abc",
                    "tmux_name": "ada_rag_2",
                    "guard_minutes": 2,
                    "cron_minutes": 60,
                    "session_key": "chat:abc|adaptive_rag|ada_rag_2",
                },
            },
        )

    def test_session_upsert_get_and_delete_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            registry_path = Path(tmpdir) / "monitor_sessions.json"
            env = {"MONITOR_REGISTRY_PATH": str(registry_path)}

            upsert = run_ctl(
                "session",
                "upsert",
                "--chat-id",
                "chat:abc",
                "--profile-name",
                "adaptive_rag",
                "--tmux-name",
                "ada_rag_2",
                "--guard-minutes",
                "2",
                "--cron-minutes",
                "60",
                "--guard-pid",
                "12345",
                "--cron-job-id",
                "cron_001",
                env=env,
            )
            self.assertEqual(upsert.returncode, 0, upsert.stderr)
            upsert_payload = json.loads(upsert.stdout)
            self.assertTrue(upsert_payload["ok"])
            self.assertEqual(upsert_payload["tag"], "SESSION_UPSERTED")

            get_result = run_ctl(
                "session",
                "get",
                "--chat-id",
                "chat:abc",
                "--profile-name",
                "adaptive_rag",
                "--tmux-name",
                "ada_rag_2",
                env=env,
            )
            self.assertEqual(get_result.returncode, 0, get_result.stderr)
            get_payload = json.loads(get_result.stdout)
            self.assertTrue(get_payload["ok"])
            self.assertEqual(get_payload["tag"], "SESSION_FOUND")
            self.assertEqual(get_payload["data"]["guard_pid"], 12345)
            self.assertEqual(get_payload["data"]["cron_job_id"], "cron_001")

            delete_result = run_ctl(
                "session",
                "delete",
                "--chat-id",
                "chat:abc",
                "--profile-name",
                "adaptive_rag",
                "--tmux-name",
                "ada_rag_2",
                env=env,
            )
            self.assertEqual(delete_result.returncode, 0, delete_result.stderr)
            delete_payload = json.loads(delete_result.stdout)
            self.assertTrue(delete_payload["ok"])
            self.assertEqual(delete_payload["tag"], "SESSION_DELETED")

            get_missing = run_ctl(
                "session",
                "get",
                "--chat-id",
                "chat:abc",
                "--profile-name",
                "adaptive_rag",
                "--tmux-name",
                "ada_rag_2",
                env=env,
            )
            self.assertEqual(get_missing.returncode, 0, get_missing.stderr)
            missing_payload = json.loads(get_missing.stdout)
            self.assertTrue(missing_payload["ok"])
            self.assertEqual(missing_payload["tag"], "SESSION_NOT_FOUND")

    def test_guard_verify_start_detects_matching_process(self):
        proc = subprocess.Popen(["sleep", "30"])
        try:
            result = run_ctl(
                "guard",
                "verify-start",
                "--chat-id",
                "chat:abc",
                "--profile-name",
                "adaptive_rag",
                "--tmux-name",
                "ada_rag_2",
                "--guard-minutes",
                "2",
                "--expected-pid",
                str(proc.pid),
                env={
                    "MONITOR_GUARD_PS_TEXT": f"{proc.pid} python3 tmux_guard.py ada_rag_2 chat:abc 2\n"
                },
            )
        finally:
            proc.terminate()
            proc.wait(timeout=5)

        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["tag"], "GUARD_VERIFIED")
        self.assertEqual(payload["data"]["guard_pid"], proc.pid)

    def test_guard_preflight_start_kills_matching_processes(self):
        procs = [subprocess.Popen(["sleep", "30"]) for _ in range(2)]
        ps_lines = "\n".join(
            f"{proc.pid} python3 tmux_guard.py ada_rag_2 chat:abc 2" for proc in procs
        ) + "\n"
        try:
            result = run_ctl(
                "guard",
                "preflight-start",
                "--chat-id",
                "chat:abc",
                "--profile-name",
                "adaptive_rag",
                "--tmux-name",
                "ada_rag_2",
                "--guard-minutes",
                "2",
                env={"MONITOR_GUARD_PS_TEXT": ps_lines},
            )
            for proc in procs:
                proc.wait(timeout=5)
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)

        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["tag"], "PREFLIGHT_READY")
        self.assertEqual(sorted(payload["data"]["matched_pids"]), sorted([p.pid for p in procs]))
        self.assertEqual(sorted(payload["data"]["killed_pids"]), sorted([p.pid for p in procs]))

    def test_cron_add_and_remove_use_openclaw_cli_contract(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            calls_path = Path(tmpdir) / "calls.log"
            stub_path = Path(tmpdir) / "openclaw"
            stub_path.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                f"open({str(calls_path)!r}, 'a', encoding='utf-8').write(' '.join(sys.argv[1:]) + '\\n')\n"
                "if sys.argv[1:3] == ['cron', 'add']:\n"
                "    print(json.dumps({'id': 'cron_123', 'name': 'tmux-monitor-demo'}))\n"
                "elif sys.argv[1:3] == ['cron', 'rm']:\n"
                "    print(json.dumps({'ok': True, 'id': sys.argv[3]}))\n"
                "else:\n"
                "    raise SystemExit(2)\n",
                encoding="utf-8",
            )
            stub_path.chmod(0o755)
            env = {"PATH": f"{tmpdir}:{os.environ['PATH']}"}

            add_result = run_ctl(
                "cron",
                "add",
                "--profile-name",
                "adaptive_rag",
                "--job-name",
                "tmux-monitor-demo",
                "--every",
                "60m",
                "--message",
                "monitor demo",
                env=env,
            )
            self.assertEqual(add_result.returncode, 0, add_result.stderr)
            add_payload = json.loads(add_result.stdout)
            self.assertTrue(add_payload["ok"])
            self.assertEqual(add_payload["tag"], "CRON_ADDED")
            self.assertEqual(add_payload["data"]["cron_job_id"], "cron_123")

            rm_result = run_ctl(
                "cron",
                "remove",
                "--cron-job-id",
                "cron_123",
                env=env,
            )
            self.assertEqual(rm_result.returncode, 0, rm_result.stderr)
            rm_payload = json.loads(rm_result.stdout)
            self.assertTrue(rm_payload["ok"])
            self.assertEqual(rm_payload["tag"], "CRON_REMOVED")

            calls = calls_path.read_text(encoding="utf-8")
            self.assertIn("cron add --json --profile adaptive_rag --name tmux-monitor-demo --every 60m --session isolated --message monitor demo --no-deliver", calls)
            self.assertIn("cron rm --json cron_123", calls)


if __name__ == "__main__":
    unittest.main()
