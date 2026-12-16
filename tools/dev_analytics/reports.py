from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import csv
import io
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from .security import escape_html, redact_value, validate_safe_export

SCOPES = ("session", "day", "week", "month", "range", "milestone", "contributor", "model", "area", "all")
FORMATS = ("html", "md", "json", "csv")
SECTION_TITLES = (
    "Краткая сводка", "Основные показатели", "Динамика", "Изменения относительно сопоставимого периода",
    "Графики", "Подтверждённые проблемы (Факты)", "Потенциальные проблемы (Гипотезы)",
    "Повторяющиеся ошибки и инциденты", "Узкие места", "Рекомендации", "Приоритеты",
    "Источники информации", "Ограничения анализа", "Полнота данных", "Даты начала измерений",
)
TAGS = {"fact": "[ФАКТ]", "hypothesis": "[ГИПОТЕЗА]", "forecast": "[ПРОГНОЗ]"}
NO_COMPARABLE = "Нет сопоставимого периода"
_OK = {"success", "passed", "completed", "ok"}


def _day(value) -> str:
    return str(value or "")[:10]


def _ts(r: dict) -> str:
    return str(r.get("ts") or r.get("created_at") or r.get("started_at") or r.get("occurred_at")
               or r.get("closed_at") or "")


def _records(snap: dict) -> list[dict]:
    from .dashboard import _flat_records
    recs = _flat_records(snap or {})
    return [r for r in recs if isinstance(r, dict)] if isinstance(recs, list) else []


def _week(d: str) -> str:
    try:
        y, w, _ = date.fromisoformat(d[:10]).isocalendar()
        return f"{y}-W{w:02d}"
    except ValueError:
        return ""


def _select(records: list[dict], scope: str, value: str | None, d_from: str | None, d_to: str | None):
    """Возвращает (записи, подпись периода/объекта)."""
    if scope not in SCOPES:
        raise ValueError(f"Неизвестная область отчёта: {scope}")
    days = sorted({_day(_ts(r)) for r in records if _day(_ts(r))})
    last = days[-1] if days else ""
    if scope == "all":
        return records, "Весь период"
    if scope == "session":
        if not value:
            sess = [r.get("session_id") for r in records if r.get("session_id")]
            value = sess[-1] if sess else ""
        return [r for r in records if r.get("session_id") == value], f"Сессия {value or '—'}"
    if scope == "day":
        value = value or last
        return [r for r in records if _day(_ts(r)) == value], f"День {value or '—'}"
    if scope == "week":
        value = _week(value) if value and len(value) == 10 else value or _week(last)
        return [r for r in records if _week(_day(_ts(r))) == value], f"Неделя {value or '—'}"
    if scope == "month":
        value = (value or last)[:7]
        return [r for r in records if _day(_ts(r))[:7] == value], f"Месяц {value or '—'}"
    if scope == "range":
        lo, hi = d_from or "", d_to or "9999-12-31"
        return ([r for r in records if _day(_ts(r)) and lo <= _day(_ts(r)) <= hi],
                f"Период {d_from or '…'} — {d_to or '…'}")
    field = {"milestone": "milestone", "contributor": "contributor", "model": "model", "area": "module"}[scope]
    return [r for r in records if value and (str(r.get(field)) == str(value) or (field == "module" and value in r.get("modules", [])))], f"{scope}: {value or '—'}"


def _pct(a: int, b: int):
    return round(100 * a / b, 1) if b else None


