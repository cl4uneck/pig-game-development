"""Tests for tools/merge (merge policy of the swarm, classes K0-K4).

No network: every gh call is answered from canned JSON through GH_FAKE_DIR
(tools/lib/github.py). Git is real: the script runs from a temporary clone whose
origin/main holds the same script, policy and humans.txt, and the PR head is a real
commit published as refs/pull/12/head of the local bare origin.

Run: python3 -m unittest discover -s tests
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HEAD = "a" * 40  # replaced in setUp by the sha of the real PR head commit
OTHER = "b" * 40
LOCK = "1" * 40
NOW = "2026-12-10T12:00:00Z"
OPENED = "2026-12-10T08:00:00Z"
AUTHOR_MODEL, AUTHOR_VENDOR = "anthropic/claude-sonnet-5-5", "anthropic"
DEV = "cl4uneck/pig-game-development"
BASE = "cl4uneck/pig-game-base"


sys.path.insert(0, str(REPO / "tests"))
import approval_cases  # noqa: E402  (table shared with tests/test_swarm_queue_review.py)


def load_merge_module():
    sys.path.insert(0, str(REPO / "tools/lib"))
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("pig_merge_under_test", REPO / "tools/merge.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git_env(tmp):
    env = dict(os.environ)
    cfg = Path(tmp) / "gitconfig"
    cfg.touch()
    env.update({"GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONIOENCODING": "utf-8"})
    for key in ("PIG_SESSION_ID", "PIG_ALLOW_MAIN_PUSH", "PIG_SESSION_LOG"):
        env.pop(key, None)
    return env


def marker(sha=None, verdict="RECOMMEND_MERGE", model="openai/gpt-5.5", vendor="openai"):
    return (f"<!-- agent-review sha={sha or HEAD} verdict={verdict} "
            f"reviewer_model={model} reviewer_vendor={vendor} -->")


def review(login, model="openai/gpt-5.5", vendor="openai", sha=None, state="APPROVED",
           at="2026-12-10T10:00:00Z", commit=None, verdict="RECOMMEND_MERGE", body=None):
    if body is None:
        body = "RECOMMEND MERGE\n" + marker(sha, verdict, model, vendor)
    return {"author": {"login": login}, "state": state, "submittedAt": at, "body": body,
            "commit": {"oid": commit or HEAD}}


def comment(login, body, at="2026-12-10T11:00:00Z"):
    return {"author": {"login": login}, "body": body, "createdAt": at}


def commits(when=OPENED, authors=("alice",)):
    return [{"oid": HEAD, "authors": [{"login": a} for a in authors], "committedDate": when}]


def swarm_marker(**changes):
    data = {"task_id": "A1", "issue": 7, "session": "S-author", "author_model": AUTHOR_MODEL,
            "author_vendor": AUTHOR_VENDOR}
    data.update(changes)
    return f"## Что сделано\n<!-- swarm:pr {json.dumps(data)} -->"


def base_pr(**changes):
    pr = {
        "number": 12, "url": "https://github.com/o/r/pull/12", "state": "OPEN", "isDraft": False,
        "baseRefName": "main", "headRefName": "task/12-x", "headRefOid": HEAD,
        "labels": [{"name": "type:task"}], "createdAt": OPENED, "mergeable": "MERGEABLE",
        "isCrossRepository": False, "author": {"login": "alice"}, "comments": [],
        "body": swarm_marker(), "changedFiles": 1, "commits": commits(),
        "reviews": [review("bob")],
    }
    pr.update(changes)
    return pr


def run(cmd, cwd, env):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=True)


class MergeCase(unittest.TestCase):
    POLICY_EDIT = None
    BOOTSTRAP = False

    def setUp(self):
        global HEAD
        self.tmp = Path(tempfile.mkdtemp())
        self.env = git_env(self.tmp)
        self.origin = self.tmp / "origin.git"
        run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], self.tmp, self.env)
        self.clone = self.tmp / "clone"
        self.clone.mkdir()
        run(["git", "init", "-q", "-b", "main"], self.clone, self.env)
        (self.clone / "tools/lib").mkdir(parents=True)
        (self.clone / "docs/team").mkdir(parents=True)
        (self.clone / "docs/team/humans.txt").write_text(
            "# humans\nHuman-One\nhuman-two\nalice\nbob\ncarol\ndave\n")
        (self.clone / ".gitignore").write_text("__pycache__/\n")
        run(["git", "remote", "add", "origin", str(self.origin)], self.clone, self.env)
        if self.BOOTSTRAP:
            self.commit_all("main without script")
            run(["git", "push", "-q", "origin", "main"], self.clone, self.env)
            run(["git", "checkout", "-q", "-b", "pr"], self.clone, self.env)
            self.add_script()
            self.commit_all("pr adds script")
            HEAD = self.git("rev-parse", "HEAD")
            run(["git", "push", "-q", "origin", f"{HEAD}:refs/pull/12/head"], self.clone, self.env)
        else:
            self.add_script()
            self.commit_all("init")
            run(["git", "push", "-q", "origin", "main"], self.clone, self.env)
            self.new_head()
        self.fake = self.tmp / "gh"
        self.fake.mkdir()
        self.env.update(GH_FAKE_DIR=str(self.fake), PIG_MERGE_NOW=NOW)
        self.defaults()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *args):
        return run(["git", *args], self.clone, self.env).stdout.strip()

    def commit_all(self, msg):
        run(["git", "add", "-A"], self.clone, self.env)
        run(["git", "commit", "-q", "-m", msg], self.clone, self.env)

    def add_script(self):
        shutil.copyfile(REPO / "tools/merge.py", self.clone / "tools/merge.py")
        shutil.copyfile(REPO / "tools/lib/github.py", self.clone / "tools/lib/github.py")
        shutil.copyfile(REPO / "tools/swarm_lib.py", self.clone / "tools/swarm_lib.py")
        policy = json.loads((REPO / "tools/merge_policy.json").read_text(encoding="utf-8"))
        # Legacy fixtures exercise existing merge rules independently of reviewer qualifications.
        policy["pr_review_policy"]["enforce"] = False
        policy["repos"][DEV]["local_gates"] = []
        policy["repos"][BASE]["remote"] = str(self.origin)
        if self.POLICY_EDIT:
            self.POLICY_EDIT(policy)
        (self.clone / "tools/merge_policy.json").write_text(json.dumps(policy, indent=2))

    def advance_main(self, files):
        """Commit files to main (clone and origin stay equal)."""
        for rel, text in files.items():
            path = self.clone / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.commit_all("main moves")
        run(["git", "push", "-q", "origin", "main"], self.clone, self.env)

    def new_head(self, parent=None):
        """A real PR head commit (same tree as its parent), published as refs/pull/12/head."""
        global HEAD
        parent = parent or self.git("rev-parse", "origin/main")
        HEAD = self.git("commit-tree", f"{parent}^{{tree}}", "-p", parent, "-m", "pr")
        run(["git", "push", "-q", "-f", "origin", f"{HEAD}:refs/pull/12/head"], self.clone,
            self.env)
        return HEAD

    def put(self, key, data):
        (self.fake / f"{key}.json").write_text(json.dumps(data))

    def put_error(self, key, text):
        (self.fake / f"{key}.error").write_text(text)

    def defaults(self, files=("src/app.py",), pr=None):
        self.put("pr-view", pr or base_pr())
        self.put("pr-head", {"headRefOid": HEAD})
        self.put("pr-files", [[{"filename": f} for f in files]])
        self.put("me", {"login": "alice"})
        self.put("timeline", [[]])
        self.put("issue-7", {"labels": []})
        self.put("issue-timeline-7", [[]])
        self.pushed(OPENED)
        self.put("main-checks", {"check_runs": []})
        self.put("head-checks", [{"check_runs": [{"name": "ci", "status": "completed",
                                                   "conclusion": "success"}]}])
        self.put("head-status", {"statuses": []})
        self.put("lock-main", {"object": {"sha": "d" * 40}})
        self.put("lock-parent", {"tree": {"sha": "7" * 40}, "message": "x",
                                 "committer": {"date": "2026-12-10T00:00:00Z"}})
        self.put("lock-commit", {"sha": LOCK})
        self.put("lock-ref", {"object": {"sha": LOCK}})
        self.put("merge", {"sha": "e" * 40, "merged": True})

    def pushed(self, when, head=None, branch="task/12-x", extra=()):
        """Server record of the head push (GET repos/{repo}/activity)."""
        rows = [{"activity_type": "push", "timestamp": when, "after": head or HEAD,
                 "ref": f"refs/heads/{branch}", "actor": {"login": "alice"}}, *extra]
        self.put("activity", rows)

    def set_pr(self, **changes):
        self.put("pr-view", base_pr(**changes))

    def calls(self, key=None):
        log = self.fake / "calls.jsonl"
        rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return [r for r in rows if key is None or r["key"] == key]

    def merge(self, *args, session="S-merge", repo=None):
        cmd = [sys.executable, str(self.clone / "tools/merge.py"), "12", *args]
        if session:
            cmd += ["--session", session]
        return subprocess.run(cmd, cwd=self.clone, env=self.env, capture_output=True, text=True,
                              encoding="utf-8")

    def dry(self, *args, **kw):
        out = self.merge("--dry-run", "--allow-unmerged-script", *args, **kw)
        try:
            self.decision = json.loads(out.stdout)
        except ValueError:
            self.fail(out.stdout + out.stderr)
        return out

    def failing(self):
        return {c["name"]: c["reason"] for c in self.decision["checks"] if c["result"] == "fail"}

    def assert_refused(self, name, text=None, *args, **kw):
        out = self.dry(*args, **kw)
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn(name, self.failing(), self.decision)
        if text:
            self.assertIn(text, self.failing()[name])


class LogAutomergeTest(MergeCase):
    LOG = "logs/sessions/2026-12-10_Alice_swarm_123abc.json"
    CLEAN_LOG = '{"contributor": "ALICE", "milestone": "swarm", "tasks": []}'

    @staticmethod
    def POLICY_EDIT(policy):
        policy["repos"][DEV]["local_gates"] = [["python3", "-c", "raise SystemExit(91)"]]

    def add_script(self):
        super().add_script()
        for name in ("supervisor_sync.py", "contributor.py", "log_session.py", "swarm_stats.py"):
            shutil.copyfile(REPO / "tools" / name, self.clone / "tools" / name)

    def publish(self, changes, rows, **pr):
        global HEAD
        self.git("switch", "--detach", "main")
        for name, content in changes.items():
            path = self.clone / name
            if content is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
        self.commit_all("session log PR")
        HEAD = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "-f", "origin", f"{HEAD}:refs/pull/12/head")
        self.git("switch", "main")
        self.defaults(pr=base_pr(changedFiles=len(rows), **{"reviews": [], **pr}))
        self.put("pr-files", [rows])

    def publish_log(self, content=None, path=None, **pr):
        path = path or self.LOG
        self.publish({path: self.CLEAN_LOG if content is None else content},
                     [{"filename": path, "status": "added"}], **pr)

    def test_log_automerge_new_own_log_without_review_in_same_session(self):
        self.publish_log()
        out = self.dry(session="S-author")
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertTrue(self.decision["ok"])
        self.assertEqual(self.decision["class"], "K0-log")
        self.assertEqual(self.decision["review"]["approvals"], [])
        names = {check["name"] for check in self.decision["checks"] if check["result"] == "ok"}
        self.assertTrue({"log-schema", "log-secrets"} <= names)
        self.assertNotIn("local-gates", names)
        self.assertEqual(self.merge(session="S-author").returncode, 0)
        self.assertEqual(len(self.calls("merge")), 1)

    def test_log_automerge_modified_removed_and_missing_status_need_review(self):
        self.advance_main({self.LOG: self.CLEAN_LOG})
        for actual, advertised, content in (("modified", "modified", "{}"),
                                             ("removed", "removed", None),
                                             ("modified", "added", "{}")):
            with self.subTest(actual=actual, advertised=advertised):
                self.publish({self.LOG: content}, [{"filename": self.LOG, "status": advertised}])
                self.assert_refused("review", "нужно одобрений")
                self.assertEqual(self.decision["class"], "K0")
        new = self.LOG.replace("123abc", "456def")
        self.publish({new: self.CLEAN_LOG}, [{"filename": new}])
        self.assert_refused("review", "нужно одобрений")

    def test_log_automerge_other_file_needs_review_even_if_api_omits_it(self):
        log = {"filename": self.LOG, "status": "added"}
        for advertised in (True, False):
            with self.subTest(advertised=advertised):
                rows = [log, {"filename": "docs/a.md", "status": "added"}] if advertised else [log]
                self.publish({self.LOG: self.CLEAN_LOG, "docs/a.md": "# Doc"}, rows)
                self.assert_refused("review", "нужно одобрений")
                self.assertEqual(self.decision["class"], "K1")

    def test_log_automerge_refuses_secrets_without_reporting_contents(self):
        for token in (r"gho_\u0061bc", r"\u0073k-example", "private@example.net",
                      "C:/Unity/Personal.ulf", "Authorization: Basic example"):
            with self.subTest(token=token):
                self.publish_log('{"contributor":"alice","note":"' + token + '"}')
                self.assert_refused("log-secrets", "найден секрет", session="S-author")
                self.assertNotIn(token, json.dumps(self.decision))

    def test_log_automerge_json_secrets(self):
        cases = [
            {"password": "example"}, {"secret": "example"}, {"api_key": "example"},
            {"token": "example"}, {"access_token": "example"},
            {"note": "AKIA1234567890ABCDEF"}, {"note": "xoxb-example-token"},
            {"note": "eyJabcdefghijk.abcdefghijk.abcdefghijk"},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.publish_log(json.dumps({"contributor": "alice", **case}))
                self.assert_refused("log-secrets", session="S-author")

    def test_log_automerge_tokens_metadata_is_not_secret(self):
        content = {"contributor": "alice", "milestone": "swarm", "tasks": [],
                   "tokens": {"input": 100, "cached_input": 0, "output": 50,
                              "accuracy": "exact"},
                   "password": "", "secret": None, "token": 0}
        self.publish_log(json.dumps(content))
        out = self.dry(session="S-author")
        self.assertEqual(out.returncode, 0, out.stdout)

    def test_log_automerge_refuses_invalid_json_and_contributor(self):
        for content in ('{"contributor":', '{"contributor": "bob"}'):
            with self.subTest(content=content):
                self.publish_log(content)
                self.assert_refused("log-schema", session="S-author")

    def test_log_automerge_foreign_filename_needs_review(self):
        self.publish_log(path=self.LOG.replace("_Alice_", "_Bob_"))
        self.assert_refused("review", "нужно одобрений")

    def test_log_automerge_supervisor_refuses_policy_violation(self):
        self.publish_log(json.dumps({"contributor": "alice", "tasks": [
            {"runs": [{"role": "worker", "model": "example/astra"}]}
        ]}))
        self.assert_refused("log-schema", "supervisor_sync.py --dry-run -> 2")

    def test_log_automerge_supervisor_checks_report_even_on_exit_zero(self):
        self.advance_main({"tools/supervisor_sync.py":
                           "print('{\"policy_violations\": [\"violation\"]}')\n"})
        self.publish_log()
        self.assert_refused("log-schema", "policy_violations")

    def test_log_automerge_switches_to_ordinary_review_on_veto(self):
        self.publish_log()
        for response in (
            {"reviews": [review("bob", state="CHANGES_REQUESTED", commit=OTHER)]},
            {"reviews": [], "comments": [comment("bob", marker(verdict="RETURN_FOR_REVISION"))]},
            {"reviews": [], "comments": [
                comment("bob", marker(verdict="RETURN_FOR_REVISION")),
                comment("bob", marker(sha=OTHER), at="2026-12-10T11:30:00Z"),
            ]},
        ):
            with self.subTest(response=response):
                self.set_pr(**response)
                self.assert_refused("review", session="S-author")
                self.assertEqual(self.decision["class"], "K0")

    def test_log_automerge_rechecks_veto_before_merge(self):
        self.publish_log()
        later = base_pr(reviews=[review("bob", state="CHANGES_REQUESTED")])
        (self.fake / "pr-view.2.json").write_text(json.dumps(later), encoding="utf-8")
        out = self.merge(session="S-author")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("CHANGES_REQUESTED", out.stderr)
        self.assertEqual(self.calls("merge"), [])


class ClassTest(MergeCase):
    def test_k1_ok(self):
        out = self.dry()
        self.assertEqual((out.returncode, self.decision["class"]), (0, "K1"), self.decision)
        self.assertEqual(self.decision["method"], "squash")

    def test_k0_docs(self):
        self.defaults(files=("logs/s.json", "README.md"))
        self.dry()
        self.assertEqual(self.decision["class"], "K0")

    def test_k2_by_label(self):
        self.set_pr(labels=[{"name": "contract-change"}])
        self.dry()
        self.assertEqual(self.decision["class"], "K2")

    def test_k2_by_contracts_file(self):
        self.advance_main({"tools/contracts.json": json.dumps({"paths": ["sim/**"]})})
        self.new_head()
        self.defaults(files=("sim/core.py",))
        self.dry()
        self.assertEqual(self.decision["class"], "K2")

    def test_k3_pure_with_companion_tests(self):
        self.defaults(files=(".githooks/pre-push", "tests/test_guard_x.py", "tests/test_merge_y.py"))
        self.set_pr(reviews=[review("bob"), review("carol", model="google/gemini", vendor="google")])
        out = self.dry()
        self.assertEqual((out.returncode, self.decision["class"]), (0, "K3"), self.decision)

    def test_shared_approval_table(self):
        """Общая таблица с очередью (`tests/approval_cases.py`): те же случаи, те же одобряющие."""
        for name, specs, commit_authors, want in approval_cases.CASES:
            with self.subTest(name):
                reviews = [approval_cases.to_gh(approval_cases.build(x, HEAD)) for x in specs]
                self.set_pr(reviews=reviews, commits=commits(authors=commit_authors))
                self.dry()
                got = sorted(a["login"] for a in self.decision["review"].get("approvals", []))
                self.assertEqual(got, sorted(want), self.decision["review"])

    def test_k3_mixed_is_refused(self):
        self.defaults(files=("AGENTS.md", "tools/other.py"))
        self.assert_refused("class", "раздели PR")
        self.assertEqual(self.decision["class"], "K3")

    def test_k3_mixed_with_other_tests_is_refused(self):
        self.defaults(files=("tools/merge.py", "tests/test_other.py"))
        self.assert_refused("class", "раздели PR")

    def test_k4_label(self):
        self.set_pr(labels=[{"name": "human-gate"}])
        self.dry()
        self.assertEqual(self.decision["class"], "K4")

    def test_history_import_uses_merge_method(self):
        self.set_pr(labels=[{"name": "history-import"}])
        self.dry()
        self.assertEqual(self.decision["method"], "merge")
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("merge")[0]["args"][5], "merge_method=merge")


class MergeMethodTest(MergeCase):
    def settings(self, **flags):
        self.put("repo-settings", flags)

    def merge_args(self):
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        return self.calls("merge")[0]["args"]

    def test_squash_allowed(self):
        self.settings(allow_squash_merge=True, allow_merge_commit=True)
        self.dry()
        self.assertEqual(self.decision["method"], "squash")
        self.assertEqual(self.merge_args()[5], "merge_method=squash")

    def test_squash_forbidden_uses_merge_commit(self):
        self.settings(allow_squash_merge=False, allow_merge_commit=True)
        self.dry()
        self.assertEqual(self.decision["method"], "merge")
        self.assertEqual(self.merge_args()[5], "merge_method=merge")

    def test_history_import_keeps_merge(self):
        self.settings(allow_squash_merge=True)
        self.set_pr(labels=[{"name": "history-import"}])
        self.dry()
        self.assertEqual(self.decision["method"], "merge")

    def test_both_methods_forbidden_refuses_before_merge(self):
        self.settings(allow_squash_merge=False, allow_merge_commit=False)
        self.assert_refused("method", "запрещены")
        out = self.merge()
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.calls("merge"), [])

    def test_unknown_settings_use_squash(self):
        self.dry()  # no canned repo-settings: the call fails
        self.assertEqual(self.decision["method"], "squash")
        self.settings(allow_merge_commit=True)  # the field is missing
        self.dry()
        self.assertEqual(self.decision["method"], "squash")
        self.put("repo-settings", None)
        self.dry()
        self.assertEqual(self.decision["method"], "squash")


class PathTest(MergeCase):
    def test_case_variant_of_guard_path_is_k3(self):
        for path in (".Claude/settings.json", "Tools/lib/GitHub.py", ".GITHOOKS/pre-push",
                     "Tools/Merge.py", "docs/Agents.MD", "tools/merge.py.", ".claude\\x.json",
                     "Tools/Parallel_Test_Runner.py"):
            with self.subTest(path=path):
                self.defaults(files=(path,))
                self.dry()
                self.assertEqual(self.decision["class"], "K3")

    def test_case_collision_refused(self):
        self.defaults(files=("docs/a.md", "docs/A.md"))
        self.assert_refused("path-collision", "docs/A.md")

    def test_case_collision_with_origin_main_refused(self):
        self.advance_main({"docs/a.md": "x"})
        self.new_head()
        self.defaults(files=("docs/A.md",))
        self.assert_refused("path-collision")
        self.defaults(files=("docs/a.md",))  # the same path: a normal edit
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_truncated_file_list_refused(self):
        self.set_pr(changedFiles=3001)
        self.put("pr-files", [[{"filename": f"f{i}.txt"} for i in range(3000)]])
        self.assert_refused("files-complete", "3000")

    def test_files_of_the_head_diff_are_classified(self):
        """A guard file in the real diff counts even if the GitHub list omitted it."""
        self.advance_main({"x.txt": "1"})
        parent = self.git("rev-parse", "origin/main")
        (self.clone / ".githooks").mkdir()
        (self.clone / ".githooks/pre-push").write_text("x")
        run(["git", "add", "-A"], self.clone, self.env)
        tree = self.git("write-tree")
        run(["git", "reset", "-q", "--hard", "HEAD"], self.clone, self.env)
        global HEAD
        HEAD = self.git("commit-tree", tree, "-p", parent, "-m", "pr")
        run(["git", "push", "-q", "-f", "origin", f"{HEAD}:refs/pull/12/head"], self.clone, self.env)
        (self.clone / ".githooks").exists() and shutil.rmtree(self.clone / ".githooks")
        self.defaults(files=("src/app.py",))
        self.dry()
        self.assertEqual(self.decision["class"], "K3")


class GuardPathsTest(unittest.TestCase):
    """The policy file against the design table (production/swarm section 5.3)."""

    DEV_TABLE = {
        "K3": ["AGENTS.md", "CLAUDE.md", "docs/AGENTS.md", "tools/CLAUDE.md", ".claude/settings.json",
               ".claude/agents/x.md", ".claude/skills/a/SKILL.md", ".codex/rules/g.rules",
               ".githooks/pre-push", ".github/workflows/x.yml", ".github/scripts/a.py",
               ".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS", "tools/merge", "tools/merge.cmd",
               "tools/merge.py", "tools/merge_policy.json", "tools/lib/github.py",
               "tools/install-agent-guards", "tools/install-agent-guards.py",
               "tools/contracts.json", "docs/team/humans.txt", "docs/team/audit-exceptions.txt", "Tools/Merge.py", ".Claude/x"],
        "K1": [".github/ISSUE_TEMPLATE/bug.md", ".github/pull_request_template.md",
               "subagents.md", "library.md", "skills.md", ".agents/skills/x/SKILL.md",
               "templates/a.md", "decisions/README.md", "docs/a.md", "src/app.py"],
        "K0": ["logs/s.json", "README.md"],
    }
    BASE_TABLE = {
        "K3": ["AGENTS.md", "docs/AGENTS.md", ".claude/hooks/x.py", ".github/workflows/a.yml"],
        "K1": ["decisions/README.md", "decisions/adr/001.md"],
        "K0": ["production/swarm/README.md", "log/a.md", "README.md"],
    }

    @classmethod
    def setUpClass(cls):
        cls.mod = load_merge_module()
        cls.pol = json.loads((REPO / "tools/merge_policy.json").read_text(encoding="utf-8"))

    def test_guard_paths_match_design(self):
        for repo, table in ((DEV, self.DEV_TABLE), (BASE, self.BASE_TABLE)):
            for expected, paths in table.items():
                for path in paths:
                    with self.subTest(repo=repo, path=path):
                        cls, _, problems = self.mod.classify(
                            [path], set(), self.pol["repos"][repo], self.pol, [])
                        self.assertEqual(cls, expected)
                        self.assertEqual(problems, [])

    def test_mixed_decisions_is_at_least_k1(self):
        cls, _, _ = self.mod.classify(["logs/a.json", "decisions/README.md"], set(),
                                      self.pol["repos"][DEV], self.pol, [])
        self.assertEqual(cls, "K1")
        cls, _, _ = self.mod.classify(["log/a.md", "decisions/README.md"], set(),
                                      self.pol["repos"][BASE], self.pol, [])
        self.assertEqual(cls, "K1")

    def test_helpers(self):
        self.assertEqual(self.mod.norm_model(" Anthropic/Claude-X "), ("claude-x", "anthropic"))
        self.assertEqual(self.mod.norm_model("gpt-5"), ("gpt-5", ""))
        self.assertEqual(self.mod.parse_attrs("sha=a verdict=RECOMMEND MERGE reviewer_model=x/y")
                         ["verdict"], "RECOMMEND MERGE")


class ReviewPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_merge_module()
        cls.pol = cls.mod.load_policy()
        # These cases cover the enforced review-policy behavior regardless of
        # the repository's default (which can be disabled for legacy fixtures).
        cls.pol["pr_review_policy"]["enforce"] = True

    def evaluate(self, model, vendor="openai", effort="high", author_model=AUTHOR_MODEL,
                 pr_class="K2", policy=None, sha=None, labels=(), task_id="A1",
                 fallback=None, reason="", pushed_at=None, submitted_at=NOW,
                 opened_at=OPENED, milestone_gate=False):
        body = marker(sha=sha, model=model, vendor=vendor)
        if effort is not None:
            body = body.replace(" -->", f" reviewer_effort={effort} -->")
        if fallback is not None:
            body = body.replace(" -->", f" fallback={fallback} -->")
        pr = base_pr(reviews=[review("bob", body=f"{reason}\n{body}", at=submitted_at)],
                     labels=[{"name": label} for label in labels], createdAt=opened_at)
        meta = {"author_model": author_model, "author_vendor": author_model.split("/")[0],
                "task_id": task_id}
        return self.mod.evaluate_reviews(
            pr, HEAD, "alice", {"alice"}, meta, pr_class,
            self.pol if policy is None else policy, self.mod.ts(pushed_at), {"alice", "bob"}, [],
            milestone_gate=milestone_gate,
        )

    def assert_approved(self, result):
        info, reasons = result
        self.assertEqual(len(info["approvals"]), 1)
        self.assertEqual(info["rejected"], [])
        self.assertEqual(reasons, [])

    def assert_rejected(self, result, message):
        info, reasons = result
        self.assertEqual(info["approvals"], [])
        self.assertEqual(len(info["rejected"]), 1)
        self.assertIn(message, info["rejected"][0]["why"])
        self.assertTrue(reasons)

    def test_ultra_and_high_required_for_k2_k3_and_milestone_gates(self):
        for scope in ({"pr_class": "K2"}, {"pr_class": "K3"},
                      {"pr_class": "K1", "labels": ("milestone-gate",)},
                      {"pr_class": "K0", "task_id": "M2-gate"},
                      {"pr_class": "K4", "milestone_gate": True}):
            with self.subTest(scope=scope):
                self.assert_approved(self.evaluate("OpenAI/GPT-6.2-ASTRA", **scope))
                self.assert_rejected(self.evaluate("gpt-6.2-sol", **scope), "не разрешена")
                self.assert_rejected(self.evaluate("gpt-6.2-astra", effort=None, **scope),
                                     "reviewer_effort: не указан")

    def test_ordinary_k0_k1_and_k4_keep_legacy_merge_checks(self):
        for pr_class, effort in (("K0", "medium"), ("K1", "high"), ("K4", None)):
            with self.subTest(pr_class=pr_class):
                self.assert_approved(self.evaluate("gpt-6.2-sol", pr_class=pr_class, effort=effort))

    def test_review_model_neon_high_counts(self):
        self.assert_approved(self.evaluate("google/gemini-4-neon", vendor="google"))
        self.assert_rejected(self.evaluate("google/gemini-4-neon", vendor="google", effort="medium"),
                             "reviewer_effort: medium")

    def test_review_model_fable_high_accepts_version_suffix(self):
        for model in ("claude-fable", "claude-fable-5-2"):
            with self.subTest(model=model):
                info, reasons = self.evaluate(model, vendor="anthropic")
                self.assertEqual(info["approvals"], [
                    {"login": "bob", "model": model, "vendor": "anthropic"},
                ])
                self.assertEqual(reasons, [])

    def test_review_model_outside_allowlist_is_rejected(self):
        for model, vendor in (("openai/gpt-6.2-sol", "openai"),
                              ("anthropic/claude-fable-other", "anthropic")):
            with self.subTest(model=model):
                self.assert_rejected(self.evaluate(model, vendor=vendor), "не разрешена")

    def test_review_effort_must_be_exactly_high(self):
        for effort in ("medium", "HIGH"):
            with self.subTest(effort=effort):
                self.assert_rejected(self.evaluate("gpt-6.2-astra", effort=effort),
                                     f"reviewer_effort: {effort}")

    def test_missing_review_effort_is_rejected(self):
        self.assert_rejected(self.evaluate("gpt-6.2-astra", effort=None), "reviewer_effort: не указан")

    def test_review_model_matching_author_is_rejected(self):
        self.assert_rejected(self.evaluate("gpt-6.2-astra", author_model="openai/gpt-6.2-astra"),
                             "совпадает с автором")
        self.assert_rejected(self.evaluate("claude-fable-5-2", vendor="anthropic",
                                           author_model="anthropic/claude-fable"),
                             "совпадает с автором")

    def test_approval_with_stale_marker_is_rejected(self):
        self.assert_rejected(self.evaluate("gpt-6.2-astra", sha=OTHER), "не на head")

    def test_heavy_fallback_counts_at_24_hours_after_head_push(self):
        kwargs = {"pr_class": "K3", "fallback": "no-ultra", "pushed_at": "2026-12-10T09:00:00Z"}
        self.assert_approved(self.evaluate("gpt-6.2-sol", submitted_at="2026-12-11T09:00:00Z", **kwargs))
        self.assert_rejected(
            self.evaluate("gpt-6.2-sol", submitted_at="2026-12-11T08:59:59Z", **kwargs),
            "нужны 24 ч")

    def test_fallback_wait_starts_at_opening_if_head_was_pushed_earlier(self):
        self.assert_rejected(self.evaluate("gpt-6.2-sol", fallback="no-ultra",
                                           pushed_at="2026-12-09T08:00:00Z"),
                             "нужны 24 ч")

    def test_quota_does_not_bypass_wait_or_missing_timestamps(self):
        reason = "Окно ультра: Weekly · Fable — 20%"
        for pushed, opened, submitted in ((None, OPENED, NOW),
                                          ("2026-12-10T09:00:00Z", None, NOW),
                                          ("2026-12-10T09:00:00Z", OPENED, "2026-12-11T08:59:59Z"),
                                          ("2026-12-10T09:00:00Z", OPENED, None)):
            with self.subTest(pushed=pushed, opened=opened, submitted=submitted):
                self.assert_rejected(self.evaluate("gpt-6.2-sol", fallback="no-ultra", reason=reason,
                                                   pushed_at=pushed, opened_at=opened, submitted_at=submitted),
                                     "нужны 24 ч")
        self.assert_approved(self.evaluate("gpt-6.2-sol", fallback="no-ultra", reason=reason,
                                           pushed_at="2026-12-10T09:00:00Z",
                                           submitted_at="2026-12-11T09:00:00Z"))

    def test_fallback_requires_marker_heavy_high_and_independence(self):
        reason = "Окно ультра: Weekly · Fable — 0%"
        self.assert_rejected(self.evaluate("gpt-6.2-sol", reason=reason), "не разрешена")
        self.assert_rejected(self.evaluate("gpt-6.2-sol", fallback="other", reason=reason),
                             "не разрешена")
        self.assert_rejected(self.evaluate("gpt-6.1-terra", fallback="no-ultra", reason=reason),
                             "не разрешена")
        self.assert_rejected(self.evaluate("gpt-6.2-sol", fallback="no-ultra", reason=reason,
                                           effort="medium"), "reviewer_effort: medium")
        self.assert_rejected(self.evaluate("gpt-6.2-sol-1", fallback="no-ultra", reason=reason,
                                           author_model="openai/gpt-6.2-sol"), "совпадает с автором")

    def test_transition_preserves_legacy_approval_on_current_head(self):
        policy = dict(self.pol, pr_review_policy=dict(self.pol["pr_review_policy"], enforce_from=NOW))
        self.assert_approved(self.evaluate("gpt-6.2-sol", pr_class="K3", policy=policy,
                                           effort=None, submitted_at="2026-12-10T11:59:59Z"))
        self.assert_rejected(self.evaluate("gpt-6.2-sol", pr_class="K3", policy=policy, effort=None),
                             "не разрешена")

    def test_approval_without_policy_enforcement_keeps_legacy_rules(self):
        legacy = {key: value for key, value in self.pol.items() if key != "pr_review_policy"}
        disabled = dict(self.pol, pr_review_policy=dict(self.pol["pr_review_policy"], enforce=False))
        for policy in (legacy, disabled):
            info, reasons = self.evaluate("openai/gpt-5.5", effort=None, policy=policy)
            self.assertEqual(len(info["approvals"]), 1)
            self.assertEqual(info["rejected"], [])
            self.assertEqual(reasons, [])


class ReviewTest(MergeCase):
    def test_author_review_does_not_count(self):
        self.set_pr(reviews=[review("alice")])
        self.assert_refused("review", "нужно одобрений")
        self.assertEqual(self.decision["review"]["rejected"][0]["why"], "автор PR")

    def test_commit_author_review_does_not_count(self):
        self.set_pr(commits=commits(authors=("alice", "bob")))
        self.assert_refused("review")
        self.assertEqual(self.decision["review"]["rejected"][0]["why"], "автор коммита PR")

    def test_review_on_old_sha_does_not_count(self):
        self.set_pr(reviews=[review("bob", commit=OTHER)])
        self.assert_refused("review")
        self.set_pr(reviews=[review("bob", sha=OTHER)])
        self.assert_refused("review", "нужно одобрений")

    def test_same_model_is_refused(self):
        self.set_pr(reviews=[review("bob", model=AUTHOR_MODEL, vendor=AUTHOR_VENDOR)])
        self.assert_refused("review")
        self.assertIn("совпадает", self.decision["review"]["rejected"][0]["why"])

    def test_same_model_without_provider_prefix_refused(self):
        self.set_pr(reviews=[review("bob", model="claude-sonnet-5-5", vendor="anthropic")])
        self.assert_refused("review")
        self.assertIn("совпадает", self.decision["review"]["rejected"][0]["why"])
        self.set_pr(reviews=[review("bob", model=" ANTHROPIC/Claude-Sonnet-5-5 ", vendor="anthropic")])
        self.assert_refused("review")

    def test_vendor_must_match_model_prefix(self):
        self.set_pr(reviews=[review("bob", model="openai/gpt-5.5", vendor="google")])
        self.assert_refused("review", "вендор")

    def test_non_participant_approval_ignored(self):
        self.set_pr(reviews=[review("random"), review("claude[bot]")])
        self.assert_refused("review", "не участник")
        why = {x["login"]: x["why"] for x in self.decision["review"]["rejected"]}
        self.assertIn("не участник", why["random"])
        self.assertEqual(why["claude[bot]"], "бот")

    def test_wrong_verdict_and_missing_model(self):
        self.set_pr(reviews=[review("bob", verdict="RETURN_FOR_REVISION")])
        self.assert_refused("review")
        self.set_pr(reviews=[review("bob", body=f"<!-- agent-review: vendor=codex verdict=approve sha={HEAD} -->")])
        self.assert_refused("review")
        self.assertIn("reviewer_model", self.decision["review"]["rejected"][0]["why"])

    def test_quoted_marker_does_not_count(self):
        body = f"> <!-- agent-review sha={HEAD} verdict=RECOMMEND_MERGE reviewer_model=x/y -->"
        self.set_pr(reviews=[review("bob", body=body)])
        self.assert_refused("review")

    def test_verdict_with_space_accepted(self):
        body = (f"<!-- agent-review sha={HEAD} verdict=RECOMMEND MERGE "
                "reviewer_model=openai/gpt-5.5 reviewer_vendor=openai -->")
        self.set_pr(reviews=[review("bob", body=body)])
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_refusal_reason_lists_rejected_reviews(self):
        self.set_pr(reviews=[review("random")])
        self.assert_refused("review", "отклонённые ревью: random")

    def test_later_changes_requested_blocks(self):
        self.set_pr(reviews=[review("bob", at="2026-12-10T09:00:00Z"),
                             review("bob", state="CHANGES_REQUESTED", at="2026-12-10T10:00:00Z")])
        self.assert_refused("review", "CHANGES_REQUESTED")
        self.set_pr(reviews=[review("bob", state="CHANGES_REQUESTED", at="2026-12-10T09:00:00Z"),
                             review("bob", at="2026-12-10T10:00:00Z")])
        self.assertEqual(self.dry().returncode, 0)

    def supersede(self, *logins):
        return "RECOMMEND MERGE\n" + marker().replace(
            " -->", f" supersedes={','.join(logins)} -->")

    def old_cr(self, who="carol", at="2026-12-10T09:00:00Z"):
        return review(who, state="CHANGES_REQUESTED", commit=OTHER, at=at)

    def test_supersedes_closes_old_changes_requested(self):
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[self.old_cr(), review("bob", body=self.supersede("carol"))])
        self.assertEqual(self.dry().returncode, 0, self.decision)
        # login comparison ignores case
        self.set_pr(reviews=[self.old_cr(), review("bob", body=self.supersede("CAROL"))])
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_old_changes_requested_without_supersedes_blocks(self):
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[self.old_cr(), review("bob")])
        self.assert_refused("review", "supersedes=carol")

    def test_changes_requested_after_head_push_blocks(self):
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[self.old_cr(at="2026-12-10T09:45:00Z"),
                             review("bob", body=self.supersede("carol"))])
        self.assert_refused("review", "carol")

    def test_unknown_head_push_time_blocks_old_changes_requested(self):
        self.put("activity", [])
        self.set_pr(reviews=[self.old_cr(), review("bob", body=self.supersede("carol"))])
        self.assert_refused("review", "carol")

    def test_supersedes_does_not_help_on_k3(self):
        self.defaults(files=("tools/merge.py",))
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[self.old_cr(), review("bob", body=self.supersede("carol"))])
        self.assert_refused("review", "carol")

    def test_changes_requested_on_head_blocks_despite_supersedes(self):
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[review("carol", state="CHANGES_REQUESTED", at="2026-12-10T09:00:00Z"),
                             review("bob", body=self.supersede("carol"))])
        self.assert_refused("review", "carol")

    def test_supersedes_in_comment_does_not_add(self):
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[self.old_cr(), review("bob")],
                    comments=[comment("bob", self.supersede("carol"))])
        self.assert_refused("review", "supersedes=carol")

    def test_later_comment_does_not_cancel_supersedes(self):
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[self.old_cr(), review("bob", body=self.supersede("carol"))],
                    comments=[comment("bob", "RECOMMEND MERGE\n" + marker())])
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_push_of_another_head_is_not_head_push(self):
        self.pushed("2026-12-10T09:30:00Z", head=OTHER)
        self.set_pr(reviews=[self.old_cr(), review("bob", body=self.supersede("carol"))])
        self.assert_refused("review", "carol")

    def test_changes_requested_without_sha_blocks_despite_supersedes(self):
        self.pushed("2026-12-10T09:30:00Z")
        cr = self.old_cr()
        cr["commit"] = None
        self.set_pr(reviews=[cr, review("bob", body=self.supersede("carol"))])
        self.assert_refused("review", "carol")

    def test_supersedes_in_commented_review_does_not_add(self):
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[self.old_cr(), review("dave"),
                             review("bob", state="COMMENTED", body=self.supersede("carol"))])
        self.assert_refused("review", "supersedes=carol")

    def test_supersedes_from_pr_author_or_commit_author_does_not_count(self):
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[self.old_cr(), review("alice", body=self.supersede("carol"))])
        self.assert_refused("review", "carol")
        self.set_pr(reviews=[self.old_cr(), review("bob", body=self.supersede("carol"))],
                    commits=commits(authors=("alice", "bob")))
        self.assert_refused("review", "carol")

    def test_supersedes_from_same_model_approval_does_not_count(self):
        self.pushed("2026-12-10T09:30:00Z")
        body = "RECOMMEND MERGE\n" + marker(model=AUTHOR_MODEL, vendor=AUTHOR_VENDOR).replace(
            " -->", " supersedes=carol -->")
        self.set_pr(reviews=[self.old_cr(), review("bob", body=body)])
        self.assert_refused("review", "carol")

    def test_supersedes_several_logins(self):
        self.pushed("2026-12-10T09:30:00Z")
        self.set_pr(reviews=[self.old_cr(), self.old_cr("dave"),
                             review("bob", body=self.supersede("carol", "dave"))])
        self.assertEqual(self.dry().returncode, 0, self.decision)
        self.set_pr(reviews=[self.old_cr(), self.old_cr("dave"),
                             review("bob", body=self.supersede("carol"))])
        self.assert_refused("review", "supersedes=dave")

    def test_return_for_revision_comment_blocks(self):
        ret = "ВЕРНУТЬ\n" + marker(verdict="RETURN_FOR_REVISION")
        self.set_pr(reviews=[review("bob")], comments=[comment("carol", ret)])
        self.assert_refused("review", "RETURN_FOR_REVISION")
        # a return marker in a COMMENTED review blocks too
        self.set_pr(reviews=[review("bob"), review("carol", state="COMMENTED", body=ret)],
                    comments=[])
        self.assert_refused("review", "carol")
        # the same login withdraws it by a later approval
        self.set_pr(reviews=[review("bob", at="2026-12-10T10:00:00Z")],
                    comments=[comment("bob", ret, at="2026-12-10T09:00:00Z")])
        self.assertEqual(self.dry().returncode, 0, self.decision)
        # and a return later than the own approval blocks
        self.set_pr(reviews=[review("bob", at="2026-12-10T10:00:00Z")],
                    comments=[comment("bob", ret, at="2026-12-10T11:00:00Z")])
        self.assert_refused("review", "bob")
        # a return of a stranger does not count, a return on an old head neither
        self.set_pr(reviews=[review("bob")], comments=[comment("random", ret)])
        self.assertEqual(self.dry().returncode, 0)
        old = marker(sha=OTHER, verdict="RETURN_FOR_REVISION")
        self.set_pr(reviews=[review("bob")], comments=[comment("carol", old)])
        self.assertEqual(self.dry().returncode, 0)

    def dismissed(self, who="carol", rid=2, at="2026-12-10T09:00:00Z"):
        """carol's CHANGES_REQUESTED was dismissed; REST gives its numeric id."""
        self.set_pr(reviews=[review(who, state="DISMISSED", at=at), review("bob")])
        self.put("pr-reviews", [[{"id": rid, "user": {"login": who}, "submitted_at": at,
                                  "state": "DISMISSED"}]])

    def event(self, actor, rid):
        return {"event": "review_dismissed", "actor": {"login": actor},
                "dismissed_review": {"review_id": rid, "state": "changes_requested"}}

    def test_dismissed_changes_requested_still_blocks(self):
        self.dismissed()
        self.put("timeline", [[self.event("bob", 2)]])  # dismissed by someone else
        self.assert_refused("review", "carol")
        self.put("timeline", [[]])  # who dismissed is unknown: still active
        self.assert_refused("review", "carol")
        self.put("timeline", [[{"event": "review_dismissed", "actor": {"login": "carol"}}]])
        self.assert_refused("review", "carol")  # event without review_id: cannot be matched
        self.put("timeline", [[self.event("carol", 2)]])
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_dismissal_is_bound_to_the_review_id(self):
        """CR3 probe C: carol dismissed another review of hers; this one was dismissed by alice."""
        self.dismissed()
        self.put("timeline", [[self.event("carol", 1), self.event("alice", 2)]])
        self.assert_refused("review", "carol")
        self.put("timeline", [[self.event("carol", 1)]])
        self.assert_refused("review", "carol")
        self.put("timeline", [[self.event("carol", 2)]])
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_dismissal_without_rest_ids_does_not_count(self):
        self.dismissed()
        self.put("timeline", [[self.event("carol", 2)]])
        (self.fake / "pr-reviews.json").unlink()
        self.assert_refused("review", "carol")

    def test_k3_needs_one_approval(self):
        self.defaults(files=("AGENTS.md",))
        self.set_pr(reviews=[])
        self.assert_refused("review", "K3: нужно одобрений 1, есть 0")
        self.set_pr(reviews=[review("bob")])
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_k3_one_login_twice_is_one_approval(self):
        self.defaults(files=("AGENTS.md",))
        self.set_pr(reviews=[review("bob", at="2026-12-10T09:00:00Z"),
                             review("bob", model="google/g", vendor="google",
                                    at="2026-12-10T10:00:00Z"),
                             review("BOB", model="google/h", vendor="google",
                                    at="2026-12-10T10:30:00Z")])
        self.assertEqual(self.dry().returncode, 0, self.decision)
        self.assertEqual(len(self.decision["review"]["approvals"]), 1)

    def test_k3_same_vendor_ok_unless_policy_requires_other_vendor(self):
        self.defaults(files=("AGENTS.md",))
        self.set_pr(reviews=[review("bob", vendor="anthropic", model="anthropic/claude-opus-5-5")])
        self.assertEqual(self.dry().returncode, 0, self.decision)
        path = self.clone / "tools/merge_policy.json"
        policy = json.loads(path.read_text())
        policy["k3"]["require_other_vendor"] = True
        path.write_text(json.dumps(policy))
        self.assert_refused("review", "нужно одобрение модели другого вендора")

    def test_k3_same_model_as_author_refused(self):
        self.defaults(files=("AGENTS.md",))
        self.set_pr(reviews=[review("bob", vendor="anthropic", model="claude-sonnet-5-5")])
        self.assert_refused("review")

    def test_k3_push_age_does_not_matter(self):
        self.defaults(files=("AGENTS.md",))
        self.set_pr(reviews=[])
        for when in ("2026-12-10T11:00:00Z", "2026-12-01T08:00:00Z"):
            self.pushed(when)
            self.assert_refused("review", "K3: нужно одобрений 1, есть 0")
        self.set_pr(reviews=[review("bob")])
        self.assertEqual(self.dry().returncode, 0, self.decision)
        self.put("activity", [])  # no push record: one approval is still enough
        self.assertEqual(self.dry().returncode, 0, self.decision)


