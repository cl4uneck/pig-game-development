import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import log_session  # noqa: E402


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


class TestCompactLog(unittest.TestCase):
    def test_compact_write_preserves_daily_objects(self):
        data = {"t3": {"snapshot": {"daily": [{"day": "2026-01-01", "through": "2026-01-31", "turns": 3}]}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            log_session.atomic_write_json(path, data, compact=True)
            self.assertEqual(path.read_bytes(), (json.dumps(data, separators=(",", ":")) + "\n").encode())


class TestInitWorktree(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pig_test_logwt_")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        bare = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        self.clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(bare), str(self.clone)], check=True, capture_output=True)
        git(self.clone, "config", "user.email", "t@t")
        git(self.clone, "config", "user.name", "t")
        git(self.clone, "checkout", "-q", "-B", "main")
        (self.clone / "README.md").write_text("x\n")
        git(self.clone, "add", ".")
        git(self.clone, "commit", "-q", "-m", "init")
        git(self.clone, "push", "-q", "-u", "origin", "main")
        self.wts = self.tmp / "wts"

    def finished(self, suffix):
        sid = f"2026-12-13_c_M1_{suffix}"
        log = self.tmp / "logs/sessions" / (sid + ".json")
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_bytes(json.dumps(dict(schema_version=2, session_id=sid, date="2026-12-13",
                                        contributor="c", milestone="M1", swarm={"stop_reason": "done"},
                                        started_at="2026-12-13T00:00:00+00:00",
                                        finished_at="2026-12-13T01:00:00+00:00",
                                        t3={"status": "not_installed"})).encode())
        return log

    @patch.object(log_session, "check_origin")  # local bare fixture, URLs tested in test_guard_main
    def test_publish_race_retry_and_idempotence(self, _origin):
        first, other = self.finished("first"), self.finished("other")
        original = git(self.clone, "rev-parse", "HEAD")
        run = subprocess.run
        pushes = []

        def race(cmd, *args, **kwargs):
            if cmd[:2] == ["git", "push"]:
                pushes.append(cmd)
                if len(pushes) == 1:
                    log_session.publish(self.clone, other)
            return run(cmd, *args, **kwargs)

        with patch.object(subprocess, "run", race):
            self.assertFalse(log_session.publish(self.clone, first)["already_published"])
            self.assertTrue(log_session.publish(self.clone, first)["already_published"])
        self.assertEqual(pushes, [["git", "push", "origin", "HEAD:refs/heads/main"]] * 3)
        self.assertEqual(git(self.clone, "rev-list", "--count", "HEAD..origin/main"), "2")
        self.assertEqual(git(self.clone, "rev-parse", "HEAD"), original)
        self.assertEqual(git(self.clone, "status", "--porcelain"), "")
        self.assertEqual(len(git(self.clone, "worktree", "list").splitlines()), 1)

    @patch.object(log_session, "check_origin")
    def test_publish_failure_preserves_source(self, _origin):
        log = self.finished("fail")
        raw = log.read_bytes()
        git(self.clone, "remote", "set-url", "--push", "origin", str(self.tmp / "missing"))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(log_session.main(["--root", str(self.clone), "publish", "--session", str(log)]), 2)
        self.assertEqual(log.read_bytes(), raw)
        self.assertEqual(len(git(self.clone, "worktree", "list").splitlines()), 1)
        self.assertEqual(git(self.clone, "status", "--porcelain"), "")

    def test_canonical_paths_and_mixed_case_contributor(self):
        from session_log_validator import validate_log
        data = json.loads(self.finished("abc").read_bytes())
        data["contributor"] = "Serafym-lab"
        data["session_id"] = "2026-12-13_Serafym-lab_M1_abc"
        raw = json.dumps(data).encode()
        path = "logs/sessions/" + data["session_id"] + ".json"
        validate_log(path, raw)
        for bad in (path.lower(), path.upper(), path + ".bak", "extra/" + path,
                    path.replace("sessions/", "sessions/../"), path.replace("M1", "M1/extra")):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                validate_log(bad, raw)

    def test_publish_rejects_before_git(self):
        log = self.finished("bad")
        data = json.loads(log.read_bytes())
        with patch.object(subprocess, "run", side_effect=AssertionError):
            for changes in (dict(schema_version=1), dict(date="2026-12-14"), dict(contributor="C"),
                            dict(session_id="bad"), dict(milestone="M2"), dict(swarm={}),
                            dict(notes="x" * 524288), dict(notes="github_pat_example")):
                with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                    log.write_text(json.dumps({**data, **changes}))
                    log_session.publish(self.clone, log)

    def run_init(self, *extra, root=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = log_session.main(["--root", str(root or self.clone), "init", "--contributor", "c", "--milestone", "m",
                                   "--branch", "b", "--orchestrator-model", "m", "--session-id", "S1", *extra])
        return rc, out.getvalue(), err.getvalue()

    def test_init_uses_logs_worktree_and_keeps_main_clean(self):
        rc, out, _ = self.run_init("--worktrees-dir", str(self.wts))
        self.assertEqual(rc, 0)
        path = Path(json.loads(out)["path"])
        self.assertTrue(path.is_absolute() and path.is_file())
        self.assertEqual(path, self.wts / "dev-logs-S1" / "logs" / "sessions" / "S1.json")
        self.assertEqual(git(self.clone, "status", "--short"), "")
        self.assertEqual(git(self.wts / "dev-logs-S1", "rev-parse", "--abbrev-ref", "HEAD"), "logs/S1")

    def test_second_init_reuses_worktree(self):
        self.assertEqual(self.run_init("--worktrees-dir", str(self.wts))[0], 0)
        rc, _, err = self.run_init("--worktrees-dir", str(self.wts))  # same session id: file exists
        self.assertEqual(rc, 2)
        self.assertIn("already exists", err)

    def test_inside_logs_worktree_stays_there(self):
        self.run_init("--worktrees-dir", str(self.wts))
        wt = self.wts / "dev-logs-S1"
        (wt / "logs/sessions/S1.json").unlink()
        rc, out, _ = self.run_init("--worktrees-dir", str(self.wts), root=wt)
        self.assertEqual(rc, 0)
        self.assertEqual(Path(json.loads(out)["path"]), wt / "logs/sessions/S1.json")

    def test_out_keeps_old_behaviour(self):
        target = self.tmp / "custom" / "L.json"
        rc, out, _ = self.run_init("--out", str(target), "--worktrees-dir", str(self.wts))
        self.assertEqual(rc, 0)
        self.assertEqual(Path(json.loads(out)["path"]), target)
        self.assertFalse(self.wts.exists())

    def test_git_error_is_reported(self):
        self.wts.mkdir()
        (self.wts / "dev-logs-S1").mkdir()  # exists but not a checkout of logs/S1
        rc, _, err = self.run_init("--worktrees-dir", str(self.wts))
        self.assertEqual(rc, 2)
        self.assertIn("error", err)

    def _check_relative(self, use_env):
        import os
        cwd = os.getcwd()
        old = os.environ.get(log_session.WORKTREES_ENV)
        os.chdir(self.tmp)
        try:
            if use_env:
                os.environ[log_session.WORKTREES_ENV] = "wts"
                rc, out, _ = self.run_init()
            else:
                rc, out, _ = self.run_init("--worktrees-dir", "wts")
        finally:
            os.chdir(cwd)
            if old is None:
                os.environ.pop(log_session.WORKTREES_ENV, None)
            else:
                os.environ[log_session.WORKTREES_ENV] = old
        self.assertEqual(rc, 0)
        path = Path(json.loads(out)["path"]).resolve()
        self.assertTrue(path.is_file())
        listed = [Path(l.split(" ", 1)[1]).resolve() for l in
                  git(self.clone, "worktree", "list", "--porcelain").splitlines() if l.startswith("worktree ")]
        self.assertTrue(any(w in path.parents for w in listed if w != self.clone.resolve()), (path, listed))

    def test_relative_worktrees_dir_option(self):
        self._check_relative(False)

    def test_relative_worktrees_dir_env(self):
        self._check_relative(True)


if __name__ == "__main__":
    unittest.main()
