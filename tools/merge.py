#!/usr/bin/env python3
"""tools/merge <pr> [--repo OWNER/NAME] [--session ID] [--dry-run]: the only way a PR lands on main.

Policy: pig-game-base production/swarm/README.md, section 5. Rules live in
tools/merge_policy.json (guard paths, K0 paths, local gates, approval counts).

The class of a change is derived by this script from the diff paths and PR labels:
  K0 documents and logs        1 approval
  K1 task (code, tools, tests) 1 approval
  K2 contract-change           K1 + head contains origin main + merge lock branch
  K3 guard files               a PR of guard files only; 2 approvals from 2 logins,
                               one of them of another vendor; after 72 h since the PR
                               was opened one approval of another vendor is enough
  K4 human-gate                K1 + label `accepted` set by a login of docs/team/humans.txt

Every class also needs: open PR to main without conflicts; independent review (an
APPROVED GitHub review on the current head, by a login that is neither the PR author
nor an author of any PR commit, with the marker
`<!-- agent-review sha=<head> verdict=RECOMMEND_MERGE reviewer_model=<m> reviewer_vendor=<v> -->`
and a reviewer model that differs from `author_model` of the `<!-- swarm:pr {...} -->`
marker in the PR body); no later CHANGES_REQUESTED; the merging session differs from the
session of the PR (`--session` or PIG_SESSION_ID; without a session id the gh login must
differ from the PR author); head check runs green (or the local gates of the policy, run
on the head in a temporary worktree, when there are no check runs); main is green unless
the PR has the label `fix-main`. The script refuses to run when tools/merge.py or
tools/merge_policy.json differ from origin/main (--allow-unmerged-script, only with
--dry-run, is for tests).

Method: squash (label `history-import`: merge commit), the expected head sha goes into
the merge request. After the merge: comment with `<!-- swarm:merge {...} -->`, branch
deleted, tools/swarm_queue.py unblock, session-log event `merge`.

--dry-run prints the decision as JSON and merges nothing.
Exit codes: 0 merged (or would merge), 1 refused, 2 usage or gh error, 3 merge lock busy
(try again later).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from github import GhError, gh, gh_json, gh_paginated  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
POLICY_PATH = REPO_ROOT / "tools/merge_policy.json"
SELF_FILES = ("tools/merge.py", "tools/merge_policy.json")
EXIT_OK, EXIT_REFUSED, EXIT_ERROR, EXIT_BUSY = 0, 1, 2, 3

PR_FIELDS = ("number,url,state,isDraft,baseRefName,headRefName,headRefOid,labels,body,"
             "reviews,comments,commits,author,createdAt,mergeable,isCrossRepository")
SWARM_PR_RE = re.compile(r"<!--\s*swarm:pr\s+(\{.*?\})\s*-->", re.DOTALL)
REVIEW_RE = re.compile(r"<!--\s*agent-review:?\s+(.*?)-->", re.DOTALL)
ATTR_RE = re.compile(r'(\w+)=("[^"]*"|[^\s]+)')
MERGE_OK_VERDICTS = {"RECOMMEND MERGE", "APPROVE"}  # APPROVE: legacy marker format
CHECK_OK = {"success", "skipped", "neutral"}
CHECK_RED = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}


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


def git(*args, cwd=None):
    out = subprocess.run(["git", *args], cwd=str(cwd or REPO_ROOT), capture_output=True,
                         text=True, encoding="utf-8")
    return out.returncode, out.stdout.strip()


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
    return any(glob_re(p).match(path) for p in patterns)


def unquoted(text):
    """Text without quoted lines, so a quoted marker does not count."""
    return "\n".join(line for line in (text or "").splitlines()
                     if not line.lstrip().startswith(">"))


def expect(value, kind, what):
    if not isinstance(value, kind):
        raise GhError(f"неожиданный ответ gh для {what}: {type(value).__name__}")
    return value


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


def integrity(allow_unmerged):
    """tools/merge.py and tools/merge_policy.json must equal origin/main (blob hashes)."""
    code, _ = git("fetch", "--quiet", "origin", "main")
    if code:
        return False, "git fetch origin main не удался: не могу сверить скрипт с origin/main"
    problems = []
    for rel in SELF_FILES:
        c1, local = git("hash-object", rel)
        c2, remote = git("rev-parse", f"origin/main:{rel}")
        if c1 or c2:
            problems.append(f"{rel}: нет в checkout или в origin/main")
        elif local != remote:
            problems.append(f"{rel} отличается от origin/main")
    if not problems:
        return True, "tools/merge.py и tools/merge_policy.json совпадают с origin/main"
    text = "; ".join(problems) + ". Запускайте из чистого checkout main (git pull)."
    if allow_unmerged:
        return True, "(--allow-unmerged-script) " + text
    return False, text


def origin_text(rel):
    code, out = git("show", f"origin/main:{rel}")
    return out if code == 0 else None


def load_humans():
    text = origin_text("docs/team/humans.txt")
    logins = set()
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            logins.add(line.lstrip("@").lower())
    return logins


def load_contract_paths(pol):
    text = origin_text(pol.get("contracts_file") or "tools/contracts.json")
    if not text:
        return []
    data = json.loads(text)
    paths = data.get("paths") if isinstance(data, dict) else data
    return [p for p in (paths or []) if isinstance(p, str)]


# --------------------------------------------------------------------------- classification

def classify(files, labels, repo_pol, pol, contracts):
    """Returns (class, flags, problems)."""
    guard = [f for f in files if matches(f, repo_pol["guard_paths"])]
    companions = [f for f in files if f not in guard and matches(f, pol["guard_companions"])]
    others = [f for f in files if f not in guard and f not in companions]
    needs_contract = "contract-change" in labels or any(matches(f, contracts) for f in files)
    needs_human = "human-gate" in labels
    problems = []
    if guard:
        cls = "K3"
        if others:
            problems.append("раздели PR: охранные файлы смешаны с остальными ("
                            + ", ".join(others[:5]) + (", …" if len(others) > 5 else "") + ")")
    elif needs_human:
        cls = "K4"
    elif needs_contract:
        cls = "K2"
    elif files and all(matches(f, repo_pol["k0_paths"]) for f in files):
        cls = "K0"
    else:
        cls = "K1"
    return cls, {"contract": needs_contract, "human": needs_human, "guard_files": guard}, problems


# --------------------------------------------------------------------------- review

def parse_attrs(text):
    return {k.lower(): v.strip('"') for k, v in ATTR_RE.findall(text)}


def pr_marker(body):
    m = SWARM_PR_RE.search(unquoted(body))
    if not m:
        return None, "в описании PR нет маркера <!-- swarm:pr {...} -->"
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return None, "маркер swarm:pr не разобрать как JSON"
    if not isinstance(data, dict) or not data.get("author_model") or not data.get("author_vendor"):
        return None, "в swarm:pr нет author_model или author_vendor"
    return data, None


def review_marker(body, head):
    """(attrs, why-not). The marker must name the head sha and a RECOMMEND MERGE verdict."""
    text = unquoted(body)
    for m in REVIEW_RE.finditer(text):
        attrs = parse_attrs(m.group(1))
        if attrs.get("sha") != head:
            continue
        verdict = (attrs.get("verdict") or "").replace("_", " ").replace("-", " ").upper().strip()
        if not verdict and re.search(r"^\s*RECOMMEND MERGE\s*$", text, re.MULTILINE):
            verdict = "RECOMMEND MERGE"
        if verdict not in MERGE_OK_VERDICTS:
            return None, f"вердикт ревью {verdict or 'не указан'}, нужен RECOMMEND MERGE"
        attrs["vendor"] = (attrs.get("reviewer_vendor") or attrs.get("vendor") or "").lower()
        attrs["model"] = (attrs.get("reviewer_model") or "").lower()
        return attrs, None
    return None, f"нет маркера agent-review sha={head[:7]}…"


def evaluate_reviews(pr, head, author, commit_authors, meta, cls, pol, created):
    info = {"approvals": [], "rejected": []}
    reasons = []
    reviews = sorted((r for r in pr.get("reviews") or [] if isinstance(r, dict)),
                     key=lambda r: r.get("submittedAt") or "")
    latest = {}
    for r in reviews:
        if r.get("state") in ("APPROVED", "CHANGES_REQUESTED"):
            latest[login(r.get("author"))] = r
    for who, r in latest.items():
        if r.get("state") == "CHANGES_REQUESTED":
            reasons.append(f"{who} запросил изменения (CHANGES_REQUESTED) и не одобрил позже")
    author_model = str(meta["author_model"]).lower()
    approved = {}
    for r in reviews:
        who = login(r.get("author"))
        if r.get("state") != "APPROVED" or latest.get(who) is not r:
            continue
        if who == author:
            info["rejected"].append({"login": who, "why": "автор PR"})
        elif who in commit_authors:
            info["rejected"].append({"login": who, "why": "автор коммита PR"})
        elif (r.get("commit") or {}).get("oid") != head:
            info["rejected"].append({"login": who, "why": "одобрение не на текущем head"})
        else:
            attrs, why = review_marker(r.get("body"), head)
            if not attrs:
                info["rejected"].append({"login": who, "why": why})
            elif not attrs["model"]:
                info["rejected"].append({"login": who, "why": "в маркере нет reviewer_model"})
            elif attrs["model"] == author_model:
                info["rejected"].append({"login": who, "why": "модель ревьюера совпадает с автором"})
            else:
                approved[who] = attrs
    info["approvals"] = [{"login": w, "model": a["model"], "vendor": a["vendor"]}
                         for w, a in approved.items()]
    author_vendor = str(meta["author_vendor"]).lower()
    other_vendor = any(a["vendor"] and a["vendor"] != author_vendor for a in approved.values())
    n = len(approved)
    if cls == "K3":
        age_h = (now() - created).total_seconds() / 3600 if created else 0
        info["pr_age_hours"] = round(age_h, 1)
        relaxed = age_h > pol.get("k3_relax_hours", 72)
        if relaxed:
            if n < 1 or not other_vendor:
                reasons.append("K3 старше 72 часов: нужно одно одобрение ревьюера другого вендора")
        elif n < 2 or not other_vendor:
            reasons.append(f"K3 нужны два одобрения от двух логинов, хотя бы одно другого вендора "
                           f"(есть {n}, другой вендор: {'да' if other_vendor else 'нет'})")
    elif n < pol["approvals"].get(cls, 1):
        reasons.append(f"нужно одобрений: {pol['approvals'].get(cls, 1)}, есть валидных: {n}")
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


def contract_after_base(repo, number, cmp):
    """PRs with the label contract-change merged into main after this PR's merge-base."""
    base = (cmp.get("merge_base_commit") or {}).get("sha")
    if not base or cmp.get("status") in ("ahead", "identical"):
        return []
    main = gh_json("compare-main", ["api", f"repos/{repo}/compare/{base}...main"]) or {}
    shas = {c.get("sha") for c in main.get("commits") or []}
    closed = gh_json("closed-prs", ["api", f"repos/{repo}/pulls?state=closed&base=main"
                                    "&sort=updated&direction=desc&per_page=50"]) or []
    return [p["number"] for p in closed
            if p.get("merged_at") and p.get("merge_commit_sha") in shas and p.get("number") != number
            and any(lab.get("name") == "contract-change" for lab in p.get("labels") or [])]


