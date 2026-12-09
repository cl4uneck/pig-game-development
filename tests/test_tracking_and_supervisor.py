import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import contributor  # noqa: E402
import log_session  # noqa: E402
import supervisor_sync  # noqa: E402
import timer  # noqa: E402


class TestTrackingAndSupervisor(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pig_test_track_"))
        for fname in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "library.md", "subagents.md", "skills.md", "README.md"):
            shutil.copy2(ROOT / fname, self.tmp / fname)
        (self.tmp / "tools").mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "tools" / "pricing.json", self.tmp / "tools" / "pricing.json")
        shutil.copytree(ROOT / "templates", self.tmp / "templates")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_contributor_ensure_and_check(self) -> None:
        self.assertEqual(contributor.main(["--root", str(self.tmp), "check", "cl4uneck"]), 2)
        self.assertEqual(contributor.main(["--root", str(self.tmp), "ensure", "cl4uneck"]), 0)
        self.assertEqual(contributor.main(["--root", str(self.tmp), "check", "cl4uneck"]), 0)

    def test_timer_from_runs_excludes_idle_gaps(self) -> None:
        runs = [
            {"startedAt": "2026-12-09T10:00:00Z", "completedAt": "2026-12-09T10:02:00Z"},
            # 2-hour human idle gap excluded!
            {"startedAt": "2026-12-09T12:00:00Z", "completedAt": "2026-12-09T12:03:00Z"},
        ]
        res = timer.compute_runs_seconds(runs, merge_overlaps=False)
        self.assertEqual(res["runs_counted"], 2)
        self.assertEqual(res["agent_seconds_total"], 300)

    def test_banned_ultra_models_rejected_for_subagents(self) -> None:
        rc = log_session.main(
            [
                "--root",
                str(self.tmp),
                "init",
                "--contributor",
                "cl4uneck",
                "--milestone",
                "M0",
                "--branch",
                "m0/test",
                "--lead-model",
                "antigravity/gemini-4-neon",
                "--lead-effort",
                "high",
                "--session-id",
                "s1",
            ]
        )
        self.assertEqual(rc, 0)
        sfile = self.tmp / "logs" / "sessions" / "s1.json"

        for banned_model in ("codex/gpt-6.2-astra", "anthropic/claude-fable-1"):
            rc_ban = log_session.main(
                [
                    "--root",
                    str(self.tmp),
                    "add-task",
                    "--session",
                    str(sfile),
                    "--task-id",
                    "M0-T99",
                    "--title",
                    "Banned test",
                    "--role",
                    "gameplay-programmer",
                    "--model",
                    banned_model,
                    "--effort",
                    "high",
                    "--active-sec",
                    "60",
                ]
            )
            self.assertEqual(rc_ban, 2)

        # Exception: pr-reviewer IS allowed to use ultra-models (Astra / Fable) on medium-high effort
        for allowed_pr_model in ("codex/gpt-6.2-astra", "anthropic/claude-fable-1"):
            rc_pr = log_session.main(
                [
                    "--root",
                    str(self.tmp),
                    "add-task",
                    "--session",
                    str(sfile),
                    "--task-id",
                    "M0-PR",
                    "--title",
                    "Milestone M0 PR review",
                    "--role",
                    "pr-reviewer",
                    "--model",
                    allowed_pr_model,
                    "--effort",
                    "high",
                    "--active-sec",
                    "120",
                    "--tokens-in",
                    "50000",
                    "--tokens-cached",
                    "10000",
                    "--tokens-out",
                    "4000",
                    "--accuracy",
                    "exact",
                ]
            )
            self.assertEqual(rc_pr, 0)

        self.assertEqual(supervisor_sync.main(["--root", str(self.tmp), "--dry-run"]), 0)

    def test_multi_contributor_supervisor_sync(self) -> None:
        contributor.ensure_profile(self.tmp, "cl4uneck")
        contributor.ensure_profile(self.tmp, "teammate2")

        # Session 1 by cl4uneck
        log_session.main(
            [
                "--root",
                str(self.tmp),
                "init",
                "--contributor",
                "cl4uneck",
                "--milestone",
                "M0",
                "--branch",
                "m0/setup",
                "--lead-model",
                "antigravity/gemini-4-neon",
                "--lead-effort",
                "high",
                "--session-id",
                "2026-12-09_cl4uneck_M0_01",
            ]
        )
        s1 = self.tmp / "logs" / "sessions" / "2026-12-09_cl4uneck_M0_01.json"
        rc1 = log_session.main(
            [
                "--root",
                str(self.tmp),
                "add-task",
                "--session",
                str(s1),
                "--task-id",
                "M0-T1",
                "--title",
                "Init movement",
                "--role",
                "gameplay-programmer",
                "--model",
                "codex/gpt-6.1-terra",
                "--effort",
                "medium",
                "--active-sec",
                "600",
                "--tokens-in",
                "100000",
                "--tokens-cached",
                "50000",
                "--tokens-out",
                "10000",
                "--accuracy",
                "exact",
                "--skills",
                "task-delegation,my-personal-skill",
                "--tools",
                "parallel_test_runner.py,custom-helper.sh",
                "--parallel-tests",
                "--suites-total",
                "4",
                "--suites-passed",
                "4",
            ]
        )
        self.assertEqual(rc1, 0)

        # Session 2 by teammate2
        log_session.main(
            [
                "--root",
                str(self.tmp),
                "init",
                "--contributor",
                "teammate2",
                "--milestone",
                "M1",
                "--branch",
                "m1/netcode",
                "--lead-model",
                "anthropic/claude-opus-5-5",
                "--lead-effort",
                "medium",
                "--session-id",
                "2026-12-09_teammate2_M1_01",
            ]
        )
        s2 = self.tmp / "logs" / "sessions" / "2026-12-09_teammate2_M1_01.json"
        rc2 = log_session.main(
            [
                "--root",
                str(self.tmp),
                "add-task",
                "--session",
                str(s2),
                "--task-id",
                "M1-T1",
                "--title",
                "Lobby sync",
                "--role",
                "netcode-programmer",
                "--model",
                "deepseek/deepseek-v4.1-reasoner",
                "--effort",
                "high",
                "--active-sec",
                "300",
                "--tokens-in",
                "80000",
                "--tokens-cached",
                "20000",
                "--tokens-out",
                "5000",
                "--accuracy",
                "exact",
                "--skills",
                "task-delegation",
                "--tools",
                "kb_lookup.py",
            ]
        )
        self.assertEqual(rc2, 0)

        rc_sync = supervisor_sync.main(["--root", str(self.tmp), "--check-links"])
        self.assertEqual(rc_sync, 0)

        readme = (self.tmp / "README.md").read_text(encoding="utf-8")
        self.assertIn("| `cl4uneck` | 1 | M0 | 10m | 67% | `codex/gpt-6.1-terra` (`medium`) |", readme)
        self.assertIn("| `teammate2` | 1 | M1 | 5m | 33% | `deepseek/deepseek-v4.1-reasoner` (`high`) |", readme)
        self.assertIn("| `skill` | `my-personal-skill` | `external` | 1 | 1 |", readme)
        self.assertIn("| `skill` | `task-delegation` | `home` | 2 | 2 |", readme)
        self.assertIn("| `tool` | `custom-helper.sh` | `external` | 1 | 1 |", readme)
        self.assertIn("### Расход токенов (внизу, по контрибьюторам и итого)", readme)

        p1 = json.loads((self.tmp / "logs" / "contributors" / "cl4uneck.json").read_text(encoding="utf-8"))
        self.assertEqual(p1["top_effort"], "medium")
        self.assertGreater(p1["estimated_api_cost_usd"], 0.0)


if __name__ == "__main__":
    unittest.main()
