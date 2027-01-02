#!/usr/bin/env python3
"""Parallel fail-independent test runner (NO fail-fast, NO cascading restarts).

Runs independent test suites concurrently so a small failure in one suite
never aborts or forces a rerun of unrelated passing suites.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import codecs
import concurrent.futures
import errno
import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


TEST_PATTERN = "test*.py"
# tools/versions.json pins Python 3.12 (match "min") for every machine and CI, and
# tools/check.py refuses to run below it, so 3.12 is the floor of the whole gate.
MIN_PYTHON = (3, 12)
PYTHON_ENV = "PIG_PYTHON"
NO_AUTO_PYTHON_ENV = "PIG_NO_AUTO_PYTHON"
# macOS ships /usr/bin/python3 = 3.9.6, which cannot import the suites (dev#185), so the
# module above stays 3.9-parseable and only the guard below ever runs on it.
EXTRA_MINOR_PROBES = 3
MACOS_PYTHON_DIRS = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin")
RUNNER_PATH = Path(__file__).resolve()
# Import unittest before adding the PR tree to sys.path.
RUN_PYTHON_SUITE = """
import importlib
import os
import sys
import unittest
from pathlib import Path

count_path = Path(os.environ.pop("PIG_TESTS_RUN_FILE"))
path, test_dir = map(Path, sys.argv[1:3])
pattern = sys.argv[3]
full_gate = len(sys.argv) > 4 and sys.argv.pop() == "--full-gate"
sys.path[:0] = [str(test_dir), str(test_dir.parent)]
runner = unittest.TextTestRunner()
executed_modules = set()

class GateLoader(unittest.TestLoader):
    def __init__(self):
        super().__init__()
        self.loaded_modules = set()
        self._origins = {}

    def loadTestsFromModule(self, module, *args, **kwargs):
        suite = super().loadTestsFromModule(module, *args, **kwargs)
        if getattr(module, "__path__", None) is None:
            self.loaded_modules.add(module.__name__)
            self._record_origins(suite, module.__name__)
        return suite

    def _record_origins(self, test, name):
        # Package hooks can unpack suites with addTests() and re-export cases.
        if isinstance(test, unittest.BaseTestSuite):
            for child in test:
                self._record_origins(child, name)
        else:
            # Keep each leaf alive so its identity cannot be reused.
            self._origins.setdefault(id(test), (test, set()))[1].add(name)

    def modules_for_test(self, test):
        origin = self._origins.get(id(test))
        return origin[1] if origin else ()

class GateResult(runner.resultclass):
    def startTest(self, test):
        super().startTest(test)
        origins = loader.modules_for_test(test)
        if origins:
            executed_modules.update(origins)
            return
        # Dynamic suites may construct new cases at run time.
        name = type(test).__module__
        if name in loader.loaded_modules:
            executed_modules.add(name)

if path.is_dir():
    loader = GateLoader() if full_gate else unittest.defaultTestLoader
    if full_gate:
        runner.resultclass = GateResult
    suite = loader.discover(
        str(path), pattern=pattern, top_level_dir=str(test_dir)
    )
else:
    try:
        module = importlib.import_module(path.stem)
    except unittest.SkipTest as exc:
        print(f"Skipped {path.name}: {exc}")
        suite = unittest.TestSuite()
    else:
        if Path(module.__file__).resolve() != path.resolve():
            raise ImportError(f"Expected {path}, imported {module.__file__}")
        suite = unittest.defaultTestLoader.loadTestsFromModule(module, pattern=pattern)
result = runner.run(suite)
count_path.write_text(str(result.testsRun), encoding="ascii")
if result.wasSuccessful() and full_gate and path.is_dir():
    empty_modules = loader.loaded_modules - executed_modules
    for name in sorted(empty_modules):
        filename = name.replace(".", "/") + ".py"
        print(f"Full gate: {filename} ran 0 tests", file=sys.stderr)
    if empty_modules:
        sys.exit(1)