def run_gates(gates, head, number):
    """Run local gates on the PR head in a temporary worktree. Returns (ok, reason)."""
    tmp = None
    cwd = REPO_ROOT
    try:
        if not os.environ.get("GH_FAKE_DIR"):
            code, out = git("fetch", "--quiet", "origin", f"refs/pull/{number}/head")
            if code:
                return False, "не удалось получить refs/pull/%s/head" % number
            tmp = tempfile.mkdtemp(prefix="pig-merge-")
            code, out = git("worktree", "add", "--detach", tmp, head)
            if code:
                return False, f"git worktree add не удался: {out}"
            cwd = Path(tmp)
        for gate in gates:
            cmd = [sys.executable if gate[0] == "python3" else gate[0], *gate[1:]]
            res = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                                 encoding="utf-8", timeout=1800)
            if res.returncode:
                tail = "\n".join((res.stdout + res.stderr).strip().splitlines()[-15:])
                return False, f"гейт `{' '.join(gate)}` -> {res.returncode}\n{tail}"
        return True, ""
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"гейт не запустился: {exc}"
    finally:
        if tmp:
            git("worktree", "remove", "--force", tmp)


# --------------------------------------------------------------------------- decision

def decide(repo, number, pol, session, allow_unmerged, gates_done=False):
    checks = Checks()
    ok, text = integrity(allow_unmerged)
    checks.add("integrity", ok, text)
    repo_pol = pol["repos"].get(repo)
    if not repo_pol:
        checks.add("repo", False, f"репозиторий {repo} не описан в tools/merge_policy.json")
        return {"pr": int(number), "repo": repo, "class": None, "ok": False,
                "checks": checks.items, "reasons": checks.reasons()}, None
    pr = expect(gh_json("pr-view", ["pr", "view", number, "-R", repo, "--json", PR_FIELDS]),
                dict, "pr view")
    for key in ("labels", "reviews", "comments", "commits"):
        if pr.get(key) is not None:
            expect(pr[key], list, key)
    head = pr.get("headRefOid") or ""
    labels = {lab.get("name") for lab in pr.get("labels") or []}
    author = login(pr.get("author"))
    commit_authors = {login(a) for c in pr.get("commits") or [] for a in c.get("authors") or []}
    files_raw = gh_paginated("pr-files", f"repos/{repo}/pulls/{number}/files")
    files = []
    for f in files_raw:
        expect(f, dict, "pr files")
        files += [p for p in (f.get("filename"), f.get("previous_filename")) if p]
    contracts = load_contract_paths(pol) if repo == pol["default_repo"] else []
    cls, flags, problems = classify(files, labels, repo_pol, pol, contracts)

    checks.add("state", pr.get("state") == "OPEN" and pr.get("baseRefName") == "main"
               and not pr.get("isDraft"),
               f"PR должен быть открыт, не draft и нацелен в main (state={pr.get('state')}, "
               f"base={pr.get('baseRefName')}, draft={pr.get('isDraft')})")
    checks.add("conflicts", pr.get("mergeable") != "CONFLICTING", "в PR есть конфликты с main")
    checks.add("class", not problems, "; ".join(problems))
    meta, why = pr_marker(pr.get("body"))
    checks.add("swarm:pr", meta is not None, why or "")

    me = login(expect(gh_json("me", ["api", "user"]), dict, "api user"))
    pr_session = (meta or {}).get("session")
    if session:
        checks.add("session", str(session) != str(pr_session),
                   "сливающая сессия совпадает с сессией, написавшей PR")
    else:
        checks.add("session", me != author,
                   f"нет --session/PIG_SESSION_ID, а логин gh ({me}) совпадает с автором PR")

    info = {}
    if meta is not None and head:
        info, reasons = evaluate_reviews(pr, head, author, commit_authors, meta, cls, pol,
                                         ts(pr.get("createdAt")))
        checks.add("review", not reasons, "; ".join(reasons))

    if flags["human"]:
        humans = load_humans()
        events = gh_paginated("timeline", f"repos/{repo}/issues/{number}/timeline")
        added = [e for e in events if isinstance(e, dict) and e.get("event") == "labeled"
                 and (e.get("label") or {}).get("name") == "accepted"]
        by = login(added[-1].get("actor")) if added else None
        good = bool(humans) and "accepted" in labels and by in humans
        checks.add("human-gate", good,
                   "нужна метка accepted, поставленная логином из docs/team/humans.txt "
                   f"(метка: {'есть' if 'accepted' in labels else 'нет'}, поставил: {by or '-'}, "
                   f"humans.txt: {'пуст' if not humans else 'ок'})")

    cmp = expect(gh_json("compare", ["api", f"repos/{repo}/compare/main...{head}"]) or {},
                 dict, "compare")
    if flags["contract"]:
        checks.add("contract-fresh", cmp.get("status") in ("ahead", "identical"),
                   f"K2: голова PR не содержит текущий main (status={cmp.get('status')}): "
                   "обновите ветку (rebase/merge main)")
    stale = contract_after_base(repo, int(number), cmp)
    checks.add("contract-after-base", not stale,
               f"после базы PR слит contract-change PR #{', #'.join(map(str, stale))}: "
               "нужен rebase/обновление ветки")

    main_runs = (gh_json("main-checks", ["api", f"repos/{repo}/commits/main/check-runs"]) or {})
    _, main_failed = summarize_runs(main_runs.get("check_runs") or [])
    red = [f for f in main_failed if f.split("=")[-1] in CHECK_RED]
    checks.add("main-green", not red or "fix-main" in labels,
               f"main красный ({', '.join(red)}): сливается только PR с меткой fix-main")

    runs = check_runs_of("head-checks", repo, head) if head else []
    gates = repo_pol.get("local_gates") or []
    if runs:
        pending, failed = summarize_runs(runs)
        checks.add("checks", not pending and not failed,
                   "; ".join(filter(None, [
                       "проверки ещё идут: " + ", ".join(map(str, pending)) if pending else "",
                       "проверки не прошли: " + ", ".join(failed) if failed else ""])))
    elif gates:
        if not checks.all_ok():
            checks.add("local-gates", True, "пропущены: другие проверки не прошли")
        elif gates_done:
            checks.add("local-gates", True, "уже пройдены")
        else:
            ok, reason = run_gates(gates, head, number)
            checks.add("local-gates", ok, reason)
    else:
        checks.add("checks", True, "у PR нет check-runs, локальных гейтов для репозитория нет")

    again = expect(gh_json("pr-head", ["pr", "view", number, "-R", repo, "--json",
                                       "headRefOid"]) or {}, dict, "pr view headRefOid")
    checks.add("head-stable", again.get("headRefOid") == head,
               f"head сменился во время проверки: {head} -> {again.get('headRefOid')}")

    method = "merge" if "history-import" in labels else "squash"
    decision = {
        "pr": int(number), "repo": repo, "url": pr.get("url"), "head_sha": head, "class": cls,
        "ok": checks.all_ok(), "method": method, "session": session, "merged_by": me,
        "checks": checks.items, "reasons": checks.reasons(), "review": info,
    }
    ctx = {"head": head, "method": method, "branch": pr.get("headRefName"),
           "cross": bool(pr.get("isCrossRepository")), "needs_contract": flags["contract"],
           "reviewers": [a["login"] for a in info.get("approvals", [])], "meta": meta,
           "gates_ok": any(c["name"] == "local-gates" and c["result"] == "ok"
                           for c in checks.items)}
    return decision, ctx