def _kpis(records: list[dict], snapshot: dict | None = None) -> list[dict]:
    kinds = Counter(r.get("kind") for r in records)
    tasks = [r for r in records if r.get("kind") == "task"]
    created = [r for r in tasks if r.get("created_at") or not r.get("event_type")]
    closed = [r for r in tasks if r.get("closed_at")]
    runs = [r for r in records if r.get("kind") == "agent_run"]
    ci = [r for r in records if r.get("kind") == "ci_run"]
    ci_ok = sum(1 for r in ci if r.get("status") in _OK)
    tokens = [float(r["tokens"]) for r in runs if r.get("tokens") is not None]
    cost = [float(r["cost"]) for r in runs if r.get("cost") is not None]
    inc = kinds.get("incident", 0)
    kpis = [
        dict(id="tasks_created", label="Задач создано", value=len(created) if created else None, unit="шт", n=len(created)),
        dict(id="tasks_closed", label="Задач закрыто", value=len(closed) if closed or created else None, unit="шт", n=len(tasks)),
        dict(id="agent_runs", label="Запусков агентов", value=len(runs) or None, unit="шт", n=len(runs)),
        dict(id="tokens", label="Токенов", value=round(sum(tokens)) if tokens else None, unit="ток.", n=len(tokens)),
        dict(id="cost", label="Стоимость", value=round(sum(cost), 4) if cost else None, unit="USD", n=len(cost)),
        dict(id="prs", label="Pull Requests", value=kinds.get("pr"), unit="шт", n=kinds.get("pr", 0)),
        dict(id="ci_success", label="Успешность CI", value=_pct(ci_ok, len(ci)), unit="%", n=len(ci)),
        dict(id="incidents", label="Инцидентов", value=inc or None, unit="шт", n=inc),
    ]
    snapshot = snapshot or {}
    sections = {
        "tasks": (snapshot.get("progress", {}).get("tasks", {}), {"tasks_created", "tasks_closed"}),
        "agents": (snapshot.get("agents", {}), {"agent_runs"}),
        "costs": (snapshot.get("costs", {}), {"tokens", "cost"}),
        "pr": (snapshot.get("git_pr", {}).get("pr", {}), {"prs"}),
        "ci": (snapshot.get("ci_incidents", {}), {"ci_success", "incidents"}),
    }
    for section, ids in sections.values():
        if section.get("status") == "awaiting_activation":
            for item in kpis:
                if item["id"] in ids:
                    item.update(value=None, n=0)
    return kpis


def _daily(records: list[dict]) -> list[dict]:
    by: dict[str, dict] = defaultdict(lambda: dict(events=0, runs=0, created=0, closed=0, tokens=None, cost=None, ci_total=0, ci_ok=0))
    for r in records:
        by[_day(_ts(r))]["events"] += 1
        k = r.get("kind")
        if k == "task":
            if r.get("created_at"):
                by[_day(r["created_at"])]["created"] += 1
            if r.get("closed_at"):
                by[_day(r["closed_at"])]["closed"] += 1
        elif k == "agent_run":
            d = by[_day(r.get("started_at") or _ts(r))]
            d["runs"] += 1
            for field in ("tokens", "cost"):
                if r.get(field) is not None:
                    d[field] = (d[field] or 0) + float(r[field])
        elif k == "ci_run":
            d = by[_day(_ts(r))]
            d["ci_total"] += 1
            d["ci_ok"] += r.get("status") in _OK
    return [dict(day=d, **v) for d, v in sorted(by.items()) if d]


def _items(snap: dict, key: str, kind: str) -> list[dict]:
    out = []
    for x in (snap.get(key) or []):
        text = x if isinstance(x, str) else (x.get("text") or x.get("title") or json.dumps(x, ensure_ascii=False))
        out.append(dict(tag=TAGS[kind], text=str(text), source=(x.get("source") if isinstance(x, dict) else None),
                        priority=(x.get("priority") if isinstance(x, dict) else None)))
    return out


