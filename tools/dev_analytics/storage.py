from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import contextlib
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile

from . import SCHEMA_VERSION
from .constants import (parse_utc, DEV_REPO_ID, EVENT_TYPES, VISIBILITY_SCOPES, format_utc,
                        make_event_id, make_scoped_task_key, now_utc)
from .security import redact_value, validate_safe_export


def resolve_git_common_dir(repo_root: Path) -> Path | None:
    """Return the resolved git common dir for a repo or linked worktree, or None."""
    git_entry = Path(repo_root) / ".git"
    if not git_entry.exists():
        return None
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, check=True, timeout=5,
        ).stdout.strip()
        if not out:
            return None
        common = Path(out)
        if not common.is_absolute():
            common = Path(repo_root) / common
        return common.resolve()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def default_local_dir(dev_root: Path | None = None) -> Path:
    """Share .analytics-local across linked worktrees via the git common dir."""
    env = os.getenv("DEV_ANALYTICS_LOCAL_DIR")
    if env:
        return Path(env).resolve()
    root = Path(dev_root or Path(__file__).resolve().parents[2]).resolve()
    common = resolve_git_common_dir(root)
    if common is not None:
        if common.name == ".git":
            return (common.parent / ".analytics-local").resolve()
        return (common / "analytics-local").resolve()
    return root / ".analytics-local"


class AnalyticsPaths:
    def __init__(self, dev_root=None, base_root=None, team_store_dir=None, local_dir=None):
        self.dev_root = Path(dev_root or Path(__file__).resolve().parents[2]).resolve()
        parent = self.dev_root.parent
        if parent.name == "worktrees":
            parent = parent.parent
        self.base_root = Path(base_root or parent / "pig-game-base").resolve()
        self.team_store_dir = Path(team_store_dir or self.dev_root / "logs/analytics").resolve()
        self.local_dir = (Path(local_dir).resolve() if local_dir
                          else default_local_dir(self.dev_root))
        self.db_path = self.local_dir / "analytics.sqlite3"
        self.team_events_dir = self.team_store_dir / "events"


