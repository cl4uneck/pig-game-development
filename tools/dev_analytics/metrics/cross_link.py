from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from collections import defaultdict
from decimal import Decimal
import re

from ..activation import effective_metric_start
from ..constants import DEV_REPO_ID, MECHANIC_IDS, format_utc, parse_utc
from . import group, items, numeric, seconds, select


def activation_info(metric, activation_state, sources_state):
    start, missing = effective_metric_start(metric, activation_state, sources_state)
    return dict(status="active" if start else "awaiting_activation",
                label="Активна" if start else "Ожидает активации", missing_sources=missing,
                effective_metric_start=format_utc(start) if start else None)


def _link(value, source, inferred=False):
    return dict(value=value, source=source, link_status="missing" if value in (None, "", []) else
                "inferred" if inferred else "confirmed")


def _matches(manifest, repo, task, prs, commits):
    if task in items(manifest.get("linked_tasks")):
        return "linked_tasks"
    for p in items(manifest.get("linked_prs")):
        if isinstance(p, dict) and p.get("repository_id", p.get("repo")) == repo and str(
                p.get("pr_id", p.get("number"))) in prs:
            return "linked_prs"
    if commits.intersection(items(manifest["repo_commits"].get(repo))):
        return "repo_commits"


def _resolve_signal(signal, builds):
    bid = signal.get("build_id")
    version = signal.get("game_version") or signal.get("gameVersion")
    if bid:
        return (bid, "build_id") if bid in builds else (None, None)
    if version:
        if not isinstance(version, str) or not re.fullmatch("[0-9a-fA-F]{40}", version):
            return None, None
        matches = [key for key, m in builds.items()
                   if str(m["repo_commits"].get(DEV_REPO_ID, "")).lower() == version.lower()]
        return (matches[0], "repo_commits") if len(matches) == 1 else (None, None)
    milestone, at = signal.get("milestone_id"), signal.get("occurred_at")
    if not milestone or not at:
        return None, None
    matches = []
    for key, m in builds.items():
        if m.get("milestone_id") != milestone:
            continue
        start = m.get("window_start") or m.get("created_at")
        end = m.get("window_end") or m.get("verified_at")
        try:
            if start and end and parse_utc(start) <= parse_utc(at) < parse_utc(end):
                matches.append(key)
        except (ValueError, OverflowError):
            continue
    return (matches[0], "milestone_window") if len(matches) == 1 else (None, None)


