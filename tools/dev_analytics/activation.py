from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from pathlib import Path
import json
import re
import subprocess

from . import SCHEMA_VERSION
from .constants import format_utc, now_utc, parse_utc
from .security import validate_safe_export
from .registry import get_metric, load_registry, validate_registry
from .storage import AnalyticsPaths, file_lock, read_json, write_json


def metric_key(metric_id, version):
    return f"{metric_id}:v{version}"


def initial_activation_state(registry):
    metrics = {}
    for row in registry["metrics"]:
        key = metric_key(row["metric_id"], row["metric_version"])
        metrics[key] = {k: row[k] for k in (
            "metric_id", "metric_version", "developed_at", "merged_at", "activated_at",
            "first_event_at", "activated_commit", "deactivated_at", "collection_status")}
    return dict(schema_version=SCHEMA_VERSION, status="pending_merge", rule_effective_at=None,
                metrics=metrics)


def initial_sources():
    sources = {}
    for contributor, machine in (("o-e-lytvynskyi", "oleksandr-mac"),
                                 ("Serafym-lab", "s-mac"), ("cl4uneck", "c-win")):
        key = _source_key("session_logs", contributor, machine, None)
        sources[key] = dict(source_id="session_logs", contributor=contributor, machine=machine,
                            environment_type=None, connected_at=None, activated_at=None,
                            first_event_at=None, status="historical_logs_only")
    return dict(schema_version=SCHEMA_VERSION, sources=sources)


def _source_key(source_id, contributor, machine, environment_type):
    if not any((contributor, machine, environment_type)):
        return source_id
    return json.dumps([source_id, contributor, machine, environment_type], separators=(",", ":"))


def load_activation_state(state_dir):
    return read_json(Path(state_dir) / "activation-state.json",
                     initial_activation_state({"metrics": []}))


def load_sources(state_dir):
    return read_json(Path(state_dir) / "sources.json", dict(schema_version=SCHEMA_VERSION, sources={}))


def _production(directory):
    return (directory == AnalyticsPaths().team_store_dir or
            (directory.parts[-2:] == ("logs", "analytics") and (directory.parent.parent / ".git").exists()))


def _verify_delivery(directory, commit):
    if not re.fullmatch("[0-9a-fA-F]{40}", commit or ""):
        raise ValueError("Expected a full merge SHA")
    def git(*args):
        return subprocess.run(["git", "-C", str(directory.parent.parent), *args],
                              capture_output=True, timeout=30, check=True).stdout.decode("utf-8").strip()
    try:
        main = "refs/remotes/origin/main" if "origin" in git("remote").splitlines() else "refs/heads/main"
        sha = commit.lower()
        if sha not in git("rev-list", "--first-parent", "--merges", main).splitlines():
            raise ValueError("Commit is not a merge on main")
        path = "logs/analytics/metric-registry.json"
        git("cat-file", "-e", f"{sha}:tools/dev_analytics.py")
        if not git("diff", "--name-only", sha + "^1", sha, "--", path):
            raise ValueError("Merge did not deliver the metric registry")
        registry = json.loads(git("show", f"{sha}:{path}"))
        validate_registry(registry)
        if git("ls-tree", "--name-only", sha + "^1", "--", path):
            parent = json.loads(git("show", f"{sha}^1:{path}"))
            validate_registry(parent)
            previous = {(m["metric_id"], m["metric_version"]): m for m in parent["metrics"]}
            registry["metrics"] = [m for m in registry["metrics"]
                                   if previous.get((m["metric_id"], m["metric_version"])) != m]
        return format_utc(git("show", "-s", "--format=%cI", sha)), registry
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Cannot verify analytics delivery on main") from exc


def _activation_time(requested, production):
    now = now_utc()
    stamp = format_utc(requested or now)
    if production and stamp != now:
        raise ValueError("Production activation uses the current UTC time, omit --at")
    return stamp


