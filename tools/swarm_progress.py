#!/usr/bin/env python3
"""Прогресс эпиков «Маяка»: честный % по весам вех, остаток задач и долги по отчётам.

  python3 tools/swarm_progress.py [--epics-file F] [--issues-json F] [--milestone M#]
                                  [--format table|json|markdown] [--check-reports]

Источник issues: `--issues-json` (массив issues GitHub, `{"issues": [...]}` или снимок
`swarm_queue snapshot`) или живая очередь `queue_repo` через клиент `swarm_lib.GitHub` (gh/GCM).
Issue относится к эпику по `swarm:task.epic`, по префиксу `[M#-E#…]` в заголовке или по
`existing_open_issues` эпика; к вехе — по `swarm:task.deliverable`.

Правила (см. `.agents/skills/epic-close-report/SKILL.md`):
  %       — `done`: 100; иначе сумма весов вех: веха `done: true` даёт вес целиком, веха с задачами —
            `закрыто_k / всего_k × вес_k`; не меньше `baseline_pct`.
  остаток — `done`: 0; `sealed`: открытые; `slicing`: max(открытые, budget_tasks − закрытые);
            `locked`: budget_tasks.
  needs_report — эпик `sealed`, у него нет открытых задач (или все вехи выполнены), а отчёта
            `report_path` нет или статус ещё не `done`. `--check-reports` даёт код 1, если такие есть
            или у `done`-эпика нет файла отчёта.
Коды: 0 — успех, 1 — ошибки данных или долги по отчётам при `--check-reports`, 2 — сеть/GitHub.
Только stdlib, Python 3.10+.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import re
from pathlib import Path
from typing import Any

import swarm_epics as epics_mod
import swarm_lib as lib

EXIT_OK, EXIT_INVALID, EXIT_NETWORK = 0, 1, 2
TITLE_RE = re.compile(r"^\[([A-Za-z0-9]+-E\d+)(?:\.[^\]\s]*)?\]")


# --------------------------------------------------------------------------- issues

def _labels(raw: dict) -> list[str]:
    out = []
    for label in raw.get("labels") or []:
        name = label.get("name") if isinstance(label, dict) else label
        if isinstance(name, str):
            out.append(name)
    return out


def normalize_issues(raw_issues: list) -> list[dict]:
    """Привести issues (REST GitHub или снимок очереди) к {number,title,state,closed_ok,meta}."""
    out = []
    for raw in raw_issues:
        if not isinstance(raw, dict) or "pull_request" in raw or not isinstance(raw.get("number"), int):
            continue
        state = (raw.get("state") or "open").lower()
        reason = raw.get("state_reason")
        reason = reason.lower() if isinstance(reason, str) else reason
        out.append({
            "number": raw["number"], "title": raw.get("title") or "", "state": state,
            # закрытая как «не планируется» — не выполнена и не открыта: в счёт не идёт
            "dropped": state == "closed" and reason == "not_planned",
            "labels": _labels(raw), "meta": lib.parse_marker(raw.get("body") or "", "task") or {},
        })
    return out


def load_issues_json(path: str | Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("issues", [])
    if not isinstance(data, list):
        raise ValueError("--issues-json: ожидается массив issues или объект с полем issues")
    return data


def fetch_live_issues(cfg: dict) -> list[dict]:
    repo = cfg["queue_repo"]
    gh = lib.GitHub(repo)
    status, data, _ = gh.api("GET", f"repos/{repo}/issues", {"state": "all", "per_page": 100}, paginate=True)
    if status != 200 or not isinstance(data, list):
        raise lib.GitHubError(f"не прочитан список issues {repo}: HTTP {status}")
    return data


def link_issues(data: dict, issues: list[dict]) -> dict[str, list[dict]]:
    """Issues по эпикам: маркер `epic`, затем префикс заголовка, затем `existing_open_issues`."""
    known = {e["id"]: e for e in epics_mod.epics_list(data) if isinstance(e.get("id"), str)}
    by_number: dict[int, str] = {}
    for e in known.values():
        for n in e.get("existing_open_issues") or []:
            by_number.setdefault(n, e["id"])
    linked: dict[str, list[dict]] = {eid: [] for eid in known}
    for issue in issues:
        epic = issue["meta"].get("epic")
        if not (isinstance(epic, str) and epic in known):
            m = TITLE_RE.match(issue["title"])
            epic = m.group(1) if m and m.group(1) in known else by_number.get(issue["number"])
        if epic:
            linked[epic].append(issue)
    return linked


# --------------------------------------------------------------------------- расчёт

def epic_progress(epic: dict, issues: list[dict], kb_root: Path | None = None) -> dict:
    status = epic.get("status")
    counted = [i for i in issues if not i["dropped"]]
    open_n = sum(1 for i in counted if i["state"] != "closed")
    closed_n = len(counted) - open_n
    deliverables = [d for d in epic.get("deliverables", []) if isinstance(d, dict)]
    per_d: dict[str, list[dict]] = {}
    for i in counted:
        did = i["meta"].get("deliverable")
        if isinstance(did, str):
            per_d.setdefault(did, []).append(i)
    weighted = 0.0
    done_d = 0
    for d in deliverables:
        tasks = per_d.get(d.get("id"), [])
        closed_k = sum(1 for i in tasks if i["state"] == "closed")
        if d.get("done") is True:
            weighted += d.get("weight", 0)
            done_d += 1
        elif tasks:
            weighted += closed_k / len(tasks) * d.get("weight", 0)
            if closed_k == len(tasks):
                done_d += 1
    baseline = float(epic.get("baseline_pct") or 0)
    pct = 100.0 if status == "done" else max(baseline, weighted)
    budget = int(epic.get("budget_tasks") or 0)
    if status == "done":
        remaining = 0
    elif status == "sealed":
        remaining = open_n
    elif status == "slicing":
        remaining = max(open_n, budget - closed_n)
    else:
        remaining = budget
    report_rel = epic.get("report_path") or ""
    report_exists = None
    if kb_root is not None and report_rel:
        report_exists = (kb_root / report_rel).is_file()
    all_done = bool(deliverables) and done_d == len(deliverables)
    finished = status == "sealed" and (open_n == 0 or all_done)
    needs_report = finished and (report_exists is not True or status != "done")
    report_missing = status == "done" and report_exists is False
    return {
        "id": epic.get("id"), "milestone": epic.get("milestone"), "title": epic.get("title"),
        "status": status, "pct": round(pct, 1),
        "done_deliverables": done_d if status != "done" else len(deliverables),
        "total_deliverables": len(deliverables),
        "issues_open": open_n, "issues_closed": closed_n, "remaining_tasks": remaining,
        "budget_tasks": budget, "hard_cap": epic.get("hard_cap"),
        "report_path": report_rel, "report_exists": report_exists,
        "needs_report": needs_report, "report_missing": report_missing,
    }


def _rollup(rows: list[dict]) -> dict:
    weight = sum(max(r["budget_tasks"], 1) for r in rows)
    pct = sum(r["pct"] * max(r["budget_tasks"], 1) for r in rows) / weight if weight else 0.0
    return {"epics": len(rows), "epics_done": sum(1 for r in rows if r["status"] == "done"),
            "pct": round(pct, 1), "remaining_tasks": sum(r["remaining_tasks"] for r in rows),
            "issues_open": sum(r["issues_open"] for r in rows)}


def compute(data: dict, raw_issues: list, milestone: str | None = None, kb_root: Path | None = None) -> dict:
    issues = normalize_issues(raw_issues)
    linked = link_issues(data, issues)
    rows = [epic_progress(e, linked.get(e["id"], []), kb_root) for e in epics_mod.epics_list(data)]
    if milestone:
        rows = [r for r in rows if r["milestone"] == milestone]
    order = list((data.get("milestones") or {}).keys())
    milestones: dict[str, dict] = {}
    for ms in order + sorted({r["milestone"] for r in rows} - set(order)):
        group = [r for r in rows if r["milestone"] == ms]
        if group:
            milestones[ms] = {"title": ((data.get("milestones") or {}).get(ms) or {}).get("title"), **_rollup(group)}
    return {
        "ok": True, "updated_on": data.get("updated_on"), "epics": rows, "milestones": milestones,
        "horizon": _rollup(rows),
        "reports_due": [r["id"] for r in rows if r["needs_report"]],
        "reports_missing": [r["id"] for r in rows if r["report_missing"]],
    }


# --------------------------------------------------------------------------- вывод

COLUMNS = (("id", "Эпик"), ("status", "Статус"), ("pct", "%"), ("vehi", "Вехи"),
           ("issues", "Открыто/закрыто"), ("remaining_tasks", "Остаток"), ("flag", "Отчёт"))


def _cells(r: dict) -> dict:
    flag = "нужен" if r["needs_report"] else "нет файла" if r["report_missing"] else ""
    return {"id": r["id"], "status": r["status"], "pct": f"{r['pct']:.0f}%",
            "vehi": f"{r['done_deliverables']}/{r['total_deliverables']}",
            "issues": f"{r['issues_open']}/{r['issues_closed']}",
            "remaining_tasks": str(r["remaining_tasks"]), "flag": flag}


def render_table(res: dict) -> str:
    rows = [_cells(r) for r in res["epics"]]
    widths = {k: max([len(h)] + [len(row[k]) for row in rows]) for k, h in COLUMNS}
    line = "  ".join(h.ljust(widths[k]) for k, h in COLUMNS)
    out = [line, "  ".join("-" * widths[k] for k, _ in COLUMNS)]
    out += ["  ".join(row[k].ljust(widths[k]) for k, _ in COLUMNS) for row in rows]
    out.append("")
    for ms, m in res["milestones"].items():
        out.append(f"{ms}: {m['pct']:.0f}% · эпиков готово {m['epics_done']}/{m['epics']} · "
                   f"остаток задач {m['remaining_tasks']}")
    h = res["horizon"]
    out.append(f"Горизонт до 1.0: {h['pct']:.0f}% · эпиков готово {h['epics_done']}/{h['epics']} · "
               f"остаток задач {h['remaining_tasks']}")
    out.append("Нужен документальный отчёт (epic-close-report): "
               + (", ".join(res["reports_due"]) if res["reports_due"] else "нет"))
    if res["reports_missing"]:
        out.append("Эпики done без файла отчёта: " + ", ".join(res["reports_missing"]))
    return "\n".join(out)


def render_markdown(res: dict) -> str:
    out = ["| " + " | ".join(h for _, h in COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    out += ["| " + " | ".join(_cells(r)[k] for k, _ in COLUMNS) + " |" for r in res["epics"]]
    out.append("")
    for ms, m in res["milestones"].items():
        out.append(f"- **{ms}**: {m['pct']:.0f}%, эпиков готово {m['epics_done']}/{m['epics']}, "
                   f"остаток задач {m['remaining_tasks']}")
    h = res["horizon"]
    out.append(f"- **Горизонт до 1.0**: {h['pct']:.0f}%, эпиков готово {h['epics_done']}/{h['epics']}, "
               f"остаток задач {h['remaining_tasks']}")
    out.append("- **Нужен отчёт**: " + (", ".join(res["reports_due"]) if res["reports_due"] else "нет"))
    if res["reports_missing"]:
        out.append("- **done без файла отчёта**: " + ", ".join(res["reports_missing"]))
    return "\n".join(out)


# --------------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="swarm_progress", description=__doc__.split("\n")[0])
    p.add_argument("--epics-file")
    p.add_argument("--issues-json", help="офлайн: issues из файла вместо живой очереди")
    p.add_argument("--milestone")
    p.add_argument("--format", choices=("table", "json", "markdown"), default="table")
    p.add_argument("--check-reports", action="store_true", help="код 1, если есть долги по отчётам")
    p.add_argument("--config", help="путь к swarm_config.json")
    return p


def run(argv: list[str]) -> tuple[int, dict]:
    args = build_parser().parse_args(argv)
    try:
        path = epics_mod.find_epics_file(args.epics_file)
        data = epics_mod.load_epics(path)
    except epics_mod.EpicsError as exc:
        return EXIT_INVALID, {"ok": False, "errors": [str(exc)]}
    kb_root = Path(path).resolve().parent.parent.parent
    try:
        if args.issues_json:
            raw = load_issues_json(args.issues_json)
        else:
            raw = fetch_live_issues(lib.load_config(args.config))
    except (OSError, ValueError) as exc:
        return EXIT_INVALID, {"ok": False, "errors": [str(exc)]}
    except lib.GitHubError as exc:
        return EXIT_NETWORK, {"ok": False, "errors": [f"GitHub: {exc}"]}
    res = compute(data, raw, args.milestone, kb_root)
    res["epics_file"] = str(path)
    code = EXIT_OK
    if args.check_reports and (res["reports_due"] or res["reports_missing"]):
        code = EXIT_INVALID
    return code, res


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    code, res = run(argv)
    fmt = build_parser().parse_args(argv).format if res.get("ok") else "json"
    if fmt == "table":
        print(render_table(res))
    elif fmt == "markdown":
        print(render_markdown(res))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
