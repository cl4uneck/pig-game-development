#!/usr/bin/env python3
"""Create and append per-session JSON logs without merge conflicts.

Enforces:
- Model policy for subagents, including the required Blender model and effort.
- Effort tracking alongside model name.
- Automatic home vs external origin classification against skills.md / subagents.md.
- Equivalent API cost estimation from tools/pricing.json.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import http.client
import json
import os
import re
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

import session_store
from session_store import SESSION_LOGS_BRANCH
from model_check import check_model
from session_log_validator import (DEV_URL, MAX_BYTES, STOP_REASONS, check_origin, git_bytes, session_bytes,
                                   validate_commit, validate_log, validate_publication)

DEFAULT_BANNED_SUBAGENT_PATTERNS = ("fable", "neon")
FIRST_FULL_DAY_WITHOUT_ULTRA_REVIEW = "2026-12-13"

VALID_EFFORTS = {"low", "medium", "high", "xhigh", "max", "ultra", "persistent", "default", "none", "n/a"}
BANNED_SUBAGENT_EFFORTS = {"persistent", "ultra", "max"}
SCHEMA_VERSION = 2
SUPPORTED_SCHEMAS = {1, 2}
EVENT_TYPES = (
    "claim", "heartbeat", "release", "takeover", "reap", "checkpoint", "pr_open",
    "review", "return", "merge", "slice", "unblock", "needs_human", "proposal", "stop",
    "friction",
)



def atomic_write_json(path: Path, data: dict, *, compact=False) -> None:
    """Atomic write (tmp + rename): session_events.emit_event writes to the same file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(session_bytes(data, compact=compact))
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _iso_ok(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


FRICTION_KINDS = ("rule", "tool", "skill", "template", "doc", "env")


def validate_friction_details(details: object) -> None:
    """`friction`: kind/where/what are required; cost_min, fix, issue are optional.

    A link event (`link: true`) binds a friction group to a task: kind, where and issue
    are required, `what` is optional.
    """
    if not isinstance(details, dict):
        raise ValueError("Swarm event 'friction': 'details' with kind, where, what is required")
    link = details.get("link")
    if link is not None and not isinstance(link, bool):
        raise ValueError("Swarm event 'friction': details.link must be a boolean")
    if details.get("kind") not in FRICTION_KINDS:
        raise ValueError(f"Swarm event 'friction': details.kind must be one of {', '.join(FRICTION_KINDS)}, "
                         f"got {details.get('kind')!r}")
    required = ("where",) if link else ("where", "what")
    for key in required:
        val = details.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"Swarm event 'friction': details.{key} must be a non-empty string")
    what = details.get("what")
    if what is not None and (not isinstance(what, str) or "\n" in what.strip()):
        raise ValueError("Swarm event 'friction': details.what must be a one-line string")
    cost = details.get("cost_min")
    if cost is not None and (isinstance(cost, bool) or not isinstance(cost, (int, float))):
        raise ValueError("Swarm event 'friction': details.cost_min must be a number")
    if details.get("fix") is not None and not isinstance(details["fix"], str):
        raise ValueError("Swarm event 'friction': details.fix must be a string")
    issue = details.get("issue")
    if issue is not None and (isinstance(issue, bool) or not isinstance(issue, int)):
        raise ValueError("Swarm event 'friction': details.issue must be an integer")
    if link and issue is None:
        raise ValueError("Swarm event 'friction': a link event (link: true) requires details.issue")


def validate_event(event: object) -> dict:
    if not isinstance(event, dict):
        raise ValueError(f"swarm event must be an object, got {type(event).__name__}")
    etype = event.get("type")
    if etype not in EVENT_TYPES:
        raise ValueError(f"Unknown swarm event type {etype!r}; allowed: {', '.join(EVENT_TYPES)}")
    if not _iso_ok(event.get("at")):
        raise ValueError(f"Swarm event {etype!r} has invalid or missing 'at': {event.get('at')!r}")
    if "details" in event and not isinstance(event["details"], dict):
        raise ValueError(f"Swarm event {etype!r}: 'details' must be an object")
    for key in ("issue", "pr"):
        val = event.get(key)
        if val is not None and (isinstance(val, bool) or not isinstance(val, int)):
            raise ValueError(f"Swarm event {etype!r}: {key!r} must be an integer or null")
    if etype == "friction":
        validate_friction_details(event.get("details"))
    return event


