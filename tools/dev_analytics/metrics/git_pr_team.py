from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from collections import Counter, defaultdict
from pathlib import Path

from ..constants import parse_utc
from ..storage import read_json
from . import counts, distribution, duration, group, items, overlay, ratio, seconds, select, total


def _workers(rows):
    points = Counter()
    for e in rows:
        a, b = e.get("started_at"), e.get("finished_at")
        if seconds(a, b):
            points[parse_utc(a)] += 1
            points[parse_utc(b)] -= 1
    if not points:
        return None, None, None
    peak = busy = occupied = 0
    last = min(points)
    for stamp in sorted(points):
        occupied += busy * (stamp-last).total_seconds()
        busy += points[stamp]
        peak = max(peak, busy)
        last = stamp
    return peak, occupied, seconds(min(points), last)


def compute_team(events, config_path=None):
    config = read_json(config_path or Path(__file__).resolve().parents[2]/"swarm_config.json", {})
    slots = config.get("limits", {}).get("subagents_per_session")
    runs = [overlay(rs) for rs in group(select(events, "agent_run"), "repository_id", "task_key", "run_id").values()]
    peak, occupied, elapsed = _workers(runs)
    windows = [_workers(rs)[2] for rs in group(runs, "session_id").values()]
    observed = bool(select(events, "swarm_event"))
    actions = group([{**e, "action": e.get("action") or e.get("type")} for e in events], "action")
    idle = [e for e in actions["idle"] if e.get("ready_tasks")]
    trees = [overlay(rs) for k, rs in group(events, "worktree_id").items() if k]
    checkpoints = actions["checkpoint"] + actions["checkpoint_saved"] + actions["checkpoint_restored"]
    result = dict(active=sorted({r["contributor"] for r in runs if r.get("contributor") and
                                 seconds(r.get("started_at"), r.get("finished_at"))}),
                  peak=peak, mean=ratio(occupied, elapsed), slot_limit=slots,
                  slots=ratio(occupied, slots*sum(windows)) if slots and all(windows) else None,
                  idle={str(k): duration((e.get("started_at"), e.get("finished_at")) for e in rs)
                        for k, rs in group(idle, "reason").items()},
                  delegations=sum(bool(r.get("parent_run_id") or r.get("delegated")) for r in runs)
                  if runs else len(actions["delegation"]) if observed else None,
                  briefs=total(e["brief_prep_sec"] for e in events if "brief_prep_sec" in e),
                  worktree_lifetime=distribution(seconds(t.get("created_at"), t.get("removed_at")) for t in trees),
                  unfinished=sum(not t.get("removed_at") and t.get("status") != "completed" for t in trees)
                  if trees else None,
                  blocking=duration((e.get("started_at"), e.get("finished_at")) for e in actions["peer_block"]),
                  checkpoints=dict(count=len(checkpoints) if observed or checkpoints else None, outcomes=counts(checkpoints, "outcome")),
                  resumes=counts(actions["session_resume"], "outcome"))
    for k, action in dict(launch_failures="launch_failed", reassignments="reassigned", duplicates="duplicate",
                          file_conflicts="file_zone_conflict", worktree_conflicts="worktree_conflict",
                          merge_conflicts="merge_conflict", interventions="human_intervention",
                          interruptions="session_stop", context_loss="context_loss").items():
        result[k] = len(actions[action]) if observed else None
    return result


def file_category(path):
    p = path.lower()
    if p.endswith(".meta"):
        return "unity_meta"
    if p.endswith((".png", ".jpg", ".wav", ".dll", ".zip", ".fbx")):
        return "binary"
    if "generated" in p or p.endswith((".g.cs", ".lock")):
        return "generated"
    return "docs" if p.startswith("docs/") or p.endswith((".md", ".rst", ".txt")) else "code"


def _files(records):
    for e in records:
        for raw in items(e.get("files")):
            f = raw if isinstance(raw, dict) else {"path": raw}
            path = f.get("path") or f.get("filename")
            if path:
                yield dict(path=path, repository_id=e["repository_id"], commit_sha=e.get("commit_sha"),
                           category=f.get("category") or file_category(path),
                           module=f.get("module") or path.split("/")[0],
                           additions=f.get("additions", f.get("added")), deletions=f.get("deletions", f.get("deleted")))


