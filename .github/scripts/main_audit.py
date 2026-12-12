#!/usr/bin/env python3
# Канон — pig-game-development/.github/scripts/; копии в других репозиториях совпадают с ним байт в байт.
"""Audit a push to main: each pushed commit must be the merge commit of a merged
PR into main, and the merge must be provable:
- the PR has a comment with the marker `<!-- swarm:merge {"pr":N,"sha":...} -->`
  written by tools/merge: author of the comment is a login from
  docs/team/humans.txt, created_at >= merged_at of the PR, marker.sha ==
  merge_commit_sha of the PR;
- the audit rechecks that a participant other than the author approved the PR head,
  or that the PR qualifies for zero approvals under the trusted K0-log policy.
The audit opens an issue with the labels guard-change and prio:1 for: a direct push
without a PR; a merge by a login not in humans.txt (bot, stranger, unknown); an invalid
marker together with a merger who is not a human; a valid swarm:merge marker without an
approval on the PR head or a valid K0-log exemption; a force push.
Residual risk: a merge under a human's login without the marker (button, API or a local
`git merge` with push) is accepted as a merge by a human; only the agent hooks tell it
apart (decision of Oleksandr 11.12.2026, retro).

Merge by a human: a PR whose swarm:merge marker is missing or invalid but whose
`merged_by` (read from repos/<repo>/pulls/<N>) is a login from docs/team/humans.txt was
merged by a person with the GitHub button. That is a normal path: no approvals are
required, no issue is opened. The audit writes a note and one PR comment with the
marker `<!-- swarm:human-merge {"pr":N,"sha":"<merge_commit_sha>","by":"<login>"} -->`
(the next swarm session finishes `swarm_queue.py unblock --apply` and the follow-ups);
the comment is written once per (pr, sha), and a failed write is only a note. A merge
by anyone else (not in humans.txt, a bot, unknown) stays an alarm.

Own commits of a PR that arrived with a merge commit: a commit of a PR merged into main
is accepted when that PR's merge_commit_sha is among the commits of the same push. The
PR itself is checked once, by its merge commit; its own commits give only a note.

What the audit proves, and what not: it catches a merge that went AROUND
tools/merge (no marker, a forged marker, approvals missing on the head). It does
NOT prove that every rule of tools/merge was kept (other-model rule, local gates,
accepted label): a clean audit is not a review of the merge.
When the audit fails on an API error (exit 2, main goes red): run
`gh run rerun <run id>` (allowed; it is not a `fix-main` PR). A rerun repeats the
audit of the same push.

- one-off exceptions: docs/team/audit-exceptions.txt (lines `owner/repo#N`, a comment
  starts with `#` at the line start or after whitespace) lists PRs of this repository
  that were merged by hand as a one-time exception (see docs/team/audit-exceptions.txt);
  the audit accepts the commit of such a PR and says so in the output. The file is
  read from the same tree as humans.txt (ROOT): the trusted commit before the push,
  or, in the first-push fallback only, the pushed commit (see
  .github/workflows/main-audit.yml). A broken line is an audit error (exit 2), a
  missing file is an empty list.

Self-contained (no tools/lib): the same file is used in several repositories.
Usage: main_audit.py <path to the push event JSON>  (GH_REPO=owner/repo)
Exit 0 when clean, 1 when an issue was opened, 2 on any error (with a message).
GitHub can list a fresh merge commit's PR with a delay, so an empty answer is
retried (PIG_AUDIT_PULLS_ATTEMPTS, default 3; PIG_AUDIT_RETRY_DELAY seconds,
default 10); the marker comment is written just after the merge, so a missing
marker is retried the same way.
Tests: GH_FAKE_DIR=<dir> replaces `gh`: each call is logged to calls.jsonl as
{"key", "args"} and answered from <key>.json (or <key>.error to fail).
"""
import base64
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HUMANS = ROOT / "docs/team/humans.txt"
EXCEPTIONS = ROOT / "docs/team/audit-exceptions.txt"
POLICY_PATH = "tools/merge_policy.json"
PR_MARKER_RE = re.compile(r"^\s*<!--\s*swarm:pr\s+(\{.*\})\s*-->\s*$")
FENCE_RE = re.compile(r"^\s{0,3}(```|~~~)")
REVIEW_RE = re.compile(r"<!--\s*agent-review:?\s+(.*?)-->", re.DOTALL)
REVIEW_KEY_RE = re.compile(r"(?<![\w])(\w+)=")
# `owner/repo#N`, then optionally whitespace and a `# comment`; `#` right after the repo is the number.
EXCEPTION_RE = re.compile(r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([0-9]+)(?:\s+#.*)?$")
MARKER_RE = re.compile(r"<!--\s*swarm:merge\s+(\{.*?\})\s*-->", re.DOTALL)
HUMAN_MARKER_RE = re.compile(r"<!--\s*swarm:human-merge\s+(\{.*?\})\s*-->", re.DOTALL)
ZERO = "0" * 40


class GhError(RuntimeError):
    pass


def gh(key, args, write=False):
    """Run `gh <args>` (or the fake) and return stdout. Raises GhError."""
    args = [str(a) for a in args]
    fake = os.environ.get("GH_FAKE_DIR")
    if fake:
        root = Path(fake)
        log = root / "calls.jsonl"
        seen = sum(1 for line in log.read_text(encoding="utf-8").splitlines()
                   if json.loads(line)["key"] == key) if log.exists() else 0
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"key": key, "args": args}) + "\n")
        for name in (f"{key}.{seen + 1}.error", f"{key}.error"):
            if (root / name).exists():
                raise GhError((root / name).read_text(encoding="utf-8").strip() or "fake error")
        for name in (f"{key}.{seen + 1}.json", f"{key}.json"):
            if (root / name).exists():
                return (root / name).read_text(encoding="utf-8")
        if write:
            return ""
        raise GhError(f"GH_FAKE_DIR: нет ответа {key}.json для gh {' '.join(args)}")
    try:
        out = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    except OSError as exc:
        raise GhError(f"gh не запустился: {exc}") from exc
    if out.returncode != 0:
        raise GhError(f"gh {' '.join(args)} -> {out.returncode}: {out.stderr.strip()}")
    return out.stdout


