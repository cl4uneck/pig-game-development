#!/usr/bin/env python3
# Канон — pig-game-development/.github/scripts/; копии в других репозиториях совпадают с ним байт в байт.
"""Audit a push to main: each pushed commit must be the merge commit of a merged
PR into main, and the merge must be provable:
- the PR has a comment with the marker `<!-- swarm:merge {"pr":N,"sha":...} -->`
  written by tools/merge: author of the comment is a login from
  docs/team/humans.txt, created_at >= merged_at of the PR, marker.sha ==
  merge_commit_sha of the PR;
- the audit does not trust the marker alone: it rechecks on the server that any
  PR has an APPROVED review on the head sha from a participant who is not the
  PR author.
The audit opens an issue with the labels guard-change and prio:1 for: a direct push
without a PR; a merge by a login not in humans.txt (bot, stranger, unknown); an invalid
marker together with a merger who is not a human; a valid swarm:merge marker without an
approval on the PR head; a force push or an unreachable audit checkpoint.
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
NOT prove that every rule of tools/merge was kept (review verdicts, other-model
rule, local gates, accepted label): a clean audit is not a
review of the merge.
When the audit fails on an API error (exit 2, main goes red): run
`gh run rerun <run id>` (allowed; it is not a `fix-main` PR). A rerun uses the
original push head and resolves the latest completed checkpoint from an earlier run.

Previously the workflow loaded the auditor from `before`. The pushed workflow now
pins the auditor with `AUDIT_SCRIPT_SHA256`. When the script itself changes, the new
workflow's hash verifies the updated script from the pushed tree before execution.

- one-off exceptions: docs/team/audit-exceptions.txt (lines `owner/repo#N`, a comment
  starts with `#` at the line start or after whitespace) lists PRs of this repository
  that were merged by hand as a one-time exception (see docs/team/audit-exceptions.txt);
  the audit accepts the commit of such a PR and says so in the output. The file is
  read from the same tree as humans.txt: the previous audit checkpoint, the parent
  of the checkpoint protocol installation during rollout, or the trusted pre-push
  commit. The first-push fallback can use the pushed commit (see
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
HUMAN_MARKER_RE = re.compile(r"<!--\s*swarm:human-merge\s+(\{.*?\})\s*-->", re.DOTALL)
ZERO = "0" * 40
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
CHECKPOINT_RUN = "main-audit checkpoint-v1"
CHECKPOINT_STEP = "Record completed audit"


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


def participants(path=HUMANS, text=None):
    """Logins from docs/team/humans.txt (lower case). The file comes from the trusted commit."""
    try:
        lines = (path.read_text(encoding="utf-8") if text is None else text).splitlines()
    except OSError as exc:
        raise GhError(f"не прочитать {path}: {exc}") from exc
    logins = {ln.strip().lstrip("@").lower() for ln in lines if ln.strip()
              and not ln.lstrip().startswith("#")}
    if not logins:
        raise GhError(f"{path} пуст: участников нет")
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


def exceptions(repo, path=EXCEPTIONS):
    """PR numbers exempt from the audit in this repository. A missing file is an empty list."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set()
    except OSError as exc:
        raise GhError(f"не прочитать {path}: {exc}") from exc
    return parse_exceptions(text, repo)


def parse_time(value):
    try:
        return datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def checkpoint_attempt(run, repo):
    """A rerun can obscure a completed verdict in an earlier attempt."""
    endpoint = f"repos/{repo}/actions/runs/{run['id']}/attempts"
    sha = run["head_sha"]
    for attempt in range(run["run_attempt"], 0, -1):
        state = (run if attempt == run["run_attempt"] else
                 gh_json("audit-attempt", ["api", f"{endpoint}/{attempt}"]))
        if state["status"] != "completed" or state["conclusion"] not in {"success", "failure"}:
            continue
        pages = gh_json("audit-jobs", ["api", f"{endpoint}/{attempt}/jobs?per_page=100",
                                      "--paginate", "--slurp"])
        for job in (job for page in pages for job in page["jobs"]):
            if (job["name"] == "audit" and job["head_sha"] == sha
                    and job["status"] == "completed" and job["conclusion"] == state["conclusion"]):
                if any(step["name"] == CHECKPOINT_STEP and step["conclusion"] == "success"
                       for step in job["steps"]):
                    return True
    return False


