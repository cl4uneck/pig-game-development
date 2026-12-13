import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import log_session
import supervisor_sync


class TestAstra63Policy(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="astra_policy_"))
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "library.md", "subagents.md", "skills.md", "README.md"):
            shutil.copy2(ROOT / name, self.tmp / name)
        for name in ("templates", ".github", "docs"):
            if (ROOT / name).is_dir():
                shutil.copytree(ROOT / name, self.tmp / name)
        (self.tmp / "tools").mkdir()
        shutil.copy2(ROOT / "tools" / "pricing.json", self.tmp / "tools" / "pricing.json")
        self.session = self.tmp / "logs" / "sessions" / "s1.json"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def call(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return log_session.main(["--root", str(self.tmp), *args])

    def init(self, effort="medium"):
        return self.call("init", "--contributor", "cl4uneck", "--milestone", "M0", "--branch", "test",
                         "--orchestrator-model", "codex/gpt-6.3-astra", "--orchestrator-effort", effort,
                         "--session-id", "s1")

    def add(self, role, model, effort):
        return self.call("add-task", "--session", str(self.session), "--task-id", "T1", "--title", "Test",
                         "--role", role, "--model", model, "--effort", effort, "--active-sec", "60")

    def test_astra_runs_are_accepted_by_logger_and_supervisor(self):
        self.assertEqual(self.init(), 0)
        for model in ("codex/gpt-6.3-astra", "codex/gpt-6.2-astra", "openrouter/openai/astra"):
            for role in ("gameplay-programmer", "debugger", "code-reviewer", "pr-reviewer"):
                with self.subTest(model=model, role=role):
                    self.assertEqual(self.add(role, model, "high"), 0)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(supervisor_sync.main(["--root", str(self.tmp), "--dry-run"]), 0)

    def test_historical_review_remains_readable_but_new_run_is_checked(self):
        self.assertEqual(self.init(), 0)
        self.assertEqual(self.add("pr-reviewer", "codex/gpt-6.3-astra", "high"), 0)
        recorded = json.loads(self.session.read_text(encoding="utf-8"))
        recorded["date"] = "2026-12-12"
        recorded["tasks"][0]["runs"][0]["model"] = "anthropic/claude-fable"
        self.session.write_text(json.dumps(recorded), encoding="utf-8")
        self.assertEqual(self.add("pr-reviewer", "anthropic/claude-fable", "high"), 2)
        self.assertEqual(self.add("pr-reviewer", "codex/gpt-6.2-astra", "high"), 0)
        _, violations = supervisor_sync.aggregate(self.tmp)
        self.assertEqual(violations, [])

    def test_3d_artist_logging_requires_exact_model_and_effort(self):
        self.assertEqual(self.init(), 0)
        for model, effort in (('codex/gpt-6.3-astra', 'medium'),
                              ('codex/gpt-6.2-astra', 'high'),
                              ('codex/gpt-6.1-terra', 'high')):
            self.assertEqual(self.add('3d-artist', model, effort), 2)
        self.assertEqual(self.add('3d-artist', 'codex/gpt-6.3-astra', 'high'), 0)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(supervisor_sync.main(['--root', str(self.tmp), '--dry-run']), 0)

    def test_cost_matching(self):
        pricing = log_session.load_pricing(self.tmp)
        self.assertIn("astra", pricing["models"]["gpt-6.3-astra"]["aliases"])
        self.assertNotIn("astra", pricing["models"]["gpt-6.2-astra"]["aliases"])
        for model, cached, expected in (("codex/gpt-6.3-astra", 0, 48.0),
                                         ("codex/gpt-6.3-astra", 500000, 44.2),
                                         ("codex/gpt-6.2-astra", 0, 125.0),
                                         ("astra", 0, 48.0),
                                         ("codex/gpt-6.2-sol", 0, 25.0),
                                         ("sol", 500000, 23.125)):
            with self.subTest(model=model, cached=cached):
                self.assertAlmostEqual(log_session.estimate_cost_usd(model, 1000000, cached, 1000000, pricing), expected)
        # Equal-length matches retain the first model's pricing.
        pricing = {"models": {"first": {"aliases": ["abc"], "input": 1, "cached_input": 0, "output": 0},
                              "second": {"aliases": ["xyz"], "input": 2, "cached_input": 0, "output": 0}}}
        self.assertEqual(log_session.estimate_cost_usd("abc-xyz", 1000000, 0, 0, pricing), 1)

    def test_effort_policy(self):
        for effort in ("xhigh", "max", "ultra", "persistent"):
            with self.subTest(effort=effort):
                self.session.unlink(missing_ok=True)
                self.assertEqual(self.init(effort), 0)
                self.assertEqual(self.add("orchestrator", "codex/gpt-6.3-astra", effort), 0)
        before = self.session.read_bytes()
        for role in ("gameplay-programmer", "pr-reviewer", "3d-artist"):
            for effort in ("persistent", "ultra", "max"):
                with self.subTest(role=role, effort=effort):
                    self.assertEqual(self.add(role, "codex/gpt-6.3-astra", effort), 2)
                    self.assertEqual(self.session.read_bytes(), before)
        self.assertEqual(self.add("build-runner", "openrouter/meta/muse-ember-1.1:free", "max"), 2)
        self.assertEqual(log_session.is_banned_subagent_effort("PERSISTENT", "pr-reviewer"), "persistent")


if __name__ == "__main__":
    unittest.main()