sys.exit(not result.wasSuccessful())
"""

# Classification only. Discovery always supplies the complete list of suites.
PARALLEL_SAFE = frozenset({
    "game_tools",
    "test_review_policy", "test_team_scripts", "test_docs_commands",
    "test_guard_copies", "test_guard_cr3", "test_guard_main", "test_guard_review_fixes",
    "test_install_agent_guards", "test_kb_lookup", "test_machine_inventory",
    "test_merge_audit", "test_no_bytecode", "test_parallel_runner", "test_parallel_test_runner",
    "test_team_data", "test_flow_retirement", "test_session_stats", "test_team_compat", "test_tracking_and_supervisor",
    "test_unity_and_logs", "test_worktree_guard",
})


def _rmtree_force(path: str) -> None:
    """Remove a directory tree, clearing read-only bits on failure."""
    def _handler(func, filepath, *_a):
        parent = os.path.dirname(filepath)
        try:
            os.chmod(parent, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        except OSError:
            pass
        try:
            os.chmod(filepath, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        func(filepath)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handler)
    else:
        shutil.rmtree(path, onerror=_handler)


def python_suite_isolation(path: Path) -> str:
    if path.stem not in PARALLEL_SAFE:
        return "exclusive"
    try:
        with path.open("rb") as source:
            for line in source:
                line = line.removeprefix(codecs.BOM_UTF8).strip()
                if line == b"# parallel-test: exclusive":
                    return "exclusive"
                if line and not line.startswith(b"#"):
                    break
    except OSError:
        # Let unittest report unreadable files as individual suite failures.
        pass
    return "parallel"


def discover_python_suites(test_dir: Path) -> list[dict]:
    """Shard unittest discovery into top-level files and complete package subtrees."""
    suites: list[dict] = []
    if not test_dir.is_dir():
        return suites
    for path in sorted(test_dir.iterdir()):
        if path.is_dir() and (path / "__init__.py").is_file():
            name = f"{path.name}/"
            if path.name not in PARALLEL_SAFE:
                isolation = "exclusive"
            else:
                init_py = path / "__init__.py"
                isolation = "parallel"
                try:
                    with init_py.open("rb") as f:
                        for line in f:
                            line = line.removeprefix(codecs.BOM_UTF8).strip()
                            if line == b"# parallel-test: exclusive":
                                isolation = "exclusive"
                                break
                            if line and not line.startswith(b"#"):
                                break
                except OSError:
                    pass
        elif (path.is_file() and re.match(r"[_a-z]\w*\.py$", path.name, re.IGNORECASE)
              and fnmatch.fnmatch(path.name, TEST_PATTERN)):
            name = path.stem
            isolation = python_suite_isolation(path)
        else:
            continue
        suites.append(
            {
                "name": name,
                "unittest": True,
                "command": [
                    # -I ignores PYTHONUTF8. Match the parent's decoding of CLI output.
                    sys.executable, "-I", "-B", "-X", f"utf8={sys.flags.utf8_mode}", "-c", RUN_PYTHON_SUITE,
                    str(path), str(test_dir), TEST_PATTERN,
                ],
                "cwd": str(test_dir.parent),
                "isolation": isolation,
            }
        )
    return suites


def load_suites_from_config(config_path: Path) -> list[dict]:
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("suites", [])
    if not isinstance(raw, list):
        raise ValueError("Config must contain a list of suites")
    for suite in raw:
        if not isinstance(suite, dict) or not isinstance(suite.get("name"), str) or not suite["name"]:
            raise ValueError("Each configured suite requires a non-empty name")
        if suite.get("isolation", "parallel") not in ("parallel", "exclusive"):
            raise ValueError(f"Invalid isolation for suite {suite['name']}")
    return raw


def load_failed_suites(report_path: Path) -> set[str]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    failed = report.get("failed_suites") if isinstance(report, dict) else None
    if not isinstance(failed, list) or not all(isinstance(name, str) for name in failed):
        raise ValueError("Report must contain a failed_suites list of suite names")
    return set(failed)


def select_affected_suites(suites: list[dict], files: list[str], test_dir: Path) -> list[dict]:
    repo_dir = test_dir.parent
    affected = set()
    for file in files:
        path = (repo_dir / file.replace("\\", "/")).resolve()
        stem = path.stem.casefold()
        if path.parent == test_dir and path.suffix == ".py" and stem.startswith("test_"):
            stem = stem.removeprefix("test_")
        elif path.parent == repo_dir / "tools" and path.suffix == ".py":
            if stem in {
                "team_data", "review_policy", "session_events", "session_store",
                "github_reader", "flow", "card_validation",
                "log_session", "parallel_test_runner",
            }:
                return suites
        else:
            return suites
        matches = {
            suite["name"] for suite in suites
            if suite["name"].casefold().startswith("test_")
            and stem in suite["name"].casefold().removeprefix("test_")
        }
        if not stem or not matches:
            return suites
        affected.update(matches)
    return [suite for suite in suites if suite["name"] in affected]


@contextmanager
def exclusive_lock(timeout_sec: int):
    """Serialize exclusive suites across this user's runner processes on the host."""
    if os.name == "nt":
        import msvcrt

        def acquire(lock):
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)

        def release(lock):
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        def acquire(lock):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def release(lock):
            fcntl.flock(lock, fcntl.LOCK_UN)

    deadline = time.monotonic() + timeout_sec
    # The OS releases the lock when the descriptor closes, including on process exit.
    # Keep the file so all contenders lock the same inode.
    with (Path.home() / ".pig-parallel-tests.lock").open("a+b") as lock:
        while True:
            try:
                acquire(lock)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for the shared exclusive-suite lock") from exc
                time.sleep(0.1)
        try:
            yield
        finally:
            try:
                release(lock)
            except OSError:
                pass


