import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import session_pr_ci as ci


class Fake:
    def __init__(self):
        self.updates = []
        self.pr = {"number": 7, "state": "open", "head": {"sha": "a" * 40},
                   "base": {"ref": "main"}, "user": {"login": "alice", "type": "User"},
                   "body": "body", "created_at": "2026-01-03T00:00:00Z", "updated_at": "now"}

    def api(self, method, path, fields=None, paginate=True):
        if method == "POST":
            self.updates.append((path, fields))
            return 201, {}, {}
        if path.endswith("/statuses"):
            return 200, getattr(self, "statuses", []), {}
        if path.endswith("/pulls/7"):
            return 200, self.pr.copy(), {}
        if "/compare/" in path:
            return 200, {"base_commit": {"sha": "b" * 40}, "merge_base_commit": {"sha": "b" * 40},
                         "status": "ahead", "total_commits": 1,
                         "commits": [{"sha": "c" * 40}], "files": [{"status": "added",
                         "filename": "logs/sessions/2026-01-03_alice_M1_abcdef.json"}]}, {}
        if "/commits/" in path and path.endswith("/pulls"):
            return 200, [self.pr.copy()], {}
        if path.endswith("/pulls"):
            return 200, [self.pr.copy()], {}
        return 503, {}, {}


class Tests(unittest.TestCase):
    def test_events(self):
        gh = Fake()
        self.assertEqual(ci.discover(gh, "pull_request_target", {"pull_request": {"number": 7}}), [{"number": 7, "sha": "a" * 40}])
        gh.pr["body"] = 'Session-ID: 2026-01-03_alice_M1_abcdef'
        event = {"ref": "refs/heads/main", "before": "b" * 40, "after": "c" * 40,
                 "commits": [{"id": "c" * 40}]}
        self.assertEqual(ci.discover(gh, "push", event), [{"number": 7, "sha": "a" * 40}])
        gh.pr["user"]["login"] = "other"
        self.assertEqual(ci.discover(gh, "push", event), [])
        with self.assertRaises(ValueError):
            ci.discover(gh, "push", {"ref": "refs/heads/main", "commits": []})
        with self.assertRaises(ValueError):
            ci.discover(gh, "push", {"ref": "refs/heads/task/evil"})

    def test_dispatch_schedule_and_manual_reconciliation(self):
        gh = Fake()
        sid = "2026-01-03_alice_M1_abcdef"
        gh.pr["body"] = "Session-ID: " + sid
        event = {"action": "session-log-published", "client_payload": {"session_id": sid, "sha": "c" * 40}}
        expected = [{"number": 7, "sha": "a" * 40}]
        self.assertEqual(ci.discover(gh, "repository_dispatch", event), expected)
        event["client_payload"]["session_id"] = sid + "2"
        self.assertEqual(ci.discover(gh, "repository_dispatch", event), [])
        for trigger in ("schedule", "workflow_dispatch"):
            gh.statuses = [{"context": "session publication", "state": "failure", "description": "missing_publication"}]
            self.assertEqual(ci.discover(gh, trigger, {}), expected)
            gh.statuses.insert(0, {"context": "session publication", "state": "success"})
            self.assertEqual(ci.discover(gh, trigger, {}), [])
        with self.assertRaises(ValueError):
            ci.discover(gh, "push", {"ref": "refs/heads/session-logs", "before": "0" * 40, "after": "c" * 40})

    def test_reconciliation_does_not_repeat_unchanged_status(self):
        gh = Fake()
        gh.statuses = [{"context": "session publication", "state": "failure", "description": "missing_publication"}]
        with patch.object(ci.gate, "activation", return_value=("b" * 40, "2026-01-02T00:00:00Z")), \
                patch.object(ci.gate, "check", side_effect=["missing_publication", "accepted"]):
            ci.evaluate(gh, 7, "a" * 40, reconcile=True)
            self.assertFalse(gh.updates)
            ci.evaluate(gh, 7, "a" * 40, reconcile=True)
            self.assertEqual([x["state"] for _, x in gh.updates], ["success"])

    def test_workflow_uses_only_main_checkout(self):
        text = (Path(__file__).resolve().parents[1] / ".github/workflows/session-publication.yml").read_text(encoding="utf-8")
        for trigger in ("pull_request_target:", "repository_dispatch:", "session-log-published",
                        "workflow_dispatch:", "7,22,37,52 * * * *"):
            self.assertIn(trigger, text)
        self.assertEqual(text.count("statuses: write"), 1)
        self.assertEqual(text.count("fetch-depth: 1"), 2)
        self.assertEqual(text.count("ref: main"), 2)
        self.assertEqual(text.count("persist-credentials: false"), 2)
        self.assertNotIn("github.event.pull_request.head", text)
        self.assertIn("group: session-publication-${{ github.repository }}-${{ matrix.pr.sha }}", text)

    def test_token_avoids_credential_fallback(self):
        failed = subprocess.CompletedProcess(args=[], returncode=4, stdout="", stderr="not logged into any github hosts")
        with patch.dict(os.environ, {"GH_TOKEN": "test-token"}), \
             patch.object(ci.lib.subprocess, "run", return_value=failed), \
             patch.object(ci.lib, "local_git_github_token") as credentials:
            ci.lib.run_gh(["api", "user"])
        credentials.assert_not_called()

    def test_truncated_compare_fails_closed(self):
        gh = Fake()
        original = gh.api
        def api(method, path, fields=None, paginate=True):
            code, data, headers = original(method, path, fields, paginate)
            if "/compare/" in path:
                data["files"] *= 300
            return code, data, headers
        gh.api = api
        with self.assertRaises(ValueError):
            ci.discover(gh, "push", {"ref": "refs/heads/main", "before": "b" * 40, "after": "c" * 40})

    def test_result_is_posted_on_head_and_reconciled(self):
        gh = Fake()
        with patch.object(ci.gate, "activation", return_value=("b" * 40, "2026-01-02T00:00:00Z")), \
             patch.object(ci.gate, "check", side_effect=["missing_publication", "accepted"]):
            self.assertEqual(ci.evaluate(gh, 7, "a" * 40), "missing_publication")
            self.assertEqual(ci.evaluate(gh, 7, "a" * 40), "accepted")
        self.assertEqual([fields["state"] for _, fields in gh.updates], ["pending", "failure", "pending", "success"])
        self.assertTrue(all(path.endswith("/" + "a" * 40) for path, _ in gh.updates))
        self.assertEqual(gh.updates[-1][1]["context"], "session publication")

    def test_comments_and_labels_do_not_restart_evaluation(self):
        gh = Fake()

        def comment(*args):
            gh.pr.update(updated_at="later", comments=1, labels=[{"name": "verified"}])
            return "accepted"

        with patch.object(ci.gate, "activation", return_value=("b" * 40, "2026-01-02T00:00:00Z")), \
                patch.object(ci.gate, "check", side_effect=comment):
            self.assertEqual(ci.evaluate(gh, 7, "a" * 40), "accepted")
        self.assertEqual([fields["state"] for _, fields in gh.updates], ["pending", "success"])

    def test_changed_session_is_rechecked(self):
        gh = Fake()

        def edit_body(*args):
            if gh.pr["body"] == "body":
                gh.pr["body"] = "Session-ID: other"
                return "accepted"
            return "invalid_session"

        with patch.object(ci.gate, "activation", return_value=("b" * 40, "2026-01-02T00:00:00Z")), \
                patch.object(ci.gate, "check", side_effect=edit_body):
            self.assertEqual(ci.evaluate(gh, 7, "a" * 40), "invalid_session")
        self.assertEqual([fields["state"] for _, fields in gh.updates], ["pending", "pending", "failure"])

    def test_api_error_fails_closed(self):
        gh = Fake()
        with patch.object(ci.gate, "activation", side_effect=ValueError("offline")):
            self.assertEqual(ci.evaluate(gh, 7, "a" * 40), "publication_unavailable")
        self.assertEqual(gh.updates[-1][1]["state"], "failure")

    def test_duplicate_head_is_failure(self):
        gh = Fake()
        original = gh.api
        def api(method, path, fields=None, paginate=True):
            code, data, headers = original(method, path, fields, paginate)
            if method == "GET" and "/commits/" in path and path.endswith("/pulls"):
                data.append({**gh.pr, "number": 8})
            return code, data, headers
        gh.api = api
        self.assertEqual(ci.evaluate(gh, 7, "a" * 40), "ambiguous_head")
        self.assertEqual(gh.updates[-1][1]["state"], "failure")

    def test_changed_head_is_rechecked(self):
        gh = Fake()
        def changed(*args):
            gh.pr["head"] = {"sha": "c" * 40}
            return "accepted"
        with patch.object(ci.gate, "activation", return_value=("b" * 40, "2026-01-02T00:00:00Z")), \
             patch.object(ci.gate, "check", side_effect=changed):
            with self.assertRaises(ValueError):
                ci.evaluate(gh, 7, "a" * 40)
        self.assertFalse(any(path.endswith("/" + "a" * 40) and fields["state"] == "success"
                             for path, fields in gh.updates))


if __name__ == "__main__":
    unittest.main()