def activate_metric(state_dir, metric_id, *, metric_version=None, activated_at=None,
                    commit_sha=None, post_merge=False, is_test=False, _delivery=None):
    directory = Path(state_dir).resolve()
    production = _production(directory)
    if production and is_test:
        raise ValueError("Test activation cannot mutate production state")
    with file_lock(directory):
        path = directory / "metric-registry.json"
        registry = load_registry(path) if path.exists() else None
        definition = get_metric(registry, metric_id, metric_version) if registry else None
        if registry and not definition:
            raise ValueError("Unknown metric version")
        version = metric_version or (definition or {}).get("metric_version", 1)
        state = load_activation_state(directory)
        key = metric_key(metric_id, version)
        row = state["metrics"].setdefault(key, dict(metric_id=metric_id, metric_version=version,
                                                   developed_at=(definition or {}).get("developed_at"),
                                                   merged_at=None, first_event_at=None))
        existing = row.get("activated_at") or (definition or {}).get("activated_at")
        if existing:
            return dict(changed=False, activated_at=existing)
        if production and not post_merge:
            raise ValueError("Production activation requires post_merge=True")
        stamp = _activation_time(activated_at, production)
        if production:
            merged, delivered = _delivery or _verify_delivery(directory, commit_sha)
            if not definition or get_metric(delivered, metric_id, version) != definition:
                raise ValueError("Metric version was not delivered by this merge")
            if parse_utc(merged) > parse_utc(stamp) or parse_utc(definition["developed_at"]) > parse_utc(merged):
                raise ValueError("Invalid development, merge or activation order")
            row["merged_at"] = merged
        row.update(activated_at=stamp, activated_commit=commit_sha, collection_status="active")
        if post_merge:
            state["status"] = "active"
            if not state.get("rule_effective_at"):
                state["rule_effective_at"] = stamp
        write_json(directory / "activation-state.json", state)
        return dict(changed=True, activated_at=stamp)


def activate_source(state_dir, source_id, *, contributor=None, machine=None,
                    environment_type=None, connected_at=None, activated_at=None, commit_sha=None):
    directory = Path(state_dir)
    validate_safe_export([source_id, contributor, machine, environment_type, commit_sha])
    key = _source_key(source_id, contributor, machine, environment_type)
    with file_lock(directory):
        state = load_sources(directory)
        row = state["sources"].setdefault(key, dict(
            source_id=source_id, contributor=contributor, machine=machine,
            environment_type=environment_type, first_event_at=None))
        if row.get("activated_at"):
            return dict(changed=False, activated_at=row["activated_at"])
        stamp = _activation_time(activated_at, _production(directory.resolve()))
        connected = format_utc(row.get("connected_at") or connected_at or stamp)
        if parse_utc(connected) > parse_utc(stamp):
            raise ValueError("Source activation precedes connection")
        row.update(connected_at=connected, activated_at=stamp, activated_commit=commit_sha,
                   status="active")
        write_json(directory / "sources.json", state)
        return dict(changed=True, activated_at=stamp)


def _metric_state(metric, state):
    rows = state.get("metrics", state)
    name, version = metric["metric_id"], metric.get("metric_version", 1)
    row = rows.get(metric_key(name, version), rows.get(name, {}))
    return row if row.get("metric_version", 1) == version or metric_key(name, version) in rows else {}


def _source_state(sources, name, scope):
    rows = (sources or {}).get("sources", sources or {})
    fields = ("contributor", "machine", "environment_type")
    matching = [row for key, row in rows.items() if isinstance(row, dict)
                and row.get("source_id", key) == name
                and all(not row.get(k) or row[k] == scope.get(k) for k in fields)]
    return max(matching, key=lambda row: sum(bool(row.get(k)) for k in fields), default=None)


def _listed(sources, name):
    rows = (sources or {}).get("sources", sources or {})
    return any(isinstance(row, dict) and row.get("source_id", key) == name
               for key, row in rows.items())


def effective_metric_start(metric_def, activation_state, sources_state):
    row = _metric_state(metric_def, activation_state)
    stamp = row.get("activated_at") or metric_def.get("activated_at")
    starts = [parse_utc(stamp)] if stamp else []
    required = metric_def.get("required_sources", [])
    cross = metric_def.get("cross_system") or len(required) > 1
    missing = []
    for name in required:
        if metric_def.get("collection_status") == "historical":
            continue
        source = _source_state(sources_state, name, metric_def)
        if source and source.get("activated_at"):
            starts.append(parse_utc(source["activated_at"]))
        elif cross or _listed(sources_state, name):
            missing.append(name)
    start = max(starts) if stamp and not missing else None
    return (start, missing) if cross or missing else start