def _breakdown(files):
    return dict(files=len(group(files, "repository_id", "path")), commits=len({
        (f["repository_id"], f["commit_sha"]) for f in files if f["commit_sha"]}),
        **{k: total(f[k] for f in files if f["category"] != "binary") for k in ("additions", "deletions")})


def compute_git_pr(events):
    commits = [overlay(rs) for (_, sha), rs in group(select(events, "git_commit"), "repository_id", "commit_sha").items() if sha]
    files = list(_files(commits))
    prs = [overlay(rs) for (_, pid), rs in group(select(events, "pr_event"), "repository_id", "pr_id").items()
           if pid is not None]
    reviews = select(events, "review_event") + [dict(r, repository_id=p["repository_id"], pr_id=p["pr_id"])
                                                for p in prs for r in items(p.get("reviews")) if isinstance(r, dict)]
    comments = [dict(c, repository_id=e["repository_id"]) for e in prs+reviews for c in items(e.get("comments")) if isinstance(c, dict)]
    comments = [overlay(rs) for rs in group([dict(c, identity=c.get("comment_id", ("anonymous", i))) for i, c in enumerate(comments)],
                                             "repository_id", "identity").values()]
    states = Counter(str(r.get("state")).lower() for r in reviews)
    rounds, waits, sizes = [], [], []
    by_pr = group(reviews, "repository_id", "pr_id")
    for p in prs:
        rs = by_pr[p["repository_id"], p["pr_id"]]
        starts = [r["started_at"] for r in rs if r.get("started_at")]
        waits.append(seconds(p.get("review_requested_at"), min(starts, key=parse_utc) if starts else p.get("review_started_at")))
        rounds.append(len({r.get("round", r.get("review_id", i)) for i, r in enumerate(rs)}))
        sizes.append(dict(repository_id=p["repository_id"], pr_id=p["pr_id"],
                          lines=total([p.get("additions"), p.get("deletions")]),
                          categories={k: _breakdown(fs) for k, fs in group(_files([p]), "category").items()}))
    merges = [p for p in prs if p.get("merged_at") or "merge_conflict" in p]
    git = dict(_breakdown(files), modules={k: _breakdown(fs) for k, fs in group(files, "module").items()},
               categories={k: _breakdown(fs) for k, fs in group(files, "category").items()},
               by_repository=counts(commits, "repository_id"), reverts=sum(bool(c.get("rollback")) for c in commits),
               post_merge_fixes=sum(bool(c.get("post_merge_fix")) for c in commits),
               churn=sorted([dict(repository_id=r, path=p, changes=len(fs)) for (r, p), fs in
                             group(files, "repository_id", "path").items()], key=lambda x: -x["changes"]),
               conflicts=ratio(sum(bool(p.get("merge_conflict")) for p in merges), len(merges)))
    git["commits"] = len(commits) or None
    pr = dict(count=len(prs), size=sizes, by_repository=counts(prs, "repository_id"),
              wait=distribution(waits), duration=distribution(seconds(r.get("started_at"), r.get("submitted_at"))
                                                              for r in reviews),
              rounds=distribution(rounds), comments=dict(count=len(comments), categories=counts(comments, "category"),
                                                         severities=counts(comments, "severity")),
              repeated=sum(bool(c.get("repeat") or c.get("repeat_of")) for c in comments),
              approvals=states["approved"], returns=states["changes_requested"],
              unmerged=sum(not p.get("merged_at") and bool(p.get("closed_at") or p.get("state")=="closed"
                                                           or p.get("action")=="closed") for p in prs))
    if not files:
        git["files"] = None
    if not commits:
        git.update(reverts=None, post_merge_fixes=None)
    if not prs:
        pr.update(count=None, unmerged=None)
    if not reviews:
        pr.update(approvals=None, returns=None)
    if not any("comments" in r for r in reviews+prs):
        pr.update(comments=None, repeated=None)
    return git, pr

