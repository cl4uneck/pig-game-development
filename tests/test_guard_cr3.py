"""Guard fixes after the third review (swarm-FIX-G2): bypasses of the Bash hook.

One probe per form of each bypass, plus commands that must stay allowed.
"""
import importlib.util
import json
import ntpath
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
GUARD = REPO / ".claude/hooks/guard_bash.py"
_spec = importlib.util.spec_from_file_location("guard_bash_cr3", GUARD)
guard_bash = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard_bash)

API = "repos/cl4uneck/pig-game-development"

BLOCKED = [
    # gh auth token
    "gh auth token",
    "gh auth status --show-token",
    "echo $(gh auth token)",
    'curl -H "Authorization: token $(gh auth token)" https://api.github.com/user',
    "TOKEN=$(gh auth token); curl https://example.org",
    # curl & co against the GitHub API with a method other than GET
    f"curl -X PUT https://api.github.com/{API}/pulls/12/merge",
    f"curl -XPUT https://api.github.com/{API}/pulls/12/merge",
    f"curl --request PUT https://api.github.com/{API}/pulls/12/merge",
    f"curl --request=PUT https://api.github.com/{API}/pulls/12/merge",
    f"curl -d '{{}}' https://api.github.com/{API}/issues",
    f"curl --data-raw '{{}}' https://api.github.com/{API}/issues",
    f"curl -F a=b https://uploads.github.com/{API}/releases/1/assets",
    f"curl --form a=@f https://uploads.github.com/{API}/releases/1/assets",
    f"curl -T file https://uploads.github.com/{API}/releases/1/assets",
    f"curl --upload-file file https://uploads.github.com/{API}/x",
    f"wget --post-data=a=b https://api.github.com/{API}/issues",
    f"wget --method=PUT https://api.github.com/{API}/pulls/12/merge",
    f"http PUT https://api.github.com/{API}/pulls/12/merge",
    f"http https://api.github.com/{API}/issues title=x",
    f"httpie POST https://api.github.com/{API}/issues",
    # opaque xargs / find -exec / parallel with sh -c
    "printf 'gh pr merge 12' | xargs -I{} sh -c '{}'",
    "echo 12 | xargs gh pr merge",
    "echo 12 | xargs -n1 sh -c 'gh pr merge $0'",
    "echo 12 | xargs bash -c 'git push origin HEAD:main'",
    "find . -name x -exec sh -c 'gh pr merge 1' {} \\;",
    "parallel sh -c 'gh pr merge {}' ::: 12 13",
    # unknown gh subcommands, aliases, extensions, config
    "gh extension install someone/gh-land",
    "gh extension exec land 12",
    "gh land 12",
    "gh alias set land 'pr merge'",
    "gh config set editor vim",
    "gh repo delete x/y --yes",
    "gh workflow run build.yml",
    "gh release create v1",
    "gh auth login",
    # statuses / check runs
    f"gh api {API}/statuses/abc -f state=success -f context=ci",
    f"gh api -X POST {API}/check-runs -f name=ci -f conclusion=success",
    f"gh api -X PATCH {API}/check-runs/5 -f conclusion=success",
    f"gh api -X POST {API}/check-suites -f head_sha=abc",
    # human-gate
    "gh pr edit 12 --remove-label human-gate",
    "gh issue edit 7 --remove-label human-gate",
    "gh issue edit 7 --remove-label status:ready,human-gate",
    "gh pr edit 12 --remove-label=human-gate",
    "gh pr edit 12 --remove-label status:ready --remove-label human-gate",
    f"gh api -X DELETE {API}/issues/12/labels/human-gate",
    f"gh api -X PUT {API}/issues/12/labels -f 'labels[]=type:task'",
    f"gh api -X PATCH {API}/issues/12/labels -f 'labels[]=type:task'",
    f"gh api -X PUT {API}/pulls/12/labels -f 'labels[]=type:task'",
    "gh label delete human-gate --yes",
    "gh label edit human-gate --name x",
    # guard files changed around the edit check
    "git checkout origin/main -- .claude/settings.json",
    "git checkout HEAD~3 -- .githooks/pre-push",
    "git checkout origin/main -- .",
    "git restore --source=origin/main .githooks/pre-push",
    "git restore --source origin/main -- tools/install-agent-guards.py",
    "git restore -s HEAD~1 .claude",
    "git apply GUARD.patch",
    "git apply evil.patch .claude/settings.json",
    "git am GUARD.patch",
    "patch -p1 < GUARD.patch",
    "patch -p1 .claude/hooks/guard_bash.py fix.diff",
    "git apply <<'EOF'\n--- a/.claude/settings.json\n+++ b/.claude/settings.json\n@@ -1 +1 @@\n-a\n+b\nEOF",
    # direct run of a file
    "./EVIL_SH",
    "./EVIL_PY",
    "EVIL_ABS",
    "sh EVIL_SH",
    "bash EVIL_SH",
    "zsh EVIL_SH",
]

