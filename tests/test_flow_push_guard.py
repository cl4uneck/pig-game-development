"""Offline pre-push integration using a temporary repository and a synthetic renewal."""
import hashlib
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
MIRROR = "pig-git@51.170.177.224:/srv/pig-mirror/repos/pig-game-development"
BRANCH = "task/73-synthetic"
REF = "refs/heads/" + BRANCH
DOUBLE = """
import json, os, sys
from pathlib import Path
if 'PIG_RELAY_PUBLISH_DIR' in os.environ:
    assert sys.argv[1:] == ['list']
else:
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
        self.git("remote", "add", "pig-vps", MIRROR)
        self.git("commit", "-q", "--allow-empty", "-m", "Before adoption")
        self.legacy = self.git("rev-parse", "HEAD")
        (self.main / ".orchestration").mkdir()
        (self.main / ".orchestration/team.json").write_text("{}")
        (self.main / "tools").mkdir()
        shutil.copy(ROOT / "tools/flow_push_guard.py", self.main / "tools")
        shutil.copy(ROOT / "tools/relay_fields.py", self.main / "tools")
        (self.main / "docs/team").mkdir(parents=True)
        (self.main / "docs/team/humans.txt").write_text("member\npublisher # integrator\n")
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
                              capture_output=True, text=True).stdout.strip()

    def check_push(self, ok=False, *, lines=None, cwd=None, remote="origin", url=URL, renew=False, **change):
        self.lfs.unlink(missing_ok=True)
        self.renewed.unlink(missing_ok=True)
        data = dict(ok=True, command="coordinate", project="pig-game-development", op="renew",
                    actor=self.actor, task={**self.task, **change})
        if "PIG_RELAY_PUBLISH_DIR" in self.env:
            data.update(op="list", active=True, tasks=[data.pop("task")])
        env = dict(self.env, RESPONSE=json.dumps(data))
        lines = self.update if lines is None else lines
        # Git writes LF-delimited records even on Windows. Text mode adds CR to the old SHA.
        proc = subprocess.run(["sh", str(HOOK), remote, url], cwd=cwd or self.work, env=env,
                              input=lines.encode(), capture_output=True, timeout=20)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        self.assertEqual(self.renewed.exists(), renew, proc.stderr)
        self.assertEqual(self.lfs.exists(), ok and remote != "pig-vps", proc.stderr)
        if self.lfs.exists():
            self.assertEqual(self.lfs.read_bytes(), lines.encode())

    def test_accept_current_lease_and_forward_exact_input(self):
        self.check_push(ok=True, renew=True)
        self.check_push(ok=True, renew=True, status="rework", lines=self.update.replace(REF, "HEAD", 1))

    def test_mirror_only_accepts_official_endpoint_and_a_live_lease(self):
        for url in (MIRROR, "ssh://" + MIRROR.replace(":/", "/")):
            for suffix in ("", ".git"):
                self.git("remote", "set-url", "pig-vps", url + suffix)
                self.check_push(ok=True, renew=True, remote="pig-vps", url=url + suffix)
        self.check_push(renew=True, remote="pig-vps", url=url + suffix, owner="other")
        self.check_push(remote="pig-vps", url=url + suffix, lines=self.update.replace(REF, "refs/heads/main"))
        self.git("remote", "set-url", "pig-vps", MIRROR + ".evil")
        self.check_push(remote="pig-vps", url=MIRROR + ".evil")

    def test_mirror_origin_renews_without_lfs_and_rejects_untrusted_sources(self):
        for host in ("51.170.177.224", "pig-vps"):
            url = MIRROR.replace("51.170.177.224", host) + ".git"
            for remote in ("origin", "pig-vps"):
                self.git("remote", "set-url", remote, url)
            self.check_push(ok=True, renew=True, remote="pig-vps", url=url)
            self.check_push(renew=True, remote="pig-vps", url=url, expiresAt=1)
        for bad in (url + ".evil", url.replace("pig-vps", "other"), url.replace("development", "base")):
            self.git("remote", "set-url", "origin", bad)
            self.check_push(remote="pig-vps", url=url)
        self.git("remote", "set-url", "origin", url)
        self.git("remote", "add", "fork", url)
        self.check_push(remote="fork", url=url)
        self.git("update-ref", "refs/remotes/origin/main", self.legacy)
        self.check_push(remote="pig-vps", url=url)

    def test_mirror_rejects_other_refs_mixed_push_and_rewritten_history(self):
        self.git("remote", "set-url", "origin", MIRROR)
        self.check_push(ok=True, renew=True, remote="pig-vps", url=MIRROR,
                        lines=self.update.replace(self.base, self.head))
        for lines in ("", self.update * 2, self.update.replace(REF, "refs/heads/a/b"),
                      self.update.replace(REF, REF + "/nested")):
            with self.subTest(lines=lines):
                self.check_push(remote="pig-vps", url=MIRROR, lines=lines)
        for ref in ("refs/heads/main", "refs/heads/gh/task/73", "refs/tags/v1"):
            other = self.update.replace(REF, ref)
            for lines in (other, self.update + other):
                self.check_push(remote="pig-vps", url=MIRROR, lines=lines)
        self.git("commit", "-qm", "Diverged", "--allow-empty")
        old = self.git("rev-parse", "HEAD")
        self.check_push(remote="pig-vps", url=MIRROR, lines=self.update.replace(self.base, old))
        self.check_push(ok=True, renew=True, remote="pig-vps", url=MIRROR,
                        lines=self.update.replace(self.base, "0" * 40))

    def test_base_mirror_uses_matching_repo_without_development_flow(self):
        self.git("update-ref", "refs/remotes/origin/main", self.legacy)
        for host in ("51.170.177.224", "pig-vps"):
            url = MIRROR.replace("51.170.177.224", host).replace("development", "base") + ".git"
            self.git("remote", "set-url", "pig-vps", url)
            self.check_push(remote="pig-vps", url=url)
            self.git("remote", "set-url", "origin", url)
            self.check_push(ok=True, remote="pig-vps", url=url)
            self.git("remote", "set-url", "origin", URL)

    def prepare_relay(self):
        self.actor = "publisher"
        self.env.pop("FLOW_LEASE_FILE")
        self.env["PIG_RELAY_PUBLISH_DIR"] = str(self.root)
        self.git("update-ref", "refs/relay/" + BRANCH, self.head)
        self.update = self.update.replace(REF, "refs/relay/" + BRANCH, 1)
        fields = ["DEMO", 3, BRANCH, self.head, "member"]
        binding = hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()
        self.manifest = dict(repo="dev", branch=BRANCH, head_sha=self.head, author_handle="Member",
                             assignment=binding)
        (self.root / "manifest.json").write_text(json.dumps(self.manifest))
        (self.root / "PR_BODY.md").write_text("Relay-Author: MEMBER\n")

    def test_relay_uses_read_only_flow_and_is_bound_to_one_ref(self):
        self.prepare_relay()
        self.check_push(ok=True, cwd=self.main)
        self.check_push(ok=True, status="rework", sha=self.base)
        for lines in (self.update * 2, self.update.replace(self.head, self.base),
                      self.update.replace("refs/relay/", "refs/heads/"),
                      self.update.replace(REF, "refs/heads/main"), self.update.replace(REF, "refs/heads/feature"),
                      f"(delete) {'0' * 40} {REF} {self.head}\n"):
            with self.subTest(lines=lines):
                self.check_push(lines=lines)
        self.check_push(remote="pig-vps", url=MIRROR)
        self.git("update-ref", "refs/relay/" + BRANCH, self.base)
        self.check_push()

    def test_relay_hook_requires_write_lease_even_for_matching_submitted_head(self):
        self.prepare_relay()
        for status in ("submitted", "review"):
            for expires in (0, self.task["expiresAt"]):
                with self.subTest(status=status, expires=expires):
                    self.check_push(status=status, pr=123, sha=self.head, expiresAt=expires)
        for status in ("working", "rework"):
            for expires in (0, 1):
                with self.subTest(status=status, expires=expires):
                    self.check_push(status=status, expiresAt=expires)

    def test_relay_via_named_github_remote_uses_its_tracked_main_and_lfs(self):
        self.prepare_relay()
        self.git("remote", "set-url", "origin", MIRROR)
        self.git("update-ref", "refs/remotes/origin/main", self.legacy)
        self.git("remote", "add", "github", URL)
        self.git("update-ref", "refs/remotes/github/main", self.base)
        self.check_push(ok=True, remote="github")
        self.git("remote", "set-url", "github", URL + ".evil")
        self.check_push(remote="github", url=URL + ".evil")

    def test_relay_requires_distinct_humans_and_matching_manifest(self):
        self.prepare_relay()
        (self.work / "docs/team/humans.txt").write_text("member\noutsider\npublisher\n")
        for self.actor in ("MEMBER", "outsider"):
            self.check_push()
        self.actor = "publisher"
        for changes in (dict(repo="base"), dict(branch="task/73-other"), dict(head_sha=self.base),
                        dict(author_handle="outsider"), dict(assignment=None)):
            (self.root / "manifest.json").write_text(json.dumps({**self.manifest, **changes}))
            self.check_push()
        (self.root / "manifest.json").write_text(json.dumps(self.manifest))
        (self.root / "PR_BODY.md").write_text("Relay-Author: publisher\n")
        self.check_push()

    def test_same_head_retry_still_requires_the_original_generation(self):
        self.prepare_relay()
        self.update = self.update.replace(self.base, self.head)
        self.check_push(ok=True)
        for change in (dict(fence=4), dict(fence=True), dict(fence=0), dict(fence=-1), dict(id="other")):
            with self.subTest(change=change):
                self.check_push(**change)
        del self.task["fence"]
        self.check_push()

    def test_relay_requires_live_matching_flow_task(self):
        self.prepare_relay()
        for changes in (dict(owner="other"), dict(branch="task/73-other"), dict(number=42),
                        dict(status="done"), dict(status="review", sha=self.base), dict(expiresAt=1),
                        dict(handoffRequired=True), dict(baseSha="b" * 40)):
            with self.subTest(changes=changes):
                self.check_push(**changes)
        self.env["FAIL"] = "1"
        self.check_push()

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
