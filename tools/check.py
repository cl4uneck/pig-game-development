#!/usr/bin/env python3
"""Single gate entrypoint. Same command locally and in CI:

    tools/check                 run every check
    tools/check --only a,b      run a subset
    tools/check --changed-since <base>  select checks for changes since the merge base
    tools/check --ci            hosted Linux: no Unity, no LFS smudge
    tools/check --fix-credits   regenerate CREDITS.md and THIRD_PARTY_NOTICES.md
    tools/check --list          print check names

Writes Reports/runs/<run-id>/check.json and publishes the latest report to
Reports/check.json (or --report). Exit code 0 means no errors, not that a blocked
check passed. For game/ or sim/ changes the author must supply a local Unity gate report.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py) (ЗР-01)
import argparse
import datetime as dt
import errno
import importlib
import json
import os
import tempfile
import time
import traceback
from fnmatch import fnmatchcase
from pathlib import Path
from typing import BinaryIO

if os.name == "nt":
    import msvcrt
else:
    import fcntl

if sys.version_info < (3, 12):  # tools/versions.json; the sh and .cmd wrappers check this too
    sys.exit(f"tools/check: Python 3.12+ required, this is {sys.version.split()[0]} (see tools/versions.json)")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from checks import CHECKS, module_name  # noqa: E402
from checks.common import git, git_report_metadata, machine_label, report_tool_versions, split_z  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def changed_paths(repo: Path, merge_base: str) -> list[str]:
    # Treat renames as a deletion and an addition so both paths select checks.
    diff = ("diff", "--name-only", "-z", "--no-renames", "--no-ext-diff",
            "--no-relative", "--ignore-submodules=none")
    paths = set()
    for args in ((*diff, merge_base, "HEAD", "--"),
                 (*diff, "--cached", "HEAD", "--"),
                 (*diff, "--"),
                 ("ls-files", "-z", "--others", "--exclude-standard")):
        paths.update(split_z(git(repo, *args)))
    return sorted(paths)


def load_check_map(repo: Path) -> tuple[list[str], dict[str, list[str]]]:
    mapping = json.loads((repo / "tools" / "check-map.json").read_text(encoding="utf-8"))
    if not isinstance(mapping, dict) or set(mapping) != {"always", "paths"}:
        raise ValueError("expected 'always' and 'paths' in tools/check-map.json")
    always, rules = mapping["always"], mapping["paths"]
    if not isinstance(rules, dict) or not rules or not always:
        raise ValueError("tools/check-map.json requires always-on checks and path rules")
    mapped = set()
    for names in (always, *rules.values()):
        if not isinstance(names, list) or any(name not in CHECKS for name in names):
            raise ValueError("tools/check-map.json contains an invalid check list")
        mapped.update(names)
    if mapped != set(CHECKS):
        raise ValueError("tools/check-map.json must account for every registered check")
    return always, rules


def select_checks_by_path(paths: list[str], always: list[str],
                          rules: dict[str, list[str]]) -> dict[str, str]:
    """Match case-sensitive globs against Git paths, with '*' spanning subdirectories."""
    selected = dict.fromkeys(always, "always-run file check")
    for path in paths:
        if "/" not in path or any(part.startswith(".") for part in path.split("/")):
            raise ValueError(f"root or configuration path {path!r}")
        matching = [names for pattern, names in rules.items() if fnmatchcase(path, pattern)]
        if not matching:
            raise ValueError(f"unmapped path {path!r}")
        for names in matching:
            for name in names:
                selected.setdefault(name, f"matched changed path {path!r}")
    return selected


def path_selection(repo: Path, base: str, ci: bool) -> dict:
    merge_base = None
    if ci or os.environ.get("CI", "").lower() in {"1", "true"}:
        selected = dict.fromkeys(CHECKS, "full run in CI")
    else:
        try:
            if git(repo, "branch", "--show-current").strip() == b"main":
                selected = dict.fromkeys(CHECKS, "full run on main")
            else:
                commit = git(repo, "rev-parse", "--verify", "--end-of-options",
                             f"{base}^{{commit}}").decode("ascii").strip()
                merge_base = git(repo, "merge-base", commit, "HEAD").decode("ascii").strip()
                always, rules = load_check_map(repo)
                selected = select_checks_by_path(changed_paths(repo, merge_base), always, rules)
        except (OSError, RuntimeError, ValueError) as exc:
            selected = dict.fromkeys(CHECKS, f"full run because path selection failed: {exc}")
    return {
        "base": base,
        "merge_base": merge_base,
        "selected": {name: selected[name] for name in CHECKS if name in selected},
        "skipped": {name: "no changed path matched this check" for name in CHECKS if name not in selected},
    }


def acquire_run_lock(lock_file: BinaryIO) -> bool:
    # Keep the file in place so every process locks the same file. The OS
    # releases the lock on close or process exit, including a forced kill.
    try:
        if os.name == "nt":
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EAGAIN):
            raise
        return False
    return True


def publish_report(path: Path, report_text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix=".check-")
    temporary_path = Path(filename)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as staging:
            staging.write(report_text)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def run_check(name: str, repo: Path, ci: bool, run_dir: Path) -> dict:
    started = time.monotonic()
    try:
        check = importlib.import_module(f"checks.{module_name(name)}")
        kwargs = {"run_dir": run_dir} if name == "dotnet-test" else {}
        findings = check.run(repo, ci, **kwargs)
    except Exception as e:  # a crashing check is a failing check, never a silent pass
        findings = [{"severity": "error", "message": f"check crashed: {e!r}",
                     "traceback": traceback.format_exc(limit=5)}]
    severities = {f["severity"] for f in findings}
    ok = "error" not in severities
    if not ok:
        status = "fail"
    elif "blocked" in severities:
        status = "blocked"
    elif findings and severities == {"skipped"}:
        status = "skipped"
    elif "warning" in severities:
        status = "warn"
    else:
        status = "pass"
    return {"name": name, "ok": ok, "status": status,
            "duration_s": round(time.monotonic() - started, 3), "findings": findings}


def main(argv: list[str] | None = None) -> int:
    # Paths and findings can contain characters outside a Windows console's code page.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(prog="tools/check", description=__doc__.splitlines()[0])
    selection_args = parser.add_mutually_exclusive_group()
    selection_args.add_argument("--only", help="comma-separated check names")
    selection_args.add_argument("--changed-since", metavar="BASE",
                                help="select checks for committed and local changes since the merge base "
                                     "(full run on main, in CI or when selection is uncertain)")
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
    selected = CHECKS
    partial = args.only is not None and not args.fix_credits
    if partial:
        selected = list(dict.fromkeys(n.strip() for n in args.only.split(",") if n.strip()))
        if not selected:
            print("--only selected no checks", file=sys.stderr)
            return 2
        unknown = [n for n in selected if n not in CHECKS]
        if unknown:
            print(f"unknown check(s): {', '.join(unknown)}. Known: {', '.join(CHECKS)}", file=sys.stderr)
            return 2

    reports_dir = repo / "Reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    lock_path = reports_dir / "check.lock"
    with lock_path.open("a+b") as lock_file:
        if not acquire_run_lock(lock_file):
            print(f"tools/check: another check is running in this worktree ({lock_path}). "
                  "Retry after it finishes.", file=sys.stderr)
            return 2
        if args.fix_credits:
            from checks import provenance
            changed = provenance.fix_credits(repo)
            print("updated: " + ", ".join(changed) if changed else "credits are up to date")
            return 0
        selection = None
        if args.changed_since is not None:
            selection = path_selection(repo, args.changed_since, args.ci)
            selected = list(selection["selected"])
            partial = bool(selection["skipped"])
        return run_checks(repo, selected, args.ci, partial, argv, args.report or reports_dir / "check.json",
                          selection=selection)


def run_checks(repo: Path, selected: list[str], ci: bool, partial: bool, argv: list[str],
               report_path: Path, *, selection: dict | None = None) -> int:
    repo_metadata = git_report_metadata(repo)
    head = (repo_metadata["repo"]["head"] or "unborn")[:12]
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    run_dir = repo / "Reports" / "runs" / f"{head}-{timestamp}-{os.getpid()}"
    run_dir.mkdir(parents=True)
    print(f"Run directory: {run_dir}", flush=True)

    results = []
    for name in selected:
        result = run_check(name, repo, ci, run_dir)
        results.append(result)
        errors = [f for f in result["findings"] if f["severity"] in ("error", "warning", "blocked")]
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
        "ci": ci,
        "finished_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "checks": results,
    }
    if selection is not None:
        report["selection"] = selection
    report_text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    (run_dir / "check.json").write_text(report_text, encoding="utf-8")
    try:
        if (repo / ".git").exists():
            from dev_analytics.hooks import emit_hook_event, load_active_session_pointer
            pointer = load_active_session_pointer(repo)
            if pointer and pointer.get("contributor"):
                emit_hook_event(repo, "check_run", {"check_id": run_dir.name, "status": "passed" if ok else "failed"}, contributor=pointer.get("contributor"), session_id=pointer.get("session_id"), run_id=run_dir.name, parent_run_id=pointer.get("parent_run_id"))
    except Exception:
        pass
    publish_report(report_path, report_text)
    failed = [r["name"] for r in results if not r["ok"]]
    print(f"{'OK' if ok else 'FAILED: ' + ', '.join(failed)}. Report: {report_path}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
