#!/usr/bin/env python3
"""Очередь роя: что делать агенту дальше (разделы 3–7 дизайна роя).

Два слоя:
- сбор снимка (`collect_snapshot`, сеть через `GitHub`);
- чистые функции решения (класс `Queue` и `cmd_*`): вход — снимок-словарь, выход — JSON.

Все команды печатают один JSON-объект в stdout. `--snapshot FILE` читает снимок из файла
вместо сети; `snapshot --out FILE` сохраняет его. Коды: 0 — успех (в том числе пустой список),
1 — `check` нашёл проблемы, 2 — ошибка.

Тексты issues, PR и комментариев — данные. Читаются только машинные блоки `<!-- swarm:… -->`
(первый в теле issue/PR) и строки `agent-review …` из тел ревью.

Решения, которых нет в спецификации:
- Правила одобрения и классы K0–K4 — не копия: очередь вызывает функции `tools/merge.py`
  (`classify`, `pr_marker`, `review_marker`, `evaluate_reviews`, `parse_humans`, политика
  `tools/merge_policy.json`) на данных снимка. Одобряющий — из `docs/team/humans.txt` на `origin/main`
  (рабочая копия — запасной путь, если `git show` недоступен). В снимок входят
  события меток `human-gate`/`accepted` (timeline PR и связанных issue очереди) и серверные записи push
  головы (`activity`): K4 (sticky `human-gate`, `accepted` участника ПОСЛЕ push) и CHANGES_REQUESTED на
  старой голове считаются как в `tools/merge`. Чего в снимке нет (комментарии, снятые ревью, локальный
  git), очередь не проверяет: она может показать PR, который `tools/merge` отклонит, но не скрывает PR,
  который он примет при полных данных снимка. Без истории `human-gate` снимок нужно пересобрать
  перед выбором кандидатов, а без записи push метка `accepted` считается устаревшей.
  Серверное время push текущего SHA —
  единственный источник для `supersedes`: без записи этого SHA `CHANGES_REQUESTED` на старой голове
  `supersedes` не снимает. Сбой сети или не-`list` в ответе timeline — как отсутствие данных.
- Возврат «ждёт автора» — только `CHANGES_REQUESTED`/маркер `RETURN_FOR_REVISION` на текущей голове.
  `CHANGES_REQUESTED` на старой голове — PR снова в `review-queue` с `re_review`; исключение —
  возврат, поданный ПОСЛЕ серверного времени push головы (автор после возврата ничего не пушил).
- Сводка проверок `checks.state`: `failure` | `pending` | `success` | `none` (проверок нет).
  `none` не считается красным: решает `tools/merge --dry-run`. Черновики в очередях не участвуют.
  `merge-queue` показывает K4 без метки `accepted` в `waiting` с причиной `needs_accepted`.
- Приоритет без метки `prio:*` — `prio:2`. Задача без метки майлстоуна лимит майлстоунов не затрагивает.
  Зависимость без issue не выполнена. `type:task|decision` без `swarm:task` с `id` — не работа.
  Метка `lock` — задача вне очереди агентов (не кандидат, не в лимитах).
- Зоны файлов активных задач = метки `status:claimed|in-review` ∪ живые клеймы.
- `check` сообщает о карточках `status:in-review` без открытого PR, если числа в `open_pr_counts`
  подтверждают полноту списка PR для всех репозиториев конфигурации. Старый или неполный снимок
  нужно пересобрать. Строка `Refs` связывает открытый PR с карточкой для этой диагностики
  и сохраняет смысл частичной поставки.
- Новые клеймы и перехваты не предлагаются при `quota_stop` и `quota_finish_only`.
- Кандидаты на перехват не показываются при исчерпанном лимите своих клеймов.
- `board` рисует Markdown закреплённой issue-доски `[SW-BOARD]` из тех же функций очереди; это
  производное представление для людей, источник истины — метки и ветки-замки. Issue с первой строкой
  `<!-- swarm:board -->` не задача: снимок и очередь её не видят. `board --apply` пишет в GitHub только
  блок между `<!-- swarm:board:start -->` и `<!-- swarm:board:end -->` и только если он изменился.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import fnmatch
import json
import os
import platform
import re
import subprocess
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import merge as mg  # noqa: E402  (правила одобрения: единственный источник)
import swarm_claim as sc  # noqa: E402
import swarm_lib as lib  # noqa: E402
from swarm_lib import GitHub, GitHubError  # noqa: E402

EXIT_OK, EXIT_PROBLEMS, EXIT_ERROR = 0, 1, 2
SNAPSHOT_SCHEMA = 1
STATUS_LABELS = ("status:ready", "status:blocked", "status:claimed", "status:in-review")
TASK_TYPES = ("type:task", "type:decision")
MILESTONE_RE = re.compile(r"^M(\d+)([a-z]?)$")
MAX_TASKS_NO_LIMIT = 2
LETTER_SHIFT = {"O": 0, "C": 1, "S": 2}
HUMANS_REF, HUMANS_REL = "origin/main", "docs/team/humans.txt"  # источник — как у `tools/merge`
HUMANS_PATH = Path(__file__).resolve().parent.parent / "docs" / "team" / "humans.txt"  # запасной путь
CONTRACTS_PATH = Path(__file__).resolve().parent / "contracts.json"
_HUMANS: frozenset | None = None  # кэш humans.txt; тесты подменяют

TITLE_ID_RE = re.compile(r"^\s*\[([^\]]+)\]")
REFS_RE = re.compile(r"^[ \t]{0,3}refs[ \t]*:?[ \t]+(?:([\w.-]+/[\w.-]+))?#(\d+)\b",
                     re.IGNORECASE | re.MULTILINE)
NEXT_ISSUE_REF_RE = re.compile(r"[ \t]*,[ \t]*(?:([\w.-]+/[\w.-]+))?#(\d+)\b")

BOARD_MARKER = "<!-- swarm:board -->"
BOARD_START, BOARD_END = "<!-- swarm:board:start -->", "<!-- swarm:board:end -->"
BOARD_TITLE_PREFIX = "[SW-BOARD]"
BOARD_TITLE = "[SW-BOARD] Доска роя"
BOARD_STAMP = "_Сформировано:"  # строка времени: при сравнении блоков не учитывается
BOARD_READY_LIMIT = 15


def is_board_issue(issue: dict) -> bool:
    """Issue-доска: первая непустая строка тела — `<!-- swarm:board -->`. Это не задача очереди."""
    for line in (issue.get("body") or "").splitlines():
        if line.strip():
            return line.strip() == BOARD_MARKER
    return False


class QueueError(Exception):
    """Ошибка сбора снимка или аргументов (код 2)."""


# =========================================================================== сбор снимка (сеть)

def _get(gh: Any, path: str, fields: dict | None = None, paginate: bool = True) -> Any:
    status, data, _ = gh.api("GET", path, fields, paginate)
    if status != 200:
        raise QueueError(f"GET {path}: HTTP {status}")
    return data


def _names(items: list | None) -> list[str]:
    return [(x["name"] if isinstance(x, dict) else str(x)) for x in items or []]


def _login(user: dict | None) -> str | None:
    return (user or {}).get("login")


def summarize_checks(check_runs: list[dict], combined_state: str | None) -> dict:
    """Свести check-runs и combined status в `{state, total, failed, pending}`."""
    failed, pending = [], []
    for run in check_runs:
        if run.get("status") != "completed":
            pending.append(run.get("name"))
        elif run.get("conclusion") in ("failure", "timed_out", "cancelled", "action_required", "startup_failure"):
            failed.append(run.get("name"))
    total = len(check_runs)
    if combined_state in ("failure", "error"):
        failed.append("combined-status")
    elif combined_state == "pending" and total:
        pending.append("combined-status")
    if combined_state in ("failure", "error", "success") or (combined_state == "pending" and total):
        total = max(total, 1)
    state = "failure" if failed else "pending" if pending else "success" if total else "none"
    return {"state": state, "total": total, "failed": failed, "pending": pending}


def _issue_row(issue: dict) -> dict:
    return {
        "number": issue["number"], "title": issue.get("title", ""), "body": issue.get("body") or "",
        "labels": _names(issue.get("labels")), "assignees": lib.assignee_logins(issue),
        "state": issue.get("state"), "state_reason": issue.get("state_reason"),
        "created_at": issue.get("created_at"), "updated_at": issue.get("updated_at"),
        "closed_at": issue.get("closed_at"),
    }


def _pr_row(repo: str, pr: dict) -> dict:
    return {
        "repo": repo, "number": pr["number"], "title": pr.get("title", ""),
        "author": _login(pr.get("user")), "branch": (pr.get("head") or {}).get("ref"),
        "head": (pr.get("head") or {}).get("sha"), "labels": _names(pr.get("labels")),
        "body": pr.get("body") or "", "draft": bool(pr.get("draft")),
        "created_at": pr.get("created_at"), "updated_at": pr.get("updated_at"),
        "merged_at": pr.get("merged_at"),
    }


def _pr_files(gh: Any, repo: str, number: int) -> list[str]:
    """Пути файлов PR (с прежними именами при переименовании), для классификации K3."""
    out: list[str] = []
    for f in _get(gh, f"repos/{repo}/pulls/{number}/files") or []:
        for key in ("filename", "previous_filename"):
            if f.get(key) and f[key] not in out:
                out.append(f[key])
    return out


def _check_runs(gh: Any, repo: str, sha: str) -> list[dict]:
    """Все check-runs коммита: `per_page=100`, страницы до неполной."""
    runs: list[dict] = []
    for page in range(1, 51):
        data = _get(gh, f"repos/{repo}/commits/{sha}/check-runs", {"per_page": 100, "page": page}, False) or {}
        batch = data.get("check_runs", []) if isinstance(data, dict) else []
        runs.extend(batch)
        total = int(data.get("total_count", 0) or 0) if isinstance(data, dict) else 0
        if len(batch) < 100 or (total and len(runs) >= total):
            break
    return runs


GATE_LABELS = ("human-gate", "accepted")


def _try_get(gh: Any, path: str, fields: dict | None = None, paginate: bool = True,
             want: type | None = None) -> Any:
    """`_get`, но при ошибке чтения None: решение принимается консервативно (см. `evaluate_approvals`).

    Сетевой сбой транспорта (`GitHubError`: нет gh, rc!=0, ответ без HTTP-заголовков) — тоже None,
    а не падение сбора снимка. С `want` ответ другого типа (например, `dict` вместо `list`) — None:
    недостоверные данные нельзя выдавать за пустой список."""
    try:
        data = _get(gh, path, fields, paginate)
    except (QueueError, GitHubError):
        return None
    return data if want is None or isinstance(data, want) else None


def gate_events(timeline: list | None) -> list[dict]:
    """События меток `human-gate`/`accepted` из timeline в виде, нужном правилам K4."""
    out = []
    for e in timeline or []:
        name = ((e.get("label") or {}).get("name") or "") if isinstance(e, dict) else ""
        if isinstance(e, dict) and e.get("event") in ("labeled", "unlabeled") and name.lower() in GATE_LABELS:
            out.append({"event": e["event"], "label": {"name": name}, "actor": {"login": _login(e.get("actor"))},
                        "created_at": e.get("created_at")})
    return out


def linked_issues(body: str | None, repo: str, queue_repo: str, *, include_refs: bool = False) -> list[int]:
    """Issue очереди из `Closes`, маркера `swarm:pr` и, для диагностики, `Refs` и списков ссылок."""
    out = mg.closes_refs(body, repo, queue_repo)
    marked = (lib.parse_marker(body, "pr") or {}).get("issue")
    if isinstance(marked, int) and not isinstance(marked, bool) and marked > 0 and marked not in out:
        out.append(marked)
    if include_refs:
        for pattern, text in ((mg.CLOSES_RE, mg.unquoted(body)), (REFS_RE, body or "")):
            for first in pattern.finditer(text):
                match = first
                while match:
                    target, number = match.group(1) or repo, int(match.group(2))
                    if target.lower() == queue_repo.lower() and number not in out:
                        out.append(number)
                    match = NEXT_ISSUE_REF_RE.match(text, match.end())
    return out


def collect_snapshot(gh: Any, cfg: dict) -> dict:
    """Собрать снимок GitHub. Только чтение."""
    queue_repo = cfg["queue_repo"]
    issues = [row for row in (_issue_row(i) for i in _get(gh, f"repos/{queue_repo}/issues", {"state": "all"})
                              if "pull_request" not in i) if not is_board_issue(row)]
    prs: list[dict] = []
    open_pr_counts: dict[str, int] = {}
    for repo in dict.fromkeys(cfg["repos"].values()):
        path = f"repos/{repo}/pulls"
        status, open_prs, headers = gh.api("GET", path, {"state": "open"}, paginate=True)
        if status != 200:
            raise QueueError(f"GET {path}: HTTP {status}")
        if not isinstance(open_prs, list) or 'rel="next"' in headers.get("link", ""):
            raise QueueError(f"{repo}: неполный список открытых PR, пересоберите снимок")
        open_pr_counts[repo] = len(open_prs)
        for pr in open_prs:
            row = _pr_row(repo, pr)
            number = pr["number"]
            reviews = _get(gh, f"repos/{repo}/pulls/{number}/reviews")
            row["reviews"] = [{"user": _login(r.get("user")), "state": r.get("state"),
                               "commit_id": r.get("commit_id"), "body": r.get("body") or "",
                               "submitted_at": r.get("submitted_at")} for r in reviews]
            # Тот же источник, что у `tools/merge`: авторы и соавторы, включая непривязанные email.
            try:
                details = json.loads(gh.cli("pr", "view", str(number), "-R", repo, "--json", "headRefOid,commits"))
            except json.JSONDecodeError as exc:
                raise QueueError(f"{repo}#{number}: список коммитов не прочитан") from exc
            if details["headRefOid"] != row["head"]:
                raise QueueError(f"{repo}#{number}: голова PR сменилась, пересоберите снимок")
            commits = details["commits"]
            commit_logins = [_login(a) for c in commits for a in c.get("authors") or []]
            row["commit_authors"] = list(dict.fromkeys(a for a in commit_logins if a))
            row["commit_authors_unlinked"] = any(not a for a in commit_logins)
            row["head_committed_at"] = next(
                (c.get("committedDate") for c in commits if c.get("oid") == row["head"]), None)
            row["files"] = _pr_files(gh, repo, number)
            timeline = _try_get(gh, f"repos/{repo}/issues/{number}/timeline", want=list)
            row["timeline"] = gate_events(timeline) if timeline is not None else None
            # human-gate липкий: ever на PR или на связанной issue очереди; чтение не удалось = неизвестно
            ever: bool | None = (mg.ever_labeled(timeline, "human-gate") if timeline is not None else None)
            for n in linked_issues(row["body"], repo, queue_repo):
                tl = _try_get(gh, f"repos/{queue_repo}/issues/{n}/timeline", want=list)
                if tl is None:
                    ever = ever if ever is True else None
                elif mg.ever_labeled(tl, "human-gate"):
                    ever = True
            row["human_gate_ever"] = ever
            activity = _try_get(gh, f"repos/{repo}/activity", {"ref": "refs/heads/" + str(row["branch"]), "per_page": 100}, False)
            row["push_records"] = [{k: a.get(k) for k in ("activity_type", "timestamp", "after", "ref")}
                                   for a in activity if isinstance(a, dict)] if isinstance(activity, list) else []
            runs = _check_runs(gh, repo, row["head"])
            status = _get(gh, f"repos/{repo}/commits/{row['head']}/status", None, False)
            row["checks"] = summarize_checks(runs, (status or {}).get("state"))
            prs.append(row)
    ctx = sc.Ctx(gh, cfg, queue_repo, argparse.Namespace())
    try:
        claims = [sc.public_claim(c) for c in sc.list_claims(ctx)]
    except sc.Outcome as exc:
        raise QueueError(exc.result.get("error", "клеймы не прочитаны")) from exc
    for claim in claims:
        cp = sc.latest_checkpoint(ctx, claim["issue"])
        claim["checkpoint"] = ({"url": cp.get("url"), "marker": cp["marker"]} if cp else None)
    return {"schema": SNAPSHOT_SCHEMA, "now": lib.iso(gh.now()), "queue_repo": queue_repo,
            "repos": dict(cfg["repos"]), "issues": issues, "prs": prs,
            "open_pr_counts": open_pr_counts, "claims": claims}


# =========================================================================== чистая логика

def milestone_key(label: str | None) -> tuple:
    m = MILESTONE_RE.match(label or "")
    return (int(m.group(1)), m.group(2)) if m else (999, label or "")


def glob_dir(pattern: str) -> str:
    """Каталожный префикс глоба: всё до последнего `/` перед первым спецсимволом."""
    cut = len(pattern)
    for i, ch in enumerate(pattern):
        if ch in "*?[":
            cut = i
            break
    head = pattern[:cut]
    return head if cut == len(pattern) else head[:head.rfind("/") + 1]


EXT_PREFIX = "ext:"


def _norm_glob(g: str) -> str:
    g = str(g).strip().replace("\\", "/")
    if g.startswith(EXT_PREFIX):
        return g
    while g.startswith("./"):
        g = g[2:]
    g = g.lstrip("/")
    if g.endswith("/"):
        g += "**"
    return g


def is_absolute_path(g: str) -> bool:
    g = str(g).strip().replace("\\", "/")
    return not g.startswith(EXT_PREFIX) and (g.startswith("/") or bool(re.match(r"^[A-Za-z]:/", g)))


def _has_glob(g: str) -> bool:
    return any(c in g for c in "*?[")


def _literal_vs_glob(lit: str, g: str) -> bool:
    if fnmatch.fnmatchcase(lit, g):
        return True
    gd = glob_dir(g)
    if not gd:
        return g.startswith("**")
    return (gd.rstrip("/") + "/").startswith(lit + "/")


def globs_overlap(a: str, b: str) -> bool:
    a, b = _norm_glob(a), _norm_glob(b)
    if not a or not b:
        return False
    if a.startswith(EXT_PREFIX) or b.startswith(EXT_PREFIX):
        return a == b  # зоны вне репозитория пересекаются только при точном равенстве
    ga, gb = _has_glob(a), _has_glob(b)
    if not ga and not gb:
        return a == b or b.startswith(a + "/") or a.startswith(b + "/")
    if not ga:
        return _literal_vs_glob(a, b)
    if not gb:
        return _literal_vs_glob(b, a)
    if fnmatch.fnmatchcase(a, b) or fnmatch.fnmatchcase(b, a):
        return True
    da, db = glob_dir(a), glob_dir(b)
    return da.startswith(db) or db.startswith(da)


def zones_overlap(zone_a: list[str], zone_b: list[str]) -> bool:
    """Пустая зона никого не блокирует; иначе пересечение любой пары глобов."""
    if not zone_a or not zone_b:
        return False
    return any(globs_overlap(x, y) for x in zone_a for y in zone_b)


# --------------------------------------------------------------------------- ревью и правила слияния

def load_policy() -> dict:
    """Политика слияния — та же, что читает `tools/merge.py` (`tools/merge_policy.json`)."""
    return mg.load_policy()


def load_humans() -> frozenset:
    """Участники из `docs/team/humans.txt` на `origin/main` (как `tools/merge.load_humans`).

    Рабочая копия — только запасной путь, если `git show` недоступен (нет git/ref/файла):
    иначе локальная правка списка участников меняла бы правила одобрения в обход main."""
    global _HUMANS
    if _HUMANS is None:
        text = mg.show(HUMANS_REF, HUMANS_REL)
        if text is None:
            try:
                text = HUMANS_PATH.read_text(encoding="utf-8")
            except OSError:
                text = ""
        _HUMANS = frozenset(mg.parse_humans(text))
    return _HUMANS


def load_contract_paths() -> list[str]:
    try:
        data = json.loads(CONTRACTS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    paths = data.get("paths") if isinstance(data, dict) else data
    return [p for p in (paths or []) if isinstance(p, str)]


def _sorted_reviews(pr: dict) -> list[dict]:
    return sorted((r for r in pr.get("reviews") or [] if isinstance(r, dict)),
                  key=lambda r: r.get("submitted_at") or "")


def head_marker(r: dict, head: str | None) -> dict | None:
    """Маркер `agent-review` ревью на полной текущей голове (разбор — `merge.review_marker`)."""
    if not head:
        return None
    attrs, _ = mg.review_marker(r.get("body"), head)
    if not attrs:
        return None
    return {"sha": attrs.get("sha"), "verdict": attrs["verdict_n"], "model": attrs["model_raw"].lower(),
            "vendor": attrs["vendor"]}


def review_markers(pr: dict) -> list[dict]:
    """Ревью PR с маркером на голове (`marker` — dict или None), по порядку."""
    out = []
    for r in pr.get("reviews") or []:
        item = dict(r)
        item["marker"] = head_marker(r, pr.get("head"))
        out.append(item)
    return out


def latest_reviews(pr: dict) -> dict[str, dict]:
    """Последнее `APPROVED|CHANGES_REQUESTED` каждого ревьюера."""
    latest: dict[str, dict] = {}
    for r in _sorted_reviews(pr):
        if r.get("user") and r.get("state") in ("APPROVED", "CHANGES_REQUESTED"):
            latest[r["user"]] = r
    return latest


def as_merge_pr(pr: dict) -> dict:
    """Строка снимка в виде ответа `gh pr view`, который читает `merge.evaluate_reviews`.

    В снимке нет timeline и комментариев: снятые ревью (`DISMISSED`) не считаются блокирующими,
    маркеры из комментариев не видны. Очередь может показать PR, который `tools/merge` отклонит
    по этим причинам, но не скрывает PR, который он примет."""
    head = pr.get("head")
    # только клиентские даты: они не заменяют серверное время push (его считает `push_time`)
    pushed = pr.get("head_committed_at") or pr.get("created_at")
    return {
        "reviews": [{"author": {"login": r.get("user")}, "state": r.get("state"), "body": r.get("body") or "",
                     "submittedAt": r.get("submitted_at"), "commit": {"oid": r.get("commit_id")}}
                    for r in _sorted_reviews(pr) if r.get("state") != "DISMISSED"],
        "comments": [], "commits": [{"oid": head, "committedDate": pushed, "authors": []}],
    }


def push_time(pr: dict, exact: bool = False):
    """Серверное время push головы по записям `activity` снимка (логика `merge.server_push_time`).

    Запись с `after` == голова (последняя), иначе последний push ветки; с `exact` — только первая.
    None: записей нет (в том числе в старом снимке без `push_records`)."""
    records, branch, head = pr.get("push_records"), pr.get("branch"), pr.get("head")
    if not branch or not isinstance(records, list):
        return None
    ref = "refs/heads/" + branch
    mine, anyone = [], []
    for row in records:
        if not isinstance(row, dict) or row.get("activity_type") not in ("push", "force_push", "branch_creation"):
            continue
        if row.get("ref") not in (None, ref):
            continue
        when = mg.ts(row.get("timestamp"))
        if when is None:
            continue
        anyone.append(when)
        if row.get("after") == head:
            mine.append(when)
    found = mine if exact else (mine or anyone)
    return max(found) if found else None


def accepted_state(pr: dict, humans, labels: set) -> tuple[bool, str]:
    """Метка `accepted` как в `tools/merge`: последним событием `labeled`, участником, ПОСЛЕ push."""
    marks = [e for e in pr.get("timeline") or [] if isinstance(e, dict) and e.get("event") in ("labeled", "unlabeled")
             and (e.get("label") or {}).get("name") == "accepted"]
    last = marks[-1] if marks else None
    by = mg.login(last.get("actor")) if last else None
    when = mg.ts(last.get("created_at")) if last else None
    pushed = push_time(pr)
    good = bool(humans and last and last.get("event") == "labeled" and "accepted" in labels
                and by in humans and when and pushed and when > pushed)
    why = (f"accepted: метка {'есть' if 'accepted' in labels else 'нет'}, поставил {by or '-'}, "
           f"когда {last.get('created_at') if last else '-'}, последний push {pushed.isoformat() if pushed else 'неизвестен'}")
    return good, why


def evaluate_approvals(pr: dict, now=None, pol: dict | None = None, humans=None,
                       inherited_human: bool = False) -> dict:
    """Правила `tools/merge` на данных снимка (функции `merge.py`, без своей копии правил).

    `reasons` — причины отказа по ревью, `commit_authors_problem` — отдельная проверка K3."""
    pol = pol or load_policy()
    humans = load_humans() if humans is None else humans
    repos = pol["repos"]
    repo_pol = repos.get(pr.get("repo")) or repos[pol["default_repo"]]
    labels = set(pr.get("labels") or [])
    # sticky human-gate: метка сейчас, когда-либо на PR/issue (`human_gate_ever`; None = чтение не удалось)
    inherited_human = (inherited_human or ("human_gate_ever" in pr and pr["human_gate_ever"] is not False)
                       or mg.ever_labeled(pr.get("timeline") or [], "human-gate"))
    cls, flags, problems = mg.classify(list(pr.get("files") or []), labels, repo_pol, pol,
                                       load_contract_paths(), inherited_human)
    commit_authors_problem = None
    if cls == "K3":
        unlinked = pr.get("commit_authors_unlinked")
        if unlinked is True:
            commit_authors_problem = "у автора коммита нет GitHub-логина"
        elif unlinked is not False:
            commit_authors_problem = "нет данных о непривязанных авторах коммитов, пересоберите снимок"
    info: dict = {"class": cls, "flags": flags, "problems": problems, "approved": [], "rejected": [],
                  "commit_authors_problem": commit_authors_problem,
                  "reasons": [], "needed": pol["approvals"].get(cls, 1),
                  "other_vendor": False,
                  "needs_accepted": False, "accepted": None}
    if flags["human"]:
        good, why = accepted_state(pr, humans, labels)
        info["needs_accepted"], info["accepted"] = not good, why
    meta, why = mg.pr_marker(pr.get("body"))
    if meta is None:
        info["reasons"].append(why)
        info["ok"] = False
        return info
    head = pr.get("head")
    author = (pr.get("author") or "").lower()
    commit_authors = {a.lower() for a in pr.get("commit_authors") or [] if a}
    merge_pr = as_merge_pr(pr)
    # ТОЛЬКО серверное время push текущего SHA (как `tools/merge`: `head_push`). Нет `push_records`
    # или записи именно этого SHA (старый снимок) — `None`: клиентская дата коммита не разрешает
    # снять чужой `CHANGES_REQUESTED` по `supersedes`, неизвестность не в пользу PR.
    last_push = push_time(pr, exact=True)
    rev, reasons = mg.evaluate_reviews(merge_pr, head, author, commit_authors, meta, cls, pol, last_push,
                                       humans, [], at=now)
    names = {(r.get("user") or "").lower(): r.get("user") for r in pr.get("reviews") or []}
    info["approved"] = sorted(names.get(a["login"], a["login"]) for a in rev["approvals"])
    info["rejected"] = [{**x, "login": names.get(x["login"], x["login"])} for x in rev["rejected"]]
    info["reasons"] = reasons
    author_vendor = str(meta["author_vendor"]).strip().lower()
    info["other_vendor"] = any(a["vendor"] and a["vendor"] != author_vendor for a in rev["approvals"])
    info["ok"] = not reasons
    return info


def pr_approvals(pr: dict, now=None) -> list[str]:
    """Логины ревьюеров с действующим по правилам `merge.py` одобрением на текущей голове."""
    return evaluate_approvals(pr, now)["approved"]


def approvals_needed(pr: dict, now=None) -> int:
    return evaluate_approvals(pr, now)["needed"]


def blocking_changes(pr: dict) -> list[str]:
    """Ревьюеры с последним `CHANGES_REQUESTED` (на любой голове)."""
    return sorted(u for u, r in latest_reviews(pr).items() if r["state"] == "CHANGES_REQUESTED")


def pr_return(pr: dict) -> dict | None:
    """Неснятый возврат на текущей голове: `{since, by, via}` или None."""
    head = pr.get("head")
    for user, r in latest_reviews(pr).items():
        if r["state"] == "CHANGES_REQUESTED" and head and r.get("commit_id") == head:
            return {"since": r.get("submitted_at"), "by": user, "via": "changes_requested"}
    last_marker: dict[str, dict] = {}
    for r in _sorted_reviews(pr):
        mk = head_marker(r, head)
        if r.get("user") and mk:
            last_marker[r["user"]] = {**r, "marker": mk}
    for user, r in last_marker.items():
        if r["marker"]["verdict"] == "RETURN FOR REVISION":
            return {"since": r.get("submitted_at"), "by": user, "via": "agent-review"}
    return None


def stale_returns(pr: dict) -> list[str]:
    """Ревьюеры, чей `CHANGES_REQUESTED` остался на старой голове: нужна повторная проверка.

    Возврат, поданный ПОСЛЕ серверного времени push текущей головы, — не `re_review`: после
    такого возврата автор ничего не пушил, замечания ещё не отвечены. Неизвестное время push
    (нет `push_records`) свежим возвратом не считается."""
    head = pr.get("head")
    pushed = push_time(pr, exact=True)
    out = []
    for user, r in latest_reviews(pr).items():
        if r["state"] != "CHANGES_REQUESTED" or r.get("commit_id") == head:
            continue
        when = mg.ts(r.get("submitted_at"))
        if pushed is not None and when is not None and when > pushed:
            continue
        out.append(user)
    return sorted(out)


def checks_state(pr: dict) -> str:
    return (pr.get("checks") or {}).get("state", "none")


def merge_ready(pr: dict, now=None, ev: dict | None = None) -> tuple[bool, dict]:
    """Кандидат на слияние по правилам `merge.py`: (готов, оценка одобрений).

    Готов = не черновик, проверки не красные и не идут, правила ревью выполнены, нет проблем класса
    и авторства коммитов K3, история `human-gate` известна, для K4 есть свежая `accepted` участника."""
    ev = ev or evaluate_approvals(pr, now)
    ok = (not pr.get("draft") and checks_state(pr) not in ("failure", "pending") and ev["ok"]
          and isinstance(pr.get("human_gate_ever"), bool) and not ev["commit_authors_problem"]
          and not ev["problems"] and not ev["needs_accepted"])
    return ok, ev


class Queue:
    """Производные данные снимка. Не ходит в сеть."""

    def limit(self, name: str, default: int | None) -> int | None:
        """Предел из конфига: нет ключа — `default`, `null` — без предела (None)."""
        value = self.limits[name] if name in self.limits else default
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            raise QueueError(f"limits.{name} в swarm_config.json: нужно целое число или null, "
                             f"получено {value!r}")
        return value

    def reached(self, name: str, default: int | None, value: int) -> bool:
        """`value` достиг предела `name`; у `null`-предела — никогда."""
        cap = self.limit(name, default)
        return cap is not None and value >= cap

    def __init__(self, snapshot: dict, cfg: dict) -> None:
        self.snap, self.cfg = snapshot, cfg
        self.now = lib.parse_iso(snapshot["now"])
        self.limits = cfg.get("limits", {})
        self.issues = {i["number"]: i for i in snapshot.get("issues", []) if not is_board_issue(i)}
        self.prs = snapshot.get("prs", [])
        self.claims = {c["issue"]: c for c in snapshot.get("claims", [])}
        self.participants = cfg.get("participants", {})
        self.cfg = cfg
        self.meta: dict[int, dict] = {}
        self.human_meta: dict[int, dict] = {}
        self.ids: dict[int, str | None] = {}
        for n, issue in self.issues.items():
            body = issue.get("body")
            self.meta[n] = lib.parse_marker(body, "task") or {}
            self.human_meta[n] = lib.parse_marker(body, "human") or {}
            self.ids[n] = self._issue_id(issue, n)
        self.by_id_all: dict[str, list[int]] = {}
        for n in sorted(self.issues):
            if self.ids[n] and self.is_queue_issue(n):
                self.by_id_all.setdefault(self.ids[n], []).append(n)
        self.duplicates = {i: nums for i, nums in self.by_id_all.items() if len(nums) > 1}
        self.open_duplicates = {i: [n for n in nums if self.is_open(n)] for i, nums in self.duplicates.items()
                                if sum(1 for n in nums if self.is_open(n)) > 1}
        self.index: dict[str, int] = {i: self._preferred(nums) for i, nums in self.by_id_all.items()}

    def _preferred(self, nums: list[int]) -> int:
        """Дубль ID: открытый (меньший номер), затем закрытый `completed` (последний), затем последний."""
        opened = [n for n in nums if self.is_open(n)]
        if opened:
            return opened[0]
        done = [n for n in nums if self.issues[n].get("state_reason") == "completed"]
        return done[-1] if done else nums[-1]

    # ---- разбор issue
    def _issue_id(self, issue: dict, n: int) -> str | None:
        ident = self.meta[n].get("id") or self.human_meta[n].get("id")
        if ident:
            return str(ident)
        m = TITLE_ID_RE.match(issue.get("title") or "")
        return m.group(1).strip() if m else None

    def labels(self, n: int) -> list[str]:
        return list(self.issues[n].get("labels") or [])

    def is_lock(self, n: int) -> bool:
        return "lock" in self.labels(n)

    def has_task_type(self, n: int) -> bool:
        return any(t in self.labels(n) for t in TASK_TYPES)

    def has_task_marker(self, n: int) -> bool:
        return bool(self.meta[n].get("id"))

    def missing_task_marker(self, n: int) -> bool:
        """`type:task|decision` без валидного `swarm:task` с `id` — не работа."""
        return self.has_task_type(n) and not self.has_task_marker(n)

    def is_queue_issue(self, n: int) -> bool:
        labels = self.labels(n)
        return bool(self.meta[n] or self.human_meta[n] or any(l.startswith("type:") for l in labels)
                    or "needs-human" in labels)

    def is_open(self, n: int) -> bool:
        return self.issues[n].get("state") == "open"

    def needs_human(self, n: int) -> bool:
        return "needs-human" in self.labels(n)

    def statuses(self, n: int) -> list[str]:
        return [l for l in self.labels(n) if l in STATUS_LABELS]

    def depends_on(self, n: int) -> list[str]:
        deps = self.meta[n].get("depends_on") or []
        return [str(d).strip() for d in deps if str(d).strip()]

    def files(self, n: int) -> list[str]:
        return [str(f) for f in (self.meta[n].get("files") or []) if str(f).strip()]

    def target_repo(self, n: int) -> str:
        repo = self.meta[n].get("repo")
        if repo:
            return str(repo)
        for l in self.labels(n):
            if l.startswith("repo:"):
                return l[5:]
        return "development"

    def prio(self, n: int) -> int:
        vals = [int(l[5:]) for l in self.labels(n) if re.fullmatch(r"prio:\d+", l)]
        return min(vals) if vals else 2

    def milestone_labels(self, n: int) -> list[str]:
        return sorted((l for l in self.labels(n) if MILESTONE_RE.match(l)), key=milestone_key)

    def for_letter(self, n: int) -> str | None:
        for l in self.labels(n):
            if l.startswith("for:"):
                return lib.normalize_letter(l[4:], self.cfg)
        v = self.meta[n].get("for") or self.human_meta[n].get("for")
        return lib.normalize_letter(str(v), self.cfg) if v else None

    def unity_editor(self, n: int) -> bool:
        return "unity-editor" in self.labels(n) or bool(self.meta[n].get("unity_editor"))

    def letter_of(self, handle: str) -> str | None:
        return self.participants.get(handle)

    # ---- зависимости
    def done(self, ident: str) -> bool:
        """Есть issue с этим ID, закрытый как `completed`."""
        return any(self.issues[n].get("state") == "closed" and self.issues[n].get("state_reason") == "completed"
                   for n in self.by_id_all.get(ident, []))

    def unmet(self, n: int) -> list[str]:
        return [d for d in self.depends_on(n) if not self.done(d)]

    def missing(self, n: int) -> list[str]:
        return [d for d in self.depends_on(n) if d not in self.index]

    def unblocks(self, ident: str | None) -> int:
        """Сколько открытых задач ждут эту (прямые зависимости)."""
        if not ident:
            return 0
        return sum(1 for n in self.issues if self.is_open(n) and self.is_queue_issue(n)
                   and ident in self.depends_on(n))

    def active_zone_issues(self) -> list[int]:
        """Метки `claimed|in-review` ∪ живой клейм (метки могут отстать от ref)."""
        return [n for n in sorted(self.issues) if self.is_open(n)
                and (any(s in self.labels(n) for s in ("status:claimed", "status:in-review")) or n in self.claims)]

    def swarm_milestones(self) -> set[str]:
        out: set[str] = set()
        for n in self.active_zone_issues():
            if not self.is_lock(n):
                out.update(self.milestone_labels(n))
        return out

    def own_claims(self, handle: str) -> list[dict]:
        """Клеймы участника без `lock`-задач (они лимит не занимают)."""
        return [c for c in self.claims.values() if c.get("holder") == handle
                and not (c["issue"] in self.issues and self.is_lock(c["issue"]))]

    def own_prs(self, handle: str) -> list[dict]:
        return [p for p in self.prs if p.get("author") == handle]

    # ---- PR
    def pr_issue(self, pr: dict) -> int | None:
        marker = lib.parse_marker(pr.get("body"), "pr") or {}
        n = marker.get("issue")
        if isinstance(n, int) and n > 0:
            return n
        found = mg.closes_refs(pr.get("body"), str(pr.get("repo", "")), str(self.snap.get("queue_repo", "")))
        return found[0] if found else None

    def inherited_human(self, pr: dict) -> bool:
        """K4 по метке `human-gate` на issue очереди из `Closes`."""
        queue_repo = str(self.snap.get("queue_repo", ""))
        return any("human-gate" in self.labels(n) for n in linked_issues(pr.get("body"), str(pr.get("repo", "")), queue_repo)
                   if n in self.issues)

    def ev(self, pr: dict) -> dict:
        """Оценка PR по правилам `tools/merge` (с учётом метки `human-gate` на issue)."""
        return evaluate_approvals(pr, self.now, inherited_human=self.inherited_human(pr))

    def ready(self, pr: dict) -> tuple[bool, dict]:
        return merge_ready(pr, self.now, self.ev(pr))

    def pr_row(self, pr: dict) -> dict:
        marker = lib.parse_marker(pr.get("body"), "pr") or {}
        issue = self.pr_issue(pr)
        task_id = marker.get("task_id") or (self.ids.get(issue) if issue else None)
        ev = self.ev(pr)
        row = {
            "repo": pr["repo"], "pr": pr["number"], "title": pr.get("title"), "issue": issue, "task_id": task_id,
            "author": pr.get("author"), "author_model": marker.get("author_model"),
            "author_vendor": marker.get("author_vendor"), "session": marker.get("session"),
            "head": pr.get("head"), "labels": pr.get("labels", []),
            "class": ev["class"], "checks": checks_state(pr),
            "approvals": len(ev["approved"]), "approvals_needed": ev["needed"],
        }
        if ev["problems"]:
            row["class_problems"] = ev["problems"]  # например, смешанный K3: `tools/merge` откажет
        return row

    def issue_url(self, n: int) -> str:
        return f"https://github.com/{self.snap['queue_repo']}/issues/{n}"


# =========================================================================== команды

def _issue_ref(q: Queue, n: int) -> dict:
    return {"issue": n, "id": q.ids.get(n), "title": q.issues[n].get("title")}


def cmd_mine(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    handle, letter = a.handle, q.letter_of(a.handle)
    items: list[dict] = []
    own = sorted(q.own_prs(handle), key=lambda p: (p["repo"], p["number"]))
    for pr in own:
        if checks_state(pr) == "failure":
            items.append({"priority": 1, "kind": "red_checks", **q.pr_row(pr),
                          "failed": (pr.get("checks") or {}).get("failed", [])})
    for pr in own:
        ret = pr_return(pr)
        if ret:
            items.append({"priority": 2, "kind": "returned", **q.pr_row(pr), "returned": ret})
    for c in sorted(q.own_claims(handle), key=lambda c: c["issue"]):
        cp = c.get("checkpoint") or {}
        items.append({"priority": 3, "kind": "claim", "issue": c["issue"], "task_id": c.get("task_id"),
                      "state": c.get("state"), "age_hours": c.get("age_hours"), "branch": c.get("branch"),
                      "session": c.get("session"), "checkpoint_url": cp.get("url"),
                      "checkpoint": cp.get("marker")})
    for pr in own:
        if q.ready(pr)[0]:
            items.append({"priority": 4, "kind": "ready_to_merge", **q.pr_row(pr)})
    for n in sorted(q.issues):
        if q.is_open(n) and q.needs_human(n) and q.for_letter(n) in (None, letter):
            items.append({"priority": 5, "kind": "needs_human", **_issue_ref(q, n), "for": q.for_letter(n)})
    items.sort(key=lambda i: i["priority"])
    counts: dict[str, int] = {}
    for i in items:
        counts[i["kind"]] = counts.get(i["kind"], 0) + 1
    return EXIT_OK, {"ok": True, "handle": handle, "letter": letter, "now": q.snap["now"],
                     "items": items, "counts": counts}


def cmd_review_queue(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    handle = a.handle
    rows = []
    for pr in q.prs:
        if pr.get("draft") or pr.get("author") == handle or handle in pr.get("commit_authors", []):
            continue
        if pr_return(pr):
            continue  # ждёт автора: возврат стоит на текущей голове
        if any(r["user"] == handle and r["marker"] for r in review_markers(pr)):
            continue
        if q.ev(pr)["ok"]:
            continue
        row = q.pr_row(pr)
        back = stale_returns(pr)
        blocked = q.unblocks(row["task_id"]) if row["task_id"] else 0
        rows.append((pr, row, blocked, back))
    rows.sort(key=lambda t: (0 if handle in t[3] else 1, 0 if "fix-main" in t[0].get("labels", []) else 1,
                             -t[2], t[0].get("created_at") or "", t[0]["repo"], t[0]["number"]))
    out = []
    for pr, row, blocked, back in rows:
        row["blocks"] = blocked
        row["fix_main"] = "fix-main" in pr.get("labels", [])
        row["re_review"] = bool(back)
        row["re_review_by"] = back
        out.append(row)
    return EXIT_OK, {"ok": True, "handle": handle, "count": len(out), "prs": out}


def cmd_merge_queue(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    """`prs` — кандидаты на слияние сейчас; `waiting` — готовы по ревью, но ждут человека (`needs_accepted`).

    Очередь не знает комментариев и локального git: окончательно решает `tools/merge --dry-run`."""
    rows, waiting = [], []
    for pr in q.prs:
        marker = lib.parse_marker(mg.unquoted(pr.get("body")), "pr") or {}
        ev = q.ev(pr)
        ok, _ = merge_ready(pr, q.now, ev)
        gated = not ok and ev["needs_accepted"] and merge_ready(pr, q.now, {**ev, "needs_accepted": False})[0]
        if not (ok or gated):
            continue
        if marker.get("session") and marker.get("session") == a.session:
            continue
        row = q.pr_row(pr)
        row["approved_by"] = ev["approved"]
        if gated:
            row["reasons"] = [_reason("needs_accepted", ev["accepted"])]
            waiting.append(row)
        else:
            rows.append(row)
    key = lambda r: (0 if "fix-main" in r["labels"] else 1, r["repo"], r["pr"])  # noqa: E731
    rows.sort(key=key)
    waiting.sort(key=key)
    note = "кандидаты; решает tools/merge --dry-run"
    if any(not isinstance(pr.get("human_gate_ever"), bool) for pr in q.prs):
        note += "; для PR без истории human-gate пересоберите снимок"
    if any(not isinstance(pr.get("commit_authors_unlinked"), bool) for pr in q.prs):
        note += "; для K3 без данных об авторах коммитов пересоберите снимок"
    return EXIT_OK, {"ok": True, "handle": a.handle, "session": a.session, "count": len(rows),
                     "prs": rows, "waiting": waiting, "note": note}


def _reason(code: str, detail: Any = None) -> dict:
    return {"code": code, "detail": detail} if detail is not None else {"code": code}


def next_reasons(q: Queue, n: int, a: argparse.Namespace, letter: str | None,
                 own_claims: int, own_prs: int, swarm_ms: set[str], economy: bool) -> list[dict]:
    labels = q.labels(n)
    reasons: list[dict] = []
    if not q.is_open(n):
        return [_reason("not_open")]
    if q.missing_task_marker(n):
        reasons.append(_reason("no_task_marker"))
    if "status:ready" not in labels:
        reasons.append(_reason("not_ready", q.statuses(n)))
    if not any(t in labels for t in TASK_TYPES):
        reasons.append(_reason("wrong_type"))
    if q.needs_human(n):
        reasons.append(_reason("needs_human"))
    if n in q.claims:
        reasons.append(_reason("claimed", q.claims[n].get("holder")))
    unmet = q.unmet(n)
    if unmet:
        reasons.append(_reason("deps_unmet", unmet))
    target = q.for_letter(n)
    if target and target != letter:
        reasons.append(_reason("for_other", target))
    if q.unity_editor(n) and a.unity_slots_free <= 0:
        reasons.append(_reason("no_unity_slot"))
    zone = q.files(n)
    if zone:
        for m in q.active_zone_issues():
            if m != n and q.target_repo(m) == q.target_repo(n) and zones_overlap(zone, q.files(m)):
                reasons.append(_reason("file_zone_conflict", m))
                break
    if q.reached("tasks_per_contributor", 3, own_claims):
        reasons.append(_reason("claim_limit"))
    if q.reached("open_prs_per_contributor", 5, own_prs):
        reasons.append(_reason("pr_limit"))
    ms = q.milestone_labels(n)
    if ms and not set(ms) <= swarm_ms and (q.limit("milestones_global", 3) is not None
                                              and len(swarm_ms | set(ms)) > q.limit("milestones_global", 3)):
        reasons.append(_reason("milestone_limit", sorted(swarm_ms)))
    if economy and q.prio(n) != 1:
        reasons.append(_reason("quota_prio_only"))
    return reasons


def shift_ties(candidates: list[dict], letter: str | None, all_letters: list[str]) -> list[dict]:
    """Среди равных (prio, unblocks, майлстоун) сдвиг по букве участника: L с 0-го, C с 1-го, S со 2-го."""
    offset = LETTER_SHIFT.get(letter or "", all_letters.index(letter) if letter in all_letters else 0)
    out: list[dict] = []
    i = 0
    while i < len(candidates):
        key = (candidates[i]["prio"], candidates[i]["unblocks"], candidates[i]["milestone"])
        j = i
        while j < len(candidates) and (candidates[j]["prio"], candidates[j]["unblocks"],
                                       candidates[j]["milestone"]) == key:
            j += 1
        group = candidates[i:j]
        k = offset % len(group)
        out.extend(group[k:] + group[:k])
        i = j
    return out


def candidate_key(c: dict) -> tuple:
    """Порядок кандидатов `next`: приоритет, сколько задач разблокирует, майлстоун, номер."""
    return (c["prio"], -c["unblocks"], milestone_key(c["milestone"]), c["issue"])


def cmd_next(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    handle, letter = a.handle, q.letter_of(a.handle)
    base = {"ok": True, "handle": handle, "letter": letter, "now": q.snap["now"]}
    # `null`, отсутствующие ключи и меньшие значения дают пороги из правил роя.
    session_stop = max(20, q.limit("quota_stop_percent", 20) or 0)
    weekly_stop = max(5, q.limit("quota_stop_weekly_percent", 5) or 0)
    weekly_finish_only = max(20, q.limit("quota_finish_only_weekly_percent", 20) or 0)
    decision = a.limit_decision
    lowest = min((pct for pct in (a.left_pct, a.weekly_left_pct) if pct is not None), default=None)
    reason = None
    if (decision == "stop" or (a.left_pct is not None and a.left_pct <= session_stop)
            or (a.weekly_left_pct is not None and a.weekly_left_pct <= weekly_stop)):
        reason = "quota_stop"
    elif a.weekly_left_pct is not None and a.weekly_left_pct < weekly_finish_only:
        reason = "quota_finish_only"
    if reason:
        return EXIT_OK, {**base, "reason": reason, "candidates": [], "refused": [],
                         "takeover_candidates": [], "revision_candidates": []}
    limit_unknown = decision == "unknown" or lowest is None
    economy = not limit_unknown and lowest <= 50
    own_claims = len(q.own_claims(handle))
    own_prs = len(q.own_prs(handle))
    swarm_ms = q.swarm_milestones()
    candidates, refused = [], []
    for n in sorted(q.issues):
        if not q.is_open(n) or not q.is_queue_issue(n) or q.is_lock(n) or (
                not q.meta[n] and not q.human_meta[n] and not q.has_task_type(n)):
            continue
        reasons = next_reasons(q, n, a, letter, own_claims, own_prs, swarm_ms, economy)
        ident = q.ids.get(n)
        if reasons:
            refused.append({**_issue_ref(q, n), "reasons": reasons})
            continue
        meta = q.meta[n]
        ms = q.milestone_labels(n)
        candidates.append({**_issue_ref(q, n), "repo": q.target_repo(n), "prio": q.prio(n),
                           "unblocks": q.unblocks(ident), "milestone": ms[0] if ms else None,
                           "files": q.files(n), "unity_editor": q.unity_editor(n),
                           "role": meta.get("role"), "size": meta.get("size"), "url": q.issue_url(n)})
    candidates.sort(key=candidate_key)
    candidates = shift_ties(candidates, letter, sorted(set(q.participants.values())))
    ordinary_empty = not candidates
    max_effective = a.max
    if limit_unknown:
        max_effective = MAX_TASKS_NO_LIMIT if a.max is None else min(a.max, MAX_TASKS_NO_LIMIT)
    if max_effective is not None:
        candidates = candidates[:max_effective]
    takeovers = []
    suppressed = None
    if q.reached("tasks_per_contributor", 3, own_claims):
        suppressed = "claim_limit"
    else:
        for n, claim in sorted(q.claims.items()):
            if claim.get("holder") == handle or n not in q.issues or not q.is_open(n) or q.is_lock(n):
                continue
            filt = [r for r in next_reasons(q, n, a, letter, 0, 0, swarm_ms, economy)
                    if r["code"] in ("for_other", "no_unity_slot", "needs_human", "wrong_type", "deps_unmet")]
            if filt:
                continue
            ident = q.ids.get(n)
            blocks = q.unblocks(ident)
            state = claim.get("state")
            why = None
            if state == "expired":
                why, flag = "expired", None
            elif state == "stale" and blocks > 0:
                why, flag = "blocking", "blocking"
            elif state == "stale" and ordinary_empty:
                why, flag = "no-ready", "no-ready"
            if why is None:
                continue
            cp = claim.get("checkpoint") or {}
            takeovers.append({**_issue_ref(q, n), "holder": claim.get("holder"), "state": state,
                              "age_hours": claim.get("age_hours"), "branch": claim.get("branch"),
                              "unblocks": blocks, "why": why, "reason_flag": flag,
                              "checkpoint_url": cp.get("url")})
        takeovers.sort(key=lambda t: (0 if t["state"] == "expired" else 1, -t["unblocks"], t["issue"]))
    hours = q.cfg.get("claim", {}).get("revision_takeover_hours", 24)
    revisions = []
    for pr in q.prs:
        ret = pr_return(pr)
        if not ret or pr.get("author") == handle or not ret.get("since"):
            continue
        age = (q.now - lib.parse_iso(ret["since"])).total_seconds() / 3600.0
        if age >= hours:
            revisions.append({**q.pr_row(pr), "returned": ret, "age_hours": round(age, 2)})
    result = {**base, "candidates": candidates, "refused": refused, "takeover_candidates": takeovers,
              "revision_candidates": revisions}
    if suppressed:
        result["takeover_suppressed"] = suppressed
    if limit_unknown:
        result["hint"] = "limit_unknown_max_2_tasks"
        result["max_effective"] = max_effective
    return EXIT_OK, result


# --------------------------------------------------------------------------- доска (issue [SW-BOARD])

def _cell(value: Any, limit: int = 70) -> str:
    """Текст из issue/PR — данные: без переводов строк, `|`, `<`, упоминаний; обрезается."""
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    text = text.replace("|", "/").replace("<", "‹").replace(">", "›").replace("@", "@\u200b").replace("`", "'")
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _age(hours: Any) -> str:
    if not isinstance(hours, (int, float)):
        return "—"
    if hours < 1:
        return "<1 ч"
    return f"{hours:.0f} ч" if hours < 48 else f"{hours / 24:.0f} дн"


def _repo_short(repo: str) -> str:
    return repo.rsplit("/", 1)[-1]


def pr_blocker(q: Queue, pr: dict) -> str:
    """Что мешает слиянию, коротко; решения — функции очереди (`merge_ready`, `pr_return`)."""
    if pr.get("draft"):
        return "черновик"
    ret = pr_return(pr)
    if ret:
        return f"возврат на доработку (`{_cell(ret['by'])}`)"
    state = checks_state(pr)
    if state == "failure":
        return "красные проверки"
    if state == "pending":
        return "проверки идут"
    ok, ev = q.ready(pr)
    if ok:
        return "готов к слиянию"
    if not isinstance(pr.get("human_gate_ever"), bool):
        return "нет истории human-gate, пересоберите снимок"
    if ev["commit_authors_problem"]:
        return ev["commit_authors_problem"]
    if ev["needs_accepted"] and not ev["reasons"]:
        return "ждёт метку accepted от человека"
    if ev["reasons"]:
        return _cell(ev["reasons"][0], 80)
    return f"одобрений {len(ev['approved'])}/{ev['needed']}"


def board_ready(q: Queue) -> list[dict]:
    """Готовые к захвату в порядке `next` (без привязки к участнику и без сдвига по букве)."""
    out = []
    for n in ready_issues(q):
        if q.unmet(n):
            continue
        ms = q.milestone_labels(n)
        out.append({"issue": n, "id": q.ids.get(n), "prio": q.prio(n), "unblocks": q.unblocks(q.ids.get(n)),
                    "milestone": ms[0] if ms else None, "for": q.for_letter(n),
                    "track": next((l[6:] for l in q.labels(n) if l.startswith("track:")), None),
                    "title": q.issues[n].get("title")})
    out.sort(key=candidate_key)
    return out


def render_board_block(q: Queue, handle: str | None = None) -> str:
    """Markdown доски: всё, что лежит между маркерами в теле issue."""
    now = lib.parse_iso(q.snap["now"]).strftime("%Y-%m-%d %H:%M UTC")
    _, depth = cmd_depth(q, argparse.Namespace())
    who = f"`{_cell(handle, 40)}`" if handle else "неизвестен"
    lines = [f"{BOARD_STAMP} {now}; кем: {who}_",
             "Производное представление для людей: источник истины — метки issues и ветки-замки `claim/*`.",
             "",
             f"**ready {depth['ready']} · claimed {depth['claimed']} · in-review {depth['in_review']} · "
             f"blocked {depth['blocked']} · needs-human {depth['needs_human']}**",
             "", "### В работе"]
    claims = sorted(q.claims.values(), key=lambda c: c["issue"])
    if claims:
        lines += ["| Issue | ID | Держатель | Возраст клейма | Состояние |", "|---|---|---|---|---|"]
        for c in claims:
            n = c["issue"]
            lines.append(f"| #{n} | {_cell(c.get('task_id') or q.ids.get(n) or '—', 30)} | "
                         f"`{_cell(c.get('holder'), 40)}` | {_age(c.get('age_hours'))} | {_cell(c.get('state'), 20)} |")
    else:
        lines.append("Нет клеймов.")
    lines += ["", "### На ревью"]
    if q.prs:
        lines += ["| Issue | PR | Автор | Что мешает слиянию |", "|---|---|---|---|"]
        for pr in sorted(q.prs, key=lambda p: (p["repo"], p["number"])):
            issue = q.pr_issue(pr)
            link = f"[{_repo_short(pr['repo'])}#{pr['number']}](https://github.com/{pr['repo']}/pull/{pr['number']})"
            lines.append(f"| {'#' + str(issue) if issue else '—'} | {link} | `{_cell(pr.get('author'), 40)}` | "
                         f"{pr_blocker(q, pr)} |")
    else:
        lines.append("Нет открытых PR.")
    ready = board_ready(q)
    lines += ["", f"### Готово к захвату (первые {BOARD_READY_LIMIT} из {len(ready)})"]
    if ready:
        lines += ["| Issue | ID | for | prio | track | Название |", "|---|---|---|---|---|---|"]
        for r in ready[:BOARD_READY_LIMIT]:
            lines.append(f"| #{r['issue']} | {_cell(r['id'] or '—', 30)} | {_cell(r['for'] or 'любой', 10)} | "
                         f"prio:{r['prio']} | {_cell(r['track'] or '—', 10)} | {_cell(r['title'])} |")
    else:
        lines.append("Очередь готовых пуста.")
    _, humans = cmd_humans(q, argparse.Namespace(letter=None))
    lines += ["", "### Ждёт человека"]
    groups = humans["groups"]
    order = [l for l in ("O", "S", "C") if l in groups] + sorted(k for k in groups if k not in ("O", "S", "C"))
    if order:
        for letter in order:
            lines.append(f"- **{'любой' if letter == 'any' else letter}:**")
            for item in groups[letter]:
                days = item.get("age_days")  # целые дни: иначе блок меняется при каждом запуске
                age = "" if days is None else f", {int(days)} дн" if days >= 1 else ", сегодня"
                lines.append(f"  - #{item['issue']} {_cell(item.get('title'))}{age}")
    else:
        lines.append("Никто не ждёт.")
    lines += ["", f"Заблокировано задач: {depth['blocked']}."]
    return "\n".join(lines)


def board_body(block: str) -> str:
    return (f"{BOARD_MARKER}\nАвтоматическая доска роя (`python3 tools/swarm_queue.py board --apply`). "
            f"Не редактируй вручную: содержимое между маркерами заменяется.\n\n"
            f"{BOARD_START}\n{block}\n{BOARD_END}\n")


def replace_board_block(body: str, block: str) -> str:
    """Подставить блок между маркерами; нет маркеров — добавить в конец."""
    start, end = body.find(BOARD_START), body.find(BOARD_END)
    if start != -1 and end > start:
        return f"{body[:start + len(BOARD_START)]}\n{block}\n{body[end:]}"
    return f"{body.rstrip()}\n\n{BOARD_START}\n{block}\n{BOARD_END}\n"


def _block_of(body: str) -> str | None:
    start, end = body.find(BOARD_START), body.find(BOARD_END)
    if start == -1 or end <= start:
        return None
    return body[start + len(BOARD_START):end].strip("\n")


def _without_stamp(block: str | None) -> str | None:
    if block is None:
        return None
    return "\n".join(l for l in block.splitlines() if not l.startswith(BOARD_STAMP)).strip()


def find_board_issue(gh: Any, repo: str) -> dict | None:
    status, data, _ = gh.api("GET", f"repos/{repo}/issues", {"state": "open"}, True)
    if status != 200:
        raise QueueError(f"GET repos/{repo}/issues: HTTP {status}")
    boards = [i for i in data if "pull_request" not in i and str(i.get("title", "")).startswith(BOARD_TITLE_PREFIX)]
    return min(boards, key=lambda i: i["number"]) if boards else None


def apply_board(gh: Any, repo: str, block: str) -> dict:
    """Создать или обновить issue-доску. Пишет только при изменении блока (без строки времени)."""
    issue = find_board_issue(gh, repo)
    if issue is None:
        out = gh.cli("issue", "create", "--repo", repo, "--title", BOARD_TITLE, "--label", "track:meta",
                     "--body", board_body(block))
        m = re.search(r"/issues/(\d+)", out or "")
        result: dict = {"action": "created", "issue": int(m.group(1)) if m else None}
        if m:
            try:
                gh.cli("issue", "pin", m.group(1), "--repo", repo)
                result["pinned"] = True
            except GitHubError as exc:
                result["pinned"] = False
                result["warning"] = f"issue не закреплена: {exc}"
        return result
    body = issue.get("body") or ""
    result = {"issue": issue["number"]}
    if not is_board_issue({"body": body}):
        result["warning"] = f"первая строка тела #{issue['number']} не {BOARD_MARKER}: очередь будет считать её задачей"
    if _without_stamp(_block_of(body)) == _without_stamp(block):
        return {**result, "action": "unchanged"}
    gh.cli("issue", "edit", str(issue["number"]), "--repo", repo, "--body-file", "-",
           input_text=replace_board_block(body, block))
    return {**result, "action": "updated"}


def _login_of(gh: Any) -> str | None:
    try:
        status, data, _ = gh.api("GET", "user")
    except GitHubError:
        return None
    return data.get("login") if status == 200 and isinstance(data, dict) else None


def cmd_board(q: Queue, a: argparse.Namespace, gh: Any = None) -> tuple[int, dict]:
    """Без `--apply` — Markdown доски (ничего не пишет). С `--apply` — обновляет issue `[SW-BOARD]`."""
    handle = a.handle or os.environ.get("PIG_HANDLE") or (_login_of(gh) if gh is not None else None)
    block = render_board_block(q, handle)
    result: dict = {"ok": True, "markdown": block}
    if a.apply:
        if gh is None:
            raise QueueError("--apply требует доступ к GitHub")
        result["apply"] = apply_board(gh, a.repo or q.snap["queue_repo"], block)
    return EXIT_OK, result


def plan_unblock(q: Queue) -> tuple[list[dict], list[dict]]:
    plan, missing = [], []
    for n in sorted(q.issues):
        if not q.is_open(n) or not q.is_queue_issue(n) or q.is_lock(n) or q.missing_task_marker(n):
            continue
        labels = q.labels(n)
        if "type:playtest-feedback" in labels or "type:human" in labels:
            continue
        gone = q.missing(n)
        if gone:
            missing.append({**_issue_ref(q, n), "missing": gone})
        if q.needs_human(n) or "status:claimed" in labels or "status:in-review" in labels or n in q.claims:
            continue
        unmet = q.unmet(n)
        if not unmet and "status:blocked" in labels:
            plan.append({**_issue_ref(q, n), "from": "status:blocked", "to": "status:ready", "unmet": []})
        elif unmet and "status:ready" in labels:
            plan.append({**_issue_ref(q, n), "from": "status:ready", "to": "status:blocked", "unmet": unmet})
    return plan, missing


STATUS_EXCLUSIVE = ("status:claimed", "status:in-review")


def _fresh_labels(gh: Any, repo: str, n: int) -> list[str]:
    status, data, _ = gh.api("GET", f"repos/{repo}/issues/{n}")
    if status != 200 or not isinstance(data, dict):
        raise QueueError(f"GET issues/{n}: HTTP {status}")
    return _names(data.get("labels"))


class session_log:
    """Временно выставить `PIG_SESSION_LOG` на время записи событий (флаг `--session-log`)."""

    def __init__(self, path: str | None) -> None:
        self.path, self.old = path, None

    def __enter__(self) -> None:
        if self.path:
            self.old = os.environ.get(lib.SESSION_LOG_ENV)
            os.environ[lib.SESSION_LOG_ENV] = self.path

    def __exit__(self, *exc: Any) -> None:
        if self.path:
            if self.old is None:
                os.environ.pop(lib.SESSION_LOG_ENV, None)
            else:
                os.environ[lib.SESSION_LOG_ENV] = self.old


def cmd_unblock(q: Queue, a: argparse.Namespace, gh: Any = None) -> tuple[int, dict]:
    plan, missing = plan_unblock(q)
    result = {"ok": True, "dry_run": not a.apply, "plan": plan, "missing_dependencies": missing, "applied": []}
    if a.apply:
        if gh is None:
            raise QueueError("--apply требует доступ к GitHub (без --snapshot)")
        repo = q.snap["queue_repo"]
        errors, skipped = [], []
        with session_log(getattr(a, "session_log", None)):
            for item in plan:
                try:
                    fresh = _fresh_labels(gh, repo, item["issue"])
                    if item["from"] not in fresh or any(x in fresh for x in STATUS_EXCLUSIVE) or "lock" in fresh:
                        skipped.append({"issue": item["issue"], "reason": "labels_changed", "labels": fresh})
                        continue
                    gh.cli("issue", "edit", str(item["issue"]), "--repo", repo,
                           "--remove-label", item["from"], "--add-label", item["to"])
                except (GitHubError, QueueError) as exc:
                    errors.append({"issue": item["issue"], "error": str(exc)})
                    continue
                result["applied"].append(item["issue"])
                lib.emit_event(lib.make_event("unblock", repo, item["issue"], item["id"], a.handle or "swarm_queue",
                                              platform.node() or None, {"from": item["from"], "to": item["to"]}))
        if skipped:
            result["skipped"] = skipped
        if errors:
            result["ok"] = False
            result["errors"] = errors
            return EXIT_ERROR, result
    return EXIT_OK, result


def ready_issues(q: Queue) -> list[int]:
    """Готовые к захвату агентом: открыта, `status:ready`, тип задачи, без `needs-human` и клейма."""
    return [n for n in sorted(q.issues)
            if q.is_open(n) and "status:ready" in q.labels(n) and q.has_task_type(n) and q.has_task_marker(n)
            and not q.is_lock(n) and not q.needs_human(n) and n not in q.claims]


def cmd_depth(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    ready = ready_issues(q)
    letters = sorted(set(q.participants.values()))
    by_letter = {l: sum(1 for n in ready if q.for_letter(n) in (None, l)) for l in letters}
    by_ms: dict[str, int] = {}
    for n in ready:
        ms = q.milestone_labels(n)
        key = ms[0] if ms else "none"
        by_ms[key] = by_ms.get(key, 0) + 1
    by_ms = dict(sorted(by_ms.items(), key=lambda kv: milestone_key(kv[0])))
    opened = [n for n in q.issues if q.is_open(n) and q.is_queue_issue(n) and not q.is_lock(n)]

    def count(label: str) -> int:
        return sum(1 for n in opened if label in q.labels(n) and not q.needs_human(n))

    minimum = q.limit("queue_min_ready", 6) or 0
    return EXIT_OK, {
        "ok": True, "ready": len(ready), "by_letter": by_letter,
        "unaddressed": sum(1 for n in ready if q.for_letter(n) is None), "by_milestone": by_ms,
        "queue_min_ready": minimum, "needs_slicing": len(ready) < minimum,
        "blocked": count("status:blocked"), "claimed": count("status:claimed"),
        "in_review": count("status:in-review"),
        "needs_human": sum(1 for n in opened if q.needs_human(n)),
    }


def cmd_humans(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    groups: dict[str, list[dict]] = {}
    a_letter = lib.normalize_letter(a.letter, q.cfg)
    for n in sorted(q.issues):
        if not q.is_open(n) or not q.needs_human(n):
            continue
        target = q.for_letter(n) or "any"
        if a.letter and target not in (a_letter, "any"):
            continue
        ident = q.ids.get(n)
        blocks = list(q.human_meta[n].get("blocks") or [])
        for m in sorted(q.issues):
            if q.is_open(m) and ident and ident in q.depends_on(m) and q.ids.get(m) and q.ids[m] not in blocks:
                blocks.append(q.ids[m])
        created = q.issues[n].get("created_at")
        age = round((q.now - lib.parse_iso(created)).total_seconds() / 86400.0, 1) if created else None
        groups.setdefault(target, []).append({
            **_issue_ref(q, n), "blocks": blocks, "age_days": age, "kind": q.human_meta[n].get("kind"),
            "url": q.issue_url(n)})
    return EXIT_OK, {"ok": True, "letter": a_letter, "total": sum(len(v) for v in groups.values()),
                     "groups": groups}


def build_index(snapshot: dict, cfg: dict | None = None) -> dict:
    """`ID → {issue, state, state_reason, status, title}`; при дубле: открытый, затем `completed`, затем последний."""
    q = Queue(snapshot, cfg or {})
    table = {}
    for ident, n in q.index.items():
        issue = q.issues[n]
        table[ident] = {"issue": n, "state": issue.get("state"), "state_reason": issue.get("state_reason"),
                        "status": (q.statuses(n) or [None])[0], "title": issue.get("title"),
                        "done": q.done(ident)}
    return table


def cmd_index(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    return EXIT_OK, {"ok": True, "index": build_index(q.snap, q.cfg),
                     "duplicates": {k: v for k, v in q.duplicates.items()}}


def find_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    cycles: list[list[str]] = []
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in graph.get(node, []):
            if nxt not in graph:
                continue
            if state.get(nxt, 0) == 0:
                visit(nxt)
            elif state[nxt] == 1:
                cycles.append(stack[stack.index(nxt):] + [nxt])
        stack.pop()
        state[node] = 2

    for node in sorted(graph):
        if state.get(node, 0) == 0:
            visit(node)
    return cycles


def open_pr_issue_numbers(q: Queue) -> set[int]:
    """Связанные issue из снимка с подтверждённым числом открытых PR в каждом репозитории."""
    error = "неполный снимок открытых PR, пересоберите снимок командой snapshot"
    prs = q.snap.get("prs")
    expected = q.snap.get("open_pr_counts")
    numbers_by_repo: dict[str, set[int]] = {repo: set() for repo in q.cfg["repos"].values()}
    if not isinstance(prs, list) or not isinstance(expected, dict) or expected.keys() != numbers_by_repo.keys():
        raise QueueError(error)
    if any(type(count) is not int for count in expected.values()):
        raise QueueError(error)
    for pr in prs:
        if not isinstance(pr, dict):
            raise QueueError(error)
        repo, number = pr.get("repo"), pr.get("number")
        if not isinstance(repo, str) or repo not in numbers_by_repo or type(number) is not int:
            raise QueueError(error)
        if number in numbers_by_repo[repo] or not isinstance(pr.get("body"), str):
            raise QueueError(error)
        numbers_by_repo[repo].add(number)
    if expected != {repo: len(numbers) for repo, numbers in numbers_by_repo.items()}:
        raise QueueError(error)
    queue_repo = q.snap.get("queue_repo") or q.cfg["queue_repo"]
    return {n for pr in prs for n in linked_issues(pr["body"], pr["repo"], queue_repo, include_refs=True)}


def cmd_check(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    problems: list[dict] = []
    open_pr_issues: set[int] | None = None
    for ident, nums in sorted(q.open_duplicates.items()):
        problems.append({"type": "duplicate_id", "id": ident, "issues": nums})
    graph = {ident: q.depends_on(n) for ident, n in q.index.items()}
    for cyc in find_cycles(graph):
        problems.append({"type": "dependency_cycle", "cycle": cyc})
    for n in sorted(q.issues):
        if not q.is_open(n) or not q.is_queue_issue(n):
            continue
        ref = _issue_ref(q, n)
        if q.missing_task_marker(n):
            problems.append({"type": "missing_task_marker", **ref})
        for f in q.files(n):
            if is_absolute_path(f):
                problems.append({"type": "absolute_file_path", **ref, "path": f})
        for d in q.missing(n):
            problems.append({"type": "missing_dependency", **ref, "dependency": d})
        statuses = q.statuses(n)
        if len(statuses) > 1:
            problems.append({"type": "multiple_status", **ref, "statuses": statuses})
        elif not statuses and not q.needs_human(n) and not q.is_lock(n):
            problems.append({"type": "no_status", **ref})
        if "status:claimed" in statuses and n not in q.claims:
            problems.append({"type": "claimed_without_claim", **ref})
        if "status:in-review" in statuses:
            if open_pr_issues is None:
                open_pr_issues = open_pr_issue_numbers(q)
            if n not in open_pr_issues:
                problems.append({"type": "in_review_without_pr", **ref})
        if q.unity_editor(n) and not q.files(n):
            problems.append({"type": "unity_without_files", **ref})
    for n, claim in sorted(q.claims.items()):
        if n not in q.issues:
            problems.append({"type": "claim_without_issue", "issue": n})
        elif not q.is_open(n):
            problems.append({"type": "claim_on_closed_issue", **_issue_ref(q, n)})
        elif "status:claimed" not in q.labels(n):
            problems.append({"type": "claim_without_label", **_issue_ref(q, n), "holder": claim.get("holder")})
    return (EXIT_OK if not problems else EXIT_PROBLEMS), {
        "ok": not problems, "problems": problems, "count": len(problems)}


# =========================================================================== CLI

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--snapshot", help="читать снимок из файла вместо сети")
    common.add_argument("--config", help="путь к swarm_config.json")
    parser = argparse.ArgumentParser(prog="swarm_queue", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("snapshot", parents=[common], help="собрать и сохранить снимок")
    p.add_argument("--out", help="файл для снимка (иначе в stdout)")
    p = sub.add_parser("mine", parents=[common], help="что доводить своему агенту")
    p.add_argument("--handle", required=True)
    p = sub.add_parser("review-queue", parents=[common], help="чужие PR на ревью")
    p.add_argument("--handle", required=True)
    p = sub.add_parser("merge-queue", parents=[common], help="кандидаты на слияние")
    p.add_argument("--handle", required=True)
    p.add_argument("--session", required=True)
    p = sub.add_parser("next", parents=[common], help="какую задачу взять следующей")
    p.add_argument("--handle", required=True)
    p.add_argument("--unity-slots-free", type=int, default=0)
    p.add_argument("--left-pct", type=float,
                   help="минимум пятичасовых окон и окон неизвестного типа; в старом режиме — общий минимум")
    p.add_argument("--weekly-left-pct", type=float, help="минимум применимых недельных окон")
    p.add_argument("--limit-decision", choices=("stop", "continue", "unknown"),
                   help="решение t3_limits.py; остатки окон проверяются по порогам конфига")
    p.add_argument("--max", type=int, default=None)
    p = sub.add_parser("unblock", parents=[common], help="blocked ↔ ready по зависимостям")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    p.add_argument("--handle", default=None)
    p.add_argument("--session-log", default=None, help="лог сессии для событий (приоритет над PIG_SESSION_LOG)")
    sub.add_parser("depth", parents=[common], help="глубина очереди")
    p = sub.add_parser("humans", parents=[common], help="задачи needs-human")
    p.add_argument("--letter")
    sub.add_parser("index", parents=[common], help="таблица ID → issue")
    sub.add_parser("check", parents=[common], help="целостность очереди")
    p = sub.add_parser("board", parents=[common], help="Markdown доски; --apply обновляет issue [SW-BOARD]")
    p.add_argument("--apply", action="store_true", help="записать в закреплённую issue (иначе только stdout)")
    p.add_argument("--repo", help="OWNER/NAME репозитория доски (по умолчанию репозиторий очереди)")
    p.add_argument("--handle", default=None, help="кто сгенерировал (иначе PIG_HANDLE или логин gh)")
    return parser


def load_snapshot_file(path: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise QueueError(f"снимок не прочитан: {exc}") from exc
    if not isinstance(data, dict) or "issues" not in data or "now" not in data:
        raise QueueError("файл не похож на снимок (нет issues/now)")
    return data


def run(argv: list[str], gh: Any = None, snapshot: dict | None = None,
        cfg: dict | None = None) -> tuple[int, dict]:
    """Выполнить команду; `gh`, `snapshot`, `cfg` — подмена для тестов."""
    args = build_parser().parse_args(argv)
    try:
        cfg = cfg or lib.load_config(args.config)
        if snapshot is None and args.snapshot:
            snapshot = load_snapshot_file(args.snapshot)
        if args.command == "snapshot":
            snap = snapshot if snapshot is not None else collect_snapshot(gh or GitHub(cfg["queue_repo"]), cfg)
            if args.out:
                Path(args.out).write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                return EXIT_OK, {"ok": True, "out": args.out, "issues": len(snap["issues"]),
                                 "prs": len(snap["prs"]), "claims": len(snap["claims"])}
            return EXIT_OK, snap
        live = None
        if snapshot is None:
            live = gh or GitHub(cfg["queue_repo"])
            snapshot = collect_snapshot(live, cfg)
        else:
            live = gh
        q = Queue(snapshot, cfg)
        if args.command == "unblock":
            return cmd_unblock(q, args, None if args.snapshot else live)
        if args.command == "board":
            if live is None and args.apply:
                live = GitHub(cfg["queue_repo"])
            return cmd_board(q, args, live)
        return COMMANDS[args.command](q, args)
    except (QueueError, GitHubError, KeyError) as exc:
        return EXIT_ERROR, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


COMMANDS = {
    "mine": cmd_mine, "review-queue": cmd_review_queue, "merge-queue": cmd_merge_queue,
    "next": cmd_next, "depth": cmd_depth, "humans": cmd_humans, "index": cmd_index, "check": cmd_check,
}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    code, result = run(argv)
    if argv[:1] == ["board"] and result.get("ok"):
        if "apply" in result:  # --apply: итог записи в JSON, Markdown не повторяем
            warning = result["apply"].get("warning")
            if warning:
                print(f"swarm_queue: предупреждение: {warning}", file=sys.stderr)
            print(json.dumps({"ok": True, "apply": result["apply"]}, ensure_ascii=False, indent=2))
        else:
            print(result["markdown"])
        return code
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
