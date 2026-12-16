"""Shared helpers for gate checks. Stdlib only; must work on macOS, Linux and Windows."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
from pathlib import Path

LFS_POINTER_MAX = 1024
# Strict pointer grammar (git-lfs spec v1): the whole blob is "key value" lines of printable ASCII,
# version first, then optional ext-* lines, oid, size, and nothing that is not another key line.
_KEY_LINE = rb"[a-z0-9.-]+ [\x20-\x7e]*\n"
_POINTER_RE = re.compile(
    rb"version https://git-lfs\.github\.com/spec/v1\n"
    rb"(?:ext-[0-9]+-[\x20-\x7e]*\n)*"
    rb"oid sha256:(?P<oid>[0-9a-f]{64})\n"
    rb"size (?P<size>0|[1-9][0-9]*)\n"
    rb"(?:" + _KEY_LINE + rb")*"
)


def finding(severity: str, message: str, path: str | None = None, **extra) -> dict:
    """severity: error (fails the check), warning, info, skipped."""
    item = {"severity": severity, "message": message}
    if path is not None:
        item["path"] = path
    item.update(extra)
    return item


def git(repo: Path, *args: str, input: bytes | None = None, check: bool = True) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def git_report_metadata(repo: Path) -> dict:
    def optional_git(*args: str) -> str | None:
        try:
            return git(repo, *args).decode("utf-8", errors="replace").strip() or None
        except (OSError, RuntimeError):
            return None

    head = optional_git("rev-parse", "--verify", "HEAD")
    tree = optional_git("rev-parse", "--verify", f"{head}^{{tree}}") if head else None
    branch = optional_git("symbolic-ref", "--quiet", "--short", "HEAD")
    merge_base = None
    if head:
        merge_base = optional_git("merge-base", head, "refs/remotes/origin/main")
        if merge_base is None:
            merge_base = optional_git("merge-base", head, "refs/heads/main")

    try:
        dirty = bool(git(repo, "status", "--porcelain=v1", "--untracked-files=normal", "--ignore-submodules=none"))
    except (OSError, RuntimeError):
        dirty = True  # If status is unavailable, the report cannot attest to a clean tree.

    return {"repo": {"head": head, "tree": tree}, "dirty": dirty, "branch": branch, "merge_base": merge_base}


def machine_label() -> str:
    # Same marker location as the machine-inventory skill.
    if os.name == "nt":
        state_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        state_dir = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    marker = state_dir / "pig-game" / "machine-inventory.json"
    try:
        label = json.loads(marker.read_text(encoding="utf-8")).get("label")
        if isinstance(label, str) and label.strip():
            return label.strip()
    except (OSError, ValueError, AttributeError):
        pass
    return socket.gethostname()


def report_tool_versions(repo: Path) -> dict[str, str | None]:
    def version(*command: str) -> str | None:
        try:
            proc = subprocess.run(command, cwd=repo, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, errors="replace", timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return None
        lines = proc.stdout.strip().splitlines()
        return lines[0] if proc.returncode == 0 and lines else None

    dotnet = find_dotnet()
    return {
        "python": platform.python_version(),
        "git": version("git", "--version"),
        "git-lfs": version("git", "lfs", "version"),
        "dotnet": version(dotnet, "--version") if dotnet else None,
    }


def split_z(data: bytes) -> list[str]:
    return [p.decode("utf-8", errors="surrogateescape") for p in data.split(b"\0") if p]


def tracked_files(repo: Path) -> list[str]:
    """Paths in the index (repo-relative, '/' separators)."""
    return split_z(git(repo, "ls-files", "-z"))


def candidate_paths(repo: Path, under: str | None = None) -> list[str]:
    """Tracked plus untracked-but-not-ignored paths: what the next commit could hold (may include symlinks)."""
    args = ["ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    if under:
        args += ["--", under]
    return sorted(set(split_z(git(repo, *args))))


def candidate_files(repo: Path, under: str | None = None) -> list[str]:
    """candidate_paths that are regular files on disk (symlinks and deleted paths left out)."""
    return [rel for rel in candidate_paths(repo, under)
            if not (repo / rel).is_symlink() and (repo / rel).is_file()]


def parse_lfs_pointer(data: bytes) -> tuple[str, int] | None:
    """Return (oid, size) when data is a Git LFS pointer file, else None."""
    if len(data) > LFS_POINTER_MAX:
        return None
    m = _POINTER_RE.fullmatch(data)
    if not m:
        return None
    return m.group("oid").decode(), int(m.group("size"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_sha256(path: Path) -> str:
    """SHA-256 of the real content: the LFS oid when the file on disk is a pointer (CI checks out with lfs: false)."""
    data = path.read_bytes()
    pointer = parse_lfs_pointer(data)
    return pointer[0] if pointer else sha256_bytes(data)


def cat_file_batch(repo: Path, object_ids: list[str]) -> dict[str, bytes]:
    """Read many blobs with one git process."""
    if not object_ids:
        return {}
    out = git(repo, "cat-file", "--batch", input=("\n".join(object_ids) + "\n").encode())
    result: dict[str, bytes] = {}
    pos = 0
    for oid in object_ids:
        nl = out.index(b"\n", pos)
        header = out[pos:nl].decode()
        pos = nl + 1
        parts = header.split()
        if len(parts) < 3 or parts[1] == "missing":
            continue
        size = int(parts[2])
        result[oid] = out[pos:pos + size]
        pos += size + 1
    return result


def find_dotnet() -> str | None:
    """dotnet on PATH, then $DOTNET_ROOT, then ~/.dotnet (the documented install location)."""
    found = shutil.which("dotnet")
    if found:
        return found
    exe = "dotnet.exe" if os.name == "nt" else "dotnet"
    candidates = []
    if os.environ.get("DOTNET_ROOT"):
        candidates.append(Path(os.environ["DOTNET_ROOT"]) / exe)
    candidates.append(Path.home() / ".dotnet" / exe)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def has_dotnet_sdk(dotnet: str | None = None) -> bool:
    """True when `dotnet` has at least one SDK installed, not just the host.

    A runtime-only install answers `dotnet --list-sdks` with nothing, and every SDK command the
    checks run (`dotnet msbuild`, `dotnet restore`, `dotnet test`) fails with "No .NET SDKs were
    found". `find_dotnet` keeps its meaning ("the host is here"); callers that need the SDK ask
    this instead of guessing from the binary alone."""
    executable = dotnet or find_dotnet()
    if not executable:
        return False
    try:
        proc = subprocess.run([executable, "--list-sdks"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and bool(proc.stdout.strip())
