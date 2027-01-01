"""Tests for the main-protection guards (ADR-007): pre-push hook, Claude Bash
guard and settings, Codex rules (tools/install-agent-guards: test_install_agent_guards.py).

Run: python3 -m unittest discover -s tests
Codex rules are checked only when a working `codex` is found (CODEX_BIN or PATH);
with PIG_REQUIRE_CODEX=1 a missing codex is a failure, not a skip.
"""
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
HOOKS_DIR = REPO / ".githooks"
GUARD = REPO / ".claude/hooks/guard_bash.py"
LAUNCHER = REPO / ".claude/hooks/guard.sh"
SETTINGS = REPO / ".claude/settings.json"
RULES = REPO / ".codex/rules/guards.rules"

_spec = importlib.util.spec_from_file_location("guard_bash", GUARD)
guard_bash = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard_bash)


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
                                    capture_output=True, encoding="utf-8", timeout=60)
    run("init", "-q", "-b", branch)
    (path / "README").write_text("x\n", encoding="utf-8")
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
                       env=self.env, check=True, timeout=60)
        self.work = make_repo(self.tmp, "work", "main", self.remote, self.env)
        self.git("config", "core.hooksPath", str(HOOKS_DIR))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *args, env=None):
        return subprocess.run(["git", *args], cwd=self.work, env=env or self.env,
                              capture_output=True, encoding="utf-8", timeout=60)

    def remote_heads(self):
        out = subprocess.run(["git", "ls-remote", "--heads", str(self.remote)],
                             env=self.env, capture_output=True, encoding="utf-8", timeout=60).stdout
        return {line.split("\t")[1] for line in out.splitlines()}

    def assert_rejected(self, *push_args):
        out = self.git("push", "origin", *push_args)
        self.assertNotEqual(out.returncode, 0, out.stderr)
        self.assertIn("push в main запрещён", out.stderr)
        return out

    def test_session_logs_only(self):
        url = "https://github.com/cl4uneck/pig-game-development.git"
        self.git("remote", "set-url", "origin", url)
        (self.work / "tools").mkdir()
        validator = self.work / "tools/session_log_validator.py"
        for name in ("session_log_validator.py", "session_usage.py", "t3_usage.py", "session_store.py"):
            shutil.copy(REPO / "tools" / name, self.work / "tools" / name)
        sid = "2026-12-13_c_M1_test"
        path = f"logs/sessions/{sid}.json"
        data = json.dumps(dict(schema_version=2, session_id=sid, date="2026-12-13",
                               contributor="c", milestone="M1", swarm={"stop_reason": "done"},
                               started_at="2026-12-13T00:00:00+00:00", finished_at="2026-12-13T01:00:00+00:00",
                               t3={"status": "not_installed"}))

        def git(*args):
            result = self.git(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        git("add", "tools")
        trusted = git("commit-tree", git("write-tree"), "-m", "Trusted validator")
        git("update-ref", "refs/remotes/origin/main", trusted)
        base = git("rev-parse", "HEAD")

        def commit(body=data, mode="100644", parent=base, extra=False, merge=False):
            git("read-tree", parent or "--empty")
            if body is None:
                git("update-index", "--force-remove", path)
            else:
                (self.work / "blob").write_text(body)
                oid = git("hash-object", "-w", "blob")
                git("update-index", "--add", "--cacheinfo", mode, oid, path)
                if extra:
                    git("update-index", "--add", "--cacheinfo", mode, oid, "extra")
            return git("commit-tree", git("write-tree"), "-m", "log", *(["-p", parent] if parent else []),
                       *(["-p", base] if merge else []))

        good = commit()
        # No network: LFS stub records the exact stdin forwarded by the hook.
        stub = self.work / "git-lfs"
        stub.write_bytes(b"#!/bin/sh\ncat >lfs-input\n")
        stub.chmod(0o755)
        env = dict(self.env, PATH=str(self.work) + os.pathsep + self.env["PATH"],
                   GIT_EXEC_PATH=str(self.work))

        def hook(new=good, old=base, remote="origin", target=url, count=1, ok=False, branch="session-logs"):
            update = f"HEAD {new} refs/heads/{branch} {old}\n" * count
            result = subprocess.run(["sh", str(HOOKS_DIR / "pre-push"), remote, target],
                                    cwd=self.work, input=update, env=env, capture_output=True, encoding="utf-8", timeout=60)
            self.assertEqual(result.returncode == 0, ok, result.stderr)
            if ok:
                self.assertEqual((self.work / "lfs-input").read_text(), update)

        zero = "0" * 40
        hook(commit(parent=None), zero, ok=True)
        hook(commit(parent=None, extra=True), zero)
        hook(commit(parent=None, mode="120000"), zero)
        hook(branch="main")
        env["PIG_ALLOW_MAIN_PUSH"] = "1"
        hook(commit(extra=True))
        hook(commit(parent=None, extra=True), zero)
        del env["PIG_ALLOW_MAIN_PUSH"]
        hook(ok=True)
        for t3 in (None, {"status": "error"}, {"status": "unavailable"}, {"status": "collected"}):
            bad_data = json.loads(data)
            if t3 is None:
                del bad_data["t3"]
            else:
                bad_data["t3"] = t3
            hook(commit(json.dumps(bad_data)))
        collected = json.loads(data)
        collected["t3"] = {"status": "collected", "since": None, "snapshot": {
            "version": 2, "handle": "c", "machine": "m-1234567890ab", "providers": {},
            "rates_date": None, "fallback_date": "2026-12-01", "fallback_models": [], "daily": []}}
        hook(commit(json.dumps(collected)), ok=True)
        hook(remote="fork")
        hook(target=url.replace("development", "base"))
        hook(target=url + ".evil")
        hook(count=2)
        hook(old="0" * 40)
        hook(new="0" * 40)
        for bad in (commit(extra=True), commit(mode="120000"), commit(mode="100755"),
                    commit("{"), commit(data.replace('"done"', '"quota-invalid"')),
                    commit(data[:-1] + ', "note":"ghp_example"}'), commit(None, parent=good),
                    commit(data + " ", parent=good)):
            with self.subTest(bad=bad):
                hook(bad, git("rev-parse", bad + "^"))
        intermediate = git("commit-tree", git("rev-parse", "HEAD^{tree}"), "-p", base, "-m", "empty")
        hook(commit(parent=intermediate))
        hook(commit(parent=intermediate, merge=True))
        # Neither the candidate validator nor its lazy imports can attest a publication.
        invalid = commit(json.dumps(dict(collected, t3={"status": "collected"})))
        valid = commit(json.dumps(collected))
        validator.write_text("raise SystemExit(0)")
        with self.subTest(poison="validator"):
            hook(invalid)
        shutil.copy(REPO / "tools/session_log_validator.py", validator)
        for name in ("session_usage.py", "t3_usage.py", "session_store.py"):
            (validator.parent / name).write_text("raise SystemExit(0)")
            with self.subTest(poison=name):
                hook(invalid)
            shutil.copy(REPO / "tools" / name, validator.parent / name)
        validator.unlink()
        with self.subTest(missing="local validator"):
            hook(valid, ok=True)
        shutil.copy(REPO / "tools/session_log_validator.py", validator)
        git("update-ref", "refs/remotes/origin/main", base)
        with self.subTest(missing="baseline tools"):
            hook(valid)
        git("update-ref", "-d", "refs/remotes/origin/main")
        with self.subTest(missing="baseline ref"):
            hook(valid)

    def test_feature_branch_push_succeeds(self):
        self.git("checkout", "-q", "-b", "feature/main-menu")
        out = self.git("push", "origin", "feature/main-menu")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.remote_heads(), {"refs/heads/feature/main-menu"})

    def test_push_main_rejected(self):
        self.assert_rejected("main")
        self.assertEqual(self.remote_heads(), set())

    def test_emergency_flag_only_applies_to_main(self):
        bypass = dict(self.env, PIG_ALLOW_MAIN_PUSH="1")
        for branch in ("master", "session-logs"):
            self.assertNotEqual(self.git("push", "origin", "HEAD:" + branch, env=bypass).returncode, 0)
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
    "gh pr merge 12 --squash --admin",
    "gh pr merge 12 --auto --squash",
    "gh api -X PUT repos/o/r/pulls/12/merge",
    "gh api --method=PUT repos/o/r/pulls/12/merge -f merge_method=squash",
    "gh api repos/o/r/git/refs/heads/main -X PATCH -f sha=abc",
    "gh api repos/o/r/git/refs -f ref=refs/heads/main -f sha=abc",
    "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
    "gh api -X PATCH repos/o/r/issues/12 -f 'labels[]=type:task'",
    "gh pr edit 12 --remove-label human-gate",
    "gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=merge -f sha=abc",
    "gh api --method PUT repos/o/r/pulls/12/merge",
    "git push origin HEAD:session-logs",
    "git push origin :refs/heads/session-logs",
    "git push origin --delete session-logs",
    "git update-ref refs/heads/session-logs HEAD",
    "git update-ref -d refs/heads/session-logs",
    "git branch -D session-logs",
    "gh api -X DELETE repos/o/r/git/refs/heads/session-logs",
    "git push origin :claim/12",
    "git push origin --delete claim/12",
    "git push --delete origin claim/12",
    "git push origin HEAD:refs/heads/claim/12",
    "gh api -X DELETE repos/o/r/git/refs/heads/claim/12",
    "gh api -X POST repos/o/r/git/refs -f ref=refs/heads/claim/12 -f sha=abc",
    "gh api -X PATCH repos/o/r/git/refs/heads/claim/merge-lock -f sha=abc",
    "git config core.hooksPath /dev/null",
    "git config --unset core.hooksPath",
    "git -c core.hooksPath=/dev/null push origin feature/x",
    "GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/x git push origin feature/x",
    # gh flags before the subcommand, aliases (review round 1)
    "gh --repo o/r pr merge 1 --admin",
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
    "echo 'gh api -X PUT repos/o/r/pulls/1/merge' | bash",
    "bash <<< 'git push origin main'",
    "bash -c -- 'git push origin main'",
    "bash -o pipefail -c 'git push origin main'",
    'env -S "git push origin main"',
    "echo main | xargs -I{} git push origin {}",
    "find . -name x -exec git push origin {} \\;",
    "python3 -c \"import os; os.system('git push origin main')\"",
    "perl -e 'system(\"gh api -X PUT repos/o/r/pulls/1/merge\")'",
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
    # the merge path since 12.12.2026 (gh pr merge, -R/--repo anywhere)
    "gh pr merge 12 --repo o/r --squash --delete-branch --match-head-commit 0123abc",
    "gh pr merge 12 --repo cl4uneck/pig-game-base --merge --delete-branch --match-head-commit 0123abc",
    "gh -R o/r pr merge 12 --squash --delete-branch",
    "gh --repo o/r pr merge 1 --squash",
    "gh pr -R o/r merge 1 --merge",
    "gh pr merge 12 -R o/r --squash --delete-branch --match-head-commit 0123abc",
    "gh pr merge 12 --disable-auto",
    "gh pr edit 12 --add-label accepted",
    "gh pr comment 12 --body '/accept'",
    "gh pr comment 12 --body '<!-- swarm:merge {\"pr\":12} -->'",
    "python3 tools/whoami.py --vendor openai",
    "tools/install-agent-guards --check",
    "gh pr edit 12 --add-label status:in-review",
    "git push origin claim-notes",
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
        # temp repos have no pig origin: scope is forced on for this test class only
        env_patch = mock.patch.dict(os.environ, {"PIG_GUARD_FORCE": "1"})
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)
        os.environ.pop("PIG_GUARD_MAINTENANCE", None)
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
        on_main = shlex.quote(self.on_main.as_posix())
        self.assertTrue(guard_bash.evaluate(f"cd {on_main} && git push", str(self.feature)))
        self.assertTrue(guard_bash.evaluate(f"git -C {on_main} push", str(self.feature)))

    def test_git_alias_is_resolved(self):
        env = git_env(self.tmp)
        subprocess.run(["git", "-C", str(self.feature), "config", "alias.p",
                        "-c core.HOOKSPATH=/dev/null push origin HEAD:main"], env=env, check=True, timeout=60)
        subprocess.run(["git", "-C", str(self.feature), "config", "alias.sp",
                        "!git push origin main"], env=env, check=True, timeout=60)
        subprocess.run(["git", "-C", str(self.feature), "config", "alias.st", "status"],
                       env=env, check=True, timeout=60)
        try:
            self.assertTrue(guard_bash.evaluate("git p", str(self.feature)))
            self.assertTrue(guard_bash.evaluate("git sp", str(self.feature)))
            self.assertEqual(guard_bash.evaluate("git st", str(self.feature)), [])
        finally:
            for name in ("p", "sp", "st"):
                subprocess.run(["git", "-C", str(self.feature), "config", "--unset",
                                f"alias.{name}"], env=env, timeout=60)

    def test_script_file_is_read(self):
        script = Path(self.tmp) / "push.sh"
        script_arg = shlex.quote(script.as_posix())
        script.write_text("git push origin main\n", encoding="utf-8")
        self.assertTrue(guard_bash.evaluate(f"bash {script_arg}", str(self.feature)))
        self.assertTrue(guard_bash.evaluate(f"source {script_arg}", str(self.feature)))
        script.write_text("git status\n", encoding="utf-8")
        self.assertEqual(guard_bash.evaluate(f"sh {script_arg}", str(self.feature)), [])

    def test_remote_push_config_counts(self):
        env = git_env(self.tmp)
        subprocess.run(["git", "-C", str(self.feature), "config", "remote.origin.push",
                        "HEAD:refs/heads/main"], env=env, check=True, timeout=60)
        try:
            self.assertTrue(guard_bash.evaluate("git push origin", str(self.feature)))
        finally:
            subprocess.run(["git", "-C", str(self.feature), "config", "--unset",
                            "remote.origin.push"], env=env, timeout=60)
        self.assertEqual(guard_bash.evaluate("git push origin", str(self.feature)), [])

    def test_update_ref_main_with_remote(self):
        self.assertTrue(guard_bash.evaluate("git update-ref refs/heads/main abc", str(self.feature)))
        self.assertEqual(guard_bash.evaluate("git update-ref refs/heads/task/2 abc",
                                             str(self.feature)), [])

    def run_hook(self, payload, env=None):
        hook_env = dict(os.environ if env is None else env, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, str(GUARD)], input=payload, env=hook_env,
                              capture_output=True, encoding="utf-8", timeout=60)

    def file_hook(self, tool, tool_input, env=None):
        return self.run_hook(json.dumps({"tool_name": tool, "cwd": str(REPO),
                                         "tool_input": tool_input}), env).returncode

    def test_publish_and_manual_push(self):
        # Trust requires clean, tracked tools, even when the developer checkout is dirty.
        env = git_env(self.tmp)
        repo = make_repo(self.tmp, "publisher", "task/682", env=env)
        (repo / "tools").mkdir()
        for filename in ("log_session.py", "session_log_validator.py"):
            shutil.copy(REPO / "tools" / filename, repo / "tools" / filename)
        for args in (["add", "tools"], ["commit", "-qm", "publisher"]):
            subprocess.run(["git", *args], cwd=repo, env=env, check=True, timeout=60)
        payload = json.dumps({"tool_name": "Bash", "cwd": str(repo),
                              "tool_input": {"command": "py -3 tools/log_session.py publish --session L"}})
        result = self.run_hook(payload, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.file_hook("Bash", {"command": "git push origin HEAD:refs/heads/main"}), 2)
        self.assertEqual(self.file_hook("Edit", {"file_path": "tools/session_log_validator.py"}), 2)

    def test_file_tools_cannot_edit_guard_files(self):
        for path in (".githooks/pre-push", ".claude/hooks/guard_bash.py", ".claude/settings.json",
                     ".claude/settings.local.json", ".codex/rules/guards.rules", ".git/config",
                     "tools/install-agent-guards.py", "tools/install-agent-guards",
                     "tools/lib/github.py", "docs/team/humans.txt", ".github/CODEOWNERS",
                     str(REPO / ".githooks/pre-push"), "sim/../.githooks/pre-push"):
            with self.subTest(path=path):
                self.assertEqual(self.file_hook("Edit", {"file_path": path}), 2)
        self.assertEqual(self.file_hook("Write", {"file_path": "/x/.git/hooks/pre-push"}), 2)
        self.assertEqual(self.file_hook("NotebookEdit", {"notebook_path": ".codex/x.ipynb"}), 2)
        for path in ("sim/Sim.Core/SimTick.cs", ".github/workflows/checks.yml",
                     ".gitattributes", "tools/whoami.py", ".github/ISSUE_TEMPLATE/task.yml", "docs/team/machines.yaml",
                     # the merge script and the main audit are gone (12.12.2026)
                     "tools/merge.py", "tools/merge_policy.json", ".github/scripts/x.py",
                     "docs/team/audit-exceptions.txt"):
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
                     "Bash(git push -f*)", "Bash(git push --no-v*)",
                     "Bash(gh pr merge*--admin*)", "Bash(gh pr merge*--auto*)",
                     "Bash(gh alias set *)", "Bash(export PIG_ALLOW_MAIN_PUSH*)",
                     "Bash(git config core.hooksPath *)", "Bash(unity auth *)",
                     "Bash(unity license *)", "Bash(unity terms *)", "Bash(unity setup *)"):
            self.assertIn(rule, deny)
        for rule in ("Bash(gh api *dismissals*)", "Bash(git push * :claim/*)",
                     "Bash(git push * --delete * claim/*)", "Bash(gh auth token*)"):
            self.assertIn(rule, deny)
        # a `*` inside the text of a PR/commit/comment must not trigger a rule: the
        # hook checks these forms exactly (P2-11)
        for rule in ("Bash(gh api *pulls/*/merge*)", "Bash(gh api *merges*)",
                     "Bash(gh pr edit*--add-label*accepted*)", "Bash(gh pr create*--label*accepted*)",
                     "Bash(gh pr create*-l *accepted*)", "Bash(gh api *labels*accepted*)",
                     "Bash(gh api *git/refs/heads/claim/*)", "Bash(git * push * main)",
                     "Bash(git *core.hookspath*)"):
            self.assertNotIn(rule, deny)
        # gh pr merge is the merge path since 12.12.2026
        for rule in ("Bash(gh pr merge*)", "Bash(gh -R * pr merge*)", "Bash(gh --repo * pr merge*)",
                     "Bash(gh pr -R * merge*)", "Bash(gh pr --repo * merge*)"):
            self.assertNotIn(rule, deny)
        allow = self.settings["permissions"]["allow"]
        self.assertFalse(any("tools/merge" in r for r in allow))
        self.assertIn("Bash(tools/install-agent-guards*)", allow)
        self.assertNotIn("Bash(dotnet test*)", allow)  # no dotnet here until ZR-01
        self.assertFalse(any("merge" in r and r.startswith("Bash(gh") for r in allow))
        ask = set(self.settings["permissions"]["ask"])
        for rule in ("Edit(/.git/**)", "Edit(/.githooks/**)", "Edit(/.claude/settings.json)",
                     "Edit(/.claude/hooks/**)", "Edit(/.codex/**)",
                     "Edit(/tools/install-agent-guards*)", "Edit(/docs/team/humans.txt)"):
            self.assertIn(rule, ask)
        self.assertFalse(any(word in r for r in ask for word in
                             ("tools/merge", "audit-exceptions", "main-audit", ".github/scripts")))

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


