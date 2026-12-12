#!/usr/bin/env python3
"""Library Supervisor sync tool.

Aggregates per-session logs (logs/sessions/*.json), updates all contributor
profiles (logs/contributors/*.json), regenerates the 4 tables (incl. «Рой») + summary block
in README.md, and validates local documentation links & banned-model rules.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from contributor import empty_profile
from log_session import estimate_cost_usd, is_banned_subagent_model, load_pricing
import swarm_stats

START_MARKER = "<!-- STATS:START -->"
END_MARKER = "<!-- STATS:END -->"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
# Статусы записи задачи, подтверждающие завершение (после normalize_status).
COMPLETED_STATUSES = frozenset({"done", "completed", "complete"})
CALIBRATION_DOC = "docs/swarm/calibration.md"


def normalize_status(value: object) -> str:
    """'In-Review' / 'in review' -> 'in_review'; пустой статус -> 'unknown'."""
    text = re.sub(r"[\s\-]+", "_", str(value or "").strip().lower())
    return text or "unknown"


def normalize_task_id(value: object) -> str | None:
    text = str(value or "").strip()
    if not text or text == "—":
        return None
    return text.upper()


def load_limits(root: Path) -> dict:
    path = root / "tools" / "swarm_config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    limits = data.get("limits") if isinstance(data, dict) else None
    return limits if isinstance(limits, dict) else {}


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


LIMIT_LABELS = (
    ("milestones_global", "майлстоунов", "майлстоуны"),
    ("tasks_per_contributor", "тасков на участника", "таски на участника"),
    ("subagents_per_session", "субагентов на сессию", "субагенты на сессию"),
    ("open_prs_per_contributor", "открытых PR на участника", "открытые PR на участника"),
)


def limits_text(limits: dict) -> str:
    """Текст о пределах строится из swarm_config.json: число, `null` (снят) или нет ключа (нет данных)."""
    if not limits:
        return "лимиты параллельности: нет данных в `tools/swarm_config.json`"
    parts = []
    for key, capped, free in LIMIT_LABELS:
        if key not in limits:
            parts.append(f"{free}: нет данных")
        elif limits[key] is None:
            parts.append(f"{free}: без предела (снят)")
        elif _int_or_none(limits[key]) is not None:
            parts.append(f"до {limits[key]} {capped}")
        else:
            parts.append(f"{free}: нет данных")
    return f"лимиты параллельности по `tools/swarm_config.json`: {'; '.join(parts)}; см. `{CALIBRATION_DOC}`"


def repo_root(override: str | None = None) -> Path:
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parent.parent


def format_duration(seconds: int) -> str:
    sec = max(0, int(seconds))
    hours, rem = divmod(sec, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m"
    if minutes > 0:
        return f"{minutes}m"
    return f"{secs}s" if secs > 0 else "0m"


def format_int(value: int) -> str:
    return f"{int(value):,}".replace(",", " ")


def format_usd(value: float) -> str:
    return f"${value:.2f}"


def format_profile_cost(p: dict) -> str:
    total, known = p.get("runs_total", 0), p.get("runs_cost_known", 0)
    if total and not known:
        return "н/д"
    usd = format_usd(p["estimated_api_cost_usd"])
    return f"{usd}+ ({known}/{total})" if known < total else usd


def format_cost_cell(row: dict) -> str:
    if row.get("cost") is None:
        return "н/д"
    return f"{format_usd(row['cost'])}+" if row.get("cost_partial") else format_usd(row["cost"])


def combine_accuracy(values: set[str]) -> str:
    meaningful = {v for v in values if v and v != "n/a"}
    if not meaningful:
        return "n/a"
    if meaningful == {"exact"}:
        return "exact"
    if meaningful == {"estimated"}:
        return "estimated"
    return "mixed (exact+est.)"


def check_local_links(root: Path) -> list[str]:
    issues: list[str] = []
    docs = [
        root / "AGENTS.md",
        root / "library.md",
        root / "subagents.md",
        root / "skills.md",
        root / "README.md",
    ]
    for doc in docs:
        if not doc.exists():
            issues.append(f"Missing core doc: {doc.name}")
            continue
        text = doc.read_text(encoding="utf-8")
        for target in LINK_RE.findall(text):
            cleaned = target.split("#", 1)[0].strip()
            if not cleaned or cleaned.startswith(("http://", "https://", "mailto:", "file://", "../")):
                continue
            resolved = (doc.parent / cleaned).resolve()
            if not resolved.exists():
                issues.append(f"Broken link in {doc.name}: {cleaned}")
    return issues


def aggregate(root: Path) -> tuple[dict, list[str]]:
    pricing = load_pricing(root)
    violations: list[str] = []

    contrib_dir = root / "logs" / "contributors"
    sessions_dir = root / "logs" / "sessions"
    profiles: dict[str, dict] = {}

    if contrib_dir.exists():
        for path in sorted(contrib_dir.glob("*.json")):
            raw = json.loads(path.read_text(encoding="utf-8"))
            handle = raw.get("handle") or path.stem
            base = empty_profile(handle, raw.get("display_name"))
            base["created_at"] = raw.get("created_at") or base["created_at"]
            profiles[handle] = base

    session_files = sorted(sessions_dir.glob("*.json")) if sessions_dir.exists() else []
    model_effort_counts: Counter[tuple[str, str]] = Counter()
    model_effort_sec: defaultdict[tuple[str, str], int] = defaultdict(int)
    model_effort_cost: defaultdict[tuple[str, str], float] = defaultdict(float)

    contrib_model_counts: defaultdict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
    contrib_milestones: defaultdict[str, set[str]] = defaultdict(set)
    contrib_accuracies: defaultdict[str, set[str]] = defaultdict(set)

    # resource_key = (category, name) -> stats
    resources: dict[tuple[str, str], dict] = {}
    task_rows: list[dict] = []
    active_milestones: set[str] = set()
    parallel_stats = {"tasks_with_tests": 0, "parallel_runs": 0, "suites_total": 0, "suites_passed": 0}
    total_sessions = 0
    contrib_unique: defaultdict[str, set[str]] = defaultdict(set)
    all_unique: set[str] = set()
    status_counts: Counter[str] = Counter()
    cost_stats = {"runs_total": 0, "runs_exact": 0, "runs_estimated": 0, "runs_unknown": 0}
    completed_time_sec = 0
    completed_timed = 0
    full_cost_tasks = 0
    full_cost_total = 0.0

    for sf in session_files:
        session = json.loads(sf.read_text(encoding="utf-8"))
        total_sessions += 1
        handle = session.get("contributor", "unknown")
        milestone = session.get("milestone", "—")
        date = session.get("date", "—")
        if milestone and milestone != "—":
            active_milestones.add(milestone)

        if handle not in profiles:
            profiles[handle] = empty_profile(handle)
        prof = profiles[handle]
        prof["sessions_count"] += 1
        for key in ("tasks_attempted", "tasks_completed", "runs_total", "runs_cost_known"):
            prof.setdefault(key, 0)
        if milestone and milestone != "—":
            contrib_milestones[handle].add(milestone)

        for task in session.get("tasks", []):
            status = normalize_status(task.get("status"))
            status_counts[status] += 1
            is_completed = status in COMPLETED_STATUSES
            prof["tasks_attempted"] += 1
            if is_completed:
                prof["tasks_completed"] += 1
                tid = normalize_task_id(task.get("task_id"))
                if tid:
                    contrib_unique[handle].add(tid)
                    all_unique.add(tid)
            task_sec = 0
            task_cost = 0.0
            task_runs = 0
            task_known = 0
            task_models: list[str] = []

            for run in task.get("runs", []):
                role = str(run.get("role", "unknown"))
                model = str(run.get("model", "unknown"))
                effort = str(run.get("effort", "n/a")).lower()
                banned = is_banned_subagent_model(model, pricing, role=role)
                if banned:
                    violations.append(
                        f"{sf.name}: forbidden ultra-model {model!r} launched as subagent {role!r}"
                    )
                sec = max(0, int(run.get("active_time_sec", 0) or 0))
                tok = run.get("tokens") or {}
                t_in = int(tok.get("input") or 0)
                t_cached = int(tok.get("cached_input") or 0)
                t_out = int(tok.get("output") or 0)
                acc = str(tok.get("accuracy") or "n/a")
                contrib_accuracies[handle].add(acc)

                cost = run.get("estimated_api_cost_usd")
                if cost is None:
                    cost = estimate_cost_usd(
                        model,
                        tok.get("input"),
                        tok.get("cached_input"),
                        tok.get("output"),
                        pricing,
                    )
                cost_known = cost is not None
                cost_val = float(cost) if cost_known else 0.0
                cost_stats["runs_total"] += 1
                prof["runs_total"] += 1
                if cost_known:
                    prof["runs_cost_known"] += 1
                    cost_stats["runs_exact" if acc == "exact" else "runs_estimated"] += 1
                else:
                    cost_stats["runs_unknown"] += 1
                task_runs += 1
                task_known += 1 if cost_known else 0

                task_sec += sec
                task_cost += cost_val
                pair = (model, effort)
                model_effort_counts[pair] += 1
                model_effort_sec[pair] += sec
                model_effort_cost[pair] += cost_val
                contrib_model_counts[handle][pair] += 1
                task_models.append(f"`{model}` (`{effort}`)")

                prof["active_time_sec"] += sec
                prof["estimated_api_cost_usd"] = round(prof["estimated_api_cost_usd"] + cost_val, 6)
                prof["tokens"]["input"] += t_in
                prof["tokens"]["cached_input"] += t_cached
                prof["tokens"]["output"] += t_out
                prof["tokens"]["total"] += t_in + t_out

            if is_completed:
                completed_time_sec += task_sec
                if task_sec > 0:
                    completed_timed += 1
                if task_runs > 0 and task_known == task_runs:
                    full_cost_tasks += 1
                    full_cost_total += task_cost

            used_summary: list[str] = []
            for key, cat in (("skills_used", "skill"), ("subagents_used", "subagent"), ("tools_used", "tool")):
                for item in task.get(key, []):
                    name = item["name"] if isinstance(item, dict) else str(item)
                    origin = item.get("origin", "external") if isinstance(item, dict) else "external"
                    rkey = (cat, name)
                    rec = resources.setdefault(
                        rkey,
                        {
                            "category": cat,
                            "name": name,
                            "origin": origin,
                            "uses": 0,
                            "contributors": set(),
                            "last_used": date,
                        },
                    )
                    if origin == "home":
                        rec["origin"] = "home"
                    rec["uses"] += 1
                    rec["contributors"].add(handle)
                    if date > rec["last_used"]:
                        rec["last_used"] = date
                    tag = f"{name}*" if rec["origin"] == "external" else name
                    used_summary.append(tag)

            pt = task.get("parallel_tests") or {}
            if pt.get("suites_total", 0) > 0 or pt.get("used"):
                parallel_stats["tasks_with_tests"] += 1
                if pt.get("used"):
                    parallel_stats["parallel_runs"] += 1
                parallel_stats["suites_total"] += int(pt.get("suites_total") or 0)
                parallel_stats["suites_passed"] += int(pt.get("suites_passed") or 0)

            task_rows.append(
                {
                    "date": date,
                    "milestone": milestone,
                    "task_id": task.get("task_id", "—"),
                    "title": task.get("title", "—"),
                    "contributor": handle,
                    "models": ", ".join(dict.fromkeys(task_models)) or "—",
                    "active_sec": task_sec,
                    "used": ", ".join(dict.fromkeys(used_summary)) or "—",
                    "cost": task_cost if task_known else None,
                    "cost_partial": 0 < task_known < task_runs,
                    "status": status,
                }
            )

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for handle, prof in profiles.items():
        prof["updated_at"] = now
        prof["tasks_unique_completed"] = len(contrib_unique[handle])
        for key in ("tasks_attempted", "tasks_completed", "runs_total", "runs_cost_known"):
            prof.setdefault(key, 0)
        prof["milestones"] = sorted(contrib_milestones[handle])
        prof["tokens"]["accuracy"] = combine_accuracy(contrib_accuracies[handle])
        counts = contrib_model_counts[handle]
        if counts:
            (top_m, top_e), _ = counts.most_common(1)[0]
            prof["top_model"] = top_m
            prof["top_effort"] = top_e
            prof["models_breakdown"] = {f"{m} ({e})": c for (m, e), c in counts.most_common()}

    summary = {
        "profiles": profiles,
        "resources": resources,
        "task_rows": sorted(task_rows, key=lambda r: (r["date"], r["task_id"]), reverse=True),
        "model_effort_counts": model_effort_counts,
        "model_effort_sec": model_effort_sec,
        "model_effort_cost": model_effort_cost,
        "active_milestones": sorted(active_milestones),
        "total_sessions": total_sessions,
        "parallel_stats": parallel_stats,
        "swarm": swarm_stats.build(sessions_dir),
        "snapshot_date": now,
        "limits": load_limits(root),
        "task_stats": {
            "attempted": sum(status_counts.values()),
            "completed_records": sum(n for st, n in status_counts.items() if st in COMPLETED_STATUSES),
            "unique_completed": len(all_unique),
            "statuses": dict(status_counts.most_common()),
            "completed_time_sec": completed_time_sec,
            "completed_timed": completed_timed,
        },
        "cost_stats": {
            **cost_stats,
            "full_cost_tasks": full_cost_tasks,
            "full_cost_total_usd": round(full_cost_total, 6),
        },
    }
    return summary, violations


def render_stats_markdown(summary: dict, max_tasks: int = 30) -> str:
    profiles: dict[str, dict] = summary["profiles"]
    resources: dict[tuple[str, str], dict] = summary["resources"]
    task_rows: list[dict] = summary["task_rows"]
    model_counts: Counter[tuple[str, str]] = summary["model_effort_counts"]
    model_sec: dict[tuple[str, str], int] = summary["model_effort_sec"]
    parallel = summary["parallel_stats"]

    total_time = sum(p["active_time_sec"] for p in profiles.values())
    ts = summary.get("task_stats") or {"attempted": 0, "completed_records": 0, "unique_completed": 0, "statuses": {}, "completed_time_sec": 0}
    cs = summary.get("cost_stats") or {"runs_total": 0, "runs_exact": 0, "runs_estimated": 0, "runs_unknown": 0, "full_cost_tasks": 0, "full_cost_total_usd": 0.0}
    total_tasks = ts["completed_records"]
    total_cost = sum(p["estimated_api_cost_usd"] for p in profiles.values())

    lines: list[str] = []
    lines.append("## 1. Профили контрибьюторов")
    lines.append("")
    lines.append(
        "| Контрибьютор | Записей задач / завершено / уникальных `task_id` | Майлстоуны | Активное время агентов | Доля времени | Основная модель (`effort`) | Расчётная стоимость API | Профиль |"
    )
    lines.append("| :--- | :---: | :--- | :---: | :---: | :--- | :---: | :--- |")

    sorted_profs = sorted(
        profiles.values(),
        key=lambda p: (-p["active_time_sec"], -p["tasks_completed"], p["handle"]),
    )
    if not sorted_profs:
        lines.append("| *(Нет профилей)* | 0 | — | 0m | 0% | — | $0.00 | — |")
    else:
        for p in sorted_profs:
            h = p["handle"]
            ms = ", ".join(p["milestones"]) if p["milestones"] else "—"
            share = f"{(p['active_time_sec'] / total_time * 100):.0f}%" if total_time > 0 else "0%"
            top = f"`{p['top_model']}` (`{p['top_effort']}`)" if p["top_model"] else "—"
            lines.append(
                f"| `{h}` | {p.get('tasks_attempted', 0)} / {p['tasks_completed']} / {p.get('tasks_unique_completed', 0)} | {ms} | {format_duration(p['active_time_sec'])} | {share} | {top} | {format_profile_cost(p)} | [{h}.json](logs/contributors/{h}.json) |"
            )

    lines.append("")
    lines.append("## 2. Использованные скиллы, субагенты и тулзы")
    lines.append("")
    lines.append("| Категория | Название | Происхождение | Использований | Контрибьюторов | Последнее использование |")
    lines.append("| :--- | :--- | :---: | :---: | :---: | :---: |")

    sorted_res = sorted(
        resources.values(),
        key=lambda r: (-r["uses"], r["category"], r["name"]),
    )
    if not sorted_res:
        lines.append("| `skill` | `milestone-kickoff` | `home` | 0 | 0 | — |")
        lines.append("| `subagent` | `library-supervisor` | `home` | 0 | 0 | — |")
        lines.append("| `tool` | `supervisor_sync.py` | `home` | 0 | 0 | — |")
    else:
        for r in sorted_res:
            lines.append(
                f"| `{r['category']}` | `{r['name']}` | `{r['origin']}` | {r['uses']} | {len(r['contributors'])} | {r['last_used']} |"
            )

    lines.append("")
    lines.append("## 3. Журнал задач и запусков")
    lines.append("")
    lines.append(
        "| Дата | Майлстоун | Задача | Статус | Контрибьютор | Модель (`effort`) | Активное время | Использовано (скиллы / роли / тулзы) | API-стоимость |"
    )
    lines.append("| :--- | :---: | :--- | :---: | :--- | :--- | :---: | :--- | :---: |")

    if not task_rows:
        lines.append("| — | M0 | *(Задачи появятся после первых сессий M0)* | — | — | — | — | — | — |")
    else:
        for row in task_rows[:max_tasks]:
            task_label = f"`{row['task_id']}` {row['title']}"
            lines.append(
                f"| {row['date']} | {row['milestone']} | {task_label} | `{row['status']}` | `{row['contributor']}` | {row['models']} | {format_duration(row['active_sec'])} | {row['used']} | {format_cost_cell(row)} |"
            )

    swarm = summary.get("swarm") or swarm_stats.compute_metrics([])
    lines.append("")
    lines.append("## 4. Рой")
    lines.append("")
    lines.append(
        "| Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | claim → слияние (медиана) | Токенов на слитую задачу | API-стоимость на слитую задачу |"
    )
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    if not swarm["participants"]:
        lines.append("| *(Нет событий роя)* | — | — | — | — | — | — | — | — |")
    else:
        for handle, p in swarm["participants"].items():
            lines.append(swarm_stats.participant_row(handle, p))

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## Общая сводка проекта")
    lines.append("")

    timed_n = ts.get("completed_timed", 0)
    avg_time = (
        format_duration(round(ts["completed_time_sec"] / timed_n)) if timed_n > 0 else "н/д"
    )
    full_n = cs["full_cost_tasks"]
    avg_cost = format_usd(cs["full_cost_total_usd"] / full_n) if full_n > 0 else "н/д"
    runs_total = cs["runs_total"]
    known_runs = cs["runs_exact"] + cs["runs_estimated"]
    known_pct = f"{known_runs / runs_total * 100:.0f}%" if runs_total > 0 else "—"
    snapshot = summary.get("snapshot_date", "—")
    ms_text = (
        f"`{len(summary['active_milestones'])}` ({', '.join(summary['active_milestones'])})"
        if summary["active_milestones"]
        else "`0`"
    )

    total_runs = sum(model_counts.values())
    if total_runs > 0:
        top_models_parts = []
        for (m, e), cnt in model_counts.most_common(5):
            pct = cnt / total_runs * 100
            top_models_parts.append(f"`{m}` (`{e}`) — {cnt} ({pct:.0f}%, {format_duration(model_sec[(m, e)])})")
        top_models_str = "; ".join(top_models_parts)
    else:
        top_models_str = "`—` *(появится после первых запусков)*"

    contrib_summary = (
        "; ".join(
            f"`{p['handle']}`: {format_duration(p['active_time_sec'])} / {format_profile_cost(p)}"
            for p in sorted_profs
        )
        or "—"
    )

    def count_cat(cat: str) -> tuple[int, int]:
        items = [r for r in resources.values() if r["category"] == cat]
        ext = sum(1 for r in items if r["origin"] == "external")
        return len(items), ext

    sk_all, sk_ext = count_cat("skill")
    sa_all, sa_ext = count_cat("subagent")
    tl_all, tl_ext = count_cat("tool")

    if parallel["tasks_with_tests"] > 0:
        par_pct = parallel["parallel_runs"] / parallel["tasks_with_tests"] * 100
        par_text = (
            f"{parallel['parallel_runs']}/{parallel['tasks_with_tests']} задач ({par_pct:.0f}% параллельно), "
            f"сьютов пройдено {parallel['suites_passed']}/{parallel['suites_total']}"
        )
    else:
        par_text = "`—`"

    status_text = ", ".join(f"{st} {n}" for st, n in ts["statuses"].items()) or "—"
    lines.append(f"- **Снимок на:** `{snapshot}` *(цифры ниже считаются по `logs/sessions/*.json` на эту дату)*")
    lines.append(
        f"- **Сессий / записей задач (попыток) / завершённых записей / уникальных `task_id` завершённых:** "
        f"`{summary['total_sessions']}` / `{ts['attempted']}` / `{ts['completed_records']}` / `{ts['unique_completed']}` "
        f"*(завершённая запись: статус `done`, `completed` или `complete`; уникальный `task_id`: ревью и доработки с отдельным id считаются отдельно, одна задача в нескольких сессиях и у нескольких участников считается один раз; статусы записей: {status_text})*"
    )
    lines.append(f"- **Активных майлстоунов:** {ms_text} *({limits_text(summary.get('limits') or {})})*")
    lines.append(
        f"- **Суммарное активное время работы агентов:** `{format_duration(total_time)}` "
        f"*(среднее на завершённую запись: `{avg_time}`"
        f"{f' по {timed_n} записям с измеренным временем из {total_tasks}' if timed_n > 0 else ', время не измерено'})*"
    )
    lines.append(
        f"- **Суммарная расчётная стоимость по API (эквивалент, только запуски с известной стоимостью):** `{format_usd(total_cost)}` "
        f"*(средняя стоимость завершённой записи: `{avg_cost}`"
        f"{f' по {full_n} записям, где стоимость известна для всех запусков' if full_n > 0 else ', нет записей с полностью известной стоимостью'}; "
        f"стоимость известна у `{known_runs}` из `{runs_total}` запусков (`{known_pct}`): "
        f"точных `{cs['runs_exact']}`, оценочных `{cs['runs_estimated']}`, нет данных `{cs['runs_unknown']}`; "
        f"тарифы: `tools/pricing.json`)*"
    )
    lines.append(f"- **Самые популярные модели и `effort`:** {top_models_str}")
    lines.append(f"- **Вклад контрибьюторов (время / API-$):** {contrib_summary}")
    lines.append(
        f"- **Использованные ресурсы (`home` vs `external`):** скиллов `{sk_all}` (`{sk_ext}` external), субагентов `{sa_all}` (`{sa_ext}` external), тулзов `{tl_all}` (`{tl_ext}` external)"
    )
    lines.append(f"- **Параллельные тесты (без `fail-fast`):** {par_text}")
    sw = swarm["swarm"]
    c2m = sw["parts"]["claim_to_merge"]
    lines.append(
        f"- **Рой:** событий `{sw['events_total']}`, слито задач `{sw['tasks_merged']}`, "
        f"claim → слияние: медиана `{swarm_stats.fmt_dur(c2m['median_sec'])}` / p90 `{swarm_stats.fmt_dur(c2m['p90_sec'])}`, "
        f"проиграно гонок `{sw['lost_races']}`, перехватов `{sw['takeovers']}`, возвратов `{sw['returns']}`"
    )
    lines.append("")
    lines.append("### Расход токенов (внизу, по контрибьюторам и итого)")
    lines.append("")

    tot_in = tot_cached = tot_out = tot_all = 0
    for p in sorted_profs:
        tk = p["tokens"]
        t_in, t_c, t_out, t_all = tk["input"], tk["cached_input"], tk["output"], tk["total"]
        tot_in += t_in
        tot_cached += t_c
        tot_out += t_out
        tot_all += t_all
        hit = f"{(t_c / t_in * 100):.0f}%" if t_in > 0 else "0%"
        lines.append(
            f"- **`{p['handle']}`:** Input `{format_int(t_in)}` · Cached `{format_int(t_c)}` (`{hit}` cache hit) · Output `{format_int(t_out)}` · **Total `{format_int(t_all)}`** *(accuracy: `{tk['accuracy']}`)*"
        )
    tot_hit = f"{(tot_cached / tot_in * 100):.0f}%" if tot_in > 0 else "0%"
    lines.append(
        f"- **Итого по проекту:** Input **`{format_int(tot_in)}`** · Cached **`{format_int(tot_cached)}`** (`{tot_hit}` cache hit) · Output **`{format_int(tot_out)}`** · **Total `{format_int(tot_all)}`**"
    )
    return "\n".join(lines)


def write_updates(root: Path, summary: dict) -> None:
    contrib_dir = root / "logs" / "contributors"
    contrib_dir.mkdir(parents=True, exist_ok=True)
    for handle, prof in summary["profiles"].items():
        pfile = contrib_dir / f"{handle}.json"
        pfile.write_text(json.dumps(prof, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    readme = root / "README.md"
    if not readme.exists():
        raise FileNotFoundError(f"README.md not found at {readme}")
    text = readme.read_text(encoding="utf-8")
    if START_MARKER not in text or END_MARKER not in text:
        raise ValueError("README.md is missing STATS:START / STATS:END markers")
    before, rest = text.split(START_MARKER, 1)
    _, after = rest.split(END_MARKER, 1)
    rendered = render_stats_markdown(summary)
    updated = f"{before}{START_MARKER}\n{rendered}\n{END_MARKER}{after}"
    readme.write_text(updated, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Library Supervisor: aggregate session logs and update README.md.")
    parser.add_argument("--root", help="Repository root override.")
    parser.add_argument("--dry-run", action="store_true", help="Compute stats without writing files.")
    parser.add_argument("--check-links", action="store_true", help="Also verify local markdown links.")
    args = parser.parse_args(argv)

    root = repo_root(args.root)
    summary, violations = aggregate(root)

    if not args.dry_run:
        write_updates(root, summary)
    # Links are checked after README is regenerated: the old README may point to
    # profiles that exist only in another checkout (stale links must not fail the run).
    link_issues = check_local_links(root) if args.check_links else []

    report = {
        "status": "ok" if not (violations or link_issues) else "issues_found",
        "dry_run": args.dry_run,
        "contributors": sorted(summary["profiles"].keys()),
        "sessions_processed": summary["total_sessions"],
        "tasks_processed": len(summary["task_rows"]),
        "snapshot_date": summary["snapshot_date"],
        "task_stats": summary["task_stats"],
        "cost_stats": summary["cost_stats"],
        "policy_violations": violations,
        "link_issues": link_issues,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if not (violations or link_issues) else 2


if __name__ == "__main__":
    sys.exit(main())