class HumanGateTest(MergeCase):
    def labeled(self, actor, at="2026-12-10T10:00:00Z", event="labeled"):
        return [[{"event": event, "label": {"name": "accepted"}, "actor": {"login": actor},
                  "created_at": at}]]

    def test_k4_without_accepted(self):
        self.set_pr(labels=[{"name": "human-gate"}])
        self.assert_refused("human-gate")

    def test_k4_accepted_by_non_human(self):
        self.set_pr(labels=[{"name": "human-gate"}, {"name": "accepted"}])
        self.put("timeline", self.labeled("some-agent"))
        self.assert_refused("human-gate")

    def test_k4_accepted_by_human(self):
        self.set_pr(labels=[{"name": "human-gate"}, {"name": "accepted"}])
        self.put("timeline", self.labeled("human-one"))
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_accepted_before_last_push_refused(self):
        self.set_pr(labels=[{"name": "human-gate"}, {"name": "accepted"}])
        self.put("timeline", self.labeled("human-one", at="2026-12-10T07:00:00Z"))
        self.assert_refused("human-gate", "ПОСЛЕ")
        self.put("timeline", self.labeled("human-one", at="2026-12-10T10:00:00Z"))
        self.pushed("2026-12-10T11:00:00Z")
        self.assert_refused("human-gate")

    def test_k4_accepted_before_server_push_refused(self):
        """CR3 probe A2: a new head claims an old commit date; the server push time wins."""
        self.set_pr(labels=[{"name": "human-gate"}, {"name": "accepted"}],
                    commits=commits(when="2026-12-10T09:00:00Z"))
        self.put("timeline", self.labeled("human-one", at="2026-12-10T10:00:00Z"))
        self.pushed("2026-12-10T11:00:00Z")
        self.assert_refused("human-gate", "ПОСЛЕ")

    def test_k4_without_push_record_accepted_is_stale(self):
        self.set_pr(labels=[{"name": "human-gate"}, {"name": "accepted"}])
        self.put("timeline", self.labeled("human-one", at="2026-12-10T10:00:00Z"))
        self.put("activity", [])
        self.assert_refused("human-gate", "неизвестен")

    def test_removed_human_gate_label_stays_k4(self):
        """CR3 probe G: the label was put on the PR and removed by the author's agent."""
        self.set_pr(labels=[{"name": "type:task"}])
        self.put("timeline", [[{"event": "labeled", "label": {"name": "human-gate"},
                                "actor": {"login": "human-one"}, "created_at": "2026-12-10T08:30:00Z"},
                               {"event": "unlabeled", "label": {"name": "human-gate"},
                                "actor": {"login": "alice"}, "created_at": "2026-12-10T09:00:00Z"}]])
        self.assert_refused("human-gate")
        self.assertEqual(self.decision["class"], "K4")

    def test_removed_human_gate_label_on_issue_stays_k4(self):
        self.put("issue-timeline-7", [[{"event": "labeled", "label": {"name": "human-gate"}}]])
        self.assert_refused("human-gate")  # issue 7 comes from the swarm:pr marker, no Closes
        self.assertEqual(self.decision["class"], "K4")
        self.put("issue-timeline-7", [[]])
        self.set_pr(body=swarm_marker(issue=9) + "\n\nCloses #8")
        self.put("issue-8", {"labels": []})
        self.put("issue-timeline-8", [[{"event": "labeled", "label": {"name": "human-gate"}}]])
        self.put("issue-9", {"labels": [{"name": "human-gate"}]})
        self.put("issue-timeline-9", [[]])
        self.assert_refused("human-gate")
        self.assertEqual(self.decision["class"], "K4")

    def test_unlabeled_accepted_is_not_accepted(self):
        self.set_pr(labels=[{"name": "human-gate"}, {"name": "accepted"}])
        self.put("timeline", [self.labeled("human-one")[0] + self.labeled(
            "human-one", at="2026-12-10T10:30:00Z", event="unlabeled")[0]])
        self.assert_refused("human-gate")

    def test_accepted_is_not_needed_for_k1(self):
        self.assertEqual(self.dry().returncode, 0)

    def test_shared_gate_table(self):
        """Общая таблица K4/K3/время push (`tests/approval_cases.py`): класс и проваленные проверки те же, что у очереди."""
        for case in approval_cases.GATE_CASES:
            with self.subTest(case["name"]):
                self.defaults(files=case["files"])
                reviews = [approval_cases.to_gh(approval_cases.build(x, HEAD)) for x in case["reviews"]]
                self.set_pr(labels=[{"name": n} for n in ["type:task", *case["labels"]]], reviews=reviews,
                            commits=commits(authors=case["authors"]))
                self.put("timeline", [case["events"]])
                if case["issue_gate"]:
                    self.put("issue-timeline-7", [[{"event": "labeled", "label": {"name": "human-gate"}}]])
                if case["push"]:
                    self.pushed(case["push"])
                else:
                    self.put("activity", [])
                self.dry()
                self.assertEqual(self.decision["class"], case["class"], self.decision)
                self.assertEqual(set(self.failing()) & approval_cases.GATE_CHECKS, case["fail"], self.decision)

    def test_k4_by_path_without_label(self):
        path = self.clone / "tools/merge_policy.json"
        policy = json.loads(path.read_text())
        policy["k4_paths"] = ["style/**"]
        path.write_text(json.dumps(policy))
        self.defaults(files=("Style/palette.json",))
        self.assert_refused("human-gate")
        self.assertEqual(self.decision["class"], "K4")

    def test_k4_inherited_from_issue_label(self):
        self.set_pr(body=swarm_marker() + "\n\nCloses cl4uneck/pig-game-development#7")
        self.put("issue-7", {"labels": [{"name": "human-gate"}]})
        self.assert_refused("human-gate")
        self.assertEqual(self.decision["class"], "K4")
        self.set_pr(body=swarm_marker() + "\n\nCloses #7")
        self.assert_refused("human-gate")
        self.put("issue-7", {"labels": [{"name": "type:task"}]})
        self.dry()
        self.assertEqual(self.decision["class"], "K1")


