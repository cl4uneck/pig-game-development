import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import worktree_cleanup as wc  # noqa: E402


class FakeGh:
    def __init__(self):
        self.issues = {}      # N -> "CLOSED"/"OPEN"
        self.prs = {}         # branch -> list[dict]
        self.claims = {}      # N -> bool
        self.broken = set()   # {"issue", "pulls", "claims"}

    def issue_state(self, n):
        return None if "issue" in self.broken else self.issues.get(n, "OPEN")

    def pulls(self, slug, branch):
        return None if "pulls" in self.broken else self.prs.get(branch, [])

    def claim_refs(self, n):
        if "claims" in self.broken:
            return None
        return [f"refs/heads/claim/{n}"] if self.claims.get(n) else []


def g(cwd, *args):
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pig_wtc_")).resolve()
        self.origin = self.tmp / "origin.git"
        self.repo = self.tmp / "repo"
        self.base = self.tmp / "worktrees"
        self.base.mkdir()
        g(self.tmp, "init", "--bare", "-b", "main", str(self.origin))
        g(self.tmp, "clone", str(self.origin), str(self.repo))
        g(self.repo, "config", "user.email", "t@example.com")
        g(self.repo, "config", "user.name", "T")
        g(self.repo, "checkout", "-b", "main")
        (self.repo / ".gitignore").write_text("game/Library\nreports/\n", encoding="utf-8")
        (self.repo / "README.md").write_text("x\n", encoding="utf-8")
        g(self.repo, "add", "-A")
        g(self.repo, "commit", "-m", "init")
        g(self.repo, "push", "-u", "origin", "main")
        self.gh = FakeGh()
        self.procs = []
        self.cwd = self.tmp

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cleaner(self, library_only=False):
        return wc.Cleaner(self.gh, library_only=library_only, snapshot=lambda: list(self.procs),
                          slug_of=lambda _c: "o/r", cwd=self.cwd)

    def make(self, name="wt-1401", n=1401, merged=True, library=True, closed=True, pr="merge"):
        """Worktree задачи n. merged: слить в origin/main; pr: merge | squash | open | none."""
        branch = f"task/{n}-x"
        path = self.base / name
        g(self.repo, "worktree", "add", "-b", branch, str(path), "main")
        g(path, "config", "user.email", "t@example.com")
        g(path, "config", "user.name", "T")
        (path / f"f{n}.txt").write_text("work\n", encoding="utf-8")
        g(path, "add", "-A")
        g(path, "commit", "-m", f"work {n}")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, capture_output=True, text=True).stdout.strip()
        if merged:
            g(self.repo, "merge", "--ff-only", branch)
            g(self.repo, "push", "origin", "main")
        if library:
            lib = path / "game" / "Library"
            (lib / "PackageCache").mkdir(parents=True)
            (lib / "PackageCache" / "a.bin").write_bytes(b"0" * 4096)
        pulls = {"merge": [{"state": "MERGED", "mergedAt": "t", "headRefOid": head}],
                 "squash": [{"state": "MERGED", "mergedAt": "t", "headRefOid": head}],
                 "open": [{"state": "OPEN", "headRefOid": head}], "none": []}[pr]
        self.gh.prs[branch] = pulls
        self.gh.issues[n] = "CLOSED" if closed else "OPEN"
        return path

    def reasons(self, v):
        return " | ".join(v.reasons)


