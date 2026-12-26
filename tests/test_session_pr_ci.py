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
        self.statuses = []
        self.pr = {"number": 7, "state": "open", "head": {"sha": "a" * 40},
                   "base": {"ref": "main"}, "user": {"login": "alice", "type": "User"},
                   "body": "body", "created_at": "2026-01-03T00:00:00Z", "updated_at": "now"}

    def api(self, method, path, fields=None, paginate=True):
        if method == "POST":
            self.updates.append((path, fields))
            self.statuses.insert(0, fields)
            return 201, {}, {}
        if path.endswith("/statuses"):
            return 200, self.statuses, {}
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
    def test_unreadable_team_finishes_pending_status(self):
        gh = Fake()
        gh.pr["body"] = "Relay-Author: Other"
        with patch.object(ci.gate, "activation", return_value=("b" * 40, "2026-01-02T00:00:00Z")), \
                patch.object(ci.gate, "load_humans", side_effect=OSError):
            self.assertEqual(ci.evaluate(gh, 7, "a" * 40), "publication_unavailable")
        self.assertEqual([fields["state"] for _, fields in gh.updates], ["pending", "failure"])

    def test_dispatch_selects_relay_and_invalid_author_fails_status(self):
        gh = Fake()
        sid = "2026-01-03_other_M1_abcdef"
        gh.pr["body"] = f"Session-ID: {sid}\nRelay-Author: Other"
        event = {"action": "session-log-published", "client_payload": {"session_id": sid}}
        self.assertEqual(ci.discover(gh, "repository_dispatch", event), [{"number": 7, "sha": "a" * 40}])
        with patch.object(ci.gate, "activation", return_value=("b" * 40, "2026-01-02T00:00:00Z")), \
                patch.object(ci.gate, "load_humans", return_value={"alice"}):
            self.assertEqual(ci.evaluate(gh, 7, "a" * 40), "invalid_relay_author")
        self.assertEqual(gh.updates[-1][1]["state"], "failure")
        self.assertIn("distinct team members", gh.updates[-1][1]["description"])

    def test_workflow_run_uses_current_pr_and_deduplicates_numbers(self):
        gh = Fake()
        run = {"event": "pull_request", "head_sha": "a" * 40,
               "pull_requests": [{"number": 7}, {"number": 7, "base": {"ref": "main"}},
                                 {"number": 8, "base": {"ref": "release"}}]}
        with patch.object(gh, "api", wraps=gh.api) as api:
            self.assertEqual(ci.discover(gh, "workflow_run", {"workflow_run": run}),
                             [{"number": 7, "sha": "a" * 40}])
            api.assert_called_once_with("GET", f"repos/{ci.REPO}/pulls/7", None, False)

    def test_workflow_run_fork_resolves_head_and_rechecks_pr(self):
        gh = Fake()
        sha = "a" * 40
        run = {"event": "pull_request", "head_sha": sha, "pull_requests": []}
        with patch.object(gh, "api", wraps=gh.api) as api:
            self.assertEqual(ci.discover(gh, "workflow_run", {"workflow_run": run}),
                             [{"number": 7, "sha": sha}])
            api.assert_any_call("GET", f"repos/{ci.REPO}/commits/{sha}/pulls", None, True)
            api.assert_any_call("GET", f"repos/{ci.REPO}/pulls/7", None, False)
        gh.pr["head"]["sha"] = "b" * 40
        self.assertEqual(ci.discover(gh, "workflow_run", {"workflow_run": run}), [])

    def test_workflow_run_ignores_non_pr_and_invalid_sha_before_lookup(self):
        gh = Fake()
        with patch.object(gh, "api") as api:
            for run in ({"event": "push", "head_sha": "a" * 40, "pull_requests": [{"number": 7}]},
                        {"event": "pull_request", "pull_requests": [{"number": 7}]},
                        {"event": "pull_request", "head_sha": "0" * 40},
                        {"event": "pull_request", "head_sha": "z" * 40},
                        {"event": "pull_request", "head_sha": "../pulls/7"}):
                with self.subTest(run=run):
                    self.assertEqual(ci.discover(gh, "workflow_run", {"workflow_run": run}), [])
            api.assert_not_called()

    def test_workflow_run_rejects_closed_retargeted_or_changed_pr(self):
        run = {"event": "pull_request", "head_sha": "a" * 40, "pull_requests": [{"number": 7}]}
        for change in ({"state": "closed"}, {"base": {"ref": "other"}}, {"head": {"sha": "b" * 40}}):
            with self.subTest(change=change):
                gh = Fake()
                gh.pr.update(change)
                self.assertEqual(ci.discover(gh, "workflow_run", {"workflow_run": run}), [])

    def test_workflow_run_invalid_pr_number_or_api_head_fails_closed(self):
        gh = Fake()
        gh.pr["head"]["sha"] = "invalid"
        for number in (True, -1, "7", 7):
            run = {"event": "pull_request", "head_sha": "a" * 40, "pull_requests": [{"number": number}]}
            with self.subTest(number=number), self.assertRaises(ValueError):
                ci.discover(gh, "workflow_run", {"workflow_run": run})

    def test_events(self):
        gh = Fake()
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
            self.assertEqual(ci.discover(gh, trigger, {}), expected)
        with self.assertRaises(ValueError):
            ci.discover(gh, "push", {"ref": "refs/heads/session-logs", "before": "0" * 40, "after": "c" * 40})

    def test_edit_uses_only_valid_number_and_current_open_main_pr(self):
        gh = Fake()
        event = {"action": "edited", "number": 7, "pull_request": {"head": {"sha": "b" * 40}}}
        with patch.object(gh, "api", wraps=gh.api) as api:
            self.assertEqual(ci.discover(gh, "pull_request_target", event), [{"number": 7, "sha": "a" * 40}])
            api.assert_called_once_with("GET", f"repos/{ci.REPO}/pulls/7", None, False)
        with patch.object(gh, "api") as api:
            for change in ({"action": "opened"}, {"number": True}, {"number": 0}, {"number": "../7"}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    ci.discover(gh, "pull_request_target", {**event, **change})
            api.assert_not_called()
        for change in ({"base": {"ref": "other"}}, {"state": "closed"}):
            gh = Fake()
            gh.pr.update(change)
            self.assertEqual(ci.discover(gh, "pull_request_target", event), [])

    def evaluate_event(self, gh, trigger, event):
        sha = gh.pr["head"]["sha"]
        self.assertEqual(ci.discover(gh, trigger, event), [{"number": 7, "sha": sha}])
        with patch.dict(os.environ, GITHUB_EVENT_NAME=trigger), patch.object(ci.lib, "GitHub", return_value=gh), \
                patch.object(sys, "argv", ["ci", "evaluate", "7", sha]), patch("builtins.print"):
            ci.main()

    def test_replaced_or_removed_session_revokes_success_on_same_head(self):
        sid = "2026-01-03_alice_M1_abcdef"
        events = {
            "pull_request_target": {"action": "edited", "number": 7},
            "schedule": {},
            "workflow_dispatch": {},
            "repository_dispatch": {"action": "session-log-published", "client_payload": {"session_id": sid}},
            "push": {"ref": "refs/heads/main", "before": "b" * 40, "after": "c" * 40},
        }
        log = {"contributor": "alice", "finished_at": "2026-01-03T01:00:00Z"}
        with patch.object(ci.gate, "activation", return_value=("b" * 40, "2026-01-02T00:00:00Z")), \
                patch.object(ci.gate, "_session_head", return_value=None), \
                patch.object(ci.gate, "_publication", side_effect=lambda *args: b"log" if args[-1] == sid else None), \
                patch.object(ci.gate.validator, "validate_publication", return_value=log):
            for trigger, event in events.items():
                for body, reason in (("Session-ID: 2026-01-03_alice_M1_123456", "missing_publication"),
                                     ("", "missing_session")):
                    with self.subTest(trigger=trigger, body=body):
                        gh = Fake()
                        gh.pr["body"] = "Session-ID: " + sid
                        sha = gh.pr["head"]["sha"]
                        self.assertEqual(ci.evaluate(gh, 7, sha), "accepted")
                        self.assertEqual(gh.statuses[0]["state"], "success")
                        gh.pr["body"] = body
                        self.evaluate_event(gh, trigger, event)
                        self.assertEqual(gh.statuses[0]["state"], "failure")
                        self.assertEqual(gh.statuses[0]["description"], reason)
                        self.assertTrue(gh.updates[-1][0].endswith("/" + sha))
                        if trigger == "pull_request_target":
                            self.assertEqual(gh.statuses[1]["state"], "pending")

    def test_reconciliation_does_not_repeat_unchanged_status(self):
        gh = Fake()
        gh.statuses = [{"context": "session publication", "state": "failure", "description": "missing_publication"}]
        with patch.object(ci.gate, "activation", return_value=("b" * 40, "2026-01-02T00:00:00Z")), \
                patch.object(ci.gate, "check", side_effect=["missing_publication", "accepted", "accepted"]):
            ci.evaluate(gh, 7, "a" * 40, reconcile=True)
            self.assertFalse(gh.updates)
            ci.evaluate(gh, 7, "a" * 40, reconcile=True)
            ci.evaluate(gh, 7, "a" * 40, reconcile=True)
            self.assertEqual([x["state"] for _, x in gh.updates], ["success"])

    def test_workflow_uses_only_main_checkout(self):
        text = (Path(__file__).resolve().parents[1] / ".github/workflows/session-publication.yml").read_text(encoding="utf-8")
        for trigger in ('workflow_run:\n    workflows: ["checks"]\n    types: [completed]',
                        'pull_request_target:\n    branches: [main]\n    types: [edited]',
                        'push:\n    branches: [main]\n    paths: ["logs/sessions/**"]',
                        "repository_dispatch:\n    types: [session-log-published]",
                        "workflow_dispatch:", 'schedule:\n    - cron: "7,22,37,52 * * * *"'):
            self.assertIn(trigger, text)
        self.assertNotIn("pull_request:", text)
        header, jobs = text.split("\njobs:\n")
        self.assertIn("\npermissions: {}\n", header)
        discover, evaluate = jobs.split("\n  evaluate:\n")
        self.assertTrue(discover.startswith("  discover:\n"))
        for job, access in ((discover, "read"), (evaluate, "write")):
            self.assertEqual(job.count("permissions:"), 1)
            self.assertIn("    permissions:\n      contents: read\n      pull-requests: read\n"
                          f"      statuses: {access}\n    runs-on:", job)
            self.assertEqual(job.count("actions/checkout@"), 1)
            self.assertEqual(job.count("ref:"), 1)
            self.assertIn("          ref: main\n          fetch-depth: 1\n"
                          "          persist-credentials: false\n", job)
        self.assertNotIn("github.event.", text)
        self.assertNotIn("github.head_ref", text)
        self.assertNotIn("download-artifact", text)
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