class SessionAndMainTest(MergeCase):
    def test_same_session_refused(self):
        self.assert_refused("session", "совпадает", session="S-author")

    def test_session_is_required(self):
        out = self.merge("--dry-run", "--allow-unmerged-script", session=None)
        self.assertEqual(out.returncode, 2)
        self.assertIn("--session", json.loads(out.stdout)["error"])
        self.assertEqual(self.merge(session=None).returncode, 2)
        self.assertEqual(self.merge(session="  ").returncode, 2)

    def test_session_from_environment(self):
        self.env["PIG_SESSION_ID"] = "S-author"
        out = self.dry(session=None)
        self.assertEqual(out.returncode, 1)
        self.assertIn("session", self.failing())

    def test_marker_without_session_or_models_refused(self):
        for field in ("session", "author_model", "author_vendor"):
            with self.subTest(field=field):
                self.set_pr(body=swarm_marker(**{field: " "}))
                self.assert_refused("swarm:pr", field)

    def test_marker_at_the_end_of_the_body(self):
        """The PR template and the skill put the marker last, a signature follows it."""
        sign = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"
        data = {"task_id": "A1", "issue": 7, "session": "S-author", "author_model": AUTHOR_MODEL,
                "author_vendor": AUTHOR_VENDOR}
        self.set_pr(body="## Что сделано\n\nтекст\n\n<!-- swarm:pr " + json.dumps(data) + " -->\n\n" + sign)
        self.assertEqual(self.dry().returncode, 0, self.decision)
        self.assert_refused("session", "совпадает", session="S-author")

    def test_marker_in_quote_or_code_or_inline_is_refused(self):
        mk = swarm_marker().split("\n", 1)[1]
        for body in ("> " + mk, "```\n" + mk + "\n```", "текст " + mk):
            with self.subTest(body=body):
                self.set_pr(body=body)
                self.assert_refused("swarm:pr", "нет маркера")

    def test_marker_vendor_must_match_model_prefix(self):
        self.set_pr(body=swarm_marker(author_vendor="openai"))
        self.assert_refused("swarm:pr", "префикса")

    def test_red_main_needs_fix_main(self):
        self.put("main-checks", {"check_runs": [{"name": "ci", "status": "completed",
                                                  "conclusion": "failure"}]})
        self.assert_refused("main-green", "fix-main")
        self.set_pr(labels=[{"name": "fix-main"}])
        self.assertEqual(self.dry().returncode, 0)

    def test_failed_and_pending_head_checks(self):
        self.put("head-checks", [{"check_runs": [{"name": "ci", "status": "completed",
                                                   "conclusion": "failure"}]}])
        self.assert_refused("checks", "не прошли")
        self.put("head-checks", [{"check_runs": [{"name": "ci", "status": "in_progress"}]}])
        self.assert_refused("checks", "ещё идут")

    def test_commit_statuses_count(self):
        self.put("head-status", {"statuses": [{"context": "legacy-ci", "state": "failure"}]})
        self.assert_refused("checks", "legacy-ci")
        self.put("head-status", {"statuses": [{"context": "legacy-ci", "state": "pending"}]})
        self.assert_refused("checks", "ещё идут")

    def test_required_checks(self):
        path = self.clone / "tools/merge_policy.json"
        policy = json.loads(path.read_text())
        policy["required_checks"] = ["build"]
        path.write_text(json.dumps(policy))
        self.assert_refused("checks", "нет обязательных проверок: build")
        self.put("head-status", {"statuses": [{"context": "build", "state": "success"}]})
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_conflicts_and_state(self):
        self.set_pr(mergeable="CONFLICTING")
        self.assert_refused("conflicts")
        self.set_pr(baseRefName="release", isDraft=True)
        self.assert_refused("state")

    def test_missing_swarm_marker(self):
        self.set_pr(body="no marker")
        self.assert_refused("swarm:pr")

    def test_head_changed(self):
        self.put("pr-head", {"headRefOid": OTHER})
        self.assert_refused("head-stable")

    def test_pr_head_ref_must_match(self):
        self.set_pr(headRefOid=OTHER)
        self.assert_refused("pr-fetch")

    def test_unlinked_commit_author(self):
        self.set_pr(commits=commits(authors=("alice", "")))
        out = self.dry()
        self.assertEqual(out.returncode, 0, self.decision)
        self.assertIn("warnings", self.decision["review"])
        self.defaults(files=("AGENTS.md",))
        self.set_pr(commits=commits(authors=("alice", "")),
                    reviews=[review("bob"), review("carol", model="google/g", vendor="google")])
        self.assert_refused("commit-authors")


