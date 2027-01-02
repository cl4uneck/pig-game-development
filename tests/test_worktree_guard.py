import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import parallel_test_runner as ptr  # noqa: E402
import worktree_guard as wg  # noqa: E402


class TestWorktreeGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pig_test_wt_"))
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-b", "main"], cwd=self.repo, check=True, capture_output=True, timeout=60)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.repo, check=True, timeout=60)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=self.repo, check=True, timeout=60)
        (self.repo / "README.md").write_text("# init\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=self.repo, check=True, timeout=60)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.repo, check=True, capture_output=True, timeout=60)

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
            timeout=60,
        )
        wt_info = wg.inspect_checkout(wt_dir)
        self.assertTrue(wt_info["is_linked_worktree"])
        self.assertFalse(wt_info["is_protected_branch"])
        self.assertTrue(wt_info["safe_for_work"])

    def test_session_logs_is_reserved_even_for_owner(self):
        for ref in ("master", "session-logs", "refs/heads/session-logs", "HEAD:session-logs", ":session-logs"):
            self.assertFalse(wg.check_push_allowed(ref, owner_approved=True)[0])

    def test_push_guard_blocks_main_without_owner_approval(self) -> None:
        allowed, _ = wg.check_push_allowed("main", owner_approved=False)
        self.assertFalse(allowed)
        allowed_ok, _ = wg.check_push_allowed("main", owner_approved=True)
        self.assertTrue(allowed_ok)
        allowed_feat, _ = wg.check_push_allowed("m0/setup", owner_approved=False)
        self.assertTrue(allowed_feat)

        hook = wg.install_pre_push_hook(self.repo)
        self.assertEqual(hook.read_bytes(), (ROOT / ".githooks/pre-push").read_bytes())
        self.assertIn("refs/heads/main", hook.read_text(encoding="utf-8"))


class _FakeCompleted:
    def __init__(self, returncode: int) -> None:
        self.returncode = returncode


class TestRunnerPythonGuard(unittest.TestCase):
    """dev#185: an unsupported interpreter must stop or switch before any suite starts."""

    def _enforce(self, argv=("--only", "test_worktree_guard"), **kwargs):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ptr.enforce_supported_python(list(argv), **kwargs)
        return code, out.getvalue(), err.getvalue()

    def test_supported_interpreter_runs_in_process_without_subprocess(self) -> None:
        def boom(**_kwargs):
            raise AssertionError("must not look for another interpreter")

        code = self._enforce(version_info=sys.version_info, resolve=boom)[0]
        self.assertIsNone(code)
        code = self._enforce(version_info=(3, 12, 0), resolve=boom)[0]
        self.assertIsNone(code)
        code = self._enforce(version_info=(3, 13, 1), resolve=boom)[0]
        self.assertIsNone(code)

    def test_candidate_order_prefers_explicit_then_path_then_macos_dirs(self) -> None:
        home = tempfile.gettempdir()
        candidates = ptr.supported_python_candidates(
            env={"PIG_PYTHON": "/opt/custom/python3.13", ptr.NO_AUTO_PYTHON_ENV: "1"},
            home=home,
            which=lambda name: "/usr/local/bin/%s" % name if name in ("python3.12", "python3") else None,
            is_macos=True,
        )
        names = [Path(name).name for name in candidates]
        self.assertEqual(candidates[0], "/opt/custom/python3.13")
        # $PIG_PYTHON first, then PATH hits, then the macOS install directories.
        self.assertEqual(candidates[1], "/usr/local/bin/python3.12")
        self.assertEqual(candidates[2], "/usr/local/bin/python3")
        self.assertTrue(candidates[3].startswith(home))
        self.assertEqual(len(candidates), len(set(candidates)))
        self.assertTrue(minors := {int(name.split(".")[-1]) for name in names if name != "python3"})
        self.assertTrue(all(minor >= ptr.MIN_PYTHON[1] for minor in minors), sorted(minors))
        self.assertEqual(minors, set(range(ptr.MIN_PYTHON[1], ptr.MIN_PYTHON[1] + ptr.EXTRA_MINOR_PROBES + 1)))
        # An empty PIG_PYTHON must not become a candidate, and off-macOS must skip the home dirs.
        self.assertEqual(ptr.supported_python_candidates(env={"PIG_PYTHON": "  "}, which=lambda _n: None, is_macos=False),
                         [])

    def test_resolve_skips_unusable_interpreters(self) -> None:
        table = {
            "/bin/python3.9": (3, 9),
            "/bin/python3.12": (3, 12),
            "/bin/python3.13": (3, 13),
            "/bin/broken": None,
        }
        pick = lambda exe: table.get(exe, "unexpected-probe:%s" % exe)
        self.assertEqual(
            ptr.resolve_supported_python(probe=pick, candidates=["/bin/broken", "/bin/python3.9", "/bin/python3.13", "/bin/python3.12"]),
            "/bin/python3.13",
        )
        self.assertIsNone(ptr.resolve_supported_python(probe=pick, candidates=["/bin/broken", "/bin/python3.9"]))

    def test_early_fail_without_auto_python_is_exit_code_two(self) -> None:
        def boom(**_kwargs):
            raise AssertionError("no probing allowed once auto-selection is off")

        for env in ({"PIG_NO_AUTO_PYTHON": "1"}, {}):
            kwargs = {"version_info": (3, 9, 6), "env": env, "resolve": boom}
            if not env:
                kwargs["auto_allowed"] = False
            code, out, err = self._enforce(**kwargs)
            self.assertEqual(code, 2)
            report = json.loads(out)
            self.assertFalse(report["ok"])
            self.assertEqual(report["error"], "unsupported_python")
            self.assertEqual((report["suites_total"], report["results"]), (0, []))
            self.assertEqual(report["python"], "3.9.6")
            self.assertEqual(report["required_python"], "3.12")
            self.assertIn("PIG_PYTHON=", err)
            self.assertIn("python3.12 tools/parallel_test_runner.py", err)
            self.assertIn("No suites were started", err)

    def test_rerun_on_supported_python_forwards_exit_code_and_stops_looping(self) -> None:
        seen = {}

        def fake_run(cmd, env=None):
            seen["cmd"] = cmd
            seen["env"] = env
            return _FakeCompleted(7)

        code, _out, err = self._enforce(
            version_info=(3, 9, 6),
            env={"PATH": "/usr/bin"},
            resolve=lambda **_kwargs: "/opt/venv/bin/python3.13",
            run=fake_run,
        )
        self.assertEqual(code, 7)
        self.assertEqual(seen["cmd"][0], "/opt/venv/bin/python3.13")
        self.assertEqual(seen["cmd"][1:3], ["-B", str(ptr.RUNNER_PATH)])
        self.assertEqual(seen["cmd"][3:], ["--only", "test_worktree_guard"])
        self.assertEqual(seen["env"][ptr.NO_AUTO_PYTHON_ENV], "1")  # the child cannot re-exec again
        self.assertIn("re-running on /opt/venv/bin/python3.13", err)

    def test_early_fail_when_no_supported_python_exists(self) -> None:
        code, out, err = self._enforce(version_info=(3, 9, 6), env={}, resolve=lambda **_kwargs: None)
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out)["ok"])
        self.assertIn("No interpreter >= 3.12 was found", err)

    def test_early_fail_when_the_only_hit_is_this_interpreter(self) -> None:
        code, _out, err = self._enforce(
            version_info=(3, 9, 6), env={}, resolve=lambda **_kwargs: sys.executable)
        self.assertEqual(code, 2)
        self.assertIn("is this running process", err)


