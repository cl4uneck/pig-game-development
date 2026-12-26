from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from ..collectors.sessions import session_store

from datetime import timedelta

from .. import SCHEMA_VERSION, PACKAGE_VERSION
from ..activation import (effective_metric_start, initial_activation_state, is_event_eligible,
                          load_activation_state, load_sources, metric_key)
from ..collectors.manifest import load_manifests
from ..constants import PROJECT_ID, format_utc, now_utc, parse_utc, to_local_tz
from ..registry import build_default_registry
from ..security import redact_value
from ..storage import AnalyticsPaths, AnalyticsStore, OutboxQueue, read_json
from . import group, items, normalize, select, total
from .agents_costs import compute_agents_costs
from .coverage_doctor import compute_coverage, detect_anomalies
from .cross_link import compute_cross_analytics
from .git_pr_team import compute_git_pr, compute_team
from .incidents import compute_incidents
from .progress import compute_progress
from .quality_skills import compute_quality, compute_skills

DIMENSIONS = "repository_id milestone_id contributor agent_role model provider task_type complexity status module".split()
TYPES = dict(tasks="task_event agent_run", time="task_event agent_run pr_event review_event ci_workflow_run", milestone="task_event",
             agent="agent_run", usage="agent_run quota_snapshot swarm_event", git="git_commit pr_event",
             pr="pr_event review_event", ci="check_run ci_job ci_workflow_run test_result incident_event build_manifest",
             quality="quality_snapshot git_commit test_result task_event", tool="tool_usage friction swarm_event",
             team="agent_run swarm_event session_start session_finish task_event",
             cross="agent_run task_event pr_event git_commit build_manifest playtest_signal",
             historical="session_start session_finish task_event agent_run tool_usage")


def _boundary(value, tz, end=False):
    if not value:
        return None
    dt = parse_utc(value)
    if isinstance(value, str) and len(value)==10:
        dt = dt.replace(tzinfo=to_local_tz(dt, tz).tzinfo)
        if end:
            dt += timedelta(days=1, microseconds=-1)
    return parse_utc(dt)


def _matches(row, filters, start, end):
    if not row.get("occurred_at"):
        return False
    at = parse_utc(row["occurred_at"])
    if (start and at<start) or at>end:
        return False
    for name in DIMENSIONS:
        if filters.get(name) in (None, "", []):
            continue
        values = list(items(row.get(name)))
        if name=="module":
            values += [f.get("module") for f in items(row.get("files")) if isinstance(f, dict)]
        if not set(map(str, values)).intersection(map(str, items(filters[name]))):
            return False
    return True


def _historical(rows):
    runs = select(rows, "agent_run")
    return dict(sessions=len({e["session_id"] for e in rows if e.get("session_id")}),
                tasks=len(select(rows, "task_event")), runs=len(runs),
                active_time=total(e.get("active_time_sec") for e in runs),
                skills=sum(e.get("category")=="skills" for e in select(rows, "tool_usage")))


def _session_versions(paths):
    versions = {}
    for path in session_store.snapshot(paths.dev_root, include_local=True):
        try:
            row = path.decode()
            versions[row.get("contributor"), row.get("session_id") or path.stem] = row.get("schema_version")
        except (OSError, ValueError, AttributeError):
            continue
    return versions


def _record(e):
    kind = dict(task_event="task", pr_event="pr", review_event="review", ci_workflow_run="ci_run",
                check_run="ci_run", incident_event="incident").get(e["event_type"], e["event_type"])
    return dict(e, kind=kind, ts=e["occurred_at"], repo=e["repository_id"], milestone=e.get("milestone_id"),
                id=e.get("event_id") or e.get("unique_key"), sha=e.get("commit_sha"), source=e.get("source_id"))


