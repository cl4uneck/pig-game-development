"""Validate task branch updates against a live Flow lease before handing off to LFS."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import os
from pathlib import Path
import re
import subprocess
import time

BRANCH = re.compile(r"refs/heads/task/([1-9][0-9]*)-[A-Za-z0-9_.-]+")


def require(condition):
    if not condition:
        raise ValueError("lease verification failed")


def git(*args):
    return subprocess.run(
        ["git", "--no-replace-objects", *args], check=True, timeout=10, capture_output=True,
        stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
    ).stdout.strip()


def unique_fields(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs))
    return data


def macos_system_path(path):
    # macOS ships /tmp, /var (and $TMPDIR below it) as system symlinks into /private.
    # Only that first component is rewritten; every other symlink is still rejected.
    if sys.platform == "darwin" and len(path.parts) > 1 and path.parts[0] == "/" and path.parts[1] in ("tmp", "var"):
        return type(path)("/private", *path.parts[1:])
    return path


def receipt():
    path = Path(os.environ.get("FLOW_LEASE_FILE", ""))
    require(path.is_absolute() and ".." not in path.parts)
    path = macos_system_path(path)
    for entry in (path, *path.parents):
        require(not entry.is_symlink() and not getattr(entry, "is_junction", lambda: False)())
        require(entry.name != ".git" and not os.path.lexists(entry / ".git"))
        require(not ((entry / "HEAD").exists() and (entry / "objects").is_dir()))
    require(path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size <= 4096)
    data = json.loads(path.read_bytes(), object_pairs_hook=unique_fields)
    require(isinstance(data, dict) and set(data) == {"id", "fence"})
    # Historic task IDs are opaque JSON values. Never use them as paths or commands.
    require(isinstance(data["id"], str) and re.fullmatch(r"[^\W_][\w.+/-]{0,199}", data["id"]))
    require(all(part and part not in (".", "..") for part in data["id"].split("/")))
    require(type(data["fence"]) is int and 0 < data["fence"] < 2**53)
    return path, data


def coordinate(op, *args):
    adapter = Path(__file__).with_name("flow.py")
    result = subprocess.run(
        [sys.executable, "-I", str(adapter), op, *args],
        stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=80,
    )
    response = json.loads(result.stdout, object_pairs_hook=unique_fields)
    require(response["ok"] is True and response["project"] == "pig-game-development")
    require(response["op"] == op and response["command"] == "coordinate")
    return response


def validate(lines):
    require(Path(".git").is_file() and not Path(".git").is_symlink())
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    require(Path(git("rev-parse", "--absolute-git-dir")).resolve().parent == common / "worktrees")
    ref = git("symbolic-ref", "--quiet", "HEAD")
    match = BRANCH.fullmatch(ref)
    require(match)
    head = git("rev-parse", "--verify", "HEAD^{commit}")
    line, = lines
    source, oid, target, old = line.split()
    require(source in {ref, "HEAD"} and target == ref and oid == head)
    require(len(old) == len(head) and re.fullmatch("[0-9a-f]+", old))
    if int(old, 16):
        git("merge-base", "--is-ancestor", old, head)

    path, data = receipt()
    response = coordinate("renew", "--input", str(path))
    task = response["task"]
    require(isinstance(response["actor"], str) and response["actor"] and task["owner"] == response["actor"])
    require(task["id"] == data["id"] and type(task["fence"]) is int and task["fence"] == data["fence"])
    require(type(task["number"]) is int and task["number"] == int(match[1]))
    require(task["branch"] == ref.removeprefix("refs/heads/"))
    require(task["status"] in {"working", "rework"} and task["handoffRequired"] is False)
    require(type(task["expiresAt"]) is int and task["expiresAt"] > time.time_ns() // 1_000_000)
    require(re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", task["baseSha"]))
    git("merge-base", "--is-ancestor", task["baseSha"], head)
    require(git("symbolic-ref", "--quiet", "HEAD") == ref and git("rev-parse", "HEAD") == head)


if __name__ == "__main__":
    try:
        validate(sys.stdin)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.SubprocessError):
        sys.exit("pre-push: Flow refused the task update. Verify origin, linked worktree, HEAD, "
                 "FLOW_LEASE_FILE and current ownership with tools/flow.py list.")
