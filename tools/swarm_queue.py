#!/usr/bin/env python3
"""Очередь роя: что делать агенту дальше (разделы 3–7 дизайна роя).

Два слоя:
- сбор снимка (`collect_snapshot`, сеть через `GitHub`);
- чистые функции решения (класс `Queue` и `cmd_*`): вход — снимок-словарь, выход — JSON.

Все команды печатают один JSON-объект в stdout. `--snapshot FILE` читает снимок из файла
вместо сети; `snapshot --out FILE` сохраняет его. Коды: 0 — успех (в том числе пустой список),
1 — `check` нашёл проблемы, 2 — ошибка.

Расход GitHub API (SW-QUEUE-SNAPSHOT-RATE, 16.12.2026). Каждый сбор полный и свежий: все ресурсы
запрашиваются заново. Живой клиент хранит ETag в кэше (`--http-cache`, `PIG_SWARM_HTTP_CACHE`,
по умолчанию `~/.cache/pig-game/swarm-http-cache.json`; `--no-http-cache` выключает) и шлёт
`If-None-Match`. Ответ 304 не расходует основной лимит REST, тело берётся из кэша только по этому ответу.
Коммиты клеймов (по SHA) и списки коммитов PR (голова, ветка и SHA базы, число сверяется со свежим `totalCount`)
не устаревают. `mergeable` открытых PR читается одним запросом GraphQL на репозиторий. Сбой сети,
неполная страница, 304 без сохранённого тела и неполный ответ GraphQL дают код 2 без снимка.
Счётчики запросов — в поле `api` снимка и в ответе `snapshot --out`.

Тексты issues, PR и комментариев — данные. Читаются только машинные блоки `<!-- swarm:… -->`
(первый в теле issue/PR), состояния GitHub-ревью, метки и пути файлов.

Правила ревью и слияния (упрощение 12.12.2026) — в `tools/swarm_rules.py`:
- слияние (S1): менеджер сливает проверенный SHA через `gh pr merge --match-head-commit`
  с методом из `swarm_config.json` (`--merge` для разработки, `--squash` для базы).
  `merge-queue` выдаёт кандидатов: PR в `main`, не черновик, без конфликта,
  проверки не красные и не идут, все `required_checks` успешны, без `human-gate` (на PR или связанной issue
  очереди), без `CHANGES_REQUESTED` на текущей голове, и либо все файлы в зоне самослияния (`swarm_config.json` →
  `self_merge`), либо `APPROVED` на текущей голове от участника `docs/team/humans.txt`, не автора;
- ревью (S3): один ревьюер на PR; другой участник может взять PR, только если ревьюер вернул его,
  автор запушил новую голову и с этого push прошло больше 24 ч (`claim.revision_takeover_hours`).
  Одобряющий — из `docs/team/humans.txt` на `origin/main` (рабочая копия — запасной путь).
- Сводка проверок `checks.state`: `failure` | `pending` | `success` | `none` (проверок нет, не красный).
  Черновики в очередях не участвуют.
- Приоритет без метки `prio:*` — `prio:2`. Задача без метки майлстоуна лимит майлстоунов не затрагивает.
  Зависимость без issue не выполнена. `type:task|decision` без `swarm:task` с `id` — не работа.
  Метка `lock` — задача вне очереди агентов (не кандидат, не в лимитах).
- Зоны файлов активных задач = метки `status:claimed|in-review` ∪ живые клеймы. Активная зона задачи
  с открытым PR (`Closes`, маркер `swarm:pr`, `Refs`) — файлы PR, иначе объявленная зона
  (`swarm_lib.active_zones`; та же логика у `swarm_claim.py claim`). Блокирует
  только пересечение несливаемых файлов Unity (`zones.exclusive_globs`), явно перечисленных в обеих
  зонах; `ext:` — при точном равенстве. Остальные зоны — план, не замок (SW-ZONES, 14.12.2026).
- `unblock` возвращает в `status:ready` (или `status:blocked` при невыполненных зависимостях) карточку
  `status:in-review` без открытого PR и без живого клейма, не менявшуюся дольше
  `zones.in_review_grace_minutes`, и оставляет комментарий. Для повторной частичной поставки ждать
  не нужно, если слияние с `Refs` подтверждено после последнего изменения карточки.
  `--apply` перед переходом перечитывает карточку (состояние, метки, `updated_at`), открытые PR обоих
  репозиториев и клеймы; данные неполные или снимок устарел — переход пропускается (`skipped`).
  `partial_closed` снимает метку только со свежезакрытой issue.
- Частичная поставка (SW-PARTIAL, 14.12.2026): если последний слитый PR такой карточки ссылается на неё
  `Refs` без `Closes` (`partial_prs` снимка — из ленты issue), `unblock` ставит `partial-delivery`, пишет
  комментарий «сдано / остаток / чего ждёт» по разделу «Остаток» PR и переводит: есть что делать, остаток
  не описан или не размечен — `status:ready` (`mine` и `next` отдают задачу автору PR первой, другим она
  закрыта `claim.revision_takeover_hours` после слияния); каждый пункт ждёт `#N`, `[ID]` или дату —
  `status:blocked`, обратно в ready, когда наступит любое условие. С закрытых issue метку снимает `unblock`.
- Для настроенного индекса пересечение допустимо, если обе задачи явно добавляют
  только новые записи и указывают непересекающиеся ключи в `swarm:task`, например
  `"index_appends": {"decisions/README.md": ["ADR-020"]}`.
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
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import os
import platform
import re
import subprocess
from datetime import date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarm_claim as sc  # noqa: E402
import swarm_lib as lib  # noqa: E402
import swarm_rules as rules  # noqa: E402  (правила ревью и слияния: единственный источник)
import session_pr_gate  # noqa: E402
from swarm_lib import GitHub, GitHubError, globs_overlap, zones_overlap  # noqa: E402

EXIT_OK, EXIT_PROBLEMS, EXIT_ERROR = 0, 1, 2
SNAPSHOT_SCHEMA = 1
STATUS_LABELS = ("status:ready", "status:blocked", "status:claimed", "status:in-review")
TASK_TYPES = ("type:task", "type:decision")
MILESTONE_RE = re.compile(r"^M(\d+)([a-z]?)$")
MAX_SUBAGENTS = 6
LETTER_SHIFT = {"O": 0, "C": 1, "S": 2}
HUMANS_REF, HUMANS_REL = rules.HUMANS_REF, rules.HUMANS_REL
HUMANS_PATH = rules.HUMANS_PATH  # запасной путь
_HUMANS: frozenset | None = None  # кэш humans.txt; тесты подменяют

TITLE_ID_RE = re.compile(r"^\s*\[([^\]]+)\]")
# Связь PR с задачами — общая для очереди и клейма (`swarm_lib`).
REFS_RE = lib.REFS_RE
NEXT_ISSUE_REF_RE = lib.NEXT_ISSUE_REF_RE
_listed_refs = lib.listed_refs
linked_issues = lib.linked_issues
refs_only = lib.refs_only
latest_merged_pr = lib.latest_merged_pr

PARTIAL_LABEL = lib.PARTIAL_LABEL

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


def summarize_checks(check_runs: list[dict], combined_state: str | None, status_count: int = 0) -> dict:
    """Свести check-runs и combined status, сохраняя имена успешных check-runs."""
    failed, pending = [], []
    passed, not_passed = set(), set()
    for run in check_runs:
        name = run.get("name")
        if isinstance(name, str):
            if run.get("status") == "completed" and run.get("conclusion") == "success":
                passed.add(name)
            else:
                not_passed.add(name)
        if run.get("status") != "completed":
            pending.append(name)
        elif run.get("conclusion") in ("failure", "timed_out", "cancelled", "action_required", "startup_failure"):
            failed.append(name)
    total = len(check_runs)
    if combined_state in ("failure", "error"):
        failed.append("combined-status")
    elif combined_state == "pending" and status_count:
        pending.append("combined-status")
    if failed or pending or combined_state == "success":
        total = max(total, 1)
    state = "failure" if failed else "pending" if pending else "success" if total else "none"
    return {"state": state, "total": total, "failed": failed, "pending": pending,
            "passed": sorted(passed - not_passed)}


def _issue_row(issue: dict) -> dict:
    return {
        "number": issue["number"], "title": issue.get("title", ""), "body": issue.get("body") or "",
        "labels": _names(issue.get("labels")), "assignees": lib.assignee_logins(issue),
        "state": issue.get("state"), "state_reason": issue.get("state_reason"),
        "created_at": issue.get("created_at"), "updated_at": issue.get("updated_at"),
        "closed_at": issue.get("closed_at"),
    }


def _pr_row(repo: str, pr: dict) -> dict:
    head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
    base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
    return {
        "repo": repo, "number": pr["number"], "title": pr.get("title", ""),
        "author": _login(pr.get("user")), "author_type": (pr.get("user") or {}).get("type"), "branch": head.get("ref"),
        "head": head.get("sha"), "base": base.get("ref"), "base_sha": base.get("sha"),
        "labels": _names(pr.get("labels")), "body": pr.get("body") or "", "draft": bool(pr.get("draft")),
        "created_at": pr.get("created_at"), "updated_at": pr.get("updated_at"),
        "merged_at": pr.get("merged_at"),
    }


def _pr_files(gh: Any, repo: str, number: int) -> list[str]:
    """Пути файлов PR (с прежними именами при переименовании), для зоны самослияния."""
    files = _get(gh, f"repos/{repo}/pulls/{number}/files")
    if not isinstance(files, list) or not all(isinstance(f, dict) for f in files):
        raise QueueError(f"{repo}#{number}: неполный ответ files")
    out: list[str] = []
    for f in files:
        for key in ("filename", "previous_filename"):
            if f.get(key) and f[key] not in out:
                out.append(f[key])
    return out


def _check_runs(gh: Any, repo: str, sha: str) -> list[dict]:
    """Все check-runs коммита: `per_page=100`, страницы до неполной."""
    runs: list[dict] = []
    for page in range(1, lib.MAX_PAGES + 1):
        data = _get(gh, f"repos/{repo}/commits/{sha}/check-runs", {"per_page": 100, "page": page}, False)
        if not isinstance(data, dict) or not isinstance(data.get("check_runs"), list):
            raise QueueError(f"{repo}@{sha}: неполный ответ check-runs")
        batch = data["check_runs"]
        runs.extend(batch)
        total = int(data.get("total_count", 0) or 0)
        if total and len(runs) >= total:
            return runs
        if len(batch) < 100:
            if total > len(runs):
                raise QueueError(f"{repo}@{sha}: check-runs {len(runs)} из {total}, пересоберите снимок")
            return runs
    raise QueueError(f"{repo}@{sha}: больше {lib.MAX_PAGES} страниц check-runs")


def _try_get(gh: Any, path: str, fields: dict | None = None, paginate: bool = True,
             want: type | None = None) -> Any:
    """`_get`, но при ошибке чтения None (необязательные данные снимка, например записи push).

    Сетевой сбой транспорта (`GitHubError`: нет gh, rc!=0, ответ без HTTP-заголовков) — тоже None,
    а не падение сбора снимка. С `want` ответ другого типа (например, `dict` вместо `list`) — None:
    недостоверные данные нельзя выдавать за пустой список."""
    try:
        data = _get(gh, path, fields, paginate)
    except (QueueError, GitHubError):
        return None
    return data if want is None or isinstance(data, want) else None


SHA40_RE = re.compile(r"[0-9a-f]{40}")
VALID_MERGEABLE = frozenset({"MERGEABLE", "CONFLICTING", "UNKNOWN"})


def _is_sha40(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA40_RE.fullmatch(value))


def valid_mergeable(value: Any) -> bool:
    return isinstance(value, str) and value in VALID_MERGEABLE


def _commits_key(repo: str, number: int, head: str | None, base_ref: str | None,
                 base_sha: str | None = None) -> str | None:
    """Ключ списка коммитов PR: голова (SHA), SHA базы и ветка базы.

    Смена SHA базы (в том числе не-FF сдвиг при неизменном числе коммитов) даёт новый ключ,
    и старые записи кэша не переиспользуются. При пропуске любого идентификатора ключ не
    строится и кэш коммитов не используется."""
    if not (_is_sha40(head) and isinstance(base_ref, str) and base_ref and _is_sha40(base_sha)):
        return None
    return f"pr-commits:v2 {repo}#{number} {head} {base_sha} {base_ref}"


def _http_cache(gh: Any) -> Any:
    cache = getattr(gh, "http_cache", None)
    return cache if isinstance(cache, lib.HttpCache) else None


def collect_mergeable(gh: Any, repo: str, numbers: list[int]) -> dict[int, dict]:
    """Свежие `headRefOid`, `baseRefName`, `baseRefOid`, `mergeable` и число коммитов открытых PR:
    один запрос GraphQL на 50 PR. Неполный ответ — ошибка снимка."""
    owner, name = repo.split("/", 1)
    out: dict[int, dict] = {}
    for start in range(0, len(numbers), 50):
        chunk = numbers[start:start + 50]
        fields = " ".join(
            f"p{n}: pullRequest(number: {int(n)}) {{ number headRefOid baseRefName baseRefOid mergeable commits {{ totalCount }} }}"
            for n in chunk
        )
        query = f"query($owner: String!, $name: String!) {{ repository(owner: $owner, name: $name) {{ {fields} }} }}"
        try:
            data = json.loads(gh.cli("api", "graphql", "-f", f"query={query}",
                                     "-F", f"owner={owner}", "-F", f"name={name}"))
        except json.JSONDecodeError as exc:
            raise QueueError(f"{repo}: mergeable не прочитан") from exc
        repo_data = ((data or {}).get("data") or {}).get("repository") if isinstance(data, dict) else None
        if (not isinstance(data, dict) or data.get("errors") or not isinstance(repo_data, dict)):
            raise QueueError(f"{repo}: неполный ответ GraphQL по mergeable")
        for n in chunk:
            node = repo_data.get(f"p{n}")
            commits_node = node.get("commits") if isinstance(node, dict) else None
            total = commits_node.get("totalCount") if isinstance(commits_node, dict) else None
            mergeable = node.get("mergeable") if isinstance(node, dict) else None
            if (not isinstance(node, dict) or node.get("number") != n or not node.get("headRefOid")
                    or type(total) is not int or not valid_mergeable(mergeable)):
                raise QueueError(f"{repo}#{n}: неполный ответ GraphQL по mergeable")
            out[n] = {
                "headRefOid": node["headRefOid"],
                "baseRefName": node.get("baseRefName"),
                "baseRefOid": node.get("baseRefOid"),
                "mergeable": mergeable,
                "commits_total": total,
            }
    return out


def collect_review_details(gh: Any, row: dict, live: dict | None = None, *,
                           require_mergeable: bool = False) -> str | None:
    """Add authors and push timing, and return mergeability for the recorded PR head.

    `live` — свежие данные PR из `collect_mergeable`; тогда список коммитов берётся из кэша, если
    голова, ветка и SHA базы, а также число коммитов совпадают, иначе читается заново (`gh pr view`)."""
    repo, number = row["repo"], row["number"]
    cache = _http_cache(gh)
    base_sha = row.get("base_sha")
    key = _commits_key(repo, number, row.get("head"), row.get("base"), base_sha)
    commits = cache.get_immutable(key) if cache is not None and key else None
    if live is not None:
        if live.get("headRefOid") != row.get("head"):
            raise QueueError(f"{repo}#{number}: голова PR сменилась, пересоберите снимок")
        live_base_ref = live.get("baseRefName")
        if live_base_ref is not None and row.get("base") is not None and live_base_ref != row.get("base"):
            raise QueueError(f"{repo}#{number}: база PR сменилась, пересоберите снимок")
        live_base_oid = live.get("baseRefOid")
        if live_base_oid is not None and base_sha is not None and live_base_oid != base_sha:
            raise QueueError(f"{repo}#{number}: база PR сменилась, пересоберите снимок")
    can_use_cache = (
        live is not None
        and isinstance(commits, list)
        and live.get("headRefOid") == row.get("head")
        and isinstance(live.get("baseRefName"), str)
        and live.get("baseRefName") == row.get("base")
        and _is_sha40(live.get("baseRefOid"))
        and live.get("baseRefOid") == base_sha
        and live.get("commits_total") == len(commits)
        and valid_mergeable(live.get("mergeable"))
    )
    if can_use_cache:
        details = {"headRefOid": live["headRefOid"], "mergeable": live["mergeable"], "commits": commits}
    else:
        # авторы и соавторы коммитов (в том числе непривязанные email) и признак конфликта
        try:
            details = json.loads(gh.cli("pr", "view", str(number), "-R", repo, "--json",
                                        "headRefOid,commits,mergeable"))
        except json.JSONDecodeError as exc:
            raise QueueError(f"{repo}#{number}: список коммитов не прочитан") from exc
        if not isinstance(details, dict) or not isinstance(details.get("commits"), list):
            raise QueueError(f"{repo}#{number}: список коммитов не прочитан")
        if not details.get("headRefOid"):
            raise QueueError(f"{repo}#{number}: список коммитов не прочитан")
        if (require_mergeable or live is not None or cache is not None) and not valid_mergeable(details.get("mergeable")):
            raise QueueError(f"{repo}#{number}: неполный ответ gh pr view по mergeable")
        # Не пишем в кэш, если `live` не подтвердил ветку и SHA базы (например, при пропуске поля в GraphQL).
        live_base_ok = (
            live is None
            or (live.get("baseRefName") == row.get("base")
                and _is_sha40(live.get("baseRefOid"))
                and live.get("baseRefOid") == base_sha)
        )
        if cache is not None and key and details.get("headRefOid") == row["head"] and live_base_ok:
            cache.put_immutable(key, details["commits"])
    if details["headRefOid"] != row["head"]:
        raise QueueError(f"{repo}#{number}: голова PR сменилась, пересоберите снимок")
    commits = details["commits"]
    commit_logins = [_login(a) for c in commits for a in c.get("authors") or []]
    row["commit_authors"] = list(dict.fromkeys(a for a in commit_logins if a))
    row["commit_authors_unlinked"] = any(not a for a in commit_logins)
    row["head_committed_at"] = next(
        (c.get("committedDate") for c in commits if c.get("oid") == row["head"]), None)
    activity = _try_get(gh, f"repos/{repo}/activity",
                        {"ref": "refs/heads/" + str(row["branch"]), "per_page": 100}, False)
    row["push_records"] = [{k: a.get(k) for k in ("activity_type", "timestamp", "after", "ref")}
                           for a in activity if isinstance(a, dict)] if isinstance(activity, list) else []
    return details.get("mergeable")


def collect_snapshot(gh: Any, cfg: dict, *, session_gate: bool = False) -> dict:
    """Собрать снимок GitHub. Только чтение."""
    queue_repo = cfg["queue_repo"]
    policy_sha, policy_time = (session_pr_gate.activation(gh, cfg["repos"]["development"])
                               if session_gate else (None, None))
    # По возрастанию: новые issues дописываются в последнюю страницу, старые страницы остаются 304.
    raw_issues = _get(gh, f"repos/{queue_repo}/issues", {"state": "all", "sort": "created", "direction": "asc"})
    if not isinstance(raw_issues, list) or not all(isinstance(i, dict) and "number" in i for i in raw_issues):
        raise QueueError(f"{queue_repo}: неполный список issues, пересоберите снимок")
    raw_issues = sorted(raw_issues, key=lambda i: i["number"], reverse=True)  # прежний порядок: новые первыми
    if len({i["number"] for i in raw_issues}) != len(raw_issues):
        raise QueueError(f"{queue_repo}: список issues сместился во время чтения, пересоберите снимок")
    issues = [row for row in (_issue_row(i) for i in raw_issues if "pull_request" not in i)
              if not is_board_issue(row)]
    prs: list[dict] = []
    open_pr_counts: dict[str, int] = {}
    cache = _http_cache(gh)
    for repo in dict.fromkeys(cfg["repos"].values()):
        path = f"repos/{repo}/pulls"
        status, open_prs, headers = gh.api("GET", path, {"state": "open"}, paginate=True)
        if status != 200:
            raise QueueError(f"GET {path}: HTTP {status}")
        if (not isinstance(open_prs, list) or not all(isinstance(pr, dict) and "number" in pr for pr in open_prs)
                or 'rel="next"' in headers.get("link", "")):
            raise QueueError(f"{repo}: неполный список открытых PR, пересоберите снимок")
        if len({pr.get("number") for pr in open_prs}) != len(open_prs):
            raise QueueError(f"{repo}: список открытых PR сместился во время чтения, пересоберите снимок")
        open_pr_counts[repo] = len(open_prs)
        warm = []
        if cache is not None:
            for pr in open_prs:
                head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
                base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
                key = _commits_key(repo, pr["number"], head.get("sha"), base.get("ref"), base.get("sha"))
                if key and isinstance(cache.get_immutable(key), list):
                    warm.append(pr["number"])
        live = collect_mergeable(gh, repo, warm) if warm else {}
        for pr in open_prs:
            row = _pr_row(repo, pr)
            number = pr["number"]
            reviews = _get(gh, f"repos/{repo}/pulls/{number}/reviews")
            if not isinstance(reviews, list) or not all(isinstance(r, dict) for r in reviews):
                raise QueueError(f"{repo}#{number}: неполный ответ reviews")
            row["reviews"] = [{"user": _login(r.get("user")), "state": r.get("state"),
                               "commit_id": r.get("commit_id"), "body": r.get("body") or "",
                               "submitted_at": r.get("submitted_at")} for r in reviews]
            row["mergeable"] = collect_review_details(gh, row, live.get(number), require_mergeable=True)
            row["files"] = _pr_files(gh, repo, number)
            runs = _check_runs(gh, repo, row["head"])
            status = _get(gh, f"repos/{repo}/commits/{row['head']}/status", None, False)
            if not isinstance(status, dict) or "state" not in status:
                raise QueueError(f"{repo}@{row['head']}: неполный ответ status")
            row["checks"] = summarize_checks(runs, status.get("state"), status.get("total_count", 0))
            if session_gate and policy_time:
                row["session_publication"] = session_pr_gate.check(
                    gh, cfg["repos"]["development"], policy_sha, policy_time, row)
            elif session_gate:
                row["session_publication"] = "exempt_not_active"
            prs.append(row)
    ctx = sc.Ctx(gh, cfg, queue_repo, argparse.Namespace())
    try:
        claims = [sc.public_claim(c) for c in sc.list_claims(ctx)]
    except sc.Outcome as exc:
        raise QueueError(exc.result.get("error", "клеймы не прочитаны")) from exc
    except GitHubError as exc:
        raise QueueError(f"клеймы не прочитаны: {exc}") from exc
    for claim in claims:
        cp = latest_checkpoint(gh, ctx, queue_repo, claim["issue"])
        claim["checkpoint"] = ({"url": cp.get("url"), "marker": cp["marker"]} if cp else None)
    snap = {"schema": SNAPSHOT_SCHEMA, "now": lib.iso(gh.now()), "queue_repo": queue_repo,
            "repos": dict(cfg["repos"]), "issues": issues, "prs": prs,
            "open_pr_counts": open_pr_counts, "claims": claims,
            "partial_prs": collect_partial_prs(gh, queue_repo, issues, prs)}
    if isinstance(getattr(gh, "stats", None), dict):
        snap["api"] = lib.api_budget(gh.stats)
    return snap


def latest_checkpoint(gh: Any, ctx: Any, queue_repo: str, issue: int) -> dict | None:
    """Последний чекпоинт клейма; сбой чтения комментариев — ошибка снимка, а не «чекпоинта нет»."""
    comments = _get(gh, f"repos/{queue_repo}/issues/{issue}/comments")
    if not isinstance(comments, list) or not all(isinstance(c, dict) for c in comments):
        raise QueueError(f"#{issue}: комментарии не прочитаны")
    for comment in reversed(comments):
        marker = sc.comment_marker(ctx, comment, "checkpoint") if isinstance(comment, dict) else None
        if marker is not None:
            return {"marker": marker, "url": comment.get("html_url")}
    return None


def collect_partial_prs(gh: Any, queue_repo: str, issues: list[dict], prs: list[dict]) -> dict[str, dict | None]:
    """Последний слитый PR для открытых issue `status:in-review` без открытого PR и с меткой `partial-delivery`.

    Ключ — номер issue строкой; `null` — лента прочитана, слитого PR нет; нет ключа — лента не прочитана."""
    linked = {n for pr in prs for n in linked_issues(pr.get("body"), pr["repo"], queue_repo, include_refs=True)}
    out: dict[str, dict | None] = {}
    for issue in issues:
        n, labels = issue["number"], issue.get("labels") or []
        if issue.get("state") != "open":
            continue
        if not (PARTIAL_LABEL in labels or ("status:in-review" in labels and n not in linked)):
            continue
        try:
            status, timeline, headers = gh.api("GET", f"repos/{queue_repo}/issues/{n}/timeline", paginate=True)
        except GitHubError:
            continue
        if status == 200 and isinstance(timeline, list) and 'rel="next"' not in (headers or {}).get("link", ""):
            out[str(n)] = latest_merged_pr(timeline, n, queue_repo)
    return out


# =========================================================================== чистая логика

def milestone_key(label: str | None) -> tuple:
    m = MILESTONE_RE.match(label or "")
    return (int(m.group(1)), m.group(2)) if m else (999, label or "")


def is_absolute_path(g: str) -> bool:
    g = str(g).strip().replace("\\", "/")
    return not g.startswith(lib.EXT_PREFIX) and (g.startswith("/") or bool(re.match(r"^[A-Za-z]:/", g)))


# --------------------------------------------------------------------------- ревью и слияние

def load_humans() -> frozenset:
    """Участники из `docs/team/humans.txt` на `origin/main` (рабочая копия — запасной путь); кэш."""
    global _HUMANS
    if _HUMANS is None:
        _HUMANS = rules.load_humans()
    return _HUMANS


def pr_return(pr: dict) -> dict | None:
    """Возврат (`CHANGES_REQUESTED`) на текущей голове: `{since, by, via}` или None. Ждёт автора."""
    return rules.head_return(pr)


def checks_state(pr: dict) -> str:
    return (pr.get("checks") or {}).get("state", "none")


# --------------------------------------------------------------------------- частичная поставка

REMAINDER_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s*Остаток\b", re.IGNORECASE)
HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s")
ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
CAN_DO_RE = re.compile(r"можно\s+делать", re.IGNORECASE)
WAITS_RE = re.compile(r"жд[её]т\s*:\s*(.+)$", re.IGNORECASE)
WAIT_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
WAIT_ISSUE_RE = re.compile(r"(?:([\w.-]+/[\w.-]+))?#(\d+)\b")
WAIT_ID_RE = re.compile(r"\[([^\]\s]+)\]")
ITEM_TAIL_RE = re.compile(r"[\s—–:(,;-]+$")


def _clean(text: str, limit: int = 200) -> str:
    """Текст PR в комментарии — данные: одна строка, без упоминаний и разметки ссылок, с обрезкой."""
    text = re.sub(r"\s+", " ", text).strip().replace("@", "@\u200b").replace("<", "‹").replace(">", "›")
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def parse_remainder(body: str | None) -> list[dict] | None:
    """Раздел «Остаток» тела PR: пункты списка до следующего заголовка. Нет раздела — None.

    Пункт: `<критерий> — можно делать` или `<критерий> — ждёт: #N | owner/repo#N | YYYY-MM-DD | [ID]`
    (несколько условий через запятую). `state`: `can_do`, `waits` или `unmarked` (статус не распознан)."""
    lines = HTML_COMMENT_RE.sub("", body or "").splitlines()
    start = next((i for i, line in enumerate(lines) if REMAINDER_HEADING_RE.match(line)), None)
    if start is None:
        return None
    items: list[dict] = []
    for line in lines[start + 1:]:
        if HEADING_RE.match(line):
            break
        m = ITEM_RE.match(line)
        if not m:
            continue
        text = m.group(1)
        wait = WAITS_RE.search(text)
        can = CAN_DO_RE.search(text)
        if wait:
            cond = wait.group(1)
            waits = ([{"date": d} for d in WAIT_DATE_RE.findall(cond)]
                     + [{"repo": r or None, "issue": int(x)} for r, x in WAIT_ISSUE_RE.findall(cond)]
                     + [{"id": i} for i in WAIT_ID_RE.findall(cond)])
            item = {"text": ITEM_TAIL_RE.sub("", text[:wait.start()]), "state": "waits" if waits else "unmarked",
                    "waits": waits, "condition": cond.strip()}
        elif can:
            item = {"text": ITEM_TAIL_RE.sub("", text[:can.start()]), "state": "can_do", "waits": []}
        else:
            item = {"text": text, "state": "unmarked", "waits": []}
        item["text"] = item["text"] or text
        items.append(item)
    return items


def wait_met(q: "Queue", wait: dict) -> bool | None:
    """Условие ожидания наступило: дата прошла, issue закрыта, задача с ID выполнена. None — не проверить."""
    if "date" in wait:
        try:
            return q.now.date() >= date.fromisoformat(wait["date"])
        except ValueError:
            return None
    if "issue" in wait:
        repo = wait.get("repo") or q.snap.get("queue_repo")
        if str(repo).lower() != str(q.snap.get("queue_repo", "")).lower() or wait["issue"] not in q.issues:
            return None
        return q.issues[wait["issue"]].get("state") == "closed"
    if "id" in wait:
        return q.done(wait["id"]) if wait["id"] in q.index else None
    return None


def assess_remainder(q: "Queue", items: list[dict] | None, n: int) -> dict:
    """Куда идёт задача с частичной поставкой: `ready` (есть что делать, условие наступило, остаток не описан
    или не размечен) или `blocked` (каждый пункт ждёт непроверенного ещё условия)."""
    if not items:
        return {"to": "status:ready", "described": False, "items": items or [], "waiting": [], "met": []}
    waiting, met, blocked = [], [], True
    for item in items:
        states = [wait_met(q, w) for w in item["waits"]]
        for wait, state in zip(item["waits"], states):
            (met if state else waiting).append(wait)
        # пункт держит задачу, только пока все его условия проверяемы и ни одно не наступило
        item["unverifiable"] = item["state"] == "waits" and all(st is None for st in states)
        if item["state"] != "waits" or item["unverifiable"] or any(states):
            blocked = False
    return {"to": "status:blocked" if blocked else "status:ready", "described": True, "items": items,
            "waiting": waiting, "met": met}


def _wait_text(wait: dict) -> str:
    if "date" in wait:
        return wait["date"]
    if "issue" in wait:
        return f"{wait['repo']}#{wait['issue']}" if wait.get("repo") else f"#{wait['issue']}"
    return f"[{wait.get('id')}]"


ITEM_STATE_TEXT = {"can_do": "можно делать", "unmarked": "статус не размечен"}


def partial_comment(q: Queue, n: int, pr: dict, verdict: dict, to: str, unmet: list[str]) -> str:
    """Комментарий «сдано / остаток / чего ждёт» по разделу «Остаток» слитого PR."""
    ref = f"{pr['repo']}#{pr['number']}"
    lines = [f"**Частичная поставка (`{PARTIAL_LABEL}`)** — `swarm_queue.py unblock`, SW-PARTIAL.", "",
             f"- **Сдано:** PR {ref} (слит {str(pr.get('merged_at') or '')[:10]} с `Refs`, автор `{pr.get('author')}`).",
             "- **Остаток:**" if verdict["described"] else
             "- **Остаток:** не описан (в PR нет раздела «Остаток»), сверь критерии приёмки с тем, что слито."]
    for item in verdict["items"]:
        state = ("ждёт: " + ", ".join(_wait_text(w) for w in item["waits"])) if item["state"] == "waits" \
            else ITEM_STATE_TEXT[item["state"]]
        if item.get("unverifiable"):
            state += " (условие не проверить автоматически, сверь вручную)"
        lines.append(f"  - {_clean(item['text'])} — {state}")
    waits = verdict["waiting"]
    if unmet:
        lines.append("- **Чего ждёт:** зависимостей " + ", ".join(f"`{d}`" for d in unmet) + ".")
    elif not verdict["described"]:
        lines.append("- **Чего ждёт:** неизвестно. Если остаток ждёт срока или задачи, добавь в описание слитого PR "
                     "раздел «Остаток» (`ждёт: #N`, `[ID]` или `YYYY-MM-DD`) и поставь `status:blocked`: "
                     "`unblock` вернёт задачу в ready, когда условие наступит.")
    elif to == "status:blocked":
        lines.append("- **Чего ждёт:** " + ", ".join(_wait_text(w) for w in waits)
                     + ". Наступит любое условие — `unblock` вернёт задачу в `status:ready`.")
    elif waits:
        lines.append("- **Чего ждёт:** часть остатка можно делать сейчас, остальное ждёт "
                     + ", ".join(_wait_text(w) for w in waits) + ".")
    else:
        lines.append("- **Чего ждёт:** ничего, остаток можно делать.")
    if to == "status:ready":
        author = pr.get("author")
        lines.append(f"\nПеревожу в `status:ready`: доработка, `next` и `mine` отдают задачу автору `{author}` первой.")
    else:
        lines.append("\nПеревожу в `status:blocked`: задача не держит зону файлов.")
    lines.append("Когда критерии выполнены, закройте issue с доказательством (PR `Closes` или ссылка на проверки).")
    return "\n".join(lines)


def partial_ready_comment(verdict: dict) -> str:
    met = ", ".join(_wait_text(w) for w in verdict["met"]) or "условие"
    return (f"Частичная поставка: наступило {met} — возвращаю в `status:ready` (`swarm_queue.py unblock`, "
            "SW-PARTIAL). Остаток — в последнем комментарии с меткой `partial-delivery`.")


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

    def slicing_frozen(self) -> tuple[bool, str | None]:
        """Статус заморозки нарезки из конфига (`slicing.frozen`, `slicing.reason`)."""
        try:
            return lib.slicing_frozen(self.cfg)
        except ValueError as exc:
            raise QueueError(str(exc)) from exc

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
        # Открытые PR по связанным issue (`Closes`, маркер `swarm:pr`, `Refs`): их файлы — активная зона.
        self.issue_prs: dict[int, list[dict]] = {}
        queue_repo = str(snapshot.get("queue_repo") or cfg.get("queue_repo", ""))
        for pr in self.prs if isinstance(self.prs, list) else []:
            if not isinstance(pr, dict):
                continue
            for n in linked_issues(pr.get("body"), str(pr.get("repo", "")), queue_repo, include_refs=True):
                self.issue_prs.setdefault(n, []).append(pr)
        # Последний слитый PR по issue (`collect_partial_prs`): нет ключа — не прочитан, None — слитого PR нет.
        raw = snapshot.get("partial_prs")
        self.partial_prs: dict[int, dict | None] = {}
        for key, row in (raw.items() if isinstance(raw, dict) else []):
            if str(key).isdigit() and (row is None or isinstance(row, dict)):
                self.partial_prs[int(key)] = row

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
        return isinstance(self.meta[n].get("id"), str) and bool(self.meta[n]["id"].strip())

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
        files = self.meta[n].get("files")
        return lib.task_files(self.meta[n]) if isinstance(files, list) else []

    def target_repo(self, n: int) -> str:
        return lib.target_repo(self.meta[n], self.labels(n))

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

    def active_zones(self, m: int) -> list[tuple[dict, int | None]]:
        """Активная зона задачи (`lib.active_zones`, та же у `swarm_claim.py claim`): файлы её открытых PR
        в репозитории PR; без PR — объявленная зона; PR без списка файлов — плюс объявленная зона."""
        return lib.active_zones(self.meta[m], self.issue_prs.get(m) or [])

    def zone_conflict(self, n: int, blockers: list[int]) -> dict | None:
        """Первая активная задача, с которой зона `n` делит несливаемые файлы Unity (`zones.exclusive_globs`)."""
        if not self.files(n):
            return None
        for m in blockers:
            if n == m:
                continue
            conflict = lib.active_zone_conflict(self.cfg, self.meta[n], self.labels(n), self.meta[m],
                                                self.labels(m), self.issue_prs.get(m) or [])
            if conflict:
                return {"issue": m, **conflict}
        return None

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
        found = rules.closes_refs(pr.get("body"), str(pr.get("repo", "")), str(self.snap.get("queue_repo", "")))
        return found[0] if found else None

    def human_gated(self, pr: dict) -> bool:
        """Метка `human-gate` на PR или на связанной issue очереди (`Closes`, поле `issue` маркера)."""
        queue_repo = str(self.snap.get("queue_repo", ""))
        linked = [self.labels(n) for n in linked_issues(pr.get("body"), str(pr.get("repo", "")), queue_repo)
                  if n in self.issues]
        return rules.human_gated(pr, linked)

    def self_merge(self, pr: dict) -> bool:
        return rules.in_self_merge_zone(pr.get("files"), self.cfg, pr.get("repo"))

    def ev(self, pr: dict) -> dict:
        """Проверка S1 (`swarm_rules.merge_state`) с учётом `human-gate` связанной issue."""
        ev = rules.merge_state(pr, self.cfg, load_humans(), self.cfg.get("default_branch", "main"),
                               gated=self.human_gated(pr))
        publication = pr.get("session_publication")
        if publication not in ("accepted", "exempt_bot", "exempt_existing", "exempt_not_active"):
            ev["reasons"].append("session_publication_required")
            ev["ok"] = False
        return ev

    def ready(self, pr: dict) -> tuple[bool, dict]:
        ev = self.ev(pr)
        return ev["ok"], ev

    def review_hours(self) -> float:
        return self.cfg.get("claim", {}).get("revision_takeover_hours", 24)

    def pr_row(self, pr: dict, ev: dict | None = None) -> dict:
        marker = lib.parse_marker(pr.get("body"), "pr") or {}
        issue = self.pr_issue(pr)
        task_id = marker.get("task_id") or (self.ids.get(issue) if issue else None)
        ev = ev or self.ev(pr)
        return {
            "repo": pr["repo"], "pr": pr["number"], "title": pr.get("title"), "issue": issue, "task_id": task_id,
            "author": pr.get("author"), "author_model": marker.get("author_model"),
            "author_vendor": marker.get("author_vendor"), "session": marker.get("session"),
            "head": pr.get("head"), "labels": pr.get("labels", []), "checks": checks_state(pr),
            "session_publication": pr.get("session_publication"),
            "required_checks_not_passed": ev["required_checks_not_passed"],
            "self_merge": ev["self_merge"], "human_gate": ev["human_gate"],
            "approvals": len(ev["approved_by"]),
        }

    def issue_url(self, n: int) -> str:
        return f"https://github.com/{self.snap['queue_repo']}/issues/{n}"

    # ---- частичная поставка (SW-PARTIAL)
    def partial_pr(self, n: int) -> dict | None:
        """Последний слитый PR по issue, если он только ссылается на неё (`Refs` без `Closes`)."""
        pr = self.partial_prs.get(n)
        if not pr or not isinstance(pr.get("number"), int):
            return None
        queue_repo = str(self.snap.get("queue_repo") or self.cfg.get("queue_repo", ""))
        return pr if refs_only(pr.get("body"), str(pr.get("repo", "")), queue_repo, n) else None

    def remainder(self, n: int) -> dict | None:
        pr = self.partial_pr(n)
        return assess_remainder(self, parse_remainder(pr.get("body")), n) if pr else None

    def revision_author(self, n: int) -> str | None:
        """Автор частичной поставки, если задача ждёт доработки (`status:ready` + `partial-delivery`)."""
        if not self.is_open(n) or PARTIAL_LABEL not in self.labels(n) or "status:ready" not in self.labels(n):
            return None
        pr = self.partial_pr(n)
        return pr.get("author") if pr else None

    def revision_reserved_for(self, n: int) -> str | None:
        """Автор частичной поставки, за которым задача закреплена `claim.revision_takeover_hours` после
        слияния (`lib.revision_reserve`, та же проверка у `swarm_claim.py claim`)."""
        if not self.is_open(n):
            return None
        queue_repo = str(self.snap.get("queue_repo") or self.cfg.get("queue_repo", ""))
        return lib.revision_reserve(self.labels(n), self.partial_pr(n), n, queue_repo, self.now, self.review_hours())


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
    for n in sorted(q.issues):
        # SW-PARTIAL: остаток своей частичной поставки — доработка, берётся обычным `claim`
        if q.revision_author(n) == handle and n not in q.claims and "deps" not in q.meta[n]:
            pr = q.partial_pr(n) or {}
            items.append({"priority": 3, "kind": "partial_revision", **_issue_ref(q, n),
                          "pr": pr.get("number"), "pr_repo": pr.get("repo"), "merged_at": pr.get("merged_at"),
                          "url": q.issue_url(n)})
    for pr in own:
        ok, ev = q.ready(pr)
        if ok:
            items.append({"priority": 4, "kind": "ready_to_merge", **q.pr_row(pr, ev),
                          "merge_command": rules.merge_command(pr, q.cfg)})
    for n in sorted(q.issues):
        if q.is_open(n) and q.needs_human(n) and q.for_letter(n) in (None, letter):
            items.append({"priority": 5, "kind": "needs_human", **_issue_ref(q, n), "for": q.for_letter(n)})
    items.sort(key=lambda i: i["priority"])
    counts: dict[str, int] = {}
    for i in items:
        counts[i["kind"]] = counts.get(i["kind"], 0) + 1
    return EXIT_OK, {"ok": True, "handle": handle, "letter": letter, "now": q.snap["now"],
                     "items": items, "counts": counts}


def zone_blocked(q: Queue, pr: dict) -> int:
    """Сколько ready-задач файлы этого PR блокируют зоной (несливаемые файлы Unity)."""
    if not isinstance(pr.get("files"), list):
        return 0
    meta = {"files": list(pr["files"]), "repo": pr.get("repo")}
    count = 0
    for n in ready_issues(q):
        if q.files(n) and lib.file_zone_overlap(q.cfg, q.meta[n], q.labels(n), meta, []):
            count += 1
    return count


def cmd_review_queue(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    """Чужие PR, которые `handle` может ревьюить (S3).

    Пропускаются: черновики; свои PR и PR со своими коммитами; зона самослияния; PR с действующим
    `APPROVED` на текущей голове; возврат на текущей голове (ждёт автора); PR, который уже ведёт другой
    участник (кроме его возврата на старой голове, когда с push новой головы прошло > 24 ч). Свой
    возврат на старой голове — `re_review: true`, такие идут первыми."""
    handle = a.handle
    humans = load_humans()
    rows = []
    for pr in q.prs:
        if pr.get("draft") or q.self_merge(pr):
            continue
        slot = rules.review_slot(pr, handle, humans, q.now, q.review_hours())
        if not slot["ok"]:
            continue
        row = q.pr_row(pr)
        blocked = (q.unblocks(row["task_id"]) if row["task_id"] else 0) + zone_blocked(q, pr)
        rows.append((pr, row, blocked, slot["re_review"]))
    rows.sort(key=lambda t: (0 if t[3] else 1, -t[2], t[0].get("created_at") or "", t[0]["repo"], t[0]["number"]))
    out = []
    for pr, row, blocked, re_review in rows:
        row["blocks"] = blocked
        row["re_review"] = re_review
        out.append(row)
    return EXIT_OK, {"ok": True, "handle": handle, "count": len(out), "prs": out}


def cmd_merge_queue(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    """`prs` — кандидаты на слияние по S1 (сливает любой участник, в том числе автор);
    `human_gate` — готовы по остальным условиям, но с меткой `human-gate`: сливает только человек.

    `--session` оставлен для совместимости и ничего не исключает. Перед слиянием агент сверяет голову:
    `gh pr merge … --match-head-commit <SHA>`."""
    rows, gated, session_blocked = [], [], []
    for pr in q.prs:
        ev = q.ev(pr)
        if ev["ok"]:
            rows.append({**q.pr_row(pr, ev), "approved_by": ev["approved_by"],
                         "merge_command": rules.merge_command(pr, q.cfg)})
        elif ev["reasons"] == ["human_gate"]:
            gated.append({**q.pr_row(pr, ev), "approved_by": ev["approved_by"]})
        if "session_publication_required" in ev["reasons"]:
            session_blocked.append(q.pr_row(pr, ev))
    key = lambda r: (r["repo"], r["pr"])  # noqa: E731
    rows.sort(key=key)
    gated.sort(key=key)
    session_blocked.sort(key=key)
    return EXIT_OK, {"ok": True, "handle": a.handle, "session": a.session, "count": len(rows),
                     "prs": rows, "human_gate": gated,
                     "session_publication_blocked": session_blocked,
                     "note": "кандидаты по снимку; перед gh pr merge проверь голову, проверки и конфликты"}


def _reason(code: str, detail: Any = None) -> dict:
    return {"code": code, "detail": detail} if detail is not None else {"code": code}


def _refused(q: Queue, n: int, reasons: list[dict], conflict: dict | None) -> dict:
    row = {**_issue_ref(q, n), "reasons": reasons}
    if conflict:
        # Сохраняем числовой reasons[].detail для существующих потребителей JSON.
        row["file_zone_conflict"] = conflict
    return row


def next_reasons(q: Queue, n: int, a: argparse.Namespace, letter: str | None,
                 own_claims: int, own_prs: int, swarm_ms: set[str], economy: bool,
                 conflict: dict | None = None) -> list[dict]:
    labels = q.labels(n)
    reasons: list[dict] = []
    if not q.is_open(n):
        return [_reason("not_open")]
    if q.missing_task_marker(n):
        reasons.append(_reason("no_task_marker"))
    if "deps" in q.meta[n]:
        reasons.append(_reason("invalid_deps", "deps → depends_on"))
    files = q.meta[n].get("files")
    if q.has_task_type(n) and (not isinstance(files, list) or not files
                               or any(not isinstance(f, str) or not f.strip() for f in files)):
        reasons.append(_reason("no_files"))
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
    reserved = q.revision_reserved_for(n)
    if reserved and reserved != a.handle:
        reasons.append(_reason("partial_revision_reserved", reserved))
    if q.unity_editor(n) and a.unity_slots_free <= 0:
        reasons.append(_reason("no_unity_slot"))
    if conflict:
        reasons.append(_reason("file_zone_conflict", conflict["issue"]))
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

    def tie(c: dict) -> tuple:
        return (bool(c.get("revision")), c["prio"], c["unblocks"], c["milestone"])

    while i < len(candidates):
        key = tie(candidates[i])
        j = i
        while j < len(candidates) and tie(candidates[j]) == key:
            j += 1
        group = candidates[i:j]
        k = offset % len(group)
        out.extend(group[k:] + group[:k])
        i = j
    return out


def candidate_key(c: dict) -> tuple:
    """Порядок кандидатов `next`: своя доработка частичной поставки, приоритет, сколько задач разблокирует,
    майлстоун, номер."""
    return (0 if c.get("revision") else 1, c["prio"], -c["unblocks"], milestone_key(c["milestone"]), c["issue"])


def select_batch(q: Queue, candidates: list[dict], refused: list[dict], size: int,
                 unity_slots: int) -> list[dict]:
    """Идём в порядке очереди, резервируя зоны и слоты только для выбранных задач."""
    batch, selected = [], []
    for candidate in candidates:
        if len(batch) >= size:
            break
        n = candidate["issue"]
        conflict = q.zone_conflict(n, selected)
        reasons = []
        if candidate["unity_editor"] and unity_slots <= 0:
            reasons.append(_reason("no_unity_slot"))
        if conflict:
            reasons.append(_reason("file_zone_conflict", conflict["issue"]))
        if reasons:
            refused.append(_refused(q, n, reasons, conflict))
            continue
        batch.append(candidate)
        selected.append(n)
        unity_slots -= int(candidate["unity_editor"])
    return batch


def cmd_next(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    handle, letter = a.handle, q.letter_of(a.handle)
    base = {"ok": True, "handle": handle, "letter": letter, "now": q.snap["now"]}
    # `null`, отсутствующие ключи и меньшие значения дают пороги из правил роя.
    session_stop = max(10, q.limit("quota_stop_percent", 10) or 0)
    economy_pct = max(20, q.limit("quota_economy_percent", 20) or 0)
    weekly_stop = max(5, q.limit("quota_stop_weekly_percent", 5) or 0)
    weekly_finish_only = max(10, q.limit("quota_finish_only_weekly_percent", 10) or 0)
    decision = a.limit_decision
    # Экономный режим считается только по пятичасовому остатку: недельный выше порога доводки на работу не влияет.
    lowest = a.left_pct
    reason = None
    if (decision == "stop" or (a.left_pct is not None and a.left_pct <= session_stop)
            or (a.weekly_left_pct is not None and a.weekly_left_pct <= weekly_stop)):
        reason = "quota_stop"
    elif a.weekly_left_pct is not None and a.weekly_left_pct < weekly_finish_only:
        reason = "quota_finish_only"
    if reason:
        return EXIT_OK, {**base, "reason": reason, "candidates": [], "refused": [],
                         "takeover_candidates": [], "revision_candidates": []}
    economy = decision != "unknown" and lowest is not None and lowest <= economy_pct
    own_claims = len(q.own_claims(handle))
    own_prs = len(q.own_prs(handle))
    swarm_ms = q.swarm_milestones()
    active = q.active_zone_issues()
    candidates, refused = [], []
    for n in sorted(q.issues):
        if not q.is_open(n) or not q.is_queue_issue(n) or q.is_lock(n) or (
                not q.meta[n] and not q.human_meta[n] and not q.has_task_type(n)):
            continue
        conflict = q.zone_conflict(n, active)
        reasons = next_reasons(q, n, a, letter, own_claims, own_prs, swarm_ms, economy, conflict)
        ident = q.ids.get(n)
        if reasons:
            refused.append(_refused(q, n, reasons, conflict))
            continue
        meta = q.meta[n]
        ms = q.milestone_labels(n)
        candidates.append({**_issue_ref(q, n), "repo": q.target_repo(n), "prio": q.prio(n),
                           "unblocks": q.unblocks(ident), "milestone": ms[0] if ms else None,
                           "files": q.files(n), "unity_editor": q.unity_editor(n),
                           "role": meta.get("role"), "size": meta.get("size"), "url": q.issue_url(n),
                           "revision": q.revision_author(n) == handle})
    candidates.sort(key=candidate_key)
    candidates = shift_ties(candidates, letter, sorted(set(q.participants.values())))
    ordinary_empty = not candidates
    session_cap = q.limit("subagents_per_session", MAX_SUBAGENTS)
    cap = MAX_SUBAGENTS if session_cap is None else min(session_cap, MAX_SUBAGENTS)
    requested = cap if a.max is None else a.max
    size = max(0, min(requested, cap))
    if a.parallel_slots > 1:
        candidates = select_batch(q, candidates, refused, min(a.parallel_slots, size), a.unity_slots_free)
        refused.sort(key=lambda row: row["issue"])
    else:
        candidates = candidates[:size]
    takeovers = []
    suppressed = None
    if q.reached("tasks_per_contributor", 3, own_claims):
        suppressed = "claim_limit"
    else:
        for n, claim in sorted(q.claims.items()):
            if claim.get("holder") == handle or n not in q.issues or not q.is_open(n) or q.is_lock(n):
                continue
            filt = [r for r in next_reasons(q, n, a, letter, 0, 0, swarm_ms, economy)
                    if r["code"] in ("for_other", "no_unity_slot", "needs_human", "wrong_type", "deps_unmet",
                                     "invalid_deps")]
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


BLOCKER_TEXT = {
    "draft": "черновик", "not_main": "PR не в main", "conflict": "конфликт с main",
    "checks_red": "красные проверки", "checks_pending": "проверки идут",
    "required_checks_not_passed": "нет успешного результата обязательных проверок",
    "session_publication_required": "ждёт опубликованный журнал сессии",
    "human_gate": "human-gate: сливает человек", "needs_review": "ждёт ревью",
}


def pr_blocker(q: Queue, pr: dict) -> str:
    """Что мешает слиянию, коротко; решения — `swarm_rules.merge_state` и `pr_return`."""
    ret = pr_return(pr)
    if ret and not pr.get("draft"):
        return f"возврат на доработку (`{_cell(ret['by'])}`)"
    ok, ev = q.ready(pr)
    if ok:
        return "готов к слиянию" + (" (без ревью)" if ev["self_merge"] else "")
    return BLOCKER_TEXT.get(ev["reasons"][0], ev["reasons"][0])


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


ZOMBIE_COMMENT = (
    "Задача была в `status:in-review`, но открытого PR по ней нет (PR закрыт или слит с `Refs`), "
    "живого клейма тоже нет: возвращаю в `{to}` (`swarm_queue.py unblock`, SW-ZONES). "
    "Если критерии приёмки уже выполнены, закройте issue с доказательством (ссылка на слитый PR и проверки)."
)


def review_hold(q: Queue, n: int, updated: str | None, now: datetime, gh: Any = None) -> str | None:
    """Причина оставить карточку на ревью. Старый Refs не подтверждает новое ревью."""
    if not isinstance(updated, str) or not isinstance(q.snap.get("claims"), list):
        return "incomplete_data"
    try:
        changed = lib.parse_iso(updated)
        recent = (now - changed).total_seconds() < lib.in_review_grace_minutes(q.cfg) * 60
        if PARTIAL_LABEL in q.labels(n):
            pr = q.partial_pr(n)
            if (not pr or not pr.get("author") or pr.get("repo") not in q.cfg["repos"].values()
                    or not isinstance(pr.get("merged_at"), str)):
                return "incomplete_data"
            merged = lib.parse_iso(pr["merged_at"])
            if merged > q.now:
                return "incomplete_data"
            if recent and changed <= merged:
                # Перед досрочным возвратом проверяем, что PR и его остаток не изменились.
                if gh is not None:
                    latest = collect_partial_prs(gh, q.snap["queue_repo"], [q.issues[n]], [])
                    if latest.get(str(n)) != pr:
                        return "partial_pr_changed"
                return None
    except ValueError:
        return "incomplete_data"
    return "recently_updated" if recent else None


def in_review_zombies(q: Queue) -> list[int]:
    """Карточки `status:in-review` без открытого PR (в обоих репозиториях снимка) и без живого клейма,
    для которых ожидание завершено. Неполный снимок PR — пустой список."""
    try:
        open_pr_issues = open_pr_issue_numbers(q)
    except QueueError:
        return []
    out = []
    for n in sorted(q.issues):
        if (not q.is_open(n) or "status:in-review" not in q.labels(n) or "status:claimed" in q.labels(n)
                or n in q.claims or n in open_pr_issues):
            continue
        if review_hold(q, n, q.issues[n].get("updated_at"), q.now):
            continue
        out.append(n)
    return out


def plan_unblock(q: Queue) -> tuple[list[dict], list[dict]]:
    plan, missing = [], []
    zombies = set(in_review_zombies(q))
    for n in sorted(q.issues):
        if not q.is_open(n) and PARTIAL_LABEL in q.labels(n):
            # закрытая задача: остаток сдан или снят — метка частичной поставки больше не нужна
            plan.append({**_issue_ref(q, n), "from": PARTIAL_LABEL, "to": None, "unmet": [],
                         "reason": "partial_closed"})
            continue
        if not q.is_open(n) or not q.is_queue_issue(n) or q.is_lock(n) or q.missing_task_marker(n):
            continue
        labels = q.labels(n)
        if "type:playtest-feedback" in labels or "type:human" in labels or "deps" in q.meta[n]:
            continue
        gone = q.missing(n)
        if gone:
            missing.append({**_issue_ref(q, n), "missing": gone})
        if n in zombies and not q.needs_human(n):
            unmet = q.unmet(n)
            pr = q.partial_pr(n)
            if pr:
                # SW-PARTIAL: последний слитый PR — с `Refs`; остаток из его раздела «Остаток»
                verdict = q.remainder(n)
                to = "status:blocked" if unmet else verdict["to"]
                plan.append({**_issue_ref(q, n), "from": "status:in-review", "to": to, "unmet": unmet,
                             "reason": "partial_delivery", "add_labels": [PARTIAL_LABEL],
                             "pr": {k: pr.get(k) for k in ("repo", "number", "author", "merged_at")},
                             "remainder_described": verdict["described"],
                             "comment": partial_comment(q, n, pr, verdict, to, unmet)})
                continue
            to = "status:blocked" if unmet else "status:ready"
            plan.append({**_issue_ref(q, n), "from": "status:in-review", "to": to, "unmet": unmet,
                         "reason": "in_review_without_pr", "comment": ZOMBIE_COMMENT.format(to=to)})
            continue
        if q.needs_human(n) or "status:claimed" in labels or "status:in-review" in labels or n in q.claims:
            continue
        unmet = q.unmet(n)
        if PARTIAL_LABEL in labels and "status:blocked" in labels and not unmet:
            # ожидание частичной поставки: в ready, когда наступило условие из «Остатка»; без данных — не трогаем
            if n not in q.partial_prs:
                continue
            verdict = q.remainder(n)
            if verdict is not None:
                # только наступившее условие: блокировку вручную (остаток не описан или «можно делать») не снимаем
                if verdict["to"] == "status:ready" and verdict["met"]:
                    plan.append({**_issue_ref(q, n), "from": "status:blocked", "to": "status:ready", "unmet": [],
                                 "reason": "partial_wait_over", "comment": partial_ready_comment(verdict)})
                continue
        if not unmet and "status:blocked" in labels:
            plan.append({**_issue_ref(q, n), "from": "status:blocked", "to": "status:ready", "unmet": []})
        elif unmet and "status:ready" in labels:
            plan.append({**_issue_ref(q, n), "from": "status:ready", "to": "status:blocked", "unmet": unmet})
    return plan, missing


STATUS_EXCLUSIVE = ("status:claimed", "status:in-review")


def _fresh_issue(gh: Any, repo: str, n: int) -> dict:
    status, data, _ = gh.api("GET", f"repos/{repo}/issues/{n}")
    if status != 200 or not isinstance(data, dict):
        raise QueueError(f"GET issues/{n}: HTTP {status}")
    return data


def _fresh_labels(gh: Any, repo: str, n: int) -> list[str]:
    return _names(_fresh_issue(gh, repo, n).get("labels"))


ZOMBIE_REASONS = ("in_review_without_pr", "partial_delivery")


def recheck_zombie(q: Queue, gh: Any, fresh: dict, n: int, cache: dict) -> str | None:
    """Живая перепроверка зомби in-review перед применением: причина пропуска или None.

    Снимок мог устареть: PR переоткрыт или открыт новый (оба репозитория), карточку только что
    меняли (`updated_at` моложе `zones.in_review_grace_minutes`), появился клейм. Неполные данные —
    пропуск."""
    labels = _names(fresh.get("labels"))
    if "needs-human" in labels or (PARTIAL_LABEL in q.labels(n)) != (PARTIAL_LABEL in labels):
        return "labels_changed"
    hold = review_hold(q, n, fresh.get("updated_at"), gh.now(), gh)
    if hold:
        return hold
    if "open_prs" not in cache:
        queue_repo = q.snap["queue_repo"]
        pulls, complete = lib.open_pulls(gh, list(dict.fromkeys([queue_repo, *q.cfg["repos"].values()])))
        cache["open_prs"] = ({i for pr in pulls for i in linked_issues(pr.get("body"), pr["repo"], queue_repo,
                                                                         include_refs=True)}
                             if complete else None)
    if cache["open_prs"] is None:
        return "pr_data_incomplete"
    if n in cache["open_prs"]:
        return "open_pr"
    if "live" not in cache:
        prefix = q.cfg.get("claim", {}).get("ref_prefix", "refs/heads/claim/")
        cache["live"] = lib.live_claim_issues(gh, q.snap["queue_repo"], prefix)
    if n in cache["live"]:
        return "live_claim"
    return None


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
                    issue = _fresh_issue(gh, repo, item["issue"])
                    fresh = _names(issue.get("labels"))
                    reason = item.get("reason")
                    zombie = reason in ZOMBIE_REASONS
                    # метку частичной поставки снимаем только со свежезакрытой issue; остальное — с открытой
                    want_state = "closed" if reason == "partial_closed" else "open"
                    if issue.get("state") != want_state:
                        skipped.append({"issue": item["issue"], "reason": "state_changed",
                                        "state": issue.get("state")})
                        continue
                    if zombie or item["to"] == "status:ready":
                        if "deps" in (lib.parse_task_meta(issue.get("body")) or {}):
                            skipped.append({"issue": item["issue"], "reason": "invalid_deps"})
                            continue
                    # зомби in-review: метка in-review ожидаема, но не claimed; иначе — никаких эксклюзивных
                    exclusive = ("status:claimed",) if zombie else STATUS_EXCLUSIVE
                    if reason == "partial_closed":
                        exclusive = ()
                    if item["from"] not in fresh or any(x in fresh for x in exclusive) or "lock" in fresh:
                        skipped.append({"issue": item["issue"], "reason": "labels_changed", "labels": fresh})
                        continue
                    if zombie:
                        # Между карточками мог открыться PR или появиться живой клейм.
                        why = recheck_zombie(q, gh, issue, item["issue"], {})
                        if why:
                            skipped.append({"issue": item["issue"], "reason": why})
                            continue
                    add = [x for x in [item["to"], *item.get("add_labels", [])] if x and x not in fresh]
                    gh.cli("issue", "edit", str(item["issue"]), "--repo", repo, "--remove-label", item["from"],
                           *(("--add-label", ",".join(add)) if add else ()))
                    if item.get("comment"):
                        gh.cli("issue", "comment", str(item["issue"]), "--repo", repo, "--body", item["comment"])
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
            and not q.is_lock(n) and not q.needs_human(n) and n not in q.claims and "deps" not in q.meta[n]]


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

    # Availability here is global: contributor quotas, assignment and Unity slots
    # depend on the caller and are evaluated by next, not by depth.
    labelled = [n for n in sorted(q.issues) if q.is_open(n) and not q.is_lock(n)
                and "status:ready" in q.labels(n)]
    active = q.active_zone_issues()
    excluded = []
    for n in labelled:
        reasons = []
        if not q.has_task_type(n):
            reasons.append(_reason("wrong_type"))
        if "deps" in q.meta[n]:
            reasons.append(_reason("invalid_deps", "deps → depends_on"))
        if not isinstance(q.meta[n].get("id"), str) or not q.meta[n]["id"].strip():
            reasons.append(_reason("no_task_marker"))
        files = q.meta[n].get("files")
        if not isinstance(files, list) or not files or any(not isinstance(f, str) or not f.strip() for f in files):
            reasons.append(_reason("no_files"))
        if q.needs_human(n):
            reasons.append(_reason("needs_human"))
        if n in q.claims:
            reasons.append(_reason("claimed", q.claims[n].get("holder")))
        if q.unmet(n):
            reasons.append(_reason("deps_unmet", q.unmet(n)))
        conflict = q.zone_conflict(n, active) if isinstance(files, list) else None
        if conflict:
            reasons.append(_reason("file_zone_conflict", conflict["issue"]))
        if reasons:
            excluded.append(_refused(q, n, reasons, conflict))
    minimum = q.limit("queue_min_ready", 50) or 0
    available = len(labelled) - len(excluded)
    frozen, reason = q.slicing_frozen()
    return EXIT_OK, {
        "ready_labelled": len(labelled), "available": available, "excluded": excluded,
        "ok": True, "ready": len(ready), "by_letter": by_letter,
        "unaddressed": sum(1 for n in ready if q.for_letter(n) is None), "by_milestone": by_ms,
        # Нарезка нужна, когда мало задач, которые агент реально может взять, а не просто с меткой ready.
        "queue_min_ready": minimum, "needs_slicing": False if frozen else available < minimum,
        "slicing_frozen": frozen, "slicing_frozen_reason": reason,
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
    zombies = set(in_review_zombies(q))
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
        if "deps" in q.meta[n]:
            problems.append({"type": "invalid_deps", **ref, "field": "deps", "expected": "depends_on"})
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
                # `stale`: период ожидания истёк и клейма нет — `unblock --apply` вернёт карточку в очередь
                row = {"type": "in_review_without_pr", **ref, "stale": n in zombies}
                partial = q.partial_pr(n)
                if partial:  # `unblock --apply` переведёт по разделу «Остаток» этого PR
                    row["partial_pr"] = f"{partial.get('repo')}#{partial.get('number')}"
                problems.append(row)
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
    common.add_argument("--http-cache", help="файл кэша условных запросов GitHub "
                        "(по умолчанию PIG_SWARM_HTTP_CACHE или ~/.cache/pig-game/swarm-http-cache.json)")
    common.add_argument("--no-http-cache", action="store_true",
                        help="собрать снимок без кэша условных запросов (холодный сбор)")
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
    p.add_argument("--session", default=None, help="для совместимости: ничего не исключает")
    p = sub.add_parser("next", parents=[common], help="какую задачу взять следующей")
    p.add_argument("--handle", required=True)
    p.add_argument("--unity-slots-free", type=int, default=0)
    p.add_argument("--left-pct", type=float,
                   help="минимум пятичасовых окон и окон неизвестного типа; в старом режиме — общий минимум")
    p.add_argument("--weekly-left-pct", type=float, help="минимум применимых недельных окон")
    p.add_argument("--limit-decision", choices=("stop", "continue", "unknown"),
                   help="решение t3_limits.py; остатки окон проверяются по порогам конфига")
    p.add_argument("--max", type=int, help="число свободных слотов для задач (по умолчанию до 6)")
    p.add_argument("--parallel-slots", type=int, default=1,
                   help="размер совместимого батча; 1 сохраняет обычный список кандидатов")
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


def live_github(cfg: dict, args: argparse.Namespace) -> GitHub:
    """Живой клиент GitHub с кэшем условных запросов (ETag), если он не выключен."""
    cache = lib.http_cache_from_env(getattr(args, "http_cache", None),
                                    enabled=not getattr(args, "no_http_cache", False))
    return GitHub(cfg["queue_repo"], http_cache=cache)


def collect_live_snapshot(gh: Any, cfg: dict, args: argparse.Namespace, *, session_gate: bool = False) -> dict:
    """Полный свежий сбор. Кэш записывается после сбора; успешный сбор отбрасывает ненужные записи.

    Кэш не заменяет сбор: каждый ресурс запрашивается заново, тело из кэша берётся только по ответу 304
    сервера (или для неизменяемых объектов по SHA). Ошибка сбора — код 2 без снимка."""
    gh = gh or live_github(cfg, args)
    cache = _http_cache(gh)
    ok = False
    try:
        snap = collect_snapshot(gh, cfg, session_gate=session_gate)
        ok = True
        return snap
    finally:
        if cache is not None:
            try:
                cache.save(prune=ok)
            except OSError as exc:
                print(f"swarm_queue: кэш GitHub не записан: {exc}", file=sys.stderr)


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
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "next" and args.parallel_slots < 1:
        parser.error("--parallel-slots должен быть положительным числом")
    try:
        cfg = cfg or lib.load_config(args.config)
        if args.command == "merge-queue" and args.snapshot:
            raise QueueError("merge-queue требует свежий снимок GitHub, --snapshot запрещён")
        if snapshot is None and args.snapshot:
            snapshot = load_snapshot_file(args.snapshot)
        if args.command == "snapshot":
            snap = snapshot if snapshot is not None else collect_live_snapshot(gh, cfg, args)
            if args.out:
                Path(args.out).write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                summary = {"ok": True, "out": args.out, "issues": len(snap["issues"]),
                           "prs": len(snap["prs"]), "claims": len(snap["claims"])}
                if "api" in snap:
                    summary["api"] = snap["api"]
                return EXIT_OK, summary
            return EXIT_OK, snap
        live = None
        if snapshot is None:
            live = gh or live_github(cfg, args)
            snapshot = collect_live_snapshot(live, cfg, args, session_gate=args.command in ("mine", "merge-queue", "board"))
        else:
            live = gh
            if args.snapshot:
                for pr in snapshot.get("prs") or []:
                    if isinstance(pr, dict):
                        pr.pop("session_publication", None)
        q = Queue(snapshot, cfg)
        if args.command == "unblock":
            return cmd_unblock(q, args, None if args.snapshot else live)
        if args.command == "board":
            if live is None and args.apply:
                live = GitHub(cfg["queue_repo"])
            return cmd_board(q, args, live)
        return COMMANDS[args.command](q, args)
    except (QueueError, GitHubError, KeyError, OSError, ValueError) as exc:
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
