"""Publish the session gate as a GitHub commit status; run only from trusted main."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import os
import re

import session_pr_gate as gate
import github_reader as lib

REPO = "cl4uneck/pig-game-development"
OK = {"accepted", "exempt_bot", "exempt_existing"}
DESCRIPTIONS = {
    "invalid_relay_author": "invalid_relay_author: specify one Relay-Author. Both logins must be distinct team members.",
}


def pull(gh, number):
    data = gate.get(gh, f"repos/{REPO}/pulls/{number}", paginate=False)
    if not isinstance(data, dict) or data.get("number") != number:
        raise ValueError("invalid pull request")
    head, base, user = data.get("head"), data.get("base"), data.get("user")
    if not all(isinstance(x, dict) for x in (head, base, user)):
        raise ValueError("incomplete pull request")
    sha = head.get("sha")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("invalid head SHA")
    if data.get("state") != "open" or base.get("ref") != "main":
        return None
    return {"number": number, "head": sha, "base": base["ref"], "body": data.get("body") or "",
            "created_at": data.get("created_at"),
            "author": user.get("login"), "author_type": user.get("type")}


def status(gh, pr, state, description):
    code, _, _ = gh.api("POST", f"repos/{REPO}/statuses/{pr['head']}", {
        "state": state, "context": "session publication",
        "description": description[:140],
    }, False)
    if code != 201:
        raise ValueError(f"status update failed: HTTP {code}")


def evaluate(gh, number, expected_head, *, reconcile=False):
    # The workflow serializes this entire operation per PR across all event types.
    for _ in range(3):
        pr = pull(gh, number)
        if pr is None:
            return "closed"
        if pr["head"] != expected_head:
            raise ValueError("PR head changed; a new event must evaluate it")
        if not reconcile:
            status(gh, pr, "pending", "Checking session publication")
        try:
            associated = gate.get(gh, f"repos/{REPO}/commits/{pr['head']}/pulls")
            if not isinstance(associated, list) or not all(isinstance(p, dict) for p in associated):
                raise ValueError("invalid associated PR list")
            same_head = [p for p in associated if p.get("state") == "open"
                         and (p.get("base") or {}).get("ref") == "main"
                         and (p.get("head") or {}).get("sha") == pr["head"]]
            if len(same_head) != 1 or same_head[0].get("number") != number:
                result = "ambiguous_head"
            else:
                sha, activated = gate.activation(gh, REPO)
                result = gate.check(gh, REPO, sha, activated, pr) if activated else "publication_unavailable"
        except (ValueError, OSError, lib.GitHubError):
            result = "publication_unavailable"
        current = pull(gh, number)
        if current is None:
            return "closed"
        if any(current[key] != pr[key] for key in ("head", "base", "body", "author", "author_type")):
            continue
        state = "success" if result in OK else "failure"
        description = DESCRIPTIONS.get(result, result)
        previous = _latest(gh, pr["head"]) if reconcile else {}
        if (previous.get("state"), previous.get("description")) != (state, description):
            status(gh, pr, state, description)
        return result
    raise ValueError("PR changed repeatedly during evaluation")


def _main_push(gh, event_name, event):
    if event_name != "push" or event.get("ref") != "refs/heads/main":
        raise ValueError("unexpected event")
    before, after = event.get("before"), event.get("after")
    if not all(isinstance(s, str) and re.fullmatch(r"[0-9a-f]{40}", s) and int(s, 16)
               for s in (before, after)):
        raise ValueError("invalid push SHA")
    comparison = gate.get(gh, f"repos/{REPO}/compare/{before}...{after}", paginate=False)
    if not isinstance(comparison, dict):
        raise ValueError("invalid comparison")
    commits, files, total = comparison.get("commits"), comparison.get("files"), comparison.get("total_commits")
    if (not isinstance(commits, list) or not isinstance(files, list) or type(total) is not int
            or not 0 < total <= 250 or len(commits) != total or len(files) >= 300
            or (comparison.get("base_commit") or {}).get("sha") != before
            or (comparison.get("merge_base_commit") or {}).get("sha") != before
            or comparison.get("status") != "ahead"
            or not isinstance(commits[-1], dict) or commits[-1].get("sha") != after
            or not all(isinstance(f, dict) and isinstance(f.get("filename"), str)
                       and isinstance(f.get("status"), str) for f in files)):
        raise ValueError("incomplete or non-fast-forward push comparison")
    publications = {}
    for file in files:
        path = file["filename"]
        match = gate.validator.PATH.fullmatch(path) if file["status"] == "added" else None
        if match:
            publications[path.removeprefix("logs/sessions/").removesuffix(".json")] = match.group(2).casefold()
    return publications


def _latest(gh, head):
    statuses = gate.get(gh, f"repos/{REPO}/commits/{head}/statuses")
    if not isinstance(statuses, list) or not all(isinstance(item, dict) for item in statuses):
        raise ValueError("invalid status list")
    return next((item for item in statuses if item.get("context") == "session publication"), {})


def _workflow_prs(gh, run):
    if not isinstance(run, dict) or run.get("event") != "pull_request":
        return []
    sha = run.get("head_sha")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha) or not int(sha, 16):
        return []
    candidates = run.get("pull_requests", [])
    # Fork runs can omit the PR association. A commit can also be an ancestor
    # of unrelated PR heads, so re-read each PR and require the exact run SHA.
    if candidates == []:
        candidates = gate.get(gh, f"repos/{REPO}/commits/{sha}/pulls")
    if not isinstance(candidates, list):
        raise ValueError("invalid workflow PR list")
    seen = set()
    selected = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or not isinstance(candidate.get("base", {}), dict):
            raise ValueError("invalid workflow PR")
        if candidate.get("base", {}).get("ref", "main") != "main":
            continue
        number = candidate.get("number")
        if type(number) is not int or number < 1:
            raise ValueError("invalid workflow PR number")
        if number in seen:
            continue
        seen.add(number)
        pr = pull(gh, number)
        if pr and pr["head"] == sha:
            selected.append({"number": number, "sha": pr["head"]})
    return selected


def discover(gh, event_name, event):
    if event_name == "pull_request_target":
        number = event.get("number")
        if event.get("action") != "edited" or type(number) is not int or number < 1:
            raise ValueError("invalid PR edit")
        pr = pull(gh, number)
        return [{"number": number, "sha": pr["head"]}] if pr else []
    if event_name == "workflow_run":
        return _workflow_prs(gh, event.get("workflow_run"))
    if event_name == "push":
        publications = _main_push(gh, event_name, event)
        if not publications:
            return []
    elif event_name == "repository_dispatch":
        payload = event.get("client_payload") or {}
        sid = payload.get("session_id") if isinstance(payload, dict) else None
        match = gate.validator.PATH.fullmatch(f"logs/sessions/{sid}.json") if isinstance(sid, str) else None
        if event.get("action") != "session-log-published" or not match:
            raise ValueError("invalid publication dispatch")
        # Payload is a selection hint only. Evaluation resolves both trusted heads.
        publications = {sid: match.group(2).casefold()}
    elif event_name in {"schedule", "workflow_dispatch"}:
        publications = None
    else:
        raise ValueError("unexpected event")
    prs = gate.get(gh, f"repos/{REPO}/pulls", {"state": "open", "base": "main"})
    if not isinstance(prs, list):
        raise ValueError("invalid open PR list")
    numbers = [p.get("number") for p in prs if isinstance(p, dict)]
    if len(numbers) != len(prs) or any(type(n) is not int or n < 1 for n in numbers) or len(set(numbers)) != len(numbers):
        raise ValueError("incomplete open PR list")
    selected = []
    for pr in prs:
        head = (pr.get("head") or {}).get("sha")
        if not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}", head):
            raise ValueError("invalid PR head SHA")
        # A commit status says nothing about the current PR body. Even a
        # publication for the old ID must recheck a previously green head.
        if publications is not None:
            sid = gate.session_id(pr.get("body"))
            user = pr.get("user")
            contributor = gate.relay_author(pr.get("body"))
            if contributor is None and isinstance(user, dict):
                contributor = user.get("login")
            matches = (sid in publications and isinstance(contributor, str)
                       and contributor.casefold() == publications[sid])
            if not matches and _latest(gh, head).get("state") != "success":
                continue
        selected.append({"number": pr["number"], "sha": head})
    if len(selected) > 256:
        raise ValueError("more than 256 open PRs; reconciliation requires batching")
    return selected


def main():
    gh = lib.GitHub(REPO)
    if sys.argv[1:] == ["discover"]:
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as stream:
            event = json.load(stream)
        numbers = discover(gh, os.environ["GITHUB_EVENT_NAME"], event)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            stream.write("prs=" + json.dumps(numbers, separators=(",", ":")) + "\n")
        return
    if (len(sys.argv) != 4 or sys.argv[1] != "evaluate" or not re.fullmatch(r"[1-9][0-9]*", sys.argv[2])
            or not re.fullmatch(r"[0-9a-f]{40}", sys.argv[3])):
        raise ValueError("expected discover or evaluate PR_NUMBER HEAD_SHA")
    print(evaluate(gh, int(sys.argv[2]), sys.argv[3],
                   reconcile=os.getenv("GITHUB_EVENT_NAME") not in {"workflow_run", "pull_request_target"}))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, lib.GitHubError) as exc:
        sys.exit(str(exc))