class GatesTest(MergeCase):
    def set_gates(self, gates):
        policy_path = self.clone / "tools/merge_policy.json"
        policy = json.loads(policy_path.read_text())
        policy["repos"][DEV]["local_gates"] = gates
        policy_path.write_text(json.dumps(policy))

    def test_gates_run_when_no_check_runs(self):
        self.put("head-checks", [{"check_runs": []}])
        self.set_gates([["python3", "-c", "pass"]])
        self.assertEqual(self.dry().returncode, 0, self.decision)
        self.set_gates([["python3", "-c", "import sys; sys.exit(3)"]])
        self.assert_refused("local-gates", "-> 3")

    def test_parallel_gate_uses_main_runner_on_exact_pr_sha(self):
        merge = load_merge_module()
        runner_path = self.clone / merge.PARALLEL_RUNNER
        self.advance_main({merge.PARALLEL_RUNNER: (
            "import subprocess\n"
            "import sys\n"
            "print(subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip())\n"
            "print('trusted runner')\n"
            "assert sys.flags.isolated\n"
            "sys.exit(17)\n"
        )})
        runner_path.write_text("raise SystemExit(0)\n", encoding="utf-8")
        self.git("add", merge.PARALLEL_RUNNER)
        head = self.git("commit-tree", self.git("write-tree"), "-p", "HEAD", "-m", "pr runner")
        gate = ["python3", "-B", merge.PARALLEL_RUNNER, "--tests-dir", "tests"]
        with patch.object(merge, "REPO_ROOT", self.clone):
            ok, reason = merge.run_gates([gate], head)
        self.assertFalse(ok)
        self.assertIn("-> 17", reason)
        self.assertIn("trusted runner", reason)
        self.assertIn(head, reason)

    def test_parallel_gate_refuses_missing_main_runner(self):
        merge = load_merge_module()
        gate = ["python3", "-B", merge.PARALLEL_RUNNER, "--tests-dir", "tests"]
        with patch.object(merge, "REPO_ROOT", self.clone):
            ok, reason = merge.run_gates([gate], HEAD)
        self.assertFalse(ok)
        self.assertIn("origin/main", reason)

    def test_gates_run_even_with_green_check_runs(self):
        """CR3 probe B: a green check run or status does not cancel a failing local gate."""
        self.set_gates([["python3", "-c", "import sys; sys.exit(3)"]])
        self.assert_refused("local-gates", "-> 3")
        self.put("head-checks", [{"check_runs": []}])
        self.put("head-status", {"statuses": [{"context": "x", "state": "success"}]})
        self.assert_refused("local-gates", "-> 3")

    def test_red_check_run_still_blocks_with_passing_gates(self):
        self.set_gates([["python3", "-c", "pass"]])
        self.put("head-checks", [{"check_runs": [{"name": "ci", "status": "completed",
                                                   "conclusion": "failure"}]}])
        self.assert_refused("checks", "ci=failure")

    def test_required_checks_replace_local_gates(self):
        self.set_gates([["python3", "-c", "import sys; sys.exit(3)"]])
        policy_path = self.clone / "tools/merge_policy.json"
        policy = json.loads(policy_path.read_text())
        policy["required_checks"] = ["ci"]
        policy_path.write_text(json.dumps(policy))
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_review_changed_during_gates_is_refused(self):
        """CR3 probe D: CHANGES_REQUESTED arrives while the gates run; the second read sees it."""
        later = base_pr(reviews=[review("bob"), review("carol", state="CHANGES_REQUESTED",
                                                        at="2026-12-10T11:30:00Z")])
        code = (f"import pathlib; p=pathlib.Path({str(self.fake)!r});"
                f"(p/'pr-view.2.json').write_text({json.dumps(later)!r})")
        self.set_gates([["python3", "-c", code]])
        self.commit_all("gates")
        run(["git", "push", "-q", "origin", "main"], self.clone, self.env)
        self.new_head()
        self.defaults()
        self.put("head-checks", [{"check_runs": []}])
        out = self.merge()
        keys = [c["key"] for c in self.calls()]
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("carol", out.stderr)
        self.assertEqual(keys.count("pr-view"), 2)
        self.assertEqual(keys.count("merge"), 0)

    def test_comment_marker_during_gates_is_refused(self):
        later = base_pr(comments=[comment("bob", marker(verdict="RETURN_FOR_REVISION"))])
        (self.fake / "pr-view.2.json").write_text(json.dumps(later))
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(self.calls("merge"), [])

    def test_gates_get_a_clean_environment(self):
        self.put("head-checks", [{"check_runs": []}])
        self.env.update(GH_TOKEN="secret", GITHUB_TOKEN="secret")
        self.set_gates([["python3", "-c",
                         "import os,sys; sys.exit(4 if os.environ.get('GH_TOKEN') or "
                         "os.environ.get('GITHUB_TOKEN') or not os.environ.get('GH_CONFIG_DIR') "
                         "else 0)"]])
        self.assertEqual(self.dry().returncode, 0, self.decision)


