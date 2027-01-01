import contextlib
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
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import worktree_cleanup as wc  # noqa: E402


class FakeGh:
    def __init__(self):
        self.issues = {}      # N -> "CLOSED"/"OPEN"
        self.prs = {}         # branch -> list[dict]
        self.broken = set()   # {"issue", "pulls"}
        self.queue_repo = "o/r"

    def issue_state(self, n):
        return None if "issue" in self.broken else self.issues.get(n, "OPEN")

    def pulls(self, slug, branch):
        return None if "pulls" in self.broken else self.prs.get(branch, [])


class FakeFlow:
    def __init__(self):
        self.statuses = {}    # N -> "done" | "rework" | ...
        self.raw_tasks = None
        self.broken = False

    def tasks(self):
        if self.broken:
            return None
        if self.raw_tasks is not None:
            return list(self.raw_tasks)
        return [{"number": n, "status": st, "branch": f"task/{n}-x"} for n, st in self.statuses.items()]


def g(cwd, *args):
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)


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
        self.flow = FakeFlow()
        self.procs = [{"pid": os.getpid() + 1, "cmd": "sh", "cwd": str(self.tmp)}]
        self.cwd = self.tmp

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cleaner(self, library_only=False):
        return wc.Cleaner(self.gh, library_only=library_only, snapshot=lambda: list(self.procs),
                          slug_of=lambda _c: "o/r", cwd=self.cwd, flow=self.flow)

    def make(self, name="wt-1401", n=1401, merged=True, library=True, closed=True, pr="merge", flow_status="done"):
        """Worktree задачи n. merged: слить в origin/main; pr: merge | squash | open | none."""
        branch = f"task/{n}-x"
        path = self.base / name
        g(self.repo, "worktree", "add", "-b", branch, str(path), "main")
        g(path, "config", "user.email", "t@example.com")
        g(path, "config", "user.name", "T")
        (path / f"f{n}.txt").write_text("work\n", encoding="utf-8")
        g(path, "add", "-A")
        g(path, "commit", "-m", f"work {n}")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()
        if merged:
            g(self.repo, "merge", "--ff-only", branch)
            g(self.repo, "push", "origin", "main")
        if library:
            lib = path / "game" / "Library"
            (lib / "PackageCache").mkdir(parents=True)
            (lib / "PackageCache" / "a.bin").write_bytes(b"0" * 4096)
        merge_oid = head
        if pr == "squash":  # результат слияния: отдельный коммит в origin/main, HEAD ветки в main не входит
            g(self.repo, "commit", "--allow-empty", "-m", f"squash {n}")
            g(self.repo, "push", "origin", "main")
            merge_oid = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()
        done = {"state": "MERGED", "mergedAt": "t", "headRefOid": head, "baseRefName": "main",
                "isCrossRepository": False, "mergeCommit": {"oid": merge_oid}}
        pulls = {"merge": [done], "squash": [done],
                 "open": [{"state": "OPEN", "headRefOid": head}], "none": []}[pr]
        self.gh.prs[branch] = pulls
        self.gh.issues[n] = "CLOSED" if closed else "OPEN"
        if flow_status is not None:
            self.flow.statuses[n] = flow_status
        return path

    def reasons(self, v):
        return " | ".join(v.reasons)