# --------------------------------------------------------------------------- merge lock, merge

class LockBusy(Exception):
    pass


def take_lock(pol):
    lock = pol["lock"]
    main = expect(gh_json("lock-main", ["api", f"repos/{lock['repo']}/git/ref/heads/main"]),
                  dict, "git ref main")
    sha = (main.get("object") or {}).get("sha")
    try:
        gh("lock-create", ["api", "-X", "POST", f"repos/{lock['repo']}/git/refs",
                           "-f", f"ref=refs/heads/{lock['branch']}", "-f", f"sha={sha}"],
           write=True)
    except GhError as exc:
        if "422" in str(exc) or "already exists" in str(exc).lower():
            raise LockBusy(str(exc)) from exc
        raise


def release_lock(pol):
    lock = pol["lock"]
    try:
        gh("lock-delete", ["api", "-X", "DELETE",
                           f"repos/{lock['repo']}/git/refs/heads/{lock['branch']}"], write=True)
    except GhError as exc:
        print(f"tools/merge: замок {lock['branch']} не снят: {exc}", file=sys.stderr)


def do_merge(repo, number, decision, ctx, pol):
    body = ["api", "-X", "PUT", f"repos/{repo}/pulls/{number}/merge",
            "-f", f"merge_method={ctx['method']}", "-f", f"sha={ctx['head']}"]
    out = gh("merge", body, write=True)
    resp = json.loads(out) if out.strip() else {}
    merged_sha = (resp or {}).get("sha") or ctx["head"]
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
    after_merge(repo, number, decision, ctx)
    return merged_sha


