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
from tools.dev_analytics.constants import DEV_REPO_ID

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

    def test_deliver_quarantines_corrupt_line_when_appending_to_same_shard(self):
        shard = self.team_events / "tester" / "2026-03.jsonl"
        shard.parent.mkdir(parents=True)
        shard.write_text(
            json.dumps(_event("ev-old")) + "\n{\"bad_mid\n",
            encoding="utf-8",
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            stats = storage._deliver([_event("ev-new", task_id=43)], self.team_events)
        self.assertEqual(stats["inserted"], 1)
        lines = [json.loads(l) for l in shard.read_text(encoding="utf-8").split("\n") if l.strip()]
        self.assertEqual([r["event_id"] for r in lines], ["ev-old", "ev-new"])
        q_file = self.team_events / ".quarantine" / "tester-2026-03.jsonl.corrupt"
        self.assertTrue(q_file.is_file())
        self.assertIn("{\"bad_mid", q_file.read_text(encoding="utf-8"))
        self.assertNotIn("{\"bad_mid", stderr.getvalue())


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


class SecurityAlignmentTests(unittest.TestCase):
    SAMPLES = (
        ("password_hash_key", {"passwordHash": "abc123secret"}, "forbidden_field"),
        ("jwt", {"note": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig123"}, "token"),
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
            with patch.dict(os.environ, env, clear=True):
                self.assertFalse(hooks._enabled(root))
                self.assertFalse(
                    hooks.emit_hook_event(root, "check_run", {"check_id": "c", "status": "passed"}, contributor="tester")
                )
                self.assertFalse((root / ".analytics-local" / "outbox.jsonl").exists())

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

    def test_constants_and_t3_collector_avoid_python_311_only_imports(self):
        for rel in ("tools/dev_analytics/constants.py", "tools/dev_analytics/collectors/t3_collector.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("from datetime import UTC", src)
            self.assertNotRegex(src, r"(?m)^from enum import StrEnum$")


if __name__ == "__main__":
    unittest.main()
