"""Validate task branch updates against a live Flow lease before handing off to LFS."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import hashlib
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


def receipt():
    path = Path(os.environ.get("FLOW_LEASE_FILE", ""))
    require(path.is_absolute() and ".." not in path.parts)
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


def relay_binding(lease, manifest):
    # Never transport the private receipt. Recompute against the current assignment.
    require(isinstance(lease.get("id"), str) and lease["id"])
    require(type(lease.get("fence")) is int and 0 < lease["fence"] < 2**53)
    fields = [lease["id"], lease["fence"], manifest["branch"], manifest["head_sha"],
              manifest["author_handle"].lower()]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


def relay_task(manifest, team, *, staging=False, publisher=None, allow_confirmation=False):
    branch = manifest["branch"]
    match = BRANCH.fullmatch("refs/heads/" + branch)
    author = manifest["author_handle"].lower()
    response = coordinate("list")
    actor = response["actor"]
    require(match and response["active"] is True and isinstance(actor, str) and actor
            and actor.lower() in team and author in team)
    require((actor.lower() == author) == staging)
    if publisher is not None:
        require(actor.lower() == publisher.lower())
    task, = (row for row in response["tasks"] if type(row["number"]) is int and row["number"] == int(match[1]))
    require(relay_binding(task, manifest) == manifest.get("assignment"))
    require(isinstance(task["owner"], str) and task["owner"].lower() == author and task["branch"] == branch)
    require(task["handoffRequired"] is False)
    if task["status"] in {"working", "rework"}:
        require(type(task["expiresAt"]) is int and task["expiresAt"] > time.time_ns() // 1_000_000)
    else:
        # Only the PR reader may reconcile a submitted task. The push hook
        # always requires a live write lease, even on a same-head retry.
        require(allow_confirmation and not staging and publisher is not None)
        require(task["status"] in {"submitted", "review"} and task["sha"] == manifest["head_sha"])
        require(type(task["pr"]) is int and task["pr"] > 0)
    return task


def validate_relay(lines, remote, url):
    # The hook materializes only trusted main modules beside this script.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from relay_fields import relay_author

    require(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", remote) and re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
        r"cl4uneck/pig-game-development(?:\.git)?", url))
    require(git("remote", "get-url", "--push", "--all", remote) == url)
    line, = lines
    source, head, target, old = line.split()
    match = BRANCH.fullmatch(target)
    branch = target.removeprefix("refs/heads/")
    require(match and source == "refs/relay/" + branch)
    require(re.fullmatch("[0-9a-f]{40}", head) and int(head, 16) and re.fullmatch("[0-9a-f]{40}", old))
    require(git("rev-parse", "--verify", source) == head and git("cat-file", "-t", head) == "commit")

    if int(old, 16):
        git("merge-base", "--is-ancestor", old, head)

    directory = Path(os.environ["PIG_RELAY_PUBLISH_DIR"])
    require(directory.is_absolute() and directory.is_dir() and not directory.is_symlink())
    manifest = json.loads((directory / "manifest.json").read_bytes(), object_pairs_hook=unique_fields)
    require(manifest["repo"] == "dev" and manifest["branch"] == branch and manifest["head_sha"] == head)
    author = manifest["author_handle"]
    require(isinstance(author, str) and author)
    author = author.lower()
    body = (directory / "PR_BODY.md").read_text(encoding="utf-8")
    require((relay_author(body) or "").lower() == author)
    main = git("rev-parse", "--verify", f"refs/remotes/{remote}/main^{{commit}}")
    team = {line.partition("#")[0].strip().lstrip("@").lower()
            for line in git("cat-file", "blob", main + ":docs/team/humans.txt").splitlines()}
    require(author in team)

    task = relay_task(manifest, team)
    base = task.get("baseSha") or main
    require(re.fullmatch("[0-9a-f]{40}", base))
    git("merge-base", "--is-ancestor", base, head)
    require(git("rev-parse", "--verify", source) == head)


def validate(lines, remote=None, url=None):
    if "PIG_RELAY_PUBLISH_DIR" in os.environ:
        return validate_relay(lines, remote, url)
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
        validate(sys.stdin, *sys.argv[1:])
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.SubprocessError):
        sys.exit("pre-push: Flow refused the task update. Verify origin, linked worktree, HEAD, "
                 "FLOW_LEASE_FILE and current ownership with tools/flow.py list.")
