"""Tests for the PR flow tools: tools/merge decisions, the main audit and LFS
alarm scripts, and tools/github-bootstrap --dry-run. All gh calls are served
from canned JSON through GH_FAKE_DIR (tools/lib/github.py); nothing reaches GitHub.

Run: python3 -m unittest discover tests/tools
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
MERGE = REPO / "tools/merge.py"
HEAD = "a" * 40
OTHER = "b" * 40


def base_pr():
    return {
        "number": 12, "url": "https://github.com/o/r/pull/12", "state": "OPEN",
        "isDraft": False, "baseRefName": "main", "headRefName": "task/12-x", "headRefOid": HEAD,
        "labels": [{"name": "type:task"}, {"name": "accepted"}],
        "body": "<!-- agent-author: vendor=claude -->\n## Что сделано\n- x",
        "comments": [{"author": {"login": "alice"}, "createdAt": "2026-12-09T10:00:00Z",
                      "body": f"LGTM\n<!-- agent-review: vendor=codex verdict=approve sha={HEAD} -->"}],
        "reviews": [],
        "statusCheckRollup": [
            {"__typename": "CheckRun", "name": "checks", "status": "COMPLETED",
             "conclusion": "SUCCESS", "startedAt": "2026-12-09T09:00:05Z"},
            {"__typename": "CheckRun", "name": "unity-gate", "status": "COMPLETED",
             "conclusion": "SKIPPED", "startedAt": "2026-12-09T09:00:01Z"},
        ],
    }


def labeled(actor, at="2026-12-09T10:30:00Z"):
    return {"event": "labeled", "label": {"name": "accepted"}, "actor": {"login": actor},
            "created_at": at}


class FakeGhCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.fake = self.tmp / "gh"
        self.fake.mkdir()
        self.humans = self.tmp / "humans.txt"
        self.humans.write_text("# comment\nAlice\n")
        self.env = dict(os.environ, GH_FAKE_DIR=str(self.fake), PIG_HUMANS_FILE=str(self.humans))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, key, data):
        (self.fake / f"{key}.json").write_text(json.dumps(data))

    def calls(self, key=None):
        log = self.fake / "calls.jsonl"
        rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return [r for r in rows if key is None or r["key"] == key]

    def run_py(self, script, *args):
        return subprocess.run([sys.executable, str(script), *map(str, args)], env=self.env,
                              capture_output=True, text=True, encoding="utf-8")


class MergeTest(FakeGhCase):
    def merge(self, pr=None, events=None, head_after=HEAD, dry_run=False):
        self.put("pr-view", pr or base_pr())
        self.put("issue-events", [events if events is not None else [labeled("alice")]])
        self.put("pr-head", {"headRefOid": head_after})
        return self.run_py(MERGE, 12, *(["--dry-run"] if dry_run else []))

    def assert_refused(self, reason, **kw):
        out = self.merge(**kw)
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn(reason, out.stderr)
        self.assertEqual(self.calls("pr-merge"), [])

    def pr_with(self, **changes):
        pr = base_pr()
        pr.update(changes)
        return pr

    def test_success_merges_with_match_head_commit(self):
        out = self.merge()
        self.assertEqual(out.returncode, 0, out.stderr)
        merge_calls = self.calls("pr-merge")
        self.assertEqual(len(merge_calls), 1)
        self.assertEqual(merge_calls[0]["args"], ["pr", "merge", "12", "--squash",
                                                  "--match-head-commit", HEAD, "--delete-branch"])

    def test_dry_run_prints_decision_and_does_not_merge(self):
        out = self.merge(dry_run=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        decision = json.loads(out.stdout)
        self.assertTrue(decision["ok"])
        self.assertEqual(decision["review"]["approved_by"], "codex")
        self.assertEqual(decision["acceptance"]["label_added_by"], "alice")
        self.assertEqual(self.calls("pr-merge"), [])

    def test_dry_run_refusal_is_json(self):
        out = self.merge(pr=self.pr_with(isDraft=True), dry_run=True)
        self.assertEqual(out.returncode, 1)
        self.assertFalse(json.loads(out.stdout)["ok"])

    def test_refuses_closed(self):
        self.assert_refused("PR не открыт", pr=self.pr_with(state="MERGED"))

    def test_refuses_wrong_base(self):
        self.assert_refused("нацелен не в main", pr=self.pr_with(baseRefName="release"))

    def test_refuses_draft(self):
        self.assert_refused("draft", pr=self.pr_with(isDraft=True))

    def test_refuses_head_changed_during_run(self):
        self.assert_refused("head сменился", head_after=OTHER)

    def test_refuses_without_checks(self):
        self.assert_refused("нет ни одной проверки", pr=self.pr_with(statusCheckRollup=[]))

    def test_refuses_pending_check(self):
        rollup = base_pr()["statusCheckRollup"] + [
            {"__typename": "CheckRun", "name": "slow", "status": "IN_PROGRESS", "conclusion": ""}]
        self.assert_refused("проверки ещё идут", pr=self.pr_with(statusCheckRollup=rollup))

    def test_refuses_failed_check_run(self):
        rollup = [{"__typename": "CheckRun", "name": "checks", "status": "COMPLETED",
                   "conclusion": "FAILURE"}]
        self.assert_refused("проверки не прошли", pr=self.pr_with(statusCheckRollup=rollup))

    def test_refuses_failed_status_context(self):
        rollup = base_pr()["statusCheckRollup"] + [
            {"__typename": "StatusContext", "context": "ext/ci", "state": "ERROR"}]
        self.assert_refused("проверки не прошли", pr=self.pr_with(statusCheckRollup=rollup))

    def test_refuses_only_skipped_checks(self):
        rollup = [{"__typename": "CheckRun", "name": "unity-gate", "status": "COMPLETED",
                   "conclusion": "SKIPPED"}]
        self.assert_refused("ни одна проверка не завершилась SUCCESS",
                            pr=self.pr_with(statusCheckRollup=rollup))

    def test_refuses_without_accepted_label(self):
        self.assert_refused("нет метки accepted", pr=self.pr_with(labels=[{"name": "type:task"}]))

    def test_refuses_label_added_by_non_human(self):
        self.assert_refused("поставил не человек", events=[labeled("alice"), labeled("pig-bot")])

    def test_refuses_when_humans_file_empty(self):
        self.humans.write_text("# no logins yet\n")
        self.assert_refused("humans.txt пуст")

    def test_accept_comment_from_human_is_enough(self):
        pr = base_pr()
        pr["comments"].append({"author": {"login": "ALICE"}, "createdAt": "2026-12-09T11:00:00Z",
                               "body": "/accept"})
        out = self.merge(pr=pr, events=[labeled("pig-bot")])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_refuses_accept_given_before_the_head_was_pushed(self):
        # The human accepted, then an agent pushed a new head and got it approved.
        out = self.merge(events=[labeled("alice", "2026-12-09T08:00:00Z")], dry_run=True)
        self.assertEqual(out.returncode, 1)
        self.assertIn("до последнего push", " ".join(json.loads(out.stdout)["reasons"]))

    def test_accept_comment_after_push_counts_when_label_is_old(self):
        pr = base_pr()
        pr["comments"].append({"author": {"login": "alice"}, "createdAt": "2026-12-09T09:30:00Z",
                               "body": "/accept"})
        out = self.merge(pr=pr, events=[labeled("alice", "2026-12-09T08:00:00Z")])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_refuses_when_push_time_unknown(self):
        rollup = [{"__typename": "CheckRun", "name": "checks", "status": "COMPLETED",
                   "conclusion": "SUCCESS"}]
        self.assert_refused("не удалось узнать, когда запушен head",
                            pr=self.pr_with(statusCheckRollup=rollup))

    def test_malformed_gh_response_exits_2(self):
        for key, bad in (("pr-view", []), ("issue-events", {"x": 1})):
            with self.subTest(key=key):
                self.put("pr-view", base_pr())
                self.put("issue-events", [[labeled("alice")]])
                self.put("pr-head", {"headRefOid": HEAD})
                self.put(key, bad)
                out = self.run_py(MERGE, 12)
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertIn("ошибка gh", out.stderr)
                self.assertNotIn("Traceback", out.stderr)

    def test_humans_file_override_needs_fake_gh(self):
        spec = importlib.util.spec_from_file_location("merge_mod", MERGE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        saved = dict(os.environ)
        try:
            os.environ["PIG_HUMANS_FILE"] = str(self.humans)
            os.environ.pop("GH_FAKE_DIR", None)
            self.assertNotIn("alice", mod.load_humans())
            os.environ["GH_FAKE_DIR"] = str(self.fake)
            self.assertIn("alice", mod.load_humans())
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_refuses_author_marker_contradicting_agent_label(self):
        pr = base_pr()
        pr["labels"].append({"name": "agent:codex"})
        self.assert_refused("не совпадает с метками", pr=pr)

    def test_quoted_review_marker_does_not_count(self):
        pr = base_pr()
        pr["comments"][0]["body"] = ("> <!-- agent-review: vendor=codex verdict=approve "
                                     f"sha={HEAD} -->\nquoting the old review")
        self.assert_refused("нет ревью агента другого вендора", pr=pr)

    def test_refuses_without_author_marker(self):
        self.assert_refused("agent-author", pr=self.pr_with(body="no marker"))

    def test_refuses_same_vendor_approve(self):
        pr = self.pr_with(body="<!-- agent-author: vendor=codex -->")
        self.assert_refused("нет ревью агента другого вендора", pr=pr)

    def test_refuses_approve_for_old_sha(self):
        pr = base_pr()
        pr["comments"][0]["body"] = f"<!-- agent-review: vendor=codex verdict=approve sha={OTHER} -->"
        self.assert_refused("нет ревью агента другого вендора", pr=pr)

    def test_refuses_when_latest_verdict_is_changes(self):
        pr = base_pr()
        pr["reviews"] = [{"submittedAt": "2026-12-09T12:00:00Z",
                          "body": f"<!-- agent-review: vendor=codex verdict=changes sha={HEAD} -->"}]
        self.assert_refused("последний вердикт codex", pr=pr)

    def test_gh_failure_exits_2(self):
        out = self.run_py(MERGE, 12)
        self.assertEqual(out.returncode, 2)
        self.assertIn("ошибка gh", out.stderr)


class MainAuditTest(FakeGhCase):
    SCRIPT = REPO / ".github/scripts/main_audit.py"

    def audit(self, pulls_per_commit):
        event = {"before": "1" * 40, "after": "3" * 40, "forced": False,
                 "pusher": {"name": "alice"}, "commits": [], "head_commit": {"id": "3" * 40}}
        (self.tmp / "event.json").write_text(json.dumps(event))
        self.put("compare", {"total_commits": 2, "commits": [{"sha": "2" * 40}, {"sha": "3" * 40}]})
        for i, pulls in enumerate(pulls_per_commit, start=1):
            self.put(f"commit-pulls.{i}", pulls)
        self.env.update(GH_REPO="o/r", PIG_AUDIT_RETRY_DELAY="0", PIG_AUDIT_PULLS_ATTEMPTS="1")
        if not (self.fake / "audit-pr-view.json").exists():
            self.put("audit-pr-view", base_pr())
        self.put("audit-issue-events", [[labeled("alice")]])
        return self.run_py(self.SCRIPT, self.tmp / "event.json")

    @staticmethod
    def merged(sha):
        return [{"number": 1, "merged_at": "2026-12-09T10:00:00Z", "merge_commit_sha": sha,
                 "base": {"ref": "main"}}]

    def test_clean_push(self):
        out = self.audit([self.merged("2" * 40), self.merged("3" * 40)])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])

    def test_direct_commit_opens_issue(self):
        out = self.audit([self.merged("2" * 40), []])
        self.assertEqual(out.returncode, 1, out.stderr)
        issue = self.calls("issue-create")
        self.assertEqual(len(issue), 1)
        self.assertIn("main-audit", issue[0]["args"])
        self.assertIn("3" * 40, " ".join(issue[0]["args"]))

    def test_merge_around_tools_merge_opens_issue(self):
        # e.g. `gh -R o/r pr merge 1` without the human's accepted label
        pr = base_pr()
        pr["labels"] = [{"name": "type:task"}]
        self.put("audit-pr-view", pr)
        out = self.audit([self.merged("2" * 40), self.merged("3" * 40)])
        self.assertEqual(out.returncode, 1, out.stderr)
        body = " ".join(self.calls("issue-create")[0]["args"])
        self.assertIn("в обход правил tools/merge", body)
        self.assertIn("нет метки accepted", body)

    def test_empty_pulls_answer_is_retried(self):
        self.put("commit-pulls.1", self.merged("2" * 40))
        self.put("commit-pulls.2", [])
        self.put("commit-pulls.3", self.merged("3" * 40))
        event = {"before": "1" * 40, "after": "3" * 40, "forced": False, "commits": []}
        (self.tmp / "event.json").write_text(json.dumps(event))
        self.put("compare", {"total_commits": 2, "commits": [{"sha": "2" * 40}, {"sha": "3" * 40}]})
        self.put("audit-pr-view", base_pr())
        self.put("audit-issue-events", [[labeled("alice")]])
        self.env.update(GH_REPO="o/r", PIG_AUDIT_RETRY_DELAY="0", PIG_AUDIT_PULLS_ATTEMPTS="3")
        out = self.run_py(self.SCRIPT, self.tmp / "event.json")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(len(self.calls("commit-pulls")), 3)

    def test_workflow_audits_with_scripts_from_before_the_push(self):
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.before", text)
        self.assertIn("tools/merge.py", text)


class LfsAlarmTest(FakeGhCase):
    SCRIPT = REPO / ".github/scripts/lfs_usage_alarm.py"

    def alarm(self, check):
        (self.tmp / "check.json").write_text(json.dumps({"checks": [check]}))
        return self.run_py(self.SCRIPT, self.tmp / "check.json")

    def test_quiet_below_threshold(self):
        out = self.alarm({"name": "lfs-usage", "ok": True, "findings": []})
        self.assertEqual(out.returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_quiet_on_the_real_info_finding(self):
        # tools/checks/lfs_usage.py always reports one info summary finding.
        info = {"name": "lfs-usage", "ok": True, "status": "pass", "findings": [
            {"severity": "info", "message": "LFS over all history: 1 object(s), 0.0 GiB",
             "total_bytes": 852}]}
        out = self.alarm(info)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls(), [])

    def test_alarm_on_failed_check(self):
        self.put("issue-list", [])
        out = self.alarm({"name": "lfs-usage", "ok": False, "findings": [
            {"severity": "error", "message": "9.1 GiB"}]})
        self.assertEqual(out.returncode, 0)
        self.assertEqual(len(self.calls("issue-create")), 1)

    def test_alarm_creates_or_comments(self):
        finding = {"name": "lfs-usage", "ok": True, "status": "warn", "findings": [
            {"severity": "warning", "message": "6.2 GiB", "total_bytes": 6657199308}]}
        self.put("issue-list", [])
        self.assertEqual(self.alarm(finding).returncode, 0)
        self.assertEqual(len(self.calls("issue-create")), 1)
        self.put("issue-list", [{"number": 7}])
        self.assertEqual(self.alarm(finding).returncode, 0)
        self.assertEqual(self.calls("issue-comment")[0]["args"][:3], ["issue", "comment", "7"])


class GithubBootstrapTest(FakeGhCase):
    def test_dry_run_calls_nothing(self):
        out = self.run_py(REPO / "tools/github-bootstrap.py", "org/180-days", "--dry-run")
        self.assertEqual(out.returncode, 0, out.stderr)
        report = json.loads(out.stdout)
        labels = [s["command"][3] for s in report["steps"] if s["step"] == "label"]
        for name in ("accepted", "blocked", "needs-human", "main-audit", "found-after-green",
                     "agent:claude", "agent:codex", "type:task", "type:bug", "type:probe"):
            self.assertIn(name, labels)
        self.assertEqual(self.calls(), [])
        steps = {s["step"]: s["command"] for s in report["steps"]}
        self.assertIn("allowed_actions=selected", steps["actions"])
        self.assertIn("github_owned_allowed=true", steps["actions-selected"])
        self.assertIn("allow_auto_merge=false", steps["repo-settings"])

    def test_bad_repo_argument(self):
        self.assertEqual(self.run_py(REPO / "tools/github-bootstrap.py", "nope").returncode, 2)


if __name__ == "__main__":
    unittest.main()