def run_one_suite(suite: dict, timeout_sec: int) -> dict:
    name = suite["name"]
    cmd = suite["command"]
    cwd = suite.get("cwd") or os.getcwd()
    start = time.monotonic()
    prefix_name = re.sub(r"[^\w.-]", "_", name)[:80]
    tests_run = None
    try:
        temp_dir = tempfile.mkdtemp(prefix=f"pig-test-{prefix_name}-")
        try:
            # A private log also prevents session_events's active-session fallback from
            # sending test events to a real session when the variable is absent.
            session_log = Path(temp_dir) / "session.json"
            session_log.write_text("{}", encoding="utf-8")
            env = dict(
                os.environ,
                TMPDIR=temp_dir,
                TEMP=temp_dir,
                TMP=temp_dir,
                PYTHONDONTWRITEBYTECODE="1",
                PIG_SESSION_LOG=str(session_log),
            )
            # Read unittest's count separately from arbitrary test output.
            count_path = Path(temp_dir) / "tests_run" if suite.get("unittest") else None
            if count_path:
                env["PIG_TESTS_RUN_FILE"] = str(count_path)
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                env=env,
                shell=isinstance(cmd, str),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout_sec,
            )
            if count_path and count_path.is_file():
                count = count_path.read_text(encoding="ascii")
                if not count.isdecimal():
                    raise ValueError("Invalid unittest count")
                tests_run = int(count)
        finally:
            try:
                _rmtree_force(temp_dir)
            except OSError:
                pass
        returncode = proc.returncode
        output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        tail = "\n".join(output.strip().splitlines()[-20:]) if returncode != 0 else ""
    except subprocess.TimeoutExpired:
        returncode = 124
        tail = f"TIMEOUT after {timeout_sec}s"
    except (OSError, ValueError) as exc:
        returncode = 1
        tail = f"Suite execution error: {exc}"
    return {
        "name": name,
        "tests_run": tests_run,
        "passed": returncode == 0,
        "returncode": returncode,
        "duration_sec": round(time.monotonic() - start, 3),
        "failure_tail": tail,
    }


