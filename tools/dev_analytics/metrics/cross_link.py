from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from collections import defaultdict
from decimal import Decimal

from ..activation import effective_metric_start
from ..constants import MECHANIC_IDS, format_utc, parse_utc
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
    mapping = manifest.get("repo_commits") or manifest.get("commits") or {}
    if isinstance(mapping, dict) and commits.intersection(items(mapping.get(repo))):
        return "repo_commits"


def compute_cross_analytics(events, ledger, manifests=None):
    builds = {m["build_id"]: m for m in list(manifests or []) + select(events, "build_manifest") if m.get("build_id")}
    signals = select(events, "playtest_signal")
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
            evidence = [s for s in signals if (s.get("build_id")==bid or
                        (not s.get("build_id") and version and s.get("game_version")==version))
                        and (not s.get("game_version") or s.get("game_version")==version)
                        and (not s.get("mechanic_id") or s.get("mechanic_id") in mechanics)]
            linked.append(dict(build=_link(bid, source), game_version=_link(version, "build_manifest"),
                               playtest_signal=[_link(s.get("signal"), "build_id" if s.get("build_id") else
                                                "game_version", not s.get("build_id")) for s in evidence]
                               or [_link(None, "playtest_signal")]))
            if any(s.get("fix_verified") and s.get("build_id")==bid for s in evidence):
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
                     delta=s[key]-s["baseline_"+key]) for s in signals if s.get("build_id") in builds
                and numeric(s.get(key)) and numeric(s.get("baseline_"+key))]
    return dict(links=links, manifest_gap=not builds or any(
                x["build_manifest"]["link_status"]=="missing" for x in links)
                or any(s.get("build_id") not in builds for s in signals),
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