def _build(snapshot: dict, scope: str, period_label, comparable, value, d_from, d_to) -> dict:
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    records = _records(snapshot)
    recs, label = _select(records, scope, value, d_from, d_to)
    whole = scope == "all" or (bool(records) and len(recs) == len(records))
    if comparable is None and recs and _ts(recs[0]) and scope in ("day", "week", "month", "range"):
        stamp = date.fromisoformat(_day(_ts(recs[0])))
        lo = hi = stamp
        if scope == "week":
            lo = stamp - timedelta(days=stamp.weekday())
            hi = lo + timedelta(days=6)
        elif scope == "month":
            lo = stamp.replace(day=1)
        elif scope == "range":
            lo = date.fromisoformat(d_from) if d_from else stamp
            hi = date.fromisoformat(d_to) if d_to else date.fromisoformat(_day(_ts(recs[-1])))
        end = lo - timedelta(days=1)
        start = end.replace(day=1) if scope == "month" else end - (hi - lo)
        previous, _ = _select(records, "range", None, start.isoformat(), end.isoformat())
        if previous:
            comparable = dict(records=previous)
    label = period_label or label
    kp = _kpis(recs, snapshot)
    cov = snapshot.get("coverage") or {}
    meta = snapshot.get("meta") or {}
    daily = _daily(recs)
    facts = _items(snapshot, "facts", "fact")
    ci = [r for r in recs if r.get("kind") == "ci_run"]
    fails = [r for r in ci if r.get("status") in ("failure", "failed", "error", "timed_out")]
    if cov.get("report_complete") is False:
        facts.append(dict(tag=TAGS["fact"], text=f"Пробелы покрытия проекта: {len(cov.get('gaps', []))}",
                          source="coverage", priority=None))
    if fails:
        facts.append(dict(tag=TAGS["fact"], text=f"Неуспешных CI-запусков: {len(fails)} из {len(ci)}",
                          source="ci_run", priority=None))
    inc = [r for r in recs if r.get("kind") == "incident"]
    if inc:
        facts.append(dict(tag=TAGS["fact"], text=f"Зафиксировано инцидентов: {len(inc)}", source="incident", priority=None))
    hyp = _items(snapshot, "hypotheses", "hypothesis")
    hyp += _items(snapshot, "forecasts", "forecast")
    if whole:
        risks = snapshot.get("risks_and_forecasts") or {}
        for risk in risks.get("risks") or snapshot.get("anomalies", {}).get("alerts", []):
            hyp.append(dict(tag=TAGS["hypothesis"], text=json.dumps(risk, ensure_ascii=False),
                            source="anomalies", priority=None))
        for mid, prediction in (risks.get("forecasts") or {}).items():
            if prediction is not None:
                hyp.append(dict(tag=TAGS["forecast"], text=f"{mid} · {json.dumps(prediction, ensure_ascii=False)}",
                                source="progress", priority=None))
    for r in recs:
        if r.get("kind") == "forecast":
            hyp.append(dict(tag=TAGS["forecast"], text=str(r.get("text") or r.get("id") or "прогноз"),
                            source="forecast", priority=None))

    sig = Counter(str(r.get("signature") or r.get("cause") or "") for r in inc)
    recurring = [dict(signature=s, count=c) for s, c in sig.most_common() if s and c >= 2]

    if whole and snapshot.get("ci_incidents", {}).get("incidents"):
        recurring = [dict(signature=i["signature"], count=i["occurrences"])
                     for i in snapshot["ci_incidents"]["incidents"] if i.get("occurrences", 0) >= 2]

    waits: dict[str, list[float]] = defaultdict(list)
    for r in recs:
        for stage, hours in r.get("waits", {}).items():
            waits[stage].append(hours)
        if r.get("kind") == "stage_wait" and r.get("wait_h") is not None:
            waits[str(r.get("stage") or "—")].append(float(r["wait_h"]))
    bottlenecks = [dict(stage=s, avg_wait_h=round(sum(v) / len(v), 2), n=len(v))
                   for s, v in sorted(waits.items(), key=lambda kv: -sum(kv[1]) / len(kv[1]))]
    for b in _items(snapshot, "bottlenecks", "fact"):
        bottlenecks.append(dict(stage=b["text"], avg_wait_h=None, n=None))

    recs_list = _items(snapshot, "recommendations", "hypothesis")
    if not recs_list:
        if cov.get("report_complete") is False:
            recs_list.append(dict(tag=TAGS["hypothesis"], text="Проверить источники и очередь синхронизации через doctor.",
                                  source="coverage", priority="high"))
        if fails:
            recs_list.append(dict(tag=TAGS["hypothesis"], text="Разобрать причины падений CI и закрыть повторяющиеся.", source=None, priority="high"))
        if bottlenecks and bottlenecks[0]["avg_wait_h"]:
            recs_list.append(dict(tag=TAGS["hypothesis"], text=f"Сократить ожидание на этапе «{bottlenecks[0]['stage']}».", source=None, priority="medium"))
    order = {"high": 0, "medium": 1, "low": 2, None: 3}
    priorities = sorted(recs_list, key=lambda x: order.get(x.get("priority"), 3))

    if comparable and isinstance(comparable, dict):
        ckp = {k["id"]: k for k in _kpis(_records(comparable), comparable)}
        comp = []
        for k in kp:
            old = ckp[k["id"]]["value"]
            new = k["value"]
            delta = (new - old) if isinstance(new, (int, float)) and isinstance(old, (int, float)) else None
            comp.append(dict(id=k["id"], label=k["label"], current=new, previous=old,
                             delta=None if delta is None else round(delta, 2), n_current=k["n"], n_previous=ckp[k["id"]]["n"]))
    else:
        comp = None

    sources = snapshot.get("sources") or sorted({str(r.get("source") or r.get("kind")) for r in recs if r.get("kind")})
    limits = [str(x) for x in (snapshot.get("limitations") or [])] + [
        "Метрики считаются только с даты активации; более ранние данные исключены.",
        "Связи типа inferred/missing не являются подтверждёнными.",
        "Гипотезы и прогнозы не являются фактами.",
    ]
    complete = cov.get("report_complete", True)
    gaps = [g if isinstance(g, str) else json.dumps(g, ensure_ascii=False) for g in (cov.get("gaps") or [])]
    completeness = dict(report_complete=bool(complete), pending_events=cov.get("pending_events", 0),
                        gaps=gaps, telemetry=cov.get("telemetry") or {},
                        notice=None if complete else "Отчёт неполный: есть ожидающие синхронизации события или пробелы покрытия")
    starts = dict(cov.get("metric_starts") or {})
    if snapshot.get("activation"):
        limits.append("Покрытие относится ко всему проекту. Исторические записи сессий учитываются отдельно от активных метрик.")
        limits.append("Суммы токенов и стоимости учитывают только запуски с данными, включая оценки. Пропуски обозначены прочерком.")
        kp.append(dict(id="task_records", label="Записи задач", value=sum(r.get("kind") == "task" for r in recs) or None,
                       unit="шт", n=len(recs)))
        if whole:
            from .dashboard import _normalize_snapshot_for_ui
            for item in _normalize_snapshot_for_ui(snapshot, records=records)["kpis"]:
                if item.get("id"):
                    kp.append(dict(item, label=item["label"] + " · " + item["id"]))
    by_status = Counter(r.get("status") for r in recs if r.get("kind") == "task")
    summary = (f"{label}: записей {len(recs)}; задач создано {_fmt(kp[0]['value'])}, закрыто {_fmt(kp[1]['value'])}; "
               f"запусков агентов {_fmt(kp[2]['value'])}; стоимость {_fmt(kp[4]['value'])} USD; инцидентов {_fmt(kp[7]['value'])}."
               + (f" Статусы задач: {dict(by_status)}." if by_status else ""))
    return dict(
        title=f"Отчёт 180 DAYS — {label}", scope=scope, label=label,
        generated_at=meta.get("generated_at"), methodology_version=meta.get("methodology_version"),
        n_records=len(recs), summary=summary, kpis=kp, dynamics=daily, comparison=comp,
        charts=_chart_sets(dict(dynamics=daily)), facts=facts, hypotheses=hyp, recurring=recurring, bottlenecks=bottlenecks,
        recommendations=recs_list, priorities=priorities, sources=[str(s) for s in sources],
        limitations=limits, completeness=completeness, metric_starts=starts,
    )


