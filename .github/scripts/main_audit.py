#!/usr/bin/env python3
"""Audit a push to main: each pushed commit must be the merge commit of a
merged PR into main, and that PR must pass the tools/merge rules after the
fact (human accepted label or /accept after the last push, cross-vendor
approve for the merged head). This catches merges made around tools/merge,
e.g. with `gh pr merge`. Anything else opens an issue labelled main-audit.

Usage: main_audit.py <path to the push event JSON>  (GH_REPO=owner/repo)
Exit 0 when clean, 1 when an issue was opened, 2 on errors.
GitHub can list a fresh merge commit's PR with a delay, so an empty answer is
retried (PIG_AUDIT_PULLS_ATTEMPTS, default 3; PIG_AUDIT_RETRY_DELAY seconds,
default 10).
"""
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/lib"))
from github import GhError, gh, gh_json, gh_paginated  # noqa: E402

_spec = importlib.util.spec_from_file_location("pig_merge", ROOT / "tools/merge.py")
merge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(merge)

ZERO = "0" * 40
AUDIT_FIELDS = "number,labels,body,comments,reviews,headRefOid,statusCheckRollup"


def pushed_shas(event, repo):
    """Commits introduced by the push, oldest first. Returns (shas, notes)."""
    notes = []
    before, after = event.get("before") or ZERO, event.get("after") or ZERO
    shas = []
    if before != ZERO and after != ZERO and not event.get("forced"):
        cmp = gh_json("compare", ["api", f"repos/{repo}/compare/{before}...{after}"]) or {}
        shas = [c["sha"] for c in cmp.get("commits") or []]
        if cmp.get("total_commits", len(shas)) > len(shas):
            notes.append(f"в push {cmp['total_commits']} коммитов, проверены последние {len(shas)}")
    if not shas:
        shas = [c["id"] for c in event.get("commits") or []]
        head = (event.get("head_commit") or {}).get("id")
        if head and head not in shas:
            shas.append(head)
    return shas, notes


def merged_pr_of(sha, repo):
    """Number of the merged PR into main whose merge commit is sha, or None."""
    attempts = int(os.environ.get("PIG_AUDIT_PULLS_ATTEMPTS") or 3)
    delay = float(os.environ.get("PIG_AUDIT_RETRY_DELAY") or 10)
    for attempt in range(attempts):
        pulls = gh_json("commit-pulls", ["api", f"repos/{repo}/commits/{sha}/pulls"]) or []
        for p in pulls:
            if p.get("merged_at") and p.get("merge_commit_sha") == sha \
                    and (p.get("base") or {}).get("ref") == "main":
                return p.get("number")
        if attempt + 1 < attempts:
            time.sleep(delay)
    return None


def pr_rule_problems(number, repo):
    """Re-run the tools/merge acceptance and review rules for a merged PR."""
    pr = gh_json("audit-pr-view", ["pr", "view", str(number), "--repo", repo,
                                   "--json", AUDIT_FIELDS])
    if not isinstance(pr, dict):
        raise GhError(f"неожиданный ответ gh pr view {number}")
    events = gh_paginated("audit-issue-events", f"repos/{repo}/issues/{number}/events")
    _, accept = merge.acceptance(pr, events, merge.load_humans())
    _, review = merge.review(pr, pr.get("headRefOid") or "")
    return accept + review


def main(argv):
    if len(argv) != 2 or not os.environ.get("GH_REPO"):
        print("usage: GH_REPO=owner/repo main_audit.py <event.json>", file=sys.stderr)
        return 2
    repo = os.environ["GH_REPO"]
    event = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    problems = []
    if event.get("deleted"):
        problems.append("ветка main удалена")
    if event.get("forced"):
        problems.append(f"force push в main: {event.get('before')} -> {event.get('after')}")
    try:
        shas, notes = pushed_shas(event, repo)
        for sha in shas:
            number = merged_pr_of(sha, repo)
            if number is None:
                problems.append(f"коммит {sha} не является merge-коммитом слитого PR в main")
                continue
            problems += [f"PR #{number} ({sha[:7]}) слит в обход правил tools/merge: {r}"
                         for r in pr_rule_problems(number, repo)]
    except GhError as exc:
        print(f"main-audit: ошибка gh: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"checked": shas, "problems": problems, "notes": notes},
                     ensure_ascii=False, indent=2))
    if not problems:
        return 0
    pusher = (event.get("pusher") or {}).get("name") or "неизвестно"
    body = "\n".join(
        ["Аудит main нашёл изменения в обход `tools/merge` (ADR-007).", "",
         f"- push от: `{pusher}`", f"- compare: {event.get('compare') or '-'}", ""]
        + [f"- {p}" for p in problems] + [f"- примечание: {n}" for n in notes]
        + ["", "Что делать: разобраться, кто и зачем, при необходимости откатить через PR."])
    gh("label", ["label", "create", "main-audit", "--color", "e11d21", "--force",
                 "--description", "В main попал коммит не из слитого PR"], write=True)
    gh("issue-create", ["issue", "create", "--title",
                        f"main-audit: в main изменения не из PR ({(event.get('after') or '')[:7]})",
                        "--label", "main-audit", "--body", body], write=True)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
