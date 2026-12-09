import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import worktree_guard as wg  # noqa: E402


class TestWorktreeGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pig_test_wt_"))
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-b", "main"], cwd=self.repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=self.repo, check=True)
        (self.repo / "README.md").write_text("# init\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.repo, check=True, capture_output=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_main_checkout_rejected_and_worktree_allowed(self) -> None:
        main_info = wg.inspect_checkout(self.repo)
        self.assertTrue(main_info["in_git_repo"])
        self.assertFalse(main_info["is_linked_worktree"])
        self.assertTrue(main_info["is_protected_branch"])
        self.assertFalse(main_info["safe_for_work"])

        wt_dir = self.tmp / "wt_m0"
        subprocess.run(
            ["git", "worktree", "add", "-b", "m0/feature", str(wt_dir)],
            cwd=self.repo,
            check=True,
            capture_output=True,
        )
        wt_info = wg.inspect_checkout(wt_dir)
        self.assertTrue(wt_info["is_linked_worktree"])
        self.assertFalse(wt_info["is_protected_branch"])
        self.assertTrue(wt_info["safe_for_work"])

    def test_push_guard_blocks_main_without_owner_approval(self) -> None:
        allowed, _ = wg.check_push_allowed("main", owner_approved=False)
        self.assertFalse(allowed)
        allowed_ok, _ = wg.check_push_allowed("main", owner_approved=True)
        self.assertTrue(allowed_ok)
        allowed_feat, _ = wg.check_push_allowed("m0/setup", owner_approved=False)
        self.assertTrue(allowed_feat)

        hook = wg.install_pre_push_hook(self.repo)
        self.assertTrue(hook.exists())
        self.assertIn("refs/heads/main", hook.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
