from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from hashlib import sha256
import json
import os
from pathlib import Path
import uuid
from datetime import datetime, timezone

from .constants import DEV_REPO_ID, now_utc
from .security import SecurityViolationError, redact_value, scan_for_secrets
from .storage import AnalyticsPaths, OutboxQueue, write_json


def _is_pending_merge(root: Path) -> bool:
    state_path = root / "logs" / "analytics" / "activation-state.json"
    if not state_path.is_file():
        return False
    try:
        state = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return True
    return isinstance(state, dict) and state.get("status") == "pending_merge"


def _pointer_storage_allowed(repo_root: Path) -> bool:
    """Allow local pointer storage only outside unignored git working trees."""
    if os.environ.get("DEV_ANALYTICS_LOCAL_DIR"):
        return True
    root = Path(repo_root)
    if not (root / ".git").exists():
        return True
    try:
        return ".analytics-local" in (root / ".gitignore").read_text(encoding="utf-8")
    except OSError:
        return False


def _enabled(repo_root):
    if os.environ.get("DEV_ANALYTICS_DISABLE_HOOKS") == "1":
        return False
    root = Path(repo_root)
    if _is_pending_merge(root):
        return False
    return _pointer_storage_allowed(root)


def _valid_contributor(contributor) -> str | None:
    if contributor is None:
        return None
    name = str(contributor).strip()
    if not name or name.lower() == "unknown":
        return None
    return name


def emit_hook_event(repo_root: Path, event_type: str, payload: dict, *, contributor=None, machine=None, repository_id=DEV_REPO_ID, milestone_id=None, task_id=None, issue_id=None, pr_id=None, commit_sha=None, run_id=None, session_id=None, parent_run_id=None, source_id="cli_hook", unique_key=None, occurred_at=None) -> bool:
    try:
        if not _enabled(repo_root):
            return False
        author = _valid_contributor(contributor)
        if not author:
            return False
        event = dict(event_type=event_type, payload=payload, contributor=author, machine=machine, repository_id=repository_id, milestone_id=milestone_id, task_id=task_id, issue_id=issue_id, pr_id=pr_id, commit_sha=commit_sha, run_id=run_id, session_id=session_id, parent_run_id=parent_run_id, source_id=source_id, occurred_at=occurred_at or now_utc())
        if unique_key is not None:
            event["unique_key"] = unique_key
        findings = scan_for_secrets(event)
        if findings:
            sys.stderr.write(
                f"dev_analytics: redacted {event_type}: {', '.join(findings)}\n"
            )
        OutboxQueue(AnalyticsPaths(repo_root).local_dir).enqueue(
            redact_value(event), nonblocking=True, fast_append=True
        )
        return True
    except SecurityViolationError as exc:
        sys.stderr.write(
            f"dev_analytics: hook dropped {event_type}: security violation ({exc})\n"
        )
        return False
    except Exception as exc:
        sys.stderr.write(
            f"dev_analytics: hook dropped {event_type}: {type(exc).__name__}\n"
        )
        return False


def _active_session_pointer_path(repo_root: Path) -> Path:
    root = Path(repo_root).resolve()
    key = sha256(os.path.normcase(str(root)).encode("utf-8")).hexdigest()[:16]
    return AnalyticsPaths(root).local_dir / "active_sessions" / f"{key}.json"


def save_active_session_pointer(repo_root: Path, *, session_id: str, session_path: str, contributor: str, milestone: str, machine: str | None = None, parent_run_id: str | None = None) -> None:
    try:
        if not _pointer_storage_allowed(repo_root):
            return
        write_json(
            _active_session_pointer_path(repo_root),
            dict(session_id=session_id, session_path=str(session_path), contributor=contributor, milestone=milestone, machine=machine, parent_run_id=parent_run_id),
        )
    except Exception:
        pass


def load_active_session_pointer(repo_root: Path) -> dict | None:
    try:
        if not _pointer_storage_allowed(repo_root):
            return None
        data = json.loads(_active_session_pointer_path(repo_root).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def clear_active_session_pointer(repo_root: Path) -> None:
    try:
        if not _pointer_storage_allowed(repo_root):
            return
        _active_session_pointer_path(repo_root).unlink(missing_ok=True)
    except Exception:
        pass


def ensure_active_session(repo_root: Path, *, contributor: str | None = None, milestone: str = "swarm", branch: str | None = None) -> dict | None:
    try:
        if not _enabled(repo_root):
            return None
        pointer = load_active_session_pointer(repo_root)
        if pointer and Path(pointer["session_path"]).is_file():
            return pointer
        author = _valid_contributor(contributor)
        if not author:
            return None
        contributor = author
        date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        sid = f"{date}_{contributor}_{milestone}_{uuid.uuid4().hex[:6]}"
        path = AnalyticsPaths(repo_root).local_dir / "sessions" / (sid + ".json")
        write_json(path, dict(schema_version=2, session_id=sid, date=date, contributor=contributor, milestone=milestone, branch=branch or "unknown", worktree=True, base_sha="unknown", orchestrator_model="unknown", orchestrator_effort="high", tasks=[]))
        save_active_session_pointer(repo_root, session_id=sid, session_path=str(path), contributor=contributor, milestone=milestone)
        return load_active_session_pointer(repo_root)
    except Exception:
        return None
