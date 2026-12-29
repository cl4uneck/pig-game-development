"""Shared validation and subprocess boundaries for the two relay commands."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile

import flow_push_guard as guard
from session_usage import mirror_urls

import session_pr_gate as gate

TOOLS = Path(__file__).resolve().parent
REPOS = {"dev": "pig-game-development", "base": "pig-game-base"}
REPORT_TYPES = {".json", ".xml", ".log", ".txt", ".md"}


def parser(description, *, staging):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--repo", required=True, choices=REPOS)
    p.add_argument("--branch", required=not staging)
    p.add_argument("--repo-root", type=Path)
    p.add_argument("--vps-host", default="pig-git@51.170.177.224")
    p.add_argument("--submissions-root", default="/srv/pig-mirror/submissions")
    p.add_argument("--ssh-key", type=Path)
    p.add_argument("--ssh-config", type=Path, help="SSH config to use instead of the key-only defaults")
    p.add_argument("--dry-run", action="store_true")
    return p


def run(cmd, root=None, **kwargs):
    return subprocess.run(cmd, cwd=root, check=True, stdout=subprocess.PIPE,
                          encoding="utf-8", **kwargs).stdout.removesuffix("\n")


def summary(manifest):
    public = ("repo", "branch", "slug", "head_sha", "base_sha", "author_handle", "session_id",
              "pr_title", "has_analytics_bundle", "has_unity_report", "created_at_utc")
    print(json.dumps({k: manifest[k] for k in public if k in manifest}, indent=2))


def current_task(args, manifest, *, publisher=None, allow_confirmation=False):
    if args.repo == "base":
        return {}
    try:
        if publisher is None:
            _, lease = guard.receipt()
            if args.flow_task is not None:
                guard.require(lease["id"] == args.flow_task)
            binding = guard.relay_binding(lease, manifest)
            guard.require(manifest.setdefault("assignment", binding) == binding)
        task = guard.relay_task(manifest, gate.load_humans(), staging=publisher is None, publisher=publisher,
                                allow_confirmation=allow_confirmation)
        base = task["baseSha"]
        guard.require(isinstance(base, str) and re.fullmatch("[0-9a-f]{40}", base))
        run(["git", "--no-replace-objects", "merge-base", "--is-ancestor", base, manifest["head_sha"]],
            args.repo_root)
        return task
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, subprocess.SubprocessError):
        raise ValueError("Unable to verify current Flow assignment. Check the lease and stage again.") from None


def push_url(args, remote, *, mirror):
    repo = REPOS[args.repo]
    url = run(["git", "remote", "get-url", "--push", "--all", remote], args.repo_root)
    if mirror:
        if remote != "pig-vps" or url not in mirror_urls(repo):
            raise ValueError("Expected the official pig-vps mirror push URL")
    else:
        github = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                            + "cl4uneck/" + repo + r"(?:\.git)?")
        if not github.fullmatch(url):
            raise ValueError(f"Expected one GitHub push URL for {repo} on {remote}")
        if not github.fullmatch(run(["git", "remote", "get-url", "--all", remote], args.repo_root)):
            raise ValueError("Expected one GitHub fetch URL")
    return url


def remote_head(root, url, ref, env):
    line = run(["git", "ls-remote", "--refs", url, ref], root, env=env)
    if not line:
        return None
    match = re.fullmatch(r"([0-9a-f]{40})\t" + re.escape(ref), line)
    if not match or not int(match[1], 16):
        raise ValueError("Unexpected remote branch response")
    return match[1]


def push_or_recheck(args, remote, source, head, *, env, before_push, expected=None):
    root = args.repo_root
    ref = "refs/heads/" + args.branch
    url = push_url(args, remote, mirror=source == "HEAD")
    old = remote_head(root, url, ref, env)
    if expected is not None and old != expected:
        raise ValueError("Remote branch differs from the open PR")
    if run(["git", "rev-parse", source], root) != head:
        raise ValueError("Local ref changed during review")
    before_push()
    if old != head:
        run(["git", "push", remote, f"{source}:{ref}"], root, env=env)
    else:
        # Git sends no records for a no-op push. Replay one exact LF record through
        # the installed hook, including the trusted main verifier and LFS.
        with tempfile.TemporaryDirectory(prefix="pig-recheck-") as tmp:
            record = Path(tmp) / "refs"
            record.write_bytes(f"{source} {head} {ref} {head}\n".encode())
            run(["git", "hook", "run", f"--to-stdin={record}", "pre-push", "--", remote, url], root, env=env)
    if remote_head(root, url, ref, env) != head:
        raise ValueError("Remote branch changed during publication")


def ssh_binary():
    if os.name != "nt":
        return "ssh", "/dev/null"
    git = shutil.which("git")
    if git:
        for parent in Path(git).resolve().parents:
            bundled = parent / "usr/bin/ssh.exe"
            if bundled.is_file():
                return bundled.as_posix(), "/dev/null"
            if parent.name.lower() == "git":
                break
    native = Path(shutil.which("ssh") or "ssh.exe")
    return native.as_posix(), "/dev/null" if native.parent.as_posix().lower().endswith("/usr/bin") else "NUL"


def prepare(args, remote, *, staging):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", remote):
        raise ValueError("Expected a Git remote name")
    if not re.fullmatch(r"(?:[A-Za-z0-9_][\w.-]*@)?[A-Za-z0-9][A-Za-z0-9.-]*", args.vps_host):
        raise ValueError("Invalid VPS host")
    base = PurePosixPath(args.submissions_root)
    if not base.is_absolute() or ".." in base.parts or not re.fullmatch(r"/[A-Za-z0-9_./-]+", str(base)):
        raise ValueError("Expected an absolute submissions root without '..'")
    if args.repo_root is None:
        args.repo_root = Path(run(["git", "rev-parse", "--show-toplevel"]))
        if not staging and args.repo == "base" and args.repo_root.name == REPOS["dev"]:
            args.repo_root = args.repo_root.parent / REPOS["base"]
    args.repo_root = args.repo_root.expanduser().resolve()
    if staging:
        current = run(["git", "branch", "--show-current"], args.repo_root)
        if args.branch is None:
            args.branch = current
        if args.branch != current:
            raise ValueError("--branch must match the checked-out branch")
    if (not re.fullmatch(r"task/[A-Za-z0-9_-][A-Za-z0-9._-]*", args.branch)
            or ".." in args.branch or args.branch.endswith((".", ".lock"))):
        raise ValueError("Expected a safe task/<name> branch")
    args.slug = args.branch.replace("/", "__")
    args.target = base / args.repo / args.slug
    executable, null_config = ssh_binary()
    args.ssh = [executable, "-o", "BatchMode=yes"]
    key = Path.home() / ".ssh/pig_external_ed25519"
    if not staging and args.ssh_key is None and key.is_file():
        args.ssh_key = key
    if args.ssh_config:
        config = args.ssh_config.expanduser().resolve()
        if not config.is_file():
            raise ValueError("SSH config does not exist")
        args.ssh += ["-F", config.as_posix()]
    elif args.ssh_key:
        args.ssh += ["-F", null_config]
    if args.ssh_key:
        key = args.ssh_key.expanduser().resolve()
        if not key.is_file():
            raise ValueError("SSH key does not exist")
        args.ssh += ["-o", "IdentitiesOnly=yes", "-i", key.as_posix()]
    args.git_env = dict(os.environ, GIT_SSH_COMMAND=shlex.join(args.ssh))
    args.dev_root = args.repo_root if args.repo == "dev" else args.repo_root.parent / REPOS["dev"]


def author_from_body(body, expected, team):
    author = gate.relay_author(body)
    if not author or author.lower() not in team or (expected is not None and author.lower() != expected.lower()):
        raise ValueError("Expected one Relay-Author matching the team member who authored the submission")
    if not any(re.search(r"\b(?:Closes|Refs)\b", line, re.I) for line in gate.unfenced_lines(body)
               if not line.lstrip().startswith(">")):
        raise ValueError("Expected Closes or Refs in PR body")
    return author


def session_path(sid, author):
    path = f"logs/sessions/{sid}.json"
    match = gate.validator.PATH.fullmatch(path)
    if not match or match[2].lower() != author.lower():
        raise ValueError("Expected one valid Session-ID for the relay author")
    return Path(path)


def log_command(path, root, *, check):
    cmd = [sys.executable, str(TOOLS / "log_session.py")]
    if root != TOOLS.parent:
        cmd += ["--root", str(root)]
    return cmd + ["publish", "--session", str(path)] + (["--check"] if check else [])


def analytics(action, directory, dev_root):
    return [sys.executable, str(TOOLS / "dev_analytics.py"), "sync",
            "--state-dir", str(dev_root / "logs/analytics"), "--local-dir", str(dev_root / ".analytics-local"),
            f"--{action}-bundle", str(directory / "analytics.bundle")]


def cli(main):
    try:
        main()
    except (ValueError, OSError, EOFError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        sys.exit(f"Relay stopped: {exc}")
