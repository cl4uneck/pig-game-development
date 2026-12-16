from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from collections import Counter, defaultdict
from datetime import timedelta

from ..activation import classify_task_observation
from ..constants import now_utc, parse_utc, to_local_tz
from . import (counts, distribution, duration, group, items, merge_intervals, nearest_rank,
               numeric, overlay, ratio, seconds, select, total)

DONE = {"completed", "closed", "done", "merged", "main_verified"}
TERMINAL = DONE | {"cancelled", "canceled", "abandoned"}
STAGES = "created ready assigned started implemented checks pr review rework merged main_verified".split()
PAIRS = dict(queue=("ready", "assigned"), review=("review", "reviewed"),
             blocked=("blocked", "unblocked"), rework=("rework", "reworked"),
             ci_wait=("checks", "checks_finished"), peer_wait=("peer_wait", "peer_ready"),
             human_wait=("human_wait", "human_decision"), active=("started", "finished"))
ALIASES = dict(in_progress="started", active="started", impl="implemented", pr_opened="pr",
               checks_started="checks", review_started="review", rework_started="rework",
               review_finished="reviewed", rework_finished="reworked", completed="done",
               closed="done", main_check="main_verified")


def _task(rows, runs, start, cutoff):
    task = overlay(rows)
    intervals = defaultdict(list)
    opened = {}
    history = []
    for e in rows:
        state = e.get("action") or e.get("status")
        stamp = e.get("occurred_at")
        if e.get("source_id") == "github_issues":
            # Only timeline events date transitions. updated_at may just be a comment.
            if not e.get("action"):
                continue
            if state == "closed":
                task["done_at"] = stamp
        stage = ALIASES.get(state, state)
        if stage and stamp:
            history.append((stamp, state))
            task.setdefault(stage + "_at", stamp)
        for alias, name in ALIASES.items():
            if e.get(alias + "_at"):
                task.setdefault(name + "_at", e[alias + "_at"])
        for name, (a, b) in PAIRS.items():
            if stage == a:
                opened.setdefault(name, stamp)
            if stage == b and name in opened:
                intervals[name].append((opened.pop(name), stamp))
            for pair in e.get(name + "_intervals", []):
                intervals[name].append((pair.get("started_at") or pair.get("start"),
                                        pair.get("finished_at") or pair.get("end"))
                                       if isinstance(pair, dict) else tuple(pair))
    if runs:
        work = [(e.get("started_at"), e.get("finished_at")) for e in runs]
        intervals["active"].extend((a, b) for a, b in work if a and b)
        starts = [a for a, _ in work if a]
        if starts:
            task.setdefault("started_at", min(starts, key=parse_utc))
    done = task.get("done_at") or task.get("merged_at")
    if task.get("status") == "closed" and task.get("closed_at"):
        done = task["closed_at"]
    if task.get("status") in DONE and not done:
        done = task.get("closed_at") or task.get("occurred_at")
    for name, stamp in opened.items():
        if name == "active" or not stamp or intervals[name]:
            continue
        if name == "blocked" and task.get("status") == "blocked":
            intervals[name].append((stamp, cutoff))
    if task.get("status") not in DONE:
        done = None
    created = task.get("created_at")
    observation = classify_task_observation(created, done, start)
    if start and task.get("started_at") and parse_utc(task["started_at"]) < parse_utc(start):
        observation = "incomplete_pre_activation"
    times = {}
    for name, (a, b) in PAIRS.items():
        if not intervals[name]:
            intervals[name].append((task.get(a + "_at"), task.get(b + "_at")))
        times[name] = duration(intervals[name])
    times["effort"] = total(seconds(a, b) for a, b in intervals["active"] if a and b)
    if runs:
        times["effort"] = total(e.get("active_time_sec", seconds(e.get("started_at"), e.get("finished_at")))
                                for e in runs)
    times["waiting"] = duration(pair for k in ("queue", "blocked", "ci_wait", "peer_wait", "human_wait")
                                for pair in intervals[k])
    verified = task.get("main_verified_at")
    times.update(elapsed=seconds(created, verified or done or cutoff),
                 main_verification=seconds(task.get("merged_at"), verified),
                 lead_time=seconds(created, verified) if observation == "full" else None,
                 cycle_time=seconds(task.get("started_at"), done) if observation == "full" else None)
    for a, b in zip(STAGES, STAGES[1:]):
        times[a + "_to_" + b] = seconds(task.get(a + "_at"), task.get(b + "_at"))
    attempts = {e.get("attempt_id", e.get("attempt")) for e in rows+runs
                if e.get("attempt_id", e.get("attempt")) is not None}
    task["history"] = history
    task.update(observation=observation, times=times, done_at=done,
                attempts=task.get("attempt_count", len(attempts) or len(runs) or None),
                human_intervention=any(e.get("human_intervention") or e.get("action") == "human_intervention"
                                       for e in rows + runs))
    return task