class TestProtections(Base):
    def test_clean_merged_candidate_is_ok(self):
        v = self.cleaner().evaluate(self.make())
        self.assertTrue(v.ok, v.reasons)
        self.assertEqual(v.action, "remove-worktree")
        self.assertGreaterEqual(v.size_bytes, 4096)

    def test_squash_merged_branch_not_in_main_but_pr_head_equals_head(self):
        path = self.make(merged=False, pr="squash")
        self.assertTrue(self.cleaner().evaluate(path).ok)

    def test_unmerged_commits_block(self):
        path = self.make(merged=False, pr="none")
        v = self.cleaner().evaluate(path)
        self.assertIn("нет слитого PR", self.reasons(v))

    def test_new_commit_after_merged_pr_blocks(self):
        path = self.make(merged=False, pr="squash")
        (path / "late.txt").write_text("late\n", encoding="utf-8")
        g(path, "add", "-A")
        g(path, "commit", "-m", "late")
        self.assertIn("HEAD не слит", self.reasons(self.cleaner().evaluate(path)))

    def test_open_pr_blocks(self):
        self.assertIn("открытый PR", self.reasons(self.cleaner().evaluate(self.make(pr="open"))))

    def test_open_issue_blocks(self):
        self.assertIn("не закрыта", self.reasons(self.cleaner().evaluate(self.make(closed=False))))

    def test_active_claim_blocks(self):
        path = self.make()
        self.gh.claims[1401] = True
        self.assertIn("активный claim/1401", self.reasons(self.cleaner().evaluate(path)))

    def test_unavailable_checks_skip(self):
        path = self.make()
        for key, text in (("issue", "issue #1401"), ("pulls", "PR ветки"), ("claims", "claim/1401")):
            self.gh.broken = {key}
            self.assertIn(text, self.reasons(self.cleaner().evaluate(path)))

    def test_fetch_failure_skips(self):
        path = self.make()
        g(self.repo, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        self.assertIn("origin/main", self.reasons(self.cleaner().evaluate(path)))

    def test_missing_slug_skips(self):
        path = self.make()
        c = wc.Cleaner(self.gh, snapshot=lambda: [], slug_of=lambda _c: None, cwd=self.cwd)
        self.assertIn("GitHub-репозиторий", self.reasons(c.evaluate(path)))

    def test_dirty_tracked_and_untracked_block(self):
        path = self.make()
        (path / "README.md").write_text("changed\n", encoding="utf-8")
        self.assertIn("изменения", self.reasons(self.cleaner().evaluate(path)))
        g(path, "checkout", "--", "README.md")
        self.assertTrue(self.cleaner().evaluate(path).ok)
        (path / "logs" / "sessions").mkdir(parents=True)
        (path / "logs" / "sessions" / "s.json").write_text("{}", encoding="utf-8")
        self.assertIn("неотслеживаемые", self.reasons(self.cleaner().evaluate(path)))

    def test_ignored_test_reports_block_but_library_does_not(self):
        path = self.make()
        self.assertTrue(self.cleaner().evaluate(path).ok)  # игнорируемый game/Library не мешает
        (path / "reports").mkdir()
        (path / "reports" / "r.xml").write_text("<r/>", encoding="utf-8")
        v = self.cleaner().evaluate(path)
        self.assertIn("игнорируемые файлы", self.reasons(v))
        self.assertIn("reports/", self.reasons(v))

    def test_process_in_cwd_or_cmdline_blocks(self):
        path = self.make()
        self.procs = [{"pid": 999999, "cmd": f"Unity -projectPath {path}/game", "cwd": None}]
        self.assertIn("процессы", self.reasons(self.cleaner().evaluate(path)))
        self.procs = [{"pid": 999998, "cmd": "zsh", "cwd": str(path / "game")}]
        self.assertIn("процессы", self.reasons(self.cleaner().evaluate(path)))
        self.procs = [{"pid": 999997, "cmd": f"Unity -projectPath {path}0/game", "cwd": "/elsewhere"}]
        self.assertTrue(self.cleaner().evaluate(path).ok)  # соседний путь с общим префиксом не мешает

    def test_unknown_processes_skip(self):
        path = self.make()
        c = wc.Cleaner(self.gh, snapshot=lambda: None, slug_of=lambda _c: "o/r", cwd=self.cwd)
        self.assertIn("проверить процессы", self.reasons(c.evaluate(path)))

    @unittest.skipIf(os.name == "nt", "cwd процессов недоступен на Windows")
    def test_real_process_probe_sees_cwd(self):
        path = self.make()
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=path)
        try:
            time.sleep(0.5)
            users = wc.processes_using(path)
            if users is None:
                self.skipTest("перечисление процессов недоступно")
            self.assertTrue(any(str(proc.pid) in u for u in users), users)
        finally:
            proc.kill()
            proc.wait()

    def test_evidence_and_dev_logs_and_foreign_dirs_protected(self):
        for name in ("wt-1401-evidence", "dev-logs-2026-12-17_x"):
            d = self.base / name
            d.mkdir()
            (d / "keep.json").write_text("{}", encoding="utf-8")
            v = self.cleaner().evaluate(d)
            self.assertFalse(v.ok)
            self.assertEqual(v.kind, "protected")
        plain = self.base / "random"
        plain.mkdir()
        self.assertEqual(self.cleaner().evaluate(plain).kind, "foreign")

    def test_logs_branch_and_non_task_branch_protected(self):
        d = self.base / "wt-logs"
        g(self.repo, "worktree", "add", "-b", "logs/S1", str(d), "main")
        self.assertIn("logs/*", self.reasons(self.cleaner().evaluate(d)))
        d2 = self.base / "wt-feat"
        g(self.repo, "worktree", "add", "-b", "feature/x", str(d2), "main")
        self.assertIn("не `task/<N>-*`", self.reasons(self.cleaner().evaluate(d2)))

    def test_detached_head_and_locked_and_cwd_block(self):
        path = self.make()
        g(path, "checkout", "--detach")
        self.assertIn("detached", self.reasons(self.cleaner().evaluate(path)))
        g(path, "checkout", "task/1401-x")
        g(self.repo, "worktree", "lock", str(path))
        self.assertIn("заблокирован", self.reasons(self.cleaner().evaluate(path)))
        g(self.repo, "worktree", "unlock", str(path))
        self.cwd = path
        self.assertIn("текущий каталог", self.reasons(self.cleaner().evaluate(path)))

    def test_main_checkout_is_not_a_linked_worktree(self):
        self.assertEqual(self.cleaner().evaluate(self.repo).kind, "foreign")