def gh_json(key, args):
    text = gh(key, args)
    return json.loads(text) if text.strip() else None


def participants():
    """Logins from docs/team/humans.txt (lower case). The file comes from the trusted commit."""
    try:
        lines = HUMANS.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise GhError(f"не прочитать {HUMANS}: {exc}") from exc
    logins = {ln.strip().lstrip("@").lower() for ln in lines if ln.strip()
              and not ln.lstrip().startswith("#")}
    if not logins:
        raise GhError(f"{HUMANS} пуст: участников нет")
    return logins


def parse_exceptions(text, repo):
    """PR numbers of `repo` listed in the text of audit-exceptions.txt; a bad line raises GhError."""
    numbers = set()
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = EXCEPTION_RE.match(line)
        if not match:
            raise GhError(f"{EXCEPTIONS.name}:{no}: некорректная строка {raw!r} "
                          "(нужно owner/repo#N, комментарий — после пробела и #)")
        if match.group(1).lower() == (repo or "").lower():
            numbers.add(int(match.group(2)))
    return numbers


def exceptions(repo):
    """PR numbers exempt from the audit in this repository. A missing file is an empty list."""
    try:
        text = EXCEPTIONS.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set()
    except OSError as exc:
        raise GhError(f"не прочитать {EXCEPTIONS}: {exc}") from exc
    return parse_exceptions(text, repo)


def parse_time(value):
    try:
        return datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def pushed_shas(event, repo):
    """Commits introduced by the push, oldest first. Returns (shas, notes)."""
    notes = []
    before, after = event.get("before") or ZERO, event.get("after") or ZERO
    shas = []
    if before != ZERO and after != ZERO and not event.get("forced"):
        cmp = gh_json("compare", ["api", f"repos/{repo}/compare/{before}...{after}"]) or {}
        shas = [c["sha"] for c in cmp.get("commits") or []]
        if cmp.get("total_commits", len(shas)) > len(shas):
            notes.append(f"в push {cmp['total_commits']} коммитов, проверены первые {len(shas)}")
    if not shas:
        shas = [c["id"] for c in event.get("commits") or []]
        head = (event.get("head_commit") or {}).get("id")
        if head and head not in shas:
            shas.append(head)
    return shas, notes


