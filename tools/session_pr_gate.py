"""Read-only session publication gate for pull requests targeting main."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import base64
import binascii
import json
import re
from datetime import timedelta
from pathlib import Path

import session_log_validator as validator
import session_store
from review_policy import HUMANS_PATH, parse_humans, ts

POLICY_PATH = "tools/session_pr_gate.py"


class GateUnavailable(ValueError):
    """GitHub did not provide a complete response."""


def get(gh, path, fields=None, paginate=True):
    status, data, headers = gh.api("GET", path, fields, paginate)
    if status != 200 or 'rel="next"' in headers.get("link", ""):
        raise GateUnavailable(f"GET {path}: incomplete response ({status})")
    return data


def activation(gh, repo):
    """Use GitHub's merge time, not a timestamp supplied in a log or commit."""
    ref = get(gh, f"repos/{repo}/git/ref/heads/main", paginate=False)
    sha = (ref.get("object") or {}).get("sha") if isinstance(ref, dict) else None
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("invalid main ref")
    commits = get(gh, f"repos/{repo}/commits", {"sha": sha, "path": POLICY_PATH, "per_page": 100})
    if not isinstance(commits, list):
        raise ValueError("invalid policy history")
    if not commits:
        return sha, None
    first = commits[-1].get("sha") if isinstance(commits[-1], dict) else None
    if not isinstance(first, str) or not re.fullmatch(r"[0-9a-f]{40}", first):
        raise ValueError("invalid policy commit")
    pulls = get(gh, f"repos/{repo}/commits/{first}/pulls")
    if not isinstance(pulls, list):
        raise ValueError("invalid policy pull requests")
    matches = [p for p in pulls if isinstance(p, dict) and p.get("merged_at")
               and (p.get("base") or {}).get("ref") == "main"]
    if len(matches) != 1 or ts(matches[0]["merged_at"]) is None:
        raise ValueError("cannot determine unique policy merge time")
    return sha, matches[0]["merged_at"]


def unfenced_lines(body):
    fence = None
    for line in (body or "").splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + fence + r"[ \t]*", line):
                fence = None
            continue
        opening = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if opening:
            marker = opening[1]
            fence = marker[0] + "{" + str(len(marker)) + ",}"
        else:
            yield line


def _field(body, prefix):
    """One standalone field in the PR template. Ignore quoted or fenced examples."""
    found = None
    for line in unfenced_lines(body):
        if line.startswith(prefix):
            if found is not None:
                return ""  # ambiguous
            found = line.removeprefix(prefix).strip()
    return found


def session_id(body):
    return _field(body, "Session-ID:")


def relay_author(body: str) -> str | None:
    return _field(body, "Relay-Author:")


def load_humans(path: Path | None = None) -> set[str]:
    return parse_humans((path or HUMANS_PATH).read_text(encoding="utf-8"))


def _session_head(gh, repo):
    status, ref, headers = gh.api("GET", f"repos/{repo}/git/ref/heads/session-logs", None, False)
    if status == 404:
        return None  # Expected before the first publication. Only the ref may be missing.
    if (status != 200 or 'rel="next"' in headers.get("link", "") or not isinstance(ref, dict)
            or ref.get("truncated")):
        raise GateUnavailable("cannot resolve session-logs")
    obj = ref.get("object")
    sha = obj.get("sha") if isinstance(obj, dict) else None
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise GateUnavailable("invalid session-logs ref")
    return sha


def _publication(gh, repo, sha, sid):
    commit = get(gh, f"repos/{repo}/git/commits/{sha}", paginate=False)
    tree = commit.get("tree") if isinstance(commit, dict) else None
    tree_sha = tree.get("sha") if isinstance(tree, dict) else None
    if not isinstance(tree_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", tree_sha):
        raise GateUnavailable("incomplete publication tree")
    for part, mode, kind in (("logs", "040000", "tree"), ("sessions", "040000", "tree"),
                             (sid + ".json", "100644", "blob")):
        tree = get(gh, f"repos/{repo}/git/trees/{tree_sha}", paginate=False)
        if not isinstance(tree, dict) or tree.get("truncated") or not isinstance(tree.get("tree"), list):
            raise GateUnavailable("incomplete publication tree")
        if not all(isinstance(item, dict) and isinstance(item.get("path"), str) for item in tree["tree"]):
            raise GateUnavailable("incomplete publication entries")
        matches = [item for item in tree["tree"] if item["path"].casefold() == part.casefold()]
        if not matches:
            return None
        if (len(matches) != 1 or matches[0]["path"] != part
                or matches[0].get("mode") != mode or matches[0].get("type") != kind):
            raise ValueError("invalid publication entry")
        if kind == "blob" and (type(matches[0].get("size")) is not int
                               or matches[0]["size"] > validator.MAX_BYTES):
            raise ValueError("invalid publication entry")
        tree_sha = matches[0].get("sha")
        if not isinstance(tree_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", tree_sha):
            raise ValueError("invalid publication entry")
    data = get(gh, f"repos/{repo}/git/blobs/{tree_sha}", paginate=False)
    if (not isinstance(data, dict) or data.get("truncated") or data.get("encoding") != "base64"
            or not isinstance(data.get("content"), str)):
        raise GateUnavailable("incomplete publication blob")
    raw = base64.b64decode("".join(data["content"].split()), validate=True)
    if len(raw) != matches[0]["size"]:
        raise GateUnavailable("incomplete publication blob")
    return raw


def check(gh, repo, main_sha, activated, pr, humans: set[str] | None = None):
    if pr.get("author_type") == "Bot":
        return "exempt_bot"
    created, cutoff = ts(pr.get("created_at")), ts(activated)
    if not created or not cutoff:
        return "invalid_pr_time"
    if created < cutoff:
        return "exempt_existing"
    author = str(pr.get("author") or "")
    relay = relay_author(pr.get("body"))
    if relay is not None:
        # A relay requires one explicit author and a different team member as publisher.
        if not relay:
            return "invalid_relay_author"
        team = load_humans() if humans is None else {name.lower() for name in humans}
        if author.lower() == relay.lower() or not {author.lower(), relay.lower()} <= team:
            return "invalid_relay_author"
        author = relay
    sid = session_id(pr.get("body"))
    if not isinstance(sid, str):
        return "missing_session"
    path = f"logs/sessions/{sid}.json"
    if not validator.PATH.fullmatch(path):
        return "invalid_session"
    try:
        published = _publication(gh, repo, main_sha, sid)
        branch = _session_head(gh, repo)
        current = _publication(gh, repo, branch, sid) if branch else None
        if current is not None and published is not None and not session_store.equivalent(current, published):
            return "invalid_publication"
        raw = current if current is not None else published
        if raw is None:
            return "missing_publication"
        try:
            log = validator.validate_publication(path, raw)
        except ValueError:
            # The strict validator also rejects absent or malformed timestamps.
            if relay:
                data = json.loads(raw.decode("utf-8"), object_pairs_hook=validator.unique_fields)
                if isinstance(data, dict) and not ts(data.get("finished_at")):
                    return "old_publication"
            raise
        if str(log["contributor"]).casefold() != author.casefold():
            return "author_mismatch"
        finished = ts(log.get("finished_at"))
        earliest = created - timedelta(hours=72) if relay else created
        if not finished or finished < earliest:
            return "old_publication"
    except GateUnavailable:
        return "publication_unavailable"
    except (ValueError, KeyError, TypeError, binascii.Error, UnicodeError):
        return "invalid_publication"
    return "accepted"
