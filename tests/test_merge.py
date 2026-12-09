"""Tests for tools/merge (merge policy of the swarm, classes K0-K4).

No network: every gh call is answered from canned JSON through GH_FAKE_DIR
(tools/lib/github.py). The script runs from a temporary clone whose origin/main
holds the same script, policy and humans.txt, so the integrity check is real.

Run: python3 -m unittest discover -s tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HEAD = "a" * 40
OTHER = "b" * 40
NOW = "2026-12-10T12:00:00Z"
OPENED = "2026-12-10T08:00:00Z"
AUTHOR_MODEL, AUTHOR_VENDOR = "anthropic/claude-sonnet-5-5", "anthropic"


def git_env(tmp):
    env = dict(os.environ)
    cfg = Path(tmp) / "gitconfig"
    cfg.touch()
    env.update({"GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                "GIT_TERMINAL_PROMPT": "0"})
    for key in ("PIG_SESSION_ID", "PIG_ALLOW_MAIN_PUSH"):
        env.pop(key, None)
    return env


def review(login, model="openai/gpt-5.5", vendor="openai", sha=HEAD, state="APPROVED",
           at="2026-12-10T10:00:00Z", commit=HEAD, verdict="RECOMMEND_MERGE", body=None):
    if body is None:
        body = (f"RECOMMEND MERGE\n<!-- agent-review sha={sha} verdict={verdict} "
                f"reviewer_model={model} reviewer_vendor={vendor} -->")
    return {"author": {"login": login}, "state": state, "submittedAt": at, "body": body,
            "commit": {"oid": commit}}


def base_pr(**changes):
    marker = {"task_id": "A1", "issue": 7, "session": "S-author", "author_model": AUTHOR_MODEL,
              "author_vendor": AUTHOR_VENDOR}
    pr = {
        "number": 12, "url": "https://github.com/o/r/pull/12", "state": "OPEN", "isDraft": False,
        "baseRefName": "main", "headRefName": "task/12-x", "headRefOid": HEAD,
        "labels": [{"name": "type:task"}], "createdAt": OPENED, "mergeable": "MERGEABLE",
        "isCrossRepository": False, "author": {"login": "alice"}, "comments": [],
        "body": f"## Что сделано\n<!-- swarm:pr {json.dumps(marker)} -->",
        "commits": [{"authors": [{"login": "alice"}]}],
        "reviews": [review("bob")],
    }
    pr.update(changes)
    return pr


def run(cmd, cwd, env):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=True)


class MergeCase(unittest.TestCase):
    POLICY_EDIT = None

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = git_env(self.tmp)
        origin = self.tmp / "origin.git"
        run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], self.tmp, self.env)
        self.clone = self.tmp / "clone"
        self.clone.mkdir()
        run(["git", "init", "-q", "-b", "main"], self.clone, self.env)
        (self.clone / "tools/lib").mkdir(parents=True)
        (self.clone / "docs/team").mkdir(parents=True)
        shutil.copyfile(REPO / "tools/merge.py", self.clone / "tools/merge.py")
        shutil.copyfile(REPO / "tools/lib/github.py", self.clone / "tools/lib/github.py")
        policy = json.loads((REPO / "tools/merge_policy.json").read_text())
        policy["repos"]["cl4uneck/pig-game-development"]["local_gates"] = []
        if self.POLICY_EDIT:
            self.POLICY_EDIT(policy)
        (self.clone / "tools/merge_policy.json").write_text(json.dumps(policy, indent=2))
        (self.clone / "docs/team/humans.txt").write_text("# humans\nHuman-One\nhuman-two\n")
        run(["git", "add", "-A"], self.clone, self.env)
        run(["git", "commit", "-q", "-m", "init"], self.clone, self.env)
        run(["git", "remote", "add", "origin", str(origin)], self.clone, self.env)
        run(["git", "push", "-q", "origin", "main"], self.clone, self.env)
        self.fake = self.tmp / "gh"
        self.fake.mkdir()
        self.env.update(GH_FAKE_DIR=str(self.fake), PIG_MERGE_NOW=NOW)
        self.defaults()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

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
        self.put("compare", {"status": "ahead", "merge_base_commit": {"sha": "c" * 40}})
        self.put("main-checks", {"check_runs": []})
        self.put("head-checks", [{"check_runs": [{"name": "ci", "status": "completed",
                                                   "conclusion": "success"}]}])
        self.put("lock-main", {"object": {"sha": "d" * 40}})
        self.put("merge", {"sha": "e" * 40, "merged": True})

    def set_pr(self, **changes):
        self.put("pr-view", base_pr(**changes))

    def calls(self, key=None):
        log = self.fake / "calls.jsonl"
        rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return [r for r in rows if key is None or r["key"] == key]

    def merge(self, *args, session="S-merge"):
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


class ClassTest(MergeCase):
    def test_k1_ok(self):
        out = self.dry()
        self.assertEqual((out.returncode, self.decision["class"]), (0, "K1"), self.decision)
        self.assertEqual(self.decision["method"], "squash")

    def test_k0_docs(self):
        self.defaults(files=("logs/s.json", "docs/a.md", "README.md"))
        self.dry()
        self.assertEqual(self.decision["class"], "K0")

    def test_k2_by_label(self):
        self.set_pr(labels=[{"name": "contract-change"}])
        self.dry()
        self.assertEqual(self.decision["class"], "K2")

    def test_k2_by_contracts_file(self):
        (self.clone / "tools/contracts.json").write_text(json.dumps({"paths": ["sim/**"]}))
        run(["git", "add", "-A"], self.clone, self.env)
        run(["git", "commit", "-q", "-m", "contracts"], self.clone, self.env)
        run(["git", "push", "-q", "origin", "main"], self.clone, self.env)
        self.defaults(files=("sim/core.py",))
        self.dry()
        self.assertEqual(self.decision["class"], "K2")

    def test_k3_pure_with_companion_tests(self):
        self.defaults(files=(".githooks/pre-push", "tests/test_guard_x.py", "tests/test_merge_y.py"))
        self.set_pr(reviews=[review("bob"), review("carol", model="google/gemini", vendor="google")])
        out = self.dry()
        self.assertEqual((out.returncode, self.decision["class"]), (0, "K3"), self.decision)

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


class ReviewTest(MergeCase):
    def test_author_review_does_not_count(self):
        self.set_pr(reviews=[review("alice")])
        self.assert_refused("review", "нужно одобрений")
        self.assertEqual(self.decision["review"]["rejected"][0]["why"], "автор PR")

    def test_commit_author_review_does_not_count(self):
        self.set_pr(commits=[{"authors": [{"login": "alice"}, {"login": "bob"}]}])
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

    def test_later_changes_requested_blocks(self):
        self.set_pr(reviews=[review("bob", at="2026-12-10T09:00:00Z"),
                             review("bob", state="CHANGES_REQUESTED", at="2026-12-10T10:00:00Z")])
        self.assert_refused("review", "CHANGES_REQUESTED")
        self.set_pr(reviews=[review("bob", state="CHANGES_REQUESTED", at="2026-12-10T09:00:00Z"),
                             review("bob", at="2026-12-10T10:00:00Z")])
        self.assertEqual(self.dry().returncode, 0)

    def test_k3_needs_two_approvals(self):
        self.defaults(files=("AGENTS.md",))
        self.assert_refused("review", "два одобрения")
        self.set_pr(reviews=[review("bob"), review("carol", model="google/g", vendor="google")])
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def test_k3_two_approvals_same_vendor_as_author_refused(self):
        self.defaults(files=("AGENTS.md",))
        self.set_pr(reviews=[review("bob", vendor="anthropic", model="anthropic/claude-opus-5-5"),
                             review("carol", vendor="anthropic", model="anthropic/claude-haiku-5-5")])
        self.assert_refused("review", "другого вендора")

    def test_k3_after_72_hours_one_other_vendor_is_enough(self):
        self.defaults(files=("AGENTS.md",))
        self.set_pr(createdAt="2026-12-06T08:00:00Z")
        self.assertEqual(self.dry().returncode, 0, self.decision)
        self.assertGreater(self.decision["review"]["pr_age_hours"], 72)
        self.set_pr(createdAt="2026-12-06T08:00:00Z",
                    reviews=[review("bob", vendor="anthropic", model="anthropic/claude-opus-5-5")])
        self.assert_refused("review")


class HumanGateTest(MergeCase):
    def labeled(self, actor):
        return [[{"event": "labeled", "label": {"name": "accepted"}, "actor": {"login": actor}}]]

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

    def test_accepted_is_not_needed_for_k1(self):
        self.assertEqual(self.dry().returncode, 0)


class SessionAndMainTest(MergeCase):
    def test_same_session_refused(self):
        self.assert_refused("session", "совпадает", session="S-author")

    def test_no_session_same_login_refused(self):
        self.assert_refused("session", "логин gh", session=None)

    def test_no_session_other_login_ok(self):
        self.put("me", {"login": "dave"})
        self.assertEqual(self.dry(session=None).returncode, 0)

    def test_session_from_environment(self):
        self.env["PIG_SESSION_ID"] = "S-author"
        out = self.dry(session=None)
        self.assertEqual(out.returncode, 1)
        self.assertIn("session", self.failing())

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


class GatesTest(MergeCase):
    @staticmethod
    def edit(policy):
        policy["repos"]["cl4uneck/pig-game-development"]["local_gates"] = [
            ["python3", "-c", "import sys; sys.exit(3)"]]

    def test_gates_run_when_no_check_runs(self):
        self.put("head-checks", [{"check_runs": []}])
        self.set_gates([["python3", "-c", "pass"]])
        self.assertEqual(self.dry().returncode, 0, self.decision)
        self.set_gates([["python3", "-c", "import sys; sys.exit(3)"]])
        self.assert_refused("local-gates", "-> 3")

    def test_gates_not_run_when_check_runs_exist(self):
        self.set_gates([["python3", "-c", "import sys; sys.exit(3)"]])
        self.assertEqual(self.dry().returncode, 0, self.decision)

    def set_gates(self, gates):
        policy_path = self.clone / "tools/merge_policy.json"
        policy = json.loads(policy_path.read_text())
        policy["repos"]["cl4uneck/pig-game-development"]["local_gates"] = gates
        policy_path.write_text(json.dumps(policy))


class ContractAndLockTest(MergeCase):
    def setUp(self):
        super().setUp()
        self.set_pr(labels=[{"name": "contract-change"}])

    def test_k2_requires_fresh_head(self):
        self.put("compare", {"status": "diverged", "merge_base_commit": {"sha": "c" * 40}})
        self.put("compare-main", {"commits": []})
        self.put("closed-prs", [])
        self.assert_refused("contract-fresh")

    def test_any_pr_after_contract_merge_needs_rebase(self):
        self.set_pr()
        self.put("compare", {"status": "behind", "merge_base_commit": {"sha": "c" * 40}})
        self.put("compare-main", {"commits": [{"sha": "f" * 40}]})
        self.put("closed-prs", [{"number": 5, "merged_at": "2026-12-10T07:00:00Z",
                                 "merge_commit_sha": "f" * 40,
                                 "labels": [{"name": "contract-change"}]}])
        self.assert_refused("contract-after-base", "#5")

    def test_lock_taken_and_released(self):
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        keys = [c["key"] for c in self.calls()]
        self.assertLess(keys.index("lock-create"), keys.index("merge"))
        self.assertEqual(keys[-1] if "after" in keys else keys.count("lock-delete"), 1)
        create = self.calls("lock-create")[0]["args"]
        self.assertIn("ref=refs/heads/claim/merge-lock", create)

    def test_lock_busy_returns_3(self):
        self.put_error("lock-create", "gh api ... -> 1: HTTP 422: Reference already exists")
        out = self.merge()
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertEqual(self.calls("merge"), [])
        self.assertEqual(self.calls("lock-delete"), [])  # not ours: do not delete

    def test_lock_released_when_merge_fails(self):
        self.put_error("merge", "gh api merge -> 1: HTTP 409")
        out = self.merge()
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertEqual(len(self.calls("lock-delete")), 1)

    def test_dry_run_takes_no_lock(self):
        self.dry()
        self.assertEqual(self.calls("lock-create"), [])


class MergeActionTest(MergeCase):
    def test_success_squash_with_head_sha_comment_and_branch_delete(self):
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        merge = self.calls("merge")[0]["args"]
        self.assertEqual(merge[:4], ["api", "-X", "PUT", "repos/cl4uneck/pig-game-development/pulls/12/merge"])
        self.assertIn("merge_method=squash", merge)
        self.assertIn(f"sha={HEAD}", merge)
        body = self.calls("merge-comment")[0]["args"][-1]
        marker = json.loads(body.split("<!-- swarm:merge ")[1].split(" -->")[0])
        self.assertEqual((marker["pr"], marker["sha"], marker["class"], marker["session"],
                          marker["reviewers"], marker["merged_by"]),
                         (12, "e" * 40, "K1", "S-merge", ["bob"], "alice"))
        self.assertEqual(self.calls("branch-delete")[0]["args"][-1],
                         "repos/cl4uneck/pig-game-development/git/refs/heads/task/12-x")

    def test_repo_flag_merges_in_base_repo(self):
        out = self.merge("--repo", "cl4uneck/pig-game-base")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("cl4uneck/pig-game-base", self.calls("merge")[0]["args"][3])
        self.assertIn("cl4uneck/pig-game-base", self.calls("pr-view")[0]["args"])

    def test_unknown_repo_refused(self):
        out = self.merge("--repo", "x/y")
        self.assertEqual(out.returncode, 1)

    def test_refused_does_not_merge(self):
        out = self.merge(session="S-author")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.calls("merge"), [])
        self.assertIn("session", out.stderr)


class IntegrityTest(MergeCase):
    def test_modified_script_is_refused(self):
        with (self.clone / "tools/merge.py").open("a") as fh:
            fh.write("\n# local edit\n")
        out = self.merge()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("отличается от origin/main", out.stderr)
        self.assertEqual(self.calls("merge"), [])

    def test_modified_policy_is_refused(self):
        with (self.clone / "tools/merge_policy.json").open("a") as fh:
            fh.write("\n")
        self.assertEqual(self.merge().returncode, 1)

    def test_allow_unmerged_flag_only_with_dry_run(self):
        with (self.clone / "tools/merge.py").open("a") as fh:
            fh.write("\n# local edit\n")
        self.assertEqual(self.dry().returncode, 0, self.decision)
        out = self.merge("--allow-unmerged-script")
        self.assertEqual(out.returncode, 2)
        self.assertEqual(self.calls("merge"), [])


class CliTest(MergeCase):
    def test_help(self):
        out = subprocess.run([sys.executable, str(REPO / "tools/merge.py"), "--help"],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        self.assertIn("--session", out.stdout)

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
