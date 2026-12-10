#!/usr/bin/env python3
"""Parallel fail-independent test runner (NO fail-fast, NO cascading restarts).

Runs independent test suites concurrently so a small failure in one suite
never aborts or forces a rerun of unrelated passing suites.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import concurrent.futures
import json
import os
import subprocess
import time
from pathlib import Path


def discover_python_suites(test_dir: Path) -> list[dict]:
    suites: list[dict] = []
    if not test_dir.exists():
        return suites
    for path in sorted(test_dir.glob("test_*.py")):
        suites.append(
            {
                "name": path.stem,
                "command": [sys.executable, "-m", "unittest", str(path)],
                "cwd": str(test_dir.parent),
            }
        )
    return suites


def load_suites_from_config(config_path: Path) -> list[dict]:
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return list(raw.get("suites", []))
    return list(raw)


def run_one_suite(suite: dict, timeout_sec: int) -> dict:
    name = suite["name"]
    cmd = suite["command"]
    cwd = suite.get("cwd") or os.getcwd()
    start = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            shell=isinstance(cmd, str),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        duration = round(time.monotonic() - start, 3)
        output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        tail = "\n".join(output.strip().splitlines()[-20:]) if proc.returncode != 0 else ""
        return {
            "name": name,
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "duration_sec": duration,
            "failure_tail": tail,
        }
    except subprocess.TimeoutExpired:
        duration = round(time.monotonic() - start, 3)
        return {
            "name": name,
            "passed": False,
            "returncode": 124,
            "duration_sec": duration,
            "failure_tail": f"TIMEOUT after {timeout_sec}s",
        }


def run_suites_parallel(suites: list[dict], workers: int, timeout_sec: int) -> dict:
    wall_start = time.monotonic()
    results: list[dict] = []
    max_workers = max(1, min(workers, len(suites) or 1))
    # Never fail-fast: every submitted future runs to completion independently.
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {pool.submit(run_one_suite, s, timeout_sec): s["name"] for s in suites}
        for fut in concurrent.futures.as_completed(future_map):
            results.append(fut.result())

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
    args = parser.parse_args(argv)

    suites: list[dict] = []
    if args.config:
        suites = load_suites_from_config(Path(args.config).resolve())
    else:
        default_dir = Path(args.tests_dir).resolve() if args.tests_dir else Path(__file__).resolve().parent.parent / "tests"
        suites = discover_python_suites(default_dir)

    if not suites:
        print(json.dumps({"error": "No test suites found"}, ensure_ascii=False), file=sys.stderr)
        return 2

    report = run_suites_parallel(suites, args.workers, args.timeout)
    if args.json_out:
        out_path = Path(args.json_out).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["suites_failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