def compute_cross_analytics(events, ledger, manifests=None):
    # Validated manifests own the build ID. Events can supply builds not yet in the directory.
    builds = {}
    for m in [*(manifests or []), *select(events, "build_manifest")]:
        bid = m.get("build_id")
        if bid and bid not in builds:
            commits = m.get("repo_commits") or m.get("commits")
            builds[bid] = dict(m, repo_commits=commits if isinstance(commits, dict) else {})
    signals = []
    by_build = defaultdict(list)
    unresolved = False
    for signal in select(events, "playtest_signal"):
        bid, source = _resolve_signal(signal, builds)
        if bid is None:
            unresolved = True
            continue
        row = dict(signal, build_id=bid, link_source=source,
                   accuracy="estimated" if source == "milestone_window" else "exact")
        signals.append(row)
        by_build[bid].append(row)
    by_task = group(events, "repository_id", "task_key")
    direct, shared, unknown, unique = defaultdict(Decimal), Decimal(0), Decimal(0), Decimal(0)
    links, seen = [], set()
    costs = {k: defaultdict(Decimal) for k in ("module", "milestone_id", "defect_id")}
    lead, fixes, rework = {}, set(), defaultdict(set)
    missing = 0
    by_pr = group([e for e in events if e.get("pr_id") is not None], "repository_id", "pr_id")
    by_pr = {(repo,str(pr)): rows for (repo, pr),rows in by_pr.items()}
    for run in ledger:
        repo, key, rid = run.get("repository_id"), run.get("task_key"), run.get("run_id")
        if not repo or not rid or (repo, key, rid) in seen:
            continue
        seen.add((repo, key, rid))
        rows = by_task[repo, key] if key else [run]
        prs = {str(e["pr_id"]) for e in rows if e.get("pr_id") is not None}
        related = [e for pr in prs for e in by_pr.get((repo, pr), [])]
        commits = {e[k] for e in rows+related for k in ("commit_sha", "merge_commit_sha") if e.get(k)}
        matches = {bid: source for bid, m in builds.items() if (source := _matches(m, repo, key, prs, commits))}
        explicit = {mid for e in rows+related for mid in items(e.get("mechanic_ids") or e.get("mechanic_id"))
                    if mid in MECHANIC_IDS}
        inferred = {mid for bid in matches for mid in items(builds[bid].get("mechanic_ids")) if mid in MECHANIC_IDS}
        mechanics = explicit or inferred
        price = run.get("api_equivalent")
        if numeric(price):
            value = Decimal(str(price))
            unique += value
            if len(mechanics)==1:
                direct[next(iter(mechanics))] += value
            elif mechanics:
                shared += value
            else:
                unknown += value
            for field, bucket in costs.items():
                values = {e[field] for e in rows if e.get(field) and
                          (field!="defect_id" or e.get("link_status")=="confirmed")}
                if len(values)==1:
                    bucket[str(next(iter(values)))] += value
        else:
            missing += 1
        for e in rows:
            if e.get("decision_id") and e.get("corrective") and key:
                rework[str(e["decision_id"])].add(key)
        linked = []
        for bid, source in matches.items():
            m = builds[bid]
            version = m.get("game_version")
            evidence = [s for s in by_build[bid]
                        if not s.get("mechanic_id") or s.get("mechanic_id") in mechanics]
            linked.append(dict(build=_link(bid, source), game_version=_link(version, "build_manifest"),
                               playtest_signal=[dict(_link(s.get("signal"), s["link_source"],
                                                         s["accuracy"] == "estimated"),
                                                     accuracy=s["accuracy"]) for s in evidence]
                               or [_link(None, "playtest_signal")]))
            if any(s.get("fix_verified") and s["accuracy"] == "exact" for s in evidence):
                fixes.add(key)
            for mid in mechanics:
                for e in select(rows, "task_event"):
                    elapsed = seconds(e.get("created_at"), m.get("verified_at"))
                    if elapsed is not None:
                        lead[mid] = min(lead.get(mid, elapsed), elapsed)
        links.append(dict(task=_link(key, "task_key"), run=_link(rid, "agent_run"),
                          contributor=_link(run.get("contributor"), "agent_run"), model=_link(run.get("model"), "agent_run"),
                          cost=_link(price, "api_equivalent"), pr=_link(sorted(prs), "pr_id"),
                          commit=_link(sorted(commits), "commit_sha"), build_manifest=_link(linked, "manifest"),
                          mechanics=_link(sorted(mechanics), "task" if explicit else "manifest", not explicit)))
    direct_total = sum(direct.values(), Decimal(0))
    if direct_total+shared+unknown != unique:
        raise ArithmeticError("Mechanic allocation mismatch")
    known = len(seen)>missing
    def amount(value):
        return float(value) if known else None
    def delta(key):
        return [dict(build_id=s.get("build_id"), mechanic_id=s.get("mechanic_id"),
                     accuracy=s["accuracy"], delta=s[key]-s["baseline_"+key]) for s in signals if s.get("build_id") in builds
                and numeric(s.get(key)) and numeric(s.get("baseline_"+key))]
    return dict(links=links, manifest_gap=not builds or any(
                x["build_manifest"]["link_status"]=="missing" for x in links)
                or unresolved,
                estimated_regression=any(s.get("regression") and s["accuracy"] == "estimated" for s in signals),
                unique_total=amount(unique), direct=amount(direct_total), missing_cost_runs=missing,
                mechanic_cost={k: float(v) for k,v in direct.items()}, invariant_ok=True if known else None,
                shared_multi_mechanic_cost=amount(shared), shared_cost=amount(shared),
                unattributed_mechanic_cost=amount(unknown), mechanic_lead_time=lead,
                confirmed_fixes=sorted(k for k in fixes if k), balance_delta=delta("win_rate"),
                build_stability_delta=delta("crash_free_fraction"),
                performance_regression=[s["build_id"] for s in signals if s.get("regression") and s.get("build_id") in builds],
                rework={k: len(v) for k,v in rework.items()},
                **{k.removesuffix("_id")+("_fix" if k=="defect_id" else "")+"_cost":
                   {name: float(v) for name,v in bucket.items()} for k,bucket in costs.items()})