def validate_swarm_block(swarm: object) -> None:
    if not isinstance(swarm, dict):
        raise ValueError("'swarm' must be an object")
    reason = swarm.get("stop_reason")
    if reason is not None and reason not in STOP_REASONS:
        raise ValueError(f"Invalid stop_reason {reason!r}; allowed: {', '.join(STOP_REASONS)}")
    limits = swarm.get("limits")
    if limits is not None and not isinstance(limits, dict):
        raise ValueError("'swarm.limits' must be an object")


def repo_root(override: str | None = None) -> Path:
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parent.parent


def load_pricing(root: Path) -> dict:
    pricing_file = root / "tools" / "pricing.json"
    if not pricing_file.exists():
        return {"banned_subagent_patterns": DEFAULT_BANNED_SUBAGENT_PATTERNS, "models": {}}
    return json.loads(pricing_file.read_text(encoding="utf-8"))


def is_banned_subagent_model(model: str, pricing: dict, role: str = "", effort: str = "") -> str | None:
    role = role.strip().lower()
    if role == "3d-artist":
        decision = check_model(role, model, effort)
        return None if decision.allowed else decision.reason
    if role == "orchestrator":
        return None
    lowered = model.lower()
    for pattern in pricing.get("banned_subagent_patterns", DEFAULT_BANNED_SUBAGENT_PATTERNS):
        if pattern.lower() in lowered:
            return pattern
    return None


def is_banned_subagent_effort(effort: str, role: str = "") -> str | None:
    lowered = effort.lower()
    return lowered if role.strip().lower() != "orchestrator" and lowered in BANNED_SUBAGENT_EFFORTS else None


def is_historical_pr_review(role: str, session_date: object) -> bool:
    """Recognize reviewer telemetry recorded under the old policy."""
    return bool(
        role.strip().lower() == "pr-reviewer"
        and isinstance(session_date, str)
        and re.fullmatch(r"\d{4}-\d{2}-\d{2}", session_date)
        and session_date < FIRST_FULL_DAY_WITHOUT_ULTRA_REVIEW
    )


def estimate_cost_usd(
    model: str,
    tokens_in: int | None,
    tokens_cached: int | None,
    tokens_out: int | None,
    pricing: dict,
) -> float | None:
    if tokens_in is None and tokens_cached is None and tokens_out is None:
        return None
    lowered = model.lower()
    matched = None
    longest = 0
    for canonical, spec in pricing.get("models", {}).items():
        for pattern in (canonical, *spec.get("aliases", [])):
            if len(pattern) > longest and pattern.lower() in lowered:
                matched = spec
                longest = len(pattern)
    if not matched:
        return None
    uncached_in = max(0, (tokens_in or 0) - (tokens_cached or 0))
    cached = max(0, tokens_cached or 0)
    out = max(0, tokens_out or 0)
    cost = (
        (uncached_in / 1_000_000.0) * float(matched["input"])
        + (cached / 1_000_000.0) * float(matched["cached_input"])
        + (out / 1_000_000.0) * float(matched["output"])
    )
    return round(cost, 6)