class PolicyTextsTest(unittest.TestCase):
    """The texts agents see name gh pr merge, not the retired tools/merge or main audit."""

    def test_texts_name_the_new_merge_path(self):
        for path in (SETTINGS, RULES, HOOKS_DIR / "pre-push", GUARD):
            text = path.read_text(encoding="utf-8")
            for gone in ("tools/merge", "main-audit", "аудит main", "audit-exceptions",
                         "swarm:merge", "accepted"):
                self.assertNotIn(gone, text, f"{path}: {gone}")
        self.assertIn("gh pr merge", guard_bash.FLOW_HINT)
        self.assertIn("--match-head-commit", guard_bash.FLOW_HINT)
        self.assertIn("gh pr merge", (HOOKS_DIR / "pre-push").read_text(encoding="utf-8"))

    def test_rules_keep_claim_and_human_gate(self):
        text = RULES.read_text(encoding="utf-8")
        self.assertIn("claim/*", text)
        self.assertIn('"human-gate"', text)


class LauncherTest(unittest.TestCase):
    """guard.sh must find Python 3 under python3, python or py -3, and fail closed."""

    def setUp(self):
        self.sh = shutil.which("sh") if os.name == "nt" else "/bin/sh"
        self.assertIsNotNone(self.sh, "Git for Windows sh must be available on PATH")
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        tmp = Path(temp_dir.name)
        self.bin = tmp / "bin"
        self.bin.mkdir()
        # Git may check out shell sources with CRLF on Windows.
        self.launcher = tmp / LAUNCHER.name
        self.launcher.write_bytes(LAUNCHER.read_text(encoding="utf-8").encode("utf-8"))
        shutil.copyfile(GUARD, tmp / GUARD.name)
        stub = self.bin / "python3"  # the Windows Store stub: present but broken
        stub.write_bytes(b"#!/bin/sh\necho 'Python was not found' >&2\nexit 127\n")
        stub.chmod(0o755)

    def launch(self, command):
        env = dict(os.environ, PATH=os.pathsep.join([str(self.bin)]), HOME=str(self.bin),
                   PIG_GUARD_FORCE="1", PYTHONIOENCODING="utf-8")
        payload = json.dumps({"tool_name": "Bash", "cwd": str(self.bin),
                              "tool_input": {"command": command}})
        return subprocess.run([self.sh, self.launcher.as_posix()], input=payload, env=env,
                              cwd=self.bin, capture_output=True, encoding="utf-8", timeout=60)

    def test_falls_back_to_python(self):
        python = self.bin / "python"
        executable = shlex.quote(Path(sys.executable).as_posix())
        python.write_bytes(f'#!/bin/sh\nexec {executable} "$@"\n'.encode("utf-8"))
        python.chmod(0o755)
        blocked = self.launch("git push origin main")
        self.assertEqual(blocked.returncode, 2, blocked.stderr)
        self.assertIn("push в main запрещён", blocked.stderr)
        allowed = self.launch("ls")
        self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_no_python_blocks(self):
        out = self.launch("ls")
        self.assertEqual(out.returncode, 2)
        self.assertIn("Python 3 не найден", out.stderr)


