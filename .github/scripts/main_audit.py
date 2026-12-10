#!/usr/bin/env python3
# Канон — pig-game-development/.github/scripts/; копии в других репозиториях совпадают с ним байт в байт.
"""Audit a push to main: each pushed commit must be the merge commit of a merged
PR into main, and the merge must be provable:
- the PR has a comment with the marker `<!-- swarm:merge {"pr":N,"sha":...} -->`
  written by tools/merge: author of the comment is a login from
  docs/team/humans.txt, created_at >= merged_at of the PR, marker.sha ==
  merge_commit_sha of the PR;
- the audit does not trust the marker alone: it rechecks on the server that the
  PR has an APPROVED review on the head sha from a participant who is not the
  PR author.
- the audit recomputes by itself whether the PR touches guard paths (the
  constants GUARD_PATHS / GUARD_EXCLUDE below equal guard_paths / guard_exclude of
  tools/merge_policy.json; a test compares them). For a guard PR it requires
  APPROVED reviews on the head from two different participants other than the
  author; for the rest, from one.
A commit that came around tools/merge (direct push, `gh pr merge`, API merge,
forged marker, too few approvals) opens an issue with the labels guard-change and prio:1.

What the audit proves, and what not: it catches a merge that went AROUND
tools/merge (no marker, a forged marker, approvals missing on the head). It does
NOT prove that every rule of tools/merge was kept (review verdicts, other-model
rule, local gates, accepted label, 72-hour relaxation): a clean audit is not a
review of the merge.
When the audit fails on an API error (exit 2, main goes red): run
`gh run rerun <run id>` (allowed; it is not a `fix-main` PR). A rerun repeats the
audit of the same push.

- one-off exceptions: docs/team/audit-exceptions.txt (lines `owner/repo#N`, a comment
  starts with `#` at the line start or after whitespace) lists PRs of this repository
  that were merged by hand with the lead's permission; the audit accepts the commit of
  such a PR and says so in the output. The file is read from the same tree as
  humans.txt (ROOT): the trusted commit before the push, or, in the first-push
  fallback only, the pushed commit (see .github/workflows/main-audit.yml). A broken
  line is an audit error (exit 2), a missing file is an empty list.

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
# `owner/repo#N`, then optionally whitespace and a `# comment`; `#` right after the repo is the number.
EXCEPTION_RE = re.compile(r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([0-9]+)(?:\s+#.*)?$")
MARKER_RE = re.compile(r"<!--\s*swarm:merge\s+(\{.*?\})\s*-->", re.DOTALL)
ZERO = "0" * 40
# Equal to guard_paths / guard_exclude of tools/merge_policy.json (tests/test_merge_audit.py checks).
GUARD_PATHS = (
    "**/AGENTS.md", "**/CLAUDE.md", ".claude/**", ".codex/**", ".githooks/**", ".github/**",
    "tools/merge*", "tools/merge_policy.json", "tools/lib/**", "tools/install-agent-guards*",
    "tools/contracts.json", "docs/team/humans.txt", "docs/team/audit-exceptions.txt",
    "CODEOWNERS", "**/CODEOWNERS",
)
GUARD_EXCLUDE = (".github/ISSUE_TEMPLATE/**", ".github/pull_request_template.md")
FILES_API_LIMIT = 3000  # the pulls/N/files API returns at most this many files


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
            notes.append(f"в push {cmp['total_commits']} коммитов, проверены последние {len(shas)}")
    if not shas:
        shas = [c["id"] for c in event.get("commits") or []]
        head = (event.get("head_commit") or {}).get("id")
        if head and head not in shas:
            shas.append(head)
    return shas, notes


def merged_pr_of(sha, repo):
    """The merged PR into main (API object) that produced sha, or None.

    A squash commit is the PR's merge_commit_sha; a history-import PR (merge
    commit) also brings its own commits, which the commits/<sha>/pulls API
    reports with the same PR.
    """
    attempts = int(os.environ.get("PIG_AUDIT_PULLS_ATTEMPTS") or 3)
    delay = float(os.environ.get("PIG_AUDIT_RETRY_DELAY") or 10)
    for attempt in range(attempts):
        pulls = gh_json("commit-pulls", ["api", f"repos/{repo}/commits/{sha}/pulls"]) or []
        for p in pulls:
            labels = {lab.get("name") for lab in p.get("labels") or []}
            if p.get("merged_at") and (p.get("base") or {}).get("ref") == "main" and (
                    p.get("merge_commit_sha") == sha or "history-import" in labels):
                return p
        if attempt + 1 < attempts:
            time.sleep(delay)
    return None


def marker_problem(pr, repo, humans):
    """Why no swarm:merge comment of the PR counts, or None when one does."""
    number, merged_at = pr.get("number"), parse_time(pr.get("merged_at"))
    attempts = int(os.environ.get("PIG_AUDIT_PULLS_ATTEMPTS") or 3)
    delay = float(os.environ.get("PIG_AUDIT_RETRY_DELAY") or 10)
    why = "нет комментария с маркером swarm:merge"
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
                        return None
        if attempt + 1 < attempts:
            time.sleep(delay)
    return why


def norm_path(path):
    parts = (path or "").replace("\\", "/").split("/")
    parts = [p if p in ("", ".", "..") else (p.rstrip(". ") or p) for p in parts]
    return "/".join(parts).casefold()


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


def is_guard_path(path):
    low = norm_path(path)
    return (any(glob_re(p.casefold()).match(low) for p in GUARD_PATHS)
            and not any(glob_re(p.casefold()).match(low) for p in GUARD_EXCLUDE))


def touches_guard(pr, repo):
    """Does the PR change a guard path? Decided by the audit itself from the PR files.

    Renames count with both names; a list cut at the API limit counts as guard.
    """
    pages = gh_json("audit-files", ["api", f"repos/{repo}/pulls/{pr.get('number')}/files",
                                    "--paginate", "--slurp"]) or []
    names = []
    for page in pages:
        for item in page if isinstance(page, list) else [page]:
            item = item or {}
            names += [item.get("filename") or "", item.get("previous_filename") or ""]
    count = sum(1 for page in pages for _ in (page if isinstance(page, list) else [page]))
    return count >= FILES_API_LIMIT or any(n and is_guard_path(n) for n in names)


def approval_problem(pr, repo, humans):
    """None when the PR has enough APPROVED reviews on its head.

    One participant other than the author; for a PR touching guard paths, two
    different participants other than the author.
    """
    need = 2 if touches_guard(pr, repo) else 1
    number = pr.get("number")
    head = (pr.get("head") or {}).get("sha")
    author = ((pr.get("user") or {}).get("login") or "").lower()
    pages = gh_json("audit-reviews", ["api", f"repos/{repo}/pulls/{number}/reviews",
                                      "--paginate", "--slurp"]) or []
    approvers = set()
    for page in pages:
        for review in page if isinstance(page, list) else [page]:
            review = review or {}
            login = ((review.get("user") or {}).get("login") or "").lower()
            if (review.get("state") == "APPROVED" and head and review.get("commit_id") == head
                    and login in humans and login != author):
                approvers.add(login)
    if len(approvers) >= need:
        return None
    return (f"нет одобрения APPROVED на голове PR ({(head or '?')[:7]}) от участника, отличного "
            f"от автора: нужно разных участников {need}, есть {len(approvers)}"
            + (" (PR меняет охранные пути)" if need > 1 else ""))


def audit(event, repo):
    """Returns (problems, checked shas, notes)."""
    problems = []
    if event.get("deleted"):
        problems.append("ветка main удалена")
    if event.get("forced"):
        problems.append(f"force push в main: {event.get('before')} -> {event.get('after')}")
    humans = participants()
    exempt = exceptions(repo)
    shas, notes = pushed_shas(event, repo)
    for sha in shas:
        pr = merged_pr_of(sha, repo)
        if pr is None:
            problems.append(f"коммит {sha} не является merge-коммитом слитого PR в main")
            continue
        tag = f"PR #{pr.get('number')} ({sha[:7]})"
        if pr.get("number") in exempt:
            note = (f"{tag}: ИСКЛЮЧЕНИЕ аудита, PR есть в docs/team/audit-exceptions.txt; "
                    "маркер swarm:merge и одобрения не проверялись")
            print(f"main-audit: {note}", file=sys.stderr)
            notes.append(note)
            continue
        for why in (marker_problem(pr, repo, humans), approval_problem(pr, repo, humans)):
            if why:
                problems.append(f"{tag} слит в обход tools/merge: {why}")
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