def merged_pr_of(sha, repo, shas=()):
    """The merged PR into main (API object) that produced sha, or None.

    A squash commit is the PR's merge_commit_sha; a history-import PR (merge
    commit) also brings its own commits, which the commits/<sha>/pulls API
    reports with the same PR. Any other own commit of a merged PR is accepted
    when the PR's merge_commit_sha is among `shas` (the same push).
    """
    attempts = int(os.environ.get("PIG_AUDIT_PULLS_ATTEMPTS") or 3)
    delay = float(os.environ.get("PIG_AUDIT_RETRY_DELAY") or 10)
    for attempt in range(attempts):
        pulls = gh_json("commit-pulls", ["api", f"repos/{repo}/commits/{sha}/pulls"]) or []
        for p in pulls:
            labels = {lab.get("name") for lab in p.get("labels") or []}
            if p.get("merged_at") and (p.get("base") or {}).get("ref") == "main" and (
                    p.get("merge_commit_sha") == sha or "history-import" in labels
                    or (p.get("merge_commit_sha") and p.get("merge_commit_sha") in shas)):
                return p
        if attempt + 1 < attempts:
            time.sleep(delay)
    return None


def marker_problem(pr, repo, humans):
    """Return (problem or None, comment pages) for the PR's swarm:merge marker."""
    number, merged_at = pr.get("number"), parse_time(pr.get("merged_at"))
    attempts = int(os.environ.get("PIG_AUDIT_PULLS_ATTEMPTS") or 3)
    delay = float(os.environ.get("PIG_AUDIT_RETRY_DELAY") or 10)
    why = "нет комментария с маркером swarm:merge"
    pages = []
    for attempt in range(attempts):
        pages = gh_json("audit-comments", ["api", f"repos/{repo}/issues/{number}/comments",
                                           "--paginate", "--slurp"]) or []
        for page in pages:
            for comment in page if isinstance(page, list) else [page]:
                comment = comment or {}
                author = ((comment.get("user") or {}).get("login") or "").lower()
                for raw in MARKER_RE.findall(comment.get("body") or ""):
                    try:
                        marker = json.loads(raw)
                    except ValueError:
                        continue
                    if marker.get("pr") != number:
                        continue
                    created = parse_time(comment.get("created_at"))
                    if author not in humans:
                        why = f"маркер swarm:merge написал не участник ({author or '?'})"
                    elif merged_at is None or created is None or created < merged_at:
                        why = "маркер swarm:merge написан раньше слияния"
                    elif marker.get("sha") != pr.get("merge_commit_sha"):
                        why = "sha в маркере swarm:merge не равен merge_commit_sha PR"
                    else:
                        return None, pages
        if attempt + 1 < attempts:
            time.sleep(delay)
    return why, pages


def load_merge_policy(event, repo, audit_dir, api_get=None):
    """Load policy from the trusted checkout or the same commit via Contents API."""
    before = event.get("before")
    # The unchanged workflow points AUDIT_DIR at 'pushed' if the trusted checkout failed.
    if (event.get("forced") or os.environ.get("AUDIT_DIR") == "pushed"
            or not isinstance(before, str) or before == ZERO
            or not re.fullmatch(r"[0-9a-fA-F]{40}", before)):
        return None
    try:
        return json.loads((audit_dir / POLICY_PATH).read_text(encoding="utf-8"))
    except FileNotFoundError:
        pass  # The workflow's sparse checkout omits tools/.
    except (OSError, ValueError, RecursionError):
        return None

    if api_get is None and not (os.environ.get("GH_TOKEN") or os.environ.get("GH_FAKE_DIR")):
        return None
    endpoint = f"repos/{repo}/contents/{POLICY_PATH}?ref={before}"
    try:
        response = gh_json("merge-policy", ["api", endpoint]) if api_get is None else api_get(endpoint)
        if not isinstance(response, dict) or response.get("encoding") != "base64":
            return None
        content = response.get("content")
        if not isinstance(content, str):
            return None
        decoded = base64.b64decode(content.replace("\n", ""), validate=True)
        return json.loads(decoded.decode("utf-8"))
    except (GhError, OSError, ValueError, RecursionError):
        return None


def log_path_pattern(repo, policy):
    """Enable zero approvals only for the development repo in the trusted policy."""
    try:
        config = policy["log_automerge"]
        pattern = config["path_pattern"]
        if (repo != policy["default_repo"] or policy["repos"][repo]["kind"] != "development"
                or config["enabled"] is not True or type(config["approvals"]) is not int
                or config["approvals"] != 0 or not isinstance(pattern, str) or not pattern.strip()):
            return None
        compiled = re.compile(pattern)
        return compiled if "handle" in compiled.groupindex else None
    except (ValueError, KeyError, TypeError, re.error):
        return None


