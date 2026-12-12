"""gatelib.py - shared helpers for run_gate.py and stop_gate.py (stdlib only, Python 3.11+).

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

MANIFEST_SCHEMA_VERSION = 1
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
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, env=env)
    if check and p.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), p.stderr.strip()))
    return p.stdout.strip()


def repo_root(start):
    p = subprocess.run(["git", "-C", start, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else None


def current_branch(repo):
    p = subprocess.run(["git", "-C", repo, "symbolic-ref", "--quiet", "--short", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def head_commit(repo):
    p = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else None


def task_from_branch(branch):
    m = TASK_BRANCH_RE.match(branch or "")
    return m.group(1) if m else None


def resolve_task(repo, explicit=None):
    """Task id: explicit arg > env PIG_TASK > .task.json (written by claim.py, not by the agent) > branch task/<id>-<slug>."""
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
        except (OSError, ValueError):
            pass
    t = task_from_branch(current_branch(repo))
    return (t, "branch") if t else (None, None)


def expected_type(repo):
    tj = os.path.join(repo, ".task.json")
    if os.path.isfile(tj):
        try:
            with open(tj, encoding="utf-8") as f:
                return json.load(f).get("type")
        except (OSError, ValueError):
            return None
    return None


def issue_label_types(repo, task, timeout=20):
    """Task types from the issue labels 'type:<x>' via the GitHub CLI: (sorted types, None) or (None, error).

    gh runs in the worktree, so it talks to that repo's GitHub remote with the agent's (machine user's) login.
    """
    try:
        p = subprocess.run(["gh", "issue", "view", str(task), "--json", "labels"], cwd=repo, capture_output=True,
                           text=True, timeout=timeout)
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


def changed_files(repo, base):
    """Files changed vs merge-base with base, plus uncommitted and untracked files (repo-relative, posix)."""
    out = set()
    if base:
        p = subprocess.run(["git", "-C", repo, "merge-base", base, "HEAD"], capture_output=True, text=True)
        if p.returncode == 0:
            mb = p.stdout.strip()
            out.update(x for x in git(repo, "diff", "--name-only", mb, "HEAD").splitlines() if x)
    out.update(x for x in git(repo, "diff", "--name-only", "HEAD", check=False).splitlines() if x)
    out.update(x for x in git(repo, "ls-files", "--others", "--exclude-standard").splitlines() if x)
    return sorted(x for x in out if not x.startswith(EVIDENCE_DIRNAME + "/"))


def evidence_dir(repo, task):
    return os.path.join(repo, EVIDENCE_DIRNAME, task)


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- other-vendor review (tools/harness/review.schema.json)
REVIEW_VENDORS = ("claude", "codex")
REVIEW_REQUIRED = ("schema_version", "vendor", "model", "session_id", "reviewed_commit", "worktree_tree", "recomputed", "verdict")
_HEX = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")


def task_agent_vendor(repo):
    """Vendor of the agent that does the task: .task.json agent_vendor (claim.py writes it), or None."""
    tj = os.path.join(repo, ".task.json")
    if os.path.isfile(tj):
        try:
            with open(tj, encoding="utf-8") as f:
                v = json.load(f).get("agent_vendor")
            return v if v in REVIEW_VENDORS else None
        except (OSError, ValueError):
            return None
    return None


def review_problems(review, head, tree, agent_vendor):
    """Rules of review.schema.json checked with the standard library, plus the binding to this worktree.

    Returns a list of problem codes with details; empty = the review counts.
    """
    if not isinstance(review, dict):
        return ["review_not_object"]
    probs = ["review_missing_field:%s" % k for k in REVIEW_REQUIRED if k not in review]
    if probs:
        return probs
    extra = sorted(set(review) - set(REVIEW_REQUIRED) - {"notes", "created_utc"})
    if extra:
        probs.append("review_unknown_field:%s" % ",".join(extra))
    if review["schema_version"] != 1:
        probs.append("review_schema_version")
    if review["vendor"] not in REVIEW_VENDORS:
        probs.append("review_bad_vendor:%s" % review["vendor"])
    for k in ("model", "session_id"):
        if not isinstance(review[k], str) or len(review[k].strip()) < (1 if k == "model" else 4):
            probs.append("review_bad_%s" % k)
    for k in ("reviewed_commit", "worktree_tree"):
        if not isinstance(review[k], str) or not _HEX.match(review[k]):
            probs.append("review_bad_%s" % k)
    rc = review["recomputed"]
    if not isinstance(rc, list) or not rc:
        probs.append("review_no_recomputed_numbers")
    else:
        for i, r in enumerate(rc):
            if not isinstance(r, dict) or any(k not in r for k in ("metric", "gate_value", "review_value", "match")) \
                    or not isinstance(r.get("match"), bool):
                probs.append("review_bad_recomputed_item:%d" % i)
            elif r["match"] is False:
                probs.append("review_number_mismatch:%s" % r["metric"])
    if review["verdict"] not in ("ok", "changes_requested"):
        probs.append("review_bad_verdict")
    elif review["verdict"] != "ok":
        probs.append("review_changes_requested")
    if not probs:
        if review["reviewed_commit"] != head:
            probs.append("review_stale_commit:%s!=HEAD %s" % (review["reviewed_commit"][:12], (head or "")[:12]))
        if review["worktree_tree"] != tree:
            probs.append("review_stale_tree")
        if agent_vendor is None:
            probs.append("review_agent_vendor_unknown")
        elif review["vendor"] == agent_vendor:
            probs.append("review_self_review:%s" % agent_vendor)
    return probs
