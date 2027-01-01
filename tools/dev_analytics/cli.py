from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import argparse
import json
import os
import time
from pathlib import Path

# Тяжёлые модули (storage, registry, collectors, metrics) импортируются лениво внутри обработчиков,
# чтобы `--help` и `status --oneline` работали мгновенно.

DEV_ROOT = Path(__file__).resolve().parents[2]
VIEW_TITLES = {
    "agents": "Агенты и модели", "costs": "Токены и стоимость", "progress": "Прогресс разработки",
    "quality": "Качество и CI", "incidents": "Ошибки и инциденты", "frictions": "Проблемы процессов",
    "coverage": "Покрытие и полнота данных",
}


# ------------------------------------------------------------------ helpers
def _dirs(args) -> tuple[Path, Path]:
    from .storage import default_local_dir
    state = Path(getattr(args, "state_dir", None) or DEV_ROOT / "logs" / "analytics")
    explicit_local = getattr(args, "local_dir", None) or os.getenv("DEV_ANALYTICS_LOCAL_DIR")
    local = Path(explicit_local) if explicit_local else default_local_dir(DEV_ROOT)
    return state, local


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def _out(text: str) -> None:
    sys.stdout.write(text if text.endswith("\n") else text + "\n")


def _paths(args):
    from .storage import AnalyticsPaths
    state, local = _dirs(args)
    return AnalyticsPaths(dev_root=DEV_ROOT, team_store_dir=state, local_dir=local)


def _filters(args):
    names = dict(repo="repository_id", milestone="milestone_id", contributor="contributor",
                 model="model", date_from="period_from", date_to="period_to", area="module")
    if getattr(args, "scope", None) in ("day", "week", "month", "range"):
        # Keep the preceding period available to the report comparison.
        names.pop("date_from")
        names.pop("date_to")
    return {key: getattr(args, arg) for arg, key in names.items() if getattr(args, arg, None)}


def _pending(local: Path) -> int:
    try:
        with (local / "outbox.jsonl").open("rb") as h:
            return sum(1 for line in h if line.strip())
    except OSError:
        return 0


def _run_collect(args, paths, store, *, implicit=False):
    from .collectors.pipeline import run_collection
    return run_collection(paths, store, offline=args.offline or implicit,
                          include_github=not args.no_github, include_git=not args.no_git,
                          include_reports=not args.no_reports, include_t3=not args.no_t3,
                          include_quality=not args.no_quality, since=args.since,
                          extra_report_dirs=args.extra_reports_dir)


def _snapshot(args):
    from .metrics.engine import compute_snapshot
    from .storage import AnalyticsStore
    paths = _paths(args)
    with AnalyticsStore(paths) as store:
        errors = []
        if args.collect or not store.conn.execute("SELECT 1 FROM events LIMIT 1").fetchone():
            result = _run_collect(args, paths, store, implicit=not args.collect)
            errors = result["errors"]
            if errors and not getattr(args, "json", False):
                print("Ошибки сбора:", result["errors"], file=sys.stderr)
        snapshot = compute_snapshot(store, paths, tz_name=args.tz, filters=_filters(args))
        if errors:
            snapshot["collector_errors"] = errors
        return snapshot


def _md_table(rows: list[dict], cols: list[str]) -> str:
    esc = lambda v: str("" if v is None else v).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(esc(r.get(c)) for c in cols) + " |" for r in rows]
    return "\n".join(lines)


def _emit_rows(title: str, rows: list[dict], cols: list[str], args, extra: dict | None = None) -> int:
    if getattr(args, "json", False):
        from .security import redact_value
        _out(json.dumps(redact_value(dict(title=title, n=len(rows), rows=rows, **(extra or {}))),
                        ensure_ascii=False, indent=2))
    elif getattr(args, "markdown", False):
        _out(f"# {title}\n\nЗаписей: {len(rows)}\n\n" + (_md_table(rows, cols) if rows else "Недостаточно данных (n=0)."))
    else:
        _out(f"{title}: записей {len(rows)}")
        for r in rows[:50]:
            _out("  " + " | ".join(str(r.get(c, "")) for c in cols))
        if not rows:
            _out("  Недостаточно данных (n=0).")
    return 0


