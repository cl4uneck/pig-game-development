import sys
sys.dont_write_bytecode = True
import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from tools import swarm_snapshot as snap
from tools import swarm_queue as queue
from tools import swarm_rules as rules


CFG = snap.lib.load_config()
CFG.update(queue_repo="org/repo", repos={"dev": "org/repo"}, required_checks={"org/repo": ["ci"]})


class FakeRunner:
    def __init__(self):
        self.sha = "head1"
        self.base = "base1"
        self.state = "success"
        self.fail = False
        self.calls = []

    def __call__(self, args, input_text, timeout):
        self.calls.append((args, timeout))
        if self.fail:
            raise subprocess.TimeoutExpired("gh", timeout)
        if args[:2] == ["pr", "view"]:
            data = {"headRefOid": self.sha, "mergeable": "MERGEABLE"}
            if "commits" in args[-1]:
                data["commits"] = ([{"oid": "earlier", "authors": [{"login": "reviewer"}]}] if self.base == "base2" else []) + [{"oid": self.sha, "authors": [{"login": "author"}], "committedDate": "2026-01-01T00:00:00Z"}]
            return 0, json.dumps(data), ""
        path = urlsplit(args[-1]).path
        if path.endswith("/issues"):
            data = []
        elif path.endswith("/pulls"):
            data = [{"number": 1, "title": "PR", "user": {"login": "author"}, "head": {"sha": self.sha, "ref": "branch"}, "base": {"sha": self.base, "ref": "main"}}]
        elif path.endswith("/files"):
            data = [{"filename": self.sha + ".txt"}]
        elif path.endswith("/reviews"):
            data = [{"user": {"login": "reviewer"}, "state": "APPROVED", "commit_id": self.sha, "submitted_at": "2026-01-01T00:00:00Z"}]
        elif path.endswith("/activity") or "matching-refs" in path:
            data = []
        elif path.endswith("/check-runs"):
            data = {"check_runs": [{"name": "ci", "status": "completed", "conclusion": self.state}], "total_count": 1}
        elif path.endswith("/status"):
            data = {"state": self.state}
        else:
            raise AssertionError(path)
        return 0, "HTTP/1.1 200 OK\r\n\r\n" + json.dumps(data), ""


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "cache.json"
        self.runner = FakeRunner()
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def poll(self, *args):
        return snap.run(["poll-fast", "--cache-path", str(self.path), "--ttl", "30", "--timeout", "2", *args], runner=self.runner, cfg=CFG, clock=lambda: self.now)

    def test_cold_warm_expired_and_changed_head(self):
        code, cold = self.poll()
        self.assertEqual(code, 0)
        cold_calls = cold["gh_calls"]
        self.assertEqual(cold_calls, 9)
        self.assertTrue(all(timeout == 2 for _, timeout in self.runner.calls))
        self.assertTrue(self.path.is_file())
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])
        self.now += timedelta(seconds=1)
        code, warm = self.poll()
        self.assertEqual((code, warm["gh_calls"], warm["cache_hits"]), (0, 0, 1))
        self.assertEqual(warm["prs"][0]["checks"]["passed"], ["ci"])
        self.now += timedelta(seconds=31)
        self.runner.state = "failure"
        code, refreshed = self.poll()
        self.assertEqual(code, 0)
        self.assertEqual(refreshed["gh_calls"], 8)
        self.assertEqual(refreshed["cache_hits"], 2)
        self.assertEqual(refreshed["prs"][0]["checks"]["state"], "failure")
        self.assertEqual(refreshed["prs"][0]["checks"]["passed"], [])
        self.assertEqual(refreshed["prs"][0]["files"], ["head1.txt"])
        self.now += timedelta(seconds=31)
        self.runner.sha = "head2"
        code, changed = self.poll()
        self.assertEqual((code, changed["gh_calls"], changed["cache_hits"]), (0, cold_calls, 0))
        self.assertEqual(changed["prs"][0]["files"], ["head2.txt"])

    def test_stale_and_no_cache(self):
        self.assertEqual(self.poll()[0], 0)
        self.now += timedelta(seconds=31)
        self.runner.fail = True
        code, stale = self.poll()
        self.assertEqual(code, 0)
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["stale_reason"], "timeout")
        self.assertEqual(stale["cache_age_seconds"], 31)
        self.path.unlink()
        self.assertEqual(self.poll()[0], 2)

    def test_changed_base_refreshes_commit_authors_and_approval(self):
        code, cold = self.poll()
        self.assertEqual(code, 0)
        self.assertEqual(cold["prs"][0]["commit_authors"], ["author"])
        self.assertEqual(rules.approved_by(cold["prs"][0], ["reviewer"]), ["reviewer"])
        self.now += timedelta(seconds=31)
        self.runner.base = "base2"
        code, refreshed = self.poll()
        self.assertEqual(code, 0)
        self.assertEqual(refreshed["prs"][0]["commit_authors"], ["reviewer", "author"])
        self.assertEqual(rules.approved_by(refreshed["prs"][0], ["reviewer"]), [])
        self.assertEqual(refreshed["cache_hits"], 0)

    def test_output_compatible_with_queue(self):
        out = Path(self.tmp.name) / "snapshot.json"
        code, summary = self.poll("--out", str(out))
        self.assertEqual(code, 0)
        self.assertEqual(summary["out"], str(out))
        for cmd in ("review-queue", "merge-queue", "next", "depth"):
            args = [cmd, "--snapshot", str(out)]
            if cmd != "depth":
                args += ["--handle", "tester"]
            code, result = queue.run(args, cfg=CFG)
            self.assertEqual(code, 0, (cmd, result))


if __name__ == "__main__":
    unittest.main()