class TestProcessSnapshot(unittest.TestCase):
    @mock.patch.object(wc, "_is_windows", return_value=False)
    @mock.patch.object(wc.os, "getpid", return_value=10)
    @mock.patch.object(wc, "run", return_value=(0, "10 S cleanup\n11 S zsh\n12 R ps\n13 S sh\n", ""))
    def test_missing_cwd_requires_confirmed_exit(self, _run, _pid, _windows):
        for procfs in (True, False):
            with (
                self.subTest(procfs=procfs),
                mock.patch.object(Path, "exists", return_value=procfs),
                mock.patch.object(wc.os, "readlink", side_effect=[PermissionError(), FileNotFoundError(), ""]),
                mock.patch.object(wc, "lsof_cwds", return_value={13: ""}),
                mock.patch.object(wc.os, "kill", side_effect=[PermissionError(), ProcessLookupError(), None]) as probe,
            ):
                self.assertEqual(wc.process_snapshot(), [
                    {"pid": 11, "cmd": "zsh", "cwd": None},
                    {"pid": 13, "cmd": "sh", "cwd": None},
                ])
                self.assertEqual(probe.call_args_list, [mock.call(11, 0), mock.call(12, 0), mock.call(13, 0)])

    def test_own_pid_is_ignored_even_when_its_cwd_is_missing(self):
        path = Path.cwd()
        own = {"pid": os.getpid(), "cmd": str(path), "cwd": None}
        other = {"pid": os.getpid() + 1, "cmd": "sh", "cwd": "/elsewhere"}
        self.assertEqual(wc.processes_using(path, [own, other]), [])
        self.assertIsNone(wc.processes_using(path, [own]))
        self.assertIsNone(wc.processes_using(path, []))

    @mock.patch.object(wc, "_is_windows", return_value=False)
    @mock.patch.object(wc.os, "getpid", return_value=10)
    @mock.patch.object(Path, "exists", return_value=False)
    def test_process_sources_must_be_complete_and_unambiguous(self, *_):
        ps = "10 S cleanup\n11 Ss shell\n"
        cwd = "p11\nfcwd\nn/elsewhere\n"
        with mock.patch.object(wc, "run", side_effect=[(0, ps, ""), (0, cwd, "")]) as run:
            self.assertEqual(wc.process_snapshot(), [{"pid": 11, "cmd": "shell", "cwd": "/elsewhere"}])
            self.assertIn("-axww", run.call_args_list[0].args[0])
        for broken in ("11 S shell\n", "10 S cleanup\n", "10 S cleanup\n11 S\n",
                       ps + "12 Zsh name\n", ps + "11 S duplicate\n", ps + "9999999999 S shell\n", ps + "bad row\n"):
            with self.subTest(ps=broken), mock.patch.object(wc, "run", side_effect=[(0, broken, ""), (0, cwd, "")]):
                self.assertIsNone(wc.process_snapshot())
        for broken in (cwd + cwd, cwd + "n/other\n", cwd + "p12\n", "n/orphan\n", "p11\nf1\nn/other\n",
                       "p11\nnpermission denied\n", "p11\nn/other/../target\n", "p11\nn//target\n",
                       "p11\nn/escaped\\012name\n", "p11\nn/path\x00\n"):
            with self.subTest(cwd=broken), mock.patch.object(wc, "run", return_value=(0, broken, "")):
                self.assertIsNone(wc.lsof_cwds())
        error = UnicodeDecodeError("utf8", b"\xff", 0, 1, "invalid")
        for rows in ([(0, ps, "partial")], [(0, ps, ""), (0, cwd, "warning")], [error], [(0, ps, ""), error]):
            with self.subTest(rows=rows), mock.patch.object(wc, "run", side_effect=rows):
                self.assertIsNone(wc.process_snapshot())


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
        self.assertIn("нет слитого в main PR", self.reasons(v))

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

    def test_active_flow_task_blocks(self):
        path = self.make()
        for status in ("rework", "review", "ready"):
            self.flow.statuses[1401] = status
            self.assertIn("не завершена в Flow", self.reasons(self.cleaner().evaluate(path)))
        self.flow.statuses[1401] = "done"
        self.assertTrue(self.cleaner().evaluate(path).ok)

    def test_flow_missing_or_empty_tasks_blocks_both_modes(self):
        path = self.make(flow_status=None)
        for payload in ([], [{"number": 9999, "status": "done", "branch": "task/9999-other"}]):
            self.flow.raw_tasks = payload
            for lib_only in (False, True):
                res = self.cleaner(library_only=lib_only).run([path], apply=True)
                self.assertEqual(res[0].result, "skipped", (payload, lib_only))
                self.assertIn("не найдена в Flow", self.reasons(res[0]))
                self.assertTrue(path.exists())
                self.assertTrue((path / "game" / "Library").exists())

    def test_flow_ambiguous_match_blocks_both_modes(self):
        path = self.make(flow_status=None)
        ambiguous_cases = (
            [
                {"number": 1401, "status": "done", "branch": "task/1401-x"},
                {"number": 1401, "status": "done", "branch": "task/1401-other"},
            ],
            [
                {"number": 1401, "status": "done", "branch": "task/1401-other"},
                {"number": 9999, "status": "done", "branch": "task/1401-x"},
            ],
            [{"number": 9999, "status": "done", "branch": "task/1401-x"}],
            [{"number": 1401, "status": "done", "branch": "task/9999-other"}],
        )
        for payload in ambiguous_cases:
            self.flow.raw_tasks = payload
            for lib_only in (False, True):
                res = self.cleaner(library_only=lib_only).run([path], apply=True)
                self.assertEqual(res[0].result, "skipped", (payload, lib_only))
                self.assertIn("неоднозначное сопоставление", self.reasons(res[0]))
                self.assertTrue(path.exists())
                self.assertTrue((path / "game" / "Library").exists())
        # Однозначная запись done без поля branch (реальный формат Flow) разрешает очистку.
        self.flow.raw_tasks = [{"number": 1401, "status": "done"}]
        self.assertTrue(self.cleaner().evaluate(path).ok)

    def test_unavailable_checks_skip(self):
        path = self.make()
        for key, text in (("issue", "issue #1401"), ("pulls", "PR ветки")):
            self.gh.broken = {key}
            self.assertIn(text, self.reasons(self.cleaner().evaluate(path)))
        self.gh.broken = set()
        self.flow.broken = True
        self.assertIn("Flow", self.reasons(self.cleaner().evaluate(path)))

    def test_fetch_failure_skips(self):
        path = self.make()
        g(self.repo, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        self.assertIn("origin/main", self.reasons(self.cleaner().evaluate(path, fresh=True)))
        res = self.cleaner().run([path], apply=True)
        self.assertEqual(res[0].result, "skipped")
        self.assertIn("origin/main", self.reasons(res[0]))

    def test_dry_run_does_not_fetch(self):
        path = self.make()
        g(self.repo, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        res = self.cleaner().run([path], apply=False)
        self.assertEqual(res[0].result, "dry-run")
        self.assertTrue(path.exists())

    def test_missing_slug_skips(self):
        path = self.make()
        c = wc.Cleaner(self.gh, snapshot=lambda: list(self.procs), slug_of=lambda _c: None, cwd=self.cwd, flow=self.flow)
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
        c = wc.Cleaner(self.gh, snapshot=lambda: None, slug_of=lambda _c: "o/r", cwd=self.cwd, flow=self.flow)
        self.assertIn("проверить процессы", self.reasons(c.evaluate(path)))

    def test_partial_process_snapshot_blocks_both_modes(self):
        path = self.make()
        pid = os.getpid()
        self.procs = [{"pid": pid, "cmd": "cleanup", "cwd": str(self.tmp)},
                      {"pid": pid + 1, "cmd": "idle", "cwd": str(self.tmp)},
                      {"pid": pid + 2, "cmd": "zsh", "cwd": None}]
        for lib_only in (False, True):
            v, = self.cleaner(library_only=lib_only).run([path], apply=True)
            self.assertEqual(v.result, "skipped")
            self.assertIn("проверить процессы", self.reasons(v))
            self.assertTrue((path / wc.LIBRARY_REL / "PackageCache/a.bin").is_file())
        self.procs[-1]["cwd"] = ""
        self.assertIsNone(wc.processes_using(path, self.procs))

    def test_windows_unavailable_process_cwd_blocks_both_modes(self):
        path = self.make()
        with mock.patch.object(wc.os, "name", "nt"):
            self.assertIsNone(wc.process_snapshot())
        with mock.patch.object(wc, "_is_windows", return_value=True):
            self.assertIsNone(wc.process_snapshot())
            self.assertIsNone(wc.processes_using(path))
            for lib_only in (False, True):
                c = wc.Cleaner(self.gh, library_only=lib_only, slug_of=lambda _c: "o/r", cwd=self.cwd, flow=self.flow)
                res = c.run([path], apply=True)
                self.assertEqual(res[0].result, "skipped", lib_only)
                self.assertIn("проверить процессы", self.reasons(res[0]))
                self.assertTrue(path.exists())
                self.assertTrue((path / "game" / "Library").exists())
        # Снимок процессов, где ни у одного процесса не определён cwd, тоже даёт безопасный отказ.
        self.procs = [{"pid": 100, "cmd": "pwsh.exe", "cwd": None}]
        self.assertIsNone(wc.processes_using(path, self.procs, case_insensitive=True))
        for lib_only in (False, True):
            res = self.cleaner(library_only=lib_only).run([path], apply=True)
            self.assertEqual(res[0].result, "skipped", lib_only)
            self.assertIn("проверить процессы", self.reasons(res[0]))
            self.assertTrue(path.exists())
            self.assertTrue((path / "game" / "Library").exists())

    @unittest.skipIf(os.name == "nt", "cwd процессов недоступен на Windows")
    def test_real_process_probe_sees_cwd(self):
        from concurrent.futures import ThreadPoolExecutor

        path = self.make()
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", "import sys; print('ready', flush=True); sys.stdin.read()"],
            cwd=path, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )
        try:
            executor = ThreadPoolExecutor(max_workers=1)
            try:
                self.assertEqual(executor.submit(proc.stdout.readline).result(timeout=10).strip(), "ready")
            finally:
                executor.shutdown(wait=False)
            users = wc.processes_using(path)
            if users is None:
                self.skipTest("перечисление процессов недоступно")
            self.assertTrue(any(str(proc.pid) in u for u in users), users)
        finally:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.communicate(timeout=10)
            except (subprocess.TimeoutExpired, ValueError):
                proc.wait(timeout=10)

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


    def test_pr_merged_into_other_base_blocks(self):
        path = self.make()
        self.gh.prs["task/1401-x"][0]["baseRefName"] = "release"
        self.assertIn("нет слитого в main PR", self.reasons(self.cleaner().evaluate(path)))
        path2 = self.make("wt-1402", 1402, merged=False, pr="squash")
        self.gh.prs["task/1402-x"][0]["baseRefName"] = "release"
        self.assertIn("нет слитого в main PR", self.reasons(self.cleaner().evaluate(path2)))

    def test_squash_result_must_be_in_origin_main(self):
        path = self.make(merged=False, pr="squash")
        self.gh.prs["task/1401-x"][0]["mergeCommit"] = {"oid": "0" * 40}
        self.assertIn("HEAD не слит", self.reasons(self.cleaner().evaluate(path)))
        self.gh.prs["task/1401-x"][0]["mergeCommit"] = None
        self.assertIn("HEAD не слит", self.reasons(self.cleaner().evaluate(path)))

    def test_cross_repository_pr_does_not_count(self):
        path = self.make()
        self.gh.prs["task/1401-x"][0]["isCrossRepository"] = True
        self.assertIn("нет слитого в main PR", self.reasons(self.cleaner().evaluate(path)))

    def test_foreign_origin_repository_skips_before_fetch(self):
        path = self.make()
        c = wc.Cleaner(self.gh, snapshot=lambda: list(self.procs), slug_of=lambda _c: "someone/else", cwd=self.cwd, flow=self.flow)
        v = c.evaluate(path, fresh=True)
        self.assertIn("не репозиторий очереди", self.reasons(v))
        self.assertEqual(c._fetched, {})  # fetch не выполнялся

    def test_ignored_reports_logs_backups_are_protected(self):
        path = self.make()
        with open(self.repo / ".git" / "info" / "exclude", "a", encoding="utf-8") as fh:
            fh.write("game/Temp/\ngame/Logs/\nReports/\n")  # общий для всех worktree
        for rel in ("game/Logs/EditMode-results.xml", "game/Temp/__Backupscenes/0.backup",
                    "Reports/run__pycache__/result.xml"):
            f = path / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("keep", encoding="utf-8")
            v = self.cleaner().evaluate(path)
            self.assertFalse(v.ok, rel)
            self.assertIn("игнорируемые файлы", self.reasons(v), rel)
            shutil.rmtree(f.parent if "Temp" not in rel and "Logs" not in rel else f.parents[1 if "Backup" in rel else 0])
            for stale in (path / "game" / "Temp", path / "game" / "Logs", path / "Reports"):
                shutil.rmtree(stale, ignore_errors=True)
            v = self.cleaner().evaluate(path)
            self.assertTrue(v.ok, (rel, v.reasons))
        # настоящий кеш не блокирует
        (path / "game" / "Temp").mkdir(parents=True)
        (path / "game" / "Temp" / "cache.bin").write_bytes(b"0")
        self.assertTrue(self.cleaner().evaluate(path).ok)
        # защита работает и внутри кеша
        (path / "game" / "Temp" / "Reports").mkdir()
        (path / "game" / "Temp" / "Reports" / "r.xml").write_text("keep", encoding="utf-8")
        self.assertFalse(self.cleaner().evaluate(path).ok)

    def test_ignored_reports_inside_game_library_block_both_modes(self):
        path = self.make()
        rep = path / "game" / "Library" / "Reports" / "EditMode-results.xml"
        rep.parent.mkdir(parents=True, exist_ok=True)
        rep.write_text("<r/>", encoding="utf-8")
        for lib_only in (False, True):
            res = self.cleaner(library_only=lib_only).run([path], apply=True)
            self.assertEqual(res[0].result, "skipped")
            self.assertIn("игнорируемые файлы", self.reasons(res[0]))
            self.assertTrue(rep.exists())
        shutil.rmtree(rep.parent)
        res = self.cleaner(library_only=True).run([path], apply=True)
        self.assertEqual(res[0].result, "removed", res[0].detail)
        self.assertFalse((path / "game" / "Library").exists())

    def test_collapsed_game_entry_counts_only_files_outside_caches(self):
        path = self.make()
        lib = path / wc.LIBRARY_REL
        with mock.patch.object(wc, "IGNORED_WALK_LIMIT", 1):
            (lib / "another.bin").write_bytes(b"cache")
            self.assertEqual(wc.ignored_blockers(path, ["game/"]), [])
            (lib / "consolelog.txt").write_bytes(b"keep")
            self.assertEqual(wc.ignored_blockers(path, ["game/"]), ["game/Library/consolelog.txt"])
            for name in ("unknown1", "unknown2"):
                (path / "game" / name).touch()
            self.assertIn("слишком много файлов", str(wc.ignored_blockers(path, ["game/"])))

    def test_unreadable_ignored_subdirectory_blocks_both_modes(self):
        path = self.make()
        hidden = path / wc.LIBRARY_REL / "nested"
        hidden.mkdir()
        report = hidden / "report.xml"
        report.write_text("keep", encoding="utf-8")
        scandir = os.scandir

        def deny_nested(directory):
            if not isinstance(directory, int) and Path(directory) == hidden:
                raise PermissionError("unreadable")
            return scandir(directory)

        with mock.patch.object(os, "scandir", side_effect=deny_nested):
            for lib_only in (False, True):
                v, = self.cleaner(library_only=lib_only).run([path], apply=True, with_size=False)
                self.assertEqual(v.result, "skipped")
                self.assertIn("не удалось обойти", self.reasons(v))
                self.assertEqual(report.read_text(encoding="utf-8"), "keep")

    def test_unreliable_process_sources_preserve_cache_in_both_modes(self):
        path = self.make()
        own = os.getpid()
        peer = own + 1
        ps = f"{own} S cleanup\n{peer} S shell\n"
        cwd = f"p{peer}\nn/elsewhere\n"
        for listing, dirs in ((f"{peer} S shell\n", cwd), (ps, f"p{peer}\nn{path}\n" + cwd)):
            def source(args, **kwargs):
                return 0, {"ps": listing, "lsof": dirs}[args[0]], ""

            def snapshot():
                with (mock.patch.object(wc, "_is_windows", return_value=False),
                      mock.patch.object(Path, "exists", return_value=False),
                      mock.patch.object(wc, "run", side_effect=source)):
                    return wc.process_snapshot()

            for library_only in (False, True):
                cleaner = self.cleaner(library_only)
                cleaner.snapshot = snapshot
                for apply in (False, True):
                    v, = cleaner.run([path], apply=apply)
                    self.assertEqual(v.result, "skipped")
                    self.assertIn("проверить процессы", self.reasons(v))
                    self.assertTrue((path / wc.LIBRARY_REL / "PackageCache/a.bin").is_file())

    def test_compound_logs_preserved_in_library_and_package(self):
        path = self.make()
        for prefix in ("", "PackageCache/com.unity.addressables@c0978d16db5d/"):
            for name in ("outputlog.txt", "consolelog.txt", "OUTPUTLOG.TXT", "cOnSoLeLoG.txt.1"):
                file = path / wc.LIBRARY_REL / (prefix + name)
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(b"keep")
                for library_only in (False, True):
                    for apply in (False, True):
                        with self.subTest(file=file, library_only=library_only, apply=apply):
                            v, = self.cleaner(library_only).run([path], apply=apply)
                            self.assertEqual(v.result, "skipped")
                            self.assertIn(name, self.reasons(v))
                            self.assertEqual(file.read_bytes(), b"keep")
                file.unlink()

    def test_unity_package_dry_run_then_apply_in_both_modes(self):
        for library_only in (False, True):
            with self.subTest(library_only=library_only):
                number = 1401 + int(library_only)
                path = self.make(name=f"wt-{number}", n=number)
                package = path / wc.LIBRARY_REL / "PackageCache/com.unity.addressables@c0978d16db5d"
                files = [package / "Editor/BuildReportVisualizer.meta"]
                for rel in ("CHANGELOG.md", "Runtime/ResourceLocators/ContentCatalogData.cs",
                            "Editor/BuildReportVisualizer/BuildReportWindow.cs",
                            "Editor/BuildReportVisualizer/BuildReport Resources/Icons/File.png",
                            "Runtime/AnalyzeResultData.cs",
                            "Runtime/Initialization/PackedPlayModeBuildLogs.cs",
                            "Documentation~/BuildProfileLog.md", "Documentation~/images/build-profile-log.png",
                            "Documentation~/images/addressables-report-window.png"):
                    files.extend([package / rel, package / (rel + ".meta")])
                for rel in (
                    "com.unity.test-framework@bd7f943e9647/Samples~/5_AssertingLogs/.sample.json",
                    "com.unity.test-framework@bd7f943e9647/Samples~/5_AssertingLogs_Solution/Tests_5s.meta",
                    "com.unity.pipeline@5d81101b7228/Runtime/Common/RotatingFileBackup.cs.meta",
                    "com.unity.inputsystem@9d7289d89f9f/Documentation~/save-load-rebinds.md",
                    "com.unity.inputsystem@9d7289d89f9f/InputSystem/Editor/AssetEditor/PackageResources/personal.meta",
                    "com.unity.localization@5ae578344e19/Documentation~/images/GoogleAuth_Credentials1.png",
                    "com.unity.shadergraph@d526115bb944/Documentation~/images/sg-save-icon.png",
                    "com.unity.visualscripting@f7fc8a0b602c/Documentation~/vs-create-restore-backups.md",
                    "com.rlabrecque.steamworks.net@f995a13a7c90/Runtime/types/SteamScreenshots/ScreenshotHandle.cs",
                    "com.unity.render-pipelines.core@cdeabe1348fc/Tests/Editor/ShaderStripping/Results/UI_Default_0_0.json",
                ):
                    files.append(package.parent / rel)
                for file in files:
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text("package", encoding="utf-8")
                cleaner = self.cleaner(library_only=library_only)
                plan, = cleaner.run([path], apply=False)
                self.assertEqual(plan.result, "dry-run", plan.reasons)
                self.assertEqual(plan.action, "remove-library" if library_only else "remove-worktree")
                self.assertTrue(all(file.is_file() for file in files))
                result, = cleaner.run([path], apply=True)
                self.assertEqual(result.result, "removed", (result.reasons, result.detail))
                self.assertFalse((path / wc.LIBRARY_REL).exists())
                self.assertEqual(path.exists(), library_only)
                if library_only:
                    self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "x\n")

    def test_sensitive_files_inside_package_block_both_modes(self):
        path = self.make()
        package = path / wc.LIBRARY_REL / "PackageCache/com.unity.addressables@c0978d16db5d"
        for rel in ("Editor.log", "Player.log.1", "Logs/output.txt", "BuildLog.txt",
                    "Editor/BuildReportVisualizer/Logs/ContentCatalogData.cs",
                    "Documentation~/Editor.log.meta", "Reports/data.png", "TestResults/run.xml",
                    "Runtime/.env.local", "private.key", "UserSettings/prefs.asset", "savegame.sav"):
            file = package / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("keep", encoding="utf-8")
            for library_only in (False, True):
                with self.subTest(rel=rel, library_only=library_only):
                    cleaner = self.cleaner(library_only=library_only)
                    for apply in (False, True):
                        v, = cleaner.run([path], apply=apply)
                        self.assertEqual(v.result, "skipped")
                        self.assertIn(rel, self.reasons(v))
                        self.assertEqual(file.read_text(encoding="utf-8"), "keep")
            file.unlink()

    def test_package_exceptions_do_not_cover_other_paths_or_revisions(self):
        prefix = "game/Library/PackageCache/"
        for rel in (
            "com.unity.test-framework@bd7f943e9647/Samples~/5_AssertingLogs/outputlog.txt",
            "com.unity.test-framework@bd7f943e9647/Samples~/5_AssertingLogs/other.json",
            "com.unity.pipeline@other/Runtime/Common/RotatingFileBackup.cs",
            "com.unity.pipeline@5d81101b7228/Runtime/Common/RotatingFileBackup.cs.bak",
            "com.unity.inputsystem@9d7289d89f9f/InputSystem/Editor/AssetEditor/PackageResources/personal/photo.png",
            "com.unity.localization@5ae578344e19/Documentation~/images/GoogleAuth_Credentials4.png",
            "com.unity.render-pipelines.core@cdeabe1348fc/Tests/Editor/ShaderStripping/Results/run.json",
            "com.unity.shadergraph@d526115bb944/Documentation~/backup/sg-save-icon.png",
        ):
            self.assertEqual(wc.ignored_blockers(self.tmp, [prefix + rel]), [prefix + rel], rel)

    def test_cache_path_components_distinguish_logs_from_words(self):
        root = self.tmp
        prefix = "game/Library/PackageCache/pkg/"
        for rel in ("catalog.bin", "Dialog.cs", "DIALOG.TXT", "ContentCatalog.json", "CHANGELOG.txt", "TopologyUtil.cs.meta", "Logic/node.bin",
                    "CHANGELOG.md.meta", "Runtime/ContentCatalogData.cs.meta"):
            self.assertEqual(wc.ignored_blockers(root, [prefix + rel]), [], rel)
        for rel in ("Log/output", "EditorLogs/output", "player-prev.LOG.gz", "worker_log_1.txt",
                    "buildlog.txt", "streamlog.jsonl", "WORKERLOG.TXT", "syslog", "LogFile.txt", "debug-log.json", "editor.log1",
                    "sessionlog.txt", "LogOutput.txt", "BuildLogs/ContentCatalogData.cs", "Editor.log.1.gz",
                    "Editor/Reports/Test.cs", "Runtime/Log/CHANGELOG.md", "Editor/run_log/Worker.cs",
                    "Editor/BuildReportVisualizer/run.log", "Documentation~/screenshot.png",
                    "CHANGELOG.md.log", "ContentCatalogData.cs.log", "backup/CHANGELOG.md.meta",
                    "Runtime/secrets.json", "credentials.json", "id_ed25519", "config.vdf", "notes.txt",
                    "Unity.ulf", "Unity.alf", "auth-token.txt", "UserData/world.dat", "save.bak",
                    "Checkpoints/state", "Screenshots/frame.png", "Evidence/notes.txt",
                    "Documentation~/report.json", "Editor/BuildReportVisualizer/BuildReport.txt"):
            self.assertEqual(wc.ignored_blockers(root, [prefix + rel]), [prefix + rel], rel)

    def test_windows_path_normalization(self):
        self.assertTrue(wc._same_path(r"D:\Worktrees\Task", "d:/worktrees/task/", case_insensitive=True))
        self.assertTrue(wc._is_same_or_parent(r"D:\Worktrees\Task", "d:/worktrees/task/game", case_insensitive=True))
        self.assertFalse(wc._is_same_or_parent(r"D:\Worktrees\Task", r"d:\worktrees\task0\game", case_insensitive=True))
        win_path = Path(r"D:\Worktrees\Task")
        procs = [
            {"pid": 101, "cmd": "Unity.exe -projectPath d:/worktrees/task/game", "cwd": None},
            {"pid": 102, "cmd": "cmd.exe", "cwd": r"d:\worktrees\task\game"},
            {"pid": 103, "cmd": r"Unity.exe -projectPath d:\worktrees\task0\game", "cwd": r"d:\worktrees\task0"},
        ]
        found = wc.processes_using(win_path, procs, case_insensitive=True)
        self.assertEqual(len(found), 2)
        self.assertTrue(any("101" in f for f in found))
        self.assertTrue(any("102" in f for f in found))

    def test_slug_from_url_hostname_parsing(self):
        self.assertEqual(wc.slug_from_url("https://github.com/cl4uneck/pig-game-development.git"), "cl4uneck/pig-game-development")
        self.assertEqual(wc.slug_from_url("https://github.com/cl4uneck/pig-game-development/"), "cl4uneck/pig-game-development")
        self.assertEqual(wc.slug_from_url("git@github.com:cl4uneck/pig-game-development.git"), "cl4uneck/pig-game-development")
        self.assertEqual(wc.slug_from_url("ssh://git@github.com:22/cl4uneck/pig-game-development.git"), "cl4uneck/pig-game-development")
        for bad in (
            "https://mirror.example/github.com/cl4uneck/pig-game-development.git",
            "https://github.com.evil.com/cl4uneck/pig-game-development.git",
            "git@mirror.example:github.com/cl4uneck/pig-game-development.git",
            "/local/path/github.com/cl4uneck/pig-game-development.git",
            "https://github.com/cl4uneck/pig-game-development/extra",
        ):
            self.assertIsNone(wc.slug_from_url(bad), bad)

    def test_blocked_keeps_data_in_both_modes_for_ignored_reports(self):
        path = self.make()
        (path / "reports").mkdir()
        (path / "reports" / "r.xml").write_text("keep", encoding="utf-8")
        for lib_only in (False, True):
            res = self.cleaner(library_only=lib_only).run([path], apply=True)
            self.assertEqual(res[0].result, "skipped")
            self.assertTrue((path / "reports" / "r.xml").exists())
            self.assertTrue((path / "game" / "Library").exists())

    def test_process_report_has_no_arguments(self):
        path = self.make()
        self.procs = [{"pid": 4242, "cmd": f"demo --token FAKE_VALUE {path}/game", "cwd": None}]
        v = self.cleaner().evaluate(path)
        self.assertIn("pid 4242", self.reasons(v))
        self.assertNotIn("FAKE_VALUE", self.reasons(v))
        self.assertNotIn("FAKE_VALUE", json.dumps(v.to_json(), ensure_ascii=False))

    def test_lsof_failure_or_empty_output_is_unreliable(self):
        for rc, out in ((0, ""), (1, "p7\nn/some/dir\n"), (2, "p1\nn/x\n"), (127, "")):
            with mock.patch.object(wc, "run", return_value=(rc, out, "")):
                self.assertIsNone(wc.lsof_cwds())

    @unittest.skipIf(os.name == "nt", "символические ссылки")
    def test_symlink_to_protected_or_other_worktree_blocked(self):
        path = self.make()
        ev = self.base / "x-evidence"
        ev.mkdir()
        (ev / "keep.json").write_text("{}", encoding="utf-8")
        link = self.base / "plain-name"
        link.symlink_to(ev)
        v = self.cleaner().evaluate(link)
        self.assertFalse(v.ok)
        self.assertTrue((ev / "keep.json").exists())
        link2 = self.base / "alias"
        link2.symlink_to(path)
        for lib_only in (False, True):
            res = self.cleaner(library_only=lib_only).run([link2], apply=True)
            self.assertEqual(res[0].result, "skipped")
            self.assertTrue((path / "game" / "Library").exists())

    @unittest.skipIf(os.name == "nt", "символические ссылки")
    def test_library_only_blocks_symlinked_game_dir(self):
        path = self.make(library=False)
        other = self.make("wt-1402", 1402)
        shutil.rmtree(path / "game", ignore_errors=True)
        (path / "game").symlink_to(other / "game")
        res = self.cleaner(library_only=True).evaluate(path)
        self.assertFalse(res.ok)
        self.assertTrue((other / "game" / "Library").exists())

    def test_path_outside_base_is_blocked(self):
        path = self.make()
        c = wc.Cleaner(self.gh, snapshot=lambda: list(self.procs), slug_of=lambda _c: "o/r", cwd=self.cwd, base=self.tmp / "elsewhere", flow=self.flow)
        self.assertIn("вне каталога worktree", self.reasons(c.evaluate(path)))

    def test_process_started_after_network_checks_blocks_removal(self):
        path = self.make()
        c = self.cleaner()
        real_fetch = c._fetch_main
        calls = {"n": 0}

        def fetch(common, fresh):
            if fresh:  # Unity стартовал во время сетевых запросов повторной проверки
                self.procs = [{"pid": 31337, "cmd": "Unity", "cwd": str(path / "game")}]
            calls["n"] += 1
            return real_fetch(common, fresh)

        c._fetch_main = fetch
        res = c.run([path], apply=True)
        self.assertEqual(res[0].result, "skipped")
        self.assertIn("перепроверка", self.reasons(res[0]))
        self.assertTrue(path.exists())
        self.assertTrue((path / "game" / "Library").exists())

    def test_branch_or_head_change_between_checks_blocks(self):
        path = self.make()
        c = self.cleaner()
        real_fetch = c._fetch_main

        def fetch(common, fresh):
            if fresh:
                g(path, "checkout", "--detach")
            return real_fetch(common, fresh)

        c._fetch_main = fetch
        res = c.run([path], apply=True)
        self.assertEqual(res[0].result, "skipped")
        self.assertTrue(path.exists())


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
        out = subprocess.run(["git", "branch", "--list", "task/1401-x"], cwd=self.repo, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout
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
        self.flow.statuses[1401] = "rework"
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

        def init(s, gh=None, library_only=False, base=None, **_kw):
            real_init(s, gh, library_only, snapshot=lambda: list(self.procs), slug_of=lambda _c: "o/r", cwd=self.tmp, base=base, flow=self.flow)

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

    def test_cli_rejects_abbreviated_apply_and_hides_secret(self):
        path = self.make()
        with self.assertRaises(SystemExit):
            with redirect_stdout(StringIO()), contextlib.redirect_stderr(StringIO()):
                wc.main(["--worktrees-dir", str(self.base), "--a"])
        self.assertTrue(path.exists())
        orig = wc.GhClient
        wc.GhClient = lambda *_a, **_k: self.gh
        real_init = wc.Cleaner.__init__
        real_snap = wc.process_snapshot

        def init(s, gh=None, library_only=False, base=None, **_kw):
            real_init(s, gh, library_only, snapshot=lambda: [{"pid": 77, "cmd": f"demo --token FAKE_VALUE {path}/game", "cwd": None}],
                      slug_of=lambda _c: "o/r", cwd=self.tmp, base=base, flow=self.flow)

        wc.Cleaner.__init__ = init
        try:
            for extra in ([], ["--json"]):
                buf = StringIO()
                with redirect_stdout(buf):
                    wc.main(["--worktrees-dir", str(self.base), *extra])
                self.assertIn("pid 77", buf.getvalue())
                self.assertNotIn("FAKE_VALUE", buf.getvalue())
        finally:
            wc.GhClient = orig
            wc.Cleaner.__init__ = real_init
            wc.process_snapshot = real_snap

    def test_missing_dir_exit_2(self):
        self.assertEqual(wc.main(["--worktrees-dir", str(self.tmp / "nope")]), 2)


if __name__ == "__main__":
    unittest.main()
