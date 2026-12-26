#!/usr/bin/env python3
"""Swarm statistics computed from session logs (schema v2, `swarm_events`).

No parallel accounting: events live in `logs/sessions/*.json`, tokens and cost
come from `tasks[].runs[]` of the same logs.  Works offline and
deterministically; `--github` optionally adds facts from GitHub via `gh`
(behind a replaceable `runner`).

Usage:
    python3 tools/session_stats.py events  [--logs DIR]
    python3 tools/session_stats.py metrics [--logs DIR] [--since ISO] [--github] [--markdown]
    python3 tools/session_stats.py frictions [--logs DIR] [--since YYYY-MM-DD] [--markdown]
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import math
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

if __package__:
    from . import session_store
else:
    import session_store

PARTS = ("claim_to_pr", "pr_to_review", "review_to_merge", "claim_to_merge")

Runner = Callable[[list], "tuple[int, str, str]"]


# --------------------------------------------------------------------------- helpers

def parse_iso(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def diff_sec(a: str | None, b: str | None) -> int | None:
    da, db = parse_iso(a), parse_iso(b)
    if da is None or db is None:
        return None
    return max(0, int((db - da).total_seconds()))


def median(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return int(round((ordered[mid - 1] + ordered[mid]) / 2))


def percentile(values: list[int], pct: float) -> int | None:
    """Nearest-rank percentile (deterministic, no interpolation)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def fmt_dur(sec: int | float | None) -> str:
    if sec is None:
        return "—"
    sec = int(sec)
    hours, rem = divmod(sec, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s" if secs else "0m"


# --------------------------------------------------------------------------- loading

def _session_files(logs: Path | None = None):
    if logs is not None:
        return session_store.snapshot_directory(logs)
    return session_store.snapshot(Path.cwd(), include_local=True, strict=True)


def canonicalize_handles(sessions: list[dict], preferred=()) -> None:
    """Resolve case variants before event deduplication and owner attribution."""
    counts = Counter()
    for session in sessions:
        if not isinstance(session.get("contributor"), str) or not session["contributor"]:
            session["contributor"] = "unknown"
        counts[session["contributor"]] += 1
        for event in session.get("swarm_events") or []:
            if not isinstance(event, dict):
                continue
            if not isinstance(event.get("actor"), str):
                event.pop("actor", None)
            elif event["actor"]:
                counts[event["actor"]] += 1
    names = {"unknown": "unknown"}
    for name in preferred:
        names.setdefault(name.casefold(), name)
    for name in sorted(counts, key=lambda h: (-counts[h], h.islower(), h)):
        names.setdefault(name.casefold(), name)
    for session in sessions:
        session["contributor"] = names[session["contributor"].casefold()]
        for event in session.get("swarm_events") or []:
            if isinstance(event, dict) and event.get("actor"):
                event["actor"] = names[event["actor"].casefold()]


def load_sessions(logs: Path | None = None) -> list[dict]:
    files = _session_files(logs)
    files.warn()
    sessions = [dict(entry.decode(), _file=entry.name) for entry in files]
    logs = logs if logs is not None else Path.cwd() / session_store.DIRECTORY
    canonicalize_handles(sessions, sorted(p.stem for p in (logs.parent / "contributors").glob("*.json")))
    return sessions


def collect_events(sessions: list[dict], since: str | None = None) -> list[dict]:
    """All `swarm_events` from all sessions, sorted by time (stable)."""
    since_dt = parse_iso(since) if since else None
    out: list[dict] = []
    seen: set[tuple] = set()
    for session in sessions:
        events = session.get("swarm_events")
        if not isinstance(events, list):
            continue
        for idx, ev in enumerate(events):
            if not isinstance(ev, dict) or parse_iso(ev.get("at")) is None:
                continue
            item = dict(ev)
            item.setdefault("actor", session.get("contributor"))
            # the same event can sit in several logs (e.g. a review written by both sides)
            dedup = (item.get("type"), item.get("at"), item.get("repo"), item.get("issue"),
                     item.get("pr"), item.get("actor"))
            if item.get("type") == "friction":  # несколько трений в одну секунду — разные события
                dedup += (json.dumps(item.get("details"), sort_keys=True, ensure_ascii=False),)
            if dedup in seen:
                continue
            seen.add(dedup)
            if not item.get("machine"):
                item["machine"] = session.get("machine")
            if since_dt and parse_iso(item["at"]) < since_dt:
                continue
            item["_session"] = session.get("session_id") or session.get("_file")
            item["_order"] = (session.get("_file", ""), idx)
            out.append(item)
    out.sort(key=lambda e: (parse_iso(e["at"]), e["_order"]))
    for item in out:
        item.pop("_order", None)
    return out


# --------------------------------------------------------------------------- metrics

def _pr_issue_map(events: list[dict]) -> dict[tuple, int]:
    """(repo, pr) -> queue issue number, from any event that carries both."""
    out: dict[tuple, int] = {}
    for ev in events:
        if ev.get("issue") is not None and ev.get("pr") is not None:
            out.setdefault((ev.get("repo") or "", ev["pr"]), ev["issue"])
    return out


def _task_key(ev: dict, pr_issue: dict[tuple, int] | None = None) -> tuple | None:
    """Queue issue number (independent of the event's repo: a PR in pig-game-base closes
    an issue in pig-game-development); without an issue, the (repo, pr) pair."""
    if ev.get("issue") is not None:
        return ("issue", ev["issue"])
    if ev.get("pr") is None:
        return None
    repo = ev.get("repo") or ""
    if pr_issue and (repo, ev["pr"]) in pr_issue:
        return ("issue", pr_issue[(repo, ev["pr"])])
    return ("pr", repo, ev["pr"])


def _label(key: tuple, repo: str = "") -> str:
    if key[0] == "pr":
        return f"{key[1]}!{key[2]}" if key[1] else f"!{key[2]}"
    return f"{repo}#{key[1]}" if repo else f"#{key[1]}"


def per_task(events: list[dict]) -> dict[tuple, dict]:
    tasks: dict[tuple, dict] = {}
    pr_issue = _pr_issue_map(events)
    for ev in events:
        key = _task_key(ev, pr_issue)
        if key is None:
            continue
        t = tasks.setdefault(key, {
            "key": key, "repo": ev.get("repo") or "", "pr_repo": None,
            "issue": key[1] if key[0] == "issue" else None, "task_id": None, "owner": None,
            "claim_at": None, "pr_open_at": None, "reviews_at": [], "merge_at": None,
            "prs": [], "returns": 0, "takeovers": 0, "lost_claims": 0,
            "needs_human": [], "unblock": [],
        })
        etype, at = ev.get("type"), ev["at"]
        if ev.get("task_id") and not t["task_id"]:
            t["task_id"] = ev["task_id"]
        if ev.get("pr") is not None:
            if ev["pr"] not in t["prs"]:
                t["prs"].append(ev["pr"])
            t["pr_repo"] = ev.get("repo") or t["pr_repo"]
        details = ev.get("details") if isinstance(ev.get("details"), dict) else {}
        if etype == "claim":
            if details.get("result") == "lost":
                t["lost_claims"] += 1
            elif t["claim_at"] is None:
                t["claim_at"] = at
                t["owner"] = ev.get("actor")
        elif etype == "pr_open" and t["pr_open_at"] is None:
            t["pr_open_at"] = at
        elif etype == "review":
            t["reviews_at"].append((at, ev.get("actor")))
        elif etype == "return":
            t["returns"] += 1
        elif etype == "takeover":
            t["takeovers"] += 1
            if ev.get("actor"):
                t["owner"] = ev["actor"]  # the one who took the task over finishes it
        elif etype == "merge" and t["merge_at"] is None:
            t["merge_at"] = at
            if t["owner"] is None:
                t["owner"] = ev.get("actor")
        elif etype == "needs_human":
            t["needs_human"].append(at)
        elif etype == "unblock":
            t["unblock"].append(at)

    for t in tasks.values():
        first_review = t["reviews_at"][0][0] if t["reviews_at"] else None
        merge_at = t["merge_at"]
        last_review = None
        for at, _ in t["reviews_at"]:
            if merge_at is None or parse_iso(at) <= parse_iso(merge_at):
                last_review = at
        t["claim_to_pr"] = diff_sec(t["claim_at"], t["pr_open_at"])
        t["pr_to_review"] = diff_sec(t["pr_open_at"], first_review)
        t["review_to_merge"] = diff_sec(last_review, merge_at)
        t["claim_to_merge"] = diff_sec(t["claim_at"], merge_at)
        t["merged"] = merge_at is not None
        t["label"] = _label(t["key"], t["repo"])
    return tasks


def _needs_human_ages(tasks: dict[tuple, dict]) -> list[int]:
    ages: list[int] = []
    for t in tasks.values():
        closers = sorted(t["unblock"], key=parse_iso)
        if t["merge_at"]:
            closers.append(t["merge_at"])
        for raised in t["needs_human"]:
            closed = next((c for c in sorted(closers, key=parse_iso) if parse_iso(c) >= parse_iso(raised)), None)
            age = diff_sec(raised, closed)
            if age is not None:
                ages.append(age)
    return ages


def _run_totals(sessions: list[dict]) -> dict[str, dict]:
    """tokens and cost per contributor from swarm sessions (tasks[].runs[])."""
    totals: dict[str, dict] = defaultdict(lambda: {"tokens": 0, "cost_usd": 0.0})
    for session in sessions:
        if not (session.get("swarm") or session.get("swarm_events")):
            continue
        handle = session.get("contributor") or "unknown"
        for task in session.get("tasks", []) or []:
            for run in task.get("runs", []) or []:
                tok = run.get("tokens") or {}
                totals[handle]["tokens"] += int(tok.get("input") or 0) + int(tok.get("output") or 0)
                totals[handle]["cost_usd"] += float(run.get("estimated_api_cost_usd") or 0.0)
    return totals


REAP_STALE_ACTIONS = {"label_stale", "return_to_ready", "delete_ref_closed_issue", "unlabel_stale_no_ref"}


def _stale_reaped(events: list[dict]) -> int:
    """Stale claims taken over or cleaned: `takeover` events plus stale-related actions inside `reap`."""
    total = 0
    for e in events:
        if e.get("type") == "takeover":
            total += 1
        elif e.get("type") == "reap":
            acts = (e.get("details") or {}).get("actions")
            if isinstance(acts, list):
                total += sum(1 for a in acts if isinstance(a, dict) and a.get("action") in REAP_STALE_ACTIONS)
    return total


def compute_metrics(events: list[dict], sessions: list[dict] | None = None) -> dict:
    sessions = sessions or []
    tasks = per_task(events)

    parts: dict[str, dict] = {}
    for part in PARTS:
        vals = [t[part] for t in tasks.values() if t[part] is not None]
        parts[part] = {"n": len(vals), "median_sec": median(vals), "p90_sec": percentile(vals, 90)}

    pr_keys = {(ev.get("repo") or "", ev["pr"]) for ev in events if ev.get("type") == "pr_open" and ev.get("pr") is not None}
    returned_prs = {(ev.get("repo") or "", ev["pr"]) for ev in events if ev.get("type") == "return" and ev.get("pr") is not None}
    prs_with_return = len(pr_keys & returned_prs) if pr_keys else 0
    tasks_with_return = sum(1 for t in tasks.values() if t["returns"] and (t["pr_open_at"] or t["prs"]))
    tasks_with_pr = sum(1 for t in tasks.values() if t["pr_open_at"])
    if pr_keys:
        return_share = prs_with_return / len(pr_keys)
    elif tasks_with_pr:
        return_share = tasks_with_return / tasks_with_pr
    else:
        return_share = None

    stops = [e for e in events if e.get("type") == "stop"]
    queue_depth = None
    if stops:
        d = stops[-1].get("details") or {}
        queue_depth = d.get("ready") if isinstance(d, dict) else None

    nh_events = [e for e in events if e.get("type") == "needs_human"]
    nh_ages = _needs_human_ages(tasks)
    merged = [t for t in tasks.values() if t["merged"]]
    merged_clean = [t for t in merged if not t["needs_human"]]

    swarm = {
        "events_total": len(events),
        "tasks_seen": len(tasks),
        "tasks_merged": len(merged),
        "parts": parts,
        "lost_races": sum(1 for e in events if e.get("type") == "claim" and (e.get("details") or {}).get("result") == "lost"),
        "stale_claims_reaped": _stale_reaped(events),
        "takeovers": sum(1 for e in events if e.get("type") == "takeover"),
        "returns": sum(1 for e in events if e.get("type") == "return"),
        "pr_return_share": None if return_share is None else round(return_share, 4),
        "queue_depth_last_stop": queue_depth,
        "needs_human": len(nh_events),
        "needs_human_age_median_sec": median(nh_ages),
        "needs_human_age_p90_sec": percentile(nh_ages, 90),
        "merged_without_needs_human_share": round(len(merged_clean) / len(merged), 4) if merged else None,
        "frictions_total": sum(1 for e in events if e.get("type") == "friction"
                               and not (isinstance(e.get("details"), dict) and e["details"].get("link") is True)),
        "frictions_repeat_without_task": sum(1 for r in compute_frictions(events) if r["needs_task"]),
        "frictions_recurred_after_link": sum(1 for r in compute_frictions(events) if r["recurred_after_link"]),
    }

    people: dict[str, dict] = {}

    def person(handle: str | None) -> dict:
        h = handle or "unknown"
        return people.setdefault(h, {
            "claims": 0, "merged_tasks": 0, "reviews": 0, "returns": 0, "takeovers": 0,
            "claim_to_merge_median_sec": None, "tokens_per_merged_task": None, "cost_usd_per_merged_task": None,
        })

    for ev in events:
        etype = ev.get("type")
        if etype == "claim" and (ev.get("details") or {}).get("result") != "lost":
            person(ev.get("actor"))["claims"] += 1
        elif etype == "review":
            person(ev.get("actor"))["reviews"] += 1
        elif etype == "takeover":
            person(ev.get("actor"))["takeovers"] += 1
    c2m: dict[str, list[int]] = defaultdict(list)
    for t in tasks.values():
        if t["returns"]:
            person(t["owner"])["returns"] += t["returns"]  # returns received on own tasks
        if t["merged"]:
            person(t["owner"])["merged_tasks"] += 1
            if t["claim_to_merge"] is not None:
                c2m[t["owner"] or "unknown"].append(t["claim_to_merge"])
    totals = _run_totals(sessions)
    for handle, p in people.items():
        p["claim_to_merge_median_sec"] = median(c2m.get(handle, []))
        if p["merged_tasks"] and handle in totals:
            p["tokens_per_merged_task"] = round(totals[handle]["tokens"] / p["merged_tasks"])
            p["cost_usd_per_merged_task"] = round(totals[handle]["cost_usd"] / p["merged_tasks"], 4)

    task_rows = [
        {k: t[k] for k in ("label", "task_id", "owner", "claim_to_pr", "pr_to_review", "review_to_merge",
                           "claim_to_merge", "returns", "takeovers", "merged")}
        for _, t in sorted(tasks.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    ]
    return {"swarm": swarm, "participants": dict(sorted(people.items())), "tasks": task_rows,
            "_task_index": tasks}


# --------------------------------------------------------------------------- frictions

def _num(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def compute_frictions(events: list[dict]) -> list[dict]:
    """События `friction`, сгруппированные по (kind, where).

    События-привязки (`details.link: true`) в `count`, сессии и `cost_min` не входят:
    они только дают группе `issue` (берётся из самого позднего события группы с `issue`).
    `repeat` — обычные трения в не меньше чем двух разных сессиях;
    `needs_task` — `repeat` и у группы нет `issue`;
    `recurred_after_link` — у группы есть `issue`, и самое позднее обычное трение
    произошло позже самого позднего события с `issue` (надо проверить, открыта ли задача).
    """
    groups: dict[tuple, dict] = {}
    for ev in events:
        if ev.get("type") != "friction":
            continue
        d = ev.get("details")
        if not isinstance(d, dict) or not d.get("kind") or not d.get("where"):
            continue
        at = ev.get("at") or ""
        g = groups.setdefault((d["kind"], d["where"]), {
            "kind": d["kind"], "where": d["where"], "count": 0, "sessions": set(), "cost_min": 0.0,
            "last_what": None, "last_fix": None, "issue": None, "last_at": None,
            "_issue_at": None, "_plain_at": None,
        })
        if d.get("issue") is not None and (g["_issue_at"] is None or at >= g["_issue_at"]):
            g["issue"], g["_issue_at"] = d["issue"], at
        if d.get("link") is True:
            continue
        g["count"] += 1
        g["sessions"].add(ev.get("_session"))
        g["cost_min"] += _num(d.get("cost_min"))
        g["last_what"] = d.get("what") or g["last_what"]
        g["last_fix"] = d.get("fix") or g["last_fix"]
        g["last_at"] = ev.get("at")
        if g["_plain_at"] is None or at >= g["_plain_at"]:
            g["_plain_at"] = at
    rows = []
    for g in groups.values():
        if not g["count"]:
            continue  # одни привязки без самих трений — нечего показывать
        repeat = len(g["sessions"]) >= 2
        cost = g["cost_min"]
        recurred = g["issue"] is not None and g["_plain_at"] > g["_issue_at"]
        row = {k: v for k, v in g.items() if not k.startswith("_")}
        rows.append({**row, "sessions": len(g["sessions"]), "cost_min": int(cost) if cost == int(cost) else cost,
                     "repeat": repeat, "needs_task": repeat and g["issue"] is None,
                     "recurred_after_link": recurred})
    rows.sort(key=lambda r: (not r["needs_task"], not r["recurred_after_link"], -r["count"],
                             -_num(r["cost_min"]), r["kind"], r["where"]))
    return rows


def render_frictions_markdown(rows: list[dict]) -> str:
    lines = ["## Рой: трения", "",
             "| Тип | Где | Раз | Сессий | Минут | Повтор | Нужна задача | Повтор после привязки | Задача | Что | Исправление |",
             "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- |"]
    for r in rows:
        lines.append(
            f"| {r['kind']} | `{r['where']}` | {r['count']} | {r['sessions']} | {r['cost_min']} | "
            f"{'да' if r['repeat'] else 'нет'} | {'да' if r['needs_task'] else 'нет'} | "
            f"{'да' if r['recurred_after_link'] else 'нет'} | "
            f"{'#' + str(r['issue']) if r['issue'] is not None else '—'} | "
            f"{_cell(r['last_what'])} | {_cell(r['last_fix'])} |")
    if not rows:
        lines.append("| — | — | — | — | — | — | — | — | — | — | — |")
    return "\n".join(lines)


def _cell(value: Any, limit: int = 80) -> str:
    text = "—" if not value else str(value).replace("|", "\\|").replace("\n", " ")
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


# --------------------------------------------------------------------------- GitHub

def default_runner(args: list) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    except FileNotFoundError:
        return 127, "", "gh not found in PATH"
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _gh_json(runner: Runner, args: list) -> Any:
    rc, out, err = runner(args)
    if rc != 0:
        raise RuntimeError(f"gh {' '.join(map(str, args[:3]))}: {err.strip() or rc}")
    return json.loads(out or "null")


def github_facts(tasks: dict[tuple, dict], runner: Runner | None = None) -> dict[str, dict]:
    """Facts from GitHub per task with a PR: first branch commit, checks done, merge."""
    runner = runner or default_runner
    facts: dict[str, dict] = {}
    for t in tasks.values():
        repo = t.get("pr_repo") or ""
        if not t["prs"] or not repo:
            continue
        pr = t["prs"][-1]
        rec: dict[str, Any] = {"pr": pr, "first_commit_at": None, "checks_completed_at": None,
                               "merged_at": None, "first_commit_to_merge_sec": None, "error": None}
        try:
            info = _gh_json(runner, ["api", f"repos/{repo}/pulls/{pr}"])
            rec["merged_at"] = (info or {}).get("merged_at")
            head_sha = ((info or {}).get("head") or {}).get("sha")
            commits = _gh_json(runner, ["api", f"repos/{repo}/pulls/{pr}/commits", "--paginate"]) or []
            dates = [((c.get("commit") or {}).get("committer") or {}).get("date") for c in commits]
            dates = [d for d in dates if parse_iso(d)]
            rec["first_commit_at"] = min(dates, key=parse_iso) if dates else None
            if head_sha:
                runs = _gh_json(runner, ["api", f"repos/{repo}/commits/{head_sha}/check-runs"]) or {}
                done = [r.get("completed_at") for r in runs.get("check_runs", []) if parse_iso(r.get("completed_at"))]
                rec["checks_completed_at"] = max(done, key=parse_iso) if done else None
            rec["first_commit_to_merge_sec"] = diff_sec(rec["first_commit_at"], rec["merged_at"])
        except (RuntimeError, json.JSONDecodeError, AttributeError) as exc:
            rec["error"] = str(exc)
        facts[t["label"]] = rec
    return facts


# --------------------------------------------------------------------------- rendering

def render_markdown(result: dict) -> str:
    sw = result["swarm"]
    lines = ["## Рой: метрики", "", "| Часть | n | Медиана | p90 |", "| :--- | :---: | :---: | :---: |"]
    names = {"claim_to_pr": "claim → PR открыт", "pr_to_review": "PR → первое ревью",
             "review_to_merge": "ревью → слияние", "claim_to_merge": "claim → слияние"}
    for part in PARTS:
        p = sw["parts"][part]
        lines.append(f"| {names[part]} | {p['n']} | {fmt_dur(p['median_sec'])} | {fmt_dur(p['p90_sec'])} |")
    share = sw["pr_return_share"]
    clean = sw["merged_without_needs_human_share"]
    lines += [
        "",
        f"- Событий: {sw['events_total']}, задач: {sw['tasks_seen']}, слито: {sw['tasks_merged']}",
        f"- Проиграно гонок: {sw['lost_races']}; перехватов: {sw['takeovers']}; зависших клеймов (reap): {sw['stale_claims_reaped']}",
        f"- Доля PR с возвратом: {'—' if share is None else f'{share:.0%}'}; возвратов: {sw['returns']}",
        f"- Глубина очереди (последний stop): {'—' if sw['queue_depth_last_stop'] is None else sw['queue_depth_last_stop']}",
        f"- needs_human: {sw['needs_human']} (возраст: медиана {fmt_dur(sw['needs_human_age_median_sec'])}, p90 {fmt_dur(sw['needs_human_age_p90_sec'])}); "
        f"слито без needs_human: {'—' if clean is None else f'{clean:.0%}'}",
        f"- Трений: {sw['frictions_total']}; повторных без задачи: {sw['frictions_repeat_without_task']}; "
        f"повторились после привязки: {sw['frictions_recurred_after_link']}",
        "",
        "| Участник | Клеймы | Слито | Ревью | Возвраты | Перехваты | claim → слияние | Токенов/задачу | API-$/задачу |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for handle, p in result["participants"].items():
        lines.append(participant_row(handle, p))
    if not result["participants"]:
        lines.append("| — | — | — | — | — | — | — | — | — |")
    gh = result.get("github")
    if gh:
        lines += ["", "| Задача | PR | Первый коммит | Проверки завершены | Слияние | Первый коммит → слияние |",
                  "| :--- | :---: | :---: | :---: | :---: | :---: |"]
        for label, r in gh.items():
            lines.append(f"| {label} | {r['pr']} | {r['first_commit_at'] or '—'} | {r['checks_completed_at'] or '—'} | "
                         f"{r['merged_at'] or '—'} | {fmt_dur(r['first_commit_to_merge_sec'])} |")
    return "\n".join(lines)


def participant_row(handle: str, p: dict) -> str:
    tok = "—" if p["tokens_per_merged_task"] is None else f"{p['tokens_per_merged_task']:,}".replace(",", " ")
    cost = "—" if p["cost_usd_per_merged_task"] is None else f"${p['cost_usd_per_merged_task']:.2f}"
    return (f"| `{handle}` | {p['claims']} | {p['merged_tasks']} | {p['reviews']} | {p['returns']} | "
            f"{p['takeovers']} | {fmt_dur(p['claim_to_merge_median_sec'])} | {tok} | {cost} |")


def build(logs: Path | None = None, since: str | None = None, github: bool = False, runner: Runner | None = None) -> dict:
    sessions = load_sessions(logs)
    events = collect_events(sessions, since)
    result = compute_metrics(events, sessions)
    index = result.pop("_task_index")
    if github:
        result["github"] = github_facts(index, runner)
    return result


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Swarm statistics from session logs.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_ev = sub.add_parser("events", help="All swarm events from all logs, sorted by time.")
    p_ev.add_argument("--logs", type=Path, help="Read only this directory, without Git")
    p_ev.add_argument("--since", default=None)
    p_m = sub.add_parser("metrics", help="Swarm metrics per task, per swarm, per participant.")
    p_m.add_argument("--logs", type=Path, help="Read only this directory, without Git")
    p_m.add_argument("--since", default=None)
    p_m.add_argument("--github", action="store_true", help="Add facts from GitHub via gh (needs network).")
    p_m.add_argument("--markdown", action="store_true", help="Print a Markdown table instead of JSON.")
    p_f = sub.add_parser("frictions", help="Friction events grouped by (kind, where).")
    p_f.add_argument("--logs", type=Path, help="Read only this directory, without Git")
    p_f.add_argument("--since", default=None, help="YYYY-MM-DD (or ISO time).")
    p_f.add_argument("--markdown", action="store_true", help="Print a Markdown table instead of JSON.")
    args = parser.parse_args(argv)

    if args.since and parse_iso(args.since) is None:
        print(json.dumps({"error": f"invalid --since: {args.since!r}"}), file=sys.stderr)
        return 2
    logs = args.logs
    if args.cmd == "events":
        events = collect_events(load_sessions(logs), args.since)
        print(json.dumps(events, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "frictions":
        rows = compute_frictions(collect_events(load_sessions(logs), args.since))
        print(render_frictions_markdown(rows) if args.markdown else json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    result = build(logs, args.since, args.github)
    if args.markdown:
        print(render_markdown(result))
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