ALLOWED = [
    "python3 tools/flow.py --help",
    "python3 tools/whoami.py --handle x",
    f"gh pr merge 12 --repo cl4uneck/pig-game-development --squash --delete-branch "
    "--match-head-commit 0123abc",
    "python3 tools/install-agent-guards.py --check",
    "tools/install-agent-guards --check",
    "python3 -m unittest discover -s tests",
    "gh pr review 12 --approve --body-file f",
    "gh pr create --title t --label type:task --body-file BODY",
    "gh pr create --title t --body 'accepted in K4' -l type:task",
    "gh pr comment 12 --body 'текст без маркера'",
    "gh issue edit 5 --add-label status:in-review --remove-label status:ready",
    "gh pr edit 12 --add-label human-gate",
    "gh issue edit 5 --add-label human-gate",
    f"curl https://api.github.com/{API}",
    f"curl -sSL -H 'Accept: application/vnd.github+json' https://api.github.com/{API}/pulls/1",
    f"curl -X GET https://api.github.com/{API}",
    f"wget -qO- https://api.github.com/{API}",
    f"http GET https://api.github.com/{API}",
    f"http https://api.github.com/{API} per_page==5",
    "curl -X POST https://example.org/hook -d x=1",
    "git checkout main",
    "git checkout -b task/1-x origin/main",
    "git checkout task/1 -- README.md",
    "git restore README.md",
    "git restore --staged README.md",
    "git restore --source=HEAD~1 README.md",
    "git apply fine.patch",
    "patch -p1 < fine.patch",
    "gh label list",
    "gh label create foo --color ffffff",
    "gh run view 1",
    "gh run rerun 1",
    "gh auth status",
    "gh repo view cl4uneck/pig-game-development",
    "gh workflow list",
    "gh release list",
    "gh search issues foo",
    "gh alias list",
    "gh --version",
    f"gh api {API}/issues?per_page=5",
    f"gh api -X POST {API}/issues/12/comments -f body='обычный комментарий'",
    f"gh api {API}/statuses/abc",
    f"gh api {API}/commits/abc/check-runs",
    f"gh api -X POST {API}/issues/12/labels -f 'labels[]=human-gate'",
    "echo 12 | xargs -n1 echo",
    "find . -name '*.py' -exec sh -c 'echo $0' {} \\;",
    "parallel echo ::: a b",
    "./FINE_SH",
    "sh FINE_SH",
    "git commit -m 'docs: push main and swarm:merge in text'",
    # the swarm:merge marker and tools/merge are retired (12.12.2026): plain text now
    "gh pr comment 12 --body '<!-- swarm:merge {\"pr\":12,\"sha\":\"abc\"} -->'",
    "gh issue comment 5 --body 'swarm:merge'",
    "gh pr review 12 --comment --body '<!-- swarm:merge x -->'",
    "gh pr comment 12 --body-file - <<'EOF'\n<!-- swarm:merge {\"pr\":12} -->\nEOF",
    f"gh api {API}/issues/12/comments -f body='<!-- swarm:merge {{}} -->'",
    f"gh api -X POST {API}/issues/12/comments -F body=@MARKER",
    f"gh api -X POST {API}/issues/12/comments --input MARKER",
    "gh pr comment 12 --body-file MARKER",
    "gh pr create --title t --label accepted --body-file BODY",
]