def run_suites_parallel(suites: list[dict], workers: int, timeout_sec: int, *, full_gate: bool = False) -> dict:
    wall_start = time.monotonic()
    results: list[dict] = []
    if full_gate:
        suites = [
            dict(suite, command=[*suite["command"], "--full-gate"]) if suite.get("unittest") else suite
            for suite in suites
        ]
    parallel = [suite for suite in suites if suite.get("isolation", "parallel") == "parallel"]
    exclusive = [suite for suite in suites if suite.get("isolation") == "exclusive"]
    max_workers = max(1, min(workers, len(parallel)))
    # Never fail-fast: every submitted future runs to completion independently.
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(run_one_suite, suite, timeout_sec) for suite in parallel]
        for fut in concurrent.futures.as_completed(futures):
            results.append(fut.result())
    for suite in exclusive:
        try:
            with exclusive_lock(timeout_sec):
                results.append(run_one_suite(suite, timeout_sec))
        except OSError as exc:
            results.append({
                "name": suite["name"],
                "tests_run": None,
                "passed": False,
                "returncode": 124 if isinstance(exc, TimeoutError) else 1,
                "duration_sec": 0,
                "failure_tail": str(exc),
            })

    if full_gate:
        for result in results:
            if result["passed"] and not result["tests_run"]:
                reason = "missing unittest result" if result["tests_run"] is None else "ran 0 tests"
                result.update(passed=False, returncode=1, failure_tail=f"Full gate: {reason}")

    results.sort(key=lambda r: r["name"])
    wall_sec = round(time.monotonic() - wall_start, 3)
    sum_sec = round(sum(r["duration_sec"] for r in results), 3)
    passed = sum(1 for r in results if r["passed"])
    failed = len(results) - passed
    return {
        "parallel": True,
        "fail_fast_disabled": True,
        "workers": max_workers,
        "suites_total": len(results),
        "suites_passed": passed,
        "suites_failed": failed,
        "wall_time_sec": wall_sec,
        "sum_suite_time_sec": sum_sec,
        "failed_suites": [r["name"] for r in results if not r["passed"]],
        "results": results,
    }


def version_text(info) -> str:
    return ".".join(str(part) for part in tuple(info)[:3])


def minimum_python_text() -> str:
    return ".".join(str(part) for part in MIN_PYTHON)


