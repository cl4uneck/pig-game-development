#!/usr/bin/env python3
"""accept_check.py - pass only if a listed human (not an agent, not the PR author) accepted the PR.

  python3 tools/harness/accept_check.py --repo owner/name --pr 123 [--people tools/harness/people.json]
        [--require label|approve|any] [--require-role O] [--label accepted] [--out report.json]
  python3 tools/harness/accept_check.py --from-file recorded.json ...     # offline: tests and audits

PROPOSAL (contract C5 of the run 2026-12-09-autonomy-readiness; the team votes on it, ADR-007 is not changed
by agents). Agents push, open PRs and comment from a separate GitHub machine user. Only a human, from their
own account, accepts: label `accepted` or an Approve review. tools/merge (roadmap) calls this script before it
merges.

Data (live mode, GitHub CLI `gh api`, read only):
  GET /repos/{owner}/{repo}/pulls/{n}                      author (user.login), head sha
  GET /repos/{owner}/{repo}/issues/{n}/timeline            labeled/unlabeled events (actor.login, created_at),
                                                            committed events (sha, committer.date)
  GET /repos/{owner}/{repo}/pulls/{n}/reviews              user.login, state, commit_id, submitted_at
  Docs: https://docs.github.com/en/rest/issues/timeline , https://docs.github.com/en/rest/pulls/reviews
--from-file reads {"pr": {...}, "timeline": [...], "reviews": [...]} recorded from the same endpoints.

Rules:
  label    the LAST labeled/unlabeled event of the label is 'labeled' (removing it cancels acceptance);
           its actor is in people.json humans, is not the PR author and is not in agents;
           no commit in the timeline is dated after the label (weak: commit dates can be set by the author,
           so tools/merge should also remove the label on every push, see tools/README.md).
  approve  the latest review of a listed human (not the author) is APPROVED and its commit_id is the
           current head sha (a later push makes the approval stale).
  --require any (default): label or approve. --require-role O: the accepting human must have role O
  (legal texts: check_strings.py lists 'legal-approved:O' claims as legal_approval_claimed).
people.json: humans with role and login; agents (machine user, bots). A login still set to a REPLACE_ME
placeholder or not "confirmed" makes the check fail closed (exit 2): fill it in first (card O, machine user).
Exit codes: 0 accepted, 1 not accepted (reasons in the JSON), 2 usage, data or people.json error. Stdlib only.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def die(msg):
    print(json.dumps({"tool": "accept_check", "status": "error", "error": msg}, ensure_ascii=False))
    sys.exit(2)


def parse_multi_json(text):
    """gh api --paginate prints one JSON array per page back to back; join them."""
    dec, i, out = json.JSONDecoder(), 0, []
    text = text.strip()
    while i < len(text):
        obj, j = dec.raw_decode(text, i)
        out.extend(obj if isinstance(obj, list) else [obj])
        i = j
        while i < len(text) and text[i].isspace():
            i += 1
    return out


def gh_api(path, paginate=False):
    cmd = ["gh", "api", "-H", "Accept: application/vnd.github+json"] + (["--paginate"] if paginate else []) + [path]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        die("gh not installed")
    except subprocess.TimeoutExpired:
        die("gh api timed out: %s" % path)
    if p.returncode != 0:
        die("gh api %s failed (exit %d): %s" % (path, p.returncode, p.stderr.strip()[:300]))
    return parse_multi_json(p.stdout) if paginate else json.loads(p.stdout)


def load_people(path):
    try:
        ppl = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        die("cannot read people file %s: %s" % (path, e))
    humans, agents, unfilled = {}, set(), []
    for h in ppl.get("humans", []):
        login = (h.get("login") or "").strip()
        if not login or login.startswith("REPLACE_ME") or h.get("confirmed") is not True:
            unfilled.append(h.get("role") or login or "?")
            continue
        humans[login.lower()] = h.get("role", "")
    for g in ppl.get("agents", []):
        login = (g.get("login") or "").strip()
        if login.startswith("REPLACE_ME") or (g.get("kind") == "machine-user" and g.get("confirmed") is not True):
            unfilled.append("agent " + (g.get("kind") or login))
            continue
        if login:
            agents.add(login.lower())
    if unfilled:
        die("people file %s is not filled in (fail closed): %s. Card O creates the machine user; each human "
            "confirms their GitHub login." % (path, ", ".join(unfilled)))
    overlap = set(humans) & agents
    if overlap:
        die("logins listed both as human and as agent: %s" % sorted(overlap))
    if not humans:
        die("people file lists no humans")
    return humans, agents


def ts(s):
    """ISO 8601 time from GitHub (Z or +hh:mm) -> aware datetime; None if missing or unreadable."""
    import datetime as dt
    try:
        return dt.datetime.fromisoformat((s or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def evaluate(data, humans, agents, label, require, roles):
    pr = data.get("pr") or {}
    author = ((pr.get("user") or {}).get("login") or "").lower()
    head = (pr.get("head") or {}).get("sha")
    if not author or not head:
        return None, ["pr record lacks user.login or head.sha"], {}
    timeline = data.get("timeline") or []
    reviews = data.get("reviews") or []
    reasons, info = [], {"author": author, "head_sha": head}

    def human_ok(login, how):
        lg = (login or "").lower()
        if lg in agents:
            reasons.append("%s by %s: that login is an agent account" % (how, login))
            return False
        if lg not in humans:
            reasons.append("%s by %s: not listed under humans in people.json" % (how, login))
            return False
        if lg == author:
            reasons.append("%s by %s: the PR author cannot accept their own PR" % (how, login))
            return False
        if roles and humans[lg] not in roles:
            reasons.append("%s by %s (role %s): this PR needs role %s" % (how, login, humans[lg], ",".join(roles)))
            return False
        return True

    accepted_by = None
    # label
    if require in ("label", "any"):
        evs = [e for e in timeline if e.get("event") in ("labeled", "unlabeled")
               and ((e.get("label") or {}).get("name") or "") == label]
        if not evs:
            reasons.append("label '%s' was never added" % label)
        elif evs[-1]["event"] == "unlabeled":
            reasons.append("label '%s' was removed by %s after it was added" % (label, (evs[-1].get("actor") or {}).get("login")))
        else:
            last = evs[-1]
            actor = (last.get("actor") or {}).get("login")
            at = last.get("created_at") or ""
            info["label_event"] = {"actor": actor, "created_at": at}
            t_label = ts(at)
            if t_label is None:
                return None, ["labeled event without a readable created_at"], {}
            later = [c for c in timeline if c.get("event") == "committed"
                     and (ts((c.get("committer") or {}).get("date")) or t_label) > t_label]
            later += [c for c in timeline if c.get("event") == "head_ref_force_pushed"
                      and (ts(c.get("created_at")) or t_label) > t_label]
            if later:
                reasons.append("label '%s' (%s) is older than %d commit(s) or force-pushes: accept the new head again"
                               % (label, at, len(later)))
            elif human_ok(actor, "label '%s'" % label):
                accepted_by = {"how": "label", "login": actor, "role": humans[actor.lower()], "at": at}
    # approve review
    if accepted_by is None and require in ("approve", "any"):
        latest = {}
        for r in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
            if r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                latest[((r.get("user") or {}).get("login") or "").lower()] = r
        appr = [r for r in latest.values() if r.get("state") == "APPROVED"]
        if not appr:
            reasons.append("no standing Approve review")
        for r in appr:
            login = (r.get("user") or {}).get("login")
            if r.get("commit_id") != head:
                reasons.append("Approve by %s is for %s, not the head %s (stale after a push)"
                               % (login, (r.get("commit_id") or "?")[:12], head[:12]))
                continue
            if human_ok(login, "Approve review"):
                accepted_by = {"how": "approve", "login": login, "role": humans[login.lower()], "at": r.get("submitted_at")}
                break
    return accepted_by, reasons, info


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", help="owner/name (live mode)")
    ap.add_argument("--pr", type=int, help="PR number (live mode)")
    ap.add_argument("--from-file", help="recorded {pr, timeline, reviews} JSON instead of gh api")
    ap.add_argument("--people", default=os.path.join(HERE, "people.json"))
    ap.add_argument("--label", default="accepted")
    ap.add_argument("--require", choices=["label", "approve", "any"], default="any")
    ap.add_argument("--require-role", action="append", default=[], help="accepting human must have this role (repeatable)")
    ap.add_argument("--out", help="write the JSON report here too")
    a = ap.parse_args()
    humans, agents = load_people(a.people)
    if a.from_file:
        try:
            data = json.load(open(a.from_file, encoding="utf-8"))
        except (OSError, ValueError) as e:
            die("cannot read %s: %s" % (a.from_file, e))
        source = {"from_file": a.from_file}
    else:
        if not a.repo or not a.pr:
            die("give --repo owner/name and --pr N, or --from-file")
        base = "repos/%s" % a.repo
        data = {"pr": gh_api("%s/pulls/%d" % (base, a.pr)),
                "timeline": gh_api("%s/issues/%d/timeline?per_page=100" % (base, a.pr), paginate=True),
                "reviews": gh_api("%s/pulls/%d/reviews?per_page=100" % (base, a.pr), paginate=True)}
        source = {"repo": a.repo, "pr": a.pr}
    accepted_by, reasons, info = evaluate(data, humans, agents, a.label, a.require, a.require_role)
    if accepted_by is None and info == {}:
        die("; ".join(reasons))
    rep = {"tool": "accept_check", "status": "pass" if accepted_by else "fail", "source": source,
           "require": a.require, "require_role": a.require_role, "accepted_by": accepted_by,
           "reasons": [] if accepted_by else reasons, **info}
    js = json.dumps(rep, ensure_ascii=False, indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(js + "\n")
    print(js)
    return 0 if accepted_by else 1


if __name__ == "__main__":
    sys.exit(main())