# ---------------------------------------------------------------- charts
def _svg_bars(rows: list[tuple[str, float]], unit: str, color="#2f6fed") -> str:
    if len(rows) < 1:
        return f'<p>Недостаточно данных для построения графика (n={len(rows)})</p>'
    mx = max(v for _, v in rows) or 1
    w, bh = 560, 18
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w + 140} {len(rows) * bh + 8}" width="100%" role="img">']
    for i, (lab, v) in enumerate(rows):
        y = i * bh + 4
        bw = max(1, w * v / mx)
        out.append(f'<text x="0" y="{y + 12}" font-size="10">{escape_html(lab[:18])}</text>'
                   f'<rect x="90" y="{y}" width="{bw:.1f}" height="{bh - 4}" fill="{color}"><title>{escape_html(lab)}: {v:g} {escape_html(unit)}</title></rect>'
                   f'<text x="{95 + bw:.1f}" y="{y + 12}" font-size="10">{v:g}</text>')
    out.append("</svg>")
    return "".join(out)


def _chart_sets(rep: dict) -> list[tuple[str, list[tuple[str, float]], str]]:
    d = rep["dynamics"]
    return [
        ("События по дням", [(x["day"], x["events"]) for x in d], "событий"),
        ("Запуски агентов по дням", [(x["day"], x["runs"]) for x in d if x["runs"]], "запусков"),
        ("Создано задач по дням", [(x["day"], x["created"]) for x in d if x["created"] is not None and x["created"]], "задач"),
        ("Закрыто задач по дням", [(x["day"], x["closed"]) for x in d if x["closed"] is not None and x["closed"]], "задач"),
        ("Токены по дням", [(x["day"], x["tokens"]) for x in d if x["tokens"] is not None], "токенов"),
        ("Успешность CI по дням, %", [(x["day"], round(100 * x["ci_ok"] / x["ci_total"], 1)) for x in d if x["ci_total"]], "%"),
    ]