@unittest.skipIf(sys.platform != "darwin", "macOS ships /usr/bin/python3 = 3.9")
class TestSystemPythonOnMacOS(unittest.TestCase):
    """Live check against the real system interpreter, the reproducer from dev#185."""

    # The auto-selected run executes this module again, so nested runs stop at the unit tests.
    NESTED_ENV = "PIG_WORKTREE_GUARD_NESTED"

    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get(cls.NESTED_ENV):
            raise unittest.SkipTest("inner run of the live system-python check")
        cls.system_python = shutil.which("python3.9") or "/usr/bin/python3"
        version = ptr._probe_python_version(cls.system_python)
        if version is None or version >= ptr.MIN_PYTHON[:2]:
            raise unittest.SkipTest("no unsupported system python3 on this machine")
        cls.version = version

    def _run(self, extra_env):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **{self.NESTED_ENV: "1"})
        env.update(extra_env)
        start = time.monotonic()
        proc = subprocess.run(
            [self.system_python, str(ROOT / "tools" / "parallel_test_runner.py"),
             "--only", "test_worktree_guard"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        return proc, time.monotonic() - start

    def test_only_system_python_fails_early_with_instructions(self) -> None:
        proc, elapsed = self._run({"PIG_NO_AUTO_PYTHON": "1"})
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertLess(elapsed, 10, "the guard must not start the suites")
        report = json.loads(proc.stdout)
        self.assertFalse(report["ok"])
        self.assertEqual(report["suites_total"], 0)
        self.assertIn("PIG_PYTHON=", proc.stderr)

    def test_system_python_selects_a_supported_interpreter(self) -> None:
        if ptr.resolve_supported_python(env=os.environ) is None:
            raise unittest.SkipTest("no interpreter >= %s available" % ".".join(map(str, ptr.MIN_PYTHON)))
        proc, _elapsed = self._run({"PIG_NO_AUTO_PYTHON": ""})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["suites_passed"])


if __name__ == "__main__":
    unittest.main()