def compute_snapshot(events_or_store, paths, *, registry=None, activation_state=None, sources_state=None,
                     manifests=None, outbox=None, tz_name="Europe/Kyiv", filters=None, include_synthetic=False,
                     pricing_path=None, config_path=None, anomaly_config=None):
    paths = paths or AnalyticsPaths()
    state = paths.team_store_dir
    registry = registry if registry is not None else read_json(state/"metric-registry.json", build_default_registry())
    if activation_state is None:
        activation_state = load_activation_state(state) if (state/"activation-state.json").exists() else initial_activation_state(registry)
    sources_state = load_sources(state) if sources_state is None else sources_state
    if outbox is None:
        outbox = OutboxQueue(paths)
    filters = dict(filters or {})
    stamp = now_utc()
    lower = _boundary(filters.get("period_from"), tz_name)
    cutoff = _boundary(filters.get("period_to"), tz_name, True) or parse_utc(stamp)
    rows = normalize(events_or_store)
    if not include_synthetic:
        rows = [r for r in rows if not r.get("is_synthetic") and r.get("environment", "production")=="production"]
    versions = _session_versions(paths) if any(r.get("source_id")=="session_logs" for r in rows) else {}
    for row in rows:
        if row.get("milestone"):
            row.setdefault("milestone_id", row["milestone"])
        if row.get("source_id")=="session_logs":
            row.setdefault("environment_type", row.get("environment", "production"))
            row.setdefault("session_schema_version", row.get("log_schema_version") or versions.get((row.get("contributor"), row.get("session_id"))))
    # Older caches also store transitions separately from the current issue snapshot.
    issues = {r["task_key"]: r for r in rows if r.get("source_id") == "github_issues"
              and r.get("task_key") and not r.get("action")}
    for row in rows:
        if row.get("source_id") == "github_issues" and row.get("action"):
            issue = issues.get(row.get("task_key"), {})
            for field in ("milestone_id", "timeline_status", "created_at"):
                if field in issue:
                    row[field] = issue[field]
    coverage = compute_coverage(paths, rows, sources_state, outbox, events_or_store, registry)
    # A later comment moves updated_at past the report window. Start those
    # issues at creation and replay only transitions admitted by the cutoff.
    future = {key for key, issue in issues.items() if issue.get("created_at")
              and parse_utc(issue["occurred_at"]) > cutoff}
    if future:
        for row in rows:
            if row.get("source_id") != "github_issues" or row.get("task_key") not in future:
                continue
            if not row.get("action"):
                # REST dates the latest closure independently of timeline access.
                if row.get("status") == "closed" and row.get("closed_at") and parse_utc(row["closed_at"]) <= cutoff:
                    row["occurred_at"] = row["closed_at"]
                    continue
                incomplete_history = row.get("timeline_status") in ("cached", "unavailable")
                row.update(occurred_at=row["created_at"], status="unknown" if incomplete_history else "open")
                if incomplete_history:
                    row["unknown_at_cutoff"] = True
                row.pop("closed_at", None)
            elif row["action"] in ("closed", "reopened"):
                row["status"] = "closed" if row["action"] == "closed" else "open"
        # Period and activation filters can drop the creation row while
        # retaining a cached transition. Uncertainty belongs to the whole issue.
        for row in rows:
            if row.get("source_id") == "github_issues" and row.get("action"):
                if issues.get(row.get("task_key"), {}).get("unknown_at_cutoff"):
                    row["unknown_at_cutoff"] = True
        rows.sort(key=lambda row: parse_utc(row["occurred_at"]))
    rows = [e for e in rows if _matches(e, filters, lower, cutoff)]
    incomplete = sorted({e["task_key"] for e in rows if e.get("timeline_status") in ("cached", "unavailable")})
    if incomplete:
        coverage.update(report_complete=False, incomplete_timelines=incomplete)
    manifest_errors = []
    if manifests is None:
        cached = (r[0] for r in events_or_store.conn.execute(
            "SELECT payload_json FROM manifests WHERE payload_json IS NOT NULL")) if hasattr(events_or_store, "conn") else ()
        manifests = load_manifests(state/"manifests", cached=cached, diagnostics=manifest_errors)
    if manifest_errors:
        coverage["manifest_errors"] = manifest_errors
        coverage["report_complete"] = False
    if isinstance(manifests, dict):
        manifests = [manifests] if "build_id" in manifests else list(manifests.values())
    cache, windows, by_category, activation, series, records = {}, {}, {}, {}, {}, {}
    historical = {}
    definitions = registry["metrics"]
    eligible_rows = {}
    version_limits = {}
    for definition in definitions:
        ident = definition["metric_id"]
        ver = definition["metric_version"]
        bound = effective_metric_start(definition, activation_state, sources_state)
        bound = bound[0] if isinstance(bound, tuple) else bound
        if bound and definition["category"]!="historical":
            for older in definitions:
                if older["metric_id"]==ident and older["metric_version"]<ver:
                    old_key = metric_key(ident, older["metric_version"])
                    version_limits[old_key] = min(bound, version_limits.get(old_key, bound))
    def calculate(category, eligible, start, end):
        if category=="historical":
            return _historical(eligible)
        if category in ("tasks", "time", "milestone"):
            p = compute_progress(eligible, start, end, tz_name)
            if category=="milestone":
                return p["milestones"]
            return dict(p["time"], observations=p["observations"]) if category=="time" else p["tasks"]
        if category in ("agent", "usage", "cross"):
            agents, costs = compute_agents_costs(eligible, pricing_path)
            if category=="cross":
                available = [m for m in manifests if isinstance(m, dict) and
                             (include_synthetic or (not m.get("is_synthetic") and m.get("environment","production")=="production"))
                             and (not m.get("created_at") or start<=parse_utc(m["created_at"])<=end)]
                return compute_cross_analytics(eligible, agents["ledger"], available)
            return agents if category=="agent" else costs
        if category=="team":
            return compute_team(eligible, config_path)
        if category in ("git","pr"):
            return compute_git_pr(eligible)[category=="pr"]
        if category=="ci":
            return compute_incidents(eligible)
        if category=="quality":
            return compute_quality(eligible)
        if category=="tool":
            return compute_skills(eligible, paths)
        if category=="delivery":
            audit = coverage["contributors"]
            def column(field):
                return [dict(contributor=r["contributor"], source_id=r["source_id"], value=r[field]) for r in audit]
            return dict(pending=coverage["pending_events"], rejected=coverage["rejected_events"],
                        gaps=coverage["gaps"], coverage=coverage["contributors"], connected=column("connected_at"),
                        last_sync=column("last_sync_at"), open_sessions=column("unclosed_sessions"),
                        completeness=column("mandatory_fill_rate_pct"),
                        overhead=total(e["overhead_ms"] for e in eligible if "overhead_ms" in e))
        return {}

    for m in sorted(definitions, key=lambda x: x["metric_version"]):
        name, version, cat = m["metric_id"], m["metric_version"], m["category"]
        key = metric_key(name, version)
        suffix = name.split(".")[-1]
        status = activation_state.get("metrics", {}).get(key, {})
        effective = effective_metric_start(m, activation_state, sources_state)
        start, missing = effective if isinstance(effective, tuple) else (effective, [])
        if missing:
            scopes = {(r.get("contributor"), r.get("machine"), r.get("environment_type")) for r in rows}
            eligible_starts = []
            for contributor, machine, environment_type in scopes:
                scoped = dict(m, contributor=contributor, machine=machine, environment_type=environment_type)
                bound = effective_metric_start(scoped, activation_state, sources_state)
                scoped_start = bound[0] if isinstance(bound, tuple) else bound
                if scoped_start:
                    eligible_starts.append(scoped_start)
            if eligible_starts:
                start, missing = min(eligible_starts), []
        end = status.get("deactivated_at") or m.get("deactivated_at")
        if key in version_limits and (not end or version_limits[key]<parse_utc(end)):
            end = format_utc(version_limits[key])
        stop = min(cutoff, parse_utc(end)-timedelta(microseconds=1)) if end else cutoff
        state_name = "historical" if cat=="historical" else "deactivated" if end and stop<cutoff else "active"
        if not start or start>cutoff:
            state_name = "awaiting_activation"
        activation[key] = dict(status=state_name, missing_sources=missing, metric_version=version,
                               effective_metric_start=format_utc(start) if start else None, deactivated_at=end)
        if state_name=="awaiting_activation":
            continue
        window = (cat, start, stop, version, tuple(m.get("required_sources", ())),
                  m.get("contributor"), m.get("machine"), m.get("environment_type"))
        if window not in cache:
            eligible = []
            for i,e in enumerate(rows):
                if cat in TYPES and e["event_type"] not in TYPES[cat].split():
                    continue
                if cat=="historical" and (e.get("source_id")!="session_logs" or
                        e.get("session_schema_version", e.get("log_schema_version"))!=version):
                    continue
                if e.get("metric_version", version)!=version or parse_utc(e["occurred_at"])>stop:
                    continue
                candidate = dict(e, is_synthetic=False, environment="production") if include_synthetic else e
                if is_event_eligible(candidate, m, activation_state, sources_state)[0]:
                    eligible.append(e)
                    if cat!="delivery":
                        records[i] = _record(e)
            eligible_rows[window] = eligible
            cache[window] = calculate(cat, eligible, max(start, lower) if lower else start, stop), len(eligible)
        values, n = cache[window]
        if cat=="milestone":
            value = {mid:v.get(suffix) for mid,v in values.items()}
        else:
            value = values.get(suffix)
        sample = value.get("sample_size", n) if isinstance(value, dict) else n
        availability = m.get("accuracy","exact") if sample and value is not None else "unavailable"
        if cat == "milestone" and value and all(v is None for v in value.values()):
            availability = "unavailable"
        if name in ("tasks.reopened", "tasks.backlog", "milestone.burnup", "milestone.burndown",
                    "milestone.forecast"):
            states = {e.get("timeline_status") for e in eligible_rows[window]}
            if "unavailable" in states:
                availability = "unavailable"
            elif "cached" in states and availability == "exact":
                availability = "estimated"
        if cat == "cross" and ((suffix in ("balance_delta", "build_stability_delta") and
                                any(d["accuracy"] == "estimated" for d in value or [])) or
                               (suffix == "performance_regression" and values["estimated_regression"])):
            availability = "estimated"
        series[key] = dict(value=value if n else None, sample_size=sample, availability=availability)
        if cat=="historical":
            historical.setdefault("v"+str(version), {})[suffix] = series[key]["value"]
        elif state_name=="active":
            windows.setdefault(cat, {})[suffix] = window
    for cat, mapping in windows.items():
        result = {}
        # Extra drilldown fields are valid only when the entire category shares a window.
        all_fields = {m["metric_id"].split(".")[-1] for m in definitions if m["category"]==cat}
        if len(set(mapping.values()))==1 and set(mapping)==all_fields:
            data, n = cache[next(iter(mapping.values()))]
            if n:
                result.update(data)
        for suffix, window in mapping.items():
            data, n = cache[window]
            if cat=="milestone":
                for mid, value in data.items():
                    result.setdefault(mid, {})[suffix] = value.get(suffix)
            elif suffix in data:
                val = data[suffix]
                result[suffix] = val if n or isinstance(val, dict) and "sample_size" in val else None
        by_category[cat] = result
    def section(name):
        return by_category.get(name, dict(status="awaiting_activation", label="Ожидает активации"))
    progress = dict(tasks=section("tasks"), time=section("time"), milestones=section("milestone"),
                    observations=section("time").get("observations", []))
    agents, costs, ci = section("agent"), section("usage"), section("ci")
    cross = section("cross")
    cross.setdefault("status", "active")
    if "mechanic_cost" in windows.get("cross", {}):
        cross["effective_metric_start"] = format_utc(windows["cross"]["mechanic_cost"][1])
    cross["missing_sources"] = sorted({s for k,a in activation.items() if k.startswith("cross.") for s in a["missing_sources"]})
    cross.setdefault("manifest_gap", not manifests and not select(rows, "build_manifest"))
    git_pr = dict(git=section("git"), pr=section("pr"), main_recovery=ci.get("recovery"))
    coverage.update(metric_starts={k:v["effective_metric_start"] for k,v in activation.items()},
                    delivery=by_category.get("delivery", {}))
    observed = [records[i] for i in sorted(records)]
    anomaly_inputs = {}
    for cat, field, kinds in (("tasks", "active", ("task_event",)), ("ci", "checks", ("check_run", "ci_workflow_run")),
                              ("pr", "returns", ("review_event",)), ("quality", "coverage", ("quality_snapshot",))):
        window = windows.get(cat, {}).get(field)
        for e in select(eligible_rows.get(window, []), *kinds):
            anomaly_inputs[id(e)] = e
    ledger = agents.get("ledger", [])
    anomalies = detect_anomalies(list(anomaly_inputs.values()), coverage, ci, progress, ledger, anomaly_config, cutoff)
    forecasts = {k:v.get("forecast") for k,v in progress["milestones"].items() if isinstance(v, dict)}
    snapshot = dict(schema_version=SCHEMA_VERSION, generated_at_utc=stamp, generated_at_local=to_local_tz(stamp,tz_name).isoformat(),
                    timezone=tz_name, project_id=PROJECT_ID, filters_applied=filters,
                    activation=dict(metrics=activation, series=series, historical=historical),
                    summary=dict(event_count=len(observed), report_complete=coverage["report_complete"],
                                 unique_tasks=progress["tasks"].get("unique_tasks"), runs=agents.get("runs"),
                                 api_equivalent=costs.get("api_equivalent")),
                    progress=progress, agents=agents, costs=costs, team=section("team"), git_pr=git_pr,
                    ci_incidents=ci, quality=section("quality"), skills_tools=section("tool"), cross_analytics=cross,
                    coverage=coverage, anomalies=anomalies, risks_and_forecasts=dict(risks=anomalies["alerts"], forecasts=forecasts),
                    drilldown=dict(records=observed), records=observed,
                    meta=dict(generated_at=stamp, methodology_version=PACKAGE_VERSION, tz=tz_name),
                    metrics=[dict(m, collection_status=activation[metric_key(m["metric_id"],m["metric_version"])]["status"],
                                  activated_at=activation[metric_key(m["metric_id"],m["metric_version"])]["effective_metric_start"])
                             for m in definitions])
    return redact_value(snapshot)


def build_snapshot(*, state_dir, local_dir, tz="Europe/Kyiv", filters=None):
    paths = AnalyticsPaths(team_store_dir=state_dir, local_dir=local_dir)
    aliases = dict(repo="repository_id", milestone="milestone_id", date_from="period_from", date_to="period_to")
    mapped = {aliases.get(k,k):v for k,v in (filters or {}).items()}
    if not paths.db_path.exists():
        return compute_snapshot([], paths, tz_name=tz, filters=mapped)
    with AnalyticsStore(paths) as store:
        return compute_snapshot(store, paths, tz_name=tz, filters=mapped)