# ------------------------------------------------------------------ commands
def cmd_init(args) -> int:
    from .registry import build_default_registry, save_registry
    state, local = _dirs(args)
    from .security import validate_safe_export
    from .storage import write_json
    cfg = dict(contributor=args.contributor, machine=args.machine, environment=args.env)
    validate_safe_export(cfg)
    if not args.machine.strip():
        raise ValueError("Укажите псевдоним машины --machine")
    write_json(local / "config.json", cfg)
    reg = state / "metric-registry.json"
    if not reg.exists():
        save_registry(reg, build_default_registry())
    from .activation import initial_activation_state, initial_sources
    from .registry import load_registry
    if not (state / "activation-state.json").exists():
        write_json(state / "activation-state.json", initial_activation_state(load_registry(reg)))
    if not (state / "sources.json").exists():
        write_json(state / "sources.json", initial_sources())
    if args.enroll:
        from .activation import activate_source
        res = activate_source(state, "session_logs", contributor=args.contributor,
                              machine=cfg["machine"], environment_type=args.env)
        _out(f"Источник session_logs: {res}")
    _out(f"Инициализировано: состояние {state}, локально {local}")
    return 0


def cmd_activate(args) -> int:
    from .activation import _production, _verify_delivery, activate_metric, activate_source, load_activation_state
    state, _ = _dirs(args)
    targets = list(args.metric or [])
    if args.all_ready:
        st = load_activation_state(state).get("metrics", {})
        targets += [(r["metric_id"], r["metric_version"]) for r in st.values()
                    if r.get("developed_at") and not r.get("activated_at")]
    if not targets and not args.source:
        _out("Нечего активировать: укажите --metric, --source или --all-ready")
        return 2
    delivery = None
    if targets and args.post_merge and not args.dry_run and _production(state.resolve()):
        delivery = _verify_delivery(state.resolve(), args.commit)
    errors = 0
    for t in targets:
        mid, ver = t if isinstance(t, tuple) else (t, args.metric_version)
        if args.dry_run:
            _out(f"[dry-run] активировать метрику {mid} v{ver or 'текущая'}")
            continue
        try:
            _out(f"{mid}: {activate_metric(state, mid, metric_version=ver, activated_at=args.at, commit_sha=args.commit, post_merge=args.post_merge, _delivery=delivery)}")
        except ValueError as exc:
            errors += 1
            _out(f"{mid}: ошибка — {exc}")
    if args.source:
        if args.dry_run:
            _out(f"[dry-run] активировать источник {args.source}")
        else:
            try:
                _out(f"{args.source}: {activate_source(state, args.source, activated_at=args.at, commit_sha=args.commit)}")
            except ValueError as exc:
                errors += 1
                _out(f"{args.source}: ошибка — {exc}")
    return 1 if errors else 0


