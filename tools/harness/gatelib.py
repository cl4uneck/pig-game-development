"""gatelib.py - shared helpers for run_gate.py and stop_gate.py (stdlib only).

Kept dependency-free on purpose: the Stop hook runs with the system python3, not the tools venv.
"""
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile

MANIFEST_SCHEMA_VERSION = 2
EVIDENCE_DIRNAME = ".evidence"
TASK_BRANCH_RE = re.compile(r"^task/([A-Za-z0-9][A-Za-z0-9_.]*?)(?:-[^/]*)?$")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def utc_now():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def git(repo, *args, env=None, check=True):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    if check and p.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), p.stderr.strip()))
    return p.stdout.strip()


def repo_root(start):
    p = subprocess.run(["git", "-C", start, "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout.strip() if p.returncode == 0 else None


def current_branch(repo):
    p = subprocess.run(["git", "-C", repo, "symbolic-ref", "--quiet", "--short", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout.strip() if p.returncode == 0 else ""


def head_commit(repo):
    p = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout.strip() if p.returncode == 0 else None


def task_from_branch(branch):
    m = TASK_BRANCH_RE.match(branch or "")
    return m.group(1) if m else None


def resolve_task(repo, explicit=None):
    """Task id: explicit arg > env PIG_TASK > .task.json (optional task metadata) > branch task/<id>-<slug>."""
    if explicit:
        return explicit, "arg"
    if os.environ.get("PIG_TASK"):
        return os.environ["PIG_TASK"], "env"
    tj = os.path.join(repo, ".task.json")
    if os.path.isfile(tj):
        try:
            with open(tj, encoding="utf-8") as f:
                t = json.load(f).get("task")
            if t:
                return str(t), ".task.json"
        except (OSError, ValueError, AttributeError):
            pass
    t = task_from_branch(current_branch(repo))
    return (t, "branch") if t else (None, None)


def expected_type(repo):
    tj = os.path.join(repo, ".task.json")
    if os.path.isfile(tj):
        try:
            with open(tj, encoding="utf-8") as f:
                value = json.load(f).get("type")
                return value if isinstance(value, str) else None
        except (OSError, ValueError, AttributeError):
            return None
    return None


def issue_label_types(repo, task, timeout=20):
    """Task types from the issue labels 'type:<x>' via the GitHub CLI: (sorted types, None) or (None, error).

    gh runs in the worktree, so it talks to that repo's GitHub remote with the agent's (machine user's) login.
    """
    try:
        p = subprocess.run(["gh", "issue", "view", str(task), "--json", "labels"], cwd=repo, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError:
        return None, "gh not installed"
    except subprocess.TimeoutExpired:
        return None, "gh timed out"
    if p.returncode != 0:
        return None, "gh exit %d: %s" % (p.returncode, p.stderr.strip()[:200])
    try:
        names = [x.get("name", "") for x in json.loads(p.stdout).get("labels", [])]
    except (ValueError, AttributeError) as e:
        return None, "gh output is not JSON: %s" % e
    types = sorted({n[len("type:"):].strip() for n in names if n.startswith("type:") and n[len("type:"):].strip()})
    return types, None


def worktree_fingerprint(repo):
    """Git tree hash of the whole working tree (tracked + untracked, .gitignore respected), excluding .evidence/.

    Uses a temporary copy of the index so the real index is never touched. Any edit to any file after the
    gate run changes this hash, so a manifest written before the edit is stale.
    """
    index_path = git(repo, "rev-parse", "--git-path", "index")
    if not os.path.isabs(index_path):
        index_path = os.path.join(repo, index_path)
    fd, tmp_index = tempfile.mkstemp(prefix="gate-index-")
    os.close(fd)
    try:
        if os.path.isfile(index_path):
            shutil.copyfile(index_path, tmp_index)
        else:
            os.unlink(tmp_index)
        env = dict(os.environ, GIT_INDEX_FILE=tmp_index)
        # no ':(exclude).evidence' pathspec here: when .evidence/ is gitignored (ADR-007: evidence is not committed)
        # git add refuses an explicitly named ignored path and exits 1 (wf3 verify-tools, fingerprint_crash_repro.log).
        # Add everything (.gitignore respected), then drop .evidence from the temporary index.
        git(repo, "add", "-A", "--", ".", env=env)
        git(repo, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", EVIDENCE_DIRNAME, env=env)
        return git(repo, "write-tree", env=env)
    finally:
        if os.path.exists(tmp_index):
            os.unlink(tmp_index)


def _git_z(repo, *args, check=True):
    p = subprocess.run(["git", "-C", repo, "-c", "core.quotePath=false", *args], capture_output=True)
    if check and p.returncode != 0:
        err = p.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError("git %s failed: %s" % (" ".join(args), err))
    if p.returncode != 0:
        return []
    return [x.decode("utf-8", errors="replace") for x in p.stdout.split(b"\0") if x]


class ComparisonBaseError(RuntimeError):
    """The task's committed changes cannot be determined locally."""


def changed_files(repo, base, *, require_base=False):
    """Files changed vs merge-base, plus uncommitted and untracked files.

    Stop requires a proven comparison. The runner may still collect local changes without a base.
    """
    diff = ("diff", "--name-only", "-z", "--no-renames", "--no-ext-diff",
            "--no-relative", "--ignore-submodules=none")
    out = set()
    if not base and require_base:
        raise ComparisonBaseError("Нет доступной базы сравнения. Восстанови origin/main или main.")
    if base:
        p = subprocess.run(["git", "-C", repo, "merge-base", base, "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        mb = p.stdout.strip()
        if p.returncode == 0 and mb:
            out.update(_git_z(repo, *diff, mb, "HEAD", "--"))
        elif require_base:
            raise ComparisonBaseError("Не удалось найти общего предка HEAD и %s. Проверь историю веток." % base)
    if head_commit(repo):
        out.update(_git_z(repo, *diff, "--cached", "HEAD", "--", check=False))
    else:
        out.update(_git_z(repo, "ls-files", "-z", "--cached", check=False))
    out.update(_git_z(repo, *diff, "--", check=False))
    out.update(_git_z(repo, "ls-files", "-z", "--others", "--exclude-standard", check=False))
    return sorted(x for x in out if x != EVIDENCE_DIRNAME and not x.startswith(EVIDENCE_DIRNAME + "/"))


def evidence_dir(repo, task):
    return os.path.join(repo, EVIDENCE_DIRNAME, task)


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)