class TestApply(Base):
    def test_dry_run_removes_nothing(self):
        path = self.make()
        res = self.cleaner().run([path], apply=False)
        self.assertEqual(res[0].result, "dry-run")
        self.assertTrue(path.exists())

    def test_apply_removes_worktree_without_force(self):
        path = self.make()
        res = self.cleaner().run([path], apply=True)
        self.assertEqual(res[0].result, "removed", res[0].detail)
        self.assertFalse(path.exists())
        self.assertGreaterEqual(res[0].freed_bytes, 4096)
        # ветка не трогается
        out = subprocess.run(["git", "branch", "--list", "task/1401-x"], cwd=self.repo, capture_output=True, text=True).stdout
        self.assertIn("task/1401-x", out)

    def test_apply_skips_blocked_and_keeps_data(self):
        path = self.make(closed=False)
        res = self.cleaner().run([path], apply=True)
        self.assertEqual(res[0].result, "skipped")
        self.assertTrue((path / "game" / "Library").exists())

    def test_recheck_before_delete_catches_late_change(self):
        path = self.make()
        c = self.cleaner()
        calls = {"n": 0}
        real = c.evaluate

        def late(p, fresh=False, with_size=True):
            if fresh:  # между планом и удалением появилась правка
                (Path(p) / "late.txt").write_text("x", encoding="utf-8")
            calls["n"] += 1
            return real(p, fresh=fresh, with_size=with_size)

        c.evaluate = late
        res = c.run([path], apply=True)
        self.assertEqual(res[0].result, "skipped")
        self.assertIn("перепроверка", self.reasons(res[0]))
        self.assertTrue(path.exists())

    def test_git_refusal_reported_without_forced_retry(self):
        path = self.make()
        c = self.cleaner()
        v = c.evaluate(path)
        (path / "late.txt").write_text("x", encoding="utf-8")  # git откажет: неотслеживаемый файл
        c.execute(v)
        self.assertEqual(v.result, "failed")
        self.assertIn("без --force", v.detail)
        self.assertTrue(path.exists())

    def test_library_only_removes_only_library(self):
        path = self.make()
        res = self.cleaner(library_only=True).run([path], apply=True)
        self.assertEqual(res[0].result, "removed", res[0].detail)
        self.assertEqual(res[0].action, "remove-library")
        self.assertFalse((path / "game" / "Library").exists())
        self.assertTrue((path / "f1401.txt").exists())
        self.assertTrue((path / ".git").exists())

    def test_library_only_dry_run_and_same_protections(self):
        path = self.make()
        res = self.cleaner(library_only=True).run([path], apply=False)
        self.assertEqual(res[0].result, "dry-run")
        self.assertTrue((path / "game" / "Library").exists())
        self.gh.claims[1401] = True
        res = self.cleaner(library_only=True).run([path], apply=True)
        self.assertEqual(res[0].result, "skipped")
        self.assertTrue((path / "game" / "Library").exists())

    def test_library_only_without_library_or_symlink_skips(self):
        path = self.make(library=False)
        self.assertIn("нет game/Library", self.reasons(self.cleaner(library_only=True).evaluate(path)))
        if os.name != "nt":
            (path / "game").mkdir(exist_ok=True)
            target = self.tmp / "elsewhere"
            target.mkdir()
            (path / "game" / "Library").symlink_to(target)
            self.assertIn("символическая ссылка", self.reasons(self.cleaner(library_only=True).evaluate(path)))


class TestCli(Base):
    def test_cli_dry_run_json_and_text(self):
        path = self.make()
        (self.base / "x-evidence").mkdir()
        orig = wc.GhClient
        wc.GhClient = lambda *_a, **_k: self.gh
        real_init = wc.Cleaner.__init__

        def init(s, gh=None, library_only=False, **_kw):
            real_init(s, gh, library_only, snapshot=lambda: [], slug_of=lambda _c: "o/r", cwd=self.tmp)

        wc.Cleaner.__init__ = init
        try:
            buf = StringIO()
            with redirect_stdout(buf):
                rc = wc.main(["--worktrees-dir", str(self.base), "--json"])
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["mode"], "dry-run")
            by = {Path(i["path"]).name: i for i in data["items"]}
            self.assertEqual(by["wt-1401"]["result"], "dry-run")
            self.assertEqual(by["x-evidence"]["result"], "skipped")
            self.assertTrue(path.exists())
            buf = StringIO()
            with redirect_stdout(buf):
                wc.main(["--worktrees-dir", str(self.base)])
            text = buf.getvalue()
            self.assertIn("dry-run", text)
            self.assertIn("защищённый каталог", text)
        finally:
            wc.GhClient = orig
            wc.Cleaner.__init__ = real_init

    def test_missing_dir_exit_2(self):
        self.assertEqual(wc.main(["--worktrees-dir", str(self.tmp / "nope")]), 2)


if __name__ == "__main__":
    unittest.main()