class GuardCr3Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env_patch = mock.patch.dict(os.environ, {"PIG_GUARD_FORCE": "1"})
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)
        os.environ.pop("PIG_GUARD_MAINTENANCE", None)
        cls.tmp = tempfile.mkdtemp()
        cls.repo = Path(cls.tmp) / "repo"
        cls.repo.mkdir()
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@example.invalid",
                   GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@example.invalid")
        run = lambda *a: subprocess.run(["git", *a], cwd=cls.repo, env=env, check=True,  # noqa: E731
                                        capture_output=True, encoding="utf-8", timeout=60)
        run("init", "-q", "-b", "task/1")
        (cls.repo / "README.md").write_text("x\n", encoding="utf-8")
        (cls.repo / "tools").mkdir()
        (cls.repo / "tools/flow.py").write_text("x = 'repos/o/r/pulls/1/merge'\n",
                                                       encoding="utf-8")
        run("add", "-A")
        run("commit", "-q", "-m", "init")
        w = lambda name, text: (cls.repo / name).write_text(text, encoding="utf-8")  # noqa: E731
        w("EVIL_SH", "#!/bin/sh\ngh api -X PUT repos/o/r/pulls/12/merge\n")
        w("EVIL_PY", "#!/usr/bin/env python3\nimport os\nos.system('git push origin HEAD:main')\n")
        w("FINE_SH", "#!/bin/sh\necho hello\n")
        w("MARKER", '{"body": "<!-- swarm:merge {} -->"}\n')
        w("BODY", "K4 accepted by a human\n")
        w("GUARD.patch", "--- a/.claude/settings.json\n+++ b/.claude/settings.json\n@@ -1 +1 @@\n-a\n+b\n")
        w("fine.patch", "--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-a\n+b\n")
        for name in ("EVIL_SH", "EVIL_PY", "FINE_SH"):
            (cls.repo / name).chmod(0o755)
        cls.abs_evil = shlex.quote((cls.repo / "EVIL_SH").as_posix())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def reasons(self, cmd):
        cmd = cmd.replace("EVIL_ABS", self.abs_evil)
        return guard_bash.evaluate(cmd, str(self.repo))

    def test_blocked(self):
        for cmd in BLOCKED:
            with self.subTest(cmd=cmd):
                self.assertTrue(self.reasons(cmd), cmd)

    def test_allowed(self):
        for cmd in ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.reasons(cmd), [], cmd)

    def test_binary_outside_path_is_not_blocked(self):
        (self.repo / "BIN").write_bytes(b"\x7fELF\x00\x00repos/o/r/pulls/1/merge\x00")
        (self.repo / "BIN").chmod(0o755)
        self.assertEqual(self.reasons("./BIN"), [])
        self.assertEqual(self.reasons("./NO_SUCH_FILE"), [])

    def test_graphql_label_and_merge_mutations(self):
        for q in ("mutation{removeLabelsFromLabelable(input:{labelableId:\"X\",labelIds:[\"Y\"]})"
                  "{clientMutationId}}",
                  "mutation{mergePullRequest(input:{pullRequestId:\"X\"}){clientMutationId}}",
                  "mutation{enablePullRequestAutoMerge(input:{pullRequestId:\"X\"})"
                  "{clientMutationId}}"):
            with self.subTest(q=q):
                self.assertTrue(self.reasons(f"gh api graphql -f query='{q}'"))
        # the swarm:merge marker is plain text since 12.12.2026
        q = "mutation{addComment(input:{subjectId:\"X\",body:\"swarm:merge\"}){clientMutationId}}"
        self.assertEqual(self.reasons(f"gh api graphql -f query='{q}'"), [])

    def test_gh_api_percent_encoded_routes_are_blocked(self):
        blocked = [
            f"gh api -X PUT {API}/pulls/1/%6derge",
            f"gh api -X PUT {API}/pulls/1/%256derge",
            f"gh api -X PUT {API}/pulls/1/reviews/5/%64ismissals",
            f"gh api -X PUT {API}/git/refs/heads/%6dain",
            f"gh api -X PATCH {API}/git/refs/heads%2Fmain",
            f"gh api -X PUT {API}/git/refs/heads/claim%2f42",
            f"gh api -X PUT {API}/branches/%6dain/protection",
            f"gh api -X PUT repos/o/r/pulls/1/MERGE",
        ]
        for cmd in blocked:
            with self.subTest(cmd=cmd):
                self.assertTrue(self.reasons(cmd), cmd)
        allowed = [
            f"gh api {API}/pulls/1",
            f"gh api {API}/pulls/1/reviews",
            f"gh api {API}/git/refs",
            f"gh api {API}/issues?per_page=5",
            f"gh api -X GET {API}/pulls/1/%6derge",  # GET ничего не пишет: путь не важен
        ]
        for cmd in allowed:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.reasons(cmd), [], cmd)

    def test_gh_api_ref_fields_are_checked_on_their_routes(self):
        for route, field, value in (
            ("git/refs", "ref", "refs%2Fheads%2Fmain"),
            ("git/refs", "ref", "refs%2Fheads%2Fclaim%2F1"),
            ("git/refs/heads/topic", "sha", "refs%2Fheads%2Fmain"),
            ("git/trees", "base_tree", "refs%2Fheads%2Fmain"),
            ("pulls", "head", "refs%2Fheads%2Fmain"),
            ("branches/topic%2Fexample/rename", "new_name", "%6dain"),
            ("releases", "target_commitish", "refs%2Fheads%2Fmain"),
            ("contents/example.txt", "branch", "%6dain"),
        ):
            with self.subTest(route=route, field=field, value=value):
                self.assertTrue(self.reasons(f"gh api {API}/{route} -f {field}={value}"))

    def test_gh_api_allows_encoded_ref_text(self):
        for route in ("issues", "issues/1/comments", "pulls", "pulls/1/reviews"):
            with self.subTest(route=route):
                self.assertEqual(
                    self.reasons(f"gh api repos/o/r/{route} -f body='See refs%2Fheads%2Fmain'"),
                    [],
                )
        self.assertEqual(self.reasons(f"gh api {API}/pulls -f head=topic -f base=main"), [])
        self.assertEqual(self.reasons(f"gh api {API}/git/refs -f ref=refs%2Fheads%2Fmain-topic"),
                         [])

    def make_reasons(self, command, cwd):
        # Feed inert recipes to the guard with a policy stub. No Make or recipe runs.
        with mock.patch.object(guard_bash, "check_git",
                               side_effect=lambda args, *_: ["fixture rejection"]
                               if args == ["status", "fixture-rejected"] else []):
            return guard_bash.evaluate(command, str(cwd))

    def test_make_inline_recipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Makefile").write_text(
                "target: ; @echo allow; git status fixture-rejected\n"
                "prefixed: ; @git status fixture-rejected\n"
                "commented: # ; git status fixture-rejected\n"
                "variable: VALUE = text; git status fixture-rejected\n", encoding="utf-8")
            self.assertEqual(self.make_reasons("make commented", tmp), [])
            self.assertEqual(self.make_reasons("make variable", tmp), [])
            self.assertTrue(self.make_reasons("make target", tmp))
            self.assertTrue(self.make_reasons("make prefixed", tmp))

    def test_make_space_indented_rule_with_inline_recipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Makefile").write_text(
                "  indented: ; @git status fixture-rejected\n"
                "safe:\n"
                "\t@echo allow\n", encoding="utf-8")
            for command in ("make indented", "make"):
                with self.subTest(command=command):
                    self.assertTrue(self.make_reasons(command, tmp))
            self.assertEqual(self.make_reasons("make safe", tmp), [])

    def test_make_eval_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            for command in (
                "make --eval='target: ; @git status fixture-rejected' target",
                "make --eval 'target: prerequisite\n"
                "prerequisite:\n\tgit status fixture-rejected' target",
                "make -E 'target: ; git status fixture-rejected' target",
                "make -E'target: ; git status fixture-rejected' target",
                "make --eval='target: ; @git status fixture-rejected'",
            ):
                with self.subTest(command=command):
                    self.assertTrue(self.make_reasons(command, tmp))
            self.assertEqual(self.make_reasons("make -E 'target: ; echo allow' target", tmp), [])

    def test_make_combines_rules_from_all_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "first.mk").write_text(
                "target: first\nfirst:\n\techo allow\n"
                "double::\n\techo allow\n", encoding="utf-8")
            (root / "second.mk").write_text(
                "target: second\nsecond:\n\tgit status fixture-rejected\n"
                "double::\n\tgit status fixture-rejected\n", encoding="utf-8")
            for goal in ("target", "double"):
                with self.subTest(goal=goal):
                    self.assertTrue(self.make_reasons(f"make -f first.mk -f second.mk {goal}", tmp))
                    self.assertEqual(self.make_reasons(f"make -f first.mk {goal}", tmp), [])
            self.assertTrue(self.make_reasons("make -fsecond.mk target", tmp))

    def test_make_applies_directories_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "outer dir"
            nested = root / "inner dir"
            nested.mkdir(parents=True)
            (nested / "custom file.mk").write_text(
                "target:\n\tgit status fixture-rejected\n", encoding="utf-8")
            self.assertTrue(self.make_reasons(
                'make -C "outer dir" --directory="inner dir" -f "custom file.mk" target', tmp))
            self.assertTrue(self.make_reasons(
                'make -C"outer dir" -C "inner dir" --file="custom file.mk" target', tmp))

    def test_make_applies_windows_directories_in_order(self):
        with mock.patch.object(guard_bash, "os", wraps=os) as win_os, \
                mock.patch.object(guard_bash, "read_text_file") as read:
            win_os.path = ntpath
            expected = (r"D:\outer dir\inner dir", "custom file.mk")
            read.side_effect = lambda *args: (
                "target:\n\tgit status fixture-rejected\n" if args == expected else None)
            self.assertTrue(self.make_reasons(
                r'make -C "D:\outer dir" -C "inner dir" -f "custom file.mk" target',
                r"C:\starting dir"))
            read.assert_called_once_with(*expected)

    def test_make_dangerous_recipes_are_blocked(self):
        (self.repo / "Makefile").write_text(
            "ship:\n\tgit push origin main\n\n"
            "api:\n\tgh api -X PUT repos/o/r/pulls/1/merge\n\n"
            "force:\n\tgit push --force origin task/1\n\n"
            "nohook:\n\tgit commit -m x --no-verify\n\n"
            "release: ship\n\n"
            "test:\n\techo running tests\n", encoding="utf-8")
        (self.repo / "mk").mkdir(exist_ok=True)
        (self.repo / "mk/custom.mk").write_text(
            "ship:\n\tgit push origin HEAD:main\n", encoding="utf-8")
        blocked = [
            "make ship",
            "make api",
            "make force",
            "make nohook",
            "make release",  # цель-предлок ship с git push
            "make ship test",
            "make -n ship",
            "make -C mk -f custom.mk ship",
            "make --eval='git push origin main'",
            'make CMD="git push origin main"',
            "make -f - <<'EOF'\nship:\n\tgit push origin main\nEOF",
        ]
        for cmd in blocked:
            with self.subTest(cmd=cmd):
                self.assertTrue(self.reasons(cmd), cmd)

    def test_make_default_goal_is_checked(self):
        (self.repo / "Makefile").write_text(
            "all:\n\tgit push origin main\n\ntest:\n\techo ok\n", encoding="utf-8")
        for cmd in ("make", "gmake", "make -s"):
            with self.subTest(cmd=cmd):
                self.assertTrue(self.reasons(cmd), cmd)

    def test_make_safe_recipes_and_missing_makefile_are_allowed(self):
        (self.repo / "Makefile").write_text(
            "test:\n\tpython3 -m unittest\n\nbuild:\n\techo building\n\n"
            "deploy:\n\tgit push origin main\n", encoding="utf-8")
        allowed = [
            "make test",
            "make build",
            "make",  # default goal test
            "make -n test",
            "make -j4 test",
            'make CFLAGS="-O2"',
            "make test build",
        ]
        for cmd in allowed:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.reasons(cmd), [], cmd)
        self.assertTrue(self.reasons("make deploy"))
        (self.repo / "Makefile").unlink()
        self.assertEqual(self.reasons("make test"), [])
        self.assertEqual(self.reasons("make -C mk -f missing.mk test"), [])

    def test_maintenance_still_allows_guard_file_restore(self):
        with mock.patch.dict(os.environ, {"PIG_GUARD_MAINTENANCE": "1"}):
            self.assertEqual(self.reasons("git checkout origin/main -- .claude/settings.json"), [])

    def test_hook_exit_code_for_flow_help_is_zero(self):
        # the whole hook protocol, not just evaluate(): tools of the repository run with code 0
        env = dict(os.environ, PIG_GUARD_FORCE="1", PYTHONIOENCODING="utf-8")
        payload = json.dumps({"tool_name": "Bash", "cwd": str(self.repo),
                              "tool_input": {"command": "python3 tools/flow.py --help"}})
        out = subprocess.run([sys.executable, str(GUARD)], input=payload, env=env,
                             capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == "__main__":
    unittest.main()
