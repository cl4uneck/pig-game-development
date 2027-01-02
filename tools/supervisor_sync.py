#!/usr/bin/env python3
"""Library Supervisor sync tool.

Aggregates per-session logs (logs/sessions/*.json), updates all contributor
profiles (logs/contributors/*.json), regenerates the statistics dashboard
in README.md, and validates local documentation links & banned-model rules.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import os
import stat
import re
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from contributor import empty_profile
from log_session import estimate_cost_usd, is_banned_subagent_model, is_historical_pr_review, load_pricing
from stats_roadmap import ROADMAP, STAGES, canonical_stage, gate_label, load_gates
from session_usage import reports
from t3_usage import api_summary, render_usage, report_rows
import session_stats
import session_store

START_MARKER = "<!-- STATS:START -->"
END_MARKER = "<!-- STATS:END -->"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
# Статусы записи задачи, подтверждающие завершение (после normalize_status).
COMPLETED_STATUSES = frozenset({"done", "completed", "complete"})
CALIBRATION_DOC = "docs/swarm/calibration.md"


def normalize_status(value: object) -> str:
    """'In-Review' / 'in review' -> 'in_review'; пустой статус -> 'unknown'."""
    text = re.sub(r"[\s\-]+", "_", str(value or "").strip().lower())
    return "done" if text in COMPLETED_STATUSES else text or "unknown"


def normalize_task_id(value: object) -> str | None:
    text = str(value or "").strip()
    if not text or text == "—":
        return None
    return text.upper()


def load_limits(root: Path) -> dict:
    path = root / "tools" / "team_config.json"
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
    """Текст о пределах строится из team_config.json: число, `null` (снят) или нет ключа (нет данных)."""
    if not limits:
        return "Лимиты параллельности: нет данных в `tools/team_config.json`"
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
    return f"Лимиты параллельности по `tools/team_config.json`: {'; '.join(parts)}; см. `{CALIBRATION_DOC}`"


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


def cost_cell(amount: float, known: int, total: int) -> str:
    if not known:
        return "н/д"
    value = f"${amount:.2f}" if amount >= 0.005 else "<$0.01"
    return f"~{value}{'+' if known < total else ''} ({known}/{total})"


TOOL_ALIASES = {"merge.py": "tools/merge", "functions.exec": "exec_command"}
ROLE_ALIASES = {
    "research": "researcher",
    "tools-engineer": "tool-engineer", "tools-programmer": "tool-engineer",
    "tooling": "tool-engineer", "technical-writer": "tech-writer",
}


def role_name(name: str) -> str:
    name = name.strip().casefold()
    return ROLE_ALIASES.get(name, name)


def model_name(name: str) -> str:
    name = re.sub(r"[\s_]+", "-", name.strip().casefold())
    name = re.sub(r"^(openai|codex|anthropic|google|antigravity|deepseek|opencode)/", "", name)
    name = re.sub(r"^codex-luna(?:-low|-medium)?$", "gpt-6-luna", name)
    name = name.replace("qoder-cli/", "qoder/").replace("mistral-vibe/", "mistral/")
    name = re.sub(r"^packet-token-factory/deepseek-ai-(?=deepseek-v4-1-flash-1017$)", "", name)
    if name == "codex-terra":
        return "gpt-6.1-terra"
    if name.startswith(("gpt-", "claude-", "deepseek-")):
        name = re.sub(r"(?<=\d)-(?=\d(?:-|$))", ".", name)
    return name


def home_resources(root: Path) -> dict:
    home = {}
    for skill in (root / ".agents/skills").glob("*/SKILL.md"):
        home["skill", skill.parent.name.casefold()] = skill.parent.name.casefold()
    roles = root / "subagents.md"
    if roles.exists():
        for role in re.findall(r"^\|\s*\*{0,2}`([\w-]+)`", roles.read_text(encoding="utf-8"), re.M):
            home["subagent", role_name(role)] = role_name(role)
    scripts = defaultdict(list)
    for script in (root / ".agents/skills").glob("*/scripts/*.py"):
        home["tool", script.name.casefold()] = script.name.casefold()
        home["tool", script.stem.casefold()] = script.name.casefold()
    for path in sorted((root / "tools").rglob("*")):
        if path.is_file() and path.suffix in ("", ".py", ".sh", ".js"):
            name = path.relative_to(root).as_posix().casefold()
            home["tool", name] = name
            scripts[path.name.casefold()].append(name)
    for filename, paths in scripts.items():
        if len(paths) == 1:
            home["tool", filename] = paths[0]
            if filename.endswith(".py"):
                for alias in (filename[:-3], paths[0][:-3]):
                    home.setdefault(("tool", alias), paths[0])
    # A launcher and its adjacent Python implementation represent one command.
    for key, path in list(home.items()):
        if key[0] == "tool" and path.endswith(".py") and ("tool", path[:-3]) in home:
            home[key] = home["tool", path[:-3]]
    return home


def resource_name(cat: str, raw: str, home: dict) -> str:
    name = raw.strip().casefold().removesuffix(":home")
    if cat == "subagent":
        # Some historical entries contain a headcount or a prose report instead of a role.
        return role_name(name) if not name.isdecimal() and " " not in name else ""
    if cat == "tool":
        name = name.replace("\\", "/").removeprefix("./").partition(" ")[0].rstrip(";")
        name = TOOL_ALIASES.get(name, name)
        if re.fullmatch(r"py|python(?:3(?:\.\d+)*)?", name):
            return "python"
    return home.get((cat, name), name)


def load_machines(root: Path) -> list[dict]:
    """Read the inventory's flat list of scalar fields, skipping other YAML layouts."""
    try:
        lines = (root / "docs/team/machines.yaml").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return []
    rows = []
    active = False
    for line in lines:
        if not active:
            active = line.partition("#")[0].strip() == "machines:"
            continue
        if not line.partition("#")[0].strip():
            continue
        if re.match(r"^\w+:", line):
            break
        match = re.fullmatch(r"""\s*(-\s+)?(\w+):\s*("[^"]*"|'[^']*'|[^#"'\[\]{}]*)\s*(?:#.*)?""", line)
        if not match:
            return []
        start, key, value = match.groups()
        if start:
            rows.append({})
        if not rows or key in rows[-1]:
            return []
        value = value.strip().strip("\"'")
        if value and value != "null":
            rows[-1][key] = value
    return rows if all(row.get("label") for row in rows) else []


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


