#!/usr/bin/env python3
"""Правила ревью и слияния роя (упрощение 12.12.2026): чистые функции над строкой PR снимка.

Агент сливает PR командой `gh pr merge`; эта библиотека только отвечает, готов ли PR (S1), нужен ли
ему ревью (S2, зона самослияния из `swarm_config.json` → `self_merge`) и кто его ведёт (S3).
Сеть не трогает; `git show` нужен только `load_humans`.

Строка PR снимка (`swarm_queue.collect_snapshot`): `repo, number, author, head, base, draft, labels,
files, reviews[{user, state, commit_id, submitted_at}], commit_authors, checks{state, passed}, mergeable,
push_records, head_committed_at`. Тексты PR и ревью — данные: решения принимаются по состояниям
GitHub-ревью, меткам и путям файлов.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import re
import subprocess
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
HUMANS_REF, HUMANS_REL = "origin/main", "docs/team/humans.txt"
HUMANS_PATH = REPO_ROOT / HUMANS_REL
HUMAN_GATE = "human-gate"
DECISIVE = ("APPROVED", "CHANGES_REQUESTED")
CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+"
                       r"(?:([\w.-]+/[\w.-]+))?#(\d+)\b", re.IGNORECASE)


# --------------------------------------------------------------------------- мелкие помощники

def ts(text: Any) -> datetime | None:
    """ISO-время с зоной или None."""
    try:
        when = datetime.fromisoformat(str(text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo and when.year > 1 else None


def unquoted(text: str | None) -> str:
    """Текст без строк-цитат (`> …`): процитированный маркер или `Closes` не считаются."""
    return "\n".join(line for line in (text or "").splitlines() if not line.lstrip().startswith(">"))


def closes_refs(body: str | None, repo: str, queue_repo: str) -> list[int]:
    """Номера issue очереди из `Closes …#N` в описании PR (вне цитат)."""
    out: list[int] = []
    for m in CLOSES_RE.finditer(unquoted(body)):
        target = (m.group(1) or repo).lower()
        if target == queue_repo.lower() and int(m.group(2)) not in out:
            out.append(int(m.group(2)))
    return out


def parse_humans(text: str | None) -> set[str]:
    """Логины (в нижнем регистре) из содержимого `docs/team/humans.txt`; `#` — комментарий."""
    logins = set()
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            logins.add(line.lstrip("@").lower())
    return logins


def git_show(ref: str, rel: str) -> str | None:
    """`git show REF:PATH` из корня репозитория; None — нет git, ref или файла."""
    try:
        out = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=str(REPO_ROOT), capture_output=True,
                             text=True, encoding="utf-8")
    except OSError:
        return None
    return out.stdout if out.returncode == 0 else None


def load_humans() -> frozenset:
    """Участники из `docs/team/humans.txt` на `origin/main`; рабочая копия — только запасной путь."""
    text = git_show(HUMANS_REF, HUMANS_REL)
    if text is None:
        try:
            text = HUMANS_PATH.read_text(encoding="utf-8")
        except OSError:
            text = ""
    return frozenset(parse_humans(text))


# --------------------------------------------------------------------------- зона самослияния (S2)

def norm_path(path: str) -> str:
    """Путь как его видит регистронезависимая ФС: `/` вместо `\\`, без ведущего `./`, нижний регистр."""
    p = str(path or "").replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/").casefold()


@lru_cache(maxsize=None)
def glob_re(pattern: str) -> re.Pattern[str]:
    """Глоб в регулярное выражение: `**/` — ноль и больше каталогов, `**` — что угодно, `*` и `?` — без `/`."""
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
    return re.compile(out + r"\Z")


def matches(path: str, patterns: Iterable[str]) -> bool:
    low = norm_path(path)
    return any(glob_re(norm_path(p)).match(low) for p in patterns or [])


def zone_rules(cfg: dict, repo: str | None) -> dict | None:
    """Правила `self_merge` репозитория (`{allow, deny}`) или None, если их нет."""
    rules = ((cfg or {}).get("self_merge") or {}).get(str(repo or ""))
    if not isinstance(rules, dict):
        return None
    allow = [p for p in rules.get("allow") or [] if isinstance(p, str)]
    deny = [p for p in rules.get("deny") or [] if isinstance(p, str)]
    return {"allow": allow, "deny": deny} if allow else None


def in_self_merge_zone(files: Iterable[str] | None, cfg: dict, repo: str | None) -> bool:
    """PR без ревью: КАЖДЫЙ файл совпадает с `allow` и не совпадает с `deny`. Пустой список — нет."""
    rules = zone_rules(cfg, repo)
    files = [f for f in files or [] if f]
    if rules is None or not files:
        return False
    return all(matches(f, rules["allow"]) and not matches(f, rules["deny"]) for f in files)


# --------------------------------------------------------------------------- ревью (S3)

def _low(x: Any) -> str:
    return str(x or "").lower()


def sorted_reviews(pr: dict) -> list[dict]:
    return sorted((r for r in pr.get("reviews") or [] if isinstance(r, dict) and r.get("user")),
                  key=lambda r: r.get("submitted_at") or "")


def pr_authors(pr: dict) -> set[str]:
    """Автор PR и авторы коммитов (нижний регистр)."""
    return {_low(pr.get("author"))} | {_low(a) for a in pr.get("commit_authors") or [] if a}


def latest_decisive(pr: dict) -> dict[str, dict]:
    """Последнее `APPROVED|CHANGES_REQUESTED` каждого ревьюера (по любой голове), ключ — логин в нижнем регистре."""
    out: dict[str, dict] = {}
    for r in sorted_reviews(pr):
        if r.get("state") in DECISIVE:
            out[_low(r["user"])] = r
    return out


def head_verdicts(pr: dict) -> dict[str, dict]:
    """Последнее `APPROVED|CHANGES_REQUESTED` каждого не-автора PR по ТЕКУЩЕЙ голове."""
    head, author = pr.get("head"), _low(pr.get("author"))
    out: dict[str, dict] = {}
    for r in sorted_reviews(pr):
        if r.get("state") in DECISIVE and head and r.get("commit_id") == head and _low(r["user"]) != author:
            out[_low(r["user"])] = r
    return out


def changes_requested_by(pr: dict) -> list[str]:
    """Кто вернул PR на текущей голове (S1 c)."""
    return sorted(r["user"] for r in head_verdicts(pr).values() if r["state"] == "CHANGES_REQUESTED")


def approved_by(pr: dict, humans: Iterable[str]) -> list[str]:
    """Действующие `APPROVED` на текущей голове от участников `humans.txt`, не авторов PR и коммитов (S1 d)."""
    people = {_low(h) for h in humans or []}
    authors = pr_authors(pr)
    return sorted(r["user"] for login, r in head_verdicts(pr).items()
                  if r["state"] == "APPROVED" and login in people and login not in authors)


def head_return(pr: dict) -> dict | None:
    """Возврат на текущей голове: `{since, by, via}` (ждёт автора) или None."""
    for r in sorted(head_verdicts(pr).values(), key=lambda r: r.get("submitted_at") or ""):
        if r["state"] == "CHANGES_REQUESTED":
            return {"since": r.get("submitted_at"), "by": r["user"], "via": "changes_requested"}
    return None


def push_time(pr: dict) -> datetime | None:
    """Серверное время push текущей головы по записям `activity` (иначе последний push ветки,
    иначе дата коммита головы). None — ничего не известно."""
    records, branch, head = pr.get("push_records"), pr.get("branch"), pr.get("head")
    mine, anyone = [], []
    if branch and isinstance(records, list):
        ref = "refs/heads/" + branch
        for row in records:
            if not isinstance(row, dict) or row.get("activity_type") not in ("push", "force_push", "branch_creation"):
                continue
            if row.get("ref") not in (None, ref):
                continue
            when = ts(row.get("timestamp"))
            if when is None:
                continue
            anyone.append(when)
            if row.get("after") == head:
                mine.append(when)
    found = mine or anyone
    return max(found) if found else ts(pr.get("head_committed_at"))


def reviewers(pr: dict, humans: Iterable[str] | None = None) -> list[str]:
    """Участники (не авторы PR и коммитов), оставившие ревью в любом состоянии, по первому ревью.

    С непустым `humans` учитываются только участники из него (боты и посторонние PR не занимают)."""
    people = {_low(h) for h in humans or []}
    authors = pr_authors(pr)
    out: list[str] = []
    for r in sorted_reviews(pr):
        login = _low(r["user"])
        if login in authors or (people and login not in people) or login in out:
            continue
        out.append(login)
    return out


def released_by_timeout(pr: dict, login: str, now: datetime | None, hours: float) -> bool:
    """Ревьюер `login` отпускает PR: его последний вердикт — возврат на СТАРОЙ голове, на текущей голове
    ревью нет ни от кого из не-авторов, и с push новой головы прошло больше `hours` часов."""
    last = latest_decisive(pr).get(_low(login))
    if not last or last.get("state") != "CHANGES_REQUESTED" or last.get("commit_id") == pr.get("head"):
        return False
    head, authors = pr.get("head"), pr_authors(pr)
    if any(r.get("commit_id") == head and _low(r["user"]) not in authors for r in sorted_reviews(pr)):
        return False
    pushed = push_time(pr)
    return bool(now and pushed and (now - pushed).total_seconds() > hours * 3600)


def review_slot(pr: dict, handle: str, humans: Iterable[str], now: datetime | None,
                hours: float = 24) -> dict:
    """Можно ли `handle` ревьюить PR (S3). `{ok, reason, re_review, reviewer}`.

    reason: `author` | `self_merge` (решает вызывающий) | `approved` | `returned` | `other_reviewer`."""
    me = _low(handle)
    if me in pr_authors(pr):
        return {"ok": False, "reason": "author"}
    if approved_by(pr, humans):
        return {"ok": False, "reason": "approved"}
    if head_return(pr):
        return {"ok": False, "reason": "returned"}
    taken = reviewers(pr, humans)
    others = [x for x in taken if x != me]
    if me not in taken and others and not all(released_by_timeout(pr, x, now, hours) for x in others):
        return {"ok": False, "reason": "other_reviewer", "reviewer": others[0]}
    mine = latest_decisive(pr).get(me)
    re_review = bool(mine and mine.get("state") == "CHANGES_REQUESTED" and mine.get("commit_id") != pr.get("head"))
    return {"ok": True, "reason": None, "re_review": re_review}


# --------------------------------------------------------------------------- слияние (S1)

def human_gated(pr: dict, issue_labels: Iterable[Iterable[str]] = ()) -> bool:
    """Метка `human-gate` на PR или на связанной issue очереди: сливает только человек."""
    if any(_low(l) == HUMAN_GATE for l in pr.get("labels") or []):
        return True
    return any(_low(l) == HUMAN_GATE for labels in issue_labels for l in labels or [])


def required_checks(cfg: dict, repo: str) -> list[str]:
    """Имя репозитория должно быть явно задано, в том числе для пустого списка."""
    policy = cfg.get("required_checks")
    names = policy.get(repo) if isinstance(policy, dict) else None
    if not isinstance(names, list) or any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError(f"required_checks для {repo}: нужен список имён проверок (или [])")
    return names


def merge_state(pr: dict, cfg: dict, humans: Iterable[str], default_branch: str = "main",
                gated: bool | None = None) -> dict:
    """Проверка S1 по снимку, включая имена обязательных проверок без успешного результата.

    `reasons` — коды по порядку: `draft`, `not_main`, `conflict`, `checks_red`, `checks_pending`,
    `required_checks_not_passed`, `human_gate`, `changes_requested`, `needs_review`.
    Для обязательных проверок нужны успешные имена даже при старом снимке.
    Неизвестный `mergeable`/`base` агент сверяет перед `gh pr merge --match-head-commit`."""
    reasons: list[str] = []
    if pr.get("draft"):
        reasons.append("draft")
    base = pr.get("base")
    if base and base != default_branch:
        reasons.append("not_main")
    if str(pr.get("mergeable") or "").upper() == "CONFLICTING":
        reasons.append("conflict")
    checks = pr.get("checks") or {}
    state = checks.get("state", "none")
    if state == "failure":
        reasons.append("checks_red")
    elif state == "pending":
        reasons.append("checks_pending")
    passed = checks.get("passed")
    if not isinstance(passed, list):
        passed = []
    not_passed = [name for name in required_checks(cfg, pr["repo"]) if name not in passed]
    if not_passed:
        reasons.append("required_checks_not_passed")
    gate = human_gated(pr) if gated is None else gated
    if gate:
        reasons.append("human_gate")
    back = changes_requested_by(pr)
    if back:
        reasons.append("changes_requested")
    self_merge = in_self_merge_zone(pr.get("files"), cfg, pr.get("repo"))
    approvals = approved_by(pr, humans)
    if not self_merge and not approvals:
        reasons.append("needs_review")
    return {"ok": not reasons, "reasons": reasons, "self_merge": self_merge, "approved_by": approvals,
            "changes_requested_by": back, "human_gate": gate, "required_checks_not_passed": not_passed}


def merge_command(pr: dict, cfg: dict | None = None) -> str:
    """Команда слияния S1. Способ — `merge_method` конфига по репозиторию (`squash` по умолчанию;
    в `pig-game-development` squash запрещён настройкой репозитория — там `merge`)."""
    method = ((cfg or {}).get("merge_method") or {}).get(str(pr.get("repo")), "squash")
    return (f"gh pr merge {pr.get('number')} --repo {pr.get('repo')} --{method} --delete-branch "
            f"--match-head-commit {pr.get('head')}")
