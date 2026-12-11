#!/usr/bin/env python3
"""Parallel fail-independent test runner (NO fail-fast, NO cascading restarts).

Runs independent test suites concurrently so a small failure in one suite
never aborts or forces a rerun of unrelated passing suites.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import codecs
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


def python_suite_isolation(path: Path) -> str:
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
    suites: list[dict] = []
    if not test_dir.exists():
        return suites
    for path in sorted(test_dir.glob("test_*.py")):
        suites.append(
            {
                "name": path.stem,
                "command": [sys.executable, "-B", "-m", "unittest", str(path.resolve())],
                "cwd": str(test_dir.parent),
                "isolation": python_suite_isolation(path),
            }
        )
    return suites


def load_suites_from_config(config_path: Path) -> list[dict]:
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("suites", [])
    suites = list(raw)
    for suite in suites:
        if suite.get("isolation", "parallel") not in ("parallel", "exclusive"):
            raise ValueError(f"Invalid isolation for suite {suite['name']}")
    return suites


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
            if stem in {"swarm_lib", "merge"}:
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
            shutil.rmtree(temp_dir)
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
        results.append(run_one_suite(suite, timeout_sec))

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
    parser.add_argument("--tests-dir", help="Directory containing test_*.py files.")
    parser.add_argument("--config", help="JSON file defining custom parallel suites.")
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 2))
    parser.add_argument("--timeout", type=int, default=300, help="Per-suite timeout in seconds.")
    parser.add_argument("--json-out", help="Optional path to save full JSON report.")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--only", help="Comma-separated suite names to run.")
    selection.add_argument("--rerun-failed", type=Path, help="Run failed suites from a JSON report.")
    selection.add_argument("--changed-files", help="Comma-separated changed paths from the repo root.")
    args = parser.parse_args(argv)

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

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["suites_failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