def after_merge(repo, number, decision, ctx):
    queue = REPO_ROOT / "tools/swarm_queue.py"
    if queue.exists():
        try:
            subprocess.run([sys.executable, str(queue), "unblock"], cwd=str(REPO_ROOT),
                           capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"tools/merge: swarm_queue unblock не выполнен: {exc}", file=sys.stderr)
    lib_path = REPO_ROOT / "tools/swarm_lib.py"
    if lib_path.exists():
        try:
            sys.path.insert(0, str(REPO_ROOT / "tools"))
            import swarm_lib  # noqa: PLC0415
            meta = ctx.get("meta") or {}
            swarm_lib.emit_event(swarm_lib.make_event(
                "merge", repo, None, meta.get("task_id"), decision["merged_by"] or "merge",
                None, {"class": decision["class"], "method": ctx["method"],
                       "session": decision["session"], "reviewers": ctx["reviewers"]},
                pr=int(number)))
        except Exception as exc:  # noqa: BLE001 - the log must never break a merge
            print(f"tools/merge: событие merge не записано: {exc}", file=sys.stderr)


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
                    help="id сессии сливающего агента (или PIG_SESSION_ID)")
    ap.add_argument("--dry-run", action="store_true", help="напечатать решение JSON и не сливать")
    ap.add_argument("--allow-unmerged-script", action="store_true",
                    help="только для тестов и только с --dry-run: не сверять скрипт с origin/main")
    args = ap.parse_args(argv)
    if not args.pr.isdigit():
        print("tools/merge: номер PR должен быть числом", file=sys.stderr)
        return EXIT_ERROR
    if args.allow_unmerged_script and not args.dry_run:
        print("tools/merge: --allow-unmerged-script допустим только с --dry-run", file=sys.stderr)
        return EXIT_ERROR

    def fail(message, code=EXIT_ERROR):
        if args.dry_run:
            print(json.dumps({"pr": int(args.pr), "ok": False, "error": message, "checks": [],
                              "reasons": [message]}, ensure_ascii=False, indent=2))
        else:
            print(f"tools/merge: {message}", file=sys.stderr)
        return code

    try:
        pol = load_policy()
    except (OSError, ValueError) as exc:
        return fail(f"политика не читается: {exc}")
    repo = args.repo or pol["default_repo"]
    locked = False
    try:
        decision, ctx = decide(repo, args.pr, pol, args.session, args.allow_unmerged_script)
        if args.dry_run:
            print(json.dumps(decision, ensure_ascii=False, indent=2))
            return EXIT_OK if decision["ok"] else EXIT_REFUSED
        if not decision["ok"]:
            print(f"tools/merge: PR #{args.pr} ({repo}) не сливаю:", file=sys.stderr)
            for reason in decision["reasons"]:
                print(f"  - {reason}", file=sys.stderr)
            return EXIT_REFUSED
        if ctx["needs_contract"]:
            take_lock(pol)
            locked = True
            decision, ctx = decide(repo, args.pr, pol, args.session, False, gates_done=True)
            if not decision["ok"]:
                print(f"tools/merge: PR #{args.pr} не сливаю (после взятия замка):",
                      file=sys.stderr)
                for reason in decision["reasons"]:
                    print(f"  - {reason}", file=sys.stderr)
                return EXIT_REFUSED
        sha = do_merge(repo, args.pr, decision, ctx, pol)
    except LockBusy:
        print("tools/merge: замок слияния занят другим contract-change PR, повторите позже.",
              file=sys.stderr)
        return EXIT_BUSY
    except (GhError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return fail(f"ошибка gh: {exc}")
    finally:
        if locked:
            release_lock(pol)
    print(f"tools/merge: PR #{args.pr} ({repo}) слит, класс {decision['class']}, "
          f"метод {ctx['method']}, коммит {sha}.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