def cmd_collect(args) -> int:
    from .storage import AnalyticsStore
    from .security import redact_value
    paths = _paths(args)
    with AnalyticsStore(paths) as store:
        res = redact_value(_run_collect(args, paths, store))
    res["ok"] = not res["errors"]
    _out(("" if args.json else "Сбор завершён: ") + json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 3


def cmd_sync(args) -> int:
    from .storage import OutboxQueue
    state, local = _dirs(args)
    team = Path(args.team_store) if args.team_store else state
    queue = OutboxQueue(local)
    res: dict = {}
    if args.import_bundle:
        res["import"] = queue.import_bundle(args.import_bundle, team / "events")
    if args.export_bundle:
        res["export"] = dict(path=args.export_bundle, count=queue.export_bundle(args.export_bundle))
    if not (args.import_bundle or args.export_bundle):
        res["flush"] = queue.flush_to_team_store(team / "events")
    res["pending"] = len(queue.pending())
    _out(json.dumps(res, ensure_ascii=False, indent=2, default=str) if args.json
         else "Синхронизация: " + json.dumps(res, ensure_ascii=False, default=str))
    return 0


def _validate_manifest(path: Path) -> list[str]:
    from .collectors.manifest import validate_manifest
    return [f"{path.name}: {error}" for error in validate_manifest(_read_json(path, None))]


def cmd_validate(args) -> int:
    from .security import scan_for_secrets
    from .constants import MANDATORY_FIELDS_BY_EVENT
    from .registry import load_registry, validate_registry
    state, local = _dirs(args)
    errors: list[str] = []
    reg = state / "metric-registry.json"
    if reg.exists():
        try:
            validate_registry(load_registry(reg))
        except (ValueError, KeyError) as exc:
            errors.append(f"реестр метрик: {exc}")
    else:
        errors.append("реестр метрик не найден (выполните init)")
    if (state / "activation-state.json").exists() and not isinstance(
            _read_json(state / "activation-state.json", None), dict):
        errors.append("activation-state.json повреждён")
    events = state / "events"
    n_events = 0
    for f in sorted(events.rglob("*.jsonl")) if events.is_dir() else []:
        for i, line in enumerate((p.rstrip("\r") for p in f.read_text(encoding="utf-8").split("\n")), 1):
            if not line.strip():
                continue
            n_events += 1
            try:
                ev = json.loads(line)
            except ValueError:
                errors.append(f"{f.name}:{i}: невалидный JSON")
                continue
            if not isinstance(ev, dict) or not isinstance(ev.get("event_type"), str) or scan_for_secrets(ev):
                errors.append(f"{f.name}:{i}: некорректное или небезопасное событие")
                continue
            need = MANDATORY_FIELDS_BY_EVENT.get(ev.get("event_type"))
            if need is None:
                errors.append(f"{f.name}:{i}: неизвестный event_type {ev.get('event_type')!r}")
            else:
                ev_flat = {**(ev.get("payload") if isinstance(ev.get("payload"), dict) else {}), **ev}
                miss = [k for k in need if ev_flat.get(k) in (None, "", [])]
                if miss:
                    errors.append(f"{f.name}:{i}: нет полей {', '.join(miss)}")
    mdir = Path(args.manifests_dir) if args.manifests_dir else state / "manifests"
    for m in sorted(mdir.glob("*.json")) if mdir.is_dir() else []:
        errors += _validate_manifest(m)
    res = dict(ok=not errors, events=n_events, errors=errors[:200])
    _out(json.dumps(res, ensure_ascii=False, indent=2) if args.json
         else ("Валидация пройдена" if not errors else "Ошибки валидации:\n" + "\n".join("  " + e for e in errors[:50]))
         + f" (событий проверено: {n_events})")
    return 0 if not errors else 1


def cmd_status(args) -> int:
    state, local = _dirs(args)
    st = _read_json(state / "activation-state.json", {})
    metrics = st.get("metrics", {}) if isinstance(st, dict) else {}
    total = len(metrics)
    active = sum(1 for r in metrics.values() if isinstance(r, dict) and r.get("activated_at"))
    pending = _pending(local)
    mode = (st.get("status") if isinstance(st, dict) else None) or "не инициализировано"
    if args.json:
        _out(json.dumps(dict(metrics_total=total, metrics_active=active, pending_events=pending,
                             state=mode, state_dir=str(state), local_dir=str(local)), ensure_ascii=False, indent=2))
    elif args.oneline:
        _out(f"Аналитика: метрик активно {active}/{total}; в очереди событий {pending}; состояние: {mode}")
    else:
        _out(f"Состояние аналитики: {mode}\nМетрик активно: {active} из {total}\n"
             f"Событий в очереди синхронизации: {pending}\nКаталог состояния: {state}\nЛокальный каталог: {local}")
    return 0


def cmd_metrics(args) -> int:
    snap = _snapshot(args)
    rows = [m for m in snap.get("metrics", [])
            if (not args.category or m.get("category") == args.category)
            and (not args.status or m.get("collection_status") == args.status)]
    return _emit_rows("Реестр метрик", rows, ["metric_id", "metric_version", "category", "collection_status", "activated_at"], args,
                      {"collector_errors": snap.get("collector_errors", [])})


def cmd_view(args) -> int:
    snap = _snapshot(args)
    name = args.command
    section = {"incidents": "ci_incidents", "frictions": "skills_tools"}.get(name, name)
    data = snap[section]
    if name == "coverage":
        rows = data["contributors"]
    elif name == "frictions":
        rows = data.get("friction") or []
        cols = ["kind", "where", "count", "cost_min"]
    elif name == "incidents":
        rows = data.get("incidents") or []
        cols = ["signature", "category", "occurrences", "recovery_time_sec"]
    elif name in ("agents", "costs", "progress"):
        from .dashboard import _flat_records
        kind = "task" if name == "progress" else "agent_run"
        rows = [r for r in _flat_records(snap) if r.get("kind") == kind]
        cols = {"agents": ["run_id", "role", "model", "provider", "status", "active_time_sec"],
                "costs": ["run_id", "model", "tokens", "cost"],
                "progress": ["task_key", "status", "milestone", "ts"]}[name]
        if name == "costs":
            rows = [r for r in rows if r.get("tokens") is not None or r.get("cost") is not None]
    else:
        rows = [r for r in snap["records"] if r["kind"] == "quality_snapshot"]
        cols = ["repo", "sha", "ts"]
    if name == "coverage":
        cols = ["contributor", "source_id", "mandatory_fill_rate_pct", "last_sync_at"]
    elif not args.json and data.get("label"):
        _out(data["label"] + ". Ниже только доступные записи.")
    history = snap["activation"].get("historical", {})
    return _emit_rows(VIEW_TITLES[name], rows, cols, args, {name: data, "collector_errors": snap.get("collector_errors", []), "summary": snap["summary"], "historical": history,
                      **(data if name == "coverage" else {})})


def cmd_manifest(args) -> int:
    from tempfile import TemporaryDirectory
    from .collectors.manifest import export_build_manifest, load_manifests, save_manifest
    from .constants import DEV_REPO_ID, BASE_REPO_ID
    paths = _paths(args)
    mdir = Path(args.manifests_dir) if args.manifests_dir else paths.team_store_dir / "manifests"
    if args.action == "list":
        diagnostics = []
        manifests = load_manifests(mdir, diagnostics=diagnostics)
        for message in diagnostics:
            print(message, file=sys.stderr)
        for m in manifests:
            _out(f"{m['build_id']} · {m['game_version']} · {m['created_at']}")
        _out(f"Манифестов: {len(manifests)}")
        return 0
    if args.action == "validate":
        files = [Path(args.out)] if args.out else sorted(mdir.glob("*.json"))
        errs = [e for f in files for e in _validate_manifest(f)]
        _out("Манифесты валидны" if not errs else "\n".join(errs))
        return int(bool(errs))
    with TemporaryDirectory() as tmp:
        manifest = export_build_manifest(paths.dev_root, paths.base_root, build_id=args.build_id,
                                         game_version=args.game_version, out_dir=Path(tmp))
        if args.commits:
            commits = [part.strip() for part in args.commits.split(",")]
            if len(commits) != 2:
                raise ValueError("Нужны два SHA (development, base)")
            manifest["repo_commits"] = dict(zip((DEV_REPO_ID, BASE_REPO_ID), commits))
        out = Path(args.out) if args.out else mdir / (manifest["build_id"] + ".json")
        save_manifest(out, manifest)
    _out(f"Манифест записан: {out}")
    return 0


def cmd_report(args) -> int:
    from .reports import generate_report, write_report
    snap = _snapshot(args)
    value = {"milestone": args.milestone, "contributor": args.contributor, "model": args.model,
             "area": args.area, "session": args.session, "day": args.date_from, "week": args.date_from,
             "month": args.date_from}.get(args.scope)
    kw = dict(scope=args.scope, fmt=args.format, scope_value=value, date_from=args.date_from, date_to=args.date_to)
    if args.out == "-":
        _out(generate_report(snap, **kw))
        return 0
    _, local = _dirs(args)
    out = Path(args.out) if args.out else local / "reports" / f"report-{args.scope}.{args.format}"
    _out(f"Отчёт записан: {write_report(snap, out, **kw)}")
    return 0


def cmd_dashboard(args) -> int:
    from .dashboard import write_dashboard
    _, local = _dirs(args)
    out = Path(args.out) if args.out else local / "dashboard.html"
    _out(f"Дашборд записан: {write_dashboard(_snapshot(args), out)}")
    return 0


def cmd_export(args) -> int:
    _, local = _dirs(args)
    fmt = args.format
    if fmt == "bundle":
        from .storage import OutboxQueue
        out = Path(args.out or local / "bundle.json")
        OutboxQueue(local).export_bundle(out)
        _out(f"Пакет экспортирован: {out}")
        return 0
    from .security import validate_safe_export
    snap = _snapshot(args)
    validate_safe_export(snap)
    recs = snap.get("records", [])
    if fmt == "json":
        text = json.dumps(snap, ensure_ascii=False, indent=2)
    elif fmt == "jsonl":
        text = "\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + ("\n" if recs else "")
    else:
        import csv
        import io
        cols = sorted({k for r in recs for k in r})
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for r in recs:
            w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in r.items()})
        text = buf.getvalue()
    if not args.out or args.out == "-":
        _out(text)
    else:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8-sig" if fmt == "csv" else "utf-8", newline="\n")
        _out(f"Экспорт записан: {args.out}")
    return 0