# ---------------------------------------------------------------- renderers
def _fmt(v) -> str:
    return "—" if v is None else str(v)


def _render_json(rep: dict) -> str:
    return json.dumps(rep, ensure_ascii=False, indent=2)


def _render_csv(rep: dict) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")

    def write_row(row):
        writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                         else v for v in row])

    write_row(["section", "key", "value", "extra"])
    write_row(["meta", "title", rep["title"], rep["label"]])
    write_row([SECTION_TITLES[0], "summary", rep["summary"], ""])
    for k in rep["kpis"]:
        write_row([SECTION_TITLES[1], k["label"], _fmt(k["value"]), f"{k['unit']}; n={k['n']}"])
    for d in rep["dynamics"]:
        write_row([SECTION_TITLES[2], d["day"], f"created={d['created']};closed={d['closed']}",
                    f"tokens={_fmt(d['tokens'])};cost={_fmt(d['cost'])}"])
    for c in rep["comparison"] or [dict(label=NO_COMPARABLE, current="", previous="", delta="")]:
        write_row([SECTION_TITLES[3], c["label"], _fmt(c.get("current")), f"prev={_fmt(c.get('previous'))};delta={_fmt(c.get('delta'))}"])
    for title, rows, unit in _chart_sets(rep):
        for lab, v in rows:
            write_row([SECTION_TITLES[4], title, f"{lab}={v:g}", unit])
    for k, sec in (("facts", 5), ("hypotheses", 6)):
        for x in rep[k]:
            write_row([SECTION_TITLES[sec], x["tag"], x["text"], _fmt(x["source"])])
    for x in rep["recurring"]:
        write_row([SECTION_TITLES[7], x["signature"], x["count"], ""])
    for x in rep["bottlenecks"]:
        write_row([SECTION_TITLES[8], x["stage"], _fmt(x["avg_wait_h"]), f"n={_fmt(x['n'])}"])
    for x in rep["recommendations"]:
        write_row([SECTION_TITLES[9], x["tag"], x["text"], _fmt(x["priority"])])
    for x in rep["priorities"]:
        write_row([SECTION_TITLES[10], _fmt(x["priority"]), x["text"], ""])
    for s in rep["sources"]:
        write_row([SECTION_TITLES[11], "source", s, ""])
    for s in rep["limitations"]:
        write_row([SECTION_TITLES[12], "limitation", s, ""])
    c = rep["completeness"]
    write_row([SECTION_TITLES[13], "report_complete", c["report_complete"], _fmt(c["notice"])])
    write_row([SECTION_TITLES[13], "pending_events", c["pending_events"], ""])
    for g in c["gaps"]:
        write_row([SECTION_TITLES[13], "gap", g, ""])
    for k, v in c["telemetry"].items():
        write_row([SECTION_TITLES[13], f"telemetry:{k}", v, "%"])
    for k, v in rep["metric_starts"].items():
        write_row([SECTION_TITLES[14], k, v, ""])
    populated = {row[0] for row in csv.reader(io.StringIO(buf.getvalue())) if row}
    for name in SECTION_TITLES:
        if name not in populated:
            write_row([name, "n", 0, "Недостаточно данных"])
    safe = redact_value(buf.getvalue())
    return safe if isinstance(safe, str) else buf.getvalue()


