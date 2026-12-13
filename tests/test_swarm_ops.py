import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests")]

import swarm_claim as claim
import swarm_lib as lib
import swarm_ops as ops
from swarm_fakes import FakeGitHub

DEV = "cl4uneck/pig-game-development"
BASE = "cl4uneck/pig-game-base"
BRANCH = "task/391-sw-ops"
HEAD = "a" * 40
NEXT = "b" * 40
BODY = f"Closes {DEV}#391\n\nОписание изменений.\n"
AUTHOR = "cl4uneck"
REVIEWER = "Serafym-lab"
PREVIOUS_REVIEWER = "o-e-lytvynskyi"
DEV_CHECKS = ("checks / diff", "checks / python", "checks / dotnet")
BASE_CHECKS = ("checks / links",)


class LifecycleGitHub(FakeGitHub):
    def __init__(self):
        super().__init__()
        self.login = AUTHOR
        self.labels = []
        self.checks = []
        self.status = "success"
        self.reviews = []
        self.commit_date = lib.iso(self.now())
        self.commit_authors = [{"login": AUTHOR}]
        self.activity = []
        self.details_head = HEAD
        self.posts = []
        self.pr = None
        self.git_head = HEAD
        self.shift_on_review = False
        self.shift_on_checks = False
        self.return_on_review = False
        self.merge_confirmed = True

    def open_pr(self, repo=DEV):
        names = {DEV: DEV_CHECKS, BASE: BASE_CHECKS}[repo]
        self.checks = [{"name": name, "status": "completed", "conclusion": "success"}
                       for name in names]
        self.pr = {
            "number": 44, "html_url": f"https://github.com/{repo}/pull/44", "state": "open",
            "head": {"sha": HEAD, "ref": BRANCH, "repo": {"full_name": repo}},
            "base": {"ref": "main"}, "user": {"login": AUTHOR}, "draft": False,
            "mergeable": True, "merged": False, "labels": self.labels, "body": BODY,
        }
        return self.pr

    def api(self, method, path, fields=None, paginate=False):
        def ok(data):
            return 200, copy.deepcopy(data), {}

        if path == "user":
            return ok({"login": self.login})
        if path.endswith("/pulls") and fields and "head" in fields:
            return ok([self.pr] if self.pr else [])
        if path.endswith("/git/ref/heads/" + BRANCH):
            return ok({"object": {"sha": self.git_head}})
        if path.endswith("/pulls/44"):
            return ok(self.pr)
        if path.endswith("/pulls/44/reviews"):
            if method == "POST":
                self.posts.append(fields)
                if self.shift_on_review:
                    self.pr["head"]["sha"] = NEXT
                record = {
                    **fields, "user": {"login": self.login}, "state": ops.REVIEW_STATES[fields["event"]],
                    "submitted_at": lib.iso(self.now()),
                }
                self.reviews.append(record)
                if self.return_on_review:
                    self.reviews.append({"state": "CHANGES_REQUESTED", "commit_id": HEAD,
                                         "user": {"login": "another-reviewer"}})
                return ok(record)
            return ok(self.reviews)
        if path.endswith("/activity") and fields == {"ref": f"refs/heads/{BRANCH}", "per_page": 100}:
            return ok(self.activity)
        if path.endswith("/pulls/44/files"):
            return ok([{"filename": "tools/swarm_ops.py"}])
        if path.endswith("/check-runs"):
            if path != f"repos/{self.pr['head']['repo']['full_name']}/commits/{self.pr['head']['sha']}/check-runs":
                return 404, {}, {}
            return ok({"check_runs": self.checks})
        if path.endswith("/status"):
            if self.shift_on_checks:
                self.pr["head"]["sha"] = NEXT
            return ok({"state": self.status})
        return super().api(method, path, fields, paginate)

    def cli(self, *args, input_text=None):
        if self.pr and args == ("pr", "view", "44", "-R", self.pr["head"]["repo"]["full_name"], "--json",
                    "headRefOid,commits,mergeable"):
            return json.dumps({"headRefOid": self.details_head, "commits": [
                {"oid": self.details_head, "authors": self.commit_authors, "committedDate": self.commit_date},
            ]})
        self.cli_calls.append(args)
        if args[:2] == ("pr", "create"):
            pr = self.open_pr(args[args.index("--repo") + 1])
            pr["body"] = input_text
        elif args[:2] == ("pr", "merge") and self.merge_confirmed:
            self.pr.update(merged=True, state="closed")
        return ""


