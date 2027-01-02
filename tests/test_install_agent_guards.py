"""Tests for tools/install-agent-guards: both workspace repos, idempotence, --check.

Everything runs in temporary directories (CODEX_HOME and CLAUDE_CONFIG_DIR are
redirected); the real ~/.codex, ~/.claude and git config are never touched.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_guard_main import git_env, make_repo  # noqa: E402

DEV_FILES = (".claude/settings.json", ".codex/rules/guards.rules", ".githooks/pre-push",
             ".claude/hooks/guard.sh", ".claude/hooks/guard_bash.py",
             "tools/session_log_validator.py", "tools/session_store.py", "tools/session_usage.py",
             "tools/t3_usage.py", "tools/install-agent-guards.py")
BASE_FILES = (".claude/settings.json", ".codex/rules/guards.rules", ".githooks/pre-push")


class HookLauncherTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "install_agent_guards", REPO / "tools/install-agent-guards.py")
        self.installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.installer)

    def test_same_second_retired_then_added(self):
        tool = self.installer
        with tempfile.TemporaryDirectory() as root, patch.object(tool, "claude_home", return_value=Path(root)), \
                patch.object(tool.time, "strftime", return_value="fixed"), patch("sys.stdout"):
            path = Path(root) / "settings.json"
            original = b'{"permissions":{"deny":["Bash(gh pr merge*)"]}}\r\n'
            path.write_bytes(original)
            path.chmod(0o640)
            mode = path.stat().st_mode
            tool.drop_retired_deny([])
            intermediate = path.read_bytes()
            data, old = tool.read_user_settings(path)
            self.assertEqual(data["permissions"]["deny"], [])
            data["permissions"]["deny"].append("new")
            tool.write_with_backup(path, old, data, [])
            self.assertCountEqual([p.read_bytes() for p in path.parent.glob("settings.json.bak-*")],
                                  [original, intermediate])
            self.assertEqual(path.stat().st_mode, mode)

    def test_atomic_failure_keeps_original_and_cleans_temp(self):
        tool = self.installer
        with tempfile.TemporaryDirectory() as root, patch("sys.stdout"):
            path = Path(root) / "hooks.json"
            path.write_bytes(b"{}")
            def fail_replace(src, dst):
                self.assertEqual(Path(src).parent, path.parent)
                self.assertEqual(Path(dst), path)
                self.assertEqual(json.loads(Path(src).read_bytes()), {"new": True})
                raise OSError("replace failed")
            with patch.object(tool.os, "replace", side_effect=fail_replace), \
                    patch.object(tool.os, "fsync", wraps=tool.os.fsync) as sync:
                with self.assertRaisesRegex(OSError, "replace failed"):
                    tool.write_with_backup(path, "{}", {"new": True}, [])
                self.assertTrue(sync.called)
            self.assertEqual(path.read_bytes(), b"{}")
            self.assertEqual(set(path.parent.iterdir()) - set(path.parent.glob("hooks.json.bak-*")), {path})

    def test_malformed_fields(self):
        tool = self.installer
        with patch.object(tool, "codex_hook_groups", return_value=[{"matcher": "test"}]):
            for bad in (None, "bad", 123, [1], [], {}):
                with self.subTest(bad=bad):
                    self.assertEqual(tool.retired_in({"permissions": bad}), [])
                    self.assertEqual(tool.retired_in({"permissions": {"deny": bad}}), [])
                for data in ({"hooks": bad}, {"hooks": {"PreToolUse": bad}}):
                    for check, expected in ((tool.codex_hooks_present, []),
                                            (tool.codex_hooks_missing, [{"matcher": "test"}])):
                        with self.subTest(data=data, check=check.__name__):
                            self.assertEqual(check(data, REPO), expected)

    def test_windows_main_checkout_uses_forward_slashes_in_shell_argv(self):
        main_checkout = PureWindowsPath(r"C:\x y\repo")
        result = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch.object(self.installer, "main_checkout", return_value=main_checkout), \
                patch.object(self.installer.subprocess, "run", return_value=result) as run:
            ok, error = self.installer.launcher_ok(Path("worktree"))

        self.assertTrue(ok, error)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0],
                         ["sh", "C:/x y/repo/.claude/hooks/guard.sh"])

    def test_hook_exit_two_is_reported_as_failure(self):
        result = subprocess.CompletedProcess([], 2, stdout="", stderr="hook rejected request\n")
        with patch.object(self.installer, "main_checkout", return_value=Path("repo")), \
                patch.object(self.installer.subprocess, "run", return_value=result) as run:
            ok, error = self.installer.launcher_ok(Path("worktree"))

        run.assert_called_once()
        self.assertFalse(ok)
        self.assertEqual(error, "hook rejected request")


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
        self.claude = self.tmp / "claude"
        self.claude.mkdir()
        (self.claude / "settings.json").write_text(json.dumps({
            "theme": "dark",
            "permissions": {"allow": ["Bash(ls *)"], "deny": ["Bash(rm -rf *)"]}}))
        self.env.update({"HOME": str(self.tmp / "home"), "CLAUDE_CONFIG_DIR": str(self.claude),
                         "CODEX_HOME": str(self.tmp / "codex")})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(self.dev / "tools/install-agent-guards.py"),
                               *args], env=self.env, capture_output=True, text=True,
                              encoding="utf-8", timeout=60)

    def hooks_path(self, repo):
        return subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath"], env=self.env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()

    def claude_settings(self):
        return json.loads((self.claude / "settings.json").read_text())

    def test_missing_session_store_fails_check(self):
        self.assertEqual(self.run_tool().returncode, 0)
        (self.dev / "tools/session_store.py").unlink()
        result = self.run_tool("--check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("session_log_validator", result.stdout)

    def test_missing_validator_fails_check(self):
        self.assertEqual(self.run_tool().returncode, 0)
        (self.dev / "tools/session_log_validator.py").unlink()
        result = self.run_tool("--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("session_log_validator", result.stdout)

    def test_install_both_repos_is_idempotent_and_leaves_claude_alone(self):
        original = (self.claude / "settings.json").read_bytes()
        before = self.run_tool("--check")
        self.assertEqual(before.returncode, 1)
        self.assertEqual(len(json.loads(before.stdout)["repos"]), 2)

        first = self.run_tool()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("[pig-game-base]", first.stdout)
        # user settings of Claude are not touched without --global-claude
        self.assertEqual((self.claude / "settings.json").read_bytes(), original)
        self.assertEqual(list(self.claude.glob("settings.json.bak-*")), [])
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

        check = self.run_tool("--check")
        self.assertEqual(check.returncode, 0, check.stdout)
        state = json.loads(check.stdout)
        self.assertTrue(state["ok"])
        self.assertTrue(all(r["hook_launcher"]["ok"] for r in state["repos"]))

    def test_global_claude_flag_merges_deny_and_keeps_user_keys(self):
        first = self.run_tool("--global-claude")
        self.assertEqual(first.returncode, 0, first.stderr)
        data = self.claude_settings()
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(data["permissions"]["allow"], ["Bash(ls *)"])
        deny = json.loads((REPO / ".claude/settings.json").read_text())["permissions"]["deny"]
        self.assertEqual(data["permissions"]["deny"][:1], ["Bash(rm -rf *)"])
        for rule in deny:
            self.assertIn(rule, data["permissions"]["deny"])
        self.assertEqual(self.run_tool("--global-claude").returncode, 0)
        self.assertEqual(len(list(self.claude.glob("settings.json.bak-*"))), 1)
        self.assertEqual(self.run_tool("--check", "--global-claude").returncode, 0)

    def commit_all(self, repo):
        for cmd in (["add", "-A"], ["commit", "-q", "-m", "guards"]):
            subprocess.run(["git", "-C", str(repo), *cmd], env=self.env, check=True,
                           capture_output=True, timeout=60)

    def codex_commands(self):
        path = self.tmp / "codex/hooks.json"
        if not path.exists():
            return []
        groups = json.loads(path.read_text())["hooks"]["PreToolUse"]
        return [g["hooks"][0]["command"] for g in groups]

    def test_install_from_worktree_registers_main_checkout_path(self):
        self.commit_all(self.dev)
        wt = self.tmp / "work/worktrees/pig-dev-guards-wt"
        wt.parent.mkdir()
        subprocess.run(["git", "-C", str(self.dev), "worktree", "add", "-q", "-b", "task/wt",
                        str(wt)], env=self.env, check=True, timeout=60)
        out = subprocess.run([sys.executable, str(wt / "tools/install-agent-guards.py"),
                              "--repo", str(wt)], env=self.env, capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        main_hook = (self.dev.resolve() / ".claude/hooks/guard.sh").as_posix()
        self.assertEqual(set(self.codex_commands()), {f'sh "{main_hook}"'})
        self.assertEqual(len(self.codex_commands()), 2)
        # the rules file is named after the repository, not after the worktree directory
        self.assertTrue((self.tmp / "codex/rules/pig-guards.rules").exists())
        # a second install from the main checkout adds no second group
        self.assertEqual(self.run_tool("--repo", str(self.dev)).returncode, 0)
        self.assertEqual(len(self.codex_commands()), 2)
        # removing the worktree leaves the registered hook valid
        subprocess.run(["git", "-C", str(self.dev), "worktree", "remove", "--force", str(wt)],
                       env=self.env, check=True, timeout=60)
        self.assertTrue(Path(main_hook).exists())

    def test_base_worktree_gets_base_rules_name(self):
        self.commit_all(self.base)
        wt = self.tmp / "work/worktrees/pig-base-guards"
        wt.parent.mkdir(exist_ok=True)
        subprocess.run(["git", "-C", str(self.base), "worktree", "add", "-q", "-b", "task/wt",
                        str(wt)], env=self.env, check=True, timeout=60)
        out = self.run_tool("--repo", str(wt))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([p.name for p in (self.tmp / "codex/rules").iterdir()],
                         ["pig-guards-base.rules"])

    def test_uninstall_restores_everything(self):
        subprocess.run(["git", "-C", str(self.dev), "config", "core.hooksPath", "old-hooks"],
                       env=self.env, check=True, timeout=60)
        self.assertEqual(self.run_tool("--global-claude").returncode, 0)
        self.assertEqual(self.hooks_path(self.dev), ".githooks")
        prev = subprocess.run(["git", "-C", str(self.dev), "config", "pig.prevHooksPath"],
                              env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()
        self.assertEqual(prev, "old-hooks")
        # a second install must not overwrite the saved value with .githooks
        self.assertEqual(self.run_tool().returncode, 0)

        out = self.run_tool("--uninstall", "--global-claude")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.hooks_path(self.dev), "old-hooks")
        self.assertEqual(self.hooks_path(self.base), "")
        self.assertEqual(list((self.tmp / "codex/rules").iterdir()), [])
        self.assertEqual(self.codex_commands(), [])
        self.assertEqual(self.claude_settings()["permissions"]["deny"], ["Bash(rm -rf *)"])
        pig = subprocess.run(["git", "-C", str(self.dev), "config", "--get", "pig.prevHooksPath"],
                             env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertNotEqual(pig.returncode, 0)

    def test_check_fails_when_sibling_not_installed(self):
        self.assertEqual(self.run_tool("--repo", str(self.dev)).returncode, 0)
        subprocess.run(["git", "-C", str(self.dev), "config", "core.hooksPath", ".githooks"],
                       env=self.env, check=True, timeout=60)
        self.assertEqual(self.run_tool("--check", "--repo", str(self.dev)).returncode, 0)
        out = self.run_tool("--check")
        self.assertEqual(out.returncode, 1)
        repos = json.loads(out.stdout)["repos"]
        self.assertFalse(repos[1]["hooks_path"]["ok"])

    def test_retired_merge_deny_is_removed_without_global_flag(self):
        # an older --global-claude install put the ban on gh pr merge into the user settings
        retired = ["Bash(gh pr merge*)", "Bash(gh -R * pr merge*)", "Bash(gh --repo * pr merge*)",
                   "Bash(gh pr -R * merge*)", "Bash(gh pr --repo * merge*)"]
        (self.claude / "settings.json").write_text(json.dumps({
            "theme": "dark",
            "permissions": {"deny": ["Bash(rm -rf *)", *retired, "Bash(git push --force*)"]}}))
        check = self.run_tool("--check")
        self.assertEqual(check.returncode, 1, check.stdout)
        claude = json.loads(check.stdout)["repos"][0]["claude_deny"]
        self.assertEqual(claude["retired"], retired)
        self.assertFalse(claude["ok"])

        out = self.run_tool()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("устаревшие правила deny", out.stdout)
        data = self.claude_settings()
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(data["permissions"]["deny"], ["Bash(rm -rf *)", "Bash(git push --force*)"])
        self.assertEqual(len(list(self.claude.glob("settings.json.bak-*"))), 1)
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_outdated_codex_rules_are_replaced(self):
        self.assertEqual(self.run_tool().returncode, 0)
        rules = self.tmp / "codex/rules/pig-guards.rules"
        rules.write_text('prefix_rule(pattern = ["gh", "pr", "merge"], decision = "forbidden")\n')
        check = self.run_tool("--check")
        self.assertEqual(check.returncode, 1)
        self.assertFalse(json.loads(check.stdout)["repos"][0]["codex_rules"]["ok"])
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertEqual(rules.read_bytes(), (REPO / ".codex/rules/guards.rules").read_bytes())
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_invalid_lists_report_errors_without_overwriting(self):
        settings = self.claude / "settings.json"
        hooks = self.tmp / "codex/hooks.json"
        hooks.parent.mkdir()
        settings.write_bytes(b'{"permissions":{"deny":[{}]}}')
        hooks.write_bytes(b'{"hooks":{"PreToolUse":123}}')
        args = ("--global-claude", "--repo", str(self.dev))
        check = self.run_tool("--check", *args)
        self.assertEqual(check.returncode, 1)
        state = json.loads(check.stdout)["repos"][0]
        for key in ("claude_deny", "codex_hooks"):
            self.assertTrue(state[key]["error"])
        self.assertEqual(self.run_tool(*args).returncode, 2)
        self.assertEqual(settings.read_bytes(), b'{"permissions":{"deny":[{}]}}')
        self.assertEqual(self.run_tool("--repo", str(self.dev)).returncode, 2)
        self.assertEqual(hooks.read_bytes(), b'{"hooks":{"PreToolUse":123}}')

    def test_mixed_deny_list_still_reports_and_blocks_retired_rule(self):
        settings = self.claude / "settings.json"
        raw = b'{"permissions":{"deny":["Bash(gh pr merge*)",42]}}'
        settings.write_bytes(raw)
        check = self.run_tool("--check", "--repo", str(self.dev))
        self.assertEqual(check.returncode, 1, check.stdout)
        self.assertEqual(json.loads(check.stdout)["repos"][0]["claude_deny"]["retired"],
                         ["Bash(gh pr merge*)"])
        out = self.run_tool("--repo", str(self.dev))
        self.assertEqual(out.returncode, 2, out.stdout)
        self.assertEqual(settings.read_bytes(), raw)

    def test_uninstall_rejects_mixed_codex_hook_list(self):
        self.assertEqual(self.run_tool("--repo", str(self.dev)).returncode, 0)
        hooks = self.tmp / "codex/hooks.json"
        data = json.loads(hooks.read_text())
        data["hooks"]["PreToolUse"].append(42)
        hooks.write_text(json.dumps(data))
        raw = hooks.read_bytes()
        out = self.run_tool("--uninstall", "--repo", str(self.dev))
        self.assertEqual(out.returncode, 2, out.stdout)
        self.assertEqual(hooks.read_bytes(), raw)
        self.assertEqual(self.hooks_path(self.dev), ".githooks")

    def test_broken_user_settings_are_not_clobbered(self):
        (self.claude / "settings.json").write_text("{ not json")
        self.assertEqual(self.run_tool().returncode, 0)  # not read without --global-claude
        out = self.run_tool("--global-claude")
        self.assertEqual(out.returncode, 2)
        self.assertEqual((self.claude / "settings.json").read_text(), "{ not json")


if __name__ == "__main__":
    unittest.main()
