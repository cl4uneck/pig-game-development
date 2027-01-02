import errno
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch

from tools import parallel_test_runner as runner

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import session_events


PASSING_SUITE = """
    import unittest

    class Suite(unittest.TestCase):
        def test_pass(self):
            self.assertTrue(True)
"""


class ParallelTestRunnerTests(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.root = Path(temp_dir.name)
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        self.tests = self.root / "tests"
        self.tests.mkdir()

    def test_session_store_is_shared_across_reports_and_guards(self):
        suites = [dict(name="test_session_store"), dict(name="test_guard_main"), dict(name="test_session_usage")]
        self.assertEqual(runner.select_affected_suites(suites, ["tools/session_store.py"], self.tests.resolve()), suites)

    def test_shared_tools_select_all_suites(self):
        suites = [
            dict(name="test_log_session"),
            dict(name="test_guard_main"),
            dict(name="test_session_usage"),
            dict(name="test_parallel_test_runner"),
            dict(name="test_parallel_runner"),
            dict(name="test_tracking_and_supervisor"),
            dict(name="test_worktree_guard"),
        ]
        for changed in (
            "tools/log_session.py",
            r"tools\log_session.py",
            "tools/parallel_test_runner.py",
            r"tools\parallel_test_runner.py",
        ):
            with self.subTest(changed=changed):
                self.assertEqual(
                    runner.select_affected_suites(suites, [changed], self.tests.resolve()),
                    suites,
                )

    def write_suite(self, name, body):
        path = self.tests / f"{name}.py"
        path.write_text(dedent(body).lstrip(), encoding="utf-8")
        return path

    def run_cli(self, *args):
        with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()):
            code = runner.main(["--tests-dir", str(self.tests), *args])
        return code, json.loads(output.getvalue())

    def test_child_session_log_is_isolated_in_normal_and_full_gate(self):
        parent_log = self.root / "parent.json"
        explicit_log = self.root / "explicit.json"
        parent_log.write_text('{}', encoding="utf-8")
        explicit_log.write_text('{}', encoding="utf-8")
        tools_dir = Path(runner.__file__).resolve().parent
        self.write_suite("test_child_log", f"""
            import sys
            import unittest
            sys.path.insert(0, {str(tools_dir)!r})
            import session_events

            class Suite(unittest.TestCase):
                def test_events(self):
                    event = session_events.make_event('claim', 'test/repo', 1, 'test', 'test', 'test')
                    session_events.emit_event(event)
                    self.assertTrue(session_events.emit_event(event, {str(explicit_log)!r}))
        """)
        with patch.dict(os.environ, {"PIG_SESSION_LOG": str(parent_log)}):
            parent_event = session_events.make_event('claim', 'test/repo', 2, 'parent', 'test', 'test')
            self.assertTrue(session_events.emit_event(parent_event))
            original = parent_log.read_bytes()
            for args in ((), ("--full-gate",)):
                with self.subTest(args=args):
                    code, report = self.run_cli(*args)
                    self.assertEqual(code, 0, report)
                    self.assertEqual(parent_log.read_bytes(), original)
                    self.assertEqual(os.environ["PIG_SESSION_LOG"], str(parent_log))
            self.assertEqual(len(json.loads(explicit_log.read_text())["swarm_events"]), 2)
            self.assertEqual(json.loads(parent_log.read_text())["swarm_events"], [parent_event])

    def test_python_suites_get_private_temp_and_create_no_bytecode(self):
        tools_dir = self.root / "tools"
        tools_dir.mkdir()
        (tools_dir / "runner_fixture.py").write_text("VALUE = 1\n", encoding="utf-8")
        failing, passing = "test_docs_commands", "test_kb_lookup"
        for name, peer in ((failing, passing), (passing, failing)):
            self.write_suite(name, f"""
                import json
                import os
                import sys
                import tempfile
                import time
                import unittest
                from pathlib import Path

                root = Path(__file__).resolve().parents[1]
                sys.path.insert(0, str(root / 'tools'))
                import runner_fixture

                class Suite(unittest.TestCase):
                    def test_environment(self):
                        work = Path(tempfile.gettempdir())
                        with (work / 'owned-by-one-suite').open('x') as marker:
                            marker.write(__name__)
                        (root / '{name}.json').write_text(json.dumps({{
                            key: os.environ[key] for key in
                            ('TMPDIR', 'TEMP', 'TMP', 'PYTHONDONTWRITEBYTECODE')
                        }} | {{'tempfile': str(work)}}), encoding='utf-8')
                        deadline = time.monotonic() + 10
                        while not (root / '{peer}.json').exists():
                            if time.monotonic() >= deadline:
                                self.fail('Other suite did not reach its private temp directory')
                            time.sleep(0.01)
                        self.assertTrue(sys.flags.dont_write_bytecode)
                        self.assertEqual(sys.flags.utf8_mode, {sys.flags.utf8_mode})
                        self.assertEqual(runner_fixture.VALUE, 1)
                        self.assertNotEqual(__name__, {failing!r}, 'intentional suite failure')
            """)

        suites = runner.discover_python_suites(self.tests)
        for suite in suites:
            self.assertEqual(suite["command"][:3], [sys.executable, "-I", "-B"])
            self.assertEqual(suite["isolation"], "parallel")
        report = runner.run_suites_parallel(suites, workers=2, timeout_sec=20)
        self.assertEqual(report["failed_suites"], [failing])
        self.assertIn("intentional suite failure", report["results"][0]["failure_tail"])
        self.assertEqual(report["suites_passed"], 1)
        self.assertTrue(report["fail_fast_disabled"])
        temp_dirs = set()
        for name in (failing, passing):
            env = json.loads((self.root / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(env["TMPDIR"], env["TEMP"])
            self.assertEqual(env["TMPDIR"], env["TMP"])
            work = Path(env["TMPDIR"])
            self.assertEqual(work, Path(env["tempfile"]))
            self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
            self.assertTrue(work.name.startswith(f"pig-test-{name}-"))
            self.assertFalse(work.exists())
            temp_dirs.add(work)
        self.assertEqual(len(temp_dirs), 2)
        self.assertEqual(list(self.root.rglob("__pycache__")), [])

    def test_temp_cleanup_after_timeout_and_start_failure(self):
        for error, code in ((subprocess.TimeoutExpired("test", 1), 124), (OSError("launch failed"), 1)):
            with (
                self.subTest(error=error),
                patch.object(runner.subprocess, "run", side_effect=error) as run,
                patch.object(runner, "_rmtree_force", wraps=runner._rmtree_force) as cleanup,
            ):
                report = runner.run_one_suite({"name": "test_error", "command": [sys.executable]}, 1)
                self.assertFalse(report["passed"])
                self.assertEqual(report["returncode"], code)
                temp_dir = run.call_args.kwargs["env"]["TMPDIR"]
                cleanup.assert_called_once_with(temp_dir)
                self.assertFalse(Path(temp_dir).exists())

    def test_cleanup_oserror_does_not_mask_timeout_or_suite_result(self):
        cases = (
            ("timeout", subprocess.TimeoutExpired("test", 1), False, 124, "TIMEOUT after 1s"),
            ("suite_failure", subprocess.CompletedProcess(["test"], 3, "", "boom"), False, 3, "boom"),
            ("suite_pass", subprocess.CompletedProcess(["test"], 0, "ok", ""), True, 0, ""),
        )
        for label, effect, passed, code, tail in cases:
            mock_kwargs = {"side_effect": effect} if isinstance(effect, BaseException) else {"return_value": effect}
            with (
                self.subTest(label=label),
                patch.object(runner.subprocess, "run", **mock_kwargs) as run,
                patch.object(runner, "_rmtree_force", side_effect=OSError("busy")) as cleanup,
            ):
                report = runner.run_one_suite({"name": "test_cleanup", "command": [sys.executable]}, 1)
                temp_dir = run.call_args.kwargs["env"]["TMPDIR"]
                try:
                    cleanup.assert_called_once_with(temp_dir)
                    self.assertEqual(report["passed"], passed)
                    self.assertEqual(report["returncode"], code)
                    self.assertEqual(report["failure_tail"], tail)
                finally:
                    shutil.rmtree(temp_dir, ignore_errors=True)

    def test_parallel_group_finishes_before_serial_exclusive_group(self):
        self.write_suite("test_a_exclusive", "# coding: utf-8\n\n# parallel-test: exclusive\npass\n")
        self.write_suite("test_parallel_runner", "pass\n# parallel-test: exclusive\n")
        config = self.root / "config.json"
        config.write_text(json.dumps({"suites": [
            {"name": "test_c_parallel", "command": ["unused"]},
            {"name": "test_d_exclusive", "command": ["unused"], "isolation": "exclusive"},
        ]}), encoding="utf-8")
        suites = runner.discover_python_suites(self.tests) + runner.load_suites_from_config(config)

        parallel_names = {"test_parallel_runner", "test_c_parallel"}
        finished_parallel = set()
        exclusive_calls = []
        barrier = threading.Barrier(2, timeout=5)
        lock = threading.Lock()

        def run_suite(suite, _timeout):
            name = suite["name"]
            if name in parallel_names:
                barrier.wait()  # Both parallel suites must be active before either finishes.
                with lock:
                    finished_parallel.add(name)
            else:
                with lock:
                    self.assertEqual(finished_parallel, parallel_names)
                    exclusive_calls.append(name)
                self.assertIs(threading.current_thread(), threading.main_thread())
            return {"name": name, "passed": name.startswith(("test_c", "test_d")), "duration_sec": 0}

        with patch.object(runner, "run_one_suite", side_effect=run_suite):
            report = runner.run_suites_parallel(suites, workers=4, timeout_sec=10)
        self.assertEqual(exclusive_calls, ["test_a_exclusive", "test_d_exclusive"])
        self.assertEqual(report["workers"], 2)
        self.assertEqual(report["suites_total"], 4)
        self.assertEqual(report["failed_suites"], ["test_a_exclusive", "test_parallel_runner"])

    def test_discovery_includes_unknown_files_and_nested_packages(self):
        self.write_suite("test_unknown", PASSING_SUITE)
        marker = self.root / "pattern.txt"
        self.write_suite("testlegacy", dedent(PASSING_SUITE) + dedent(f"""
            def load_tests(loader, tests, pattern):
                from pathlib import Path
                Path({str(marker)!r}).write_text(pattern, encoding="utf-8")
                return tests
        """))
        package = self.tests / "nested"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "test_failure.py").write_text("raise RuntimeError('nested failure')\n", encoding="utf-8")
        (self.root / "unittest.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
        suites = runner.discover_python_suites(self.tests)
        self.assertEqual([(s["name"], s["isolation"]) for s in suites], [
            ("nested/", "exclusive"), ("test_unknown", "exclusive"), ("testlegacy", "exclusive"),
        ])
        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 1)
        self.assertEqual(report["suites_total"], 3)
        self.assertEqual(report["failed_suites"], ["nested/"])
        self.assertIn("nested failure", report["results"][0]["failure_tail"])
        self.assertEqual(marker.read_text(encoding="utf-8"), "test*.py")

    def test_full_gate_checks_each_discovered_module_in_a_package(self):
        (self.tests / "game_tools/sub").mkdir(parents=True)
        self.write_suite("game_tools/__init__", "")
        self.write_suite("game_tools/sub/__init__", "")
        self.write_suite("game_tools/sub/test_pass", PASSING_SUITE)
        self.write_suite("game_tools/sub/test_empty", "")

        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 1, report)
        self.assertEqual(report["failed_suites"], ["game_tools/"])
        result, = report["results"]
        self.assertEqual(result["tests_run"], 1)
        self.assertIn("test_empty.py", result["failure_tail"])
        self.assertIn("0 tests", result["failure_tail"])

        code, report = self.run_cli()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["results"][0]["tests_run"], 1)

    def test_full_gate_checks_modules_explicitly_loaded_by_package(self):
        (self.tests / "nested").mkdir()
        self.write_suite("nested/test_pass", PASSING_SUITE)
        self.write_suite("nested/test_empty", "")
        for hook in ("""
            def load_tests(loader, tests, pattern):
                from . import test_pass, test_empty
                for module in (test_pass, test_empty):
                    tests.addTest(loader.loadTestsFromModule(module))
                return tests
        """, """
            def load_tests(loader, tests, pattern):
                from . import test_pass, test_empty
                for module in (test_pass, test_empty):
                    tests.addTests(loader.loadTestsFromModule(module))
                return tests
        """, """
            def load_tests(loader, tests, pattern):
                return loader.loadTestsFromNames(["nested.test_pass", "nested.test_empty"])
        """):
            with self.subTest(hook=hook):
                self.write_suite("nested/__init__", hook)
                code, report = self.run_cli("--full-gate")
                self.assertEqual(code, 1, report)
                self.assertEqual(report["failed_suites"], ["nested/"])
                result, = report["results"]
                self.assertEqual(result["tests_run"], 1)
                self.assertIn("nested/test_empty.py ran 0 tests", result["failure_tail"])

                code, report = self.run_cli()
                self.assertEqual(code, 0, report)
                self.assertEqual(report["results"][0]["tests_run"], 1)

    def test_reexport_does_not_hide_empty_source_module(self):
        (self.tests / "nested").mkdir()
        self.write_suite("nested/__init__", "")
        self.write_suite("nested/test_source", """
            import unittest

            class SharedCase(unittest.TestCase):
                def test_pass(self):
                    pass

            def load_tests(loader, tests, pattern):
                return unittest.TestSuite()
        """)
        self.write_suite("nested/test_shared", "from .test_source import SharedCase")

        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 1, report)
        result, = report["results"]
        self.assertEqual(result["tests_run"], 1)
        self.assertIn("nested/test_source.py ran 0 tests", result["failure_tail"])

        code, report = self.run_cli()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["results"][0]["tests_run"], 1)

    def test_full_gate_credits_module_reexporting_a_test_case(self):
        (self.tests / "nested").mkdir()
        self.write_suite("nested/__init__", "")
        self.write_suite("nested/helper", PASSING_SUITE)
        self.write_suite("nested/test_shared", "from .helper import Suite")

        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["results"][0]["tests_run"], 1)

    def test_full_gate_allows_package_and_named_case_or_method(self):
        (self.tests / "nested/sub").mkdir(parents=True)
        self.write_suite("nested/sub/__init__", "")
        self.write_suite("nested/sub/test_pass", PASSING_SUITE)
        self.write_suite("nested/__init__", """
            def load_tests(loader, tests, pattern):
                return loader.loadTestsFromNames([
                    "nested.sub",
                    "nested.sub.test_pass.Suite",
                    "nested.sub.test_pass.Suite.test_pass",
                ])
        """)
        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["results"][0]["tests_run"], 2)

    def test_package_load_tests_controls_discovery_and_pattern(self):
        (self.tests / "game_tools").mkdir()
        self.write_suite("game_tools/__init__", """
            from pathlib import Path
            def load_tests(loader, tests, pattern):
                return loader.discover(str(Path(__file__).parent), pattern="check_*.py")
        """)
        self.write_suite("game_tools/helper", "")
        self.write_suite("game_tools/test_ignored", "")
        self.write_suite("game_tools/check_pass", PASSING_SUITE)
        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["results"][0]["tests_run"], 1)

        self.write_suite("game_tools/check_empty", """
            import unittest
            class NoTests(unittest.TestSuite):
                def run(self, result):
                    return result
            def load_tests(loader, tests, pattern):
                return NoTests([unittest.FunctionTestCase(lambda: None)])
        """)
        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 1, report)
        self.assertIn("check_empty.py", report["results"][0]["failure_tail"])

    def test_discovery_parallel_safe_package(self):
        safe_pkg = self.tests / "game_tools"
        safe_pkg.mkdir()
        (safe_pkg / "__init__.py").write_text("", encoding="utf-8")
        (safe_pkg / "test_pass.py").write_text(dedent("""\
            import unittest
            class T(unittest.TestCase):
                def test_ok(self): pass
        """), encoding="utf-8")
        suites = runner.discover_python_suites(self.tests)
        self.assertEqual(suites[0]["name"], "game_tools/")
        self.assertEqual(suites[0]["isolation"], "parallel")

    def test_discovery_parallel_safe_package_exclusive_marker(self):
        pkg = self.tests / "game_tools"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("# parallel-test: exclusive\n", encoding="utf-8")
        (pkg / "test_pass.py").write_text("pass\n", encoding="utf-8")
        suites = runner.discover_python_suites(self.tests)
        self.assertEqual(suites[0]["isolation"], "exclusive")

    def test_rmtree_force_removes_readonly_files(self):
        tmp = Path(tempfile.mkdtemp(dir=str(self.root)))
        sub = tmp / "nested_dir"
        sub.mkdir()
        readonly_file = sub / "locked.txt"
        readonly_file.write_text("content", encoding="utf-8")
        readonly_file.chmod(0o444)
        sub.chmod(0o555)
        runner._rmtree_force(str(tmp))
        self.assertFalse(tmp.exists())

    def test_existing_classification_can_opt_out_of_parallel(self):
        path = self.write_suite("test_parallel_runner", "# parallel-test: exclusive\npass\n")
        self.assertEqual(runner.python_suite_isolation(path), "exclusive")

    def test_exclusive_lock_contention_is_a_failure(self):
        suite = {"name": "suite", "command": [sys.executable, "-c", "pass"], "isolation": "exclusive"}
        with runner.exclusive_lock(1):
            report = runner.run_suites_parallel([suite], workers=1, timeout_sec=0)
        self.assertEqual(report["failed_suites"], ["suite"])
        self.assertEqual(report["results"][0]["returncode"], 124)
        self.assertIn("shared exclusive-suite lock", report["results"][0]["failure_tail"])

    def test_exclusive_lock_windows_seeks_and_unlocks_byte_zero(self):
        lock_file = self.root / ".pig-parallel-tests.lock"
        lock_file.write_bytes(b"existing")
        calls = []
        attempts = {"count": 0}

        def fake_locking(fd, mode, nbytes):
            pos = os.lseek(fd, 0, os.SEEK_CUR)
            calls.append((pos, mode, nbytes))
            if mode == 2 and attempts["count"] == 0:
                attempts["count"] += 1
                raise OSError(errno.EACCES, "locked")
            if mode == 2:
                # Move fd away from 0 to confirm release seeks back to byte 0.
                os.lseek(fd, 0, os.SEEK_END)

        fake_msvcrt = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0, locking=fake_locking)
        with (
            patch.object(runner.os, "name", "nt"),
            patch.dict(sys.modules, {"msvcrt": fake_msvcrt}),
            patch.object(runner.time, "sleep"),
        ):
            with runner.exclusive_lock(5):
                pass
            self.assertEqual(calls, [(0, 2, 1), (0, 2, 1), (0, 0, 1)])

            calls.clear()
            with self.assertRaisesRegex(RuntimeError, "body failure"):
                with runner.exclusive_lock(5):
                    raise RuntimeError("body failure")
            self.assertEqual(calls, [(0, 2, 1), (0, 0, 1)])

    def test_config_requires_a_suite_name(self):
        config = self.root / "config.json"
        config.write_text('{"suites": [{"isolation": "invalid"}]}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "requires a non-empty name"):
            runner.load_suites_from_config(config)

    def test_full_gate_rejects_filters_and_custom_suites(self):
        for flag in ("--config", "--only", "--rerun-failed", "--changed-files"):
            with self.subTest(flag=flag), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                self.run_cli("--full-gate", flag, "unused")
            self.assertEqual(error.exception.code, 2)

    def test_full_gate_rejects_empty_module_and_reports_count(self):
        self.write_suite("test_empty", "")
        self.write_suite("test_passes", PASSING_SUITE)
        report_path = self.root / "report.json"
        code, report = self.run_cli("--full-gate", "--json-out", str(report_path))
        self.assertEqual(code, 1, report)
        self.assertEqual(json.loads(report_path.read_text(encoding="utf-8")), report)
        self.assertEqual(report["failed_suites"], ["test_empty"])
        self.assertEqual((report["suites_failed"], report["suites_passed"]), (1, 1))
        empty, passing = report["results"]
        self.assertFalse(empty["passed"])
        self.assertEqual(empty["returncode"], 1)
        self.assertEqual(empty["tests_run"], 0)
        self.assertIn("0 tests", empty["failure_tail"])
        self.assertEqual(passing["tests_run"], 1)

        code, report = self.run_cli("--only", "test_empty")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["results"][0]["tests_run"], 0)

    def test_full_gate_counts_passing_skipped_and_subtests_like_unittest(self):
        self.write_suite("test_passes", PASSING_SUITE)
        self.write_suite("test_skipped", """
            import unittest
            @unittest.skip("not supported")
            class Suite(unittest.TestCase):
                def test_skip(self): pass
        """)
        self.write_suite("test_subtests", """
            import unittest
            class Suite(unittest.TestCase):
                def test_values(self):
                    for n in range(3):
                        with self.subTest(n=n):
                            self.assertGreaterEqual(n, 0)
        """)
        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["failed_suites"], [])
        self.assertEqual([r["tests_run"] for r in report["results"]], [1, 1, 1])

    def test_full_gate_rejects_import_skip_and_early_success_without_result(self):
        self.write_suite("test_skip", "import unittest\nraise unittest.SkipTest('unavailable')\n")
        self.write_suite("test_exit", "raise SystemExit(0)\n")
        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 1, report)
        self.assertEqual(report["failed_suites"], ["test_exit", "test_skip"])
        early_exit, skipped = report["results"]
        self.assertIsNone(early_exit["tests_run"])
        self.assertIn("missing", early_exit["failure_tail"].lower())
        self.assertEqual(skipped["tests_run"], 0)

    def test_full_gate_preserves_errors_before_first_test(self):
        self.write_suite("test_import", "raise ImportError('broken import')\n")
        self.write_suite("test_setup", """
            import unittest
            def setUpModule():
                raise RuntimeError("broken setup")
            class Suite(unittest.TestCase):
                def test_unreachable(self): pass
        """)
        code, report = self.run_cli("--full-gate")
        self.assertEqual(code, 1, report)
        self.assertEqual(report["failed_suites"], ["test_import", "test_setup"])
        import_error, setup_error = report["results"]
        self.assertIsNone(import_error["tests_run"])
        self.assertIn("broken import", import_error["failure_tail"])
        self.assertEqual(setup_error["tests_run"], 0)
        self.assertIn("broken setup", setup_error["failure_tail"])

    def test_ci_runs_full_gate_on_tests_directory(self):
        workflow = Path(runner.__file__).resolve().parents[1] / ".github/workflows/checks.yml"
        self.assertRegex(workflow.read_text(encoding="utf-8"),
                         r"(?m)^ +run: python3 tools/parallel_test_runner\.py "
                         r"--full-gate --tests-dir tests(?: --workers \d+)? *$")

    def test_full_gate_rejects_a_missing_result(self):
        self.write_suite("test_missing", PASSING_SUITE)
        empty = runner.run_suites_parallel([], workers=1, timeout_sec=1)
        with patch.object(runner, "run_suites_parallel", return_value=empty):
            code, _ = self.run_cli("--full-gate")
        self.assertEqual(code, 1)

    def test_full_gate_runs_queued_suites_after_a_parallel_failure(self):
        failing = "test_docs_commands"
        self.write_suite(failing, "raise RuntimeError('first parallel suite failed')\n")
        self.write_suite("test_kb_lookup", PASSING_SUITE)
        self.write_suite("test_unknown", PASSING_SUITE)

        code, report = self.run_cli("--full-gate", "--workers", "1")

        self.assertEqual(code, 1)
        self.assertEqual(report["failed_suites"], [failing])
        self.assertEqual([(item["name"], item["returncode"]) for item in report["results"]], [
            (failing, 1), ("test_kb_lookup", 0), ("test_unknown", 0),
        ])

    def test_cli_reruns_only_failures_from_previous_json_report(self):
        self.write_suite("test_passes", PASSING_SUITE)
        self.write_suite("test_fails", "raise RuntimeError('first run failure')\n")
        report_path = self.root / "report.json"
        code, report = self.run_cli("--json-out", str(report_path))
        self.assertEqual(code, 1)
        self.assertEqual(report["suites_total"], 2)
        self.assertEqual(report["failed_suites"], ["test_fails"])
        self.assertIn("first run failure", report["results"][0]["failure_tail"])

        self.write_suite("test_fails", PASSING_SUITE)
        self.write_suite("test_passes", "raise RuntimeError('must not rerun this suite')\n")
        code, report = self.run_cli("--rerun-failed", str(report_path), "--json-out", str(report_path))
        self.assertEqual(code, 0)
        self.assertEqual([item["name"] for item in report["results"]], ["test_fails"])
        code, report = self.run_cli("--rerun-failed", str(report_path))
        self.assertEqual(code, 0)
        self.assertEqual(report["suites_total"], 0)

    def test_cli_selectors_and_full_run_fallback(self):
        names = ["test_alpha", "test_alpha_extra", "test_beta"]
        for name in names:
            self.write_suite(name, PASSING_SUITE)

        cases = [
            ("--only", "test_beta,test_alpha", ["test_alpha", "test_beta"]),
            ("--changed-files", "tests/test_alpha.py", names[:2]),
            ("--changed-files", r"tools\alpha.py", names[:2]),
            ("--changed-files", "tools/alpha.py,tests/test_beta.py", names),
            ("--changed-files", "tools/alpha.py,tools/session_events.py", names),
            ("--changed-files", "tools/review_policy.py", names),
            ("--changed-files", "tools/unknown.py", names),
            ("--changed-files", "README.md", names),
        ]
        for flag, value, expected in cases:
            with self.subTest(flag=flag, value=value):
                code, report = self.run_cli(flag, value)
                self.assertEqual(code, 0, report)
                self.assertEqual([item["name"] for item in report["results"]], expected)


if __name__ == "__main__":
    unittest.main()