class ContractAndLockTest(MergeCase):
    def setUp(self):
        super().setUp()
        self.set_pr(labels=[{"name": "contract-change"}])

    def held(self, minutes_ago):
        from datetime import datetime, timedelta, timezone
        at = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc) - timedelta(minutes=minutes_ago)
        meta = {"at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "session": "S-other", "machine": "m",
                "pr": "x#1"}
        self.put_error("lock-create", "gh api ... -> 1: HTTP 422: Reference already exists")
        (self.fake / "lock-ref.1.json").write_text(json.dumps({"object": {"sha": "9" * 40}}))
        self.put("lock-held", {"message": "swarm merge lock\n\n" + json.dumps(meta),
                               "committer": {"date": at.strftime("%Y-%m-%dT%H:%M:%SZ")}})

    def test_k2_requires_fresh_head(self):
        self.advance_main({"x.txt": "1"})  # main moved past the PR head
        self.assert_refused("contract-fresh")

    def test_contract_path_merged_without_label_requires_rebase(self):
        self.set_pr()
        self.advance_main({"tools/contracts.json": json.dumps({"paths": ["sim/**"]}),
                           "sim/core.py": "x = 1\n"})
        self.assert_refused("contract-after-base", "sim/core.py")
        # a main change outside the contract paths does not matter
        self.new_head(parent=self.git("rev-parse", "origin/main~1"))
        self.defaults()
        self.advance_main({"docs/x.md": "1"})
        self.set_pr()
        out = self.dry()
        self.assertIn("contract-after-base", self.failing())  # sim/core.py still after the base
        self.new_head()
        self.defaults()
        self.assertEqual(self.dry().returncode, 0, self.decision)
        self.assertEqual(out.returncode, 1)

    def test_lock_taken_and_released(self):
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        keys = [c["key"] for c in self.calls()]
        self.assertLess(keys.index("lock-create"), keys.index("merge"))
        self.assertEqual(keys.count("lock-delete"), 1)
        create = self.calls("lock-create")[0]["args"]
        self.assertIn("ref=refs/heads/claim/merge-lock", create)
        self.assertIn(f"sha={LOCK}", create)
        commit = " ".join(self.calls("lock-commit")[0]["args"])
        for field in ('"at"', '"session": "S-merge"', '"machine"', '"pr": "cl4uneck/pig-game-development#12"'):
            self.assertIn(field, commit)

    def test_lock_busy_returns_3(self):
        self.put_error("lock-create", "gh api ... -> 1: HTTP 422: Reference already exists")
        out = self.merge()
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertEqual(self.calls("merge"), [])
        self.assertEqual(self.calls("lock-delete"), [])  # not ours: do not delete

    def test_fresh_lock_returns_3(self):
        self.held(minutes_ago=5)
        out = self.merge()
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertEqual(self.calls("lock-update"), [])
        self.assertEqual(self.calls("merge"), [])
        self.assertEqual(self.calls("lock-delete"), [])

    def test_stale_lock_is_taken_over(self):
        self.held(minutes_ago=120)
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        update = self.calls("lock-update")[0]["args"]
        self.assertEqual(update[:3], ["api", "-X", "PATCH"])
        self.assertIn("force=false", update)
        self.assertIn(f"sha={LOCK}", update)
        # the new lock commit continues the old one: that is the compare-and-swap
        self.assertIn("parents[]=" + "9" * 40, self.calls("lock-commit")[1]["args"])
        self.assertEqual(len(self.calls("lock-delete")), 1)

    def test_lock_taken_over_by_another_is_not_deleted_and_not_merged(self):
        """CR3 probe E: before the PUT the lock must still be ours: exit 3, no merge."""
        self.put("lock-ref", {"object": {"sha": "8" * 40}})
        out = self.merge()
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertEqual(self.calls("merge"), [])
        self.assertEqual(self.calls("lock-delete"), [])

    def test_unreadable_lock_before_merge_is_busy(self):
        self.put_error("lock-ref", "HTTP 500")
        out = self.merge()
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertEqual(self.calls("merge"), [])
        self.assertEqual(self.calls("lock-delete"), [])

    def test_lock_age_comes_from_server_commit_date_not_from_message(self):
        """CR3 probe F: the holder's `at` is 2 h old (slow clock), the server date is fresh."""
        self.held(minutes_ago=5)
        meta = {"at": "2026-12-10T09:00:00Z", "session": "S-other"}
        self.put("lock-held", {"message": "swarm merge lock\n\n" + json.dumps(meta),
                               "committer": {"date": "2026-12-10T11:55:00Z"}})
        out = self.merge()
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertEqual(self.calls("lock-update"), [])
        # and the other way round: a fresh `at` does not keep an old lock alive
        self.put("lock-held", {"message": "swarm merge lock\n\n" + json.dumps(
            {"at": "2026-12-10T11:59:00Z"}), "committer": {"date": "2026-12-10T09:00:00Z"}})
        self.assertEqual(self.merge().returncode, 0)
        self.assertEqual(len(self.calls("lock-update")), 1)

    def test_lock_is_created_without_explicit_dates(self):
        self.merge()
        args = " ".join(self.calls("lock-commit")[0]["args"])
        self.assertNotIn("date", args.lower().replace("update", ""))

    def test_unreadable_lock_is_not_deleted(self):
        (self.fake / "lock-ref.2.error").write_text("HTTP 500")  # 1st read verifies, 2nd releases
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("lock-delete"), [])
        self.assertIn("не читается", out.stderr)

    def test_lock_released_when_merge_fails(self):
        self.put_error("merge", "gh api merge -> 1: HTTP 409")
        out = self.merge()
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertEqual(len(self.calls("lock-delete")), 1)

    def test_dry_run_takes_no_lock(self):
        self.dry()
        self.assertEqual(self.calls("lock-create"), [])

    def test_second_pass_requires_the_same_head(self):
        self.put("pr-view.2", base_pr(headRefOid=OTHER, labels=[{"name": "contract-change"}]))
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("head-expected", out.stderr)
        self.assertEqual(self.calls("merge"), [])
        self.assertEqual(len(self.calls("lock-delete")), 1)

    def test_label_is_added_to_k2_by_path(self):
        self.advance_main({"tools/contracts.json": json.dumps({"paths": ["sim/**"]})})
        self.new_head()
        self.defaults(files=("sim/core.py",))
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("contract-change", self.calls("label-add")[0]["args"])
        marker = self.calls("merge-comment")[0]["args"][-1]
        self.assertIn('"class": "K2"', marker)

    def test_label_not_added_when_present(self):
        self.assertEqual(self.merge().returncode, 0)
        self.assertEqual(self.calls("label-add"), [])