def _probe_python_version(exe: str):
    """Return (major, minor) of a runnable interpreter, or None when it is unusable."""
    try:
        proc = subprocess.run(
            [exe, "-B", "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if proc.returncode != 0:
        return None
    parts = proc.stdout.strip().split(".")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        return None
    return (int(parts[0]), int(parts[1]))


def supported_python_candidates(env=None, home=None, which=None, is_macos=None) -> list[str]:
    """Interpreters to probe, newest first: $PIG_PYTHON, then PATH, then macOS install dirs."""
    env = os.environ if env is None else env
    which = shutil.which if which is None else which
    is_macos = sys.platform == "darwin" if is_macos is None else is_macos
    names = [
        "python%d.%d" % (MIN_PYTHON[0], minor)
        for minor in range(MIN_PYTHON[1] + EXTRA_MINOR_PROBES, MIN_PYTHON[1] - 1, -1)
    ]
    candidates: list[str] = []
    explicit = (env.get(PYTHON_ENV) or "").strip()
    if explicit:
        candidates.append(explicit)
    for name in names + ["python3"]:
        found = which(name)
        if found:
            candidates.append(found)
    if is_macos:
        base = Path.home() if home is None else Path(home)
        dirs = [
            (base / item[2:]) if item.startswith("~/") else Path(item)
            for item in MACOS_PYTHON_DIRS
        ]
        candidates.extend(str(directory / name) for name in names for directory in dirs)
    unique: list[str] = []
    for candidate in candidates:
        if candidate and candidate not in unique:
            unique.append(candidate)
    return unique


def resolve_supported_python(env=None, probe=None, candidates=None):
    """First interpreter that satisfies MIN_PYTHON, or None when only old Pythons exist."""
    probe = _probe_python_version if probe is None else probe
    if candidates is None:
        candidates = supported_python_candidates(env=env)
    for candidate in candidates:
        version = probe(candidate)
        if version is not None and version >= MIN_PYTHON[:2]:
            return candidate
    return None


def unsupported_python_message(version_info, detail: str) -> str:
    minimum = minimum_python_text()
    return "\n".join([
        "tools/parallel_test_runner: unsupported Python %s, this gate requires >= %s "
        "(tools/versions.json). No suites were started." % (version_text(version_info), minimum),
        detail,
        "Fix: run the gate on a supported interpreter, e.g. `python%s tools/parallel_test_runner.py "
        "--full-gate --tests-dir tests --workers 4`, or point %s at it: %s=/path/to/python%s."
        % (minimum, PYTHON_ENV, PYTHON_ENV, minimum),
        "Recommended interpreter: %s (see tools/versions.json)." % minimum,
    ])


def unsupported_python_report(version_info, detail: str) -> dict:
    return {
        "ok": False,
        "error": "unsupported_python",
        "python": version_text(version_info),
        "required_python": minimum_python_text(),
        "detail": detail,
        "parallel": True,
        "fail_fast_disabled": True,
        "workers": 0,
        "suites_total": 0,
        "suites_passed": 0,
        "suites_failed": 0,
        "wall_time_sec": 0,
        "sum_suite_time_sec": 0,
        "failed_suites": [],
        "results": [],
    }


def _report_unsupported_python(version_info, detail: str) -> None:
    # stderr carries the human text, stdout stays valid JSON for the merge gate callers.
    print(unsupported_python_message(version_info, detail), file=sys.stderr)
    print(json.dumps(unsupported_python_report(version_info, detail), indent=2, ensure_ascii=True))


def _auto_python_disabled(env: dict) -> bool:
    return (env.get(NO_AUTO_PYTHON_ENV) or "").strip().lower() not in ("", "0", "false")


def enforce_supported_python(argv, auto_allowed: bool = True, version_info=None, env=None,
                             resolve=None, run=None):
    """Return an exit code when this interpreter must not run the gate, else None.

    A plain `python3` on macOS is 3.9.6: without this guard the runner starts every suite
    and fails late inside `test_worktree_guard`, so the version is settled before discovery.
    """
    current = tuple(sys.version_info[:3]) if version_info is None else tuple(version_info[:3])
    if current[:2] >= MIN_PYTHON[:2]:
        return None
    env = dict(os.environ) if env is None else dict(env)
    explicit = (env.get(PYTHON_ENV) or "").strip()
    if not auto_allowed or _auto_python_disabled(env):
        detail = "Interpreter auto-selection was disabled (%s)." % (
            "--no-auto-python" if not auto_allowed else "%s=1" % NO_AUTO_PYTHON_ENV)
        if explicit:
            detail += " %s=%s was ignored with auto-selection off." % (PYTHON_ENV, explicit)
        _report_unsupported_python(current, detail)
        return 2
    target = (resolve_supported_python if resolve is None else resolve)(env=env)
    if target and os.path.realpath(target) != os.path.realpath(sys.executable):
        print("tools/parallel_test_runner: Python %s is below %s, re-running on %s"
              % (version_text(current), minimum_python_text(), target), file=sys.stderr)
        child_env = dict(env)
        child_env[NO_AUTO_PYTHON_ENV] = "1"  # a second old interpreter fails early instead of looping
        spawn = subprocess.run if run is None else run
        return spawn([str(target), "-B", str(RUNNER_PATH), *argv], env=child_env).returncode
    if target:
        detail = "The supported interpreter found (%s) is this running process; %s points at it." % (
            target, PYTHON_ENV)
    else:
        detail = "No interpreter >= %s was found in PATH%s. Set %s=/path/to/python%s." % (
            minimum_python_text(),
            " or the usual macOS install directories" if sys.platform == "darwin" else "",
            PYTHON_ENV, minimum_python_text())
    _report_unsupported_python(current, detail)
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run independent test suites in parallel without fail-fast."
    )
    parser.add_argument("--tests-dir", help="Directory for unittest discovery (test*.py).")
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 2))
    parser.add_argument("--timeout", type=int, default=300, help="Per-suite timeout in seconds.")
    parser.add_argument("--json-out", help="Optional path to save full JSON report.")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--full-gate", action="store_true", help="Run all discovered suites and fail if any runs 0 tests.")
    selection.add_argument("--only", help="Comma-separated suite names to run.")
    selection.add_argument("--rerun-failed", type=Path, help="Run failed suites from a JSON report.")
    selection.add_argument("--changed-files", help="Comma-separated changed paths from the repo root.")
    parser.add_argument("--config", help="JSON file defining custom suites for local runs.")
    parser.add_argument("--no-auto-python", action="store_true",
                        help="Fail with exit code 2 instead of re-running on a newer interpreter "
                             "when this Python is below %s." % minimum_python_text())
    args = parser.parse_args(argv)
    guard = enforce_supported_python(
        list(sys.argv[1:] if argv is None else argv),
        auto_allowed=not args.no_auto_python,
    )
    if guard is not None:
        return guard
    if args.full_gate and (args.config is not None or not args.tests_dir):
        parser.error("--full-gate requires --tests-dir and forbids custom suites")

    test_dir = Path(args.tests_dir) if args.tests_dir else Path(__file__).resolve().parents[1] / "tests"
    test_dir = test_dir.resolve()
    try:
        suites = load_suites_from_config(Path(args.config)) if args.config else discover_python_suites(test_dir)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    if not suites:
        print(json.dumps({"error": "No test suites found"}, ensure_ascii=False), file=sys.stderr)
        return 2

    if args.rerun_failed or args.only is not None:
        try:
            names = load_failed_suites(args.rerun_failed) if args.rerun_failed else {
                name.strip() for name in args.only.split(",")
            }
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        unknown = names.difference(suite["name"] for suite in suites)
        if unknown:
            parser.error(f"Unknown suite names: {', '.join(repr(name) for name in sorted(unknown))}")
        suites = [suite for suite in suites if suite["name"] in names]
    elif args.changed_files is not None:
        suites = select_affected_suites(suites, [file.strip() for file in args.changed_files.split(",")], test_dir)

    report = run_suites_parallel(suites, args.workers, args.timeout, full_gate=args.full_gate)
    try:
        root = Path(__file__).resolve().parent.parent
        if test_dir == root / "tests" and (root / ".git").exists():
            from dev_analytics.hooks import emit_hook_event, load_active_session_pointer
            pointer = load_active_session_pointer(root) or {}
            emit_hook_event(root, "test_result", {"test_id": "parallel_suites", "status": "failed" if report["failed_suites"] else "passed", "failed_suites": report["failed_suites"]}, contributor=pointer.get("contributor"), session_id=pointer.get("session_id"), parent_run_id=pointer.get("parent_run_id"))
    except Exception:
        pass
    if args.json_out:
        out_path = Path(args.json_out).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(report, indent=2, ensure_ascii=True))
    if sorted(item["name"] for item in report["results"]) != sorted(suite["name"] for suite in suites):
        print("Missing or unexpected suite results", file=sys.stderr)
        return 1
    if report["failed_suites"]:
        print("Failed suites: " + ", ".join(report["failed_suites"]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