def _daily(tasks, cutoff, tz, milestone=False):
    def day(stamp):
        return to_local_tz(stamp, tz).date()
    changes = defaultdict(Counter)
    for t in tasks:
        created = (t.get("milestone_added_at") if milestone else None) or t.get("created_at")
        if not created:
            continue
        changes[day(created)]["total"] += 1
        closed = False
        for at, status in t["history"]:
            if status in DONE and not closed:
                changes[max(day(created), day(at))]["completed"] += 1
                closed = True
            elif status=="reopened" and closed:
                changes[max(day(created), day(at))]["completed"] -= 1
                closed = False
        if t.get("done_at") and not closed:
            changes[max(day(created), day(t["done_at"]))]["completed"] += 1
        removed = t.get("milestone_removed_at") if milestone else t.get("cancelled_at") or t.get("abandoned_at")
        if removed:
            changes[day(removed)]["total"] -= 1
            if t.get("done_at"):
                changes[day(removed)]["completed"] -= 1
    data = []
    if changes:
        d, state = min(changes), Counter()
        while d <= day(cutoff):
            state.update(changes.get(d, {}))
            n, c = state["total"], state["completed"]
            data.append(dict(date=d.isoformat(), total=n, completed=c, remaining=n-c, progress=ratio(c, n)))
            d += timedelta(days=1)
    return data


def _critical_path(tasks):
    graph = {}
    for t in tasks:
        if t.get("status") in TERMINAL:
            continue
        deps = []
        for d in items(t.get("dependencies", t.get("depends_on"))):
            if isinstance(d, dict):
                if d.get("resolved"):
                    continue
                d = d.get("task_key") or d.get("task_id") or d.get("issue_id")
            if d is not None:
                deps.append(str(d) if "#" in str(d).lstrip("#") else t["repository_id"]+"#"+str(d).lstrip("#"))
        graph[t["task_key"]] = deps
    done = {t["task_key"] for t in tasks if t.get("status") in TERMINAL}
    paths = {}
    def walk(key, visiting):
        if key in visiting or key in done:
            return []
        if key not in paths:
            sub = max((walk(d, visiting | {key}) for d in graph.get(key, [])), key=len, default=[])
            paths[key] = [key, *sub]
        return paths[key]
    longest = max((walk(k, set()) for k in graph), key=len, default=[])
    return [dict(task_key=a, depends_on=b) for a,b in zip(longest,longest[1:])]


