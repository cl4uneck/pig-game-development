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
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import session_store
import t3_usage as usage
from session_log_validator import DEV_URL, MAX_BYTES, SECRET, git_bytes, session_bytes, session_json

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
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def utc(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo != timezone.utc or parsed.isoformat() != value:
        raise ValueError("Invalid T3 enrollment date")
    return parsed


def trusted_origin(root):
    urls = git_bytes(root, "remote", "get-url", "--all", "origin").decode().splitlines()
    return len(urls) == 1 and DEV_URL.fullmatch(urls[0]) is not None


def bind(root, handle, *, data_dir=None, history=False):
    if (not usage.HANDLE.fullmatch(handle) or not (root / "logs/contributors" / (handle + ".json")).is_file()
            or not (root / ".git").exists()
            or not trusted_origin(root)):
        return "unavailable", None
    common = git_bytes(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    workspace = Path(common.decode().strip()).parent.parent
    path = binding_path(workspace)
    marker = path.with_suffix(".detected")
    if path.is_symlink() or marker.is_symlink():
        return "unavailable", None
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
                    # A concurrent enrollment won. Re-read it once without replacing it.
                    if path.is_symlink() or not path.is_file():
                        return "unavailable", None
                    winner = json.loads(path.read_bytes())
                    if winner["handle"] != handle:
                        return "different_owner", None
                    if winner["data"] != str(data_dir) or (history and winner["since"] is not None):
                        return "unavailable", None
                    since = winner["since"]
                    if since is not None:
                        utc(since)
        finally:
            Path(f.name).unlink(missing_ok=True)
    return "ready", (data_dir, workspace, since)


def compact_snapshot(doc, *, monthly=True, keep_recent_days=0):
    """Roll up daily objects without mixing measured and unmeasured date ranges."""
    usage.summarize(doc, allow_empty=True)
    cutoff = None
    if keep_recent_days > 0 and doc["daily"]:
        latest = max(date.fromisoformat(usage.row_end(row)) for row in doc["daily"])
        cutoff = (latest - timedelta(days=keep_recent_days - 1)).isoformat()
    kept = []
    groups = {}
    for row in doc["daily"]:
        if cutoff and row["day"] >= cutoff:
            kept.append(row.copy())
            continue
        month = row["day"][:7] if monthly else None
        key = month, row["provider"], row["model"], bool(row["complete"] or row["partial"])
        total = groups.setdefault(key, dict(provider=row["provider"], model=row["model"],
                                            day=row["day"], through=row["day"]))
        total["day"] = min(total["day"], row["day"])
        total["through"] = max(total["through"], usage.row_end(row))
        for field in (*usage.FIELDS, *usage.EXTRA_FIELDS, "opencode_log"):
            if field in row:
                total[field] = total.get(field, 0) + row[field]
    for total in groups.values():
        if "unmeasured_turns" in total:
            total["unmeasured_turns"] = max(0, total["turns"] - total["complete"] - total["partial"])
    return dict(doc, daily=list(groups.values()) + kept)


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
            if (any(row["day"] < start for row in usage.report_rows(doc))
                    or any(row["date"] < start for row in doc.get("daily_time", []))):
                raise ValueError
        raw = session_json(item, compact=True)
        if len(raw.encode()) > MAX_SNAPSHOT or SECRET.search(raw):
            raise ValueError
        usage.summarize(doc, allow_empty=True)
        return doc
    except (TypeError, ValueError, AttributeError, KeyError, OverflowError) as exc:
        raise ValueError("Invalid T3 session snapshot") from exc


def exceeds_limits(data, compact):
    return (len(session_bytes(data, compact=compact)) > MAX_BYTES
            or len(session_json(data["t3"], compact=compact).encode()) > MAX_SNAPSHOT)


def record(root, data, *, finish=False, compact=False, include_history=False):
    """Collect locally; failures remain in the session for a retry."""
    try:
        status, source = bind(root, data["contributor"])
        previous_status = data.get("t3", {}).get("status")
        if status == "not_installed" and previous_status not in (None, "not_installed"):
            status = "unavailable"
        data["t3"] = {"status": status}
        if source and finish:
            directory, workspace, since = source
            if include_history:  # One explicit sync only. Do not widen the saved enrollment.
                since = None
            doc = usage.collect(directory, workspace, data["contributor"], since=since)
            data["t3"] = {"status": "collected", "since": since, "snapshot": doc}
            oversized = exceeds_limits(data, compact)
            if compact:
                for monthly, keep_days in ((True, 31), (True, 0), (False, 0)):
                    if not oversized:
                        break
                    data["t3"]["snapshot"] = compact_snapshot(doc, monthly=monthly, keep_recent_days=keep_days)
                    oversized = exceeds_limits(data, compact)
            if oversized:
                data["t3"] = {"status": "oversize"}
            validate_snapshot(data)
        elif finish and status == "not_installed" and len(session_bytes(data, compact=compact)) > MAX_BYTES:
            # Retain the absence result so a compact retry can still verify it.
            return "oversize"
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
            sqlite3.Error, subprocess.SubprocessError):
        data["t3"] = {"status": "error"}
    return data["t3"]["status"]


def reports(root, records=None):
    """Latest cumulative snapshot per participant and machine. Never sum repeated exports."""
    chosen = {}

    def consider(doc, stamp):
        handle = doc["handle"]
        if not usage.HANDLE.fullmatch(handle) or not (root / f"logs/contributors/{handle}.json").is_file():
            raise ValueError("Unknown T3 snapshot contributor")
        total = usage.summarize(doc, allow_empty=True)
        key = handle, doc.get("machine", "unknown")
        rank = (total["turns"], total["complete"], total["partial"], total["input"] + total["output"],
                bool(doc.get("daily_time")), stamp)
        if key not in chosen or rank >= chosen[key][0]:
            chosen[key] = rank, doc

    for path in sorted((root / "logs/usage").glob("*.json")):
        doc = json.loads(path.read_bytes())
        handle = doc.get("handle")
        if path.stem != handle and not ("machine" in doc and path.stem == f"{handle}.{doc['machine']}"):
            raise ValueError("Mismatched T3 snapshot name")
        # A manually refreshed local snapshot wins a tie with the same measured counters.
        consider(doc, float("inf"))
    if records is None:
        records = session_store.snapshot(root, include_local=True, strict=True)
        records.warn()
    for entry in records:
        data = entry.decode()
        if not data.get("finished_at") or "t3" not in data:
            continue
        # Legacy IDs and filenames predate publication rules. Validate the aggregate itself.
        doc = validate_snapshot(data)
        if doc is not None:
            consider(doc, utc(data["finished_at"]).timestamp())
    known = {handle for handle, machine in chosen if machine != "unknown"}
    return {key: entry[1] for key, entry in sorted(chosen.items())
            if key[1] != "unknown" or key[0] not in known}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["enroll"])
    parser.add_argument("--contributor", required=True)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--include-project-history", "--include-history", action="store_true")
    args = parser.parse_args()
    status, source = bind(ROOT, args.contributor, data_dir=args.data_dir, history=args.include_project_history)
    print(json.dumps(dict(status=status, since=source[2] if source else None)))
    return 0 if source else 1


if __name__ == "__main__":
    sys.exit(main())
