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

    @staticmethod
    def merged(sha, number=1, labels=()):
        return [{"number": number, "merged_at": "2026-12-10T10:00:00Z", "merge_commit_sha": sha,
                 "base": {"ref": "main"}, "labels": [{"name": n} for n in labels]}]

    def audit(self, pulls, comments):
        event = {"before": "1" * 40, "after": "3" * 40, "forced": False,
                 "pusher": {"name": "alice"}, "commits": [], "head_commit": {"id": "3" * 40}}
        (self.tmp / "event.json").write_text(json.dumps(event))
        self.put("compare", {"total_commits": 1, "commits": [{"sha": "3" * 40}]})
        self.put("commit-pulls", pulls)
        self.put("audit-comments", [comments])
        return subprocess.run([sys.executable, str(SCRIPT), str(self.tmp / "event.json")],
                              env=self.env, capture_output=True, text=True, encoding="utf-8")

    @staticmethod
    def marker(pr=1):
        return {"body": f'<!-- swarm:merge {json.dumps({"pr": pr, "sha": "3" * 40})} -->'}

    def test_clean_push(self):
        out = self.audit(self.merged("3" * 40), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])

    def test_direct_commit_opens_issue_with_labels(self):
        out = self.audit([], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        args = self.calls("issue-create")[0]["args"]
        self.assertIn("guard-change", args)
        self.assertIn("prio:1", args)

    def test_merge_without_marker_opens_issue(self):
        out = self.audit(self.merged("3" * 40), [{"body": "LGTM"}, self.marker(pr=99)])
        self.assertEqual(out.returncode, 1)
        self.assertIn("swarm:merge", " ".join(self.calls("issue-create")[0]["args"]))

    def test_history_import_merge_commits_pass(self):
        out = self.audit(self.merged("4" * 40, labels=["history-import"]), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_workflow_uses_trusted_scripts_and_no_merge_py(self):
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.before", text)
        self.assertIn("swarm:merge", text)
        self.assertNotIn("tools/merge.py", text)


if __name__ == "__main__":
    unittest.main()
