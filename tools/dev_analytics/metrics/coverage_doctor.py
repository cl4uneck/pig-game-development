from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from ..collectors.sessions import session_store

from collections import Counter, defaultdict
import json
import sqlite3
from statistics import mean, pstdev

from .. import SCHEMA_VERSION
from ..constants import MANDATORY_FIELDS_BY_EVENT, parse_utc, now_utc
from ..registry import validate_registry
from ..security import scan_for_secrets
from ..storage import read_json
from . import group, normalize, numeric, ratio, seconds, select


def _pending(outbox):
    rows = outbox.pending() if hasattr(outbox, "pending") else outbox or []
    return list({r.get("event_id", i): r for i,r in enumerate(rows)}.values())


def _evidence(paths):
    expected = defaultdict(set)
    errors = []
    records = session_store.snapshot(paths.dev_root, include_local=True)
    errors.extend(d["file"] for d in records.diagnostics)
    for path in records:
        try:
            data = path.decode()
            key = data.get("contributor"), "session_logs"
            sid = data.get("session_id") or path.stem
            expected[key].add(("session_id", str(sid)))
            for task in data.get("tasks") or []:
                if task.get("task_id"):
                    expected[key].add(("task_id", str(task["task_id"])))
                for run in task.get("runs") or []:
                    if run.get("run_id"):
                        expected[key].add(("run_id", str(run["run_id"])))
        except (ValueError, OSError, AttributeError, TypeError):
            errors.append(path.name)
    for path in paths.team_events_dir.glob("*/*.jsonl"):
        try:
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                if line.strip():
                    row = json.loads(line)
                    expected[row.get("contributor", path.parent.name), row["source_id"]].add(
                        ("event_id", str(row["event_id"])))
        except (ValueError, OSError, KeyError, AttributeError, TypeError):
            errors.append(path.name)
    return expected, errors


def compute_coverage(paths, events, sources_state, outbox=None, store=None, registry=None):
    pending = _pending(outbox)
    rejected, receipts = [], {}
    if hasattr(store, "conn"):
        rejected = [dict(r) for r in store.conn.execute("SELECT * FROM rejected_events")]
        receipts = dict(store.conn.execute("SELECT event_id, confirmed_at FROM sync_receipts"))
    if hasattr(outbox, "receipts_path"):
        receipts.update(read_json(outbox.receipts_path, {}))
    fields = (registry or {}).get("mandatory_fields_by_event", MANDATORY_FIELDS_BY_EVENT)
    expected, errors = _evidence(paths)
    sources = sources_state.get("sources", sources_state)
    metadata = {(s.get("contributor"), s.get("source_id", k)): s for k,s in sources.items() if isinstance(s, dict)}
    known = {p.stem for p in (paths.dev_root/"logs/contributors").glob("*.json")}
    actual, queued, bad = [group(rows, "contributor", "source_id") for rows in (events, pending, rejected)]
    keys = set(metadata) | set(expected) | set(actual) | set(queued) | set(bad)
    keys.update((c, "session_logs") for c in known)
    audit = []
    for key in sorted(keys, key=str):
        contributor, source = key
        src = metadata.get(key, metadata.get((None, source), {}))
        rows = actual[key]
        checks = [e.get(k) not in (None, "", []) for e in rows for k in fields.get(e.get("event_type"), [])]
        seen = {(k, str(e[k])) for e in rows for k in ("event_id", "session_id", "run_id", "task_id", "pr_id", "check_id")
                if k in e}
        missing = expected[key] - seen
        for k in ("task_id", "run_id", "pr_id", "check_id"):
            missing.update((k,str(v)) for v in src.get("expected_"+k+"s", []) if (k,str(v)) not in seen)
        opened = {e.get("session_id") for e in select(rows, "session_start")} - {
            e.get("session_id") for e in select(rows, "session_finish")}
        reasons = [reason for reason, test in (("missing_records", missing), ("pending_outbox", queued[key]),
                   ("rejected_events", bad[key]), ("missing_fields", False in checks),
                   ("open_sessions", opened), ("source_not_connected", rows and not src.get("connected_at")))
                   if test]
        if missing or bad[key] or queued[key]:
            status = "confirmed_gap"
        elif reasons:
            status = "suspected_gap"
        elif not rows:
            status = "no_activity" if src.get("activated_at") else "unknown_coverage"
        else:
            status = "ok" if checks else "unknown_coverage"
        stamps = [receipts[e["event_id"]] for e in rows if e.get("event_id") in receipts]
        if src.get("last_sync_at"):
            stamps.append(src["last_sync_at"])
        audit.append(dict(contributor=contributor, source_id=source, connected_at=src.get("connected_at"),
                          activated_at=src.get("activated_at"), last_sync_at=max(stamps, default=None),
                          pending_events=len(queued[key]), rejected_events=len(bad[key]), unclosed_sessions=len(opened),
                          mandatory_fill_rate_pct=100*sum(checks)/len(checks) if checks else None,
                          denominator=len(checks) or "unavailable", missing_records=len(missing),
                          gap_classification=status, reasons=reasons, remediation=(
                              "Отправьте очередь и проверьте квитанции." if queued[key] else
                              "Сверьте журнал с источником и повторите импорт." if reasons else
                              "Проверьте подключение источника." if status=="unknown_coverage" else None)))
    gaps = [r for r in audit if r["gap_classification"] in ("confirmed_gap", "suspected_gap")]
    return dict(report_complete=bool(audit) and not pending and not errors and not gaps and
                all(r["gap_classification"]!="unknown_coverage" for r in audit),
                contributors=audit, gaps=gaps, pending_events=len(pending), rejected_events=len(rejected),
                unreadable_sources=errors, telemetry={str(r["contributor"])+"/"+str(r["source_id"]):r["mandatory_fill_rate_pct"]
                    for r in audit if r["mandatory_fill_rate_pct"] is not None})