def parse_home_catalog(root: Path) -> dict[str, set[str]]:
    catalog: dict[str, set[str]] = {"skill": set(), "subagent": set(), "tool": set()}
    skills_md = root / "skills.md"
    if skills_md.exists():
        section = None
        for line in skills_md.read_text(encoding="utf-8").splitlines():
            if line.startswith("## 1."):
                section = "skill"
            elif line.startswith("## 2."):
                section = "tool"
            elif line.startswith("| `") and section in ("skill", "tool"):
                m = re.match(r"^\|\s*`([^`]+)`", line)
                if m:
                    name = m.group(1)
                    catalog[section].add(name)
                    if "/" in name:
                        catalog[section].add(Path(name).name)
    subagents_md = root / "subagents.md"
    if subagents_md.exists():
        for line in subagents_md.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\|\s*\*\*`([^`]+)`\*\*", line)
            if m:
                catalog["subagent"].add(m.group(1))
    return catalog


def classify_items(names: list[str], category: str, catalog: dict[str, set[str]]) -> list[dict]:
    items = []
    known = catalog.get(category, set())
    for raw in names:
        name = raw.strip()
        if not name or name.lower() == "none":
            continue
        origin = "home" if (name in known or Path(name).name in known) else "external"
        items.append({"name": name, "origin": origin})
    return items


def validate_and_enrich_session(data: dict, root: Path, *, new_task: dict | None = None) -> dict:
    pricing = load_pricing(root)
    catalog = parse_home_catalog(root)

    version = data.get("schema_version", 1)
    if version not in SUPPORTED_SCHEMAS:
        raise ValueError(f"Unsupported schema_version: {version!r}")
    if version == 1 and any(k in data for k in ("swarm", "swarm_events", "machine", "vendor")):
        raise ValueError("Fields machine/vendor/swarm/swarm_events require schema_version 2")
    if "swarm" in data:
        validate_swarm_block(data["swarm"])
    if "swarm_events" in data:
        if not isinstance(data["swarm_events"], list):
            raise ValueError("'swarm_events' must be an array")
        for ev in data["swarm_events"]:
            validate_event(ev)

    # Старые логи (до TEAM-01) хранят lead_model/lead_effort: читаем их, пишем только новые ключи.
    if "lead_model" in data:
        data.setdefault("orchestrator_model", data["lead_model"])
        del data["lead_model"]
    legacy_effort = data.pop("lead_effort", None)
    if "orchestrator_effort" not in data and legacy_effort is not None:
        data["orchestrator_effort"] = legacy_effort
    orchestrator_effort = str(data.get("orchestrator_effort", "n/a")).lower()
    if orchestrator_effort not in VALID_EFFORTS:
        raise ValueError(f"Invalid orchestrator_effort: {orchestrator_effort!r}")
    data["orchestrator_effort"] = orchestrator_effort

    for task in data.get("tasks", []):
        for run in task.get("runs", []):
            role = str(run.get("role", "")).strip()
            model = str(run.get("model", "")).strip()
            effort = str(run.get("effort", "n/a")).lower()
            if effort not in VALID_EFFORTS:
                raise ValueError(f"Invalid run effort {effort!r} for role {role!r}")
            run["effort"] = effort
            if is_banned_subagent_effort(effort, role=role):
                raise ValueError(f"Forbidden effort {effort!r} cannot be used for subagent {role!r}")
            banned = is_banned_subagent_model(model, pricing, role=role, effort=effort)
            if banned and (task is new_task or not is_historical_pr_review(role, data.get("date"))):
                raise ValueError(
                    f"Model {model!r} at {effort!r} is not allowed for subagent {role!r}: {banned}"
                )
            tok = run.get("tokens") or {}
            if run.get("estimated_api_cost_usd") is None:
                cost = estimate_cost_usd(
                    model,
                    tok.get("input"),
                    tok.get("cached_input"),
                    tok.get("output"),
                    pricing,
                )
                run["estimated_api_cost_usd"] = cost

        for key, cat in (("skills_used", "skill"), ("subagents_used", "subagent"), ("tools_used", "tool")):
            normalized = []
            for item in task.get(key, []):
                if isinstance(item, str):
                    normalized.extend(classify_items([item], cat, catalog))
                elif isinstance(item, dict) and item.get("name"):
                    name = str(item["name"]).strip()
                    origin = item.get("origin")
                    if origin not in ("home", "external"):
                        origin = "home" if (name in catalog[cat] or Path(name).name in catalog[cat]) else "external"
                    normalized.append({"name": name, "origin": origin})
            task[key] = normalized
    return data


def session_file_path(root: Path, session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", session_id).strip("-")
    return root / "logs" / "sessions" / f"{safe}.json"


WORKTREES_ENV = "PIG_WORKTREES_DIR"


def _git(root: Path, *cmd: str) -> str:
    try:
        # This checkout only records JSON. Leave game assets as LFS pointers.
        res = subprocess.run(["git", "-C", str(root), "-c", "lfs.fetchexclude=*", *cmd],
                             env=dict(os.environ, GIT_LFS_SKIP_SMUDGE="1"), capture_output=True, text=True)
    except OSError as exc:
        raise ValueError(f"git is unavailable: {exc}") from exc
    if res.returncode != 0:
        raise ValueError(f"git {' '.join(cmd)} failed: {(res.stderr or res.stdout).strip()}")
    return res.stdout.strip()


def _is_git_checkout(root: Path) -> bool:
    try:
        res = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True)
    except OSError:
        return False
    return res.returncode == 0 and Path(res.stdout.strip()).resolve() == root.resolve()


def resolve_log_root(root: Path, session_id: str, worktrees_dir: str | None = None) -> Path:
    """Where `init` puts the log: a dedicated worktree `dev-logs-<S>` on branch `logs/<S>`.

    Outside git, or when already inside a checkout of `logs/<S>`, the log stays in `root`,
    so the main checkout is never dirtied by an untracked log.
    """
    if not _is_git_checkout(root):
        return root
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", session_id).strip("-")
    branch = f"logs/{safe}"
    if _git(root, "rev-parse", "--abbrev-ref", "HEAD") == branch:
        return root
    base = Path(worktrees_dir or os.environ.get(WORKTREES_ENV) or
                Path.home() / "work" / "project-pig" / "worktrees").expanduser().resolve()
    wt = base / f"dev-logs-{safe}"
    if wt.exists():
        if _git(wt, "rev-parse", "--abbrev-ref", "HEAD") != branch:
            raise ValueError(f"{wt} exists but is not a checkout of branch {branch}")
        return wt
    try:
        _git(root, "fetch", "origin", "main")
        start = "origin/main"
    except ValueError:
        start = "main"  # no remote: fall back to local main
    base.mkdir(parents=True, exist_ok=True)
    exists = subprocess.run(["git", "-C", str(root), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"]).returncode == 0
    if exists:
        _git(root, "worktree", "add", str(wt), branch)
    else:
        _git(root, "worktree", "add", "-b", branch, str(wt), start)
    return wt


def collection_failure(status, reason, compact):
    enroll = "python3 tools/session_usage.py enroll --contributor <handle> --data-dir <path>"
    retry = f"python3 tools/log_session.py finish --session <LOG> --stop-reason {reason}"
    if compact or status == "oversize":
        retry += " --compact"
    steps = {
        "unavailable": f"Check the contributor profile, origin and directory containing statev2.sqlite. Run {enroll}.",
        "different_owner": "Use your own OS account or separate workspace and your own T3 data. "
                           f"Do not overwrite another owner's binding. Run {enroll}.",
        "error": "Check local database access, locks and the binding file. Restore network access if storage is remote.",
        "oversize": ("Back up the unpublished log and shorten optional task summaries. "
                     "If the snapshot alone exceeds 192 KiB, retain it and report the limit (docs/stats.md)."
                     if compact else "Retry with compact rows or cumulative provider/model totals (docs/stats.md)."),
    }
    return f"T3 {status}. Session retained. {steps.get(status, steps['error'])} Retry with {retry}"


def checked_log(source: Path) -> tuple[str, bytes]:
    if ".." in source.parts or source.is_symlink() or not source.is_file():
        raise ValueError("expected a regular session log")
    path = "/".join(source.parts[-3:])
    with source.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    validate_publication(path, raw)
    return path, raw


def _dispatch(root, url, head, sid):
    """Best effort. Restrict credentials to the development origin and GitHub API."""
    if not DEV_URL.fullmatch(url):
        return "pending"
    try:
        token = os.environ.get("GH_TOKEN")
        if not token:
            result = subprocess.run(
                ["git", "credential", "fill"], cwd=root, input=b"protocol=https\nhost=github.com\n\n",
                capture_output=True, check=True, timeout=10,
                env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never"))
            token = next((s[9:] for s in result.stdout.decode().splitlines() if s.startswith("password=")), None)
        if token:
            conn = http.client.HTTPSConnection("api.github.com", timeout=10)
            try:
                body = {"event_type": "session-log-published", "client_payload": {"sha": head, "session_id": sid}}
                conn.request("POST", "/repos/cl4uneck/pig-game-development/dispatches", json.dumps(body),
                             {"Authorization": "Bearer " + token, "Content-Type": "application/json",
                              "User-Agent": "pig-session-publication"})
                if conn.getresponse().status == 204:
                    return "requested"
            finally:
                conn.close()
    except Exception:
        pass  # Never expose credential helper output, headers or HTTP errors.
    return "pending"


def _commit_log(root, parent, path, raw, env):
    with tempfile.TemporaryDirectory(prefix="pig-publish-") as tmp:
        isolated = dict(env, GIT_INDEX_FILE=str(Path(tmp) / "index"))

        def git(*args, data=None):
            result = subprocess.run(["git", "--no-replace-objects", *args], cwd=root,
                                    env=isolated, input=data, capture_output=True, check=True)
            return result.stdout.decode().strip()

        git("read-tree", parent or "--empty")
        oid = git("hash-object", "-w", "--no-filters", "--stdin", data=raw)
        git("update-index", "--add", "--cacheinfo", "100644", oid, path)
        tree = git("write-tree")
        head = git("commit-tree", tree, *(["-p", parent] if parent else []), "-m", f"Log session {Path(path).stem}")
    if validate_commit(root, parent or "0" * len(head), head) != (path, raw):
        raise ValueError("committed log differs from source")
    return head


def publish(root: Path, source: Path) -> dict:
    path, raw = checked_log(source)
    url = git_bytes(root, "remote", "get-url", "--push", "origin").decode().strip()
    check_origin(root, url)
    env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1")
    env.pop("PIG_ALLOW_MAIN_PUSH", None)
    env.pop("GIT_INDEX_FILE", None)

    def success(head, already):
        return dict(ok=True, already_published=already, path=path, sha=head, branch=SESSION_LOGS_BRANCH,
                    recheck=_dispatch(root, url, head, source.stem))

    def existing(refs):
        logs = session_store.snapshot_refs(root, refs, strict=True)
        record = logs.find(source.name, source.stem)
        if record and not session_store.equivalent(record.raw, raw):
            raise ValueError("a different log already exists at this path or session ID")
        return record

    tracking = "refs/remotes/origin/" + SESSION_LOGS_BRANCH
    seen = bool(git_bytes(root, "for-each-ref", "--format=%(objectname)", tracking))
    for _ in range(4):
        main = session_store.fetch_branch(root, "main")
        historical = existing({"main": main})
        advertised = session_store.remote_head(root)
        if not advertised and seen:
            raise ValueError("origin/session-logs disappeared; refusing to bootstrap")
        parent = None
        if advertised:
            seen = True
            parent = session_store.fetch_branch(root, SESSION_LOGS_BRANCH)
            if parent != advertised:
                continue  # Another publisher advanced the ref during fetch.
            if existing({SESSION_LOGS_BRANCH: parent}):
                return success(parent, True)
        if historical:
            return dict(ok=True, already_published=True, path=path, sha=main, branch="main",
                        recheck="pending")
        head = _commit_log(root, parent, path, raw, env)
        check_origin(root, url)
        result = subprocess.run(["git", "push", "origin", f"{head}:refs/heads/{SESSION_LOGS_BRANCH}"],
                                cwd=root, env=env, capture_output=True)
        if not result.returncode:
            return success(head, False)
        remote = session_store.remote_head(root)
        if remote == head:
            return success(head, True)  # Accepted, but the acknowledgement was lost.
        if not remote or remote == parent:
            break
        seen = True
    raise ValueError("push rejected; check origin, pre-push and permissions; source retained")


def warn_empty_snapshot(data):
    item = data.get("t3", {})
    if item.get("status") != "collected":
        return
    doc = item["snapshot"]
    if (not doc["daily"] and not doc.get("daily_time")) or doc.get("diagnostics", {}).get("matched_projects") == 0:
        print("Warning: empty T3 snapshot or no matching Pig Game projects. Run python3 tools/t3_usage.py doctor.",
              file=sys.stderr)


def sync_usage(root, args):
    from session_usage import record

    start = datetime.now(timezone.utc)
    day = start.date().isoformat()
    sid = f"{day}_{args.contributor}_{args.milestone}_{uuid.uuid4().hex[:12]}"
    # A retryable local record, independent of any active task or log worktree.
    path = session_file_path(Path.home() / ".pig-game/statistics", sid)
    data = dict(schema_version=SCHEMA_VERSION, session_id=sid, date=day, contributor=args.contributor,
                milestone=args.milestone, machine=args.machine, vendor=args.vendor, kind="usage-sync",
                started_at=start.isoformat(), tasks=[], swarm={"stop_reason": "done"})
    relative = "/".join(path.parts[-3:])
    validate_log(relative, session_bytes(data))
    status = record(root, data, finish=True, compact=True, include_history=args.include_history)
    if status != "collected":
        raise ValueError(f"T3 {status}. Run python3 tools/t3_usage.py doctor before retrying sync-usage.")
    data["finished_at"] = datetime.now(timezone.utc).isoformat()
    validate_publication(relative, session_bytes(data, compact=True))
    atomic_write_json(path, data, compact=True)
    warn_empty_snapshot(data)
    result = dict(status="created", session_id=sid, path=str(path), t3=status)
    if args.publish:
        try:
            result["publication"] = publish(root, path)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise ValueError(f"Publication failed. Retry publish --session \"{path}\"") from exc
        result["status"] = "published"
    return result


def split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create or update per-session telemetry logs.")
    parser.add_argument("--root", help="Repository root override.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Create a new unique session log file.")
    p_init.add_argument("--contributor", required=True)
    p_init.add_argument("--milestone", required=True)
    p_init.add_argument("--branch", required=True)
    p_init.add_argument("--base-sha", default="unknown")
    p_init.add_argument("--orchestrator-model", dest="orchestrator_model", default=None,
                        help="Модель оркестратора (обязательно).")
    p_init.add_argument("--orchestrator-effort", dest="orchestrator_effort", default=None,
                        help="Effort оркестратора (по умолчанию high).")
    # Устаревшие синонимы: открытые ветки других задач ещё зовут старые флаги.
    p_init.add_argument("--lead-model", dest="orchestrator_model", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_init.add_argument("--lead-effort", dest="orchestrator_effort", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_init.add_argument("--worktree", action="store_true", default=True)
    p_init.add_argument("--session-id", default=None)
    p_init.add_argument("--machine", default=None, help="Machine label from docs/team/machines.yaml.")
    p_init.add_argument("--out", default=None,
                        help="Явный путь к файлу лога (без worktree logs/<S>; прежнее поведение).")
    p_init.add_argument("--worktrees-dir", default=None,
                        help=f"Каталог worktree (иначе ${WORKTREES_ENV} или ~/work/project-pig/worktrees).")
    p_init.add_argument("--vendor", default=None, help="Agent vendor (anthropic, openai, ...).")

    p_sync = sub.add_parser("sync-usage", help="Collect project usage without a PR or active task.")
    p_sync.add_argument("--contributor", required=True)
    p_sync.add_argument("--machine", required=True)
    p_sync.add_argument("--vendor", required=True)
    p_sync.add_argument("--milestone", default="usage-sync")
    p_sync.add_argument("--publish", action="store_true", help="Publish the validated log to session-logs.")
    p_sync.add_argument("--include-history", action="store_true",
                        help="With owner consent include pre-enrollment project turns for this sync only.")

    p_ev = sub.add_parser("add-event", help="Append a swarm event to an existing session file.")
    p_ev.add_argument("--session", default="auto")
    p_ev.add_argument("--type", required=True, help="One of: " + ", ".join(EVENT_TYPES))
    p_ev.add_argument("--repo", default=None)
    p_ev.add_argument("--issue", type=int, default=None)
    p_ev.add_argument("--pr", type=int, default=None)
    p_ev.add_argument("--task-id", default=None)
    p_ev.add_argument("--actor", default=None)
    p_ev.add_argument("--machine", default=None)
    p_ev.add_argument("--details", default=None, help="JSON object with event details.")
    p_ev.add_argument("--at", default=None, help="ISO timestamp (default: now, UTC).")

    p_fin = sub.add_parser("finish", help="Write the swarm block (stop reason, limits) into a session file.")
    p_pub = sub.add_parser("publish", help="Publish one finished v2 log")
    p_pub.add_argument("--session", required=True)
    p_pub.add_argument("--check", action="store_true", help="Validate locally without contacting GitHub.")
    p_fin.add_argument("--compact", action="store_true", help="Compact JSON and T3 rows, using period totals for long histories.")
    p_fin.add_argument("--session", required=True)
    p_fin.add_argument("--stop-reason", required=True, choices=STOP_REASONS)
    p_fin.add_argument("--limit-start-pct", type=float, default=None)
    p_fin.add_argument("--limit-end-pct", type=float, default=None)

    p_task = sub.add_parser("add-task", help="Append a task and run record to an existing session file.")
    p_task.add_argument("--session", default="auto", help="Path to session JSON file.")
    p_task.add_argument("--task-id", required=True)
    p_task.add_argument("--title", required=True)
    p_task.add_argument("--summary", default="")
    p_task.add_argument("--status", default="completed")
    p_task.add_argument("--role", required=True)
    p_task.add_argument("--model", required=True)
    p_task.add_argument("--effort", required=True)
    p_task.add_argument("--active-sec", type=int, default=0)
    p_task.add_argument("--tokens-in", type=int, default=None)
    p_task.add_argument("--tokens-cached", type=int, default=None)
    p_task.add_argument("--tokens-out", type=int, default=None)
    p_task.add_argument("--accuracy", choices=["exact", "estimated", "n/a"], default="n/a")
    p_task.add_argument("--skills", default="")
    p_task.add_argument("--subagents", default="")
    p_task.add_argument("--tools", default="")
    p_task.add_argument("--parallel-tests", action="store_true")
    p_task.add_argument("--suites-total", type=int, default=0)
    p_task.add_argument("--suites-passed", type=int, default=0)

    p_from = sub.add_parser("from-json", help="Validate and write a complete session log JSON.")
    p_from.add_argument("--input", required=True)

    args = parser.parse_args(argv)
    root = repo_root(args.root)

    def analytics(kind, data, payload, **kwargs):
        try:
            from dev_analytics.hooks import emit_hook_event, load_active_session_pointer
            pointer = load_active_session_pointer(root) or {}
            emit_hook_event(root, kind, payload, contributor=data.get("contributor"), machine=data.get("machine"), milestone_id=data.get("milestone"), session_id=data.get("session_id"), parent_run_id=pointer.get("parent_run_id"), source_id="session_logs", **kwargs)
        except Exception:
            pass

    try:
        if args.cmd in ("add-task", "add-event") and args.session in (None, "auto"):
            try:
                from dev_analytics.hooks import load_active_session_pointer
                pointer = load_active_session_pointer(root)
            except Exception:
                pointer = None
            if not pointer or not pointer.get("session_path"):
                raise ValueError("No active session; specify --session")
            args.session = pointer["session_path"]
        if args.cmd == "sync-usage":
            print(json.dumps(sync_usage(root, args)))
            return 0
        if args.cmd == "publish":
            source = Path(args.session).expanduser()
            if args.check:
                _, raw = checked_log(source)
                warn_empty_snapshot(json.loads(raw))
                print(json.dumps({"status": "valid", "bytes": len(raw)}))
                return 0
            published = publish(root, source)
            try:
                data = json.loads(Path(args.session).expanduser().read_text(encoding="utf-8"))
                analytics("session_publish", data, {"status": "published"})
            except Exception:
                pass
            print(json.dumps(published))
            return 0
        if args.cmd == "init":
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            sid = args.session_id or f"{today}_{args.contributor}_{args.milestone}_{uuid.uuid4().hex[:6]}"
            if not args.orchestrator_model:
                raise ValueError("--orchestrator-model is required")
            if args.out:
                path = Path(args.out).expanduser().resolve()
            else:
                path = session_file_path(resolve_log_root(root, sid, args.worktrees_dir), sid).resolve()
            if path.exists():
                raise ValueError(f"Session file already exists: {path}")
            if args.orchestrator_effort is None:
                args.orchestrator_effort = "high"
            payload = {
                "schema_version": SCHEMA_VERSION,
                "session_id": sid,
                "date": today,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "contributor": args.contributor,
                "milestone": args.milestone,
                "branch": args.branch,
                "worktree": bool(args.worktree),
                "base_sha": args.base_sha,
                "orchestrator_model": args.orchestrator_model,
                "orchestrator_effort": args.orchestrator_effort,
                "tasks": [],
            }
            if args.machine:
                payload["machine"] = args.machine
            if args.vendor:
                payload["vendor"] = args.vendor
            payload = validate_and_enrich_session(payload, root)
            from session_usage import record
            usage_status = record(root, payload)
            atomic_write_json(path, payload)
            try:
                from dev_analytics.hooks import save_active_session_pointer
                save_active_session_pointer(root, session_id=sid, session_path=str(path), contributor=args.contributor, milestone=args.milestone, machine=args.machine)
                analytics("session_start", payload, {"branch": args.branch}, unique_key=f"{sid}:start", occurred_at=payload["started_at"])
            except Exception:
                pass
            print(json.dumps({"status": "created", "session_id": sid, "path": str(path),
                              "t3": usage_status}, ensure_ascii=False))
            return 0

        if args.cmd == "add-task":
            path = Path(args.session).resolve()
            data = json.loads(path.read_text(encoding="utf-8"))
            subagent_list = split_csv(args.subagents)
            if args.role != "orchestrator" and args.role not in subagent_list:
                subagent_list.append(args.role)
            sid = data.get("session_id") or path.stem
            index = len(data.get("tasks", []))
            at = datetime.now(timezone.utc).isoformat()
            task = {
                "at": at,
                "task_id": args.task_id,
                "title": args.title,
                "summary": args.summary,
                "status": args.status,
                "runs": [
                    {
                        "run_id": f"{sid}:{index}:0",
                        "at": at,
                        "role": args.role,
                        "model": args.model,
                        "effort": args.effort,
                        "active_time_sec": max(0, args.active_sec),
                        "tokens": {
                            "input": args.tokens_in,
                            "cached_input": args.tokens_cached,
                            "output": args.tokens_out,
                            "accuracy": args.accuracy,
                        },
                        "estimated_api_cost_usd": None,
                    }
                ],
                "skills_used": split_csv(args.skills),
                "subagents_used": subagent_list,
                "tools_used": split_csv(args.tools),
                "parallel_tests": {
                    "used": bool(args.parallel_tests),
                    "suites_total": args.suites_total,
                    "suites_passed": args.suites_passed,
                    "fail_fast_disabled": bool(args.parallel_tests),
                },
            }
            data.setdefault("tasks", []).append(task)
            data = validate_and_enrich_session(data, root, new_task=task)
            atomic_write_json(path, data)
            last_run = data["tasks"][-1]["runs"][-1]
            analytics("task_event", data, {"status": args.status, "title": args.title},
                      task_id=args.task_id, unique_key=f"{sid}:task:{index}", occurred_at=at)
            analytics("agent_run", data, {"status": args.status, **last_run}, task_id=args.task_id,
                      run_id=last_run["run_id"], unique_key=f"{sid}:run:{index}:0", occurred_at=at)
            print(
                json.dumps(
                    {
                        "status": "updated",
                        "task_id": args.task_id,
                        "estimated_api_cost_usd": last_run["estimated_api_cost_usd"],
                        "path": str(path),
                    },
                    ensure_ascii=False,
                )
            )
            return 0

        if args.cmd == "add-event":
            path = Path(args.session).resolve()
            data = json.loads(path.read_text(encoding="utf-8"))
            details = {}
            if args.details:
                try:
                    details = json.loads(args.details)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"--details is not valid JSON: {exc}") from exc
            event = {
                "type": args.type,
                "at": args.at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "repo": args.repo,
                "issue": args.issue,
                "pr": args.pr,
                "task_id": args.task_id,
                "actor": args.actor,
                "machine": args.machine or data.get("machine"),
                "details": details,
            }
            validate_event(event)
            data["schema_version"] = max(SCHEMA_VERSION, int(data.get("schema_version", 1)))
            events = data.get("swarm_events")
            if not isinstance(events, list):
                events = []
            events.append(event)
            data["swarm_events"] = events
            data = validate_and_enrich_session(data, root)
            atomic_write_json(path, data)
            sid = data.get("session_id") or path.stem
            fields = {**details, "action": args.type}
            if args.type == "friction":
                fields["category"] = details["kind"]
            analytics("friction" if args.type == "friction" else "swarm_event", data, fields,
                      task_id=args.task_id, issue_id=args.issue, pr_id=args.pr,
                      unique_key=f"{sid}:swarm:{len(events)-1}", occurred_at=event["at"])
            print(json.dumps({"status": "event_added", "type": args.type, "events": len(events), "path": str(path)}, ensure_ascii=False))
            return 0

        if args.cmd == "finish":
            path = Path(args.session).resolve()
            data = json.loads(path.read_text(encoding="utf-8"))
            for name, val in (("--limit-start-pct", args.limit_start_pct), ("--limit-end-pct", args.limit_end_pct)):
                if val is not None and not 0 <= val <= 100:
                    raise ValueError(f"{name} must be within 0..100")
            data["schema_version"] = max(SCHEMA_VERSION, int(data.get("schema_version", 1)))
            swarm = data.get("swarm") if isinstance(data.get("swarm"), dict) else {}
            swarm["skill"] = swarm.get("skill") or "flow"
            swarm["stop_reason"] = args.stop_reason
            swarm["limits"] = {"start_left_pct": args.limit_start_pct, "end_left_pct": args.limit_end_pct}
            data["swarm"] = swarm
            data["finished_at"] = datetime.now(timezone.utc).isoformat()
            data = validate_and_enrich_session(data, root)
            from session_usage import record
            usage_status = record(root, data, finish=True, compact=args.compact)
            atomic_write_json(path, data, compact=args.compact)
            if usage_status not in ("collected", "not_installed"):
                raise ValueError(collection_failure(usage_status, args.stop_reason, args.compact))
            analytics("session_finish", data, {"status": args.stop_reason},
                      unique_key=f"{data.get('session_id') or path.stem}:finish", occurred_at=data["finished_at"])
            try:
                from dev_analytics.hooks import load_active_session_pointer, clear_active_session_pointer
                pointer = load_active_session_pointer(root)
                if pointer and pointer.get("session_id") == data.get("session_id"):
                    clear_active_session_pointer(root)
            except Exception:
                pass
            print(json.dumps({"status": "finished", "stop_reason": args.stop_reason, "path": str(path),
                              "t3": usage_status}, ensure_ascii=False))
            return 0

        if args.cmd == "from-json":
            raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
            data = validate_and_enrich_session(raw, root)
            sid = data.get("session_id") or f"{data.get('date', 'session')}_{uuid.uuid4().hex[:6]}"
            path = session_file_path(root, sid)
            atomic_write_json(path, data)
            print(json.dumps({"status": "written", "session_id": sid, "path": str(path)}, ensure_ascii=False))
            return 0
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    return 1


if __name__ == "__main__":
    sys.exit(main())
