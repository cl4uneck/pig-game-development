import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import log_session  # noqa: E402


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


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