DEFAULTS = dict(z_score=2.5, repeated_ci_failures=3, stuck_tasks=7*86400, long_blocks=86400, excessive_retries=3)


def detect_anomalies(events, coverage, ci, progress, ledger, config=None, cutoff=None):
    overrides = config if isinstance(config, dict) else read_json(config, {}) if config else {}
    thresholds = {**DEFAULTS, **overrides}
    alerts, stats = [], {}
    def alert(name, value, threshold=None):
        alerts.append(dict(kind=name, value=value, threshold=thresholds.get(threshold or name),
                           threshold_source="configured" if (threshold or name) in overrides else "default_threshold"))
    if ci.get("red_main") is True:
        alert("red_main", True)
    for inc in ci.get("incidents") or []:
        if inc["occurrences"]>=thresholds["repeated_ci_failures"]:
            alert("repeated_ci_failures", inc["signature"])
    if coverage["gaps"] or coverage["pending_events"]:
        alert("missing_expected_telemetry", len(coverage["gaps"]))
    for key, rows in group(select(events, "task_event"), "task_key").items():
        e = rows[-1]
        if e.get("status") in ("active", "started", "in_progress", "blocked", "open"):
            age = seconds(e.get("updated_at") or e.get("occurred_at"), cutoff or now_utc())
            if age and age>=thresholds["stuck_tasks"]:
                alert("stuck_tasks", key)
            blocked = seconds(e.get("blocked_at") or e.get("occurred_at"), cutoff or now_utc())
            if e.get("status")=="blocked" and blocked and blocked>=thresholds["long_blocks"]:
                alert("long_blocks", key)
        if e.get("attempt_count", 1)-1>=thresholds["excessive_retries"]:
            alert("excessive_retries", key)
    series = dict(task_duration_spike=[x["times"]["cycle_time"] for x in progress.get("observations", [])],
                  token_spike=[r["total"] for r in ledger], cost_spike=[r["api_equivalent"] for r in ledger],
                  sudden_coverage_drop=[e.get("coverage_pct") for e in events])
    for name, rows, field, positive in (
            ("error_spike", select(events, "check_run", "ci_workflow_run"), "status", {"failed","failure","error"}),
            ("model_success_drop", ledger, "status", {"success","accepted","completed"}),
            ("review_return_spike", select(events, "review_event"), "state", {"changes_requested"})):
        days = group([dict(e, day=e["occurred_at"][:10]) for e in rows if e.get(field)], "day")
        series[name] = [sum(str(e.get("conclusion") or e[field]).lower() in positive for e in rs)/len(rs)
                        for rs in days.values()]
    for name, values in series.items():
        data = [x for x in values if numeric(x)]
        stats[name] = dict(sample_size=len(data))
        if len(data)<8:
            stats[name]["warmup_notice"] = "период накопления данных"
            continue
        baseline, latest = data[:-1], data[-1]
        delta = (latest-mean(baseline)) * (-1 if name.endswith("drop") else 1)
        std = pstdev(baseline)
        stats[name].update(method="z_score", z_score=ratio(delta, std))
        if delta > thresholds["z_score"]*std:
            alert(name, latest, "z_score")
    return dict(alerts=alerts, series=stats, thresholds=thresholds,
                threshold_source="configured" if overrides else "default_threshold",
                warmup_notice="период накопления данных" if any(s["sample_size"]<8 for s in stats.values()) else None)