def cmd_doctor(args) -> int:
    from .activation import load_activation_state, load_sources
    from .metrics.coverage_doctor import run_doctor
    from .registry import build_default_registry, load_registry
    from .storage import AnalyticsStore, OutboxQueue
    paths = _paths(args)
    state, local = _dirs(args)
    reg = state / "metric-registry.json"
    registry = load_registry(reg) if reg.exists() else build_default_registry()
    with AnalyticsStore(paths) as store:
        result = run_doctor(paths, store, OutboxQueue(paths), registry,
                            load_activation_state(state), load_sources(state))
    if args.benchmark:
        t = time.perf_counter()
        for _ in range(20):
            import io
            import contextlib
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_status(argparse.Namespace(state_dir=state, local_dir=local, oneline=True, json=False))
        ms = (time.perf_counter() - t) * 1000 / 20
        result["benchmark"] = dict(status_oneline_ms=round(ms, 3), iterations=20, ok=ms < 50)
        result["ok"] = result["ok"] and ms < 50
    if args.json:
        _out(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _out("Диагностика пройдена" if result["ok"] else "Обнаружены проблемы")
        for problem in result["remediation"]:
            _out(problem)
        if args.benchmark:
            _out(f"status --oneline: {ms:.3f} мс")
    return 0 if result["ok"] else 1


# ------------------------------------------------------------------ parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dev_analytics", description="Аналитика разработки 180 DAYS")
    sub = p.add_subparsers(dest="command", metavar="КОМАНДА")

    from .build_analytics import register_commands
    register_commands(sub)

    def base(name, help_, handler, *, flt=False):
        sp = sub.add_parser(name, help=help_, description=help_)
        sp.set_defaults(func=handler)
        sp.add_argument("--state-dir", help="каталог командного состояния (по умолчанию logs/analytics)")
        sp.add_argument("--local-dir", help="локальный приватный каталог")
        if flt:
            sp.add_argument("--json", action="store_true", help="вывод в JSON")
            sp.add_argument("--markdown", action="store_true", help="вывод в Markdown")
            sp.add_argument("--tz", default="Europe/Kyiv")
            sp.add_argument("--repo"); sp.add_argument("--milestone"); sp.add_argument("--contributor")
            sp.add_argument("--model")
            sp.add_argument("--from", dest="date_from", metavar="ДАТА"); sp.add_argument("--to", dest="date_to", metavar="ДАТА")
        if flt or name == "collect":
            for flag in ("offline", "no-github", "no-git", "no-reports", "no-t3", "no-quality"):
                sp.add_argument("--" + flag, action="store_true")
            sp.add_argument("--since")
            sp.add_argument("--extra-reports-dir", type=Path, action="append")
            if flt:
                sp.add_argument("--collect", action="store_true")
        return sp

    s = base("init", "инициализировать локальную аналитику", cmd_init)
    s.add_argument("--contributor", required=True); s.add_argument("--machine", required=True)
    s.add_argument("--env", default="production"); s.add_argument("--enroll", action="store_true")

    s = base("activate", "активировать метрики и источники", cmd_activate)
    s.add_argument("--metric", action="append"); s.add_argument("--metric-version", type=int)
    s.add_argument("--source"); s.add_argument("--commit"); s.add_argument("--all-ready", action="store_true")
    s.add_argument("--post-merge", action="store_true"); s.add_argument("--dry-run", action="store_true")
    s.add_argument("--at", help="момент активации (ISO UTC)")

    s = base("collect", "собрать данные из источников", cmd_collect)
    s.add_argument("--json", action="store_true")

    s = base("sync", "синхронизировать очередь с командным хранилищем", cmd_sync)
    s.add_argument("--force", action="store_true"); s.add_argument("--team-store")
    s.add_argument("--export-bundle"); s.add_argument("--import-bundle"); s.add_argument("--json", action="store_true")

    s = base("validate", "проверить реестр, события и манифесты", cmd_validate)
    s.add_argument("--manifests-dir"); s.add_argument("--json", action="store_true")

    s = base("status", "краткий статус", cmd_status)
    s.add_argument("--oneline", action="store_true"); s.add_argument("--json", action="store_true")

    s = base("metrics", "реестр метрик", cmd_metrics, flt=True)
    s.add_argument("--category"); s.add_argument("--status")

    for name, h in (("agents", "агенты и модели"), ("costs", "токены и стоимость"), ("progress", "прогресс"),
                    ("quality", "качество и CI"), ("incidents", "инциденты"), ("frictions", "проблемы процессов"),
                    ("coverage", "покрытие данных")):
        base(name, h, cmd_view, flt=True)

    s = base("manifest", "манифесты сборок", cmd_manifest)
    s.add_argument("action", choices=("export", "validate", "list"))
    s.add_argument("--manifests-dir"); s.add_argument("--build-id"); s.add_argument("--game-version")
    s.add_argument("--commits", help="SHA через запятую"); s.add_argument("--out")

    s = base("report", "сформировать отчёт", cmd_report, flt=True)
    s.add_argument("--scope", default="all", choices=("session", "day", "week", "month", "range", "milestone", "contributor", "model", "area", "all"))
    s.add_argument("--format", default="html", choices=("html", "md", "json", "csv"))
    s.add_argument("--out", help="файл вывода или - для stdout"); s.add_argument("--area"); s.add_argument("--session")

    s = base("dashboard", "сформировать HTML-дашборд", cmd_dashboard, flt=True)
    s.add_argument("--out")

    s = base("export", "экспорт данных", cmd_export, flt=True)
    s.add_argument("--format", default="json", choices=("json", "jsonl", "csv", "bundle")); s.add_argument("--out")

    s = base("doctor", "диагностика окружения", cmd_doctor)
    s.add_argument("--json", action="store_true"); s.add_argument("--benchmark", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"Ошибка: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