class TestLifecycle(unittest.TestCase):
    def setUp(self):
        self.gh = LifecycleGitHub()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.body = self.root / "PR_BODY.md"
        self.body.write_text(BODY, encoding="utf-8-sig")
        self.gh.add_issue(391, body=lib.render_marker("task", {"id": "SW-OPS", "repo": "development", "files": ["tools/swarm_ops.py"]}),
                          labels=["status:ready", "type:task", "M1b"])
        self.start_patch("rules.load_humans", return_value={AUTHOR, REVIEWER, PREVIOUS_REVIEWER})

    def start_patch(self, name, **kwargs):
        patcher = patch("swarm_ops." + name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def acquire(self, n=391, handle=AUTHOR, session="session"):
        code, result = claim.run(["claim", str(n), "--handle", handle, "--session", session,
                                  "--branch", BRANCH, "--vendor", "openai"], self.gh)
        self.assertEqual(code, 0, result)

    def publish(self, *options):
        return ops.run(["publish", "391", "--session", "session", "--worktree", str(self.root),
                        "--head-sha", HEAD, "--body-file", str(self.body), *options], self.gh)

    def land(self, *options):
        self.gh.login = REVIEWER
        return ops.run(["land-review", "44", "--head-sha", HEAD, "--body-file", str(self.body),
                        "--verdict", "APPROVE", *options], self.gh)

    def prep(self, *options):
        return ops.run(["prep", "391", "392", "--session", "session", "--vendor", "openai",
                        "--worktrees-dir", str(self.root), *options], self.gh)

    def test_prep_lost_claim_race_does_not_create_worktree_and_continues(self):
        self.gh.add_issue(392, body=lib.render_marker("task", {"id": "NEXT", "repo": "development", "files": ["tools/next.py"]}),
                          labels=["status:ready", "type:task"])
        self.gh.hook("POST", r"/git/refs$", lambda gh: self.acquire(handle=REVIEWER, session="other"))
        self.start_patch("check_repo")
        self.start_patch("local_task", return_value=("task/392-next", HEAD))
        git = self.start_patch("git", side_effect=lambda cwd, cmd, *args: HEAD if cmd == "rev-parse" else "")

        code, result = self.prep()

        self.assertEqual(code, claim.EXIT_LOST, result)
        self.assertEqual([r["status"] for r in result["items"]], ["claim_lost", "prepared"])
        self.assertEqual(result["items"][0]["claim"]["holder"], REVIEWER)
        adds = [call.args for call in git.call_args_list if call.args[1:3] == ("worktree", "add")]
        self.assertEqual(len(adds), 1)
        self.assertIn("task/392-next", adds[0])
        self.assertFalse((self.root / "_briefs" / "391.md").exists())
        brief = (self.root / "_briefs" / "392.md").read_text(encoding="utf-8")
        self.assertIn(f"https://github.com/{DEV}/issues/392", brief)
        self.assertIn(HEAD, brief)

    def test_publish_recovers_after_create_and_is_idempotent_after_release(self):
        self.acquire()
        self.start_patch("local_task", return_value=(BRANCH, HEAD))
        git = self.start_patch("git")
        # Fail issue mirroring after successfully writing the release tombstone.
        self.gh.fail("POST", r"/issues/391/labels$", status=500)

        code, result = self.publish()
        self.assertEqual(code, claim.EXIT_ERROR, result)
        self.assertEqual(result["items"][0]["release"]["mirror"], "failed")
        self.gh.failures.clear()
        self.body.unlink()
        for _ in range(2):
            code, result = self.publish()
            self.assertEqual(code, 0, result)
        self.assertEqual(sum(args[:2] == ("pr", "create") for args in self.gh.cli_calls), 1)
        git.assert_called_once_with(self.root, "push", "--no-follow-tags", "--recurse-submodules=no",
                                    "origin", f"{HEAD}:refs/heads/{BRANCH}")
        self.assertIn("status:in-review", self.gh.issues[391]["labels"])

    def test_publish_resumes_with_existing_pr_and_live_claim(self):
        self.acquire()
        self.gh.open_pr()
        self.start_patch("local_task", return_value=(BRANCH, HEAD))
        git = self.start_patch("git")
        code, result = self.publish()

        self.assertEqual(code, 0, result)
        self.assertEqual(result["items"][0]["release"]["result"], "released")
        self.assertFalse(self.gh.cli_calls)
        git.assert_not_called()

    def test_publish_checks_worktree_and_pr_sha_before_mutating(self):
        self.acquire()
        pr = self.gh.open_pr()
        local = self.start_patch("local_task", return_value=(BRANCH, NEXT))
        git = self.start_patch("git")
        code, result = self.publish()
        self.assertEqual(code, claim.EXIT_DENIED)
        self.assertEqual(result["items"][0]["source"], "worktree")
        local.return_value = (BRANCH, HEAD)
        pr["head"]["sha"] = NEXT
        code, result = self.publish()
        self.assertEqual(code, claim.EXIT_DENIED)
        self.assertEqual(result["items"][0]["source"], "pull_request")
        self.assertFalse(self.gh.cli_calls)
        git.assert_not_called()
        self.assertIn("status:claimed", self.gh.issues[391]["labels"])

    def test_land_refuses_sha_change_before_publication_and_during_merge_check(self):
        pr = self.gh.open_pr()
        pr["head"]["sha"] = NEXT
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_DENIED, result)
        self.assertEqual(self.gh.posts, [])
        pr["head"]["sha"] = HEAD
        self.gh.shift_on_review = True
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_DENIED, result)
        self.assertEqual(self.gh.posts[0]["commit_id"], HEAD)
        self.assertFalse(self.gh.cli_calls)

    def test_land_uses_push_time_then_falls_back_to_head_commit_date(self):
        self.gh.open_pr()
        self.gh.reviews.append({"user": {"login": PREVIOUS_REVIEWER}, "state": "CHANGES_REQUESTED",
                                "commit_id": NEXT, "submitted_at": lib.iso(self.gh.now())})
        self.gh.advance(hours=2)
        self.gh.activity.append({"activity_type": "push", "timestamp": lib.iso(self.gh.now()),
                                 "after": HEAD, "ref": f"refs/heads/{BRANCH}"})
        self.gh.advance(hours=23)
        code, result = self.land("--dry-run")
        self.assertEqual(code, claim.EXIT_DENIED, result)
        self.assertEqual(result["items"][0]["review_slot"]["reason"], "other_reviewer")

        self.gh.advance(hours=2)
        for activity_available in (True, False):
            with self.subTest(activity_available=activity_available):
                if not activity_available:
                    self.gh.activity.clear()
                code, result = self.land("--dry-run")
                self.assertEqual(code, 0, result)
                self.assertEqual(result["items"][0]["status"], "would_merge")

    def test_land_rejects_coauthor_review_and_excludes_existing_approval(self):
        self.gh.open_pr()
        self.gh.commit_authors.append({"login": REVIEWER})
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_DENIED, result)
        self.assertEqual(result["items"][0]["review_slot"]["reason"], "author")

        self.gh.reviews.append({"user": {"login": REVIEWER}, "state": "APPROVED",
                                "commit_id": HEAD, "body": BODY})
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_DENIED, result)
        self.assertIn("needs_review", result["items"][0]["reasons"])
        self.assertFalse(self.gh.posts)
        self.assertFalse(self.gh.cli_calls)

    def test_land_rejects_commit_data_for_a_different_head(self):
        self.gh.open_pr()
        self.gh.details_head = NEXT
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_ERROR, result)
        self.assertFalse(self.gh.posts)
        self.assertFalse(self.gh.cli_calls)

    def test_head_change_after_checks_stops_merge(self):
        self.gh.open_pr()
        self.gh.shift_on_checks = True
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_DENIED, result)
        self.assertEqual(result["items"][0]["error"], "head_changed")
        self.assertFalse(self.gh.cli_calls)

    def test_land_human_gate_on_linked_issue(self):
        self.gh.open_pr()
        self.gh.issues[391]["labels"].append("human-gate")
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_DENIED)
        self.assertIn("human_gate", result["items"][0]["reasons"])
        self.assertEqual(len(self.gh.posts), 1)
        self.assertFalse(self.gh.cli_calls)

    def test_land_conflict_and_red_checks(self):
        self.gh.open_pr()["mergeable"] = False
        self.gh.status = "failure"
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_DENIED)
        self.assertEqual(result["items"][0]["merge"]["reasons"], ["conflict", "checks_red"])
        self.assertFalse(self.gh.cli_calls)

    def test_land_blocks_missing_skipped_or_failed_dotnet_then_accepts_success(self):
        self.gh.open_pr()
        dotnet = self.gh.checks.pop()
        for conclusion in (None, "skipped", "failure", "success"):
            with self.subTest(conclusion=conclusion):
                if conclusion is not None:
                    dotnet["conclusion"] = conclusion
                    self.gh.checks = [*self.gh.checks[:2], dotnet]
                code, result = self.land("--dry-run")
                row = result["items"][0]
                if conclusion == "success":
                    self.assertEqual((code, row["status"]), (0, "would_merge"))
                else:
                    self.assertEqual(code, claim.EXIT_DENIED, result)
                    self.assertEqual(row["merge"]["required_checks_not_passed"], ["checks / dotnet"])
                    self.assertEqual("checks_red" in row["reasons"], conclusion == "failure")
        self.assertFalse(self.gh.cli_calls)

    def test_land_refuses_invalid_required_policy_before_posting_approval(self):
        self.gh.open_pr()
        cfg = {**lib.load_config(), "required_checks": {}}
        self.start_patch("lib.load_config", return_value=cfg)
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_ERROR, result)
        self.assertIn("required_checks", str(result))
        self.assertFalse(self.gh.posts)
        self.assertFalse(self.gh.cli_calls)

    def test_current_head_changes_requested_blocks_merge_after_review(self):
        self.gh.open_pr()
        self.gh.return_on_review = True
        code, result = self.land()
        self.assertEqual(code, claim.EXIT_DENIED)
        self.assertIn("changes_requested", result["items"][0]["reasons"])
        self.assertFalse(self.gh.cli_calls)

    def test_land_uses_configured_method_and_matches_head(self):
        for target, repo, flag in [("development", DEV, "--merge"), ("base", BASE, "--squash")]:
            with self.subTest(target=target):
                self.gh.open_pr(repo)
                self.gh.reviews.clear()
                code, result = self.land("--repo", target)
                self.assertEqual(code, 0, result)
                self.assertEqual(result["items"][0]["status"], "merged")
                self.assertEqual(self.gh.cli_calls[-1], ("pr", "merge", "44", "--repo", repo, flag,
                                                        "--delete-branch", "--match-head-commit", HEAD))

    def test_land_dry_run_plans_review_and_merge_without_mutation(self):
        self.gh.open_pr()
        code, result = self.land("--dry-run")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["items"][0]["status"], "would_merge")
        self.assertFalse(self.gh.posts)
        self.assertFalse(self.gh.cli_calls)

    def test_cleanup_needs_confirmed_merge(self):
        self.gh.open_pr()
        self.gh.merge_confirmed = False
        cleanup = self.start_patch("cleanup")
        code, result = self.land("--worktree", str(self.root))
        self.assertEqual(code, claim.EXIT_DENIED, result)
        cleanup.assert_not_called()

    def test_cleanup_preserves_dirty_worktree_and_removes_it_once_clean(self):
        source = self.root / "source"
        source.mkdir()
        worktree = self.root / "worktree"
        for args in [
            ("init", "-b", "main"),
            ("-c", "user.name=Fake", "-c", "user.email=fake@example.org",
             "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "start"),
            ("remote", "add", "origin", f"https://github.com/{DEV}.git"),
            ("worktree", "add", "-b", BRANCH, str(worktree)),
        ]:
            subprocess.run(["git", *args], cwd=source, check=True, capture_output=True)
        pr = self.gh.open_pr()
        pr["head"]["sha"] = ops.git(worktree, "rev-parse", "HEAD")
        output = worktree / "notes.txt"
        output.write_text("keep this", encoding="utf-8")
        self.assertEqual(ops.cleanup(DEV, pr, worktree)["status"], "preserved")
        self.assertTrue(output.exists())
        output.unlink()
        self.assertEqual(ops.cleanup(DEV, pr, worktree)["status"], "removed")
        self.assertFalse(worktree.exists())


if __name__ == "__main__":
    unittest.main()
