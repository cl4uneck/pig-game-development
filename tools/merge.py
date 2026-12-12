#!/usr/bin/env python3
"""tools/merge <pr> --session ID [--repo OWNER/NAME] [--dry-run]: the only way a PR lands on main.

Policy: pig-game-base production/swarm/README.md, section 5. Rules live in
tools/merge_policy.json (guard paths, K0 paths, local gates, approval counts, lock TTL).

The class of a change is derived by this script from the diff paths, PR labels and the
linked queue issue (never from the author's word):
  K0 documents and logs        1 approval
  K0-log new own session logs  0 approvals, same session allowed, mandatory supervisor and
                               secret scan on the exact head
  K1 task (code, tools, tests) 1 approval
  K2 contract-change           K1 + head contains main + merge lock branch (with TTL)
  K3 guard files               a PR of guard files only; one approval of another
                               participant (approvals.K3), model differs from the author's
  K4 human-gate                K1 + label `accepted` set by a login of docs/team/humans.txt
                               after the last push of the head. K4 comes from the label
                               `human-gate`, from `k4_paths`, or from the label on the issue
                               named by `Closes`.

Time of the last push of the head is the SERVER time of the push record in
`GET repos/{repo}/activity?ref=refs/heads/<branch>` (never a commit date: the client sets it).
No record: `accepted` counts as stale. `human-gate` is sticky: K4 when
the label is on the PR or on a queue issue now or was ever put there (timeline `labeled`).

Every class needs an open PR to main without conflicts. Except for K0-log, merge needs
independent review (an APPROVED
GitHub review on the current head by a participant of docs/team/humans.txt read from
origin/main, who is neither the PR author nor an author of a PR commit, with the marker
`<!-- agent-review sha=<head> verdict=RECOMMEND_MERGE reviewer_model=<m> reviewer_vendor=<v> -->`
and a reviewer model that differs from `author_model` of the
`<!-- swarm:pr {...} -->` marker); no RETURN_FOR_REVISION marker (reviews and comments) and no CHANGES_REQUESTED on
the current head or after the push of the head (also a dismissed one, unless the reviewer
dismissed it himself); an older one only when a valid approval on the head names its
reviewer in `supersedes=` of its own marker (K3: any CHANGES_REQUESTED blocks); the
merging session differs from the session of the PR. K0-log requires no active veto and still
requires a valid PR marker. All classes require `--session` or PIG_SESSION_ID, green
head checks and commit statuses (or the local gates of the policy, run on
the head in a temporary worktree with a clean environment, when there are no checks); main
is green unless the PR has the label `fix-main`.

When enabled, K2, K3 and milestone gates require an allowed ultra model at high effort,
or an eligible Heavy review marked `fallback=no-ultra`. The optional `enforce_from`
timestamp preserves approvals submitted before the transition on the same head.

Integrity: the script runs only from a clean checkout of main (HEAD == origin/main after
fetch, branch main, empty `git status --porcelain`). --allow-unmerged-script (only with
--dry-run) is for tests. --bootstrap is the first-merge mode: allowed only while
origin/main has no tools/merge.py; then HEAD must be the head of the merged PR, the tree
clean and the PR must add tools/merge.py.

Method: label `history-import`: merge commit; otherwise squash when the repository allows it
(`allow_squash_merge`, read from `GET repos/{repo}`), merge commit when squash is forbidden,
a refusal when both are forbidden; settings unknown: squash. The expected head sha goes into
the merge request. After the merge: comment with `<!-- swarm:merge {...} -->`, branch
deleted, tools/swarm_queue.py unblock --apply (when the file exists), session-log event
`merge` via swarm_lib.emit_event (--session-log or PIG_SESSION_LOG; a failure only warns).
Before the PUT the PR, reviews, comments and timeline are read again and the decision is
recomputed (a refusal on the second pass wins); for K2 the merge lock must still be ours.
The wrappers tools/merge and tools/merge.cmd run `python -I -B`.

--dry-run prints the decision as JSON and merges nothing.
Exit codes: 0 merged (or would merge), 1 refused, 2 usage or gh error, 3 merge lock busy
(try again later).
"""
import sys

sys.dont_write_bytecode = True  # the checkout must stay clean: integrity checks git status

import argparse  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import platform  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from functools import lru_cache  # noqa: E402
from pathlib import Path  # noqa: E402

# python -I does not put the script directory on sys.path: add the tools directory explicitly
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE / "lib"))
if str(_HERE) not in sys.path:
    sys.path.append(str(_HERE))
from github import GhError, gh, gh_json, gh_paginated  # noqa: E402
from urllib.parse import quote  # noqa: E402

try:
    import swarm_lib as lib  # noqa: E402
except ImportError:  # pr_marker then refuses: the marker cannot be read
    lib = None

REPO_ROOT = Path(__file__).resolve().parent.parent
POLICY_PATH = REPO_ROOT / "tools/merge_policy.json"
EXIT_OK, EXIT_REFUSED, EXIT_ERROR, EXIT_BUSY = 0, 1, 2, 3
MAIN_REF = "refs/pig-merge/main"
PR_REF = "refs/pig-merge/head"
PARALLEL_RUNNER = "tools/parallel_test_runner.py"

PR_FIELDS = ("number,url,state,isDraft,baseRefName,headRefName,headRefOid,labels,body,"
             "reviews,comments,commits,author,createdAt,mergeable,isCrossRepository,changedFiles")
REVIEW_RE = re.compile(r"<!--\s*agent-review:?\s+(.*?)-->", re.DOTALL)
KEY_RE = re.compile(r"(?<![\w])(\w+)=")
MILESTONE_GATE_RE = re.compile(r"M[0-9]+-gate", re.IGNORECASE)
MILESTONE_GATE_TITLE_RE = re.compile(r"^(?:\[M[0-9]+-gate\]|M[0-9]+-gate(?=[:\s]|$))",
                                     re.IGNORECASE)
CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+"
                       r"(?:([\w.-]+/[\w.-]+))?#(\d+)", re.IGNORECASE)
MERGE_OK_VERDICTS = {"RECOMMEND MERGE", "APPROVE"}  # APPROVE: legacy marker format
RETURN_VERDICTS = {"RETURN FOR REVISION"}
CHECK_OK = {"success", "skipped", "neutral"}
CHECK_RED = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}
SECRET_ENV = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
              "GH_FAKE_DIR", "PIG_ALLOW_MAIN_PUSH")
