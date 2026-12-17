#!/usr/bin/env python3
"""Opt into previous project history explicitly. Normal sessions start at enrollment."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import t3_usage as usage
from session_log_validator import DEV_URL, MAX_BYTES, SECRET, git_bytes, validate_log

ROOT = Path(__file__).resolve().parents[1]
MAX_SNAPSHOT = 192 * 1024
STATES = {"ready", "different_owner", "unavailable", "error", "oversize", "not_installed"}


def binding_path(workspace):
    # Shared by a clone's worktrees, separate from the checkout and from ADR-018.
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(workspace.resolve())))).hexdigest()[:24]
    return Path.home() / ".pig-game" / "statistics" / (key + ".json")


def present(path):
    """Absence is different from an inaccessible or broken path."""
    try:
        path.stat()
        return True
    except FileNotFoundError:
        return False


def utc(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo != timezone.utc or parsed.isoformat() != value:
        raise ValueError("Invalid T3 enrollment date")
    return parsed


def bind(root, handle, *, data_dir=None, history=False):
    if (not usage.HANDLE.fullmatch(handle) or not (root / "logs/contributors" / (handle + ".json")).is_file()
            or not (root / ".git").exists()
            or not DEV_URL.fullmatch(git_bytes(root, "remote", "get-url", "origin").decode().strip())):
        return "unavailable", None
    common = git_bytes(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    workspace = Path(common.decode().strip()).parent.parent
    path = binding_path(workspace)
    marker = path.with_suffix(".detected")
    previous = json.loads(path.read_bytes()) if present(path) else None
    if previous and previous["handle"] != handle:
        return "different_owner", None
    if data_dir is None:
        data_dir = Path(previous["data"]) if previous else usage.find_data_dir()
    data_dir = data_dir.expanduser().resolve()
    database = data_dir / "statev2.sqlite"
    try:
        database_mode = database.stat().st_mode
    except FileNotFoundError:
        database_mode = None
    if database_mode is not None and not stat.S_ISREG(database_mode):
        return "unavailable", None
    if database_mode is None:
        configured = any(os.environ.get(var) for var in ("PIG_T3_DATA_DIR", "T3_USERDATA", "T3CODE_HOME", "T3_HOME"))
        if previous is not None or present(marker) or configured or present(data_dir) or present(Path.home() / ".t3"):
            return "unavailable", None
        return "not_installed", None
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch(exist_ok=True)
    same_source = previous and Path(previous["data"]) == data_dir
    since = previous["since"] if same_source else datetime.now(timezone.utc).isoformat()
    if history:
        since = None
    if since is not None:
        utc(since)
    binding = dict(handle=handle, data=str(data_dir), since=since)
    if binding != previous:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
            json.dump(binding, f)
        try:
            if previous:
                os.replace(f.name, path)
            else:
                # Parallel sessions must not replace an earlier enrollment or a different owner.
                try:
                    os.link(f.name, path)
                except FileExistsError:
                    return bind(root, handle, data_dir=data_dir, history=history)
        finally:
            Path(f.name).unlink(missing_ok=True)
    return "ready", (data_dir, workspace, since)


def validate_snapshot(data):
    """Admission for the optional aggregate, in addition to the generic log validator."""
    if "t3" not in data:
        return
    item = data["t3"]
    try:
        if set(item) == {"status"} and item["status"] in STATES:
            return
        if set(item) != {"status", "since", "snapshot"} or item["status"] != "collected":
            raise ValueError
        doc = item["snapshot"]
        if doc["version"] != 2 or doc["handle"] != data["contributor"]:
            raise ValueError
        if item["since"] is not None:
            start = utc(item["since"]).date().isoformat()
            if any(row["day"] < start for row in doc["daily"]):
                raise ValueError
        raw = json.dumps(item, ensure_ascii=False, allow_nan=False)
        if len(raw.encode()) > MAX_SNAPSHOT or SECRET.search(raw):
            raise ValueError
        usage.summarize(doc, allow_empty=True)
    except (TypeError, ValueError, AttributeError, KeyError, OverflowError) as exc:
        raise ValueError("Invalid T3 session snapshot") from exc


def record(root, data, *, finish=False):
    """Collect locally; failures remain in the session for a retry."""
    try:
        status, source = bind(root, data["contributor"])
        previous_status = data.get("t3", {}).get("status")
        if status == "not_installed" and previous_status not in (None, "not_installed"):
            status = "unavailable"
        data["t3"] = {"status": status}
        if source and finish:
            directory, workspace, since = source
            doc = usage.collect(directory, workspace, data["contributor"], since=since)
            data["t3"] = {"status": "collected", "since": since, "snapshot": doc}
            # Match atomic_write_json, including native Windows newline expansion.
            text = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").replace("\n", os.linesep)
            if (len(text.encode()) > MAX_BYTES
                    or len(json.dumps(data["t3"], ensure_ascii=False).encode()) > MAX_SNAPSHOT):
                data["t3"] = {"status": "oversize"}
            validate_snapshot(data)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
            sqlite3.Error, subprocess.SubprocessError):
        data["t3"] = {"status": "error"}
    return data["t3"]["status"]


def reports(root):
    """Latest cumulative snapshot per participant and machine. Never sum repeated exports."""
    chosen = {}

    def consider(doc, stamp):
        handle = doc["handle"]
        if not usage.HANDLE.fullmatch(handle) or not (root / f"logs/contributors/{handle}.json").is_file():
            raise ValueError("Unknown T3 snapshot contributor")
        total = usage.summarize(doc, allow_empty=True)
        key = handle, doc.get("machine", "unknown")
        rank = (total["turns"], total["complete"], total["partial"], total["input"] + total["output"], stamp)
        if key not in chosen or rank >= chosen[key][0]:
            chosen[key] = rank, doc

    for path in sorted((root / "logs/usage").glob("*.json")):
        doc = json.loads(path.read_bytes())
        handle = doc.get("handle")
        if path.stem != handle and not ("machine" in doc and path.stem == f"{handle}.{doc['machine']}"):
            raise ValueError("Mismatched T3 snapshot name")
        # A manually refreshed local snapshot wins a tie with the same measured counters.
        consider(doc, float("inf"))
    for path in sorted((root / "logs/sessions").glob("*.json")):
        raw = path.read_bytes()
        if b'"t3"' not in raw:
            continue
        data = json.loads(raw)
        if not data.get("finished_at") or "t3" not in data:
            continue
        validate_log("logs/sessions/" + path.name, raw)
        validate_snapshot(data)
        if data["t3"]["status"] == "collected":
            consider(data["t3"]["snapshot"], utc(data["finished_at"]).timestamp())
    known = {handle for handle, machine in chosen if machine != "unknown"}
    return {key: entry[1] for key, entry in sorted(chosen.items())
            if key[1] != "unknown" or key[0] not in known}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["enroll"])
    parser.add_argument("--contributor", required=True)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--include-project-history", action="store_true")
    args = parser.parse_args()
    status, source = bind(ROOT, args.contributor, data_dir=args.data_dir, history=args.include_project_history)
    print(json.dumps(dict(status=status, since=source[2] if source else None)))
    return 0 if source else 1


if __name__ == "__main__":
    sys.exit(main())
