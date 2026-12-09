"""Tests for .github/scripts/main_audit.py (marker swarm:merge) and the workflow."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / ".github/scripts/main_audit.py"


class MainAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.fake = self.tmp / "gh"
        self.fake.mkdir()
        self.env = dict(os.environ, GH_FAKE_DIR=str(self.fake), GH_REPO="o/r",
                        PIG_AUDIT_RETRY_DELAY="0", PIG_AUDIT_PULLS_ATTEMPTS="1")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, key, data):
        (self.fake / f"{key}.json").write_text(json.dumps(data))

    def calls(self, key):
        log = self.fake / "calls.jsonl"
        rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return [r for r in rows if r["key"] == key]

    SHA, HEAD = "3" * 40, "9" * 40

    @classmethod
    def merged(cls, sha=None, number=1, labels=(), author="alice-agent"):
        return [{"number": number, "merged_at": "2026-12-10T10:00:00Z",
                 "merge_commit_sha": sha or cls.SHA, "base": {"ref": "main"},
                 "labels": [{"name": n} for n in labels], "user": {"login": author},
                 "head": {"sha": cls.HEAD}}]

    @classmethod
    def approval(cls, login="cl4uneck", commit=None, state="APPROVED"):
        return {"user": {"login": login}, "state": state, "commit_id": commit or cls.HEAD}

    def audit(self, pulls, comments, reviews=None, event_extra=None):
        event = {"before": "1" * 40, "after": "3" * 40, "forced": False,
                 "pusher": {"name": "alice"}, "commits": [], "head_commit": {"id": "3" * 40}}
        event.update(event_extra or {})
        (self.tmp / "event.json").write_text(json.dumps(event))
        self.put("compare", {"total_commits": 1, "commits": [{"sha": "3" * 40}]})
        self.put("commit-pulls", pulls)
        self.put("audit-comments", [comments])
        self.put("audit-reviews", [[self.approval()] if reviews is None else reviews])
        return subprocess.run([sys.executable, str(SCRIPT), str(self.tmp / "event.json")],
                              env=self.env, capture_output=True, text=True, encoding="utf-8")

    def marker(self, pr=1, sha=None, user="o-e-lytvynskyi", created="2026-12-10T10:00:05Z"):
        return {"body": f'<!-- swarm:merge {json.dumps({"pr": pr, "sha": sha or self.SHA})} -->',
                "user": {"login": user}, "created_at": created}

    def issue_text(self):
        return " ".join(self.calls("issue-create")[0]["args"])

    def test_clean_push(self):
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])

    def test_direct_commit_opens_issue_with_labels(self):
        out = self.audit([], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        args = self.calls("issue-create")[0]["args"]
        self.assertIn("guard-change", args)
        self.assertIn("prio:1", args)

    def test_merge_without_marker_opens_issue(self):
        out = self.audit(self.merged(), [{"body": "LGTM"}, self.marker(pr=99)])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("swarm:merge", self.issue_text())

    def test_marker_from_non_participant_or_before_merge_flags(self):
        out = self.audit(self.merged(), [self.marker(user="stranger")])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не участник", self.issue_text())
        self.tearDown()
        self.setUp()
        out = self.audit(self.merged(), [self.marker(created="2026-12-10T09:59:59Z")])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("раньше слияния", self.issue_text())

    def test_marker_sha_mismatch_flags(self):
        out = self.audit(self.merged(), [self.marker(sha="f" * 40)])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("merge_commit_sha", self.issue_text())

    def test_forged_marker_without_head_approval_flags(self):
        for reviews in ([], [self.approval(commit="8" * 40)],  # approval on another head
                        [self.approval(login="alice-agent")],  # the author approves himself
                        [self.approval(login="stranger")],  # not a participant
                        [self.approval(state="COMMENTED")], [self.approval(state="DISMISSED")]):
            with self.subTest(reviews=reviews):
                self.tearDown()
                self.setUp()
                out = self.audit(self.merged(), [self.marker()], reviews=reviews)
                self.assertEqual(out.returncode, 1, out.stderr)
                self.assertIn("нет одобрения APPROVED", self.issue_text())

    def test_history_import_merge_commits_pass(self):
        pulls = self.merged(sha="4" * 40, labels=["history-import"])
        out = self.audit(pulls, [self.marker(sha="4" * 40)])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_issue_creation_failure_is_loud_and_nonzero(self):
        (self.fake / "issue-create.error").write_text("HTTP 403")
        (self.fake / "issue-create-nolabels.error").write_text("HTTP 403")
        out = self.audit([], [])
        self.assertEqual(out.returncode, 2)
        self.assertIn("создание issue", out.stderr)
        self.assertIn("HTTP 403", out.stderr)

    def test_issue_falls_back_to_no_labels(self):
        (self.fake / "issue-create.error").write_text("label guard-change not found")
        out = self.audit([], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(len(self.calls("issue-create-nolabels")), 1)

    def test_api_error_exits_nonzero_with_message(self):
        (self.fake / "audit-reviews.error").write_text("HTTP 500")
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 2)
        self.assertIn("main-audit: ошибка", out.stderr)

    def test_workflow_uses_trusted_scripts_and_no_merge_py(self):
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.before", text)
        self.assertIn("swarm:merge", text)
        self.assertNotIn("tools/merge.py", text)

    def test_workflow_first_push_falls_back_to_pushed_scripts(self):
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("-f .github/scripts/main_audit.py", text)  # probe of the trusted commit
        self.assertIn("steps.probe.outputs.present != 'true'", text)
        self.assertIn("path: pushed", text)
        self.assertIn("steps.probe.outputs.present == 'true' && '.' || 'pushed'", text)
        self.assertIn("::warning::", text)  # the fallback is written to the log
        self.assertIn("docs/team", text)  # humans.txt travels with the scripts
        self.assertNotIn("tools/lib", text)  # main_audit.py is self-contained
        flat = " ".join(line.lstrip("# ") for line in text.splitlines())
        self.assertIn("NO server-side protection", flat)  # truth about CODEOWNERS
        self.assertNotIn("(CODEOWNERS)", text)

    def test_script_has_no_tools_lib_import(self):
        self.assertNotIn("tools/lib", SCRIPT.read_text(encoding="utf-8").split('"""', 2)[2])


if __name__ == "__main__":
    unittest.main()
