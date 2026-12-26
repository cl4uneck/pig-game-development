#!/usr/bin/env python3
"""Validate and stage a task branch and PR evidence on the team's mirror."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile

import relay_common as relay
import session_pr_gate as gate


def check_commits(root, author, team):
    commits = relay.run(["git", "log", "--format=%an%x00%ae", "origin/main..HEAD"], root)
    if not commits:
        raise ValueError("No commits in origin/main..HEAD")
    for line in commits.splitlines():
        name, _, email = line.lower().partition("\0")
        login = re.sub(r"^\d+\+", "", email.partition("@")[0])
        # Only positive matches to another login count. Display names often differ.
        if {name.strip(), login} & (team - {author.lower()}):
            raise ValueError("Commit author matches a different team member")


def redact_home(text, home):
    prefixes = {str(home), home.as_posix()}
    prefixes.update(json.dumps(str(home), ensure_ascii=ascii_only)[1:-1] for ascii_only in (False, True))
    pattern = "|".join(map(re.escape, sorted(prefixes, key=len, reverse=True)))
    return re.sub(pattern, "~", text, flags=re.I if home.drive else 0)


def is_link(path):
    # pathlib gained is_junction in Python 3.12.
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def copy_reports(source, target):
    if not source.is_dir() or is_link(source):
        raise ValueError("Expected a Unity report directory")
    for path in source.rglob("*"):
        if is_link(path):
            raise ValueError("Links are not allowed in Unity reports")
        if not path.is_file() or path.suffix.lower() not in relay.REPORT_TYPES:
            continue
        relative = path.relative_to(source)
        if any(part.startswith(".") for part in relative.parts):
            continue
        text = path.read_text(encoding="utf-8")
        if "\0" in text or gate.validator.SECRET.search(text):
            raise ValueError("Unity report contains binary data or possible credentials")
        dest = target / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(redact_home(text, Path.home()), encoding="utf-8")
    if not target.is_dir():
        raise ValueError("No supported Unity reports")


def stage(args, directory):
    root = args.repo_root
    if relay.run(["git", "status", "--porcelain"], root):
        raise ValueError("Expected a clean working tree")
    if not args.title.strip():
        raise ValueError("Expected a PR title")
    body = args.pr_body.read_bytes()
    text = body.decode("utf-8")
    team = gate.load_humans()
    author = relay.author_from_body(text, args.author, team)
    head = relay.run(["git", "rev-parse", "HEAD"], root)
    base = relay.run(["git", "rev-parse", "origin/main"], root)
    check_commits(root, author, team)
    sid = gate.session_id(text)
    if args.repo == "dev" and not args.session:
        raise ValueError("--session is required for dev")
    if args.session:
        if args.repo == "base" and sid is None:
            sid = args.session.stem
        relative = relay.session_path(sid, author)
        session = args.session.expanduser().absolute()
        for entry in (session, session.parent, session.parent.parent):
            if is_link(entry):
                raise ValueError("Links are not allowed in session paths")
        session = session.resolve()
        if not session.is_file() or session.parts[-3:] != relative.parts:
            raise ValueError("Expected logs/sessions/<Session-ID>.json")
        relay.run(relay.log_command(session, args.dev_root, check=True), root)
        dest = directory / relative
        dest.parent.mkdir(parents=True)
        shutil.copyfile(session, dest)
    (directory / "PR_BODY.md").write_bytes(body)
    if args.unity_report:
        copy_reports(args.unity_report, directory / "unity_gate")
    if args.export_analytics:
        relay.run(relay.analytics("export", directory, args.dev_root), root)
        if not (directory / "analytics.bundle").is_file():
            raise ValueError("Missing analytics export")
    manifest = dict(schema_version=1, repo=args.repo, branch=args.branch, slug=args.slug,
                    head_sha=head, base_sha=base, author_handle=author, flow_task_id=args.flow_task,
                    session_id=sid, pr_title=args.title, has_analytics_bundle=args.export_analytics,
                    has_unity_report=bool(args.unity_report), created_at_utc=datetime.now(timezone.utc).isoformat())
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def upload(args, directory):
    # Keep the incoming directory outside task__* so a branch ending in .new is safe.
    command = f"""set -e
parent={shlex.quote(str(args.target.parent))}
target={shlex.quote(str(args.target))}
mkdir -p -- "$parent"
old="$target.old.$$"
test ! -e "$old" && test ! -L "$old" || exit 1
incoming=$(mktemp -d "$parent/.new.XXXXXXXX")
cleanup() {{
    if [ -d "$old" ] && [ ! -e "$target" ]; then mv -T -- "$old" "$target"; fi
    rm -rf -- "$incoming"
}}
trap cleanup EXIT
tar -xf - -C "$incoming"
if [ -d "$target" ]; then mv -T -- "$target" "$old"; fi
mv -T -- "$incoming" "$target"
trap - EXIT
rm -rf -- "$old"
"""
    with tempfile.TemporaryFile() as stream:
        with tarfile.open(fileobj=stream, mode="w") as archive:
            archive.add(directory, arcname=".")
        stream.seek(0)
        subprocess.run([*args.ssh, "--", args.vps_host, command], stdin=stream, check=True)


def main(argv=None):
    p = relay.parser(__doc__, staging=True)
    p.add_argument("--title", required=True)
    p.add_argument("--pr-body", type=Path, required=True)
    p.add_argument("--session", type=Path)
    p.add_argument("--flow-task")
    p.add_argument("--author")
    p.add_argument("--unity-report", type=Path)
    p.add_argument("--export-analytics", action="store_true")
    p.add_argument("--remote", default="origin")
    args = p.parse_args(argv)
    relay.prepare(args, args.remote, staging=True)
    with tempfile.TemporaryDirectory(prefix="pig-stage-") as tmp:
        directory = Path(tmp)
        manifest = stage(args, directory)
        print(json.dumps(manifest, indent=2))
        push = ["git", "push", args.remote, f"HEAD:refs/heads/{args.branch}"]
        print(" ".join(push))
        print(f"Upload via SSH tar to {args.vps_host}:{args.target}/")
        if args.dry_run:
            print("Dry run: nothing pushed or uploaded.")
        else:
            if relay.run(["git", "rev-parse", "HEAD"], args.repo_root) != manifest["head_sha"]:
                raise ValueError("HEAD changed during staging")
            relay.run(push, args.repo_root, env=args.git_env)
            upload(args, directory)
            print(f"Staged {manifest['head_sha']} for {manifest['author_handle']}.")
        print(f"python3 tools/relay_pr.py --repo {args.repo} --branch {args.branch}")


if __name__ == "__main__":
    relay.cli(main)