def _milestone(tasks, cutoff, tz):
    daily = _daily(tasks, cutoff, tz, True)
    current = [t for t in tasks if not t.get("milestone_removed_at")]
    done = [t for t in current if t.get("status") in DONE]
    unknown = any(t.get("unknown_at_cutoff") for t in current)
    n, c = len(current), None if unknown else len(done)
    remaining = None if unknown else n - c
    def effort(rows):
        return total(t.get("estimated_effort", t.get("estimate")) for t in rows)
    estimates = effort(current)
    completed_effort = effort(done) if done else (0 if estimates is not None else None)
    if unknown:
        completed_effort = None
    velocity = ratio(c, len(daily))
    # Rolling seven-day windows keep zero-throughput days in the sample.
    rates = [(b["completed"] - a["completed"]) / 7 for a, b in zip(daily, daily[7:])]
    enough = not unknown and len(rates) >= 7 and c >= 5 and nearest_rank(rates, 10) > 0
    forecast = dict(method="remaining / rolling 7-day throughput (p90, p50, p10)", unit="days",
                    sample_size=len(rates), sufficient_data=enough,
                    **{k: (n-c) / nearest_rank(rates, p) if enough else None
                       for k, p in (("low", 90), ("p50", 50), ("high", 10))})
    starts = [t["milestone_started_at"] for t in tasks if t.get("milestone_started_at")]
    baseline = daily[0]["total"] if daily else None
    if starts:
        stamp = min(starts, key=parse_utc)
        joined = [t.get("milestone_added_at") or t.get("created_at") for t in tasks]
        baseline = sum(parse_utc(at)<=parse_utc(stamp) for at in joined) if all(joined) else None
    critical = _critical_path(current)
    removed = len(tasks)-n
    missing_history = unknown or any(t.get("timeline_status") == "unavailable" for t in tasks)
    return dict(total=n, completed=c, remaining=remaining, progress=ratio(c, n), estimated_effort=estimates,
                completed_effort=completed_effort, weighted_progress=ratio(completed_effort, estimates),
                remaining_effort=estimates-completed_effort if estimates is not None and completed_effort is not None else None,
                scope_change=n-baseline if baseline is not None else None, added=len(tasks)-baseline if baseline is not None else None,
                removed=removed, critical=critical, velocity=velocity,
                blockers=sum(t.get("status") == "blocked" for t in current),
                burnup=None if missing_history else daily,
                burndown=None if missing_history else [dict(date=x["date"], remaining=x["remaining"]) for x in daily],
                forecast=None if missing_history else forecast)


def _lifecycle(events, records):
    """Join only scoped task and PR identifiers and a verified merge SHA."""
    from .incidents import _main, outcome
    prs = group(select(events, "pr_event"), "repository_id", "task_key")
    reviews = group(select(events, "review_event"), "repository_id", "pr_id")
    green = group([e for e in select(events, "ci_workflow_run") if _main(e) and outcome(e)=="success"],
                  "repository_id", "commit_sha")
    for (repo, key), rows in group(records, "repository_id", "task_key").items():
        task = dict(rows[-1])
        for pr in prs[repo, key]:
            if pr.get("created_at"):
                task.setdefault("pr_at", pr["created_at"])
            if pr.get("merged_at"):
                task.setdefault("merged_at", pr["merged_at"])
            sha = pr.get("merge_commit_sha")
            if sha:
                task.setdefault("merge_commit_sha", sha)
            for review in reviews[repo, pr.get("pr_id")]:
                if review.get("started_at") and review.get("submitted_at"):
                    task.setdefault("review_intervals", [])
                    task["review_intervals"] = [*task["review_intervals"], (review["started_at"], review["submitted_at"])]
        sha = task.get("merge_commit_sha") or task.get("commit_sha")
        if sha and task.get("merged_at"):
            passes = [run.get("completed_at") or run.get("finished_at") or run["occurred_at"] for run in green[repo, sha]]
            verified = [at for at in passes if seconds(task["merged_at"], at) is not None]
            if verified:
                task.setdefault("main_verified_at", min(verified, key=parse_utc))
        yield [*rows[:-1], task]


