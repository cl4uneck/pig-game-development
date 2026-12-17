#!/usr/bin/env python3
"""Refresh a local, read-only view of Pig Game statistics, without a checkout or push."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from session_log_validator import DEV_URL, MAX_BYTES, validate_log
import t3_usage

TOOLS = Path(__file__).resolve().parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PYTHON = sys.executable
if Path(PYTHON).name.lower() == "pythonw.exe":
    PYTHON = str(Path(PYTHON).with_name("python.exe"))
HANDLE = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
GATES = Path("logs/milestone-gates.json")


@contextmanager
def lock(path):
    """The OS releases the lock on normal exit, timeout or process crash."""
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def git(repo, *args, **kwargs):
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, check=True, timeout=90, creationflags=NO_WINDOW,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
             "GIT_LFS_SKIP_SMUDGE": "1"}, **kwargs,
    ).stdout


def github_env(repo):
    env = {**os.environ, "GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1"}
    if not env.get("GH_TOKEN") and not env.get("GITHUB_TOKEN"):
        try:
            raw = git(repo, "credential", "fill", input=b"protocol=https\nhost=github.com\n\n")
            for field in raw.decode().splitlines():
                if field.startswith("password="):
                    env["GH_TOKEN"] = field.partition("=")[2]
        except subprocess.SubprocessError:
            pass  # gh may have its own credentials
    return env


def snapshot(repo, stage, offline):
    if not DEV_URL.fullmatch(git(repo, "remote", "get-url", "origin").decode().strip()):
        raise ValueError("Unexpected development origin")
    if not offline:
        try:
            git(repo, "fetch", "--quiet", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")
        except subprocess.SubprocessError:
            offline = True
    sha = git(repo, "rev-parse", "--verify", "origin/main^{commit}").decode().strip()
    # Use only data from the remote snapshot. Executables always come from TOOLS.
    names = ["README.md", "subagents.md", "docs/team/machines.yaml", "tools", ".agents/skills",
             "logs/sessions", "logs/contributors"]
    for extra in ("logs/usage", GATES.as_posix()):
        if git(repo, "ls-tree", sha, "--", extra):
            names.append(extra)
    archive = git(repo, "archive", "--format=zip", sha, "--", *names)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        z.extractall(stage)
    return sha, offline


def local_dirs(repo, extra):
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip())
    yield common.parent / "logs/sessions"
    records = git(repo, "worktree", "list", "--porcelain", "-z").decode().split("\0\0")
    for record in records:
        parts = record.split("\0")
        if any(field.startswith("branch refs/heads/logs/") for field in parts):
            yield Path(parts[0].removeprefix("worktree ")) / "logs/sessions"
    yield from extra


def include_local(stage, sources, handle):
    target = stage / "logs/sessions"
    published = list(target.glob("*.json"))
    known = set()
    for path in published:
        doc = json.loads(path.read_bytes())
        if not HANDLE.fullmatch(doc["contributor"]):
            raise ValueError("Invalid contributor")
        key = doc.get("session_id") or path.stem
        if key in known:
            raise ValueError("Duplicate published session")
        known.add(key)
    if not published:
        raise ValueError("Missing published sessions")
    added = skipped = 0
    for source in sources:
        for path in source.glob(f"*_{handle}_*.json"):
            if path.stem in known or path.is_symlink():
                continue
            try:
                with path.open("rb") as f:
                    raw = f.read(MAX_BYTES + 1)
                validate_log("logs/sessions/" + path.name, raw)
                data = json.loads(raw)
                datetime.fromisoformat(data["finished_at"])
                if data["contributor"] != handle:
                    continue
            except (ValueError, TypeError, KeyError, OSError):
                skipped += 1
                continue
            (target / path.name).write_bytes(raw)
            known.add(path.stem)
            added += 1
    return len(published), added, skipped


def replace_changed(path, raw):
    if path.exists() and path.read_bytes() == raw:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(raw)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)
    return True


def seed_cache(stage, out, rel, *, source=None):
    source, target = source or out / rel, stage / rel
    if not source.is_file():
        return
    if target.is_file():
        previous, remote = [json.loads(p.read_bytes()) for p in (source, target)]
        if rel == GATES:
            if remote["checked_on"] > previous["checked_on"]:
                return
        else:
            older, newer = (t3_usage.summarize(doc, allow_empty=True) for doc in (previous, remote))
            if (newer["turns"] >= older["turns"] and newer["complete"] >= older["complete"]
                    and newer["input"] + newer["output"] >= older["input"] + older["output"]
                    and max((r["day"] for r in remote["daily"]), default="") >=
                        max((r["day"] for r in previous["daily"]), default="")):
                return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def refresh(args, stage):
    repo, out = args.repo, args.output
    sha, offline = snapshot(repo, stage, args.offline)
    dirs = local_dirs(repo, args.sessions) if args.contributor else ()
    published, added, skipped = include_local(stage, dirs, args.contributor)
    readme = stage / "README.md"
    previous = re.search(r"сессий `(\d+)`", readme.read_text(encoding="utf-8"))
    cache = [GATES]
    usage = "off"
    seed_cache(stage, out, GATES)
    if args.contributor:
        # A teammate may have published a report from a second machine since our last run.
        machine = t3_usage.machine_alias(args.data_dir)
        local = t3_usage.output_path(out, args.contributor, machine)
        target = t3_usage.output_path(stage, args.contributor, machine)
        if local.name != target.name:
            target = target.with_name(f"{args.contributor}.{machine}.json")
            # A previous refresh can already have moved the local report to its machine path.
            if (out / target.relative_to(stage)).is_file():
                local = out / target.relative_to(stage)
        cache.append(target.relative_to(stage))
        seed_cache(stage, out, cache[-1], source=local)
        command = [PYTHON, "-B", "-X", "utf8", str(TOOLS / "t3_usage.py"), "--workspace", str(args.workspace),
                   "--contributor", args.contributor, "--output", str(stage / cache[-1])]
        if args.data_dir:
            command.extend(["--data-dir", str(args.data_dir)])
        if getattr(args, "since", None):
            command.extend(["--since", args.since])
        elif getattr(args, "include_project_history", False):
            command.append("--include-project-history")
        try:
            success = subprocess.run(command, capture_output=True, timeout=300, creationflags=NO_WINDOW).returncode == 0
        except subprocess.TimeoutExpired:
            success = False
        usage = "ok" if success else "cached" if (stage / cache[-1]).exists() else "missing"
    command = [PYTHON, "-B", "-X", "utf8", str(TOOLS / "supervisor_sync.py"), "--root", str(stage)]
    if not offline:
        command.append("--refresh-gates")
    result = subprocess.run(command, capture_output=True, timeout=120, check=True, creationflags=NO_WINDOW,
                            env=github_env(repo) if not offline else None)
    if json.loads(result.stdout)["sessions_processed"] != published + added:
        raise ValueError("Unexpected session count")
    section = readme.read_text(encoding="utf-8").split("<!-- STATS:START -->", 1)[1].split("<!-- STATS:END -->")[0]
    latest = max(json.loads(p.read_bytes())["date"] for p in (stage / "logs/sessions").glob("*.json"))
    info = (f"> Журналы за период по {latest} включительно. В origin/main — {published}, "
            f"локально завершено ещё {added}. Источник — `{sha[:10]}`.")
    if offline:
        info += " **Без обновления из сети. Использована локальная копия origin/main.**"
    if usage in ("cached", "missing"):
        info += " **T3 Code не обновился.**"
    if result.stderr and not offline:
        info += " **Состояние шлюзов не обновилось.**"
    for file in [*(stage / "logs/contributors").glob("*.json"), *(stage / rel for rel in cache)]:
        if file.is_file():
            replace_changed(out / file.relative_to(stage), file.read_bytes())
    changed = replace_changed(out / "README.md", (info + "\n" + section).encode())
    return dict(sha=sha, offline=offline, published=published, local=added, skipped=skipped,
                previous=int(previous[1]) if previous else None, latest=latest, usage=usage,
                gates="cached" if offline or result.stderr else "ok", changed=changed)


def watch(shortcut, run, interval=3600):
    """Removing or replacing our shortcut ends this instance, even after reinstall."""
    generation = shortcut.stat().st_mtime_ns
    next_run = 0
    while shortcut.exists() and shortcut.stat().st_mtime_ns == generation:
        if time.monotonic() >= next_run:
            next_run = time.monotonic() + interval
            try:
                run()
            except OSError:
                # A concurrent one-shot refresh can hold the report lock.
                next_run = time.monotonic() + min(60, interval)
        time.sleep(min(10, interval))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--contributor")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--data-dir", type=Path)
    period = parser.add_mutually_exclusive_group()
    period.add_argument("--since", help="UTC enrollment timestamp for future-only T3 Code measurements")
    period.add_argument("--include-project-history", action="store_true",
                        help="Explicit permission to include this participant's earlier project usage")
    parser.add_argument("--sessions", type=Path, action="append", default=[])
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--watch", type=Path, help="Refresh hourly while this Startup shortcut exists.")
    args = parser.parse_args()
    args.repo = args.repo.resolve()
    out = args.output = args.output.resolve()
    if args.contributor and (not HANDLE.fullmatch(args.contributor) or not args.workspace):
        parser.error("Expected --contributor HANDLE and --workspace PATH")
    if args.contributor and not (args.since or args.include_project_history):
        parser.error("Specify --since UTC_TIMESTAMP or --include-project-history for the local T3 account")
    if any((p / ".git").exists() for p in [out, *out.parents]):
        parser.error("Use a dedicated output directory outside Git")
    out.mkdir(parents=True, exist_ok=True)
    marker = out / ".pig-stats.lock"
    if not marker.exists() and any(out.iterdir()):
        parser.error("Use an empty output directory")
    marker.touch(exist_ok=True)
    if args.watch:
        # A duplicate Startup launch must not start a second polling loop.
        from contextlib import ExitStack
        with ExitStack() as locks:
            for attempt in range(90):
                try:
                    locks.enter_context(lock(out / ".watch.lock"))
                    break
                except OSError:
                    if not args.watch.exists():
                        return 0
                    time.sleep(10)
            else:
                return 1
            watch(args.watch, lambda: run_once(args, out, marker))
            return 0
    return run_once(args, out, marker)


def run_once(args, out, marker):
    with lock(marker):
        report = {"time": datetime.now(timezone.utc).isoformat()}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                report.update(refresh(args, Path(tmp)))
        except Exception as exc:
            report["error"] = type(exc).__name__
            if isinstance(exc, subprocess.CalledProcessError):
                report["exit"] = exc.returncode
                report["command"] = exc.cmd[1] if exc.cmd[0] == "git" else "supervisor_sync"
        message = json.dumps(report)
        print(message)
        with (out / "refresh.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(message + "\n")
        return int("error" in report)


if __name__ == "__main__":
    sys.exit(main())
