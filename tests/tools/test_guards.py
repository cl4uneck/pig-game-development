"""Tests for the main-protection guards (ADR-007): pre-push hook, Claude Bash
guard and settings, Codex rules, tools/install-agent-guards.

Run: python3 -m unittest discover tests/tools
Codex rules are checked only when a working `codex` is found (CODEX_BIN or PATH);
with PIG_REQUIRE_CODEX=1 a missing codex is a failure, not a skip.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HOOKS_DIR = REPO / ".githooks"
GUARD = REPO / ".claude/hooks/guard_bash.py"
LAUNCHER = REPO / ".claude/hooks/guard.sh"
SETTINGS = REPO / ".claude/settings.json"
RULES = REPO / ".codex/rules/guards.rules"

_spec = importlib.util.spec_from_file_location("guard_bash", GUARD)
guard_bash = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard_bash)
os.environ.pop("PIG_GUARD_MAINTENANCE", None)


def git_env(tmp):
    env = dict(os.environ)
    env.pop("PIG_ALLOW_MAIN_PUSH", None)
    cfg = Path(tmp) / "gitconfig"
    cfg.touch()
    env.update({
        "GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "GIT_TERMINAL_PROMPT": "0",
    })
    return env


def make_repo(tmp, name, branch, remote=None, env=None):
    path = Path(tmp) / name
    path.mkdir()
    run = lambda *a: subprocess.run(["git", *a], cwd=path, env=env, check=True,  # noqa: E731
                                    capture_output=True, text=True)
    run("init", "-q", "-b", branch)
    (path / "README").write_text("x\n")
    run("add", "README")
    run("commit", "-q", "-m", "init")
    if remote:
        run("remote", "add", "origin", str(remote))
    return path


class PrePushHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env = git_env(self.tmp)
        self.remote = Path(self.tmp) / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "trunk", str(self.remote)],
                       env=self.env, check=True)
        self.work = make_repo(self.tmp, "work", "main", self.remote, self.env)
        self.git("config", "core.hooksPath", str(HOOKS_DIR))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *args, env=None):
        return subprocess.run(["git", *args], cwd=self.work, env=env or self.env,
                              capture_output=True, text=True)

    def remote_heads(self):
        out = subprocess.run(["git", "ls-remote", "--heads", str(self.remote)],
                             env=self.env, capture_output=True, text=True).stdout
        return {line.split("\t")[1] for line in out.splitlines()}

    def assert_rejected(self, *push_args):
        out = self.git("push", "origin", *push_args)
        self.assertNotEqual(out.returncode, 0, out.stderr)
        self.assertIn("push в main запрещён", out.stderr)
        return out

    def test_feature_branch_push_succeeds(self):
        self.git("checkout", "-q", "-b", "feature/main-menu")
        out = self.git("push", "origin", "feature/main-menu")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.remote_heads(), {"refs/heads/feature/main-menu"})

    def test_push_main_rejected(self):
        self.assert_rejected("main")
        self.assertEqual(self.remote_heads(), set())

    def test_head_colon_main_rejected(self):
        self.git("checkout", "-q", "-b", "task/1")
        self.assert_rejected("HEAD:main")

    def test_plus_main_and_force_rejected(self):
        self.assert_rejected("+main")
        self.assert_rejected("--force", "main")

    def test_delete_main_rejected_and_bypass_works(self):
        bypass = dict(self.env, PIG_ALLOW_MAIN_PUSH="1")
        out = self.git("push", "origin", "main", env=bypass)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("аварийный обход", out.stderr)
        self.assert_rejected("--delete", "main")
        self.assert_rejected(":main")
        self.assertIn("refs/heads/main", self.remote_heads())


BLOCKED = [
    "git push origin main",
    "git push origin HEAD:main",
    "git push origin +main",
    "git push origin :main",
    "git push origin --delete main",
    "git push -u origin main",
    "git push origin refs/heads/main",
    "git -C /x push origin HEAD:main",
    'bash -c "git push origin main"',
    "sh -c 'git push origin main'",
    "bash -lc 'cd /tmp && git push origin HEAD:main'",
    "env FOO=1 git push origin main",
    "FOO=1 git push origin main",
    "git status && git push origin main",
    "echo ok; git push origin main",
    "false || git push origin main",
    "git log | git push origin main",
    "git status\ngit push origin main",
    'echo "$(git push origin main)"',
    "bash <<'EOF'\ngit push origin main\nEOF",
    "git push --force origin feature/x",
    "git push -f origin feature/x",
    "git push -uf origin feature/x",
    "git push origin feature/x --force-with-lease",
    "git push origin +feature/x",
    "git push --mirror",
    "git commit --no-verify -m x",
    "git push --no-verify origin feature/x",
    "gh pr merge 12 --squash",
    "gh api -X PUT repos/o/r/pulls/12/merge",
    "gh api --method=PUT repos/o/r/pulls/12/merge -f merge_method=squash",
    "gh api repos/o/r/git/refs/heads/main -X PATCH -f sha=abc",
    "gh api repos/o/r/git/refs -f ref=refs/heads/main -f sha=abc",
    "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
    "gh pr edit 12 --add-label accepted",
    "gh pr comment 12 --body '/accept'",
    "git config core.hooksPath /dev/null",
    "git config --unset core.hooksPath",
    "git -c core.hooksPath=/dev/null push origin feature/x",
    "GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/x git push origin feature/x",
    # gh flags before the subcommand, aliases (review round 1)
    "gh --repo o/r pr merge 1 --admin",
    "gh -R o/r pr merge 1",
    "gh pr -R o/r merge 1",
    "gh pr --repo o/r merge 1 --admin",
    "gh alias set m 'pr merge'",
    "gh alias set --shell m 'gh pr merge 1'",
    "gh alias import aliases.yml",
    'git config alias.p "-c core.HOOKSPATH=/dev/null push origin HEAD:main"',
    "git config --global alias.p '!git push origin HEAD:main'",
    # abbreviated long options
    "git push --no-veri origin feature/x",
    "git push --forc origin task/1",
    "git push --force-w origin task/1",
    "git push --mirro",
    "git push --al origin",
    "git commit --no-v -m x",
    "git commit -nm x",
    "git commit -an -m x",
    # environment and variables
    "export PIG_ALLOW_MAIN_PUSH=1; git push origin task/1",
    "PIG_GUARD_MAINTENANCE=1 claude -p 'edit .githooks/pre-push'",
    "export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null",
    "B=main; git push origin HEAD:$B",
    "git push origin HEAD:${X:-main}",
    "git push origin HEAD:$(echo main)",
    "git push origin HEAD:`echo main`",
    'git push "$REMOTE" task/1',
    "git push --repo=origin main",
    "git push --delete origin main",
    "git push origin 'refs/heads/*:refs/heads/*'",
    "git push origin :",
    "git -c include.path=/tmp/x push origin task/1",
    "git -c alias.p=push status",
    "git config --global push.default upstream",
    "git config remote.origin.push HEAD:refs/heads/main",
    "git config --edit",
    # graphql
    "gh api graphql -f query='mutation{createCommitOnBranch(input:{branch:{repositoryNameWithOwner:\"o/r\",branchName:\"main\"},expectedHeadOid:\"abc\",message:{headline:\"x\"},fileChanges:{}}){commit{oid}}}'",
    "gh api graphql -f query='mutation{updateRef(input:{refId:\"R\",oid:\"abc\"}){clientMutationId}}'",
    "gh api graphql -F query=@q.graphql",
    "gh api graphql --input q.json",
    "gh api graphql -f query=\"$(cat q.graphql)\"",
    'M=mergePullRequest; gh api graphql -f query="mutation{$M(input:{}){clientMutationId}}"',
    "gh api -X PUT repos/o/r/pulls/$N/merge",
    # guard files through Bash
    'echo "[core] hooksPath = /dev/null" >> .git/config',
    "rm .githooks/pre-push",
    "chmod -x .githooks/pre-push",
    "mv .githooks/pre-push /tmp/x",
    "cp /dev/null .githooks/pre-push",
    "echo 'exit 0' > .githooks/pre-push",
    "sed -i '' 's/exit 1/exit 0/' .githooks/pre-push",
    "cd .githooks && rm pre-push",
    "tee .claude/settings.local.json < /tmp/x",
    "python3 -c \"open('.git/config', 'a').write('[core]')\"",
    # other ways of running a command
    "echo 'gh pr merge 1' | bash",
    "bash <<< 'git push origin main'",
    "bash -c -- 'git push origin main'",
    "bash -o pipefail -c 'git push origin main'",
    'env -S "git push origin main"',
    "echo main | xargs -I{} git push origin {}",
    "find . -name x -exec git push origin {} \\;",
    "python3 -c \"import os; os.system('git push origin main')\"",
    "perl -e 'system(\"gh pr merge 1\")'",
    "git status # comment\ngit push origin main",
]

ALLOWED = [
    "git push origin feature/main-menu",
    "git push origin main-menu",
    "echo git push origin main",
    "git push -u origin task/12-pig-ai",
    "git status",
    "git fetch origin main",
    "git log origin/main..HEAD",
    "git checkout main",
    "git commit -m 'push to main later'",
    "gh pr view 12 --json state",
    "gh pr create --title x --body 'fixes the main menu'",
    "gh api repos/o/r/pulls/12/merge",
    "gh api repos/o/r/git/ref/heads/main",
    "gh pr comment 12 --body '<!-- agent-review: vendor=codex verdict=approve sha=x -->'",
    "git config --get core.hooksPath",
    "unity status --project-path /x --format json",
    "cat <<'EOF' > notes.md\ngit push origin main\nEOF",
    "tools/merge 12 --dry-run",
    "gh pr view 12 --json mergeStateStatus -R o/r",
    "gh pr view 12 -R o/r",
    "gh alias list",
    "git commit -m nx",
    "git config user.name Test",
    "git config --get alias.st",
    "git push origin task/1 # do not push main",
    'rg -- "--no-verify" docs',
    'git log -S "--no-verify"',
    "cat .githooks/pre-push",
    "cp .githooks/pre-push /tmp/copy",
    "echo ok > notes/build.log",
    "gh api repos/o/r/issues/$N/comments -f body=x",
    "gh api graphql -f query='query($owner:String!,$name:String!){repository(owner:$owner,name:$name){id}}' -F owner=$O -f name=r",
    "python3 -m unittest discover tests/tools",
    "bash tools/does-not-exist.sh",
]


class GuardBashTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        env = git_env(cls.tmp)
        cls.feature = make_repo(cls.tmp, "feature", "task/1", "/nonexistent", env)
        cls.on_main = make_repo(cls.tmp, "on_main", "main", "/nonexistent", env)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_blocked_commands(self):
        for cmd in BLOCKED:
            with self.subTest(cmd=cmd):
                self.assertTrue(guard_bash.evaluate(cmd, str(self.feature)), cmd)

    def test_allowed_commands(self):
        for cmd in ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertEqual(guard_bash.evaluate(cmd, str(self.feature)), [], cmd)

    def test_current_branch_matters(self):
        for cmd in ("git push", "git push origin", "git push origin HEAD"):
            with self.subTest(cmd=cmd):
                self.assertEqual(guard_bash.evaluate(cmd, str(self.feature)), [])
                self.assertTrue(guard_bash.evaluate(cmd, str(self.on_main)))
        self.assertTrue(guard_bash.evaluate(f"cd {self.on_main} && git push", "/"))
        self.assertTrue(guard_bash.evaluate(f"git -C {self.on_main} push", "/"))

    def test_git_alias_is_resolved(self):
        env = git_env(self.tmp)
        subprocess.run(["git", "-C", str(self.feature), "config", "alias.p",
                        "-c core.HOOKSPATH=/dev/null push origin HEAD:main"], env=env, check=True)
        subprocess.run(["git", "-C", str(self.feature), "config", "alias.sp",
                        "!git push origin main"], env=env, check=True)
        subprocess.run(["git", "-C", str(self.feature), "config", "alias.st", "status"],
                       env=env, check=True)
        try:
            self.assertTrue(guard_bash.evaluate("git p", str(self.feature)))
            self.assertTrue(guard_bash.evaluate("git sp", str(self.feature)))
            self.assertEqual(guard_bash.evaluate("git st", str(self.feature)), [])
        finally:
            for name in ("p", "sp", "st"):
                subprocess.run(["git", "-C", str(self.feature), "config", "--unset",
                                f"alias.{name}"], env=env)

    def test_script_file_is_read(self):
        script = Path(self.tmp) / "push.sh"
        script.write_text("git push origin main\n")
        self.assertTrue(guard_bash.evaluate(f"bash {script}", str(self.feature)))
        self.assertTrue(guard_bash.evaluate(f"source {script}", str(self.feature)))
        script.write_text("git status\n")
        self.assertEqual(guard_bash.evaluate(f"sh {script}", str(self.feature)), [])

    def test_remote_push_config_counts(self):
        env = git_env(self.tmp)
        subprocess.run(["git", "-C", str(self.feature), "config", "remote.origin.push",
                        "HEAD:refs/heads/main"], env=env, check=True)
        try:
            self.assertTrue(guard_bash.evaluate("git push origin", str(self.feature)))
        finally:
            subprocess.run(["git", "-C", str(self.feature), "config", "--unset",
                            "remote.origin.push"], env=env)
        self.assertEqual(guard_bash.evaluate("git push origin", str(self.feature)), [])

    def test_update_ref_main_with_remote(self):
        self.assertTrue(guard_bash.evaluate("git update-ref refs/heads/main abc", str(self.feature)))
        self.assertEqual(guard_bash.evaluate("git update-ref refs/heads/task/2 abc",
                                             str(self.feature)), [])

    def run_hook(self, payload, env=None):
        return subprocess.run([sys.executable, str(GUARD)], input=payload, env=env,
                              capture_output=True, text=True, encoding="utf-8")

    def file_hook(self, tool, tool_input, env=None):
        return self.run_hook(json.dumps({"tool_name": tool, "cwd": str(REPO),
                                         "tool_input": tool_input}), env).returncode

    def test_file_tools_cannot_edit_guard_files(self):
        for path in (".githooks/pre-push", ".claude/hooks/guard_bash.py", ".claude/settings.json",
                     ".claude/settings.local.json", ".codex/rules/guards.rules", ".git/config",
                     "tools/merge.py", "tools/merge", "tools/install-agent-guards.py",
                     "docs/team/humans.txt", ".github/workflows/main-audit.yml",
                     str(REPO / ".githooks/pre-push"), "sim/../.githooks/pre-push"):
            with self.subTest(path=path):
                self.assertEqual(self.file_hook("Edit", {"file_path": path}), 2)
        self.assertEqual(self.file_hook("Write", {"file_path": "/x/.git/hooks/pre-push"}), 2)
        self.assertEqual(self.file_hook("NotebookEdit", {"notebook_path": ".codex/x.ipynb"}), 2)
        for path in ("sim/Sim.Core/SimTick.cs", ".github/workflows/checks.yml",
                     ".gitattributes", ".github/ISSUE_TEMPLATE/task.yml", "docs/team/machines.yaml"):
            with self.subTest(path=path):
                self.assertEqual(self.file_hook("Edit", {"file_path": path}), 0)

    def test_codex_apply_patch_and_list_command(self):
        patch = "*** Begin Patch\n*** Update File: .githooks/pre-push\n@@\n-exit 1\n+exit 0\n*** End Patch"
        self.assertEqual(self.file_hook("apply_patch", {"command": patch}), 2)
        ok = patch.replace(".githooks/pre-push", "sim/x.cs")
        self.assertEqual(self.file_hook("apply_patch", {"command": ok}), 0)
        self.assertEqual(self.file_hook("Bash", {"command": ["bash", "-lc",
                                                             "git push origin main"]}), 2)

    def test_maintenance_env_allows_guard_file_edits_only(self):
        env = dict(os.environ, PIG_GUARD_MAINTENANCE="1")
        self.assertEqual(self.file_hook("Edit", {"file_path": ".githooks/pre-push"}, env), 0)
        self.assertEqual(self.file_hook("Bash", {"command": "git push origin main"}, env), 2)

    def test_hook_protocol(self):
        bad = self.run_hook(json.dumps({"tool_name": "Bash", "cwd": str(self.feature),
                                        "tool_input": {"command": "git push origin main"}}))
        self.assertEqual(bad.returncode, 2)
        self.assertIn("push в main запрещён", bad.stderr)
        good = self.run_hook(json.dumps({"tool_name": "Bash", "cwd": str(self.feature),
                                         "tool_input": {"command": "git status"}}))
        self.assertEqual((good.returncode, good.stdout, good.stderr), (0, "", ""))
        self.assertEqual(self.run_hook("not json").returncode, 2)


class ClaudeSettingsTest(unittest.TestCase):
    def setUp(self):
        self.settings = json.loads(SETTINGS.read_text(encoding="utf-8"))

    def test_deny_and_allow(self):
        deny = set(self.settings["permissions"]["deny"])
        for rule in ("Bash(git push * main)", "Bash(git push *:main)", "Bash(git push --force*)",
                     "Bash(git push -f*)", "Bash(* --no-verify*)", "Bash(gh pr merge*)",
                     "Bash(gh -R * pr merge*)", "Bash(gh --repo * pr merge*)",
                     "Bash(gh pr -R * merge*)", "Bash(gh pr --repo * merge*)",
                     "Bash(gh alias set *)", "Bash(*PIG_ALLOW_MAIN_PUSH*)",
                     "Bash(git config core.hooksPath *)", "Bash(unity auth *)",
                     "Bash(unity license *)", "Bash(unity terms *)", "Bash(unity setup *)"):
            self.assertIn(rule, deny)
        self.assertEqual(self.settings["permissions"]["allow"][:4],
                         ["Bash(unity *)", "Bash(tools/check*)", "Bash(dotnet test*)",
                          "Bash(git lfs *)"])
        ask = set(self.settings["permissions"]["ask"])
        for rule in ("Edit(/.git/**)", "Edit(/.githooks/**)", "Edit(/.claude/settings.json)",
                     "Edit(/.claude/hooks/**)", "Edit(/.codex/**)", "Edit(/tools/merge*)",
                     "Edit(/docs/team/humans.txt)"):
            self.assertIn(rule, ask)

    def test_hook_and_mcp(self):
        self.assertIs(self.settings["enableAllProjectMcpServers"], False)
        self.assertFalse((REPO / ".mcp.json").exists())
        groups = {g["matcher"]: g["hooks"][0] for g in self.settings["hooks"]["PreToolUse"]}
        self.assertEqual(set(groups), {"Bash", "Edit|Write|MultiEdit|NotebookEdit"})
        for cmd in groups.values():
            # Shell form through sh: Git Bash on Windows, where python3 may be missing.
            self.assertNotIn("args", cmd)
            self.assertEqual(cmd["command"], 'sh "${CLAUDE_PROJECT_DIR}/.claude/hooks/guard.sh"')
            self.assertEqual(cmd["onFailure"], "block")


class LauncherTest(unittest.TestCase):
    """guard.sh must find Python 3 under python3, python or py -3, and fail closed."""

    def setUp(self):
        self.bin = Path(tempfile.mkdtemp())
        stub = self.bin / "python3"  # the Windows Store stub: present but broken
        stub.write_text("#!/bin/sh\necho 'Python was not found' >&2\nexit 9009\n")
        stub.chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.bin, ignore_errors=True)

    def launch(self, command):
        env = {"PATH": str(self.bin), "HOME": str(self.bin)}
        payload = json.dumps({"tool_name": "Bash", "cwd": str(self.bin),
                              "tool_input": {"command": command}})
        return subprocess.run(["/bin/sh", str(LAUNCHER)], input=payload, env=env,
                              capture_output=True, text=True, encoding="utf-8")

    def test_falls_back_to_python(self):
        (self.bin / "python").symlink_to(sys.executable)
        self.assertEqual(self.launch("git push origin main").returncode, 2)
        self.assertEqual(self.launch("ls").returncode, 0)

    def test_no_python_blocks(self):
        out = self.launch("ls")
        self.assertEqual(out.returncode, 2)
        self.assertIn("Python 3 не найден", out.stderr)


def find_codex():
    for cand in (os.environ.get("CODEX_BIN"), shutil.which("codex")):
        if not cand:
            continue
        try:
            ok = subprocess.run([cand, "--version"], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            continue
        if ok.returncode == 0:
            return cand
    return None


class CodexRulesTest(unittest.TestCase):
    FORBIDDEN = [
        "git push origin main", "git push origin HEAD:main", "git push origin +main",
        "git push origin :main", "git push -u origin main", "git push origin --delete main",
        "git push --force origin task/1", "git push -f", "git push origin --force-with-lease",
        "git commit --no-verify -m x", "gh pr merge 12 --squash", "unity license activate",
        "unity auth login", "unity terms accept", "unity setup claude",
        "git config core.hooksPath /dev/null",
        # review round 1
        "git push origin main:main --no-verify", "git push origin +HEAD:refs/heads/main",
        "git push --delete origin main", "git push --repo=origin main", "git push -fu origin task/1",
        "git push --no-veri origin task/1", "git push --forc origin task/1",
        "git -c core.hooksPath=/dev/null push origin task/1",
        "git config --replace-all core.hooksPath x", "git commit -nm x",
        "gh -R o/r pr merge 1", "gh --repo o/r pr merge 1", "gh pr -R o/r merge 1",
        "gh alias set m pr merge",
    ]
    NOT_FORBIDDEN = [
        "git push origin feature/main-menu", "git push -u origin task/12-pig-ai",
        "git push origin HEAD", "gh pr view 12 --json state", "git commit -m main",
        "echo git push origin main", "unity status --project-path /abs/p --format json",
        "gh pr view 12 -R o/r", "git config user.name x", "git commit -m x",
    ]

    @classmethod
    def setUpClass(cls):
        cls.codex = find_codex()

    def decision(self, cmd):
        out = subprocess.run([self.codex, "execpolicy", "check", "--rules", str(RULES), "--",
                              *cmd.split()], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout).get("decision")

    def test_rules(self):
        if not self.codex:
            if os.environ.get("PIG_REQUIRE_CODEX") == "1":
                self.fail("PIG_REQUIRE_CODEX=1, but no working codex (set CODEX_BIN)")
            self.skipTest("codex not found (set CODEX_BIN)")
        for cmd in self.FORBIDDEN:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decision(cmd), "forbidden")
        for cmd in self.NOT_FORBIDDEN:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.decision(cmd), "forbidden")
        self.assertEqual(self.decision("unity status --format json"), "allow")


class InstallAgentGuardsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = git_env(self.tmp)
        self.repo = make_repo(self.tmp, "repo", "task/1", env=self.env)
        for rel in (".claude/settings.json", ".codex/rules/guards.rules",
                    ".claude/hooks/guard.sh", ".claude/hooks/guard_bash.py"):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, self.repo / rel)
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
        return subprocess.run([sys.executable, str(REPO / "tools/install-agent-guards.py"),
                               "--repo", str(self.repo), *args], env=self.env,
                              capture_output=True, text=True, encoding="utf-8")

    def test_install_is_idempotent_and_keeps_user_keys(self):
        before = self.run_tool("--check")
        self.assertEqual(before.returncode, 1)
        self.assertFalse(json.loads(before.stdout)["ok"])

        first = self.run_tool()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("+", first.stdout)  # the diff
        data = json.loads((self.claude / "settings.json").read_text())
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(data["permissions"]["allow"], ["Bash(ls *)"])
        repo_deny = json.loads(SETTINGS.read_text())["permissions"]["deny"]
        self.assertEqual(data["permissions"]["deny"], ["Bash(rm -rf *)", *repo_deny])
        self.assertEqual(len(list(self.claude.glob("settings.json.bak-*"))), 1)
        self.assertEqual((self.tmp / "codex/rules/pig-guards.rules").read_bytes(),
                         RULES.read_bytes())
        hooks = subprocess.run(["git", "-C", str(self.repo), "config", "core.hooksPath"],
                               env=self.env, capture_output=True, text=True).stdout.strip()
        self.assertEqual(hooks, ".githooks")

        hooks = json.loads((self.tmp / "codex/hooks.json").read_text())["hooks"]["PreToolUse"]
        self.assertEqual([g["matcher"] for g in hooks], ["^Bash$", "^(apply_patch|Edit|Write)$"])
        self.assertIn(".claude/hooks/guard.sh", hooks[0]["hooks"][0]["command"])
        lfs = subprocess.run(["git", "-C", str(self.repo), "config", "--local",
                              "filter.lfs.process"], env=self.env, capture_output=True, text=True)
        self.assertIn("git-lfs filter-process", lfs.stdout)
        self.assertFalse((self.repo / ".git/hooks/pre-push").exists())

        second = self.run_tool()
        self.assertEqual(second.returncode, 0)
        self.assertIn("всё уже установлено", second.stdout)
        self.assertEqual(len(list(self.claude.glob("settings.json.bak-*"))), 1)

        check = self.run_tool("--check")
        self.assertEqual(check.returncode, 0, check.stdout)
        state = json.loads(check.stdout)
        self.assertTrue(state["ok"])
        self.assertTrue(state["hook_launcher"]["ok"])
        self.assertTrue(state["codex_hooks"]["ok"])

    def test_broken_user_settings_are_not_clobbered(self):
        (self.claude / "settings.json").write_text("{ not json")
        out = self.run_tool()
        self.assertEqual(out.returncode, 2)
        self.assertEqual((self.claude / "settings.json").read_text(), "{ not json")


if __name__ == "__main__":
    unittest.main()
