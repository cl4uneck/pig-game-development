#!/usr/bin/env python3
"""Enforce mandatory Git worktree workflow and block direct pushes to main.

Project rule:
- Work MUST happen in a dedicated Git worktree on a non-main branch.
- Pushing to main/master is FORBIDDEN unless explicitly requested by the repo owner.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

PROTECTED_BRANCHES = {"main", "master", "session-logs"}

PRE_PUSH_HOOK = Path(__file__).resolve().parents[1] / ".githooks/pre-push"


def run_git(cwd: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    return proc.returncode, (proc.stdout or proc.stderr).strip()


def inspect_checkout(cwd: Path) -> dict:
    rc, top = run_git(cwd, "rev-parse", "--show-toplevel")
    if rc != 0:
        return {"in_git_repo": False, "error": top}

    rc_dir, git_dir = run_git(cwd, "rev-parse", "--git-dir")
    if rc_dir != 0 or not git_dir:
        return {"in_git_repo": False, "error": git_dir or "Failed to resolve git-dir"}

    rc_common, common_dir = run_git(cwd, "rev-parse", "--git-common-dir")
    if rc_common != 0 or not common_dir:
        return {"in_git_repo": False, "error": common_dir or "Failed to resolve git-common-dir"}

    rc_sym, sym_ref = run_git(cwd, "symbolic-ref", "--quiet", "HEAD")
    if rc_sym == 0 and sym_ref.startswith("refs/heads/"):
        branch = sym_ref[len("refs/heads/") :]
    else:
        branch = ""

    rc_commit, commit_err = run_git(cwd, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    unborn_head = False
    head_error: str | None = None
    if rc_commit != 0:
        if branch:
            rc_ref, ref_out = run_git(cwd, "show-ref", "--exists", sym_ref)
            if rc_ref == 2:
                unborn_head = True
            elif rc_ref == 0:
                head_error = f"HEAD ref {sym_ref!r} exists but commit could not be read."
                if commit_err:
                    head_error = f"{head_error} ({commit_err})"
            else:
                head_error = ref_out or f"Failed to verify HEAD ref {sym_ref!r} (exit {rc_ref})."
        else:
            head_error = commit_err or "HEAD commit could not be read."

    git_dir_resolved = (cwd / git_dir).resolve()
    common_dir_resolved = (cwd / common_dir).resolve()
    is_linked_worktree = git_dir_resolved != common_dir_resolved
    is_protected = branch.casefold() in PROTECTED_BRANCHES

    result = {
        "in_git_repo": True,
        "toplevel": top,
        "branch": branch,
        "unborn_head": unborn_head,
        "is_linked_worktree": is_linked_worktree,
        "is_protected_branch": is_protected,
        "safe_for_work": is_linked_worktree and not is_protected and bool(branch) and head_error is None,
        "git_common_dir": str(common_dir_resolved),
    }
    if head_error is not None:
        result["error"] = head_error
    return result


def _normalize_target_ref(target_branch: str) -> tuple[str | None, str | None]:
    raw = target_branch.strip()
    if ":" in raw:
        raw = raw.split(":")[-1].strip()
    raw = raw.lstrip("+").strip()
    collapsed = re.sub(r"/+", "/", raw).strip("/")
    if not collapsed:
        return None, "BLOCKED: Empty or invalid target ref."
    parts = collapsed.split("/")
    if any(part in {".", ".."} for part in parts):
        return None, f"BLOCKED: Invalid dot component in target ref {target_branch!r}."
    lowered = collapsed.casefold()
    if lowered in {"refs", "refs/heads", "refs/remotes", "heads"}:
        return None, f"BLOCKED: Empty or invalid target ref {target_branch!r}."
    if lowered.startswith("refs/heads/"):
        lowered = lowered[len("refs/heads/") :]
    elif lowered.startswith("refs/remotes/"):
        rest = lowered[len("refs/remotes/") :]
        remote_parts = rest.split("/", 1)
        if len(remote_parts) != 2 or not remote_parts[1]:
            return None, f"BLOCKED: Invalid remote target ref {target_branch!r}."
        lowered = remote_parts[1]
    elif lowered.startswith("refs/"):
        lowered = lowered[len("refs/") :]
    elif lowered.startswith("heads/"):
        lowered = lowered[len("heads/") :]
    lowered = lowered.strip("/")
    if not lowered:
        return None, f"BLOCKED: Empty or invalid target ref {target_branch!r}."
    return lowered, None


def check_push_allowed(target_branch: str, owner_approved: bool) -> tuple[bool, str]:
    normalized, error = _normalize_target_ref(target_branch)
    if error is not None or normalized is None:
        return False, error or "BLOCKED: Invalid target ref."
    if normalized == "session-logs":
        return False, "BLOCKED: session-logs is reserved for log_session.py publish."
    if normalized in PROTECTED_BRANCHES:
        if normalized == "main" and (owner_approved or os.environ.get("PIG_ALLOW_MAIN_PUSH") == "1"):
            return True, f"Push to {normalized} allowed by explicit owner authorization."
        return False, f"BLOCKED: Direct push to {normalized!r} is forbidden without explicit owner request."
    return True, f"Push to feature branch {normalized!r} is allowed."


def install_pre_push_hook(cwd: Path) -> Path:
    info = inspect_checkout(cwd)
    if not info.get("in_git_repo"):
        raise RuntimeError(info.get("error", "Not inside a git repository"))
    hooks_dir = Path(info["git_common_dir"]) / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-push"
    try:
        existing_mode = stat.S_IMODE(os.stat(hook_path).st_mode) & 0o777
    except FileNotFoundError:
        hook_mode = 0o755
    else:
        hook_mode = existing_mode | stat.S_IXUSR
        if hook_mode & stat.S_IRGRP:
            hook_mode |= stat.S_IXGRP
        if hook_mode & stat.S_IROTH:
            hook_mode |= stat.S_IXOTH
    data = PRE_PUSH_HOOK.read_bytes()
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=str(hooks_dir),
            prefix=".pre-push.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.chmod(tmp_path, hook_mode)
        os.replace(tmp_path, hook_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return hook_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify mandatory worktree usage and main-branch push protection.")
    parser.add_argument("--cwd", default=".", help="Directory to inspect.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="Exit 0 only if inside a linked Git worktree on a non-main branch.")

    p_push = sub.add_parser("check-push", help="Check whether pushing to target branch is allowed.")
    p_push.add_argument("branch")
    p_push.add_argument("--owner-approved", action="store_true")

    sub.add_parser("install-hook", help="Install local Git pre-push hook blocking direct main pushes.")

    args = parser.parse_args(argv)
    cwd = Path(args.cwd).resolve()

    if args.cmd == "check":
        info = inspect_checkout(cwd)
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return 0 if info.get("safe_for_work") else 2

    if args.cmd == "check-push":
        allowed, message = check_push_allowed(args.branch, args.owner_approved)
        print(json.dumps({"allowed": allowed, "message": message}, ensure_ascii=False))
        return 0 if allowed else 2

    if args.cmd == "install-hook":
        hook = install_pre_push_hook(cwd)
        print(json.dumps({"status": "installed", "hook": str(hook)}, ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