def _md_cell(v) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ")


def _render_md(rep: dict) -> str:
    L = [f"# {rep['title']}", ""]
    c = rep["completeness"]
    if c["notice"]:
        L += [f"> ⚠ {c['notice']}", ""]
    L += [f"*Методика: {_fmt(rep['methodology_version'])} · сформировано: {_fmt(rep['generated_at'])} · записей: {rep['n_records']}*", ""]
    secs = list(SECTION_TITLES)

    def h(i):
        L.extend([f"## {i + 1}. {secs[i]}", ""])

    h(0); L += [rep["summary"], ""]
    h(1); L += ["| Показатель | Значение | Ед. | n |", "|---|---|---|---|"]
    L += [f"| {_md_cell(k['label'])} | {_fmt(k['value'])} | {k['unit']} | {k['n']} |" for k in rep["kpis"]] + [""]
    h(2)
    if rep["dynamics"]:
        L += ["| Дата | Создано | Закрыто | Токены | Стоимость USD | CI ok/всего |", "|---|---|---|---|---|---|"]
        L += [f"| {d['day']} | {d['created']} | {d['closed']} | {_fmt(d['tokens'])} | {_fmt(d['cost'])} | {d['ci_ok']}/{d['ci_total']} |" for d in rep["dynamics"]] + [""]
    else:
        L += ["Недостаточно данных (n=0).", ""]
    h(3)
    if rep["comparison"]:
        L += ["| Показатель | Сейчас | Раньше | Δ |", "|---|---|---|---|"]
        L += [f"| {_md_cell(x['label'])} | {_fmt(x['current'])} | {_fmt(x['previous'])} | {_fmt(x['delta'])} |" for x in rep["comparison"]] + [""]
    else:
        L += [NO_COMPARABLE, ""]
    h(4)
    for title, rows, unit in _chart_sets(rep):
        L += [f"**{title}** (n={len(rows)})", ""]
        if len(rows) < 1:
            L += [f"Недостаточно данных для построения графика (n={len(rows)})", ""]
            continue
        mx = max(v for _, v in rows) or 1
        L += ["```"] + [f"{lab} | {'█' * max(1, int(30 * v / mx)) if v else ''} {v:g} {unit}" for lab, v in rows] + ["```", ""]
    for i, key, empty in ((5, "facts", "Нет подтверждённых проблем."), (6, "hypotheses", "Нет гипотез."),):
        h(i)
        L += [f"- {x['tag']} {x['text']}" for x in rep[key]] or [empty]
        L.append("")
    h(7)
    L += [f"- [ФАКТ] {x['signature']} — повторов: {x['count']}" for x in rep["recurring"]] or ["Повторяющихся ошибок нет."]
    L.append(""); h(8)
    L += [f"- {x['stage']}" + (f": среднее ожидание {x['avg_wait_h']} ч (n={x['n']})" if x["avg_wait_h"] is not None else "") for x in rep["bottlenecks"]] or ["Узких мест не выявлено (или недостаточно данных)."]
    L.append(""); h(9)
    L += [f"- {x['tag']} {x['text']}" for x in rep["recommendations"]] or ["Нет рекомендаций."]
    L.append(""); h(10)
    L += [f"{i}. ({_fmt(x['priority'])}) {x['text']}" for i, x in enumerate(rep["priorities"], 1)] or ["Приоритеты не определены."]
    L.append(""); h(11)
    L += [f"- {s}" for s in rep["sources"]] or ["Источники не указаны."]
    L.append(""); h(12)
    L += [f"- {s}" for s in rep["limitations"]]
    L.append(""); h(13)
    L += [f"- Отчёт полный: {'да' if c['report_complete'] else 'нет'}", f"- Ожидающих событий: {c['pending_events']}"]
    L += [f"- Пробел: {g}" for g in c["gaps"]] + [f"- Телеметрия {k}: {v}%" for k, v in c["telemetry"].items()]
    L.append(""); h(14)
    L += [f"- {k}: {v}" for k, v in rep["metric_starts"].items()] or ["Даты начала не заданы."]
    L.append("")
    return ("\n".join(L) + "\n").replace("<", "&lt;")