@contextlib.contextmanager
def file_lock(directory, *, nonblocking=False):
    """Lock a stable inode, independent of the file being replaced."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".analytics.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            mode = msvcrt.LK_NBLCK if nonblocking else msvcrt.LK_LOCK
            handle.seek(0)
            msvcrt.locking(handle.fileno(), mode, 1)
        else:
            import fcntl
            mode = (fcntl.LOCK_EX | fcntl.LOCK_NB) if nonblocking else fcntl.LOCK_EX
            fcntl.flock(handle, mode)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w",
                                     encoding="utf-8", newline="\n") as handle:
        tmp = Path(handle.name)
        try:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
        if os.name != "nt":
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path, default):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path, data):
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


_COLUMNS = """event_id schema_version event_type occurred_at received_at source_id contributor
machine repository_id milestone_id task_key task_id issue_id pr_id commit_sha build_id run_id
session_id parent_run_id is_synthetic environment visibility_scope payload_json""".split()
_TABLES = {
    "events": "event_id TEXT PRIMARY KEY, " + ", ".join(
        col + (" INTEGER" if col in ("schema_version", "is_synthetic") else " TEXT")
        for col in _COLUMNS[1:]),
    "watermarks": "source_key TEXT PRIMARY KEY, cursor TEXT, updated_at TEXT",
    "manifests": """build_id TEXT PRIMARY KEY, game_version TEXT, release_id TEXT,
                    created_at TEXT, payload_json TEXT""",
    "sync_receipts": "event_id TEXT PRIMARY KEY, destination TEXT, confirmed_at TEXT",
    "rejected_events": """id INTEGER PRIMARY KEY, source_id TEXT, contributor TEXT,
                          occurred_at TEXT, reason TEXT, raw_hash TEXT""",
}


# Issue snapshots and individual timeline entries have distinct stable keys.
_SNAPSHOTS = {("github_actions", "ci_workflow_run"), ("github_actions", "ci_job"),
              ("github_actions", "check_run"), ("github", "pr_event"), ("github_issues", "task_event")}


def _snapshot_version(occurred_at, payload):
    finished = bool(payload.get("completed_at") or payload.get("status") == "completed")
    return (finished, parse_utc(payload.get("updated_at") or payload.get("completed_at") or occurred_at),
            payload.get("status") == "in_progress")


def _normalize(raw):
    if not isinstance(raw, dict):
        raise ValueError("Invalid event")
    if "payload_json" in raw:
        raw = dict(raw)
        payload = json.loads(raw.pop("payload_json"))
        raw.setdefault("payload", payload)
    event = redact_value(raw)
    if "environment" in raw and "environment" not in event:
        raise ValueError("Invalid environment")
    if not isinstance(event.get("payload", {}), dict):
        raise ValueError("Invalid payload")
    kind = event.get("event_type")
    if not isinstance(kind, str) or kind not in EVENT_TYPES:
        raise ValueError("Unknown event type")
    if kind == "playtest_signal":
        for fields in (event, event.get("payload", {})):
            if "gameVersion" in fields:
                fields.setdefault("game_version", fields.pop("gameVersion"))
    event.setdefault("schema_version", SCHEMA_VERSION)
    event.setdefault("environment", "production")
    event.setdefault("visibility_scope", "team")
    event.setdefault("is_synthetic", False)
    event.setdefault("repository_id", DEV_REPO_ID)
    event.setdefault("source_id", event.get("source"))
    if (event["schema_version"] != SCHEMA_VERSION
            or event["visibility_scope"] not in VISIBILITY_SCOPES
            or not isinstance(event["source_id"], str) or not event["source_id"]):
        raise ValueError("Invalid envelope")
    event["occurred_at"] = format_utc(event["occurred_at"])
    event["received_at"] = format_utc(event.get("received_at") or now_utc())
    for fields in (event, event.get("payload", {})):
        for field, value in fields.items():
            if field.endswith("_at") and isinstance(value, str):
                fields[field] = format_utc(value)
    task = event.get("task_id") or event.get("issue_id")
    if task is not None:
        event["task_key"] = make_scoped_task_key(event["repository_id"], task)
    if not event.get("event_id"):
        unique = event.get("unique_key") or {k: v for k, v in event.items() if k != "received_at"}
        if (event["source_id"], kind) in _SNAPSHOTS and event.get("unique_key"):
            # A queued job may acquire a different started_at on the next poll.
            identity = [event["source_id"], kind, event["repository_id"], unique]
            event["event_id"] = sha256(json.dumps(identity).encode()).hexdigest()[:32]
        else:
            event["event_id"] = make_event_id(event["source_id"], kind, event["repository_id"],
                                              unique, event["occurred_at"])
    if not isinstance(event["event_id"], str) or "[REDACTED]" in event["event_id"]:
        raise ValueError("Invalid event ID")
    validate_safe_export(event)
    return event


class AnalyticsStore:
    def __init__(self, db_path=None):
        if db_path is None or isinstance(db_path, AnalyticsPaths):
            db_path = (db_path or AnalyticsPaths()).db_path
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._schema()

    def _schema(self):
        for table, fields in _TABLES.items():
            self.conn.execute(f"CREATE TABLE IF NOT EXISTS {table} ({fields})")

    def close(self):
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def upsert_events(self, events):
        with self.conn:
            return self._insert(events)

    def _insert(self, events):
        stats = dict(inserted=0, duplicated=0, rejected=0)
        sql = f"INSERT OR IGNORE INTO events ({','.join(_COLUMNS)}) VALUES ({','.join('?' for _ in _COLUMNS)})"
        for raw in events:
            try:
                event = _normalize(raw)
                payload = event.get("payload", {})
                extra = {k: v for k, v in event.items() if k not in _COLUMNS and k != "payload"}
                event["payload_json"] = json.dumps({**extra, **payload}, ensure_ascii=False)
                values = [event.get(k) for k in _COLUMNS]
                if any(isinstance(v, (list, dict)) for v in values):
                    raise ValueError("Invalid column")
                if (event["source_id"], event["event_type"]) in _SNAPSHOTS:
                    previous = self.conn.execute("SELECT occurred_at, payload_json, task_key, issue_id FROM events WHERE event_id=?",
                                                 (event["event_id"],)).fetchone()
                    if previous:
                        old = json.loads(previous["payload_json"])
                        current = _snapshot_version(event["occurred_at"], payload)
                        prior = _snapshot_version(previous["occurred_at"], old)
                        link_changed = False
                        if event["event_type"] == "pr_event":
                            if payload.get("issue_link_checked") is False:
                                # Keep the last verified link while accepting newer REST fields.
                                for column in ("issue_id", "task_key"):
                                    values[_COLUMNS.index(column)] = previous[column]
                            else:
                                link_changed = event.get("task_key") != previous["task_key"] and (
                                    payload.get("issue_link_checked") or event.get("task_key"))
                        timeline_changed = (event["source_id"] == "github_issues" and
                                            payload.get("timeline_status") != old.get("timeline_status"))
                        if current > prior or (current == prior and (link_changed or timeline_changed)):
                            self.conn.execute(sql.replace("OR IGNORE", "OR REPLACE"), values)
                            stats["updated"] = stats.get("updated", 0) + 1
                            continue
                inserted = self.conn.execute(sql, values).rowcount
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                data = redact_value(raw) if isinstance(raw, dict) else {}
                digest = sha256(repr(raw).encode("utf-8", "replace")).hexdigest()
                try:
                    timestamp = format_utc(data.get("occurred_at"))
                except (ValueError, OverflowError):
                    timestamp = None
                self.conn.execute(
                    "INSERT INTO rejected_events(source_id, contributor, occurred_at, reason, raw_hash) VALUES(?,?,?,?,?)",
                    (str(data.get("source_id", "")), str(data.get("contributor", "")),
                     timestamp, type(exc).__name__, digest))
                stats["rejected"] += 1
            else:
                stats["inserted" if inserted else "duplicated"] += 1
        return stats

    def rebuild_from_sources(self, events):
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            for table in ("events", "watermarks", "manifests", "rejected_events"):
                self.conn.execute(f"DROP TABLE IF EXISTS {table}")
            self._schema()
            return self._insert(events)


def _read_jsonl_records(path: Path) -> tuple[list[dict], list[str], list[dict]]:
    """Parse JSONL line-by-line, separating corrupt or non-object lines without crashing."""
    path = Path(path)
    if not path.exists():
        return [], [], []
    valid: list[dict] = []
    corrupt_raw: list[str] = []
    diagnostics: list[dict] = []
    raw_bytes = path.read_bytes()
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        text = raw_bytes.decode("utf-8", errors="replace")
        diagnostics.append({"file": path.name, "line": 0, "error": type(exc).__name__})
        sys.stderr.write(
            f"dev_analytics: invalid UTF-8 in {path.name} ({type(exc).__name__})\n"
        )
    for line_no, raw_line in enumerate(text.split("\n"), 1):
        line = raw_line.rstrip("\r")
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                raise TypeError("Expected JSON object")
        except (ValueError, TypeError) as exc:
            corrupt_raw.append(line)
            diagnostics.append({"file": path.name, "line": line_no, "error": type(exc).__name__})
            sys.stderr.write(
                f"dev_analytics: skipped corrupt JSONL line in {path.name}:{line_no} ({type(exc).__name__})\n"
            )
            continue
        valid.append(obj)
    return valid, corrupt_raw, diagnostics


def _quarantine_corrupt_lines(quarantine_dir: Path, source_name: str, corrupt_lines: list[str]) -> Path | None:
    if not corrupt_lines:
        return None
    quarantine_dir = Path(quarantine_dir)
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    target = quarantine_dir / f"{source_name}.corrupt"
    existing = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
    payload = "".join(line + "\n" for line in corrupt_lines)
    atomic_write(target, existing + payload)
    sys.stderr.write(
        f"dev_analytics: quarantined {len(corrupt_lines)} corrupt line(s) from {source_name} to {target.name}\n"
    )
    return target


def _lines(path, *, diagnostics=None):
    valid, _corrupt, found = _read_jsonl_records(Path(path))
    if diagnostics is not None:
        diagnostics.extend(found)
    return valid


def _jsonl(events):
    return "".join(json.dumps(e, ensure_ascii=False, allow_nan=False) + "\n" for e in events)


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _log_corrupt_summary(source_name: str, corrupt_lines: list[str]) -> None:
    digests = ",".join(
        sha256(line.encode("utf-8", "replace")).hexdigest()[:12] for line in corrupt_lines
    )
    sys.stderr.write(
        f"dev_analytics: skipped {len(corrupt_lines)} corrupt line(s) from {source_name} "
        f"(sha256={digests}; no private quarantine dir)\n"
    )


def _deliver(events, team_events_dir, *, quarantine_dir: Path | None = None):
    root = Path(team_events_dir).resolve()
    groups = {}
    for raw in events:
        event = _normalize(raw)
        name = event.get("contributor", "")
        if (not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", name)
                or name.endswith(".") or (root / name).resolve().parent != root):
            raise ValueError("Invalid contributor")
        if event["is_synthetic"] or event["environment"] != "production":
            raise ValueError("Non-production event cannot enter the team store")
        if event["visibility_scope"] != "team":
            raise ValueError("Event is not shared with team")
        path = root / name / (event["occurred_at"][:7] + ".jsonl")
        groups.setdefault(path, []).append(event)
    inserted = 0
    if not events:
        return dict(inserted=0, duplicated=0)
    with file_lock(root):
        diagnostics: list[dict] = []
        known = set()
        for p in sorted(root.glob("*/*.jsonl")):
            for e in _lines(p, diagnostics=diagnostics):
                eid = e.get("event_id")
                if isinstance(eid, str):
                    known.add(eid)
        for path, batch in groups.items():
            new = []
            for event in batch:
                if event["event_id"] not in known:
                    known.add(event["event_id"])
                    new.append(event)
            if new:
                existing, corrupt, _ = _read_jsonl_records(path)
                if corrupt:
                    if quarantine_dir is not None and not _is_within(Path(quarantine_dir), root):
                        _quarantine_corrupt_lines(
                            Path(quarantine_dir),
                            f"{path.parent.name}-{path.name}",
                            corrupt,
                        )
                    else:
                        _log_corrupt_summary(f"{path.parent.name}-{path.name}", corrupt)
                atomic_write(path, _jsonl(existing + new))
                inserted += len(new)
    return dict(inserted=inserted, duplicated=len(events) - inserted)


def _published_ids(team_events_dir, events):
    """Only the fetched origin/main tree can acknowledge a Git shard."""
    root = Path(team_events_dir).resolve()
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              check=True, timeout=10).stdout.decode("utf-8").strip()
    confirmed = set()
    if not events:
        return confirmed
    try:
        git("remote", "get-url", "origin")
        prefix = git("rev-parse", "--show-prefix")
        head = git("rev-parse", "--verify", "refs/remotes/origin/main")
    except (OSError, ValueError, subprocess.SubprocessError):
        return confirmed
    shards = {(e["contributor"], e["occurred_at"][:7]) for e in events}
    for name, month in shards:
        try:
            data = git("show", f"{head}:{prefix}{name}/{month}.jsonl")
            for raw_line in data.split("\n"):
                line = raw_line.rstrip("\r")
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict) and isinstance(obj.get("event_id"), str):
                        confirmed.add(obj["event_id"])
                except ValueError:
                    continue
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            continue
    return confirmed


class OutboxQueue:
    def __init__(self, local_dir=None):
        if local_dir is None or isinstance(local_dir, AnalyticsPaths):
            local_dir = (local_dir or AnalyticsPaths()).local_dir
        self.local_dir = Path(local_dir)
        self.outbox_path = self.local_dir / "outbox.jsonl"
        self.receipts_path = self.local_dir / "receipts.json"
        self.active_session_path = self.local_dir / "active_session.json"

    def enqueue(self, event, *, nonblocking=False, fast_append=False):
        event = _normalize(event)
        line = _jsonl([event])
        with file_lock(self.local_dir, nonblocking=nonblocking):
            if fast_append:
                self.outbox_path.parent.mkdir(parents=True, exist_ok=True)
                with self.outbox_path.open("a+b") as fh:
                    fh.seek(0, os.SEEK_END)
                    if fh.tell() > 0:
                        fh.seek(-1, os.SEEK_END)
                        needs_nl = fh.read(1) != b"\n"
                        fh.seek(0, os.SEEK_END)
                        if needs_nl:
                            fh.write(b"\n")
                    fh.write(line.encode("utf-8"))
            else:
                # Atomic append by replacement avoids a torn final record on power loss.
                prefix = (
                    self.outbox_path.read_text(encoding="utf-8", errors="replace")
                    if self.outbox_path.exists()
                    else ""
                )
                if prefix and not prefix.endswith("\n"):
                    prefix += "\n"
                atomic_write(self.outbox_path, prefix + line)
        return event["event_id"]

    def pending(self):
        return _lines(self.outbox_path)

    def flush_to_team_store(self, team_events_dir, *, simulate_ack_loss=False):
        with file_lock(self.local_dir):
            events, corrupt, _ = _read_jsonl_records(self.outbox_path)
            if Path(team_events_dir).resolve() == self.local_dir.resolve():
                raise ValueError("Team and local directories must be distinct")
            stats = _deliver(events, team_events_dir, quarantine_dir=self.local_dir / "quarantine")
            published = set() if simulate_ack_loss else _published_ids(team_events_dir, events)
            pending = [e for e in events if e.get("event_id") not in published]
            if corrupt:
                _quarantine_corrupt_lines(
                    self.local_dir / "quarantine",
                    self.outbox_path.name,
                    corrupt,
                )
            if len(pending) < len(events):
                receipts = read_json(self.receipts_path, {})
                stamp = now_utc()
                for event in events:
                    if event.get("event_id") in published:
                        receipts.setdefault(event["event_id"], stamp)
                write_json(self.receipts_path, receipts)
            if len(pending) < len(events) or corrupt:
                atomic_write(self.outbox_path, _jsonl(pending))
            return dict(
                stats,
                confirmed=len(events) - len(pending),
                pending=len(pending),
                quarantined=len(corrupt),
            )

    def export_bundle(self, out_path):
        with file_lock(self.local_dir):
            events = [_normalize(e) for e in self.pending()]
            if any(e["visibility_scope"] != "team" for e in events):
                raise ValueError("Bundle contains private events")
            write_json(out_path, dict(schema_version=SCHEMA_VERSION, events=events))
            return len(events)

    def import_bundle(self, in_path, team_events_dir):
        bundle = read_json(in_path, None)
        if not bundle or bundle.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("Unsupported bundle")
        return _deliver(bundle["events"], team_events_dir, quarantine_dir=self.local_dir / "quarantine")