def compute_progress(events, effective_start=None, cutoff=None, tz_name="Europe/Kyiv"):
    cutoff = cutoff or now_utc()
    records = select(events, "task_event")
    runs = [overlay(rs) for (_, _, rid),rs in group(select(events, "agent_run"), "repository_id",
                                                    "task_key", "run_id").items() if rid is not None]
    by_task = group(runs, "task_key")
    if effective_start is None:
        effective_start = min((e["occurred_at"] for e in events if e.get("occurred_at")), default=None)
    tasks = [_task(rows, by_task[rows[0]["task_key"]], effective_start, cutoff)
             for rows in _lifecycle(events, records) if rows[0].get("task_key")]
    statuses = Counter(t.get("status") for t in tasks)
    open_tasks = [t for t in tasks if t.get("status") not in TERMINAL]
    ages = Counter()
    overdue = 0
    for t in open_tasks:
        age = seconds(t.get("created_at"), cutoff)
        if age is not None:
            ages[next((f"<{d}d" for d in (1, 7, 14, 30) if age < d*86400), "30d+")] += 1
        overdue += bool(t.get("overdue_dependencies") or any(
            isinstance(dep, dict) and not dep.get("resolved") and dep.get("due_at")
            and parse_utc(dep["due_at"]) < parse_utc(cutoff) for dep in items(t.get("dependencies"))))
    backlog = _daily(tasks, cutoff, tz_name)
    completed = None if any(t.get("unknown_at_cutoff") for t in tasks) else sum(statuses[s] for s in DONE)
    attempts = [t["attempts"] for t in tasks if t["attempts"] is not None]
    attempts_without_task_record = [len(rs) for k, rs in by_task.items() if k and
                                    k not in {t["task_key"] for t in tasks}]
    attempts.extend(attempts_without_task_record)
    stats = dict(unique_tasks=len(tasks), records=len(records), agent_runs=len(group(runs, "repository_id", "task_key", "run_id")),
                 attempts=total(attempts), retries=total(a-1 for a in attempts),
                 created=sum(bool(t.get("created_at")) and (not effective_start or
                             parse_utc(t["created_at"]) >= parse_utc(effective_start)) for t in tasks),
                 completed=completed, active=sum(statuses[s] for s in ("started", "active", "in_progress")),
                 blocked=statuses["blocked"], cancelled=statuses["cancelled"]+statuses["canceled"],
                 reopened=sum(any(state == "reopened" for _, state in t["history"]) for t in tasks),
                 abandoned=statuses["abandoned"], backlog=backlog if completed is not None else None,
                 distribution={k: counts(tasks, k) for k in ("task_type", "complexity", "area", "module")},
                 age=dict(ages), overdue_dependencies=overdue,
                 requirements_changes=sum(e.get("action") in ("requirements_changed", "requirement_change") for e in records),
                 human_intervention=sum(t["human_intervention"] for t in tasks))
    if not tasks:
        for k in stats.keys() - {"agent_runs", "attempts", "retries"}:
            stats[k] = None
    elif not any(t.get("created_at") for t in tasks):
        stats.update(created=None, age=None, backlog=None)
    if any(t.get("timeline_status") == "unavailable" for t in tasks):
        stats.update(reopened=None, backlog=None)
    names = list(PAIRS) + "effort waiting elapsed main_verification lead_time cycle_time".split()
    names += [a+"_to_"+b for a, b in zip(STAGES, STAGES[1:])]
    times = {k: distribution(t["times"][k] for t in tasks) for k in names}
    times.update(throughput=ratio(completed, len(backlog)), wip=sum(bool(t.get("started_at")) for t in open_tasks) if tasks else None)
    work = [(e.get("started_at"), e.get("finished_at")) for e in runs]
    merged = merge_intervals(work)
    times.update(active_time_sec=duration(work), parallel_sum_sec=total(seconds(a,b) for a,b in work),
                 calendar_time_sec=seconds(merged[0][0], merged[-1][1]) if merged else None)
    milestones = {str(k): _milestone(v, cutoff, tz_name) for k, v in group(tasks, "milestone_id").items() if k}
    return dict(tasks=stats, time=times, milestones=milestones, observations=[
        dict(task_key=t["task_key"], observation=t["observation"], times=t["times"]) for t in tasks])
