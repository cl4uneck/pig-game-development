#!/usr/bin/env python3
"""Verify a mirror submission, review its contents, then publish it with confirmation."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile

import log_session
import relay_common as relay
import session_pr_gate as gate

MAX_ENTRIES = 200
MAX_FILE = 20 * 1024 * 1024
MAX_TOTAL = 50 * 1024 * 1024
RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]) *(?:\.|$)", re.I)


def unpack(stream, directory):
    # Copy only regular submission files. Never restore links, modes or ownership.
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        total = 0
        for count, entry in enumerate(archive, 1):
            total += entry.size
            if count > MAX_ENTRIES or not 0 <= entry.size <= MAX_FILE or total > MAX_TOTAL:
                raise ValueError("Submission exceeds archive limits")
            path = PurePosixPath(entry.name)
            if (path.is_absolute() or ".." in path.parts or "\\" in entry.name or ":" in entry.name
                    or any(part.endswith((".", " ")) or RESERVED.match(part) for part in path.parts)):
                raise ValueError("Unsafe submission path")
            if entry.isdir():
                continue
            allowed = (str(path) in {"manifest.json", "PR_BODY.md", "analytics.bundle"}
                       or gate.validator.PATH.fullmatch(str(path))
                       or (path.parts[:1] == ("unity_gate",) and path.suffix.lower() in relay.REPORT_TYPES))
            if not entry.isfile() or not allowed:
                raise ValueError("Unexpected submission entry")
            dest = directory / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(entry) as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)


def download(args, directory):
    with tempfile.TemporaryFile() as stream:
        subprocess.run([*args.ssh, "--", args.vps_host, f"tar -cf - -C {shlex.quote(str(args.target))} ."],
                       stdout=stream, check=True)
        stream.seek(0)
        unpack(stream, directory)


def read_submission(args, directory, team):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"),
                          object_pairs_hook=gate.validator.unique_fields)
    if (not isinstance(manifest, dict) or manifest.get("schema_version") != 1
            or manifest.get("branch") != args.branch or manifest.get("repo") != args.repo
            or manifest.get("slug") != args.slug or not isinstance(manifest.get("author_handle"), str)
            or not isinstance(manifest.get("pr_title"), str) or not manifest["pr_title"].strip()
            or not re.fullmatch("[0-9a-f]{40}", str(manifest.get("head_sha")))):
        raise ValueError("Invalid or mismatched relay manifest")
    if bool(manifest.get("has_analytics_bundle")) != (directory / "analytics.bundle").is_file():
        raise ValueError("Analytics bundle does not match manifest")
    body = (directory / "PR_BODY.md").read_text(encoding="utf-8")
    author = relay.author_from_body(body, manifest["author_handle"], team)
    sid = gate.session_id(body)
    relative = relay.session_path(sid, author)
    if sid != manifest.get("session_id"):
        raise ValueError("Session-ID mismatch")
    logs = list((directory / "logs/sessions").glob("*.json"))
    if logs and logs != [directory / relative]:
        raise ValueError("Unexpected session log")
    return manifest, body


def participants(team, author, reviewer):
    integrator = relay.run(["gh", "api", "user", "--jq", ".login"]).lower()
    if integrator not in team or integrator == author.lower():
        raise ValueError("Integrator must be a team member other than the relay author")
    remaining = team - {integrator, author.lower()}
    if reviewer is None:
        if len(remaining) != 1:
            raise ValueError("Cannot infer a unique reviewer. Specify --reviewer")
        reviewer = next(iter(remaining))
    if reviewer.lower() not in remaining:
        raise ValueError("Reviewer must be a third team member")
    return integrator, reviewer


def branch_pulls(root, repo, branch, state):
    # Do not filter by base: a PR targeting the wrong branch is a conflict.
    endpoint = f"repos/{repo}/pulls?state={state}&head=cl4uneck:{branch}&per_page=2"
    return json.loads(relay.run(["gh", "api", endpoint], root), object_pairs_hook=relay.guard.unique_fields)


def open_pr(root, repo, manifest):
    branch = manifest["branch"]
    rows = branch_pulls(root, repo, branch, "open")
    if not isinstance(rows, list) or len(rows) > 1:
        raise ValueError("Ambiguous open PRs for the relay branch")
    if not rows:
        return None
    pr = rows[0]
    try:
        if (type(pr["number"]) is int and pr["number"] > 0 and pr["state"] == "open"
                and pr["base"]["repo"]["full_name"] == pr["head"]["repo"]["full_name"] == repo
                and pr["base"]["ref"] == "main" and pr["head"]["ref"] == branch
                and re.fullmatch("[0-9a-f]{40}", pr["head"]["sha"])
                and (gate.relay_author(pr["body"]) or "").lower() == manifest["author_handle"].lower()):
            return pr
    except (KeyError, TypeError, AttributeError):
        pass
    raise ValueError("Conflicting PR for the relay branch")


def normalized_body(body):
    return body.replace("\r\n", "\n").rstrip("\n")


def preflight(args, repo, manifest, body, integrator, task):
    root = args.repo_root
    number, previous = task.get("pr"), task.get("sha")
    head = manifest["head_sha"]
    pr = open_pr(root, repo, manifest)
    if pr:
        user = pr.get("user")
        login = user.get("login") if isinstance(user, dict) else None
        if not isinstance(login, str) or login.lower() != integrator.lower():
            raise ValueError("Open PR author does not match the authenticated integrator")
    if args.repo == "base":
        # Without a Flow record, the verified open PR pins the previous head.
        if pr:
            relay.run(["git", "--no-replace-objects", "merge-base", "--is-ancestor", pr["head"]["sha"], head], root)
        elif branch_pulls(root, repo, manifest["branch"], "closed") != []:
            raise ValueError("Cannot reuse a relay branch with a closed PR")
    elif number is not None or previous is not None:
        if (type(number) is not int or number <= 0 or not isinstance(previous, str)
                or not re.fullmatch("[0-9a-f]{40}", previous) or not pr or pr["number"] != number
                or pr["head"]["sha"] not in (previous, head)):
            raise ValueError("Flow PR or previous head mismatch")
        relay.run(["git", "--no-replace-objects", "merge-base", "--is-ancestor", previous, head], root)
    # A lost create response and a post-submit retry can only be reconciled
    # against the exact submission, including Session-ID and all evidence.
    if args.repo == "dev" and pr and (number is None or task["status"] in {"submitted", "review"}):
        if (pr["head"]["sha"] != head or pr.get("title") != manifest["pr_title"]
                or normalized_body(pr["body"]) != normalized_body(body)):
            raise ValueError("Open PR does not match this submission")
    return (pr["number"], pr["head"]["sha"]) if pr else (None, None)


def review_log(root, ref, manifest, remote):
    base = manifest.get("base_sha")
    start = f"{remote}/main"
    if base is not None:
        if not isinstance(base, str) or not re.fullmatch("[0-9a-f]{40}", base):
            raise ValueError("Invalid manifest base SHA")
        try:
            current = relay.run(["git", "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/main"], root)
        except subprocess.CalledProcessError:
            current = None
        if current != base:
            print(f"{remote}/main differs or is missing. Staged base: {base}")
            relay.run(["git", "merge-base", "--is-ancestor", base, ref], root)
            start = base
    print(relay.run(["git", "log", "--stat", f"{start}..{ref}"], root))


def publish(args, directory, manifest, body, ref, integrator, reviewer):
    root = args.repo_root
    remote = args.github_remote
    relay.push_url(args, remote, mirror=False)
    repo = "cl4uneck/" + relay.REPOS[args.repo]
    task = relay.current_task(args, manifest, publisher=integrator, allow_confirmation=True).copy()
    number, old = preflight(args, repo, manifest, body, integrator, task)
    if task.get("status") in {"submitted", "review"}:
        print(f"PR URL: https://github.com/{repo}/pull/{number}\nPR #{number}\nHEAD SHA: {old}")
        print("Already submitted. Verified read-only.")
        return

    publish_log = import_bundle = None
    log = directory / relay.session_path(manifest["session_id"], manifest["author_handle"])
    if args.repo == "dev" or log.is_file():
        if not log.is_file():
            raise ValueError("Missing session log")
        relay.run(relay.log_command(log, args.dev_root, check=True), root)
    if args.repo == "dev":
        publish_log = relay.log_command(log, root, check=False) + ["--github-remote", remote]
    if (directory / "analytics.bundle").is_file():
        import_bundle = relay.analytics("import", directory, args.dev_root)
    fields = ["--title", manifest["pr_title"], "--body-file", str(directory / "PR_BODY.md")]
    if number:
        change = ["gh", "pr", "edit", str(number), "--repo", repo, *fields]
    else:
        change = ["gh", "pr", "create", "--repo", repo, "--base", "main", "--head", args.branch,
                  *fields, "--reviewer", reviewer]
    relay.summary(manifest)
    review_log(root, ref, manifest, remote)
    print("PR_BODY.md\n" + body)
    print(f"Integrator: {integrator}\nRelay author: {manifest['author_handle']}\nReviewer: {reviewer}")
    print(f"git push {remote} {ref}:refs/heads/{args.branch}")
    for command in (publish_log, import_bundle, change):
        if command:
            print(shlex.join(command))
    if args.dry_run:
        print("Dry run: no GitHub writes.")
        return
    prompt = "Publish branch, session log, and create or update PR on GitHub? [y/N]: "
    if not args.yes and input(prompt).strip().lower() not in {"y", "yes"}:
        print("Cancelled.")
        return
    if preflight(args, repo, manifest, body, integrator, task) != (number, old):
        raise ValueError("PR changed during review")

    def require_write():
        # Each external write has its own check. Flow and GitHub do not
        # provide a shared transaction spanning the check and the command.
        live = relay.current_task(args, manifest, publisher=integrator)
        if any(live.get(key) != task.get(key) for key in ("status", "baseSha", "pr", "sha")):
            raise ValueError("Flow assignment changed during publication")

    env = dict(os.environ)
    if args.repo == "dev":
        env["PIG_RELAY_PUBLISH_DIR"] = str(directory)
    relay.push_or_recheck(args, remote, ref, manifest["head_sha"], env=env, expected=old,
                          before_push=require_write)
    if publish_log:
        require_write()
        # Run the CLI in process so retries and dispatch share the pinned assignment.
        if log_session.main(publish_log[2:], before_write=require_write):
            raise ValueError("Session log publication failed")
    if import_bundle:
        require_write()
        relay.run(import_bundle, root)
        print("Analytics imported into", args.dev_root / "logs/analytics/events")
    require_write()
    url = relay.run(change, root)
    match = re.fullmatch(rf"https://github\.com/{repo}/pull/([1-9][0-9]*)/?", url)
    if not match or (number is not None and number != int(match[1])):
        raise ValueError("Unexpected gh response. Verify the PR before retrying")
    final = open_pr(root, repo, manifest)
    if not final or final["number"] != int(match[1]) or final["head"]["sha"] != manifest["head_sha"]:
        raise ValueError("Published PR head or number mismatch")
    print(f"PR URL: {url}\nPR #{match[1]}\nHEAD SHA: {manifest['head_sha']}")
    if args.repo == "base":
        print("Follow the agreed pig-game-base submission process.")
        return
    print(f"{manifest['author_handle']}: use this PR and SHA in the private submission request.")
    print('python3 tools/flow.py submit --input "$SUBMIT_REQUEST" --worktree "$TASK_WORKTREE"')


def main(argv=None):
    p = relay.parser(__doc__, staging=False)
    p.add_argument("--github-remote", default="origin")
    p.add_argument("--reviewer")
    p.add_argument("--yes", action="store_true")
    args = p.parse_args(argv)
    relay.prepare(args, args.github_remote, staging=False)
    root = args.repo_root
    with tempfile.TemporaryDirectory(prefix="pig-relay-") as tmp:
        directory = Path(tmp)
        download(args, directory)
        team = gate.load_humans()
        manifest, body = read_submission(args, directory, team)
        integrator, reviewer = participants(team, manifest["author_handle"], args.reviewer)
        ref = f"refs/relay/{args.branch}"
        if relay.run(["git", "for-each-ref", "--format=%(refname)", ref], root):
            raise ValueError("Relay ref already in use")
        url = f"ssh://{args.vps_host}/srv/pig-mirror/repos/{relay.REPOS[args.repo]}.git"
        relay.run(["git", "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                   url, f"refs/heads/{args.branch}:{ref}"], root, env=args.git_env)
        head = None
        try:
            head = relay.run(["git", "rev-parse", ref], root)
            if head != manifest["head_sha"]:
                raise ValueError("Mirror HEAD does not match manifest")
            publish(args, directory, manifest, body, ref, integrator, reviewer)
        finally:
            relay.run(["git", "update-ref", "-d", ref, *([head] if head else [])], root)


if __name__ == "__main__":
    relay.cli(main)
