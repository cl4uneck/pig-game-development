from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from collections import Counter
from pathlib import Path
import re

from . import counts, group, items, nearest_rank, numeric, ratio, seconds, select, total
from .agents_costs import SUCCESS, FAILED
from .git_pr_team import _files


def compute_quality(events):
    snapshots = group(select(events, "quality_snapshot"), "repository_id")
    current = [rs[-1] for rs in snapshots.values()]
    def collect(key):
        return [v for row in current for v in items(row.get(key)) if isinstance(v, dict)]
    markers, sizes = collect("markers"), collect("sizes")
    def hotspots(key):
        return dict(heuristic=True, candidates=sorted([s for s in sizes if numeric(s.get(key))],
                                                      key=lambda s: -s[key])[:50])
    dependencies = []
    for repo, rows in snapshots.items():
        previous = None
        for row in rows:
            dep = row.get("dependencies")
            n = sum(dep.values()) if isinstance(dep, dict) and all(map(numeric, dep.values())) else dep
            if numeric(n):
                dependencies.append(dict(repository_id=repo, occurred_at=row["occurred_at"], count=n,
                                         growth=n-previous if previous is not None else None))
                previous = n
    churn = {k: len(group(fs, "repository_id", "commit_sha"))
             for k, fs in group(_files(select(events, "git_commit")), "module").items()}
    defects = [d for d in collect("defects")+events if d.get("defect_id") and
               (d.get("confirmed") or d.get("link_status")=="confirmed")]
    by_module = {k: len(group(ds, "repository_id", "defect_id")) for k, ds in group(defects, "module").items() if k}
    matrix = []
    for module in sorted(churn.keys() | by_module.keys()):
        c, d = churn.get(module), by_module.get(module)
        matrix.append(dict(module=module, churn=c, defects=d, heuristic=True, hotspot=bool(c and d and
                           c>=nearest_rank(churn.values(), 90) and d>=nearest_rank(by_module.values(), 90))))
    warnings = [e.get("compiler_warnings") for e in current if "compiler_warnings" in e]
    warnings += [sum(f.get("severity")=="warning" for f in e["compiler_findings"] if isinstance(f, dict))
                 for e in events if "compiler_findings" in e]
    return dict(markers=counts(markers, "marker"), markers_by_path=counts(markers, "file"),
                warnings=total(len(w) if isinstance(w, list) else w for w in warnings),
                coverage={r: rs[-1].get("test_coverage", rs[-1].get("coverage", "unavailable"))
                          for r, rs in snapshots.items()} or "unavailable",
                complexity=hotspots("complexity"), size=hotspots("lines"),
                duplication=dict(heuristic=True, candidates=collect("duplicated_blocks")),
                churn=churn, defects=by_module, repeat_fixes=sum(max(0, len({d["commit_sha"] for d in ds
                    if d.get("commit_sha") and d.get("fix")})-1) for ds in group(defects, "repository_id", "defect_id").values()),
                violations=counts(collect("boundaries"), "rule"), debt=counts(markers, "area"),
                dependencies=dependencies, hotspots=matrix)


def _canonical(name):
    key = Path(str(name)).stem.lower() if str(name).endswith(".py") else str(name).lower()
    return "python" if re.fullmatch(r"python *(?:3(?:\.\d+)?)?", key) else key


def _inventory(root):
    tools = {p.stem for p in (root/"tools").glob("*.py")}
    for name in ("skills.md", "subagents.md"):
        path = root/name
        if path.exists():
            tools.update(re.findall(r"^\|\s*`([^`]+)`\s*\|\s*`?home\b", path.read_text(encoding="utf-8"), re.M))
    return tools


def compute_skills(events, paths):
    calls = [dict(e, canonical=_canonical(e["name"])) for e in select(events, "tool_usage") if e.get("name")]
    by_name = group(calls, "canonical")
    rates, delays, failures, duplicates = {}, {}, {}, {}
    for name, rows in by_name.items():
        done = [e for e in rows if e.get("status") in SUCCESS | FAILED]
        rates[name] = ratio(sum(e["status"] in SUCCESS for e in done), len(done))
        delays[name] = total(e.get("duration_sec", seconds(e.get("started_at"), e.get("finished_at"))) for e in rows)
        signatures = counts([e for e in done if e["status"] in FAILED], "signature")
        failures[name] = sum(n-1 for n in signatures.values())
        aliases = sorted({e["name"] for e in rows})
        if len(aliases)>1:
            duplicates[name] = aliases
    friction = [{**e, **(e.get("details") or {})} for e in events if e.get("event_type")=="friction"
                or e.get("action", e.get("type"))=="friction"]
    for e in friction:
        e.setdefault("kind", e.get("category"))
    groups = []
    for (kind, where), rows in group(friction, "kind", "where").items():
        groups.append(dict(kind=kind or rows[0].get("category"), where=where, count=len(rows),
                           cost_min=total(e.get("cost_min") for e in rows),
                           linked_issues=[i for e in rows for i in items(e.get("linked_issues") or e.get("issue"))]))
    manual = [g for g in groups if g["count"]>1 and g["kind"] in ("manual", "manual_operation", "manual_op")]
    deltas = {}
    for name, rows in by_name.items():
        phases = group([e for e in rows if e.get("status") in SUCCESS | FAILED], "adoption_phase")
        if phases["before"] and phases["after"]:
            def success_rate(phase):
                return sum(e["status"] in SUCCESS for e in phases[phase])/len(phases[phase])
            deltas[name] = success_rate("after")-success_rate("before")
    return dict(frequency=counts(calls, "canonical"), success=rates, failures=failures,
                usage=[dict(name=n, version=v, origin=o, category=c, count=len(rs)) for (n,v,o,c),rs in
                       group(calls, "canonical", "version", "origin", "category").items()],
                unused=sorted(x for x in _inventory(paths.dev_root) if _canonical(x) not in by_name) if calls else None,
                duplicates=duplicates, obsolete=counts([c for c in calls if c.get("deprecated")], "canonical"),
                delays=dict(sorted(delays.items(), key=lambda pair: -(pair[1] or 0))),
                blocks=counts(friction, "rule"), manual=manual, friction=groups,
                automation=sorted(manual, key=lambda g: -(g["cost_min"] or 0)), delta=deltas or None,
                interpretation="observed_correlation_only", causation_proven=False)