class MergeActionTest(MergeCase):
    def test_success_squash_with_head_sha_comment_and_branch_delete(self):
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        merge = self.calls("merge")[0]["args"]
        self.assertEqual(merge[:4], ["api", "-X", "PUT", f"repos/{DEV}/pulls/12/merge"])
        self.assertIn("merge_method=squash", merge)
        self.assertIn(f"sha={HEAD}", merge)
        body = self.calls("merge-comment")[0]["args"][-1]
        mark = json.loads(body.split("<!-- swarm:merge ")[1].split(" -->")[0])
        self.assertEqual((mark["pr"], mark["sha"], mark["class"], mark["session"],
                          mark["reviewers"], mark["merged_by"]),
                         (12, "e" * 40, "K1", "S-merge", ["bob"], "alice"))
        self.assertEqual(self.calls("branch-delete")[0]["args"][-1],
                         f"repos/{DEV}/git/refs/heads/task/12-x")

    def test_garbled_merge_answer_but_pr_merged_writes_marker(self):
        (self.fake / "merge.json").write_text("<html>502</html>")
        self.put("pr-after", {"state": "MERGED", "mergeCommit": {"oid": "f" * 40}})
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        body = self.calls("merge-comment")[0]["args"][-1]
        self.assertIn("f" * 40, body)

    def test_garbled_merge_answer_pr_not_merged_is_error(self):
        (self.fake / "merge.json").write_text("<html>502</html>")
        self.put("pr-after", {"state": "OPEN", "mergeCommit": None})
        out = self.merge()
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertEqual(self.calls("merge-comment"), [])

    def test_repo_flag_merges_in_base_repo(self):
        out = self.merge("--repo", BASE)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(BASE, self.calls("merge")[0]["args"][3])
        self.assertIn(BASE, self.calls("pr-view")[0]["args"])

    def test_unknown_repo_refused(self):
        out = self.merge("--repo", "x/y")
        self.assertEqual(out.returncode, 1)

    def test_refused_does_not_merge(self):
        out = self.merge(session="S-author")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.calls("merge"), [])
        self.assertIn("session", out.stderr)

    def test_session_log_event_and_queue_unblock(self):
        stub = ("import sys, pathlib\n"
                "pathlib.Path(__file__).with_name('q.out').write_text(' '.join(sys.argv[1:]))\n")
        self.advance_main({"tools/swarm_queue.py": stub})
        self.new_head()
        self.defaults()
        self.set_pr(body=swarm_marker() + "\nCloses #7")
        self.put("issue-7", {"labels": []})
        log = self.session_log()
        out = self.merge("--session-log", str(log))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual((self.clone / "tools/q.out").read_text(), "unblock --apply")
        event = self.merge_event(log)
        self.assertEqual((event["repo"], event["pr"], event["issue"], event["task_id"],
                          event["actor"]), (DEV, 12, 7, "A1", "alice"))
        self.assertEqual(event["details"], {"class": "K1", "sha": HEAD})
        self.assertIn("machine", event)
        self.assertNotIn("event", event)

    def session_log(self):
        """A real session log (schema 2) created by tools/log_session.py in a temp root."""
        root = self.tmp / "logroot"
        out = subprocess.run(
            [sys.executable, str(REPO / "tools/log_session.py"), "--root", str(root), "init",
             "--contributor", "alice", "--milestone", "swarm", "--branch", "x",
             "--orchestrator-model", "m"], capture_output=True, text=True, env=self.env, check=True)
        return Path(json.loads(out.stdout)["path"])

    def merge_event(self, log):
        events = json.loads(log.read_text())["swarm_events"]
        self.assertEqual([e["type"] for e in events], ["merge"])
        return events[0]

    def test_session_log_from_environment_and_no_queue_script(self):
        log = self.session_log()
        self.env["PIG_SESSION_LOG"] = str(log)
        self.assertEqual(self.merge().returncode, 0)
        self.assertEqual(self.merge_event(log)["pr"], 12)

    def test_merge_event_passes_log_validation_and_stats_count_it(self):
        sys.path.insert(0, str(REPO / "tools"))
        import log_session
        import swarm_stats
        self.set_pr(body=swarm_marker() + "\nCloses #7")
        self.put("issue-7", {"labels": []})
        log = self.session_log()
        self.assertEqual(self.merge("--session-log", str(log)).returncode, 0)
        data = json.loads(log.read_text())
        self.assertEqual(data["schema_version"], 2)
        log_session.validate_event(data["swarm_events"][0])
        result = swarm_stats.build(log.parent)
        self.assertEqual(result["swarm"]["tasks_merged"], 1)

    def test_missing_swarm_lib_refuses(self):
        """The marker parser lives in swarm_lib: without it the PR marker is unreadable."""
        (self.clone / "tools/swarm_lib.py").unlink()
        self.commit_all("no swarm_lib")
        run(["git", "push", "-q", "origin", "main"], self.clone, self.env)
        self.new_head()
        self.defaults()
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("swarm_lib", out.stderr)
        self.assertEqual(self.calls("merge"), [])