def valid_pr_marker(body):
    """Match tools/merge: the last parsed marker on its own line outside quotes and code."""
    data = {}
    fence = None
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        match = FENCE_RE.match(line)
        if match:
            fence = None if fence == match[1] else (fence or match[1])
            continue
        if fence or line.startswith(("    ", "\t")) or line.lstrip().startswith(">"):
            continue
        match = PR_MARKER_RE.fullmatch(line)
        if match:
            try:
                marker = json.loads(match[1])
            except ValueError:
                continue
            if isinstance(marker, dict):
                data = marker
    session, model, vendor = (str(data.get(key) or "").strip().lower()
                              for key in ("session", "author_model", "author_vendor"))
    prefix, sep, _ = model.partition("/")
    return bool(session and model and vendor and (not sep or not prefix or prefix == vendor))


def paginated_rows(pages, what):
    """Validate the shape produced by gh api --paginate --slurp."""
    if not isinstance(pages, list) or not pages or any(not isinstance(page, list) for page in pages):
        raise GhError(f"неожиданный ответ gh для {what}: ожидался список страниц")
    rows = [row for page in pages for row in page]
    if any(not isinstance(row, dict) for row in rows):
        raise GhError(f"неожиданный ответ gh для {what}: ожидались объекты")
    return rows


def login_of(row):
    return ((row.get("user") or {}).get("login") or "").lower()


def is_log_pr(pr, repo, humans, pattern):
    author = login_of(pr)
    head = (pr.get("head") or {}).get("sha")
    if (pattern is None or not head or author not in humans
            or "[bot]" in author or author.startswith("app/")):
        return False
    endpoint = f"repos/{repo}/pulls/{pr['number']}"
    details = gh_json("pull", ["api", endpoint])
    if (login_of(details) != author or (details.get("head") or {}).get("sha") != head
            or details.get("merge_commit_sha") != pr.get("merge_commit_sha")
            or not valid_pr_marker(details.get("body"))):
        return False
    changed = details.get("changed_files")
    if type(changed) is not int or changed < 1:
        return False
    pages = gh_json("audit-files", ["api", f"{endpoint}/files?per_page=100", "--paginate", "--slurp"])
    files = paginated_rows(pages, "файлов PR")
    if len(files) != changed:
        return False
    seen = set()
    for row in files:
        filename = row.get("filename") or ""
        match = pattern.fullmatch(filename)
        if (row.get("status") != "added" or row.get("previous_filename") or filename in seen
                or not match or (match["handle"] or "").lower() != author):
            return False
        seen.add(filename)
    return True


def review_marker(body):
    """Use the first unquoted agent-review marker with a named SHA, as in tools/merge."""
    unquoted = "\n".join(line for line in (body or "").splitlines()
                         if not line.lstrip().startswith(">"))
    for match in REVIEW_RE.finditer(unquoted):
        raw = match[1]
        keys = list(REVIEW_KEY_RE.finditer(raw))
        attrs = {}
        for i, key in enumerate(keys):
            end = keys[i + 1].start() if i + 1 < len(keys) else len(raw)
            attrs[key[1].lower()] = raw[key.end():end].strip().strip('"').strip()
        if attrs.get("sha"):
            verdict = re.sub(r"[\s_-]+", " ", attrs.get("verdict", "")).upper().strip()
            return attrs["sha"], verdict
    return None


def latest_formal_reviews(number, repo, reviews):
    """Keep the latest formal review per login, with the SHA of that review."""
    dismissals = set()
    if any(row.get("state") == "DISMISSED" and row.get("id") not in (None, "")
           for row in reviews):
        pages = gh_json("audit-timeline", ["api", f"repos/{repo}/issues/{number}/timeline",
                                         "--paginate", "--slurp"])
        dismissals = {(((row.get("actor") or {}).get("login") or "").lower(),
                       str((row.get("dismissed_review") or {}).get("review_id")))
                      for row in paginated_rows(pages, "таймлайна PR")
                      if row.get("event") == "review_dismissed"
                      and (row.get("dismissed_review") or {}).get("review_id") not in (None, "")}

    formal = {}
    for row in sorted(reviews, key=lambda row: row.get("submitted_at") or ""):
        who, state = login_of(row), row.get("state")
        if state == "DISMISSED":
            # Match tools/merge.evaluate_reviews: only the reviewer's own dismissal counts.
            review_id = row.get("id")
            if review_id not in (None, "") and (who, str(review_id)) in dismissals:
                continue
            state = "CHANGES_REQUESTED"
        if state in ("APPROVED", "CHANGES_REQUESTED"):
            formal[who] = (state, row.get("commit_id"))
    return formal


