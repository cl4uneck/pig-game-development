#!/usr/bin/env python3
"""tools/merge <pr-number> [--dry-run]: the only way a PR lands on main (ADR-007).

Refuses unless ALL of these hold:
- the PR is open, targets main and is not a draft;
- the head sha does not change while the tool runs;
- every check run and status concluded successfully (SKIPPED counts as success,
  for jobs disabled with `if: false`), nothing is pending and at least one exists;
- the label `accepted` is present, and a human accepted the PR: either the
  latest `labeled accepted` event or an `/accept` comment comes from a login in
  docs/team/humans.txt;
- that acceptance is newer than the current head: it was given after the
  head commit was pushed. GitHub creates the check runs of a head when it is
  pushed, so the earliest check run start of the head is the push time (a
  commit date can be forged, a check run time cannot). New commits after an
  accept need a new accept;
- the PR body has `<!-- agent-author: vendor=claude|codex -->`, it agrees with
  the agent:<vendor> label if there is one, and the latest review marker from
  the other vendor for the current head sha is an approve:
  `<!-- agent-review: vendor=<v> verdict=approve sha=<40-hex> -->`. Markers in
  quoted lines (`> ...`) do not count.

Known weaknesses: agents run under the humans' own GitHub accounts, so GitHub
cannot tell a label or an `/accept` comment made by an agent from one made by
the human. The vendor in the markers is self-declared, and the PR body can be
edited after a review. The agent guards forbid the label and `/accept` to
agents, and the main audit re-checks merges after the fact, but this is an
agreement, not a server-side control.

Then: gh pr merge <n> --squash --match-head-commit <sha> --delete-branch.
--dry-run prints the decision as JSON and merges nothing.
Exit codes: 0 merged (or would merge), 1 refused, 2 usage or gh error
(including a malformed gh response).
PIG_HUMANS_FILE swaps the humans list, honoured only with GH_FAKE_DIR (tests).
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from github import GhError, gh, gh_json, gh_paginated  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
LABEL = "accepted"
AUTHOR_RE = re.compile(r"<!--\s*agent-author:\s*vendor=(claude|codex)\s*-->")
REVIEW_RE = re.compile(
    r"<!--\s*agent-review:\s*vendor=(claude|codex)\s+verdict=(approve|changes)"
    r"\s+sha=([0-9a-f]{40})\s*-->")
ACCEPT_RE = re.compile(r"^\s*/accept\s*$", re.MULTILINE)
PR_FIELDS = ("number,url,state,isDraft,baseRefName,headRefName,headRefOid,labels,"
             "body,comments,reviews,statusCheckRollup")


def load_humans():
    path = REPO_ROOT / "docs/team/humans.txt"
    if os.environ.get("GH_FAKE_DIR") and os.environ.get("PIG_HUMANS_FILE"):
        path = Path(os.environ["PIG_HUMANS_FILE"])
    if not path.exists():
        return set()
    logins = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            logins.add(line.lstrip("@").lower())
    return logins


def login(obj):
    return ((obj or {}).get("login") or "").lower()


def check_runs(rollup):
    """Summarise statusCheckRollup. Returns (summary dict, reasons)."""
    passed, pending, failed = [], [], []
    for item in rollup or []:
        if item.get("__typename") == "StatusContext" or "context" in item:
            name, state = item.get("context"), (item.get("state") or "").upper()
            bucket = passed if state == "SUCCESS" else \
                pending if state in ("PENDING", "EXPECTED") else failed
            bucket.append(f"{name}={state}")
            continue
        name = item.get("name") or item.get("workflowName")
        status = (item.get("status") or "").upper()
        conclusion = (item.get("conclusion") or "").upper()
        if status != "COMPLETED":
            pending.append(f"{name}={status}")
        elif conclusion in ("SUCCESS", "SKIPPED"):
            passed.append(f"{name}={conclusion}")
        else:
            failed.append(f"{name}={conclusion}")
    reasons = []
    if not rollup:
        reasons.append("у PR нет ни одной проверки CI")
    if pending:
        reasons.append("проверки ещё идут: " + ", ".join(pending))
    if failed:
        reasons.append("проверки не прошли: " + ", ".join(failed))
    if rollup and not any(p.endswith("=SUCCESS") for p in passed):
        reasons.append("ни одна проверка не завершилась SUCCESS")
    return {"passed": passed, "pending": pending, "failed": failed}, reasons


def ts(text):
    """ISO 8601 time from GitHub as an aware datetime, or None."""
    try:
        when = datetime.fromisoformat((text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo and when.year > 1 else None


def head_pushed_at(rollup):
    """Earliest start of the head's check runs: GitHub creates them on push."""
    times = [ts(item.get("startedAt") or item.get("createdAt")) for item in rollup or []]
    times = [t for t in times if t]
    return min(times).isoformat() if times else None