_PRINT_CSS = """body{font:14px/1.45 system-ui,Segoe UI,Arial,sans-serif;max-width:960px;margin:0 auto;padding:16px;color:#1d2330}
h1{font-size:22px}h2{font-size:16px;border-bottom:1px solid #ccd;padding-bottom:2px;margin-top:20px}
table{border-collapse:collapse;width:100%;font-size:12px}th,td{border:1px solid #ccd;padding:3px 6px;text-align:left}
.warn{background:#ffe9b0;border:1px solid #d98a00;padding:8px;font-weight:600}.tag{font-weight:600;color:#2f6fed}
@media print{body{max-width:none;padding:0}h2{break-after:avoid;page-break-after:avoid}section,table,svg{break-inside:avoid;page-break-inside:avoid}
section.chart-sec{page-break-before:auto}.noprint{display:none}a{color:inherit;text-decoration:none}}"""


def _render_html(rep: dict) -> str:
    e = escape_html
    c = rep["completeness"]
    P = [f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>{e(rep["title"])}</title><style>{_PRINT_CSS}</style></head><body>',
         f'<h1>{e(rep["title"])}</h1>']
    if c["notice"]:
        P.append(f'<div class="warn">{e(c["notice"])}</div>')
    P.append(f'<p>Методика: {e(_fmt(rep["methodology_version"]))} · сформировано: {e(_fmt(rep["generated_at"]))} · записей: {rep["n_records"]}</p>')

    def sec(i, body, cls=""):
        P.append(f'<section class="{cls}"><h2>{i + 1}. {e(SECTION_TITLES[i])}</h2>{body}</section>')

    def ul(items):
        return "<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>" if items else "<p>Нет данных.</p>"

    def tbl(head, rows):
        return ("<table><thead><tr>" + "".join(f"<th>{e(x)}</th>" for x in head) + "</tr></thead><tbody>"
                + "".join("<tr>" + "".join(f"<td>{e(_fmt(x))}</td>" for x in r) + "</tr>" for r in rows) + "</tbody></table>")

    def tagged(items):
        return ul([f'<span class="tag">{e(x["tag"])}</span> {e(x["text"])}' for x in items])

    sec(0, f"<p>{e(rep['summary'])}</p>")
    sec(1, tbl(["Показатель", "Значение", "Ед.", "n"], [(k["label"], k["value"], k["unit"], k["n"]) for k in rep["kpis"]]))
    sec(2, tbl(["Дата", "Создано", "Закрыто", "Токены", "Стоимость USD", "CI ok/всего"],
               [(d["day"], d["created"], d["closed"], f"{_fmt(d['tokens'])}", f"{_fmt(d['cost'])}", f"{d['ci_ok']}/{d['ci_total']}") for d in rep["dynamics"]])
        if rep["dynamics"] else "<p>Недостаточно данных (n=0).</p>")
    sec(3, tbl(["Показатель", "Сейчас", "Раньше", "Δ"], [(x["label"], x["current"], x["previous"], x["delta"]) for x in rep["comparison"]])
        if rep["comparison"] else f"<p>{e(NO_COMPARABLE)}</p>")
    sec(4, "".join(f"<h3>{e(t)} (n={len(r)})</h3>{_svg_bars(r, u)}" for t, r, u in _chart_sets(rep)), "chart-sec")
    sec(5, tagged(rep["facts"]))
    sec(6, tagged(rep["hypotheses"]))
    sec(7, ul([f'<span class="tag">[ФАКТ]</span> {e(x["signature"])} — повторов: {x["count"]}' for x in rep["recurring"]]))
    sec(8, ul([e(x["stage"]) + (f": {x['avg_wait_h']} ч (n={x['n']})" if x["avg_wait_h"] is not None else "") for x in rep["bottlenecks"]]))
    sec(9, tagged(rep["recommendations"]))
    sec(10, "<ol>" + "".join(f"<li>({e(_fmt(x['priority']))}) {e(x['text'])}</li>" for x in rep["priorities"]) + "</ol>" if rep["priorities"] else "<p>Приоритеты не определены.</p>")
    sec(11, ul([e(s) for s in rep["sources"]]))
    sec(12, ul([e(s) for s in rep["limitations"]]))
    sec(13, ul([f"Отчёт полный: {'да' if c['report_complete'] else 'нет'}", f"Ожидающих событий: {e(_fmt(c['pending_events']))}"]
               + [f"Пробел: {e(g)}" for g in c["gaps"]] + [f"Телеметрия {e(k)}: {e(_fmt(v))}%" for k, v in c["telemetry"].items()]))
    sec(14, ul([f"{e(k)}: {e(_fmt(v))}" for k, v in rep["metric_starts"].items()]))
    P.append("</body></html>\n")
    return "".join(P)


def generate_report(snapshot: dict, *, scope: str = "all", fmt: str = "html",
                    period_label: str | None = None, comparable_snapshot: dict | None = None,
                    scope_value: str | None = None, date_from: str | None = None,
                    date_to: str | None = None) -> str:
    if fmt not in FORMATS:
        raise ValueError(f"Неизвестный формат отчёта: {fmt}")
    rep = _build(snapshot, scope, period_label, comparable_snapshot, scope_value, date_from, date_to)
    rep = redact_value(rep)
    validate_safe_export(rep)
    return {"html": _render_html, "md": _render_md, "json": _render_json, "csv": _render_csv}[fmt](rep)


def write_report(snapshot: dict, out_path: Path, *, scope: str = "all", fmt: str = "html",
                 period_label: str | None = None, comparable_snapshot: dict | None = None,
                 scope_value: str | None = None, date_from: str | None = None,
                 date_to: str | None = None) -> Path:
    text = generate_report(snapshot, scope=scope, fmt=fmt, period_label=period_label,
                           comparable_snapshot=comparable_snapshot, scope_value=scope_value,
                           date_from=date_from, date_to=date_to)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8-sig" if fmt == "csv" else "utf-8", newline="\n")
    return out_path
