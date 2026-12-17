"""Publish the session gate as a GitHub commit status; run only from trusted main."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import os
import re

import session_pr_gate as gate
import swarm_lib as lib

REPO = "cl4uneck/pig-game-development"
OK = {"accepted", "exempt_bot", "exempt_existing"}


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
            "created_at": data.get("created_at"), "updated_at": data.get("updated_at"),
            "author": user.get("login"), "author_type": user.get("type")}


def status(gh, pr, state, description):
    code, _, _ = gh.api("POST", f"repos/{REPO}/statuses/{pr['head']}", {
        "state": state, "context": "session publication",
        "description": description[:140],
    }, False)
    if code != 201:
        raise ValueError(f"status update failed: HTTP {code}")


def evaluate(gh, number, expected_head):
    # The workflow serializes this entire operation per PR across all event types.
    for _ in range(3):
        pr = pull(gh, number)
        if pr is None:
            return "closed"
        if pr["head"] != expected_head:
            raise ValueError("PR head changed; a new event must evaluate it")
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
        except (ValueError, lib.GitHubError):
            result = "publication_unavailable"
        current = pull(gh, number)
        if current is None:
            return "closed"
        if current != pr:
            continue
        status(gh, pr, "success" if result in OK else "failure", result)
        return result
    raise ValueError("PR changed repeatedly during evaluation")


def discover(gh, event_name, event):
    if event_name == "pull_request_target":
        number = (event.get("pull_request") or {}).get("number")
        if type(number) is not int or number < 1:
            raise ValueError("invalid event PR number")
        pr = pull(gh, number)
        return [{"number": number, "sha": pr["head"]}] if pr else []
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
    if not publications:
        return []
    prs = gate.get(gh, f"repos/{REPO}/pulls", {"state": "open", "base": "main"})
    if not isinstance(prs, list):
        raise ValueError("invalid open PR list")
    numbers = [p.get("number") for p in prs if isinstance(p, dict)]
    if len(numbers) != len(prs) or any(type(n) is not int or n < 1 for n in numbers) or len(set(numbers)) != len(numbers):
        raise ValueError("incomplete open PR list")
    selected = []
    for pr in prs:
        marker = lib.parse_marker(pr.get("body") or "", "pr") or {}
        sid = marker.get("session")
        user = pr.get("user")
        if (isinstance(sid, str) and sid in publications and isinstance(user, dict)
                and isinstance(user.get("login"), str)
                and user["login"].casefold() == publications[sid]):
            head = (pr.get("head") or {}).get("sha")
            if not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}", head):
                raise ValueError("invalid PR head SHA")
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
    print(evaluate(gh, int(sys.argv[2]), sys.argv[3]))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, lib.GitHubError) as exc:
        sys.exit(str(exc))