class IntegrityTest(MergeCase):
    def test_clean_checkout_merges(self):
        self.assertEqual(self.merge().returncode, 0)

    def test_modified_script_is_refused(self):
        with (self.clone / "tools/merge.py").open("a") as fh:
            fh.write("\n# local edit\n")
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("не чистое", out.stderr)
        self.assertEqual(self.calls("merge"), [])

    def test_modified_policy_is_refused(self):
        with (self.clone / "tools/merge_policy.json").open("a") as fh:
            fh.write("\n")
        self.assertEqual(self.merge().returncode, 1)

    def test_modified_lib_is_refused(self):
        with (self.clone / "tools/lib/github.py").open("a") as fh:
            fh.write("\n# local edit\n")
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertEqual(self.calls("merge"), [])
        self.merge("--dry-run")
        out = self.merge("--dry-run")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(json.loads(out.stdout)["checks"][0]["name"], "integrity")

    def test_dirty_untracked_lib_file_refused(self):
        (self.clone / "tools/lib/evil.py").write_text("x = 1\n")
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("evil.py", out.stderr)

    def test_ignored_file_in_tools_is_refused(self):
        """CR3 P2-5: __pycache__ and other ignored files in tools/ are code the script may load."""
        (self.clone / "tools/__pycache__").mkdir()
        (self.clone / "tools/__pycache__/github.cpython-313.pyc").write_bytes(b"x")
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("__pycache__", out.stderr)
        self.assertIn("git clean", out.stderr)
        self.assertEqual(self.calls("merge"), [])

    def test_ignored_file_outside_tools_is_fine(self):
        (self.clone / "docs/__pycache__").mkdir()
        (self.clone / "docs/__pycache__/x.pyc").write_bytes(b"x")
        self.assertEqual(self.merge().returncode, 0)

    def test_wrapper_runs_isolated_and_imports_siblings(self):
        out = subprocess.run([sys.executable, "-I", "-B", str(self.clone / "tools/merge.py"), "--help"],
                             cwd=self.tmp, env=self.env, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        for wrapper, flags in (("merge", "-I -B"), ("merge.cmd", "-I -B")):
            self.assertIn(flags, (REPO / "tools" / wrapper).read_text())

    def test_head_must_equal_origin_main(self):
        (self.clone / "x.txt").write_text("1")
        self.commit_all("local only")
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не равен origin/main", out.stderr)

    def test_branch_must_be_default(self):
        run(["git", "checkout", "-q", "-b", "other"], self.clone, self.env)
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("текущая ветка other", out.stderr)

    def test_allow_unmerged_flag_only_with_dry_run(self):
        with (self.clone / "tools/merge.py").open("a") as fh:
            fh.write("\n# local edit\n")
        self.assertEqual(self.dry().returncode, 0, self.decision)
        out = self.merge("--allow-unmerged-script")
        self.assertEqual(out.returncode, 2)
        self.assertEqual(self.calls("merge"), [])

    def test_bootstrap_refused_when_script_is_on_origin_main(self):
        out = self.merge("--bootstrap")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("пока на origin/main нет tools/merge.py", out.stderr)
        self.assertEqual(self.calls("merge"), [])


class BootstrapTest(MergeCase):
    BOOTSTRAP = True

    def setUp(self):
        super().setUp()
        self.defaults(files=("tools/merge.py", "tools/lib/github.py", "tools/merge_policy.json"))
        self.set_pr(reviews=[review("bob"), review("carol", model="google/gemini", vendor="google")])

    def test_bootstrap_allowed_without_script_on_origin(self):
        out = self.merge("--bootstrap")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.calls("merge")), 1)

    def test_normal_mode_refused_without_main(self):
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(self.calls("merge"), [])

    def test_bootstrap_dirty_tree_refused(self):
        (self.clone / "tools/extra.py").write_text("x")
        out = self.merge("--bootstrap")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не чистое", out.stderr)

    def test_bootstrap_head_must_be_pr_head(self):
        (self.clone / "tools/extra.py").write_text("x")
        self.commit_all("another commit")
        out = self.merge("--bootstrap")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("bootstrap", out.stderr)

    def test_bootstrap_allows_mixed_guard_and_swarm_files_as_k3(self):
        files = ("tools/merge.py", "tools/swarm_queue.py", "tools/swarm_lib.py")
        self.put("pr-files", [[{"filename": f} for f in files]])
        out = self.dry("--bootstrap")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.decision["class"], "K3")
        self.assertEqual(len(self.decision["review"]["approvals"]), 2)

    def test_bootstrap_real_first_pr_merges(self):
        """CR3 probe H (reversed): the planned first merge mixes guard files and swarm files."""
        self.put("pr-files", [[{"filename": f} for f in (
            "tools/merge.py", "tools/lib/github.py", "tools/merge_policy.json",
            "tools/swarm_claim.py", ".agents/skills/continue-work/SKILL.md")]])
        self.set_pr(changedFiles=5, reviews=[
            review("bob"), review("carol", model="google/gemini", vendor="google")])
        out = self.merge("--bootstrap")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.calls("merge")), 1)

    def test_bootstrap_mixed_without_approval_refused_as_k3(self):
        self.put("pr-files", [[{"filename": f} for f in ("tools/merge.py", "tools/swarm_queue.py")]])
        self.set_pr(reviews=[])
        out = self.merge("--bootstrap")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("K3", out.stderr)

    def test_bootstrap_keeps_review_rules(self):
        # одобрение моделью автора (claude-sonnet-5-5) не засчитывается и в bootstrap
        self.set_pr(reviews=[review("bob", vendor="anthropic", model="claude-sonnet-5-5")])
        out = self.merge("--bootstrap")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("review", out.stderr)
        self.assertIn("модель ревьюера совпадает с автором", out.stderr)

    def test_bootstrap_humans_come_from_pr_head(self):
        self.set_pr(reviews=[review("random", model="google/g", vendor="google")])
        out = self.merge("--bootstrap")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не участник", out.stderr)


class CliTest(MergeCase):
    def test_help(self):
        out = subprocess.run([sys.executable, str(REPO / "tools/merge.py"), "--help"],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        for flag in ("--session", "--session-log", "--bootstrap"):
            self.assertIn(flag, out.stdout)

    def test_missing_pr_gives_json_not_traceback(self):
        (self.fake / "pr-view.json").unlink()
        out = self.dry()
        self.assertEqual(out.returncode, 2)
        self.assertFalse(self.decision["ok"])
        self.assertIn("ошибка gh", self.decision["error"])
        self.assertNotIn("Traceback", out.stderr)

    def test_bad_pr_number(self):
        out = subprocess.run([sys.executable, str(REPO / "tools/merge.py"), "x"],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 2)


if __name__ == "__main__":
    unittest.main()
