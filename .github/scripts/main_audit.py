#!/usr/bin/env python3
"""Audit a push to main: each pushed commit must be the merge commit of a merged
PR into main, and that PR must carry a comment with the marker
`<!-- swarm:merge {"pr":N,...} -->` written by tools/merge. A commit that came
around tools/merge (direct push, `gh pr merge`, API merge) opens an issue with the
labels guard-change and prio:1.

Usage: main_audit.py <path to the push event JSON>  (GH_REPO=owner/repo)
Exit 0 when clean, 1 when an issue was opened, 2 on errors.
GitHub can list a fresh merge commit's PR with a delay, so an empty answer is
retried (PIG_AUDIT_PULLS_ATTEMPTS, default 3; PIG_AUDIT_RETRY_DELAY seconds,
default 10); the marker comment is written just after the merge, so a missing
marker is retried the same way.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/lib"))
from github import GhError, gh, gh_json  # noqa: E402

MARKER_RE = re.compile(r"<!--\s*swarm:merge\s+(\{.*?\})\s*-->", re.DOTALL)
ZERO = "0" * 40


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
    """Number of the merged PR into main that produced sha, or None.

    A squash commit is the PR's merge_commit_sha; a history-import PR (merge
    commit) also brings its own commits, which the commits/<sha>/pulls API
    reports with the same PR.
    """
    attempts = int(os.environ.get("PIG_AUDIT_PULLS_ATTEMPTS") or 3)
    delay = float(os.environ.get("PIG_AUDIT_RETRY_DELAY") or 10)
    for attempt in range(attempts):
        pulls = gh_json("commit-pulls", ["api", f"repos/{repo}/commits/{sha}/pulls"]) or []
        for p in pulls:
            labels = {lab.get("name") for lab in p.get("labels") or []}
            if p.get("merged_at") and (p.get("base") or {}).get("ref") == "main" and (
                    p.get("merge_commit_sha") == sha or "history-import" in labels):
                return p.get("number")
        if attempt + 1 < attempts:
            time.sleep(delay)
    return None


def has_merge_marker(number, repo):
    """True when a comment of the PR has a swarm:merge marker for this PR."""
    attempts = int(os.environ.get("PIG_AUDIT_PULLS_ATTEMPTS") or 3)
    delay = float(os.environ.get("PIG_AUDIT_RETRY_DELAY") or 10)
    for attempt in range(attempts):
        pages = gh_json("audit-comments", ["api", f"repos/{repo}/issues/{number}/comments",
                                           "--paginate", "--slurp"]) or []
        for page in pages:
            for comment in page if isinstance(page, list) else [page]:
                for raw in MARKER_RE.findall((comment or {}).get("body") or ""):
                    try:
                        if json.loads(raw).get("pr") == number:
                            return True
                    except ValueError:
                        continue
        if attempt + 1 < attempts:
            time.sleep(delay)
    return False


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
            if not has_merge_marker(number, repo):
                problems.append(f"PR #{number} ({sha[:7]}) слит в обход tools/merge: "
                                "нет комментария с маркером swarm:merge")
    except GhError as exc:
        print(f"main-audit: ошибка gh: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"checked": shas, "problems": problems, "notes": notes},
                     ensure_ascii=False, indent=2))
    if not problems:
        return 0
    pusher = (event.get("pusher") or {}).get("name") or "неизвестно"
    body = "\n".join(
        ["Аудит main нашёл изменения в обход `tools/merge` (политика слияния роя).", "",
         f"- push от: `{pusher}`", f"- compare: {event.get('compare') or '-'}", ""]
        + [f"- {p}" for p in problems] + [f"- примечание: {n}" for n in notes]
        + ["", "Что делать: разобраться, кто и зачем, при необходимости откатить через PR."])
    gh("issue-create", ["issue", "create", "--title",
                        f"main-audit: в main изменения не из tools/merge ({(event.get('after') or '')[:7]})",
                        "--label", "guard-change", "--label", "prio:1", "--body", body],
       write=True)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
