"""Strict admission for new logs only. Historical readers have separate rules."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import os
import re
import subprocess
from datetime import date, datetime
from pathlib import Path

MAX_BYTES = 512 * 1024
STOP_REASONS = ("quota", "queue-empty", "needs-human-only", "done", "error")
PATH = re.compile(
    r"logs/sessions/([0-9]{4}-[0-9]{2}-[0-9]{2})_([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)_"
    r"([A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)_([a-z0-9]+(?:-[a-z0-9]+)*)\.json"
)
DEV_URL = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"cl4uneck/pig-game-development(?:\.git)?"
)
SECRET = re.compile(
    r"gh[pousr]_|github_pat_|sk-(?:proj-|ant-|[a-z0-9]{12})|AKIA[A-Z0-9]{16}|"
    r"-----BEGIN [^-]*PRIVATE KEY|bearer\s+\S+|https?://[^/\s]+:[^/\s]+@|"
    r"(?:password|passwd|secret|(?:access|auth|gh|github)[_-]?token|token|api[_-]?key)\s*[:=]\s*\S",
    re.I,
)


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        if re.fullmatch(r"(?:.*[_-])?(?:password|passwd|secret|token|api[_-]?key|authorization)", key, re.I):
            raise ValueError("secret field in session log")
        result[key] = value
    return result


def session_json(data, *, compact=False):
    options = {"separators": (",", ":")} if compact else {"indent": 2}
    return json.dumps(data, ensure_ascii=False, allow_nan=False, **options)


def session_bytes(data, *, compact=False):
    """Use the exact bytes that finish will write when checking the publication limit."""
    raw = session_json(data, compact=compact)
    return (raw + "\n").encode("utf-8")


def validate_log(path: str, raw: bytes) -> None:
    match = PATH.fullmatch(path)
    if not match or len(raw) > MAX_BYTES:
        raise ValueError("noncanonical session path or log exceeds 512 KiB")
    day, handle, milestone, _ = match.groups()
    date.fromisoformat(day)
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 2:
        raise ValueError("expected schema_version 2")
    if (data.get("session_id"), data.get("date"), data.get("contributor"), data.get("milestone")) != (
            Path(path).stem, day, handle, milestone):
        raise ValueError("session metadata does not match filename")
    swarm = data.get("swarm")
    if not isinstance(swarm, dict) or swarm.get("stop_reason") not in STOP_REASONS:
        raise ValueError("finish the session before publishing")
    for field in ("tasks", "swarm_events"):
        items = data.get(field, [])
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ValueError(f"invalid {field}")
    for task in data.get("tasks", []):
        runs = task.get("runs", [])
        if not isinstance(runs, list) or not all(isinstance(run, dict) for run in runs):
            raise ValueError("invalid runs")
        for run in runs:
            tokens = run.get("tokens", {})
            if not isinstance(tokens, dict):
                raise ValueError("invalid tokens")
            counts = [run.get("active_time_sec"), *(tokens.get(k) for k in ("input", "cached_input", "output"))]
            if any(n is not None and (type(n) is not int or not 0 <= n < 2**63) for n in counts):
                raise ValueError("invalid telemetry counts")
            cost = run.get("estimated_api_cost_usd")
            if cost is not None and (type(cost) not in (int, float) or not 0 <= cost < 2**63):
                raise ValueError("invalid cost")
    # Decode JSON escapes before scanning strings, including keys.
    pending = [data]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(value)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, str):
            value.encode("utf-8")
            if SECRET.search(value):
                raise ValueError("possible credential in session log")
        elif isinstance(value, float) and not (-float("inf") < value < float("inf")):
            raise ValueError("non-finite number")


class InvalidFinish(ValueError):
    """Missing or malformed finish time on an otherwise valid publication."""


def validate_publication(path: str, raw: bytes) -> dict:
    """Strict admission for a new publication; independent of legacy history readers."""
    validate_log(path, raw)
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
    try:
        start = datetime.fromisoformat(data["started_at"].replace("Z", "+00:00"))
        if start.utcoffset() is None:
            raise ValueError("invalid session timestamps")
        item = data["t3"]
        if item != {"status": "not_installed"}:
            if not isinstance(item, dict) or item.get("status") != "collected":
                raise ValueError("T3 snapshot required")
            # The hook invokes this script with -I, which removes its directory from sys.path.
            tool_dir = str(Path(__file__).resolve().parent)
            if tool_dir not in sys.path:
                sys.path.insert(0, tool_dir)
            from session_usage import validate_snapshot
            validate_snapshot(data)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("invalid finished session or T3 snapshot") from exc
    try:
        end = datetime.fromisoformat(data["finished_at"].replace("Z", "+00:00"))
        if end.utcoffset() is None:
            raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise InvalidFinish("invalid finished session or T3 snapshot") from exc
    if end < start:
        raise ValueError("invalid finished session or T3 snapshot")
    return data


def git_bytes(root: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "--no-replace-objects", *args], cwd=root, capture_output=True)
    if result.returncode:
        raise ValueError(f"git {args[0]} failed")
    return result.stdout


def validate_commit(root: Path, old: str, new: str) -> tuple[str, bytes]:
    def git(*args):
        return git_bytes(root, *args)

    if len(old) != len(new) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", old):
        raise ValueError("invalid old ref")
    bootstrap = not int(old, 16)
    for oid in ([new] if bootstrap else [old, new]):
        if (not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", oid) or not int(oid, 16)
                or git("cat-file", "-t", oid).strip() != b"commit"):
            raise ValueError("invalid commit")
    header = git("cat-file", "commit", new).split(b"\n\n", 1)[0]
    parents = [line[7:] for line in header.splitlines() if line.startswith(b"parent ")]
    if parents != ([] if bootstrap else [old.encode()]):
        raise ValueError("expected orphan root or one fast-forward commit")
    diff = git("diff-tree", "--no-commit-id", "--no-renames", "--ignore-submodules=none",
               "-r", "-z", "--raw", *(["--root", new] if bootstrap else [old, new]))
    fields = diff.split(b"\0")
    if len(fields) != 3 or fields[2] or not re.fullmatch(
            rb":000000 100644 0+ [0-9a-f]+ A", fields[0]):
        raise ValueError("expected exactly one new regular file")
    path = fields[1].decode("ascii")
    obj = f"{new}:{path}"
    if not PATH.fullmatch(path) or int(git("cat-file", "-s", obj)) > MAX_BYTES:
        raise ValueError("invalid log path or size")
    if not bootstrap and path.lower().encode() in git(
            "ls-tree", "-rz", "--name-only", old, "--", "logs/sessions").lower().split(b"\0"):
        raise ValueError("session already exists with different case")
    raw = git("cat-file", "blob", obj)
    validate_publication(path, raw)
    return path, raw


def check_origin(root: Path, url: str, remote: str = "origin") -> None:
    if (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", remote) or not DEV_URL.fullmatch(url)
            or git_bytes(root, "remote", "get-url", "--push", "--all", remote).splitlines() != [url.encode()]
            or not DEV_URL.fullmatch(git_bytes(root, "remote", "get-url", "--all", remote).decode().strip())):
        raise ValueError("expected canonical development remote")


def check_push(remote: str, url: str) -> None:
    root = Path.cwd()
    if remote != os.environ.get("PIG_SESSION_GITHUB_REMOTE", "origin"):
        raise ValueError("unexpected session remote")
    check_origin(root, url, remote)
    line, = sys.stdin.read().splitlines()
    _, new, ref, old = line.split()
    if ref != "refs/heads/session-logs":
        raise ValueError("unexpected ref")
    validate_commit(root, old, new)


if __name__ == "__main__":
    try:
        check_push(*sys.argv[1:])
    except (OSError, ValueError, RecursionError, TypeError):
        sys.exit("pre-push: invalid session publication")