def run_doctor(paths, store, outbox, registry, activation_state, sources_state):
    problems = []
    try:
        validate_registry(registry)
    except (KeyError, ValueError, TypeError):
        problems.append("Проверьте версию схемы и определения реестра.")
    try:
        if store.conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            problems.append("Перестройте локальное хранилище из журналов.")
        rows = normalize(store)
        coverage = compute_coverage(paths, rows, sources_state, outbox, store, registry)
        if scan_for_secrets([rows, _pending(outbox), registry, activation_state, sources_state]):
            problems.append("Обнаружены секреты. Остановите экспорт и очистите источник.")
        if coverage["pending_events"]:
            problems.append("Отправьте локальную очередь и проверьте квитанции.")
        if coverage["gaps"] or coverage["unreadable_sources"]:
            problems.append("Сверьте пропуски с журналами и повторите сбор.")
        if any(r.get("schema_version")!=SCHEMA_VERSION for r in rows):
            problems.append("Проверьте версии событий перед импортом.")
    except (sqlite3.Error, ValueError, OSError, TypeError, AttributeError):
        coverage = None
        problems.append("Проверьте целостность SQLite, очереди и журналов.")
    active = {s.get("source_id", k) for k,s in sources_state.get("sources", {}).items() if s.get("activated_at")}
    required = set()
    for key, row in activation_state.get("metrics", {}).items():
        if (row.get("collection_status")=="active") != bool(row.get("activated_at")) and row.get(
                "collection_status") not in ("historical", "deactivated"):
            problems.append("Сверьте статус и дату активации " + key)
        if row.get("collection_status")=="active":
            required.update(s for m in registry.get("metrics", []) if m.get("metric_id")==row.get("metric_id")
                            for s in m.get("required_sources", []))
    if required-active:
        problems.append("Подключите отсутствующие источники и проверьте дату активации.")
    if any(s.get("schema_version") != SCHEMA_VERSION for s in (activation_state, sources_state)):
        problems.append("Обновите схему состояния источников и активации.")
    for source in sources_state.get("sources", {}).values():
        try:
            if source.get("connected_at") and source.get("activated_at") and parse_utc(
                    source["connected_at"])>parse_utc(source["activated_at"]):
                problems.append("Дата подключения источника позже активации. Проверьте часы и состояние.")
        except (ValueError, TypeError, OverflowError):
            problems.append("Исправьте дату подключения источника.")
    return dict(ok=not problems, remediation=problems, missing_sources=sorted(required-active), coverage=coverage)