LOG_SECRET_RE = re.compile(
    r"(?<!\w)(?:gho_|ghp_|github_pat_|sk-|AIza)[A-Za-z0-9_-]+"
    r"|\bBearer\s+|\bAuthorization\s*:"
    r"|\bAKIA[0-9A-Z]{16}\b|\bxox[bpars]-[A-Za-z0-9-]+"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|(?<![\w-])['\"]?(?:password|secret|token|api[_-]?key|access[_-]?token)"
    r"['\"]?\s*[:=]\s*(?:\"[^\"]*[^\"\s][^\"]*\"|'[^']*[^'\s][^']*'|"
    r"(?!null\b|true\b|false\b|[\d.+-])[^\s,}\]'\"]+)"
    r"|\.ulf\b", re.IGNORECASE)
LOG_SECRET_KEY_RE = re.compile(r"(?:password|secret|token|api[_-]?key|access[_-]?token)\Z",
                               re.IGNORECASE)
EMAIL_LOCAL_CHARS = r"[\w.!#$%&'*+/=?^`{|}~-]"
LOG_EMAIL_RE = re.compile(rf"(?<!{EMAIL_LOCAL_CHARS}){EMAIL_LOCAL_CHARS}+@([\w-]+(?:\.[\w-]+)+)")


# --------------------------------------------------------------------------- helpers

def now():
    """Current time; PIG_MERGE_NOW (ISO) is honoured only with GH_FAKE_DIR (tests)."""
    if os.environ.get("GH_FAKE_DIR") and os.environ.get("PIG_MERGE_NOW"):
        return ts(os.environ["PIG_MERGE_NOW"]) or datetime.now(timezone.utc)
    return datetime.now(timezone.utc)


def ts(text):
    try:
        when = datetime.fromisoformat((text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo and when.year > 1 else None


def login(obj):
    return ((obj or {}).get("login") or "").lower()


def git(*args, cwd=None, raw=False):
    """(returncode, stdout); on failure stdout is replaced by stderr when it is empty."""
    out = subprocess.run(["git", *args], cwd=str(cwd or REPO_ROOT), capture_output=True,
                         text=True, encoding="utf-8")
    text = out.stdout if raw else out.stdout.strip()
    if out.returncode and not text:
        text = out.stderr.strip()
    return out.returncode, text


def norm_path(path):
    """Path as a case-insensitive, separator-insensitive file system sees it (macOS, Windows)."""
    parts = (path or "").replace("\\", "/").split("/")
    parts = [p if p in ("", ".", "..") else (p.rstrip(". ") or p) for p in parts]
    return "/".join(parts).casefold()


@lru_cache(maxsize=None)
def glob_re(pattern):
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + "$")


def matches(path, patterns):
    low = norm_path(path)
    return any(glob_re(p.casefold()).match(low) for p in patterns)


def collisions(files, tree):
    """Groups of paths equal without regard to case: inside the PR or against origin/main."""
    groups = {}
    for f in sorted(set(files)):
        groups.setdefault(norm_path(f), set()).add(f)
    known = {}
    for t in tree:
        known.setdefault(norm_path(t), set()).add(t)
    bad = [sorted(v) for v in groups.values() if len(v) > 1]
    for key, names in groups.items():
        extra = known.get(key, set()) - names
        if extra:
            bad.append(sorted(names | extra))
    return bad


def unquoted(text):
    """Text without quoted lines, so a quoted marker does not count."""
    return "\n".join(line for line in (text or "").splitlines()
                     if not line.lstrip().startswith(">"))


def expect(value, kind, what):
    if not isinstance(value, kind):
        raise GhError(f"неожиданный ответ gh для {what}: {type(value).__name__}")
    return value


def norm_model(raw):
    """(model without provider prefix, vendor from the prefix or '')."""
    text = (raw or "").strip().lower()
    prefix, sep, rest = text.partition("/")
    return (rest, prefix) if sep else (text, "")


class Checks:
    """Ordered list of checks: name, ok/fail, reason."""

    def __init__(self):
        self.items = []

    def add(self, name, ok, reason=""):
        self.items.append({"name": name, "result": "ok" if ok else "fail", "reason": reason})
        return ok

    def reasons(self):
        return [f"{c['name']}: {c['reason']}" for c in self.items if c["result"] == "fail"]

    def all_ok(self):
        return all(c["result"] == "ok" for c in self.items)


# --------------------------------------------------------------------------- policy, integrity

def load_policy():
    pol = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    for key in ("default_repo", "lock", "approvals", "repos", "guard_companions"):
        if key not in pol:
            raise ValueError(f"в tools/merge_policy.json нет ключа {key}")
    return pol


def integrity(opts, pol):
    """Clean checkout of main: HEAD == origin/main, branch main, empty status. Bootstrap: see doc."""
    branch = pol.get("default_branch", "main")
    code, out = git("fetch", "--quiet", "origin", branch)
    if code:
        return False, f"git fetch origin {branch} не удался: {out}"
    problems = []
    _, head = git("rev-parse", "HEAD")
    _, remote = git("rev-parse", f"origin/{branch}")
    _, status = git("status", "--porcelain")
    _, ignored = git("status", "--porcelain", "--ignored", "--", "tools")
    ignored = [x for x in ignored.splitlines() if x.startswith("!!")]
    if opts.bootstrap:
        if git("cat-file", "-e", f"origin/{branch}:tools/merge.py")[0] == 0:
            problems.append("--bootstrap разрешён, только пока на origin/main нет tools/merge.py")
    else:
        if head != remote:
            problems.append(f"HEAD ({head[:7]}) не равен origin/{branch} ({remote[:7]})")
        _, current = git("rev-parse", "--abbrev-ref", "HEAD")
        if current != branch:
            problems.append(f"текущая ветка {current}, нужна {branch}")
    if status:
        problems.append("дерево не чистое (git status --porcelain): "
                        + "; ".join(status.splitlines()[:5]))
    if ignored:
        problems.append("в tools/ есть игнорируемые файлы (удалите: git clean -fdX tools): "
                        + "; ".join(x[3:] for x in ignored[:5]))
    if not problems:
        return True, ("--bootstrap: чистое дерево, tools/merge.py на origin/main ещё нет"
                      if opts.bootstrap else f"чистый checkout {branch} == origin/{branch}")
    text = "; ".join(problems) + (". Запускайте из чистого checkout main (git pull)."
                                  if not opts.bootstrap else ".")
    if opts.allow_unmerged and not opts.bootstrap:
        return True, "(--allow-unmerged-script) " + text
    return False, text


def show(ref, rel):
    code, out = git("show", f"{ref}:{rel}", raw=True)
    return out if code == 0 else None


def parse_humans(text):
    """Logins (lower case) of docs/team/humans.txt content; pure."""
    logins = set()
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            logins.add(line.lstrip("@").lower())
    return logins


def load_humans(ref):
    return parse_humans(show(ref, "docs/team/humans.txt"))


def load_contract_paths(pol):
    text = show("origin/" + pol.get("default_branch", "main"),
                pol.get("contracts_file") or "tools/contracts.json")
    if not text:
        return []
    data = json.loads(text)
    paths = data.get("paths") if isinstance(data, dict) else data
    return [p for p in (paths or []) if isinstance(p, str)]


def is_participant(who, humans):
    return bool(who) and "[bot]" not in who and not who.startswith("app/") and who in humans


# --------------------------------------------------------------------------- classification

def is_log_only_pr(repo, files, pr_author, humans, pol):
    """Check added paths; the caller also verifies the local diff and review state."""
    config = pol.get("log_automerge") or {}
    if (not config.get("enabled") or repo != pol["default_repo"] or not files
            or not is_participant(pr_author.lower(), humans)):
        return False
    pattern = re.compile(config["path_pattern"])
    for row in files:
        match = pattern.fullmatch(row.get("filename") or "")
        if row.get("status") != "added" or row.get("previous_filename") or not match \
                or match["handle"].lower() != pr_author.lower():
            return False
    return True


def classify(files, labels, repo_pol, pol, contracts, inherited_human=False, bootstrap=False):
    """Returns (class, flags, problems). All path matching ignores case.

    Pure: no network, no git. A K3 change must hold guard files and companion tests only;
    with bootstrap (the first install PR: guard files plus swarm tools) a mixed content is
    allowed, the class stays K3."""
    exclude = pol.get("guard_exclude", [])
    guard = [f for f in files if matches(f, repo_pol["guard_paths"]) and not matches(f, exclude)]
    companions = [f for f in files if f not in guard and matches(f, pol["guard_companions"])]
    others = [f for f in files if f not in guard and f not in companions]
    k4_paths = repo_pol.get("k4_paths") or pol.get("k4_paths") or []
    needs_contract = "contract-change" in labels or any(matches(f, contracts) for f in files)
    needs_human = ("human-gate" in labels or inherited_human
                   or any(matches(f, k4_paths) for f in files))
    problems = []
    if guard:
        cls = "K3"
        if others and not bootstrap:
            problems.append("раздели PR: охранные файлы смешаны с остальными ("
                            + ", ".join(others[:5]) + (", …" if len(others) > 5 else "") + ")")
    elif needs_human:
        cls = "K4"
    elif needs_contract:
        cls = "K2"
    else:
        k0 = repo_pol["k0_paths"]
        k0_not = list(repo_pol.get("k0_exclude", [])) + list(pol.get("k1_min_paths", []))
        if files and all(matches(f, k0) and not matches(f, k0_not) for f in files):
            cls = "K0"
        else:
            cls = "K1"
    return cls, {"contract": needs_contract, "human": needs_human, "guard_files": guard}, problems


def closes_refs(body, repo, queue_repo):
    """Numbers of queue issues named by `Closes ...#N` in the PR body."""
    out = []
    for m in CLOSES_RE.finditer(unquoted(body)):
        target = (m.group(1) or repo).lower()
        if target == queue_repo.lower() and int(m.group(2)) not in out:
            out.append(int(m.group(2)))
    return out


# --------------------------------------------------------------------------- review

def parse_attrs(text):
    """key=value pairs of a marker; a value runs up to the next key (so `verdict=RECOMMEND MERGE` works)."""
    marks = list(KEY_RE.finditer(text))
    out = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out[m.group(1).lower()] = text[m.end():end].strip().strip('"').strip()
    return out


def norm_verdict(value):
    return re.sub(r"[\s_-]+", " ", value or "").upper().strip()


def pr_marker(body):
    if lib is None:
        return None, "swarm_lib не импортируется: маркер swarm:pr не прочитать"
    data = lib.parse_marker(body, "pr")  # one parser for merge and queue: own line, the last one
    if not data:
        return None, ("в описании PR нет маркера <!-- swarm:pr {...} --> отдельной строкой "
                      "(вне цитаты и блока кода) или его JSON не разобрать")
    missing = [k for k in ("session", "author_model", "author_vendor")
               if not str(data.get(k) or "").strip()]
    if missing:
        return None, "в swarm:pr пусто или нет: " + ", ".join(missing)
    _, prefix = norm_model(str(data["author_model"]))
    if prefix and prefix != str(data["author_vendor"]).strip().lower():
        return None, (f"в swarm:pr вендор из префикса модели ({prefix}) не совпадает с "
                      f"author_vendor ({data['author_vendor']})")
    return data, None


def review_marker(body, head):
    """(attrs, why-not). Match the given head sha, or any named sha if head is None."""
    text = unquoted(body)
    seen_other = False
    for m in REVIEW_RE.finditer(text):
        attrs = parse_attrs(m.group(1))
        if not attrs.get("sha") or (head is not None and attrs["sha"] != head):
            seen_other = True
            continue
        verdict = norm_verdict(attrs.get("verdict"))
        if not verdict and re.search(r"^\s*RECOMMEND MERGE\s*$", text, re.MULTILINE):
            verdict = "RECOMMEND MERGE"
        attrs["verdict_n"] = verdict
        attrs["vendor"] = (attrs.get("reviewer_vendor") or attrs.get("vendor") or "").lower()
        attrs["model_raw"] = attrs.get("reviewer_model") or ""
        attrs["effort"] = attrs.get("reviewer_effort") or ""
        return attrs, None
    return None, (f"маркер agent-review есть, но не на head {head[:7]}…" if seen_other and head
                  else "нет маркера agent-review" + (f" sha={head[:7]}…" if head else ""))


def dismissed_by(timeline, who, review_id):
    """The reviewer dismissed exactly this review (event `review_dismissed`, `review_id`).

    No id on the review or on the event: cannot be matched, so the dismissal does not count."""
    if review_id in (None, ""):
        return False
    for e in timeline:
        if isinstance(e, dict) and e.get("event") == "review_dismissed" \
                and login(e.get("actor")) == who:
            rid = (e.get("dismissed_review") or {}).get("review_id")
            if rid not in (None, "") and str(rid) == str(review_id):
                return True
    return False


def server_push_time(repo, branch, head, exact=False):
    """Server time of the last push of the head: `activity` record whose `after` is the head
    (the latest such record), else the latest push record of the branch. With `exact` only
    the record whose `after` is the head counts. None: unknown."""
    if not branch:
        return None
    ref = "refs/heads/" + branch
    try:
        rows = gh_json("activity", ["api", f"repos/{repo}/activity?ref={quote(ref, safe='/')}"
                                    "&per_page=100"])
    except (GhError, ValueError):
        return None
    if not isinstance(rows, list):
        return None
    mine, anyone = [], []
    for row in rows:
        if not isinstance(row, dict) or row.get("activity_type") not in (
                "push", "force_push", "branch_creation"):
            continue
        if row.get("ref") not in (None, ref):
            continue
        when = ts(row.get("timestamp"))
        if when is None:
            continue
        anyone.append(when)
        if row.get("after") == head:
            mine.append(when)
    found = mine if exact else (mine or anyone)
    return max(found) if found else None


def last_push_time(pr, head, timeline):
    """ADVISORY only (the queue snapshot has no server push data): client dates. tools/merge
    itself uses server_push_time()."""
    dates = []
    commits = [c for c in pr.get("commits") or [] if isinstance(c, dict)]
    mine = [c for c in commits if c.get("oid") == head] or commits[-1:]
    dates += [ts(c.get("committedDate")) for c in mine]
    for e in timeline:
        if not isinstance(e, dict):
            continue
        if e.get("event") == "head_ref_force_pushed":
            dates.append(ts(e.get("created_at")))
        elif e.get("event") == "committed":
            dates.append(ts(e.get("created_at") or (e.get("committer") or {}).get("date")))
    dates = [d for d in dates if d]
    return max(dates) if dates else None


def model_families(names):
    return [(name, re.compile(rf"{re.escape(norm_model(name)[0])}(?:-[0-9]+)*"))
            for name in names]


def fallback_available(reviewed_at, wait_from, at):
    return bool(reviewed_at and wait_from and (at is None or reviewed_at <= at)
                and reviewed_at - wait_from >= timedelta(hours=24))


def evaluate_reviews(pr, head, author, commit_authors, meta, cls, pol, last_push, humans,
                     timeline, at=None, *, milestone_gate=False):
    """Pure: the review rules for one head.

    `last_push` is the server time of the push whose `after` is the head (None: unknown): a
    CHANGES_REQUESTED on an older head, submitted before it, is superseded only by a valid
    formal approval on the head whose own marker names the login in `supersedes=`
    (comma-separated); not for K3. Fallback eligibility is measured at review submission,
    bounded by `at` when the caller supplies a snapshot time."""
    info = {"approvals": [], "rejected": []}
    reasons = []
    rejected = info["rejected"]

    def reject(who, why):
        rejected.append({"login": who, "why": why})

    # For K0-log keep the latest verdict per reviewer and head, including older heads.
    markers = {}
    entries = [(r.get("submittedAt"), r) for r in pr.get("reviews") or [] if isinstance(r, dict)]
    entries += [(c.get("createdAt"), c) for c in pr.get("comments") or [] if isinstance(c, dict)]
    for when, obj in sorted(entries, key=lambda e: e[0] or ""):
        attrs, _ = review_marker(obj.get("body"), None if cls == "K0-log" else head)
        if attrs:
            markers[(login(obj.get("author")), attrs["sha"])] = attrs

    def counts(who):
        return cls == "K0-log" or (is_participant(who, humans) and who != author)

    for (who, _), attrs in markers.items():
        if counts(who) and attrs["verdict_n"] in RETURN_VERDICTS:
            scope = "" if cls == "K0-log" else " на текущей голове"
            reasons.append(f"{who}: RETURN_FOR_REVISION{scope}")

    formal = {}
    for r in sorted((r for r in pr.get("reviews") or [] if isinstance(r, dict)),
                    key=lambda r: r.get("submittedAt") or ""):
        who, state = login(r.get("author")), r.get("state")
        if state == "DISMISSED":
            if dismissed_by(timeline, who, r.get("_review_id")):
                continue
            state = "CHANGES_REQUESTED"  # not dismissed by the reviewer himself: still active
            r = dict(r, _dismissed=True)  # not matched to a self-dismissal: still active
        if state in ("APPROVED", "CHANGES_REQUESTED"):
            formal[who] = (state, r)
    stale = []  # CHANGES_REQUESTED on an older head, before the push of the head
    for who, (state, r) in formal.items():
        if state != "CHANGES_REQUESTED" or not counts(who):
            continue
        oid = (r.get("commit") or {}).get("oid")
        when = ts(r.get("submittedAt"))
        if cls not in ("K3", "K0-log") and oid and oid != head and last_push \
                and when and when < last_push:
            stale.append(who)
            continue
        reasons.append(f"{who} запросил изменения (CHANGES_REQUESTED"
                       + (", снят не им самим или не сопоставлен с ревью" if r.get("_dismissed") else "")
                       + ") и не одобрил позже")

    author_model, _ = norm_model(str(meta["author_model"]))
    author_vendor = str(meta["author_vendor"]).strip().lower()
    review_policy = pol.get("pr_review_policy", {})
    required_classes = review_policy.get("required_classes", ("K2", "K3", "milestone-gate"))
    milestone_gate = (milestone_gate or MILESTONE_GATE_RE.fullmatch(str(meta.get("task_id") or ""))
                      or any(lab.get("name") == "milestone-gate" for lab in pr.get("labels") or []))
    enforce_review_policy = review_policy.get("enforce", False)
    requires_ultra = enforce_review_policy and (
        cls in required_classes or (milestone_gate and "milestone-gate" in required_classes))
    enforce_from = ts(review_policy.get("enforce_from"))
    required_effort = review_policy.get("required_effort", "high")
    allowed_models = model_families(review_policy.get("allowed_models", [])) if enforce_review_policy else []
    fallback_models = model_families(review_policy.get("fallback_models", [])) if requires_ultra else []
    opened = ts(pr.get("createdAt"))
    wait_from = max(last_push, opened) if last_push and opened else None
    approved = {}
    supers = {}  # login of an approval -> logins it supersedes (own marker only)
    for who, (state, r) in formal.items():
        if state != "APPROVED":
            continue
        if who == author:
            reject(who, "автор PR")
        elif who in commit_authors:
            reject(who, "автор коммита PR")
        elif "[bot]" in who or who.startswith("app/"):
            reject(who, "бот")
        elif who not in humans:
            reject(who, "не участник (нет в docs/team/humans.txt на origin/main)")
        elif (r.get("commit") or {}).get("oid") != head:
            reject(who, "одобрение не на текущем head")
        else:
            attrs, why = review_marker(r.get("body"), head)
            if not attrs:
                reject(who, why)
            elif attrs["verdict_n"] not in MERGE_OK_VERDICTS:
                reject(who, f"вердикт ревью {attrs['verdict_n'] or 'не указан'}, "
                            "нужен RECOMMEND_MERGE")
            elif not attrs["model_raw"].strip():
                reject(who, "в маркере нет reviewer_model")
            else:
                model, prefix = norm_model(attrs["model_raw"])
                family = next((pattern for _, pattern in allowed_models
                               if pattern.fullmatch(model)), None)
                heavy = next((pattern for _, pattern in fallback_models
                              if pattern.fullmatch(model)), None)
                reviewed_at = ts(r.get("submittedAt"))
                before_transition = enforce_from and reviewed_at and reviewed_at < enforce_from
                strict = requires_ultra and not before_transition
                fallback = strict and attrs.get("fallback") == "no-ultra" and heavy
                if prefix and attrs["vendor"] and prefix != attrs["vendor"]:
                    reject(who, f"вендор в префиксе модели ({prefix}) не совпадает с "
                                f"заявленным ({attrs['vendor']})")
                elif model == author_model or (not before_transition and any(
                        pattern and pattern.fullmatch(author_model) for pattern in (family, heavy))):
                    reject(who, "модель ревьюера совпадает с автором")
                elif strict and family is None and not fallback:
                    allowed = ", ".join(name for name, _ in allowed_models)
                    reject(who, f"reviewer_model={attrs['model_raw']} не разрешена (допустимы: {allowed})")
                elif strict and attrs["effort"] != required_effort:
                    actual = attrs["effort"] or "не указан"
                    reject(who, f"reviewer_effort: {actual}; требуется {required_effort}")
                elif fallback and not fallback_available(reviewed_at, wait_from, at):
                    reject(who, "fallback=no-ultra: нужны 24 ч ожидания от последнего пуша или открытия PR")
                else:
                    approved[who] = {"model": model, "vendor": prefix or attrs["vendor"]}
                    supers[who] = {x.lower() for x in
                                   re.split(r"[,\s]+", attrs.get("supersedes") or "") if x}
    for who in stale:
        if not any(who.lower() in supers.get(w, set()) for w in approved):
            reasons.append(f"{who}: CHANGES_REQUESTED на старой голове; одобряющий на текущей "
                           f"голове не подтвердил закрытие его замечаний (supersedes={who} "
                           "в маркере)")
    info["approvals"] = [{"login": w, "model": a["model"], "vendor": a["vendor"]}
                         for w, a in approved.items()]
    other_vendor = [w for w, a in approved.items() if a["vendor"] and a["vendor"] != author_vendor]
    n = len(approved)
    need = (pol["log_automerge"]["approvals"] if cls == "K0-log"
            else pol["approvals"].get(cls, 1))
    if cls == "K3":
        k3 = pol.get("k3", {})
        if n < need or (k3.get("require_other_vendor", False) and not other_vendor):
            why = f"K3: нужно одобрений {need}, есть {n}"
            if k3.get("require_other_vendor", False) and not other_vendor:
                why += "; нужно одобрение модели другого вендора"
            reasons.append(why)
    elif n < need:
        reasons.append(f"нужно одобрений: {need}, есть валидных: {n}")
    if reasons and rejected:
        reasons.append("отклонённые ревью: " + "; ".join(f"{x['login']}: {x['why']}"
                                                          for x in rejected))
    return info, reasons


# --------------------------------------------------------------------------- GitHub reads

def check_runs_of(key, repo, ref):
    pages = gh_json(key, ["api", f"repos/{repo}/commits/{ref}/check-runs", "--paginate",
                          "--slurp"]) or []
    if isinstance(pages, dict):
        pages = [pages]
    return [run for page in pages for run in (page or {}).get("check_runs") or []]


def summarize_runs(runs):
    pending = [r.get("name") for r in runs if r.get("status") != "completed"]
    failed = [f"{r.get('name')}={r.get('conclusion')}" for r in runs
              if r.get("status") == "completed" and (r.get("conclusion") or "") not in CHECK_OK]
    return pending, failed


def head_checks(repo, head):
    """Check runs and commit statuses as [{name, state: ok|pending|red, detail}]."""
    items = []
    for r in check_runs_of("head-checks", repo, head):
        if r.get("status") != "completed":
            state = "pending"
        else:
            state = "ok" if (r.get("conclusion") or "") in CHECK_OK else "red"
        items.append({"name": str(r.get("name")), "state": state,
                      "detail": f"{r.get('name')}={r.get('conclusion') or r.get('status')}"})
    status = gh_json("head-status", ["api", f"repos/{repo}/commits/{head}/status"]) or {}
    for s in (status.get("statuses") or []) if isinstance(status, dict) else []:
        state = {"success": "ok", "pending": "pending"}.get(s.get("state"), "red")
        items.append({"name": str(s.get("context")), "state": state,
                      "detail": f"{s.get('context')}={s.get('state')}"})
    return items


def run_gates(gates, head, supervisor_report=False):
    """Run local gates on the exact PR head, using the verified main runner."""
    tmp = cfg = None
    try:
        tmp = tempfile.mkdtemp(prefix="pig-merge-")
        cfg = tempfile.mkdtemp(prefix="pig-merge-gh-")
        code, out = git("worktree", "add", "--detach", tmp, head)
        if code:
            return False, f"git worktree add не удался: {out}"
        env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
        env["GH_CONFIG_DIR"] = cfg
        for gate in gates:
            cmd = [sys.executable if gate[0] == "python3" else gate[0], *gate[1:]]
            if gate[:3] == ["python3", "-B", PARALLEL_RUNNER]:
                code, source = git("show", f"origin/main:{PARALLEL_RUNNER}", raw=True)
                if code or not source.strip():
                    return False, f"runner гейта отсутствует на origin/main: {source}"
                runner = Path(cfg) / Path(PARALLEL_RUNNER).name
                runner.write_text(source, encoding="utf-8")
                # Isolate imports in the controller. The runner starts unittest in the PR tree.
                cmd = [sys.executable, "-I", "-B", str(runner), *gate[3:]]
            res = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, env=env,
                                 encoding="utf-8", timeout=1800)
            if supervisor_report:
                if res.returncode:
                    return False, f"supervisor_sync.py --dry-run -> {res.returncode}"
                try:
                    report = json.loads(res.stdout)
                except ValueError:
                    return False, "supervisor_sync.py не вернул отчёт JSON"
                if not isinstance(report, dict) or report.get("policy_violations") != []:
                    return False, "в отчёте supervisor_sync.py есть нарушения или нет policy_violations"
            if res.returncode:
                tail = "\n".join((res.stdout + res.stderr).strip().splitlines()[-15:])
                return False, f"гейт `{' '.join(gate)}` -> {res.returncode}\n{tail}"
        return True, ""
    except UnicodeError:
        if supervisor_report:
            return False, "supervisor_sync.py вернул отчёт не в UTF-8"
        raise
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"гейт не запустился: {exc}"
    finally:
        if tmp:
            git("worktree", "remove", "--force", tmp)
            shutil.rmtree(tmp, ignore_errors=True)
        if cfg:
            shutil.rmtree(cfg, ignore_errors=True)


def log_contains_secret(text):
    return bool(
        LOG_SECRET_RE.search(text)
        or any("BEGIN" in line.rpartition(" PRIVATE KEY")[0]
               for line in text.upper().splitlines())
        or any(match[1].lower() != "users.noreply.github.com"
               for match in LOG_EMAIL_RE.finditer(text)))


def reject_log_constant(name):
    raise ValueError(f"invalid JSON constant: {name}")


def log_json_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def check_session_logs(files, head, author, checks):
    """Read regular blobs from the exact head and keep log content out of diagnostics."""
    code, entries = git("ls-tree", "-r", "-z", head, "--", *files, raw=True)
    regular = {entry.partition("\t")[2] for entry in entries.split("\0")
               if entry.startswith(("100644 blob ", "100755 blob "))}
    if code or regular != set(files):
        checks.add("log-schema", False, "новые логи должны быть обычными файлами Git")
        return
    for path in files:
        try:
            text = show(head, path)
            if text is None:
                checks.add("log-schema", False, f"не удалось прочитать {path} на голове PR")
                return
            if log_contains_secret(text):
                checks.add("log-secrets", False, f"в {path} найден секрет или личные данные")
                return
            data = json.loads(text, object_pairs_hook=log_json_object,
                              parse_constant=reject_log_constant)
        except (ValueError, RecursionError):
            checks.add("log-schema", False, f"{path}: некорректный JSON в UTF-8")
            return
        if (not isinstance(data, dict) or not isinstance(data.get("contributor"), str)
                or data["contributor"].lower() != author):
            checks.add("log-schema", False, f"{path}: contributor должен совпадать с автором PR")
            return
        # Scan decoded keys and values as well, including JSON-escaped credentials and email.
        pending = [data]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                if any(LOG_SECRET_KEY_RE.fullmatch(key) and isinstance(item, str) and item.strip()
                       for key, item in value.items()):
                    checks.add("log-secrets", False, f"в {path} найден секрет или личные данные")
                    return
                pending.extend(value)
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
            elif isinstance(value, str) and log_contains_secret(value):
                checks.add("log-secrets", False, f"в {path} найден секрет или личные данные")
                return
    checks.add("log-secrets", True)
    ok, reason = run_gates(
        [["python3", "-E", "-X", "utf8", "-B", "tools/supervisor_sync.py", "--dry-run"]],
        head, supervisor_report=True)
    checks.add("log-schema", ok, reason)


# --------------------------------------------------------------------------- decision

def refusal(checks, repo, number, cls=None):
    return {"pr": int(number), "repo": repo, "class": cls, "ok": False,
            "checks": checks.items, "reasons": checks.reasons()}, None


def ever_labeled(events, name):
    return any(isinstance(e, dict) and e.get("event") == "labeled"
               and ((e.get("label") or {}).get("name") or "").lower() == name for e in events)


def attach_review_ids(repo, number, pr):
    """Numeric review ids (REST) for DISMISSED reviews: `gh pr view` has only node ids. A review
    that cannot be matched keeps no id, so its dismissal does not count."""
    reviews = [r for r in pr.get("reviews") or [] if isinstance(r, dict)]
    if not any(r.get("state") == "DISMISSED" for r in reviews):
        return
    try:
        rest = gh_paginated("pr-reviews", f"repos/{repo}/pulls/{number}/reviews")
    except (GhError, ValueError):
        return
    index = {}
    for x in rest:
        if isinstance(x, dict) and x.get("id") is not None:
            index.setdefault((login(x.get("user")), x.get("submitted_at")), []).append(x["id"])
    for r in reviews:
        if r.get("state") == "DISMISSED":
            ids = index.get((login(r.get("author")), r.get("submittedAt"))) or []
            if len(ids) == 1:  # ambiguous: no id
                r["_review_id"] = ids[0]


def decide(repo, number, pol, session, opts, first=None, gates_done=False, locked=False):
    """One full pass. `first` (second pass): {head, class, contract} of the first pass."""
    checks = Checks()
    ok, text = integrity(opts, pol)
    checks.add("integrity", ok, text)
    repo_pol = pol["repos"].get(repo)
    if not repo_pol:
        checks.add("repo", False, f"репозиторий {repo} не описан в tools/merge_policy.json")
        return refusal(checks, repo, number)
    own = repo == pol["default_repo"]
    if opts.bootstrap and not own:
        checks.add("integrity", False, "--bootstrap допустим только для default_repo политики")
        return refusal(checks, repo, number)
    branch = pol.get("default_branch", "main")
    remote = "origin" if own else (repo_pol.get("remote") or f"https://github.com/{repo}.git")
    code, out = git("fetch", "--quiet", remote, f"+refs/heads/{branch}:{MAIN_REF}",
                    f"+refs/pull/{number}/head:{PR_REF}")
    if code:
        checks.add("pr-fetch", False, f"git fetch {remote} refs/pull/{number}/head не удался: {out}")
        return refusal(checks, repo, number)

    pr = expect(gh_json("pr-view", ["pr", "view", number, "-R", repo, "--json", PR_FIELDS]),
                dict, "pr view")
    for key in ("labels", "reviews", "comments", "commits"):
        if pr.get(key) is not None:
            expect(pr[key], list, key)
    head = pr.get("headRefOid") or ""
    _, fetched = git("rev-parse", PR_REF)
    checks.add("pr-fetch", bool(head) and fetched == head,
               f"refs/pull/{number}/head ({fetched[:7]}) не равен голове PR ({head[:7]})")
    if first is not None:
        checks.add("head-expected", head == first["head"],
                   f"head сменился между проходами: {first['head']} -> {head}")
    attach_review_ids(repo, number, pr)
    labels = {lab.get("name") for lab in pr.get("labels") or []}
    author = login(pr.get("author"))
    commit_logins = [login(a) for c in pr.get("commits") or [] for a in c.get("authors") or []]
    commit_authors = {a for a in commit_logins if a}
    unlinked = "" in commit_logins

    # files: GitHub list (complete or refuse) plus the local diff of the fetched head
    files_raw = gh_paginated("pr-files", f"repos/{repo}/pulls/{number}/files")
    files = []
    for f in files_raw:
        expect(f, dict, "pr files")
        files += [p for p in (f.get("filename"), f.get("previous_filename")) if p]
    changed = pr.get("changedFiles")
    checks.add("files-complete", isinstance(changed, int) and len(files_raw) >= changed,
               f"получено файлов PR: {len(files_raw)}, в PR: {changed} (список обрезан)")
    code, diff = git("diff", "--name-status", "--no-renames", "-z", f"{MAIN_REF}...{fetched}",
                     raw=True)
    local_status = {}
    if code == 0:
        fields = diff.split("\0")
        local_status = dict(zip(fields[1::2], fields[::2]))
        files += local_status
    else:
        checks.add("files-complete", False, f"git diff головы PR не удался: {diff}")
    files = list(dict.fromkeys(files))
    tree_code, tree = git("ls-tree", "-r", "--name-only", "-z", MAIN_REF, raw=True)
    main_paths = set(tree.split("\0"))
    bad = collisions(files, main_paths)
    checks.add("path-collision", not bad,
               "пути отличаются только регистром или пробелами в конце (небезопасно на "
               "macOS/Windows): " + "; ".join(" | ".join(g) for g in bad[:3]))

    queue_repo = pol.get("queue_repo", pol["default_repo"])
    timeline = gh_paginated("timeline", f"repos/{repo}/issues/{number}/timeline")
    meta, why = pr_marker(pr.get("body"))
    raw = lib.parse_marker(pr.get("body"), "pr") if lib else None
    issues = closes_refs(pr.get("body"), repo, queue_repo)
    marked = (raw or {}).get("issue")
    if isinstance(marked, int) and not isinstance(marked, bool) and marked > 0 \
            and marked not in issues:
        issues.append(marked)
    # human-gate is sticky: set now or ever put on the PR or on a queue issue
    inherited = ever_labeled(timeline, "human-gate")
    milestone_gate = False
    for n in issues:
        info_issue = expect(gh_json(f"issue-{n}", ["api", f"repos/{queue_repo}/issues/{n}"]),
                            dict, "issue")
        issue_labels = {lab.get("name") for lab in info_issue.get("labels") or []}
        inherited = inherited or "human-gate" in issue_labels
        task = (lib.parse_marker(info_issue.get("body"), "task") or {}) if lib else {}
        milestone_gate = (milestone_gate or "milestone-gate" in issue_labels
                          or MILESTONE_GATE_RE.fullmatch(str(task.get("id") or ""))
                          or MILESTONE_GATE_TITLE_RE.match(info_issue.get("title") or ""))
        inherited = inherited or ever_labeled(
            gh_paginated(f"issue-timeline-{n}", f"repos/{queue_repo}/issues/{n}/timeline"),
            "human-gate")
    contracts = load_contract_paths(pol) if own else []
    cls, flags, problems = classify(files, labels, repo_pol, pol, contracts, inherited,
                                    bootstrap=opts.bootstrap)

    ref = PR_REF if opts.bootstrap else f"origin/{branch}"
    humans = load_humans(ref) if own else load_humans(f"origin/{branch}")
    last_push = server_push_time(repo, pr.get("headRefName"), head)
    head_push = server_push_time(repo, pr.get("headRefName"), head, exact=True)
    info = {}
    if (cls == "K0" and meta is not None and head and tree_code == 0
            and is_log_only_pr(repo, files_raw, author, humans, pol)
            and len(files_raw) == len(local_status)
            and local_status == {row["filename"]: "A" for row in files_raw}
            and main_paths.isdisjoint(local_status)):
        info, reasons = evaluate_reviews(pr, head, author, commit_authors, meta, "K0-log", pol,
                                         head_push, humans, timeline)
        if not reasons:
            cls = "K0-log"

    if opts.bootstrap:
        _, local = git("rev-parse", "HEAD")
        checks.add("bootstrap", local == head and any(norm_path(f) == "tools/merge.py"
                                                      for f in files),
                   f"--bootstrap: HEAD ({local[:7]}) должен быть головой PR ({head[:7]}), и PR "
                   "должен добавлять tools/merge.py")
    checks.add("state", pr.get("state") == "OPEN" and pr.get("baseRefName") == branch
               and not pr.get("isDraft"),
               f"PR должен быть открыт, не draft и нацелен в {branch} (state={pr.get('state')}, "
               f"base={pr.get('baseRefName')}, draft={pr.get('isDraft')})")
    checks.add("conflicts", pr.get("mergeable") != "CONFLICTING", "в PR есть конфликты с main")
    checks.add("class", not problems, "; ".join(problems))
    if unlinked:
        if cls == "K3":
            checks.add("commit-authors", False,
                       "у автора коммита нет GitHub-логина (непривязанный email): для K3 отказ")
    checks.add("swarm:pr", meta is not None, why or "")

    me = login(expect(gh_json("me", ["api", "user"]), dict, "api user"))
    allow_same_session = cls == "K0-log" and pol["log_automerge"]["allow_same_session"]
    checks.add("session", bool(str(session or "").strip())
               and (allow_same_session or str(session) != str((meta or {}).get("session"))),
               "сессия не указана или совпадает с сессией, написавшей PR")

    if cls == "K0-log":
        checks.add("review", True)
    elif meta is not None and head:
        info, reasons = evaluate_reviews(pr, head, author, commit_authors, meta, cls, pol,
                                         head_push, humans, timeline, milestone_gate=milestone_gate)
        checks.add("review", not reasons, "; ".join(reasons))
    if unlinked and cls != "K3":
        info["warnings"] = ["у автора коммита нет GitHub-логина: проверка авторов коммитов слабее"]

    if flags["human"]:
        marks = [e for e in timeline if isinstance(e, dict)
                 and e.get("event") in ("labeled", "unlabeled")
                 and (e.get("label") or {}).get("name") == "accepted"]
        last = marks[-1] if marks else None
        by = login(last.get("actor")) if last else None
        when = ts(last.get("created_at")) if last else None
        good = bool(humans and last and last.get("event") == "labeled" and "accepted" in labels
                    and by in humans and when and last_push and when > last_push)
        checks.add("human-gate", good,
                   "нужна метка accepted, поставленная логином из docs/team/humans.txt ПОСЛЕ "
                   "последнего push головы (по серверному времени push; нет данных о push: "
                   "метка считается устаревшей) "
                   f"(метка: {'есть' if 'accepted' in labels else 'нет'}, поставил: {by or '-'}, "
                   f"когда: {last.get('created_at') if last else '-'}, последний push: "
                   f"{last_push.isoformat() if last_push else 'неизвестен'}, "
                   f"humans.txt: {'пуст' if not humans else 'ок'})")

    # contracts: head must contain main (K2); contract paths changed on main after the merge-base
    code, _ = git("merge-base", "--is-ancestor", MAIN_REF, PR_REF)
    if flags["contract"]:
        checks.add("contract-fresh", code == 0,
                   "K2: голова PR не содержит текущий main: обновите ветку (rebase/merge main)")
    _, base = git("merge-base", MAIN_REF, PR_REF)
    stale = []
    if contracts and base:
        _, names = git("diff", "--name-only", "--no-renames", "-z", f"{base}..{MAIN_REF}",
                       raw=True)
        stale = sorted({p for p in names.split("\0") if p and matches(p, contracts)})
    checks.add("contract-after-base", not stale,
               "после базы PR в main менялись контрактные пути (" + ", ".join(stale[:5]) +
               "): нужен rebase/обновление ветки")

    main_runs = (gh_json("main-checks", ["api", f"repos/{repo}/commits/main/check-runs"]) or {})
    _, main_failed = summarize_runs(main_runs.get("check_runs") or [])
    red = [f for f in main_failed if f.split("=")[-1] in CHECK_RED]
    checks.add("main-green", not red or "fix-main" in labels,
               f"main красный ({', '.join(red)}): сливается только PR с меткой fix-main")

    items = head_checks(repo, head) if head else []
    required = repo_pol.get("required_checks", pol.get("required_checks", []))
    gates = repo_pol.get("local_gates") or []
    if items or required:
        pending = [i["name"] for i in items if i["state"] == "pending"]
        failed = [i["detail"] for i in items if i["state"] == "red"]
        missing = [r for r in required if not any(i["name"] == r and i["state"] == "ok"
                                                  for i in items)]
        missing = [m for m in missing if m not in pending and not any(
            m in f for f in failed)]
        checks.add("checks", not pending and not failed and not missing,
                   "; ".join(filter(None, [
                       "проверки ещё идут: " + ", ".join(pending) if pending else "",
                       "проверки не прошли: " + ", ".join(failed) if failed else "",
                       "нет обязательных проверок: " + ", ".join(missing) if missing else ""])))
    # K0-log always requires its gates. Other classes use local gates unless required checks
    # are configured. A green optional check never replaces a local gate.
    if cls == "K0-log":
        if checks.all_ok():
            if gates_done and first is not None and first["class"] == cls and first["head"] == head:
                checks.add("log-secrets", True, "уже пройдено на этой голове")
                checks.add("log-schema", True, "уже пройдено на этой голове")
            else:
                check_session_logs(files, head, author, checks)
    elif not required and gates:
        if not checks.all_ok():
            checks.add("local-gates", True, "пропущены: другие проверки не прошли")
        elif gates_done:
            checks.add("local-gates", True, "уже пройдены")
        else:
            ok, reason = run_gates(gates, head)
            checks.add("local-gates", ok, reason)
    elif not items and not required:
        checks.add("checks", True, "у PR нет проверок и статусов, локальных гейтов для "
                                   "репозитория нет")

    again = expect(gh_json("pr-head", ["pr", "view", number, "-R", repo, "--json",
                                       "headRefOid"]) or {}, dict, "pr view headRefOid")
    checks.add("head-stable", again.get("headRefOid") == head,
               f"head сменился во время проверки: {head} -> {again.get('headRefOid')}")

    if first is not None:
        checks.add("class-stable", cls == first["class"] and flags["contract"] == first["contract"],
                   f"класс или признак контракта сменился между проходами: {first['class']} -> "
                   f"{cls} (контракт {first['contract']} -> {flags['contract']})")
        checks.add("lock", not flags["contract"] or locked,
                   "K2: замок слияния не взят, а на втором проходе нужен")
    method = "merge" if "history-import" in labels else "squash"
    if "history-import" not in labels:
        try:
            settings = gh_json("repo-settings", ["api", f"repos/{repo}"])
        except (GhError, ValueError):
            settings = None
        settings = settings if isinstance(settings, dict) else {}
        if settings.get("allow_squash_merge") is False:
            if settings.get("allow_merge_commit") is False:
                checks.add("method", False, "в репозитории запрещены и squash, и merge-коммит "
                                            "(allow_squash_merge и allow_merge_commit = false)")
            else:
                method = "merge"
    decision = {
        "pr": int(number), "repo": repo, "url": pr.get("url"), "head_sha": head, "class": cls,
        "ok": checks.all_ok(), "method": method, "session": session, "merged_by": me,
        "checks": checks.items, "reasons": checks.reasons(), "review": info,
    }
    ctx = {"head": head, "method": method, "branch": pr.get("headRefName"),
           "cross": bool(pr.get("isCrossRepository")), "needs_contract": flags["contract"],
           "labels": labels, "issue": issues[0] if issues else (meta or {}).get("issue"),
           "reviewers": [a["login"] for a in info.get("approvals", [])], "meta": meta,
           "class": cls,
           "gates_ok": any(c["name"] == "local-gates" and c["result"] == "ok"
                           for c in checks.items)}
    return decision, ctx


# --------------------------------------------------------------------------- merge lock, merge

class LockBusy(Exception):
    pass


def lock_commit(lock, parent, meta):
    """Create a commit (tree of the parent) whose message carries the lock metadata."""
    repo = lock["repo"]
    held = expect(gh_json("lock-parent", ["api", f"repos/{repo}/git/commits/{parent}"]),
                  dict, "git commit")
    tree = (held.get("tree") or {}).get("sha")
    msg = "swarm merge lock\n\n" + json.dumps(meta, ensure_ascii=False, sort_keys=True)
    made = expect(gh_json("lock-commit", ["api", "-X", "POST", f"repos/{repo}/git/commits",
                                          "-f", f"message={msg}", "-f", f"tree={tree}",
                                          "-f", f"parents[]={parent}"]), dict, "new commit")
    return made.get("sha")


def lock_age_minutes(commit):
    """Age of the lock by the SERVER date of its commit (created through the API without an
    explicit date); the `at` of the message is the holder's clock and does not count."""
    when = ts(((commit or {}).get("committer") or {}).get("date"))
    return None if when is None else (now() - when).total_seconds() / 60


def take_lock(pol, meta):
    """Create claim/merge-lock; a lock older than the TTL is taken over by CAS (force=false)."""
    lock = pol["lock"]
    repo, branch = lock["repo"], lock["branch"]
    ttl = pol.get("merge_lock_ttl_minutes", 45)
    main = expect(gh_json("lock-main", ["api", f"repos/{repo}/git/ref/heads/main"]),
                  dict, "git ref main")
    new = lock_commit(lock, (main.get("object") or {}).get("sha"), meta)
    try:
        gh("lock-create", ["api", "-X", "POST", f"repos/{repo}/git/refs",
                           "-f", f"ref=refs/heads/{branch}", "-f", f"sha={new}"], write=True)
        return new
    except GhError as exc:
        if "422" not in str(exc) and "already exists" not in str(exc).lower():
            raise
        first = exc
    try:
        ref = expect(gh_json("lock-ref", ["api", f"repos/{repo}/git/ref/heads/{branch}"]),
                     dict, "lock ref")
        held_sha = (ref.get("object") or {}).get("sha")
        held = expect(gh_json("lock-held", ["api", f"repos/{repo}/git/commits/{held_sha}"]),
                      dict, "lock commit")
    except GhError as exc:
        raise LockBusy(f"{first}; замок не читается: {exc}") from exc
    age = lock_age_minutes(held)
    if age is None or age <= ttl:
        raise LockBusy(f"замок свежий ({'?' if age is None else round(age)} мин, TTL {ttl})")
    new = lock_commit(lock, held_sha, meta)
    try:
        gh("lock-update", ["api", "-X", "PATCH", f"repos/{repo}/git/refs/heads/{branch}",
                           "-f", f"sha={new}", "-F", "force=false"], write=True)
    except GhError as exc:
        raise LockBusy(f"замок перехватил другой: {exc}") from exc
    return new


def lock_holder(pol):
    """sha the lock ref points at; raises GhError when it cannot be read."""
    lock = pol["lock"]
    ref = gh_json("lock-ref", ["api", f"repos/{lock['repo']}/git/ref/heads/{lock['branch']}"])
    return ((ref or {}).get("object") or {}).get("sha")


def release_lock(pol, mine):
    """Delete the lock only when it is read and points at our commit."""
    lock = pol["lock"]
    try:
        try:
            current = lock_holder(pol)
        except GhError as exc:
            print(f"tools/merge: замок {lock['branch']} не читается ({exc}), не снимаю",
                  file=sys.stderr)
            return
        if mine is None or current != mine:
            print(f"tools/merge: замок {lock['branch']} уже чужой, не снимаю", file=sys.stderr)
            return
        gh("lock-delete", ["api", "-X", "DELETE",
                           f"repos/{lock['repo']}/git/refs/heads/{lock['branch']}"], write=True)
    except GhError as exc:
        print(f"tools/merge: замок {lock['branch']} не снят: {exc}", file=sys.stderr)


def do_merge(repo, number, decision, ctx, pol, opts, mine=None):
    if ctx["needs_contract"]:  # last look: the lock must still be ours right before the PUT
        try:
            holder = lock_holder(pol)
        except GhError as exc:
            raise LockBusy(f"замок не читается перед слиянием: {exc}") from exc
        if mine is None or holder != mine:
            raise LockBusy("замок перехвачен другим перед слиянием")
    body = ["api", "-X", "PUT", f"repos/{repo}/pulls/{number}/merge",
            "-f", f"merge_method={ctx['method']}", "-f", f"sha={ctx['head']}"]
    out = gh("merge", body, write=True)
    try:
        resp = json.loads(out) if out.strip() else {}
        merged_sha = (resp or {}).get("sha") or ctx["head"]
    except ValueError:
        # the merge may have happened although the answer is garbage: read the PR again
        after = expect(gh_json("pr-after", ["pr", "view", number, "-R", repo, "--json",
                                            "state,mergeCommit"]) or {}, dict, "pr view state")
        if after.get("state") != "MERGED":
            raise GhError("ответ слияния не разобрать, PR не слит")
        merged_sha = (after.get("mergeCommit") or {}).get("oid") or ctx["head"]
    marker = {"pr": int(number), "sha": merged_sha, "class": decision["class"],
              "merged_by": decision["merged_by"], "session": decision["session"],
              "reviewers": ctx["reviewers"], "at": now().strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        gh("merge-comment", ["pr", "comment", number, "-R", repo, "--body",
                             f"Слит `tools/merge` ({decision['class']}, {ctx['method']}).\n\n"
                             f"<!-- swarm:merge {json.dumps(marker, ensure_ascii=False)} -->"],
           write=True)
    except GhError as exc:
        print(f"tools/merge: PR слит, но комментарий swarm:merge не записан: {exc}", file=sys.stderr)
    if ctx["branch"] and not ctx["cross"]:
        try:
            gh("branch-delete", ["api", "-X", "DELETE",
                                 f"repos/{repo}/git/refs/heads/{ctx['branch']}"], write=True)
        except GhError as exc:
            print(f"tools/merge: ветка {ctx['branch']} не удалена: {exc}", file=sys.stderr)
    after_merge(repo, number, decision, ctx, opts)
    return merged_sha


def after_merge(repo, number, decision, ctx, opts):
    queue = REPO_ROOT / "tools/swarm_queue.py"
    if queue.exists():
        try:
            res = subprocess.run([sys.executable, str(queue), "unblock", "--apply"],
                                 cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=300)
            if res.returncode:
                print(f"tools/merge: swarm_queue unblock --apply -> {res.returncode}",
                      file=sys.stderr)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"tools/merge: swarm_queue unblock не выполнен: {exc}", file=sys.stderr)
    path = opts.session_log or os.environ.get("PIG_SESSION_LOG")
    if path:
        try:
            sys.path.insert(0, str(REPO_ROOT / "tools"))
            import swarm_lib  # noqa: PLC0415
        except ImportError as exc:
            print(f"tools/merge: событие merge не записано (swarm_lib не импортируется: {exc})",
                  file=sys.stderr)
            return
        event = swarm_lib.make_event(
            "merge", repo, ctx.get("issue"), (ctx.get("meta") or {}).get("task_id"),
            decision["merged_by"], platform.node(),
            {"class": decision["class"], "sha": decision["head_sha"]}, pr=int(number),
            at=now().strftime("%Y-%m-%dT%H:%M:%SZ"))
        try:
            written = swarm_lib.emit_event(event, path)
        except Exception as exc:  # the merge is done: a log problem must not fail it
            print(f"tools/merge: событие merge не записано: {exc}", file=sys.stderr)
            return
        if not written:
            print("tools/merge: событие merge не записано (см. сообщение выше)", file=sys.stderr)


# --------------------------------------------------------------------------- main

def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="tools/merge", description=__doc__.split("\n")[0])
    ap.add_argument("pr", help="номер PR")
    ap.add_argument("--repo", help="OWNER/NAME (по умолчанию default_repo политики)")
    ap.add_argument("--session", default=os.environ.get("PIG_SESSION_ID"),
                    help="id сессии сливающего агента (обязателен; или PIG_SESSION_ID)")
    ap.add_argument("--session-log", default=None,
                    help="файл лога сессии для события merge (или PIG_SESSION_LOG)")
    ap.add_argument("--dry-run", action="store_true", help="напечатать решение JSON и не сливать")
    ap.add_argument("--allow-unmerged-script", action="store_true", dest="allow_unmerged",
                    help="только для тестов и только с --dry-run: смягчить проверку checkout")
    ap.add_argument("--bootstrap", action="store_true",
                    help="первое слияние: tools/merge.py на origin/main ещё нет, HEAD == голова "
                         "сливаемого PR, дерево чистое, PR добавляет tools/merge.py")
    args = ap.parse_args(argv)
    if not args.pr.isdigit():
        print("tools/merge: номер PR должен быть числом", file=sys.stderr)
        return EXIT_ERROR
    if args.allow_unmerged and not args.dry_run:
        print("tools/merge: --allow-unmerged-script допустим только с --dry-run", file=sys.stderr)
        return EXIT_ERROR

    def fail(message, code=EXIT_ERROR):
        if args.dry_run:
            print(json.dumps({"pr": int(args.pr), "ok": False, "error": message, "checks": [],
                              "reasons": [message]}, ensure_ascii=False, indent=2))
        else:
            print(f"tools/merge: {message}", file=sys.stderr)
        return code

    if not (args.session or "").strip():
        return fail("нужен --session (или PIG_SESSION_ID): id сессии сливающего агента")
    try:
        pol = load_policy()
    except (OSError, ValueError) as exc:
        return fail(f"политика не читается: {exc}")
    repo = args.repo or pol["default_repo"]
    mine = None
    locked = False
    try:
        decision, ctx = decide(repo, args.pr, pol, args.session, args)
        if args.dry_run:
            print(json.dumps(decision, ensure_ascii=False, indent=2))
            return EXIT_OK if decision["ok"] else EXIT_REFUSED
        if not decision["ok"]:
            print(f"tools/merge: PR #{args.pr} ({repo}) не сливаю:", file=sys.stderr)
            for reason in decision["reasons"]:
                print(f"  - {reason}", file=sys.stderr)
            return EXIT_REFUSED
        first = {"head": decision["head_sha"], "class": ctx["class"],
                 "contract": ctx["needs_contract"]}
        if ctx["needs_contract"]:
            if "contract-change" not in ctx["labels"]:
                gh("label-add", ["pr", "edit", args.pr, "-R", repo, "--add-label",
                                 "contract-change"], write=True)
            mine = take_lock(pol, {"at": now().strftime("%Y-%m-%dT%H:%M:%SZ"),
                                   "session": args.session, "machine": platform.node(),
                                   "pr": f"{repo}#{args.pr}"})
            locked = True
        # second pass right before the PUT: PR, reviews, comments, timeline are read again
        decision, ctx = decide(repo, args.pr, pol, args.session, args, first=first,
                               gates_done=True, locked=locked)
        if not decision["ok"]:
            print(f"tools/merge: PR #{args.pr} не сливаю (повторная проверка перед слиянием):",
                  file=sys.stderr)
            for reason in decision["reasons"]:
                print(f"  - {reason}", file=sys.stderr)
            return EXIT_REFUSED
        sha = do_merge(repo, args.pr, decision, ctx, pol, args, mine=mine)
    except LockBusy as exc:
        print(f"tools/merge: замок слияния занят ({exc}), повторите позже.", file=sys.stderr)
        return EXIT_BUSY
    except (GhError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return fail(f"ошибка gh: {exc}")
    finally:
        if locked:
            release_lock(pol, mine)
    print(f"tools/merge: PR #{args.pr} ({repo}) слит, класс {decision['class']}, "
          f"метод {ctx['method']}, коммит {sha}.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