def aggregate(root: Path, *, include_local=True) -> tuple[dict, list[str]]:
    pricing = load_pricing(root)
    violations: list[str] = []

    contrib_dir = root / "logs" / "contributors"
    profiles: dict[str, dict] = {}

    if contrib_dir.exists():
        for path in sorted(contrib_dir.glob("*.json")):
            raw = json.loads(path.read_text(encoding="utf-8"))
            handle = path.stem
            if handle.casefold() in {h.casefold() for h in profiles}:
                continue
            base = empty_profile(handle, raw.get("display_name"))
            base["created_at"] = raw.get("created_at") or base["created_at"]
            profiles[handle] = base

    session_files = session_store.snapshot(root, include_local=include_local, strict=True)
    session_files.warn()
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

    sessions = [entry.decode() for entry in session_files]
    session_stats.canonicalize_handles(sessions, profiles)
    home = home_resources(root)
    milestones = defaultdict(lambda: {"sessions": 0, "tasks": 0, "done": 0, "sec": 0, "models": Counter()})
    roles = defaultdict(Counter)
    models = defaultdict(Counter)
    coverage = defaultdict(Counter)
    swarm_coverage = defaultdict(Counter)
    stops = Counter()
    dates = []
    first = {}

    def observe(metric, value):
        stamp = session_stats.parse_iso(value)
        if stamp:
            day = stamp.astimezone(timezone.utc).date().isoformat()
            first[metric] = min(day, first.get(metric, day))

    for sf, session in zip(session_files, sessions):
        session["_file"] = sf.name
        reason = (session.get("swarm") or {}).get("stop_reason")
        if reason:
            stops[reason] += 1
        total_sessions += 1
        handle = session.get("contributor", "unknown")
        milestone = canonical_stage(session.get("milestone"))
        date = session.get("date", "—")
        observe("sessions", date)
        if milestone in STAGES:
            observe("milestones", date)
        if reason:
            observe("stops", date)
        if date and date != "—":
            dates.append(date)
        ms = milestones[milestone or "—"]
        ms["sessions"] += 1
        if milestone in STAGES:
            active_milestones.add(milestone)

        if handle not in profiles:
            profiles[handle] = empty_profile(handle)
        prof = profiles[handle]
        prof["sessions_count"] += 1
        for key in ("tasks_attempted", "tasks_completed", "runs_total", "runs_cost_known"):
            prof.setdefault(key, 0)
        if milestone in STAGES:
            contrib_milestones[handle].add(milestone)

        for task in session.get("tasks", []):
            observe("tasks", date)
            status = normalize_status(task.get("status"))
            status_counts[status] += 1
            is_completed = status in COMPLETED_STATUSES
            ms["tasks"] += 1
            ms["done"] += is_completed
            prof["tasks_attempted"] += 1
            if is_completed:
                prof["tasks_completed"] += 1
                tid = normalize_task_id(task.get("task_id"))
                if tid:
                    observe("completed", date)
                    contrib_unique[handle].add(tid)
                    all_unique.add(tid)
            task_sec = 0
            task_cost = 0.0
            task_runs = 0
            task_known = 0
            task_models: list[str] = []

            for run in task.get("runs", []):
                observe("runs", date)
                role = str(run.get("role", "unknown"))
                model = str(run.get("model", "unknown"))
                effort = str(run.get("effort", "n/a")).lower()
                banned = is_banned_subagent_model(model, pricing, role=role, effort=effort)
                if banned and not is_historical_pr_review(role, date):
                    violations.append(
                        f"{sf.name}: model {model!r} at {effort!r} is not allowed for {role!r}: {banned}"
                    )
                sec = max(0, int(run.get("active_time_sec", 0) or 0))
                if sec:
                    observe("time", date)
                tok = run.get("tokens") or {}
                t_in = int(tok.get("input") or 0)
                t_cached = int(tok.get("cached_input") or 0)
                t_out = int(tok.get("output") or 0)
                acc = str(tok.get("accuracy") or "n/a")
                if tok.get("input") is not None or tok.get("output") is not None:
                    observe("tokens", date)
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
                if cost_known:
                    observe("api", date)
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
                # Group only after checking policy and pricing against the original identifier.
                model = model_name(model)
                role = role_name(role)
                ms["sec"] += sec
                ms["models"][model] += 1
                models[model].update(runs=1, sec=sec, cost=cost_val, known=int(cost_known))
                if role != "orchestrator":
                    roles[role].update(runs=1, sec=sec)
                counts = coverage[handle]
                for field in ("input", "cached_input", "output"):
                    counts[field] += tok.get(field) is not None
                has_tokens = tok.get("input") is not None or tok.get("output") is not None
                counts["reported"] += has_tokens
                if tok.get("input") is not None and tok.get("cached_input") is not None:
                    observe("cache", date)
                    counts["cache_base"] += t_in
                    counts["cache_hits"] += t_cached
                if session.get("swarm") or session.get("swarm_events"):
                    swarm_coverage[handle].update(runs=1, reported=int(has_tokens), known=int(cost_known),
                                                  cost=cost_val, tokens=t_in + t_out)
                pair = (model, effort)
                model_effort_counts[pair] += 1
                model_effort_sec[pair] += sec
                model_effort_cost[pair] += cost_val
                contrib_model_counts[handle][pair] += 1
                task_models.append(f"`{cell(model, code=True)}` (`{cell(effort, code=True)}`)")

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
                    name = resource_name(cat, name, home)
                    if not name:
                        continue
                    observe("resources", date)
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
                    if origin == "home" or rkey in home:
                        rec["origin"] = "home"
                    rec["uses"] += 1
                    rec["contributors"].add(handle)
                    if date != "—" and (rec["last_used"] == "—" or date > rec["last_used"]):
                        rec["last_used"] = date
                    used_summary.append(name)

            pt = task.get("parallel_tests") or {}
            if (pt.get("suites_total") or 0) > 0 or pt.get("used"):
                observe("tests", date)
                parallel_stats["tasks_with_tests"] += 1
                if pt.get("fail_fast_disabled"):
                    parallel_stats["no_fail_fast"] = parallel_stats.get("no_fail_fast", 0) + 1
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
                    "used": list(dict.fromkeys(used_summary)),
                    "cost": task_cost if task_known else None,
                    "known": task_known, "runs": task_runs,
                    "status": status,
                }
            )

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for handle, prof in profiles.items():
        prof["updated_at"] = now
        prof["tasks_unique_completed"] = len(contrib_unique[handle])
        for key in ("tasks_attempted", "tasks_completed", "runs_total", "runs_cost_known"):
            prof.setdefault(key, 0)
        prof["milestones"] = [name for name in STAGES if name in contrib_milestones[handle]]
        prof["tokens"]["accuracy"] = combine_accuracy(contrib_accuracies[handle])
        counts = contrib_model_counts[handle]
        if counts:
            by_model = Counter()
            for (model, effort), n in counts.items():
                by_model[model] += n
            top_m = by_model.most_common(1)[0][0]
            top_e = next(e for (m, e), _ in counts.most_common() if m == top_m)
            prof["top_model"] = top_m
            prof["top_effort"] = top_e
            prof["models_breakdown"] = {f"{m} ({e})": c for (m, e), c in counts.most_common()}

    events = session_stats.collect_events(sessions)
    for event in events:
        observe("swarm", event.get("at"))
        if event.get("type") in {"claim", "pr_open", "review", "merge", "return", "takeover", "needs_human", "friction"}:
            observe(event["type"], event.get("at"))
    machines = load_machines(root)
    for machine in machines:
        observe("machines", machine.get("collected_on"))
    summary = {
        "first": first,
        "gates": load_gates(root),
        "profiles": profiles,
        "resources": resources,
        "task_rows": sorted(reversed(task_rows), key=lambda r: r["date"], reverse=True),
        "model_effort_counts": model_effort_counts,
        "model_effort_sec": model_effort_sec,
        "model_effort_cost": model_effort_cost,
        "active_milestones": [name for name in STAGES if name in active_milestones],
        "total_sessions": total_sessions,
        "parallel_stats": parallel_stats,
        "swarm": session_stats.compute_metrics(events, sessions),
        "frictions": session_stats.compute_frictions(events),
        "period": f"{min(dates)} — {max(dates)}" if dates else "н/д",
        "machines": machines,
        "milestones": milestones, "roles": roles, "models": models, "stops": stops,
        "coverage": coverage, "swarm_coverage": swarm_coverage,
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
    # Session snapshots are sufficient even before the first logs/usage export.
    snapshots = reports(root, session_files)
    for doc in snapshots.values():
        for row in report_rows(doc):
            for day in {row["day"], row.get("through", row["day"])}:
                if row["complete"] or row["partial"]:
                    observe("t3", day)
                if row.get("provider") and row["turns"]:
                    observe("providers", day)
    summary["t3_delivery"] = t3_delivery(sessions, profiles, snapshots)
    profiles_sorted = ordered_profiles(summary)

    def manual_totals_for(handles):
        selected = [p for p in profiles_sorted if p["handle"] in handles]
        return list(token_rows(summary, selected))[-1]

    summary["usage"] = render_usage(root, list(token_rows(summary, profiles_sorted)), manual_totals_for,
                                    snapshots=snapshots)
    summary["usage_cost"] = api_summary(root, snapshots=snapshots)
    return summary, violations


def t3_delivery(sessions, profiles, snapshots):
    """Separate a participant's last attempt from the last usable cumulative report."""
    labels = {"collected": "снимок получен", "different_owner": "другой владелец",
              "unavailable": "хранилище недоступно", "error": "ошибка сбора",
              "oversize": "превышен размер журнала", "ready": "сбор настроен", "not_installed": "T3 не установлен"}
    latest = {}
    for session in sessions:
        handle = session.get("contributor")
        stamp = session_stats.parse_iso(session.get("finished_at"))
        if not stamp or handle not in profiles or not isinstance(session.get("t3"), dict):
            continue
        if handle not in latest or stamp > latest[handle][0]:
            latest[handle] = stamp, labels.get(session["t3"].get("status"), "н/д")
    rows = []
    for handle in sorted(profiles):
        docs = [doc for (owner, _), doc in snapshots.items() if owner == handle]
        machines = sum("machine" in doc for doc in docs)
        count = str(machines) if machines or not docs else "н/д"
        end = max((r.get("through", r["day"]) for doc in docs for r in report_rows(doc) if r["turns"]),
                  default="н/д")
        attempt = "нет записи о сборе"
        if handle in latest:
            stamp, status = latest[handle]
            attempt = f"{stamp.astimezone(timezone.utc):%Y-%m-%d} · {status}"
        rows.append((f"`{cell(handle, code=True)}`", count, end, attempt))
    return rows


LOCAL_PATH = re.compile(r"(?i)(?<!\w)(?:[a-z]:[\\/]|\\\\[^\\\s]+\\|/(?:users|home|private|tmp|var)/|~/)")


def cell(value, limit=None, *, code=False):
    text = " ".join(str(value).split())
    # Paths may contain spaces and names. Suppress the entire field before truncation.
    if LOCAL_PATH.search(text):
        return "[локальный путь скрыт]"
    if limit and len(text) > limit:
        text = text[:limit - 1].rstrip() + "…"
    return text.replace("|", r"\|" if code else "&#124;").replace("<", "&lt;").replace("`", "&#96;")


def percent(value, total=1):
    if value is None or not total:
        return "н/д"
    return "<1%" if 0 < value / total < 0.005 else f"{value / total:.0%}"


def share(sec, total):
    if not total or not sec:
        return "н/д"
    blocks = round(10 * sec / total)
    return f"`{'█' * blocks}{'░' * (10 - blocks)}` {percent(sec, total)}"


def duration(sec):
    return format_duration(sec) if sec else "н/д"


def table(lines, header, rows):
    lines.extend([f"| {header} |", "|" + " --- |" * (header.count("|") + 1)])
    for row in rows:
        lines.append("| " + " | ".join(map(str, row)) + " |")
    lines.append("")


def ordered_profiles(summary):
    return sorted(summary["profiles"].values(), key=lambda p: (-p["active_time_sec"], p["handle"]))


def render_roadmap(lines, summary, total):
    snapshot = summary["gates"]
    checked = snapshot.get("checked_on", "н/д")
    by_label = summary["milestones"]
    lines.extend(["### 🎯 Майлстоуны", "",
                  f"Этапы идут по [дорожной карте]({ROADMAP}). Дата проверки приёмки в GitHub — `{checked}`.", ""])
    if snapshot.get("refresh_failed"):
        lines.extend(["⚠️ Не удалось обновить статусы в GitHub. "
                      + ("Показаны сохранённые данные." if snapshot.get("gates") else "Нет сохранённых данных."), ""])
    rows = []
    for name, (title, _) in STAGES.items():
        gate = gate_label(name, snapshot)
        if name == "M1b" and snapshot.get("gates", {}).get(name, {}).get("status") != "completed":
            title += " · работы завершены по сообщению владельца от 16.12.2026"
        rows.append((name, title, gate))
    table(lines, "Этап | Название и ход работ | Формальная приёмка", rows)
    lines.extend(["#### Сессии по меткам", "",
                  "Числа показывают записи в журналах. Одна задача может встречаться несколько раз. "
                  "Сессии с меткой `swarm` могут охватывать несколько этапов.", ""])
    header = "Сессии | Записи задач (готово / всего) | Время | Доля | Ведущая модель"

    def row(name):
        ms = by_label[name]
        return (cell(name), ms["sessions"], f"{ms['done']} / {ms['tasks']}", duration(ms["sec"]),
                share(ms["sec"], total), cell(ms["models"].most_common(1)[0][0]) if ms["models"] else "н/д")

    if any(name in by_label for name in STAGES):
        table(lines, "Этап | " + header, (row(name) for name in STAGES if name in by_label))
    other = sorted(set(by_label) - STAGES.keys(), key=lambda name: (name.casefold(), name))
    if other:
        table(lines, "Служебная или общая метка | " + header, map(row, other))
    if not by_label:
        lines.extend(["Сессий пока нет.", ""])


# Даты появления методик в генераторе проверены по 388d1c23, cc2fd10b,
# ee53face, 61fe2a58 и 6d9b20c3. Прошлые записи могут появиться позднее.
METRIC_STARTS = [
    ("Сессии и участники", "2026-12-09", "sessions"),
    ("Записи задач", "2026-12-09", "tasks"),
    ("Запуски моделей", "2026-12-09", "runs"),
    ("Метки этапов в сессиях", "2026-12-09", "milestones"),
    ("Активное время и доли", "2026-12-09", "time"),
    ("Скиллы, субагенты и инструменты", "2026-12-09", "resources"),
    ("Параллельные тесты", "2026-12-09", "tests"),
    ("Токены из журналов", "2026-12-09", "tokens"),
    ("Доля попаданий в кеш", "2026-12-09", "cache"),
    ("Расчётная стоимость API из журналов", "2026-12-09", "api"),
    ("События роя", "2026-12-10", "swarm"),
    ("Клеймы", "2026-12-10", "claim"),
    ("Открытия PR", "2026-12-10", "pr_open"),
    ("Ревью", "2026-12-10", "review"),
    ("Слияния", "2026-12-10", "merge"),
    ("Возвраты", "2026-12-10", "return"),
    ("Перехваты", "2026-12-10", "takeover"),
    ("Запросы к участникам", "2026-12-10", "needs_human"),
    ("Трения", "2026-12-10", "friction"),
    ("Статусы задач", "2026-12-12", "tasks"),
    ("Уникальные завершённые задачи", "2026-12-12", "completed"),
    ("Покрытие стоимости по запускам", "2026-12-12", "api"),
    ("Сводка по этапам", "2026-12-15", "milestones"),
    ("Топ моделей и ролей", "2026-12-15", "runs"),
    ("Покрытие токенов по запускам", "2026-12-15", "tokens"),
    ("Остановки сессий", "2026-12-15", "stops"),
    ("Парк машин в сводке", "2026-12-15", "machines"),
    ("Счётчики и стоимость T3 Code", "2026-12-16", "t3"),
    ("Разбивка T3 Code по провайдерам", "2026-12-17", "providers"),
]


def render_dates(lines, summary):
    lines.extend(["<details><summary><b>📅 С какого числа ведётся статистика</b></summary>", "",
                  "Дата введения показывает, когда расчёт появился в отчёте. "
                  "Первичные данные могут быть старше или моложе этой даты. "
                  "Для запусков указана дата сессии, для событий роя — день в UTC. "
                  "Пустые поля не считаются измерениями.", ""])
    table(lines, "Показатель | Введён | Первые данные",
          ((label, start, summary["first"].get(key, "н/д")) for label, start, key in METRIC_STARTS
           if key != "machines" or summary["machines"]))
    lines.extend(["Формальная приёмка по данным GitHub добавлена 2026-12-16. "
                  "Дата проверки указана рядом с этапами.", "", "</details>", ""])


def ranked(summary, kind, total, limit=None):
    items = sorted(summary[kind].items(), key=lambda pair: (-pair[1]["runs"], pair[0]))
    for name, data in items[:limit]:
        row = [f"`{cell(name, code=True)}`", data["runs"], duration(data["sec"]), share(data["sec"], total)]
        if kind == "models":
            row.append(cost_cell(data["cost"], data["known"], data["runs"]))
        yield row


def token_rows(summary, profiles):
    totals = Counter()
    coverage = Counter()
    accuracies = set()
    for p in profiles:
        counts = summary["coverage"][p["handle"]]
        tokens = p["tokens"]
        totals.update({key: value for key, value in tokens.items() if key != "accuracy"})
        totals.update(cost=p["estimated_api_cost_usd"], known=p["runs_cost_known"], runs=p["runs_total"])
        coverage.update(counts)
        if counts["reported"]:
            accuracies.add(tokens["accuracy"])
        yield token_row(f"`{p['handle']}`", tokens, counts, tokens["accuracy"], p["estimated_api_cost_usd"],
                        p["runs_cost_known"], p["runs_total"])
    yield token_row("**Итого**", totals, coverage, combine_accuracy(accuracies),
                    totals["cost"], totals["known"], totals["runs"])


def token_row(label, tokens, counts, accuracy, cost, known, runs):
    def amount(key):
        return format_int(tokens[key]) if counts[key] else "н/д"

    cached = amount("cached_input")
    base = counts["cache_base"]
    if base:
        scope = f" из {format_int(base)}" if base < tokens["input"] else ""
        cached += f" ({percent(counts['cache_hits'], base)}{scope})"
    reported = counts["reported"]
    total = format_int(tokens["total"]) if reported else "н/д"
    accuracy = {"mixed (exact+est.)": "смешанная", "estimated": "оценка", "n/a": "н/д"}.get(accuracy, accuracy)
    quality = f"{reported}/{runs} · {accuracy}" if reported else "н/д"
    return label, amount("input"), cached, amount("output"), total, cost_cell(cost, known, runs), quality


def render_flow(lines, summary):
    sw = summary["swarm"]["swarm"]
    people = summary["swarm"]["participants"].values()
    pt = summary["parallel_stats"]
    used, runs = pt["parallel_runs"], pt["tasks_with_tests"]
    tests = f"{used} из {runs} задач с тестами ({percent(used, runs)})" if runs else "н/д"
    suites = f"{pt['suites_passed']}/{pt['suites_total']} наборов пройдено" if pt["suites_total"] else "н/д"
    details = f"{suites} · no-fail-fast {pt.get('no_fail_fast', 0)} из {runs}" if runs else "н/д"
    lines.extend(["### 🐝 Поток роя и качество", ""])
    if not sw["events_total"]:
        lines.extend(["*(Нет событий роя)*", "", f"Параллельные тесты · {tests} · {details}", ""])
        return
    claims = sum(p["claims"] for p in people)
    reviews = sum(p["reviews"] for p in people)
    rows = [
        ("События роя", sw["events_total"], f"Клеймы {claims} · слияния {sw['tasks_merged']} · ревью {reviews}"),
        ("Возвраты", sw["returns"], f"{percent(sw['pr_return_share'])} открытых PR"),
    ]
    for key, label in zip(session_stats.PARTS, ("claim → PR", "PR → 1-е ревью", "ревью → merge", "claim → merge")):
        part = sw["parts"][key]
        med = session_stats.fmt_dur(part["median_sec"]) if part["n"] else "н/д"
        tail = session_stats.fmt_dur(part["p90_sec"]) if part["n"] else "н/д"
        rows.append((label, f"Медиана {med}", f"p90 {tail} · n = {part['n']}"))
    stops = " · ".join(f"{cell(reason)} {n}" for reason, n in summary["stops"].most_common())
    rows.extend([
        ("needs-human", sw["needs_human"], f"{percent(sw['merged_without_needs_human_share'])} слияний без эскалации"),
        ("Конкуренция", f"Перехваты {sw['takeovers']}",
         f"Проиграно гонок {sw['lost_races']} · очищено stale {sw['stale_claims_reaped']} · групп трений {len(summary['frictions'])}"),
        ("Параллельные тесты", tests, details),
        ("Остановки сессий", sum(summary["stops"].values()) or "н/д", stops or "н/д"),
    ])
    table(lines, "Показатель | Значение | Детали", rows)


def machine_rows(machines):
    for m in machines:
        os = m.get("os", "н/д").replace("Майкрософт ", "").split(" build ")[0].split(" (")[0]
        cpu = m.get("cpu", "н/д").replace("(R)", "").replace("(TM)", "").split(" CPU @")[0]
        ram = m.get("ram_gb", "")
        slots = m.get("unity_editor_slots")
        if not slots and ram.isdecimal():
            slots = max(1, (int(ram) - 8) // 8)
        status = m.get("status") or ("Опись " + m["collected_on"] if "collected_on" in m else "н/д")
        yield (cell(m["label"]), cell(f"{os} / {m.get('arch', 'н/д')}"),
               cell(f"{cpu} / {ram} ГБ" if ram else f"{cpu} / н/д"), cell(slots or "н/д"), cell(status))


def journal_rows(tasks):
    for task in tasks:
        status = task["status"]
        icon = "⚠️"
        if status == "done":
            icon = "✅"
        elif status in ("in_progress", "in_review"):
            icon = "🔄"
        elif status in ("cancelled", "declined", "failed", "no_go"):
            icon = "❌"
        used = task["used"]
        resources = ", ".join(cell(name) for name in used[:4]) or "—"
        if len(used) > 4:
            resources += f" +{len(used) - 4}"
        yield (task["date"], f"`{cell(task['task_id'], code=True)}` {cell(task['title'], 60)}", f"{icon} `{cell(status, code=True)}`",
               cell(task["contributor"]), task["models"], format_duration(task["active_sec"]) if task["active_sec"] else "—",
               resources, cost_cell(task["cost"], task["known"], task["runs"]))


def efficiency_rows(summary):
    for handle, person in summary["swarm"]["participants"].items():
        stats = summary["swarm_coverage"][handle]
        merged = person["merged_tasks"]
        tokens = cost = "н/д"
        if merged:
            if stats["reported"]:
                tokens = format_int(round(stats["tokens"] / merged)) + f" ({stats['reported']}/{stats['runs']})"
            cost = cost_cell(stats["cost"] / merged, stats["known"], stats["runs"])
        yield (f"`{cell(handle, code=True)}`", person["claims"], merged, person["reviews"], person["returns"], person["takeovers"],
               session_stats.fmt_dur(person["claim_to_merge_median_sec"]), tokens, cost)


MODEL_HEADER = "Модель | Запуски | Активное время | Доля | API-оценка"
ROLE_HEADER = "Роль | Запуски | Активное время | Доля"


def render_details(lines, summary, total, max_tasks):
    resources = sorted(summary["resources"].values(), key=lambda r: (-r["uses"], r["name"]))
    lines.extend([f"<details><summary><b>🛠️ Реестр инструментов, скиллов и ролей</b> ({len(resources)})</summary>", ""])
    for category, title in (("skill", "Скиллы"), ("subagent", "Субагенты"), ("tool", "Инструменты")):
        lines.extend([f"#### {title}", ""])
        table(lines, "Название | Источник | Использования | Участники | Последняя дата", (
            (f"`{cell(r['name'], code=True)}`", f"`{r['origin']}`", r["uses"], len(r["contributors"]), r["last_used"])
            for r in resources if r["category"] == category))
    tasks = summary["task_rows"]
    lines.extend(["</details>", "",
                  f"<details><summary><b>📋 Журнал задач и запусков · {min(max_tasks, len(tasks))}</b> (из {len(tasks)})</summary>", ""])
    lines.extend(["Внутри одной даты записи идут в обратном порядке чтения журналов. Время запуска в них не указано.", ""])
    table(lines, "Дата | Задача | Статус | Автор | Модель (effort) | Время | Ресурсы | API-оценка",
          journal_rows(tasks[:max_tasks]))
    lines.extend(["</details>", "",
                  "<details><summary><b>📊 Полная аналитика: модели, роли, статусы, эффективность роя и трения</b></summary>", "",
                  "Стоимость и эффективность в этом разделе рассчитаны только по журналам сессий.", "",
                  "#### Все модели", ""])
    table(lines, MODEL_HEADER, ranked(summary, "models", total))
    lines.extend(["#### Все роли субагентов", ""])
    table(lines, ROLE_HEADER, ranked(summary, "roles", total))
    lines.extend(["#### Статусы задач", ""])
    ts = summary["task_stats"]
    table(lines, "Статус | Записи | Доля", ((cell(k), v, percent(v, ts["attempted"])) for k, v in ts["statuses"].items()))
    cs = summary["cost_stats"]
    known = cs["runs_exact"] + cs["runs_estimated"]
    cost = sum(p["estimated_api_cost_usd"] for p in summary["profiles"].values())
    timed = ts["completed_timed"]
    lines.extend(["Уникальность считаем по завершённым `task_id` без учёта регистра. Ревью и доработки с отдельным ID считаются отдельно.", ""])
    if timed:
        lines.extend([f"Среднее время на завершённую запись — `{duration(round(ts['completed_time_sec'] / timed))}` "
                      f"(измерено {timed}/{ts['completed_records']}).", ""])
    if known:
        lines.extend([f"Средняя стоимость запуска с известной стоимостью — `${cost / known:.2f}` "
                      f"({known}/{cs['runs_total']}, точных {cs['runs_exact']}, оценочных {cs['runs_estimated']}). "
                      "Тарифы в `tools/pricing.json`.", ""])
    lines.extend(["#### Эффективность роя", "",
                  "Токены и API за сессии роя делим на число слияний участника. В скобках указано покрытие запусков.", ""])
    table(lines, "Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | Медиана цикла | Токены / задачу | API / задачу",
          efficiency_rows(summary))
    lines.extend(["#### Частые трения", ""])
    table(lines, "Тип | Где | События | Сессии | Минуты | Последний случай", (
        (cell(r["kind"]), cell(r["where"], 40), r["count"], r["sessions"], r["cost_min"], cell(r["last_what"], 70))
        for r in sorted(summary["frictions"], key=lambda r: -r["count"])[:10]))
    lines.extend([limits_text(summary["limits"]), "", "</details>"])


def render_stats_markdown(summary: dict, max_tasks: int = 30) -> str:
    profiles = ordered_profiles(summary)
    total = sum(p["active_time_sec"] for p in profiles)
    cost = sum(p["estimated_api_cost_usd"] for p in profiles)
    ts, cs = summary["task_stats"], summary["cost_stats"]
    sw, people = summary["swarm"]["swarm"], summary["swarm"]["participants"]
    cycle = sw["parts"]["claim_to_merge"]
    timing = (f"{session_stats.fmt_dur(cycle['median_sec'])} · p90 {session_stats.fmt_dur(cycle['p90_sec'])}"
              if cycle["n"] else "н/д")
    sessions = summary["total_sessions"]
    lines = ["## 📊 Статистика проекта", "",
             f"> Снимок `{summary['snapshot_date']}` · период `{summary['period']}` · сессий `{sessions}` · автосборка `tools/supervisor_sync.py`", ""]
    api = summary.get("usage_cost") or "Журналы · " + cost_cell(cost, cs["runs_total"] - cs["runs_unknown"], cs["runs_total"])
    table(lines, "Сессии | Записи задач (готово / всего) | Активное время | Слито в рое | Цикл claim → merge | API-эквивалент (оценка)", [
        (sessions, f"{ts['completed_records']} / {ts['attempted']} · {percent(ts['completed_records'], ts['attempted'])} · {ts['unique_completed']} уник.",
         duration(total), f"{sw['tasks_merged']} · возвраты {percent(sw['pr_return_share'])}" if sw["events_total"] else "н/д",
         timing, api)])
    render_dates(lines, summary)
    lines.extend(["### 👥 Команда и вклад", ""])
    team = []
    for p in profiles:
        h = p["handle"]
        if h.casefold() == "unknown":
            continue
        person = people.get(h)
        flow = f"{person['merged_tasks']} / {person['reviews']} / {person['returns']}" if person else "н/д"
        team.append((f"`{h}`", p["sessions_count"], f"{p['tasks_unique_completed']} / {p['tasks_completed']}",
                     duration(p["active_time_sec"]), share(p["active_time_sec"], total), flow,
                     cell(p["top_model"] or "н/д"), f"[JSON](logs/contributors/{h}.json)"))
    table(lines, "Контрибьютор | Сессии | Задачи (уник. / готово) | Активное время | Доля | Рой (слито / ревью / возвраты) | Основная модель | Профиль", team)
    other = sum(p["merged_tasks"] for h, p in people.items() if h not in summary["profiles"] or h == "unknown")
    note = f" Слияния без профиля в таблице — {other}." if other else ""
    lines.extend(["Доля считается от измеренного времени всех агентов. Уникальные задачи учитываются после завершения." + note, ""])
    render_roadmap(lines, summary, total)
    render_flow(lines, summary)
    lines.extend(["### 🤖 Модели и роли по журналам сессий", "", "#### Топ моделей *(по запускам)*", ""])
    table(lines, MODEL_HEADER, ranked(summary, "models", total, 6))
    lines.extend(["#### Топ ролей субагентов *(по запускам)*", ""])
    table(lines, ROLE_HEADER, ranked(summary, "roles", total, 6))
    if summary.get("usage"):
        lines.extend(summary["usage"])
    else:
        lines.extend(["#### Расход токенов по журналам сессий", ""])
        table(lines, "Контрибьютор | Input | Cached (hit %) | Output | Всего | API-оценка | Покрытие / точность",
              token_rows(summary, profiles))
        lines.extend(["Покрытие — запуски с данными / все запуски. Для токенов достаточно Input или Output, для hit % нужны Input и Cached. "
                      "Знак `+` означает неполную оценку API.", ""])
    if summary.get("t3_delivery"):
        lines.extend(["<details><summary>Сбор T3 Code по участникам с 17.12.2026</summary>", "",
                      "Снимок можно передать отдельно или вместе с журналом. "
                      "В последнем столбце показана только попытка в завершённой сессии. "
                      "Отсутствие снимка не означает нулевой расход.", ""])
        table(lines, "Участник | Машин со снимком | Последний ход, UTC | Последняя попытка в журнале, UTC",
              summary["t3_delivery"])
        lines.extend(["</details>", ""])
    if summary["machines"]:
        lines.extend(["### 🖥️ Парк машин", ""])
        table(lines, "Машина | ОС / Arch | CPU / RAM | Unity-слоты | Статус", machine_rows(summary["machines"]))
    render_details(lines, summary, total, max_tasks)
    return "\n".join(lines)


def _atomic_write_text(target: Path, content: str) -> None:
    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent, delete=False, mode="w", encoding="utf-8"
        ) as fh:
            tmp_name = fh.name
            fh.write(content)
            fh.flush()
        try:
            os.chmod(tmp_name, stat.S_IMODE(target.stat().st_mode))
        except OSError:
            pass
        os.replace(tmp_name, target)
        tmp_name = None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def write_updates(root: Path, summary: dict) -> None:
    readme = root / "README.md"
    if not readme.exists():
        raise FileNotFoundError(f"README.md not found at {readme}")
    text = readme.read_text(encoding="utf-8")
    if START_MARKER not in text or END_MARKER not in text:
        raise ValueError("README.md is missing STATS:START / STATS:END markers")
    if text.index(START_MARKER) >= text.index(END_MARKER):
        raise ValueError("README.md has STATS:END before STATS:START")

    contrib_dir = root / "logs" / "contributors"
    contrib_dir.mkdir(parents=True, exist_ok=True)
    for handle, prof in summary["profiles"].items():
        if not session_store.safe_name(f"{handle}.json"):
            raise ValueError("Unsafe contributor filename")
        pfile = contrib_dir / f"{handle}.json"
        _atomic_write_text(pfile, json.dumps(prof, indent=2, ensure_ascii=False) + "\n")

    before, rest = text.split(START_MARKER, 1)
    _, after = rest.split(END_MARKER, 1)
    rendered = render_stats_markdown(summary)
    updated = f"{before}{START_MARKER}\n{rendered}\n{END_MARKER}{after}"
    _atomic_write_text(readme, updated)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Library Supervisor: aggregate session logs and update README.md.")
    parser.add_argument("--root", help="Repository root override.")
    parser.add_argument("--dry-run", action="store_true", help="Compute stats without writing files.")
    parser.add_argument("--check-links", action="store_true", help="Also verify local markdown links.")
    parser.add_argument("--published-only", action="store_true", help="Exclude worktree drafts from shared reports.")
    parser.add_argument("--refresh-gates", action="store_true", help="Read roadmap gate states from GitHub via gh.")
    args = parser.parse_args(argv)

    root = repo_root(args.root)
    summary, violations = aggregate(root, include_local=not args.published_only)
    if args.refresh_gates:
        summary["gates"] = load_gates(root, refresh=True, write=not args.dry_run)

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