def last_checkpoint(repo):
    """Find the latest earlier push with an explicit, completed audit verdict."""
    current = int(os.environ["GITHUB_RUN_NUMBER"])
    workflow = f"repos/{repo}/actions/workflows/main-audit.yml/runs"
    # No API search filters: filtered run listings are capped at 1,000 results.
    # The API lists newest runs first. Read pages lazily until a verdict is found.
    page = 1
    while True:
        data = gh_json("audit-runs", ["api", f"{workflow}?per_page=100&page={page}"])
        for run in data["workflow_runs"]:
            if (run["run_number"] < current and run["event"] == "push"
                    and run["head_branch"] == "main"
                    and run["display_title"] == f"{CHECKPOINT_RUN} {run['head_sha']}"
                    and run["head_sha"] != ZERO and checkpoint_attempt(run, repo)):
                return run["head_sha"]
        if len(data["workflow_runs"]) < 100:
            return None
        page += 1


def git(history, *args, missing=None):
    out = subprocess.run(["git", "-C", history, *args], capture_output=True,
                         text=True, encoding="utf-8")
    if out.returncode == missing:
        return None
    if out.returncode:
        raise GhError(f"git {' '.join(args)}: {out.stderr.strip()}")
    return out.stdout


def has_commit(history, sha):
    return bool(sha and sha != ZERO and
                git(history, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}", missing=1))


def checkpoint_range(event, repo, history):
    """Use local reachability for the whole range, including side branches of merges."""
    before, after = event["before"], event["after"]
    checkpoint = last_checkpoint(repo)
    if any(not SHA_RE.fullmatch(sha) for sha in (before, after, checkpoint or ZERO)):
        raise GhError("некорректный SHA push или отметки аудита")
    if git(history, "rev-parse", "--is-shallow-repository").strip() != "false":
        raise GhError("для аудита нужна полная история Git")

    base, problems, notes = checkpoint, [], []
    if checkpoint is None and before != ZERO and after != ZERO and not event.get("forced"):
        # The parent of the protocol's introduction is the migration boundary.
        # It stays fixed if the first checkpoint-capable pushes are cancelled.
        introduced = git(history, "log", "--first-parent", "--diff-merges=first-parent", "-1", "--format=%P",
                         "-S", f"run-name: {CHECKPOINT_RUN}", after,
                         "--", ".github/workflows/main-audit.yml").split()
        base = introduced[0] if introduced else None
        notes.append(f"нет завершённого аудита с отметкой; начало диапазона: {base or 'корень истории'}")

    if checkpoint:
        if not has_commit(history, checkpoint):
            problems.append(f"отметка аудита {checkpoint} недоступна")
        elif after != ZERO and git(history, "merge-base", "--is-ancestor", checkpoint, after,
                                   missing=1) is None:
            problems.append(f"отметка аудита {checkpoint} вне истории {after}")
        if problems:
            base = before if has_commit(history, before) else None
            if base is None:
                notes.append(f"коммит before {before} недоступен; диапазон коммитов не проверен")
            elif after != ZERO:
                if git(history, "merge-base", base, after, missing=1) is None:
                    notes.append(f"before {before} и {after} не имеют общего предка; диапазон коммитов не проверен")
                    base = None
                else:
                    notes.append(f"резервный диапазон аудита: {base}..{after}")

    shas = []
    if after != ZERO and (base or checkpoint is None):
        bounds = [after, f"^{base}"] if base else [after]
        shas = git(history, "rev-list", "--topo-order", "--reverse", *bounds).split()
    return shas, problems, notes, base, checkpoint


def checkpoint_policy(event, repo, history, checkpoint, initial_install):
    """Use one trusted tree for both policy files across the whole range."""
    before = event["before"]
    for sha in (checkpoint, before):
        if has_commit(history, sha) and git(history, "ls-tree", sha, "--", "docs/team/humans.txt"):
            humans = git(history, "show", f"{sha}:docs/team/humans.txt")
            # ls-tree distinguishes an absent optional file from a failed read.
            entry = git(history, "ls-tree", sha, "--", "docs/team/audit-exceptions.txt")
            exempt = git(history, "show", f"{sha}:docs/team/audit-exceptions.txt") if entry else ""
            return participants(text=humans), parse_exceptions(exempt, repo)
    trusted_dir = os.environ.get("PIG_AUDIT_TRUSTED_DIR")
    if trusted_dir and (Path(trusted_dir) / "docs/team/humans.txt").is_file():
        root = Path(trusted_dir) / "docs/team"
        return participants(root / "humans.txt"), exceptions(repo, root / "audit-exceptions.txt")
    if before == ZERO or (initial_install and not git(
            history, "ls-tree", before, "--", ".github/scripts/main_audit.py")):
        root = Path(history) / "docs/team"
        return participants(root / "humans.txt"), exceptions(repo, root / "audit-exceptions.txt")
    raise GhError(f"нет доверенного дерева правил аудита для {before}")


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


def approval_problem(pr, repo, humans):
    """None when the PR has enough APPROVED reviews on its head.

    One participant other than the author, for any PR.
    """
    need = 1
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
    return (f"нет одобрения участника, не автора PR, на голове PR ({(head or '?')[:7]}): "
            f"нужно {need}, есть {len(approvers)}")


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


def audit(event, repo):
    """Returns (problems, checked shas, notes)."""
    problems = []
    if event.get("deleted"):
        problems.append("ветка main удалена")
    if event.get("forced"):
        problems.append(f"force push в main: {event.get('before')} -> {event.get('after')}")
    history = os.environ.get("PIG_AUDIT_HISTORY")
    if history:
        shas, range_problems, notes, base, checkpoint = checkpoint_range(event, repo, history)
        problems.extend(range_problems)
        before = event["before"]
        if not range_problems and base != before and event["after"] != ZERO:
            notes.append(f"диапазон аудита: {base or 'корень истории'}..{event['after']}")
        if range_problems and not shas:
            return problems, shas, notes
        policy_checkpoint = checkpoint or base
        if (checkpoint is None and base and base != before
                and not git(history, "ls-tree", base, "--", "docs/team/humans.txt")):
            raise GhError(f"Audit migration base {base} is missing docs/team/humans.txt")
        humans, exempt = checkpoint_policy(event, repo, history, policy_checkpoint,
                                           initial_install=(checkpoint is None and base == before))
    else:
        humans = participants()
        exempt = exceptions(repo)
        shas, notes = pushed_shas(event, repo)
    range_shas = set(shas)
    checked = set()
    for sha in shas:
        pr = merged_pr_of(sha, repo, range_shas)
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
        why = marker_problem(pr, repo, humans)
        if why is None:
            why = approval_problem(pr, repo, humans)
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
        if problems:
            stage = "создание issue"
            open_issue(event, problems, notes)
        if os.environ.get("PIG_AUDIT_HISTORY") and event["after"] != ZERO:
            stage = "запись отметки аудита"
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
                output.write("completed=true\n")
        return int(bool(problems))
    except Exception as exc:  # noqa: BLE001 - any failure must be loud and non-zero
        print(f"main-audit: ошибка на шаге «{stage}»: {type(exc).__name__}: {exc}. "
              "Аудит не завершён, main остаётся без проверки: разберитесь вручную.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