def log_review_problem(reviews, comments, formal):
    """Check all reviewers and SHAs for active returns on the zero-approval path."""
    markers = {}
    entries = [(row, row.get("submitted_at"), row.get("state")) for row in reviews]
    entries += [(row, row.get("created_at"), None) for row in comments]
    # Match tools/merge.evaluate_reviews: each SHA has its own sequence of markers.
    for row, timestamp, state in sorted(entries, key=lambda entry: entry[1] or ""):
        marker = review_marker(row.get("body"))
        if marker is None and state not in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            continue
        who, when = login_of(row), parse_time(timestamp)
        if not who or when is None or when.tzinfo is None:
            raise GhError("у ревью или маркера agent-review нет автора либо времени")
        if marker is not None:
            sha, verdict = marker
            markers[who, sha] = verdict
    for who, (state, _) in formal.items():
        if state == "CHANGES_REQUESTED":
            return f"{who}: CHANGES_REQUESTED"
    for (who, _), verdict in markers.items():
        if verdict == "RETURN FOR REVISION":
            return f"{who}: RETURN_FOR_REVISION"
    return None


def approval_problem(pr, repo, humans, log_pattern, comments):
    """None when the PR has enough APPROVED reviews on its head.

    A PR with an active K0-log block uses the ordinary requirement of one
    approval from a participant other than the author.
    """
    need = 1
    number = pr.get("number")
    head = (pr.get("head") or {}).get("sha")
    author = login_of(pr)
    pages = gh_json("audit-reviews", ["api", f"repos/{repo}/pulls/{number}/reviews",
                                      "--paginate", "--slurp"])
    reviews = paginated_rows(pages, "ревью PR")
    formal = latest_formal_reviews(number, repo, reviews)
    log_block = None
    if is_log_pr(pr, repo, humans, log_pattern):
        log_block = log_review_problem(reviews, paginated_rows(comments, "комментариев PR"), formal)
        if log_block is None:
            return None
    approvers = {who for who, (state, sha) in formal.items()
                 if state == "APPROVED" and head and sha == head and who in humans and who != author}
    if len(approvers) >= need:
        return None
    problem = (f"нет одобрения участника, не автора PR, на голове PR ({(head or '?')[:7]}): "
               f"нужно {need}, есть {len(approvers)}")
    return f"{problem}; K0-log: {log_block}" if log_block else problem


def merger_of(pr, repo):
    full = gh_json("pull", ["api", f"repos/{repo}/pulls/{pr.get('number')}"]) or {}
    return ((full.get("merged_by") or {}).get("login") or "").lower()


def write_human_merge_comment(pr, repo, login):
    """Once per (pr, sha): a PR comment with the swarm:human-merge marker. Raises GhError."""
    number, sha = pr.get("number"), pr.get("merge_commit_sha")
    pages = gh_json("audit-comments", ["api", f"repos/{repo}/issues/{number}/comments",
                                       "--paginate", "--slurp"]) or []
    for page in pages:
        for comment in page if isinstance(page, list) else [page]:
            for raw in HUMAN_MARKER_RE.findall((comment or {}).get("body") or ""):
                try:
                    marker = json.loads(raw)
                except ValueError:
                    continue
                if marker.get("pr") == number and marker.get("sha") == sha:
                    return False
    marker = json.dumps({"pr": number, "sha": sha, "by": login}, ensure_ascii=False)
    body = (f"<!-- swarm:human-merge {marker} -->\n"
            f"Аудит main: PR слит человеком ({login}) кнопкой GitHub, без `tools/merge`; "
            "одобрения не требуются. Следующая сессия роя доделывает "
            "`swarm_queue.py unblock --apply` и замечания.")
    gh("human-merge-comment", ["api", f"repos/{repo}/issues/{number}/comments",
                               "-f", f"body={body}"], write=True)
    return True