def is_event_eligible(event, metric_def, activation_state, sources_state):
    if event.get("is_synthetic") or event.get("environment", "production") != "production":
        return False, "non_production"
    scope = {**metric_def, **{k: event[k] for k in ("contributor", "machine", "environment_type")
                              if k in event}}
    result = effective_metric_start(scope, activation_state, sources_state)
    start, missing = result if isinstance(result, tuple) else (result, [])
    for name in missing:
        source = _source_state(sources_state, name, scope)
        if source is not None and not source.get("activated_at"):
            return False, "source_not_activated"
        if _listed(sources_state, name):
            return False, "source_not_enrolled"
    if start is None:
        return False, "missing_sources" if missing else "awaiting_activation"
    stamp = event.get("occurred_at") or event.get("event_at")
    if not stamp:
        return False, "missing_event_time"
    try:
        at = parse_utc(stamp)
    except (ValueError, OverflowError):
        return False, "invalid_event_time"
    if at < start:
        return False, "pre_activation"
    row = _metric_state(metric_def, activation_state)
    end = row.get("deactivated_at") or metric_def.get("deactivated_at")
    if end and at >= parse_utc(end):
        return False, "deactivated"
    name = event.get("source_id") or metric_def.get("source")
    source = _source_state(sources_state, name, scope)
    if name and metric_def.get("collection_status") != "historical" and _listed(sources_state, name):
        if source is None:
            return False, "source_not_enrolled"
        if not source.get("activated_at"):
            return False, "source_not_activated"
        if at < parse_utc(source["activated_at"]):
            return False, "source_not_active"
        if source.get("deactivated_at") and at >= parse_utc(source["deactivated_at"]):
            return False, "source_deactivated"
    return True, "eligible"


def record_first_events(directory, store):
    """Persist the first eligible production observation during collection, never during reporting."""
    directory = Path(directory)
    if not (directory / "metric-registry.json").exists():
        return
    from .metrics import normalize
    from .metrics.engine import TYPES
    with file_lock(directory):
        state, sources = load_activation_state(directory), load_sources(directory)
        registry = load_registry(directory / "metric-registry.json")
        waiting = [(m, _metric_state(m, state)) for m in registry["metrics"]
                   if m.get("collection_status") != "historical"]
        waiting = [(m, row) for m, row in waiting if row.get("activated_at") and not row.get("first_event_at")]
        pending_sources = [s for s in sources["sources"].values() if s.get("activated_at") and not s.get("first_event_at")]
        if not waiting and not pending_sources:
            return
        metrics_changed = sources_changed = False
        for e in normalize(store):
            if e.get("is_synthetic") or e.get("environment", "production") != "production":
                continue
            e.setdefault("environment_type", e.get("environment", "production"))
            source = _source_state(sources, e["source_id"], e)
            at = e["occurred_at"]
            if (source in pending_sources and parse_utc(at) >= parse_utc(source["activated_at"])
                    and (not source.get("deactivated_at") or parse_utc(at) < parse_utc(source["deactivated_at"]))):
                source["first_event_at"] = at
                pending_sources.remove(source)
                sources_changed = True
            for metric, row in waiting[:]:
                required = metric["required_sources"]
                if "dev_analytics" not in required and e["source_id"] not in required:
                    continue
                category = metric["category"]
                if category in TYPES and e["event_type"] not in TYPES[category].split():
                    continue
                if e.get("metric_version", metric["metric_version"]) != metric["metric_version"]:
                    continue
                if is_event_eligible(e, metric, state, sources)[0]:
                    row["first_event_at"] = at
                    waiting.remove((metric, row))
                    metrics_changed = True
            if not waiting and not pending_sources:
                break
        if metrics_changed:
            write_json(directory / "activation-state.json", state)
        if sources_changed:
            write_json(directory / "sources.json", sources)


def classify_task_observation(task_created_at, task_closed_at, effective_start):
    if effective_start is None:
        return "pre_activation_excluded"
    start = parse_utc(effective_start)
    if task_closed_at and parse_utc(task_closed_at) < start:
        return "pre_activation_excluded"
    if not task_created_at or parse_utc(task_created_at) < start:
        return "incomplete_pre_activation"
    return "full"