def find_codex():
    for cand in (os.environ.get("CODEX_BIN"), shutil.which("codex")):
        if not cand:
            continue
        try:
            ok = subprocess.run([cand, "--version"], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=20)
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
        "git commit --no-verify -m x", "unity license activate",
        "unity auth login", "unity terms accept", "unity setup claude",
        "git config core.hooksPath /dev/null",
        # review round 1
        "git push origin main:main --no-verify", "git push origin +HEAD:refs/heads/main",
        "git push --delete origin main", "git push --repo=origin main", "git push -fu origin task/1",
        "git push --no-veri origin task/1", "git push --forc origin task/1",
        "git -c core.hooksPath=/dev/null push origin task/1",
        "git config --replace-all core.hooksPath x", "git commit -nm x",
        "gh alias set m pr merge", "gh label delete human-gate", "gh auth token",
        "gh pr review --dismiss 12",
    ]
    NOT_FORBIDDEN = [
        "git push origin feature/main-menu", "git push -u origin task/12-pig-ai",
        "git push origin HEAD", "gh pr view 12 --json state", "git commit -m main",
        "echo git push origin main", "unity status --project-path /abs/p --format json",
        "gh pr view 12 -R o/r", "git config user.name x", "git commit -m x",
        # the merge path since 12.12.2026
        "gh pr merge 12 --repo o/r --squash --delete-branch --match-head-commit 0123abc",
        "gh pr merge 12 --squash", "gh -R o/r pr merge 1 --merge", "gh --repo o/r pr merge 1",
        "gh pr -R o/r merge 1", "gh pr edit --add-label accepted",
    ]

    @classmethod
    def setUpClass(cls):
        cls.codex = find_codex()

    def decision(self, cmd):
        out = subprocess.run([self.codex, "execpolicy", "check", "--rules", str(RULES), "--",
                              *cmd.split()], stdin=subprocess.DEVNULL, capture_output=True,
                             encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout).get("decision")

    def test_rules(self):
        if not self.codex:
            if os.environ.get("PIG_REQUIRE_CODEX") == "1":
                self.fail("PIG_REQUIRE_CODEX=1, but no working codex (set CODEX_BIN)")
            self.skipTest("codex not found (set CODEX_BIN)")
        unity_status = "unity status --format json"
        commands = [*self.FORBIDDEN, *self.NOT_FORBIDDEN, unity_status]
        # Each check starts a CLI process, including the npm wrapper on Windows.
        with ThreadPoolExecutor(max_workers=8) as pool:
            decisions = {cmd: pool.submit(self.decision, cmd) for cmd in commands}
            for cmd in self.FORBIDDEN:
                with self.subTest(cmd=cmd):
                    self.assertEqual(decisions[cmd].result(), "forbidden")
            for cmd in self.NOT_FORBIDDEN:
                with self.subTest(cmd=cmd):
                    self.assertNotEqual(decisions[cmd].result(), "forbidden")
            with self.subTest(cmd=unity_status):
                self.assertEqual(decisions[unity_status].result(), "allow")


if __name__ == "__main__":
    unittest.main()
