#!/usr/bin/env python3
"""Single gate entrypoint. Same command locally and in CI:

    tools/check                 run every check
    tools/check --only a,b      run a subset
    tools/check --ci            hosted Linux: no Unity, no LFS smudge
    tools/check --fix-credits   regenerate CREDITS.md and THIRD_PARTY_NOTICES.md
    tools/check --list          print check names

Writes Reports/check.json. Exit code 0 only when every selected check passes.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py) (ЗР-01)
import argparse
import datetime as dt
import importlib
import json
import time
import traceback
from pathlib import Path

if sys.version_info < (3, 12):  # tools/versions.json; the sh and .cmd wrappers check this too
    sys.exit(f"tools/check: Python 3.12+ required, this is {sys.version.split()[0]} (see tools/versions.json)")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from checks import CHECKS, module_name  # noqa: E402
from checks.common import git_report_metadata, machine_label, report_tool_versions  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def run_check(name: str, repo: Path, ci: bool) -> dict:
    started = time.monotonic()
    try:
        findings = importlib.import_module(f"checks.{module_name(name)}").run(repo, ci)
    except Exception as e:  # a crashing check is a failing check, never a silent pass
        findings = [{"severity": "error", "message": f"check crashed: {e!r}",
                     "traceback": traceback.format_exc(limit=5)}]
    severities = {f["severity"] for f in findings}
    ok = "error" not in severities
    if not ok:
        status = "fail"
    elif findings and severities == {"skipped"}:
        status = "skipped"
    elif "warning" in severities:
        status = "warn"
    else:
        status = "pass"
    return {"name": name, "ok": ok, "status": status,
            "duration_s": round(time.monotonic() - started, 3), "findings": findings}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools/check", description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="comma-separated check names")
    parser.add_argument("--ci", action="store_true", help="hosted CI mode")
    parser.add_argument("--fix-credits", action="store_true", help="regenerate credits files and exit")
    parser.add_argument("--list", action="store_true", help="list checks and exit")
    parser.add_argument("--repo", type=Path, default=REPO, help=argparse.SUPPRESS)
    parser.add_argument("--report", type=Path, help="report path (default <repo>/Reports/check.json)")
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv)
    repo = args.repo.resolve()

    if args.list:
        print("\n".join(CHECKS))
        return 0
    if args.fix_credits:
        from checks import provenance
        changed = provenance.fix_credits(repo)
        print("updated: " + ", ".join(changed) if changed else "credits are up to date")
        return 0

    selected = CHECKS
    partial = args.only is not None
    if partial:
        selected = list(dict.fromkeys(n.strip() for n in args.only.split(",") if n.strip()))
        if not selected:
            print("--only selected no checks", file=sys.stderr)
            return 2
        unknown = [n for n in selected if n not in CHECKS]
        if unknown:
            print(f"unknown check(s): {', '.join(unknown)}. Known: {', '.join(CHECKS)}", file=sys.stderr)
            return 2

    repo_metadata = git_report_metadata(repo)
    results = []
    for name in selected:
        result = run_check(name, repo, args.ci)
        results.append(result)
        errors = [f for f in result["findings"] if f["severity"] in ("error", "warning")]
        print(f"[{result['status'].upper():7}] {name} ({result['duration_s']}s)")
        for f in errors[:20]:
            where = f" {f['path']}:" if f.get("path") else ""
            print(f"    {f['severity']}:{where} {f['message']}")
            if f.get("output_tail"):
                print("      " + f["output_tail"].replace("\n", "\n      "))
        if len(errors) > 20:
            print(f"    ... {len(errors) - 20} more in the report")

    ok = all(r["ok"] for r in results)
    report = {
        "schema": 2,
        **repo_metadata,
        "argv": argv,
        "machine": machine_label(),
        "tool_versions": report_tool_versions(repo),
        "partial": partial,
        "ok": ok,
        "ci": args.ci,
        "finished_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "checks": results,
    }
    report_path = args.report or repo / "Reports" / "check.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    failed = [r["name"] for r in results if not r["ok"]]
    print(f"{'OK' if ok else 'FAILED: ' + ', '.join(failed)}. Report: {report_path}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
