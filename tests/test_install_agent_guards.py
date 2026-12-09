"""Tests for tools/install-agent-guards: both workspace repos, idempotence, --check.

Everything runs in temporary directories (CODEX_HOME and CLAUDE_CONFIG_DIR are
redirected); the real ~/.codex, ~/.claude and git config are never touched.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_guard_main import git_env, make_repo  # noqa: E402

DEV_FILES = (".claude/settings.json", ".codex/rules/guards.rules", ".githooks/pre-push",
             ".claude/hooks/guard.sh", ".claude/hooks/guard_bash.py")
BASE_FILES = (".claude/settings.json", ".codex/rules/guards.rules", ".githooks/pre-push")


class InstallAgentGuardsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = git_env(self.tmp)
        ws = self.tmp / "work"
        ws.mkdir()
        self.dev = make_repo(ws, "pig-game-development", "task/1", env=self.env)
        self.base = make_repo(ws, "pig-game-base", "task/1", env=self.env)
        for repo, files in ((self.dev, DEV_FILES), (self.base, BASE_FILES)):
            for rel in files:
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / rel, repo / rel)
        (self.dev / "tools").mkdir()
        shutil.copyfile(REPO / "tools/install-agent-guards.py",
                        self.dev / "tools/install-agent-guards.py")
        self.claude = self.tmp / "claude"
        self.claude.mkdir()
        (self.claude / "settings.json").write_text(json.dumps({
            "theme": "dark",
            "permissions": {"allow": ["Bash(ls *)"], "deny": ["Bash(rm -rf *)"]}}))
        self.env.update({"CLAUDE_CONFIG_DIR": str(self.claude),
                         "CODEX_HOME": str(self.tmp / "codex")})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(self.dev / "tools/install-agent-guards.py"),
                               *args], env=self.env, capture_output=True, text=True,
                              encoding="utf-8")

    def hooks_path(self, repo):
        return subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath"], env=self.env,
                              capture_output=True, text=True).stdout.strip()

    def test_install_both_repos_is_idempotent_and_keeps_user_keys(self):
        before = self.run_tool("--check")
        self.assertEqual(before.returncode, 1)
        self.assertEqual(len(json.loads(before.stdout)["repos"]), 2)

        first = self.run_tool()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("[pig-game-base]", first.stdout)
        data = json.loads((self.claude / "settings.json").read_text())
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(data["permissions"]["allow"], ["Bash(ls *)"])
        deny = json.loads((REPO / ".claude/settings.json").read_text())["permissions"]["deny"]
        self.assertEqual(data["permissions"]["deny"][:1], ["Bash(rm -rf *)"])
        for rule in deny:
            self.assertIn(rule, data["permissions"]["deny"])
        self.assertEqual(self.hooks_path(self.dev), ".githooks")
        self.assertEqual(self.hooks_path(self.base), ".githooks")
        rules = self.tmp / "codex/rules"
        self.assertEqual((rules / "pig-guards.rules").read_bytes(),
                         (REPO / ".codex/rules/guards.rules").read_bytes())
        self.assertTrue((rules / "pig-guards-base.rules").exists())
        hooks = json.loads((self.tmp / "codex/hooks.json").read_text())["hooks"]["PreToolUse"]
        self.assertEqual(len(hooks), 2)  # only the development repo has the hook scripts
        self.assertIn("pig-game-development/.claude/hooks/guard.sh", hooks[0]["hooks"][0]["command"])
        self.assertFalse((self.dev / ".git/hooks/pre-push").exists())

        second = self.run_tool()
        self.assertEqual(second.returncode, 0)
        self.assertEqual(second.stdout.count("всё уже установлено"), 2)
        self.assertEqual(len(list(self.claude.glob("settings.json.bak-*"))), 1)

        check = self.run_tool("--check")
        self.assertEqual(check.returncode, 0, check.stdout)
        state = json.loads(check.stdout)
        self.assertTrue(state["ok"])
        self.assertTrue(all(r["hook_launcher"]["ok"] for r in state["repos"]))

    def test_check_fails_when_sibling_not_installed(self):
        self.assertEqual(self.run_tool("--repo", str(self.dev)).returncode, 0)
        subprocess.run(["git", "-C", str(self.dev), "config", "core.hooksPath", ".githooks"],
                       env=self.env, check=True)
        self.assertEqual(self.run_tool("--check", "--repo", str(self.dev)).returncode, 0)
        out = self.run_tool("--check")
        self.assertEqual(out.returncode, 1)
        repos = json.loads(out.stdout)["repos"]
        self.assertFalse(repos[1]["hooks_path"]["ok"])

    def test_broken_user_settings_are_not_clobbered(self):
        (self.claude / "settings.json").write_text("{ not json")
        out = self.run_tool()
        self.assertEqual(out.returncode, 2)
        self.assertEqual((self.claude / "settings.json").read_text(), "{ not json")


if __name__ == "__main__":
    unittest.main()
