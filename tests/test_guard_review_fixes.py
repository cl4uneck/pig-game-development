"""Guard fixes after the independent review (swarm-FIX-D2): dismissals, interpreter
scripts, unity, false positives, exit code 2 on errors, scope (pig repos only).
The label accepted and tools/merge are retired since 12.12.2026: agents merge with
gh pr merge. Everything runs in temporary directories."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_guard_main import GUARD, REPO, git_env, guard_bash, make_repo  # noqa: E402

BLOCKED = [
    # P1-4: other people's reviews
    "gh api -X PUT repos/o/r/pulls/12/reviews/99/dismissals -f message=x",
    "gh api --method=PUT repos/o/r/pulls/12/reviews/99/dismissals -f message=x -f event=DISMISS",
    "gh api repos/o/r/pulls/12/reviews/99/dismissals -f message=x",
    "gh api -X PUT repos/o/r/pulls/12/reviews/99/dismissals",
    "gh api graphql -f query='mutation{dismissPullRequestReview(input:{pullRequestReviewId:\"R\",message:\"x\"}){clientMutationId}}'",
    "gh pr review 12 --dismiss",
    # replacing the label set could drop human-gate
    "gh api -X PUT repos/o/r/issues/12/labels --input -",
    # P2: unity human-only steps in any form
    "env unity license activate",
    "/Applications/Unity/Hub/unity auth login",
    "command unity terms accept",
    "unity license return",
    "sudo unity setup claude",
    # env bypass as assignment or export
    "PIG_ALLOW_MAIN_PUSH=1 git push origin task/1",
    "export PIG_GUARD_MAINTENANCE=1",
    "env PIG_ALLOW_MAIN_PUSH=1 git push origin task/1",
    "bash -c 'export PIG_ALLOW_MAIN_PUSH=1 && git status'",
    "git push --no-verify origin task/1",
    "git commit --no-verify -m 'x'",
]

ALLOWED = [
    "git push origin task/12-x",
    "gh pr create --title 'accepted answers' --body 'about the accepted label'",
    "gh pr create --label type:task --label status:in-review",
    "gh issue create --title x -l bug,prio:2",
    "gh pr review 12 --approve --body-file /tmp/r.md",
    "gh pr review 12 --request-changes -b x",
    "gh api repos/o/r/pulls/12/reviews",
    "gh api repos/o/r/pulls/12/reviews/99/dismissals --method GET",
    "gh api repos/o/r/issues/12/labels",
    "gh api -X POST repos/o/r/issues -f title=x -f 'labels[]=bug'",
    "gh api -X POST repos/o/r/issues/12/comments -f body='accepted by me'",
    "gh pr merge 12 --repo o/r --squash --delete-branch --match-head-commit 0123abc",
    # the label accepted is an ordinary label since 12.12.2026
    "gh pr create --label accepted",
    "gh pr create --title x --body y -l accepted",
    "gh pr create --label=accepted --title x",
    "gh pr create --label bug --label accepted",
    "gh issue create --title x -l x,accepted",
    "gh issue create --label 'type:task, accepted'",
    "gh issue create -laccepted --title x",
    "gh pr edit 12 --add-label accepted",
    "gh pr edit --add-label type:x,accepted 12",
    "gh issue edit 12 --title x --add-label=accepted",
    "gh api -X POST repos/o/r/issues -f title=x -f 'labels[]=accepted'",
    "gh api repos/o/r/issues -f title=x -F 'labels[]=accepted'",
    "gh api repos/o/r/issues --field 'labels[]=accepted' -f title=x",
    "gh api repos/o/r/issues --raw-field 'labels[]=accepted'",
    "gh api -X POST repos/o/r/issues/12/labels -f labels='[\"accepted\"]'",
    "gh api -X POST repos/o/r/issues --input body-does-not-exist.json",
    "python3 tools/whoami.py --vendor openai",
    "grep PIG_ALLOW_MAIN_PUSH .githooks/pre-push",
    "rg -n PIG_GUARD_MAINTENANCE docs",
    "cat .claude/hooks/guard_bash.py | grep PIG_ALLOW_MAIN_PUSH",
    "git commit -m 'document PIG_ALLOW_MAIN_PUSH and --no-verify in the notes'",
    "rg -- --no-verify .",
    "echo PIG_ALLOW_MAIN_PUSH=1",
    "unity status --project-path /x --format json",
    "git log --grep=--no-verify",
]


class GuardReviewFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.repo = make_repo(cls.tmp, "feature", "task/1", "/nonexistent", git_env(cls.tmp))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_blocked(self):
        for cmd in BLOCKED:
            with self.subTest(cmd=cmd):
                self.assertTrue(guard_bash.evaluate(cmd, str(self.repo)), cmd)

    def test_allowed(self):
        for cmd in ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertEqual(guard_bash.evaluate(cmd, str(self.repo)), [], cmd)

    def test_claim_ref_creation_stays_blocked_for_direct_gh_api(self):
        # unchanged by this fix: historical claim refs remain protected against raw gh api writes
        self.assertTrue(guard_bash.evaluate(
            "gh api -X POST repos/o/r/git/refs -f ref=refs/heads/claim/12 -f sha=abc",
            str(self.repo)))

    def test_input_file_for_issue_is_allowed(self):
        body = Path(self.tmp) / "body.json"
        body.write_text(json.dumps({"title": "x", "labels": ["accepted"]}), encoding="utf-8")
        cmd = f"gh api -X POST repos/o/r/issues --input {shlex.quote(body.as_posix())}"
        self.assertEqual(guard_bash.evaluate(cmd, str(self.repo)), [])

    def test_interpreter_script_with_merge_is_read(self):
        evil = Path(self.tmp) / "evil.py"
        evil.write_text("import subprocess\n"
                        "subprocess.run(['gh', 'api', '-X', 'PUT', 'repos/o/r/pulls/12/merge'])\n",
                        encoding="utf-8")
        evil_arg = shlex.quote(evil.as_posix())
        for launcher in ("python3", "python", "py -3", "python3.11 -u", "node", "ruby"):
            with self.subTest(launcher=launcher):
                self.assertTrue(guard_bash.evaluate(f"{launcher} {evil_arg}", str(self.repo)))
        api = Path(self.tmp) / "api.js"
        api.write_text("exec('gh api -X PUT repos/o/r/pulls/1/merge')", encoding="utf-8")
        self.assertTrue(guard_bash.evaluate(f"node {shlex.quote(api.as_posix())}", str(self.repo)))
        push = Path(self.tmp) / "push.py"
        push.write_text("import os; os.system('git push origin HEAD:main')", encoding="utf-8")
        self.assertTrue(guard_bash.evaluate(f"python3 {shlex.quote(push.as_posix())}", str(self.repo)))
        fine = Path(self.tmp) / "fine.py"
        fine.write_text("print('hello')\n", encoding="utf-8")
        merge = Path(self.tmp) / "merge.py"  # gh pr merge is the merge path, not a danger
        merge.write_text("import subprocess\nsubprocess.run(['gh', 'pr', 'merge', '12', "
                         "'--squash'])\n# --add-label accepted\n", encoding="utf-8")
        self.assertEqual(guard_bash.evaluate(f"python3 {shlex.quote(merge.as_posix())}",
                                             str(self.repo)), [])
        self.assertEqual(guard_bash.evaluate(f"python3 {shlex.quote(fine.as_posix())}", str(self.repo)), [])
        self.assertEqual(guard_bash.evaluate("python3 -m unittest tests.test_x", str(self.repo)), [])

    def test_trusted_tool_scripts_are_not_scanned(self):
        # tracked and unchanged against HEAD -> trusted; modified or untracked -> scanned
        env = git_env(self.tmp)
        repo = make_repo(self.tmp, "trusted", "task/1", "/nonexistent", env)
        run = lambda *a: subprocess.run(["git", *a], cwd=repo, env=env, check=True,  # noqa: E731
                                        capture_output=True, encoding="utf-8", timeout=60)
        (repo / "tools").mkdir()
        (repo / ".agents/skills/s/scripts").mkdir(parents=True)
        for rel in ("tools/whoami.py", "tools/flow.py", ".agents/skills/s/scripts/w.py"):
            (repo / rel).write_text("x = 'pulls/1/merge'  # git push origin HEAD:main\n",
                                    encoding="utf-8")
        run("add", "-A")
        run("commit", "-q", "-m", "tools")
        for cmd in ("python3 tools/whoami.py --vendor openai",
                    "python3 tools/flow.py --help",
                    "python3 .agents/skills/s/scripts/w.py"):
            with self.subTest(cmd=cmd):
                self.assertEqual(guard_bash.evaluate(cmd, str(repo)), [], cmd)
        (repo / "tools/whoami.py").write_text("x = 'pulls/1/merge'  # changed\n",
                                                   encoding="utf-8")
        self.assertTrue(guard_bash.evaluate("python3 tools/whoami.py --vendor openai", str(repo)))
        (repo / "tools/other.py").write_text("x = 'pulls/1/merge'\n", encoding="utf-8")  # untracked
        self.assertTrue(guard_bash.evaluate("python3 tools/other.py", str(repo)))
        (repo / "other.py").write_text("x = 'pulls/1/merge'\n", encoding="utf-8")  # outside tools/
        run("add", "other.py")
        run("commit", "-q", "-m", "other")
        self.assertTrue(guard_bash.evaluate("python3 other.py", str(repo)))

    def run_hook(self, payload, cwd, env_extra=None):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        env.pop("PIG_GUARD_FORCE", None)
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(GUARD)], input=payload, env=env,
                              capture_output=True, encoding="utf-8", cwd=cwd, timeout=60)

    def payload(self, cwd, command):
        return json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}})

    def test_guard_noop_outside_pig_repos(self):
        env = git_env(self.tmp)
        foreign = make_repo(self.tmp, "foreign", "main", "git@github.com:someone/else.git", env)
        out = self.run_hook(self.payload(foreign, "git push origin main"), foreign)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        mine = make_repo(self.tmp, "mine", "task/1", "git@github.com:cl4uneck/pig-game-base.git", env)
        out = self.run_hook(self.payload(mine, "git push origin main"), mine)
        self.assertEqual(out.returncode, 2)
        https = make_repo(self.tmp, "mine2", "task/1",
                          "https://github.com/cl4uneck/pig-game-development.git", env)
        self.assertEqual(self.run_hook(self.payload(https, "gh pr merge 1 --admin"),
                                       https).returncode, 2)
        merge = "gh pr merge 12 --repo o/r --squash --delete-branch --match-head-commit 0123abc"
        self.assertEqual(self.run_hook(self.payload(https, merge), https).returncode, 0)
        self.assertEqual(self.run_hook(self.payload(self.tmp, "git push origin main"),
                                       self.tmp).returncode, 0)
        # a command that names a pig repository is guarded even from a foreign cwd
        text = f"cd {shlex.quote(mine.as_posix())} && git push origin main  # cl4uneck/pig-game-base"
        self.assertEqual(self.run_hook(self.payload(foreign, text), foreign).returncode, 2)

    def test_worktree_of_pig_repo_is_in_scope(self):
        env = git_env(self.tmp)
        main = make_repo(self.tmp, "wt-main", "main", "git@github.com:cl4uneck/pig-game-base.git", env)
        wt = Path(self.tmp) / "wt-linked"
        subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", "task/9", str(wt)],
                       env=env, check=True, timeout=60)
        self.assertEqual(self.run_hook(self.payload(wt, "git push origin HEAD:main"),
                                       wt).returncode, 2)

    def test_unexpected_exception_blocks_with_code_2(self):
        # a hook payload whose tool_input is not a dict raises inside run()
        out = self.run_hook(json.dumps({"tool_name": "Bash", "cwd": str(self.repo),
                                        "tool_input": ["not", "a", "dict"]}),
                            self.repo, {"PIG_GUARD_FORCE": "1"})
        self.assertEqual(out.returncode, 2)
        self.assertIn("внутренняя ошибка", out.stderr)

    def test_base_copy_in_sync(self):
        # covered by test_guard_copies; here: the header both files carry
        for name in ("guard.sh", "guard_bash.py"):
            text = (REPO / ".claude/hooks" / name).read_text(encoding="utf-8")
            self.assertIn("Канон — pig-game-development/.claude/hooks/", text)


if __name__ == "__main__":
    unittest.main()