def acceptance(pr, events, humans):
    labels = {lab.get("name") for lab in pr.get("labels") or []}
    pushed = head_pushed_at(pr.get("statusCheckRollup"))
    info = {"label_present": LABEL in labels, "label_added_by": None, "label_added_at": None,
            "accept_comment_by": None, "accept_comment_at": None, "head_pushed_at": pushed}
    reasons = []
    if not humans:
        reasons.append("docs/team/humans.txt пуст: некому принять PR")
    if not info["label_present"]:
        reasons.append(f"нет метки {LABEL}")
    added = [e for e in events or [] if e.get("event") == "labeled"
             and (e.get("label") or {}).get("name") == LABEL]
    if added:
        info["label_added_by"] = login(added[-1].get("actor"))
        info["label_added_at"] = added[-1].get("created_at")
    for c in pr.get("comments") or []:
        if ACCEPT_RE.search(c.get("body") or "") and login(c.get("author")) in humans:
            info["accept_comment_by"] = login(c.get("author"))
            info["accept_comment_at"] = c.get("createdAt")
    by_human = info["label_added_by"] in humans or info["accept_comment_by"] in humans
    if humans and info["label_present"] and not by_human:
        reasons.append(f"метку {LABEL} поставил не человек из docs/team/humans.txt "
                       f"({info['label_added_by'] or 'неизвестно'}), и нет комментария "
                       "/accept от человека")
    if humans and info["label_present"] and by_human:
        human_times = [t for who, t in ((info["label_added_by"], info["label_added_at"]),
                                        (info["accept_comment_by"], info["accept_comment_at"]))
                       if who in humans and t]
        if not pushed:
            reasons.append("не удалось узнать, когда запушен head (у проверок нет времени): "
                           "принятие нельзя привязать к head")
        elif not any(ts(t) and ts(t) > ts(pushed) for t in human_times):
            reasons.append(f"человек принял PR до последнего push (head запушен {pushed}): "
                           f"после новых коммитов нужно снова снять и поставить метку {LABEL} "
                           "или написать /accept")
    return info, reasons


def unquoted(text):
    """Text without quoted lines, so a quoted marker does not count."""
    return "\n".join(line for line in (text or "").splitlines()
                     if not line.lstrip().startswith(">"))


def review(pr, head):
    info = {"author_vendor": None, "approved_by": None, "latest_verdict": None}
    m = AUTHOR_RE.search(unquoted(pr.get("body")))
    if not m:
        return info, ["в описании PR нет маркера <!-- agent-author: vendor=claude|codex -->"]
    author = info["author_vendor"] = m.group(1)
    agent_labels = {lab.get("name") for lab in pr.get("labels") or []
                    if (lab.get("name") or "").startswith("agent:")}
    if agent_labels and agent_labels != {f"agent:{author}"}:
        return info, [f"маркер автора vendor={author} не совпадает с метками "
                      f"{', '.join(sorted(agent_labels))}"]
    texts = sorted(
        [(c.get("createdAt") or "", unquoted(c.get("body"))) for c in pr.get("comments") or []]
        + [(r.get("submittedAt") or "", unquoted(r.get("body"))) for r in pr.get("reviews") or []])
    verdicts = [(v, verdict) for _, body in texts for v, verdict, sha in REVIEW_RE.findall(body)
                if sha == head and v != author]
    if not verdicts:
        return info, [f"нет ревью агента другого вендора (не {author}) для head {head}"]
    vendor, verdict = verdicts[-1]
    info["latest_verdict"] = verdict
    if verdict != "approve":
        return info, [f"последний вердикт {vendor} для head {head}: {verdict}"]
    info["approved_by"] = vendor
    return info, []


def expect(value, kind, what):
    if not isinstance(value, kind):
        raise GhError(f"неожиданный ответ gh для {what}: {type(value).__name__}")
    return value


def decide(number):
    pr = expect(gh_json("pr-view", ["pr", "view", number, "--json", PR_FIELDS]), dict, "pr view")
    for key, kind in (("labels", list), ("comments", list), ("reviews", list),
                      ("statusCheckRollup", list)):
        if pr.get(key) is not None:
            expect(pr[key], kind, key)
    head = pr.get("headRefOid") or ""
    reasons = []
    if pr.get("state") != "OPEN":
        reasons.append(f"PR не открыт (state={pr.get('state')})")
    if pr.get("baseRefName") != "main":
        reasons.append(f"PR нацелен не в main, а в {pr.get('baseRefName')}")
    if pr.get("isDraft"):
        reasons.append("PR в статусе draft")
    checks, r = check_runs(pr.get("statusCheckRollup"))
    reasons += r
    events = gh_paginated("issue-events", f"repos/{{owner}}/{{repo}}/issues/{number}/events")
    for event in events:
        expect(event, dict, "issue events")
    accept, r = acceptance(pr, events, load_humans())
    reasons += r
    rev, r = review(pr, head)
    reasons += r
    again = expect(gh_json("pr-head", ["pr", "view", number, "--json", "headRefOid"]) or {},
                   dict, "pr view headRefOid")
    if again.get("headRefOid") != head:
        reasons.append(f"head сменился во время проверки: {head} -> {again.get('headRefOid')}")
    command = ["pr", "merge", number, "--squash", "--match-head-commit", head, "--delete-branch"]
    return {
        "pr": int(number), "url": pr.get("url"), "head_sha": head, "ok": not reasons,
        "reasons": reasons, "checks": checks, "acceptance": accept, "review": rev,
        "merge_command": ["gh", *command],
    }, command


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="tools/merge", description=__doc__.split("\n")[0])
    ap.add_argument("pr", help="номер PR")
    ap.add_argument("--dry-run", action="store_true", help="напечатать решение JSON и не сливать")
    args = ap.parse_args(argv)
    if not args.pr.isdigit():
        print("tools/merge: номер PR должен быть числом", file=sys.stderr)
        return 2
    try:
        decision, command = decide(args.pr)
    except (GhError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"tools/merge: ошибка gh: {exc}", file=sys.stderr)
        return 2
    if args.dry_run:
        print(json.dumps(decision, ensure_ascii=False, indent=2))
        return 0 if decision["ok"] else 1
    if not decision["ok"]:
        print(f"tools/merge: PR #{args.pr} не сливаю:", file=sys.stderr)
        for reason in decision["reasons"]:
            print(f"  - {reason}", file=sys.stderr)
        return 1
    try:
        gh("pr-merge", command, write=True)
    except GhError as exc:
        print(f"tools/merge: слияние не удалось: {exc}", file=sys.stderr)
        return 2
    print(f"tools/merge: PR #{args.pr} слит squash-коммитом (head {decision['head_sha']}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
