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
# Import unittest before adding the PR tree to sys.path.
RUN_PYTHON_SUITE = """
import importlib
import sys
import unittest
from pathlib import Path

path, test_dir = map(Path, sys.argv[1:3])
pattern = sys.argv[3]
sys.path[:0] = [str(test_dir), str(test_dir.parent)]
if path.is_dir():
    suite = unittest.defaultTestLoader.discover(
        str(path), pattern=pattern, top_level_dir=str(test_dir)
    )
else:
    try:
        module = importlib.import_module(path.stem)
    except unittest.SkipTest as exc:
        print(f"Skipped {path.name}: {exc}")
        sys.exit(0)
    if Path(module.__file__).resolve() != path.resolve():
        raise ImportError(f"Expected {path}, imported {module.__file__}")
    suite = unittest.defaultTestLoader.loadTestsFromModule(module, pattern=pattern)
sys.exit(not unittest.TextTestRunner().run(suite).wasSuccessful())
"""

# Classification only. Discovery always supplies the complete list of suites.
PARALLEL_SAFE = frozenset({
    "game_tools",
    "test_continue_work_commands", "test_continue_work_scripts", "test_docs_commands",
    "test_guard_copies", "test_guard_cr3", "test_guard_main", "test_guard_review_fixes",
    "test_install_agent_guards", "test_kb_lookup", "test_machine_inventory",
    "test_merge_audit", "test_no_bytecode", "test_parallel_runner", "test_parallel_test_runner",
    "test_swarm_board", "test_swarm_claim", "test_swarm_github_setup", "test_swarm_lib",
    "test_swarm_queue", "test_swarm_queue_review", "test_swarm_seed", "test_swarm_self_improve",
    "test_swarm_stats", "test_team_compat", "test_tracking_and_supervisor",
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
                "command": [
                    sys.executable, "-I", "-B", "-c", RUN_PYTHON_SUITE,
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
            if stem in {"swarm_lib", "swarm_rules"}:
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
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        def acquire(lock):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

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
        yield


def run_one_suite(suite: dict, timeout_sec: int) -> dict:
    name = suite["name"]
    cmd = suite["command"]
    cwd = suite.get("cwd") or os.getcwd()
    start = time.monotonic()
    prefix_name = re.sub(r"[^\w.-]", "_", name)[:80]
    try:
        temp_dir = tempfile.mkdtemp(prefix=f"pig-test-{prefix_name}-")
        try:
            env = dict(
                os.environ,
                TMPDIR=temp_dir,
                TEMP=temp_dir,
                TMP=temp_dir,
                PYTHONDONTWRITEBYTECODE="1",
            )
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
        finally:
            _rmtree_force(temp_dir)
        returncode = proc.returncode
        output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        tail = "\n".join(output.strip().splitlines()[-20:]) if returncode != 0 else ""
    except subprocess.TimeoutExpired:
        returncode = 124
        tail = f"TIMEOUT after {timeout_sec}s"
    except OSError as exc:
        returncode = 1
        tail = f"Suite execution error: {exc}"
    return {
        "name": name,
        "passed": returncode == 0,
        "returncode": returncode,
        "duration_sec": round(time.monotonic() - start, 3),
        "failure_tail": tail,
    }


def run_suites_parallel(suites: list[dict], workers: int, timeout_sec: int) -> dict:
    wall_start = time.monotonic()
    results: list[dict] = []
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
                "passed": False,
                "returncode": 124 if isinstance(exc, TimeoutError) else 1,
                "duration_sec": 0,
                "failure_tail": str(exc),
            })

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run independent test suites in parallel without fail-fast."
    )
    parser.add_argument("--tests-dir", help="Directory for unittest discovery (test*.py).")
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 2))
    parser.add_argument("--timeout", type=int, default=300, help="Per-suite timeout in seconds.")
    parser.add_argument("--json-out", help="Optional path to save full JSON report.")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--full-gate", action="store_true", help="Run all discovered suites (full check before merging a PR).")
    selection.add_argument("--only", help="Comma-separated suite names to run.")
    selection.add_argument("--rerun-failed", type=Path, help="Run failed suites from a JSON report.")
    selection.add_argument("--changed-files", help="Comma-separated changed paths from the repo root.")
    parser.add_argument("--config", help="JSON file defining custom suites for local runs.")
    args = parser.parse_args(argv)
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

    report = run_suites_parallel(suites, args.workers, args.timeout)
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
