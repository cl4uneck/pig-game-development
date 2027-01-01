"""Regression tests for #1551 (tools/dev_analytics defects)."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import check as check_tool
from tools import parallel_test_runner as ptr_tool
from tools import worktree_cleanup
from tools.dev_analytics import cli, hooks, security, storage
from tools.dev_analytics.constants import DEV_REPO_ID, format_utc, parse_utc

AT = "2026-03-05T00:00:00Z"


def _event(event_id: str | None = None, **overrides) -> dict:
    row = {
        "event_type": "task_event",
        "source_id": "cli_hook",
        "contributor": "tester",
        "repository_id": DEV_REPO_ID,
        "occurred_at": AT,
        "task_id": 42,
    }
    if event_id is not None:
        row["event_id"] = event_id
    row.update(overrides)
    return row


class CorruptJsonlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.local = self.tmp / "local"
        self.team_events = self.tmp / "team" / "events"
        self.queue = storage.OutboxQueue(self.local)

    def test_lines_skips_corrupt_and_non_dict_with_diagnostic(self):
        path = self.tmp / "sample.jsonl"
        valid = _event("ev-1")
        path.write_text(
            json.dumps(valid) + "\n{\"trunc\n[]\n" + json.dumps(_event("ev-2")) + "\n",
            encoding="utf-8",
        )
        diags: list[dict] = []
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            rows = storage._lines(path, diagnostics=diags)
        self.assertEqual([r["event_id"] for r in rows], ["ev-1", "ev-2"])
        self.assertEqual(len(diags), 2)
        self.assertNotIn("{\"trunc", stderr.getvalue())
        self.assertIn("sample.jsonl", stderr.getvalue())

    def test_corrupt_outbox_line_quarantined_and_other_shard_delivers(self):
        # Put a corrupted shard for another contributor in team store.
        other_shard = self.team_events / "alice" / "2026-03.jsonl"
        other_shard.parent.mkdir(parents=True)
        other_shard.write_text(
            json.dumps(_event("alice-1", contributor="alice")) + "\n{\"broken_shard\n",
            encoding="utf-8",
        )
        # Put a valid event plus a truncated trailing line in outbox.
        self.local.mkdir(parents=True)
        self.queue.outbox_path.write_text(
            json.dumps(_event("bob-1", contributor="bob")) + "\n{\"trunc_outbox\n",
            encoding="utf-8",
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            pending = self.queue.pending()
            self.assertEqual([e["event_id"] for e in pending], ["bob-1"])
            exported = self.tmp / "bundle.json"
            self.assertEqual(self.queue.export_bundle(exported), 1)
            stats = self.queue.flush_to_team_store(self.team_events)

        self.assertEqual(stats["inserted"], 1)
        self.assertEqual(stats["quarantined"], 1)
        bob_shard = self.team_events / "bob" / "2026-03.jsonl"
        self.assertTrue(bob_shard.is_file())
        self.assertEqual(
            [json.loads(line)["event_id"] for line in bob_shard.read_text(encoding="utf-8").splitlines()],
            ["bob-1"],
        )
        quarantine_file = self.local / "quarantine" / "outbox.jsonl.corrupt"
        self.assertTrue(quarantine_file.is_file())
        self.assertIn("{\"trunc_outbox", quarantine_file.read_text(encoding="utf-8"))
        # Outbox must no longer contain the truncated line.
        self.assertNotIn("{\"trunc_outbox", self.queue.outbox_path.read_text(encoding="utf-8"))
        # Diagnostics must not echo corrupt raw content.
        self.assertNotIn("{\"trunc_outbox", stderr.getvalue())
        self.assertNotIn("{\"broken_shard", stderr.getvalue())

    def test_deliver_quarantines_corrupt_line_outside_team_store(self):
        shard = self.team_events / "tester" / "2026-03.jsonl"
        shard.parent.mkdir(parents=True)
        shard.write_text(
            json.dumps(_event("ev-old")) + "\n{\"bad_mid\n",
            encoding="utf-8",
        )
        # Private quarantine dir outside team_events_dir receives raw corrupt line.
        private_q = self.local / "quarantine"
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            stats = storage._deliver(
                [_event("ev-new", task_id=43)],
                self.team_events,
                quarantine_dir=private_q,
            )
        self.assertEqual(stats["inserted"], 1)
        lines = [json.loads(l) for l in shard.read_text(encoding="utf-8").split("\n") if l.strip()]
        self.assertEqual([r["event_id"] for r in lines], ["ev-old", "ev-new"])
        self.assertFalse((self.team_events / ".quarantine").exists())
        q_file = private_q / "tester-2026-03.jsonl.corrupt"
        self.assertTrue(q_file.is_file())
        self.assertIn("{\"bad_mid", q_file.read_text(encoding="utf-8"))
        self.assertNotIn("{\"bad_mid", stderr.getvalue())

    def test_deliver_without_private_quarantine_writes_only_sanitized_summary(self):
        shard = self.team_events / "tester" / "2026-03.jsonl"
        shard.parent.mkdir(parents=True)
        shard.write_text(
            json.dumps(_event("ev-old")) + "\n{\"secret_bad_line\n",
            encoding="utf-8",
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            stats = storage._deliver([_event("ev-new", task_id=44)], self.team_events)
        self.assertEqual(stats["inserted"], 1)
        self.assertFalse((self.team_events / ".quarantine").exists())
        self.assertNotIn("{\"secret_bad_line", stderr.getvalue())
        self.assertIn("sha256=", stderr.getvalue())

    def test_flush_quarantines_corrupt_team_shard_in_local_dir_not_team_store(self):
        shard = self.team_events / "tester" / "2026-03.jsonl"
        shard.parent.mkdir(parents=True)
        shard.write_text(
            json.dumps(_event("ev-old")) + "\n{\"shard_secret_bad\n",
            encoding="utf-8",
        )
        self.queue.enqueue(_event("ev-new", task_id=45))
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            self.queue.flush_to_team_store(self.team_events)
        self.assertFalse((self.team_events / ".quarantine").exists())
        q_file = self.local / "quarantine" / "tester-2026-03.jsonl.corrupt"
        self.assertTrue(q_file.is_file())
        self.assertIn("{\"shard_secret_bad", q_file.read_text(encoding="utf-8"))
        self.assertNotIn("{\"shard_secret_bad", stderr.getvalue())

    def test_enqueue_separates_truncated_line_without_trailing_lf(self):
        for fast in (False, True):
            with self.subTest(fast_append=fast):
                sub = self.tmp / f"case_fast_{fast}"
                local = sub / "local"
                team = sub / "team" / "events"
                queue = storage.OutboxQueue(local)
                local.mkdir(parents=True)
                # No trailing LF after the truncated record.
                queue.outbox_path.write_bytes(b'{"trunc_no_lf')
                new_id = queue.enqueue(_event(f"ev-after-{fast}", task_id=50 if fast else 51), fast_append=fast)
                stderr = io.StringIO()
                with redirect_stderr(stderr):
                    stats = queue.flush_to_team_store(team)
                self.assertEqual(stats["inserted"], 1)
                self.assertEqual(stats["quarantined"], 1)
                delivered = [
                    json.loads(line)["event_id"]
                    for p in team.glob("*/*.jsonl")
                    for line in p.read_text(encoding="utf-8").split("\n")
                    if line.strip()
                ]
                self.assertEqual(delivered, [new_id])
                q_file = local / "quarantine" / "outbox.jsonl.corrupt"
                self.assertTrue(q_file.is_file())
                q_text = q_file.read_text(encoding="utf-8")
                self.assertIn('{"trunc_no_lf', q_text)
                self.assertNotIn(new_id, q_text)
                self.assertNotIn('{"trunc_no_lf', stderr.getvalue())


class WorktreeLocalDirAndUnknownTests(unittest.TestCase):
    def _init_git_repo_with_worktree(self, base: Path) -> tuple[Path, Path]:
        main = base / "repo"
        wt = base / "worktrees" / "dev-task-1"
        main.mkdir(parents=True)
        subprocess.run(["git", "init", "-b", "main", str(main)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(main), "config", "user.email", "t@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(main), "config", "user.name", "Tester"], check=True)
        (main / ".gitignore").write_text(".analytics-local/\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(main), "add", ".gitignore"], check=True)
        subprocess.run(["git", "-C", str(main), "commit", "-m", "init"], check=True, capture_output=True)
        wt.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "-C", str(main), "worktree", "add", "-b", "task/1-test", str(wt), "main"],
            check=True,
            capture_output=True,
        )
        return main, wt

    def test_linked_worktree_shares_main_local_dir(self):
        with tempfile.TemporaryDirectory() as td:
            main, wt = self._init_git_repo_with_worktree(Path(td))
            env = {k: v for k, v in os.environ.items() if k != "DEV_ANALYTICS_LOCAL_DIR"}
            with patch.dict(os.environ, env, clear=True):
                main_paths = storage.AnalyticsPaths(dev_root=main)
                wt_paths = storage.AnalyticsPaths(dev_root=wt)
                self.assertEqual(wt_paths.local_dir, main_paths.local_dir)
                self.assertEqual(wt_paths.local_dir, (main / ".analytics-local").resolve())
                self.assertFalse((wt / ".analytics-local").exists())
                with patch.object(cli, "DEV_ROOT", wt):
                    _, cli_local = cli._dirs(object())
                self.assertEqual(cli_local, main_paths.local_dir)

    def test_worktree_cleanup_allows_lock_and_empty_outbox_blocks_nonempty(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            al = root / ".analytics-local"
            al.mkdir()
            (al / ".analytics.lock").write_bytes(b"")
            (al / "outbox.jsonl").write_text("", encoding="utf-8")
            self.assertEqual(worktree_cleanup.ignored_blockers(root, [".analytics-local/"]), [])

            (al / "outbox.jsonl").write_text(json.dumps(_event("unsynced-1")) + "\n", encoding="utf-8")
            blockers = worktree_cleanup.ignored_blockers(root, [".analytics-local/"])
            self.assertIn(".analytics-local/outbox.jsonl", blockers)

    def test_emit_hook_and_ensure_session_refuse_unknown_contributor(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            local = root / "local"
            with patch.dict(os.environ, {"DEV_ANALYTICS_LOCAL_DIR": str(local), "DEV_ANALYTICS_DISABLE_HOOKS": "0"}):
                self.assertFalse(hooks.emit_hook_event(root, "check_run", {"check_id": "c", "status": "passed"}))
                self.assertFalse(hooks.emit_hook_event(root, "check_run", {"check_id": "c", "status": "passed"}, contributor="unknown"))
                self.assertFalse(hooks.emit_hook_event(root, "check_run", {"check_id": "c", "status": "passed"}, contributor="  "))
                self.assertIsNone(hooks.ensure_active_session(root))
                self.assertFalse((local / "outbox.jsonl").exists())

    def test_check_and_runner_skip_hook_without_active_session_contributor(self):
        check_src = Path(check_tool.__file__).read_text(encoding="utf-8")
        ptr_src = Path(ptr_tool.__file__).read_text(encoding="utf-8")
        self.assertIn('pointer and pointer.get("contributor")', check_src)
        self.assertIn('pointer and pointer.get("contributor")', ptr_src)

    def test_active_session_pointer_isolated_per_worktree_and_decoupled_from_analytics(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            main, wt1 = self._init_git_repo_with_worktree(base)
            wt2 = base / "worktrees" / "dev-task-2"
            subprocess.run(
                ["git", "-C", str(main), "worktree", "add", "-b", "task/2-test", str(wt2), "main"],
                check=True,
                capture_output=True,
            )
            env = {k: v for k, v in os.environ.items() if k != "DEV_ANALYTICS_LOCAL_DIR"}
            for mode in ("pending_merge", "active"):
                with self.subTest(mode=mode):
                    state_file = main / "logs" / "analytics" / "activation-state.json"
                    for wt in (wt1, wt2):
                        sdir = wt / "logs" / "analytics"
                        sdir.mkdir(parents=True, exist_ok=True)
                        (sdir / "activation-state.json").write_text(
                            json.dumps({"schema_version": 1, "status": mode, "rule_effective_at": None if mode == "pending_merge" else AT}),
                            encoding="utf-8",
                        )
                    state_file.parent.mkdir(parents=True, exist_ok=True)
                    state_file.write_text(
                        json.dumps({"schema_version": 1, "status": mode, "rule_effective_at": None if mode == "pending_merge" else AT}),
                        encoding="utf-8",
                    )
                    log1 = base / f"session-1-{mode}.json"
                    log2 = base / f"session-2-{mode}.json"
                    with patch.dict(os.environ, env, clear=True):
                        self.assertEqual(hooks._enabled(wt1), mode == "active")
                        run_env = dict(os.environ)
                        run_env["DEV_ANALYTICS_DISABLE_HOOKS"] = "0"
                        for wt, sid, log in ((wt1, f"2026-03-05_t1_M1_{mode}", log1), (wt2, f"2026-03-05_t2_M1_{mode}", log2)):
                            res = subprocess.run(
                                [sys.executable, "-B", str(ROOT / "tools/log_session.py"), "--root", str(wt),
                                 "init", "--contributor", "tester", "--milestone", "M1", "--branch", "task/test",
                                 "--orchestrator-model", "demo", "--session-id", sid, "--out", str(log)],
                                cwd=wt, env=run_env, capture_output=True, text=True, timeout=10,
                            )
                            self.assertEqual(res.returncode, 0, res.stderr)
                        # Concurrent pointers must not overwrite each other.
                        p1 = hooks.load_active_session_pointer(wt1)
                        p2 = hooks.load_active_session_pointer(wt2)
                        self.assertIsNotNone(p1)
                        self.assertIsNotNone(p2)
                        self.assertEqual(Path(p1["session_path"]).resolve(), log1.resolve())
                        self.assertEqual(Path(p2["session_path"]).resolve(), log2.resolve())
                        # add-task and add-event with --session auto route to each worktree's own log.
                        for wt, task_id in ((wt1, "101"), (wt2, "202")):
                            r_task = subprocess.run(
                                [sys.executable, "-B", str(ROOT / "tools/log_session.py"), "--root", str(wt),
                                 "add-task", "--session", "auto", "--task-id", task_id, "--title", "Auto",
                                 "--role", "qa-tester", "--model", "demo", "--effort", "medium"],
                                cwd=wt, env=run_env, capture_output=True, text=True, timeout=10,
                            )
                            self.assertEqual(r_task.returncode, 0, r_task.stderr)
                            r_ev = subprocess.run(
                                [sys.executable, "-B", str(ROOT / "tools/log_session.py"), "--root", str(wt),
                                 "add-event", "--session", "auto", "--type", "claim"],
                                cwd=wt, env=run_env, capture_output=True, text=True, timeout=10,
                            )
                            self.assertEqual(r_ev.returncode, 0, r_ev.stderr)
                        d1 = json.loads(log1.read_text(encoding="utf-8"))
                        d2 = json.loads(log2.read_text(encoding="utf-8"))
                        self.assertEqual([t["task_id"] for t in d1["tasks"]], ["101"])
                        self.assertEqual([t["task_id"] for t in d2["tasks"]], ["202"])
                        self.assertEqual(len(d1.get("swarm_events", [])), 1)
                        self.assertEqual(len(d2.get("swarm_events", [])), 1)
                        hooks.clear_active_session_pointer(wt1)
                        self.assertIsNone(hooks.load_active_session_pointer(wt1))
                        self.assertIsNotNone(hooks.load_active_session_pointer(wt2))
                        hooks.clear_active_session_pointer(wt2)
                        self.assertIsNone(hooks.load_active_session_pointer(wt2))
                    # Verify outbox analytics remained off in pending_merge.
                    outbox = main / ".analytics-local" / "outbox.jsonl"
                    if mode == "pending_merge":
                        self.assertFalse(outbox.exists())
                    else:
                        self.assertTrue(outbox.is_file())


class SecurityAlignmentTests(unittest.TestCase):
    SAMPLES = (
        ("password_hash_key", {"passwordHash": "abc123secret"}, "forbidden_field"),
        ("jwt", {"note": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig123"}, "token"),
        ("jwt_cyrillic", {"note": "Синтетический токен: eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIwMDAwMDAwMDAwIn0.fakesig123"}, "token"),
        ("jwt_urlencoded", {"note": "tok=%65%79%4AhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIwMDAwMDAwMDAwIn0.fakesig123"}, "token"),
        ("slack_xoxb", {"note": "xoxb-1234567890-123456789012-abcdefghij"}, "token"),
        ("steam64_str", {"note": "player 76561197960265728 joined"}, "steam_id"),
        ("steam64_int", {"player": 76561197960265728}, "steam_id"),
        ("phone", {"note": "call +1-555-123-4567 now"}, "phone"),
        ("invite_code_text", {"note": "invite_code=ABC12345"}, "login_code"),
        ("invite_code_key", {"inviteCode": "ABC12345"}, "forbidden_field"),
    )

    def test_scan_and_redact_all_pii_samples(self):
        for label, sample, expected_rule in self.SAMPLES:
            with self.subTest(case=label):
                findings = security.scan_for_secrets(sample)
                self.assertIn(expected_rule, findings, (label, findings))
                with self.assertRaises(security.SecurityViolationError):
                    security.validate_safe_export(sample)
                clean = security.redact_value(sample)
                security.validate_safe_export(clean)
                for value in sample.values():
                    if isinstance(value, str):
                        self.assertNotIn(value, json.dumps(clean))
                    else:
                        self.assertNotIn(str(value), json.dumps(clean))

    def test_hook_emits_sanitized_diagnostic_on_security_violation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            local = root / "local"
            stderr = io.StringIO()
            with (
                patch.dict(os.environ, {"DEV_ANALYTICS_LOCAL_DIR": str(local), "DEV_ANALYTICS_DISABLE_HOOKS": "0"}),
                patch.object(hooks, "redact_value", side_effect=lambda x: x),
                patch.object(storage, "redact_value", side_effect=lambda x: x),
                redirect_stderr(stderr),
            ):
                ok = hooks.emit_hook_event(
                    root,
                    "task_event",
                    {"note": "xoxb-1234567890-123456789012-abcdefghij"},
                    contributor="tester",
                )
            self.assertFalse(ok)
            self.assertIn("security violation", stderr.getvalue())
            self.assertIn("token", stderr.getvalue())
            self.assertNotIn("xoxb-1234567890", stderr.getvalue())


class ActivationAndPythonCompatTests(unittest.TestCase):
    def test_hooks_disabled_when_activation_state_is_pending_merge(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".git").mkdir()
            (root / ".gitignore").write_text(".analytics-local/\n", encoding="utf-8")
            state_dir = root / "logs" / "analytics"
            state_dir.mkdir(parents=True)
            (state_dir / "activation-state.json").write_text(
                json.dumps({"schema_version": 1, "status": "pending_merge", "rule_effective_at": None}),
                encoding="utf-8",
            )
            env = {k: v for k, v in os.environ.items() if k != "DEV_ANALYTICS_LOCAL_DIR"}
            env["DEV_ANALYTICS_DISABLE_HOOKS"] = "0"
            custom_local = root / "custom-local"
            with patch.dict(os.environ, env, clear=True):
                self.assertFalse(hooks._enabled(root))
                self.assertFalse(
                    hooks.emit_hook_event(root, "check_run", {"check_id": "c", "status": "passed"}, contributor="tester")
                )
                self.assertFalse((root / ".analytics-local" / "outbox.jsonl").exists())
            # Setting DEV_ANALYTICS_LOCAL_DIR must NOT override pending_merge.
            with patch.dict(os.environ, {**env, "DEV_ANALYTICS_LOCAL_DIR": str(custom_local)}, clear=True):
                self.assertFalse(hooks._enabled(root))
                self.assertFalse(
                    hooks.emit_hook_event(root, "check_run", {"check_id": "c", "status": "passed"}, contributor="tester")
                )
                self.assertFalse((custom_local / "outbox.jsonl").exists())

            (state_dir / "activation-state.json").write_text(
                json.dumps({"schema_version": 1, "status": "active", "rule_effective_at": AT}),
                encoding="utf-8",
            )
            with patch.dict(os.environ, env, clear=True):
                self.assertTrue(hooks._enabled(root))
                self.assertTrue(
                    hooks.emit_hook_event(root, "check_run", {"check_id": "c", "status": "passed"}, contributor="tester")
                )
                self.assertTrue((root / ".analytics-local" / "outbox.jsonl").is_file())

    def test_parse_utc_accepts_trailing_z_and_roundtrips_with_and_without_ms(self):
        for raw, expected in (
            ("2027-01-01T12:34:56Z", "2027-01-01T12:34:56Z"),
            ("2027-01-01T12:34:56z", "2027-01-01T12:34:56Z"),
            ("2027-01-01T12:34:56.789Z", "2027-01-01T12:34:56.789Z"),
            ("2027-01-01T12:34:56.789z", "2027-01-01T12:34:56.789Z"),
        ):
            with self.subTest(raw=raw):
                parsed = parse_utc(raw)
                self.assertEqual(format_utc(parsed), expected)
                self.assertEqual(format_utc(raw), expected)
        # Also test write/read round-trip via system python3 (3.9.6 on macOS) if available.
        probe = (
            "import sys, tempfile, json\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, 'tools')\n"
            "from dev_analytics.constants import parse_utc, format_utc\n"
            "for s in ('2027-01-01T12:34:56Z', '2027-01-01T12:34:56.789Z'):\n"
            "    assert format_utc(parse_utc(s)) == s, s\n"
            "print('ROUNDTRIP_OK')\n"
        )
        res = subprocess.run([sys.executable, "-B", "-c", probe], cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("ROUNDTRIP_OK", res.stdout)

    def test_constants_and_t3_collector_avoid_python_311_only_imports(self):
        for rel in ("tools/dev_analytics/constants.py", "tools/dev_analytics/collectors/t3_collector.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("from datetime import UTC", src)
            self.assertNotRegex(src, r"(?m)^from enum import StrEnum$")


if __name__ == "__main__":
    unittest.main()
