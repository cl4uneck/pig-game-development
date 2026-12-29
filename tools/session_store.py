"""Read immutable Git session snapshots and optional drafts, without checkout."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import io
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

SESSION_LOGS_BRANCH = "session-logs"
DIRECTORY = "logs/sessions"
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _run(repo, *args, input=None, check=True):
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "PIG_ALLOW_MAIN_PUSH"):
        env.pop(key, None)
    return subprocess.run(["git", "--no-replace-objects", *args], cwd=repo, input=input,
                          capture_output=True, check=check, env=env, timeout=90,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def resolve(repo, branch):
    for prefix in ("refs/remotes/origin/", "refs/heads/"):
        result = _run(repo, "rev-parse", "--verify", "--quiet", prefix + branch + "^{commit}", check=False)
        if result.returncode == 0:
            return result.stdout.decode().strip()
        if result.returncode != 1:
            raise ValueError(f"cannot resolve {branch}")
    return None


def remote_head(repo, remote="origin"):
    ref = "refs/heads/" + SESSION_LOGS_BRANCH
    result = _run(repo, "ls-remote", "--exit-code", remote, ref, check=False)
    if result.returncode == 2:
        return None
    fields = result.stdout.decode().split()
    if result.returncode or len(fields) != 2 or fields[1] != ref or not SHA.fullmatch(fields[0]):
        raise ConnectionError(f"cannot query {remote}/session-logs")
    return fields[0]


def fetch_branch(repo, branch, remote="origin"):
    tracking = f"refs/remotes/{remote}/{branch}"
    _run(repo, "fetch", "--quiet", "--no-tags", remote, f"refs/heads/{branch}:{tracking}")
    sha = _run(repo, "rev-parse", "--verify", tracking + "^{commit}").stdout.decode().strip()
    if not SHA.fullmatch(sha) or _run(repo, "rev-parse", "FETCH_HEAD").stdout.decode().strip() != sha:
        raise ValueError(f"{remote}/{branch} was not updated by fetch")
    return sha


def is_checkout(repo):
    marker = Path(repo) / ".git"
    return marker.is_file() or (marker / "HEAD").is_file()


def _common(repo):
    return Path(_run(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
                .stdout.decode().rstrip("\r\n")).resolve()


def local_dirs(repo):
    """Use the requesting checkout first. Ignore stale or repurposed worktrees."""
    repo = Path(repo).resolve()
    yield repo / DIRECTORY
    if not is_checkout(repo):
        return
    common = _common(repo)
    records = _run(repo, "worktree", "list", "--porcelain", "-z").stdout.split(b"\0\0")
    for record in records:
        if not record.startswith(b"worktree "):
            continue
        other = Path(record.partition(b"\0")[0][9:].decode()).resolve()
        if other != repo and is_checkout(other):
            try:
                if _common(other) == common:
                    yield other / DIRECTORY
            except (OSError, subprocess.CalledProcessError):
                continue


def safe_name(name):
    # These names can later be materialized in a Windows report directory.
    return (name.endswith(".json") and len(name) > 5 and not re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
            and not re.fullmatch(r"(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])", name.split(".")[0].rstrip()))


def equivalent(a, b):
    return a.replace(b"\r\n", b"\n") == b.replace(b"\r\n", b"\n")


@dataclass(frozen=True)
class Record:
    name: str
    raw: bytes
    source: str

    @property
    def stem(self):
        return self.name[:-5]

    def decode(self):
        return json.loads(self.raw.decode("utf-8-sig"))


@dataclass
class Snapshot:
    strict: bool = False
    refs: dict = field(default_factory=dict)
    diagnostics: list = field(default_factory=list)
    _names: dict = field(default_factory=dict)
    _ids: dict = field(default_factory=dict)

    def warn(self):
        for issue in self.diagnostics:
            print(f"Session {issue['file']}: {issue['error']}", file=sys.stderr)

    def __iter__(self):
        return iter(sorted(self._names.values(), key=lambda entry: entry.name))

    def __len__(self):
        return len(self._names)

    def problem(self, name, error, *, local=False):
        if self.strict and not local:
            raise ValueError(f"{name}: {error}")
        self.diagnostics.append(dict(source="session_logs", file=name, error=error))

    def find(self, name, sid):
        return self._names.get(name.casefold()) or self._ids.get(sid.casefold())

    def add(self, entry, *, local=False):
        try:
            doc = entry.decode()
            sid = doc.get("session_id") or entry.stem
            if not isinstance(sid, str):
                raise ValueError
        except (AttributeError, ValueError, RecursionError):
            self.problem(entry.name, "invalid_or_unreadable_session", local=local)
            return
        previous = self.find(entry.name, sid)
        if previous:
            if not equivalent(previous.raw, entry.raw):
                self.problem(entry.name, f"conflict: {previous.source} vs {entry.source}", local=local)
            return
        self._names[entry.name.casefold()] = self._ids[sid.casefold()] = entry

    def directory(self, folder, *, local=False):
        folder = Path(folder)
        if folder.is_symlink() or folder.parent.is_symlink():
            self.problem(folder.name, "unsafe session directory", local=local)
            return
        for path in sorted(folder.glob("*.json")):
            try:
                if not safe_name(path.name) or path.is_symlink() or not path.is_file():
                    self.problem(path.name, "unsafe session file", local=local)
                    continue
                self.add(Record(path.name, path.read_bytes(), "local"), local=local)
            except OSError:
                self.problem(path.name, "invalid_or_unreadable_session", local=local)


def snapshot_directory(logs_dir, *, strict=False):
    """An explicit directory never implicitly opts into Git discovery."""
    result = Snapshot(strict)
    result.directory(logs_dir)
    return result


def _blobs(repo, sizes):
    if not sizes:
        return {}
    stream = io.BytesIO(_run(repo, "cat-file", "--batch", input=b"".join(oid + b"\n" for oid in sizes)).stdout)
    blobs = {}
    for oid, size in sizes.items():
        if stream.readline().split() != [oid, b"blob", str(size).encode()]:
            raise ValueError("unexpected session blob")
        blobs[oid] = stream.read(size)
        if len(blobs[oid]) != size or stream.read(1) != b"\n":
            raise ValueError("incomplete session blob")
    return blobs


def snapshot_refs(repo, refs, *, strict=False):
    result = Snapshot(strict, refs)
    entries, sizes = [], {}
    for branch, sha in refs.items():
        if not sha:
            continue
        if not SHA.fullmatch(sha):
            raise ValueError("invalid session revision")
        tree = _run(repo, "ls-tree", "-rz", "--long", sha, "--", DIRECTORY).stdout
        for line in tree.split(b"\0"):
            if not line:
                continue
            header, path = line.split(b"\t", 1)
            mode, kind, oid, size = header.split()
            path = path.decode("utf-8", "replace")
            name = path.removeprefix(DIRECTORY + "/")
            if (mode != b"100644" or kind != b"blob" or path != DIRECTORY + "/" + name
                    or "/" in name or "\ufffd" in name):
                result.problem(name, f"unsafe session entry in {branch}")
                continue
            if not name.endswith(".json"):
                continue
            if not safe_name(name):
                result.problem(name, f"unsafe session path in {branch}")
                continue
            sizes[oid] = int(size)
            entries.append((branch, name, oid))
    blobs = _blobs(repo, sizes)
    for branch, name, oid in entries:
        result.add(Record(name, blobs[oid], branch))
    return result


def snapshot(repo, *, include_local=False, fetch=False, strict=False):
    repo = Path(repo)
    if not is_checkout(repo):
        return snapshot_directory(repo / DIRECTORY, strict=strict)
    if fetch:
        main = fetch_branch(repo, "main")
        if remote_head(repo):
            sessions = fetch_branch(repo, SESSION_LOGS_BRANCH)
        elif resolve(repo, SESSION_LOGS_BRANCH):
            raise ConnectionError("session-logs disappeared; retain the cached snapshot")
        else:
            sessions = None
    else:
        main, sessions = resolve(repo, "main"), resolve(repo, SESSION_LOGS_BRANCH)
    result = snapshot_refs(repo, {SESSION_LOGS_BRANCH: sessions, "main": main}, strict=strict)
    if include_local:
        for folder in local_dirs(repo):
            result.directory(folder, local=True)
    return result