def audit(event, repo, api_get=None):
    """Returns (problems, checked shas, notes)."""
    problems = []
    if event.get("deleted"):
        problems.append("ветка main удалена")
    if event.get("forced"):
        problems.append(f"force push в main: {event.get('before')} -> {event.get('after')}")
    humans = participants()
    exempt = exceptions(repo)
    log_pattern = log_path_pattern(repo, load_merge_policy(event, repo, ROOT, api_get))
    shas, notes = pushed_shas(event, repo)
    checked = set()
    for sha in shas:
        pr = merged_pr_of(sha, repo, set(shas))
        if pr is None:
            problems.append(f"коммит {sha} не является merge-коммитом слитого PR в main")
            continue
        number = pr.get("number")
        labels = {lab.get("name") for lab in pr.get("labels") or []}
        if (pr.get("merge_commit_sha") != sha and "history-import" not in labels):
            note = (f"коммит {sha[:7]} — коммит PR #{number}, пришёл merge-коммитом "
                    f"{str(pr.get('merge_commit_sha'))[:7]}")
            notes.append(note)
            continue
        if number in checked:
            continue
        checked.add(number)
        tag = f"PR #{number} ({sha[:7]})"
        if number in exempt:
            note = (f"{tag}: ИСКЛЮЧЕНИЕ аудита, PR есть в docs/team/audit-exceptions.txt; "
                    "маркер swarm:merge и одобрения не проверялись")
            print(f"main-audit: {note}", file=sys.stderr)
            notes.append(note)
            continue
        why, comments = marker_problem(pr, repo, humans)
        if why is None:
            why = approval_problem(pr, repo, humans, log_pattern, comments)
            if why:
                problems.append(f"{tag} слит в обход tools/merge: {why}")
            continue
        merger = merger_of(pr, repo)
        if merger not in humans:
            problems.append(f"{tag} слит в обход tools/merge: {why}; "
                            f"слил не участник ({merger or '?'})")
            continue
        note = (f"{tag}: слияние человеком {merger} кнопкой GitHub (без tools/merge); "
                "одобрения не требуются")
        print(f"main-audit: {note}", file=sys.stderr)
        notes.append(note)
        try:
            write_human_merge_comment(pr, repo, merger)
        except (GhError, ValueError) as exc:
            note = f"{tag}: комментарий swarm:human-merge не записан: {exc}"
            print(f"main-audit: {note}", file=sys.stderr)
            notes.append(note)
    return problems, shas, notes


def open_issue(event, problems, notes):
    pusher = (event.get("pusher") or {}).get("name") or "неизвестно"
    body = "\n".join(
        ["Аудит main нашёл изменения в обход `tools/merge` (политика слияния роя).", "",
         f"- push от: `{pusher}`", f"- compare: {event.get('compare') or '-'}", ""]
        + [f"- {p}" for p in problems] + [f"- примечание: {n}" for n in notes]
        + ["", "Что делать: разобраться, кто и зачем, при необходимости откатить через PR."])
    title = f"main-audit: в main изменения не из tools/merge ({(event.get('after') or '')[:7]})"
    try:
        gh("issue-create", ["issue", "create", "--title", title, "--label", "guard-change",
                            "--label", "prio:1", "--body", body], write=True)
    except GhError as exc:
        # The labels may not exist in this repository: an issue without them is still a signal.
        print(f"main-audit: issue с метками не создан ({exc}), пробую без меток", file=sys.stderr)
        gh("issue-create-nolabels", ["issue", "create", "--title", title, "--body", body],
           write=True)


def main(argv):
    if len(argv) != 2 or not os.environ.get("GH_REPO"):
        print("usage: GH_REPO=owner/repo main_audit.py <event.json>", file=sys.stderr)
        return 2
    repo = os.environ["GH_REPO"]
    stage = "чтение события"
    try:
        event = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        stage = "проверка коммитов"
        problems, shas, notes = audit(event, repo)
        print(json.dumps({"checked": shas, "problems": problems, "notes": notes},
                         ensure_ascii=False, indent=2))
        if not problems:
            return 0
        stage = "создание issue"
        open_issue(event, problems, notes)
        return 1
    except Exception as exc:  # noqa: BLE001 - any failure must be loud and non-zero
        print(f"main-audit: ошибка на шаге «{stage}»: {type(exc).__name__}: {exc}. "
              "Аудит не завершён, main остаётся без проверки: разберитесь вручную.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
