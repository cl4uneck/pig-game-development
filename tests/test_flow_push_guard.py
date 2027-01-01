"""Offline pre-push integration using a temporary repository and a synthetic renewal."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".githooks/pre-push"
URL = "git@github.com:cl4uneck/pig-game-development.git"
BRANCH = "task/73-synthetic"
REF = "refs/heads/" + BRANCH
DOUBLE = """
import json, os, sys
from pathlib import Path
assert sys.argv[1:] == ['renew','--input',os.environ['FLOW_LEASE_FILE']]
assert json.loads(Path(sys.argv[3]).read_text()) == {'id':os.environ.get('SYNTHETIC_ID','DEMO'),'fence':3}
Path(os.environ['RENEWED']).touch()
print(os.environ['RESPONSE'])
sys.exit(int(os.environ.get('FAIL',0)))
"""


class FlowPushGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.main = self.root / "main"
        self.main.mkdir()
        self.work = self.root / "work"
        self.lfs = self.root / "lfs"
        self.renewed = self.root / "renewed"
        self.lease = self.root / "receipt.json"
        self.lease.write_text('{"id":"DEMO","fence":3}')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "FLOW_", "T3_"))}
        self.env.update(HOME=str(self.root), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        FLOW_LEASE_FILE=str(self.lease), RENEWED=str(self.renewed),
                        GIT_AUTHOR_NAME="Synthetic", GIT_AUTHOR_EMAIL="test@example.invalid",
                        GIT_COMMITTER_NAME="Synthetic", GIT_COMMITTER_EMAIL="test@example.invalid")
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", URL)
        self.git("commit", "-q", "--allow-empty", "-m", "Before adoption")
        self.legacy = self.git("rev-parse", "HEAD")
        (self.main / ".orchestration").mkdir()
        (self.main / ".orchestration/team.json").write_text("{}")
        (self.main / "tools").mkdir()
        shutil.copy(ROOT / "tools/flow_push_guard.py", self.main / "tools")
        (self.main / "tools/flow.py").write_text(DOUBLE)
        self.git("add", ".")
        self.git("commit", "-qm", "Adopt Flow")
        self.base = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.git("worktree", "add", "-q", "-b", BRANCH, str(self.work))
        # The candidate must never be used to attest its own lease.
        (self.work / "tools/flow.py").write_text("raise SystemExit(88)")
        (self.work / "tools/flow_push_guard.py").write_text("raise SystemExit(99)")
        self.git("commit", "-qam", "Synthetic task change", cwd=self.work)
        self.head = self.git("rev-parse", "HEAD", cwd=self.work)
        self.update = f"{REF} {self.head} {REF} {self.base}\n"
        self.actor = "member"
        self.task = dict(id="DEMO", fence=3, owner=self.actor, number=73, branch=BRANCH,
                         baseSha=self.base, status="working", handoffRequired=False, expiresAt=4102444800000)
        stub = self.root / "git-lfs"
        stub.write_bytes(b'#!/bin/sh\ncat >"$LFS_CAPTURE"\n')
        stub.chmod(0o755)
        self.env.update(PATH=str(self.root) + os.pathsep + self.env["PATH"], GIT_EXEC_PATH=str(self.root),
                        LFS_CAPTURE=str(self.lfs))

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.main, env=self.env, check=True,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()

    def check_push(self, ok=False, *, lines=None, cwd=None, remote="origin", url=URL, renew=False, **change):
        self.lfs.unlink(missing_ok=True)
        self.renewed.unlink(missing_ok=True)
        data = dict(ok=True, command="coordinate", project="pig-game-development", op="renew",
                    actor=self.actor, task={**self.task, **change})
        env = dict(self.env, RESPONSE=json.dumps(data))
        lines = self.update if lines is None else lines
        # Git writes LF-delimited records even on Windows. Text mode adds CR to the old SHA.
        proc = subprocess.run(["sh", str(HOOK), remote, url], cwd=cwd or self.work, env=env,
                              input=lines.encode(), capture_output=True, timeout=20)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        self.assertEqual(self.renewed.exists(), renew, proc.stderr)
        self.assertEqual(self.lfs.exists(), ok, proc.stderr)
        if ok:
            self.assertEqual(self.lfs.read_bytes(), lines.encode())

    def test_accept_current_lease_and_forward_exact_input(self):
        self.check_push(ok=True, renew=True)
        self.check_push(ok=True, renew=True, status="rework", lines=self.update.replace(REF, "HEAD", 1))

    def test_task_update_must_be_single_and_fast_forward(self):
        self.check_push(ok=True, renew=True, lines=self.update.replace(self.base, "0" * 40))
        self.check_push(lines=self.update + self.update.replace(REF, "refs/heads/feature"))
        self.git("commit", "-qm", "Diverged", "--allow-empty")
        self.check_push(lines=self.update.replace(self.base, self.git("rev-parse", "HEAD")))

    def test_opaque_task_id_must_match_renewal(self):
        self.env["SYNTHETIC_ID"] = key = "TÉST-7/A+B"
        self.lease.write_text(json.dumps({"id": key, "fence": 3}))
        self.check_push(ok=True, renew=True, id=key)
        self.check_push(renew=True, id="TEST-7/A+B")
        for invalid in ("A/../B", "A//B", "/A", "A$(echo B)", "A\nB"):
            self.lease.write_text(json.dumps({"id": invalid, "fence": 3}))
            self.check_push()

    def test_adoption_depends_on_tracking_baseline(self):
        self.git("update-ref", "refs/remotes/origin/main", self.legacy)
        self.env.pop("FLOW_LEASE_FILE")
        self.check_push(ok=True)
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.check_push()
        self.check_push(ok=True, lines=self.update.replace(REF, "refs/heads/feature/demo"))

    def test_authority_branch_head_and_linked_tree(self):
        self.check_push(remote="fork")
        self.check_push(url=URL + ".invalid")
        self.check_push(lines=self.update.replace(self.head, self.base))
        self.check_push(lines=self.update.replace(REF, REF + "-wrong", 1))
        self.check_push(lines=self.update.replace(REF, REF + "-wrong"))
        self.check_push(lines=self.update * 2)
        self.check_push(lines=f"(delete) {'0'*40} {REF} {self.head}\n")
        self.git("switch", "--detach", "-q", cwd=self.work)
        self.check_push()
        self.git("switch", "-q", BRANCH)
        self.check_push(cwd=self.main)

    def test_missing_malformed_and_repository_receipts(self):
        self.env.pop("FLOW_LEASE_FILE")
        self.check_push()
        self.env["FLOW_LEASE_FILE"] = str(self.lease)
        for value in ('{}', '{"id":"DEMO","fence":true}', '{"id":"DEMO","fence":3,"fence":3}',
                      '{"id":"DEMO","fence":3,"op":"next"}', '[]'):
            self.lease.write_text(value)
            self.check_push()
        for directory in (self.work, self.main):
            local = directory / "receipt.json"
            local.write_text('{"id":"DEMO","fence":3}')
            self.env["FLOW_LEASE_FILE"] = str(local)
            self.check_push()

    def test_mismatched_or_stale_server_receipt(self):
        for changes in (dict(id="OTHER"), dict(fence=4), dict(owner="other"), dict(number=74),
                        dict(branch=BRANCH + "-other"), dict(status="review"), dict(expiresAt=1),
                        dict(handoffRequired=True), dict(baseSha="a" * 40)):
            with self.subTest(changes=changes):
                self.check_push(renew=True, **changes)

    def test_unavailable_coordinator_is_not_an_approval(self):
        self.env["FAIL"] = "1"
        self.check_push(renew=True)
