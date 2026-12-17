#!/usr/bin/env python3
"""Атомарный клейм задач роя (раздел 4 спецификации).

Замок — ветка `claim/<issue>` в очереди (`queue_repo`). Создание ref атомарно:
201 — захват удался, 422 — проиграл. Продление/перехват/снятие — CAS через PATCH ref
с force=false. Всё состояние клейма живёт в сообщении коммита, на который
указывает ref; зеркало в issue (метки, assignee, комментарий) — производные данные.

Снятие клейма (`release`) ref НЕ удаляет: пишется коммит-надгробие `kind:"released"`
(родитель — прочитанный коммит клейма, CAS force=false). Надгробие везде считается
отсутствием клейма; `claim` поверх него идёт через CAS-PATCH (родитель — надгробие).
`DELETE` ref делает только `reap` — для закрытых issues и ref без issue.

Для задач с зонами claim сначала публикует предварительный ref, затем продвигает
общий ref claim/zones через CAS. Проигравшая попытка закрывает предварительный ref
надгробием. Только после успешного CAS claim подтверждает владение и меняет зеркало.
Активная зона задачи в работе — та же, что у `swarm_queue.py next` (`swarm_lib.active_zones`):
файлы её открытых PR (`Closes`, маркер `swarm:pr`, `Refs`, оба репозитория), без PR — объявленная;
PR не прочитаны — объявленная зона плюс известные файлы PR.

Коды возврата: 0 — успех, 2 — ошибка, 3 — проиграл гонку/занято, 4 — запрещено политикой.

Решения, которых нет в спецификации:
- Держатель клейма — участник (`handle`); запись меняет только сессия-владелец (см. «Версия владения»).
  Повторный `claim`
  своей сессией идемпотентен (код 0, `result: already_held`). `claim` того же handle из
  другой сессии при живом клейме — код 4 с подсказкой `use heartbeat`.
- `heartbeat` того же handle с другим `--session` — возобновление (`kind:"resume"`,
  `from_session`): в любом состоянии клейма, если возраст последнего коммита клейма
  >= `claim.resume_min_age_minutes` ИЛИ совпадает `machine`; иначе код 4,
  `reason: live_session_other_machine`.
  Версия владения: `epoch` (счётчик передач; нет поля = 1), `superseded` (вытесненные сессии),
  `from_session`, `handoff_reason`. Вытесненная сессия не получает задачу обратно ни `heartbeat`
  (`reason: session_superseded`), ни `release`. `release` и `heartbeat` меняют запись только
  от сессии-владельца: `release` берёт сессию из `--session` либо `session_id` лога
  (`--session-log` / `PIG_SESSION_LOG`); без неё — код 4, `reason: session_required` (fail-closed).
  Записи без новых полей читаются совместимо. Переходный эффект: у старых записей известна только
  одна предыдущая сессия (`from_session`), более ранние вытесненные сессии они не помнят.
  `epoch` пишется для диагностики и НЕ сверяется: защита держится на уникальности `session_id`
  (id не секрет: подставить чужой — обход, тулза от него не защищает, подсказки его не советуют).
  Надгробие хранит `epoch`/`superseded`; `claim` того же holder поверх надгробия продолжает историю
  (`epoch+1`) и отклоняет вытесненную сессию (код 4); снявшую сессию он запоминает в
  `prior_release_sessions`: она не возобновляет клейм `heartbeat` (код 4, до проверки машины и возраста),
  но явный `claim` на свободном клейме ей доступен. `release` поверх надгробия проходит только от
  сессии, снявшей клейм (повтор), и того же holder; без сессии, от чужой или вытесненной — код 4,
  метки не трогаются. Клейм другого участника поверх надгробия начинает историю заново.
  Ограничение: `checkpoint` без `--session` и без лога проходит как раньше (меняет только комментарий).
- `takeover` собственного клейма (тот же handle) отклоняется (код 4, подсказка: heartbeat).
- `claim` проверяет состояние issue: `kind=claim` — только `status:ready`; `kind=revision` —
  только `status:in-review`; `lock`-задачи — при любом статусе; `needs-human`,
  `status:blocked`, закрытые, PR — код 4. `status:ready` + `partial-delivery`: доработка закреплена
  за автором PR с `Refs` на `claim.revision_takeover_hours` после слияния — другим код 4,
  `reason: partial_revision_reserved` (лента issue не прочитана — код 2).
- `release` без ref клейма: код 0, `result: no_claim`, метки всё равно выставляются (сессия не нужна).
- `checkpoint`: учитываются только комментарии, начинающиеся с маркера, от участника из
  `participants`, у которого `marker.holder == автор`. Публикация без клейма — только
  последним держателем или автором PR задачи.
- Флаг `--session-log <путь>` (приоритет над `PIG_SESSION_LOG`) — куда писать события.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import os
import platform
import re
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarm_lib as lib  # noqa: E402
from swarm_lib import GitHub, GitHubError  # noqa: E402

EXIT_OK, EXIT_ERROR, EXIT_LOST, EXIT_DENIED = 0, 2, 3, 4
MESSAGE_PREFIX = lib.CLAIM_MESSAGE_PREFIX
ZONE_REF = "zones"
ZONE_RETRIES = 3
STATUS_LABELS = ("status:ready", "status:blocked", "status:claimed", "status:in-review")
TAKEOVER_REASONS = ("blocking", "no-ready")
LATEST_BRANCH_RE = re.compile(r"Ветка / `HEAD` SHA:\*\*\s*`([^`]+)`\s*@\s*`([0-9a-fA-F]{7,40})`")
CLAIM_KEYS = ("issue", "task_id", "holder", "letter", "session", "machine", "vendor", "kind", "repo", "branch", "at")
DENIAL_HINTS = {
    "session_required": "передай --session-log <LOG> своей сессии (или --session <свой session_id>)",
    "not_session_owner": "клейм у другой твоей сессии: сначала heartbeat своей сессией (возобновление), "
                         "потом release; чужой session_id в --session не подставляй",
    "session_superseded": "задачу продолжает другая сессия: не трогай, в отчёт; "
                          "чужой session_id в --session не подставляй",
}
CLOSES_RE = r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+(?:[\w.-]+/[\w.-]+)?#(\d+)\b"


# --------------------------------------------------------------------------- чистая логика

def claim_state(age_hours: float, lease_hours: float, unconditional_hours: float) -> str:
    """`fresh` (< lease), `stale` (≥ lease, < unconditional), `expired` (≥ unconditional)."""
    if age_hours < lease_hours:
        return "fresh"
    if age_hours < unconditional_hours:
        return "stale"
    return "expired"


def takeover_decision(state: str, reason: str | None, is_own: bool) -> tuple[bool, str]:
    """Можно ли перехватить клейм. Возвращает `(разрешено, причина)`."""
    if is_own:
        return False, "own claim: use heartbeat"
    if state == "expired":
        return True, "expired"
    if state == "stale":
        if reason in TAKEOVER_REASONS:
            return True, f"stale+{reason}"
        return False, "stale claim needs --reason blocking|no-ready"
    return False, "claim is fresh"


def resume_decision(age_minutes: float, claim_machine: str | None, machine: str | None,
                    min_age_minutes: float) -> tuple[bool, str]:
    """Возобновление клейма другой сессией того же участника."""
    if age_minutes >= min_age_minutes:
        return True, "idle"
    if claim_machine and machine and claim_machine == machine:
        return True, "same_machine"
    return False, "live_session_other_machine"


render_claim_message = lib.render_claim_message
parse_claim_message = lib.parse_claim_message


def claim_epoch(claim: dict) -> int:
    """Версия владения; у старых записей поля нет — считаем 1."""
    try:
        return max(1, int(claim.get("epoch") or 1))
    except (TypeError, ValueError):
        return 1


def superseded_sessions(claim: dict) -> list[str]:
    """Вытесненные сессии: явный список + `from_session` старых записей возобновления."""
    out: list[str] = []
    raw = claim.get("superseded")
    for s in (raw if isinstance(raw, list) else []) + [claim.get("from_session")]:
        if isinstance(s, str) and s and s not in out:
            out.append(s)
    return out


def prior_release_sessions(claim: dict) -> list[str]:
    """Сессии того же holder, чьи клеймы сняты (`release`) до нового `claim` поверх надгробия.

    Они не возобновляют клейм через `heartbeat` (код 4), но явный `claim` на свободном клейме им доступен
    (служебные замки берут и снимают разные сессии)."""
    raw = claim.get("prior_release_sessions")
    out: list[str] = []
    for s in raw if isinstance(raw, list) else []:
        if isinstance(s, str) and s and s not in out:
            out.append(s)
    return out


def session_denial(claim: dict, session: str | None) -> tuple[str, str] | None:
    """`(reason, текст)`, если `session` не вправе менять запись; None — владелец."""
    if not session:
        return "session_required", "не определена сессия: передай --session или --session-log с session_id"
    if session == claim.get("session"):
        return None
    if session in superseded_sessions(claim):
        return "session_superseded", f"сессия `{session}` вытеснена (владение передано `{claim.get('session')}`)"
    return "not_session_owner", f"клейм принадлежит сессии `{claim.get('session')}`, а не `{session}`"


def resolve_session(ctx: "Ctx", a: argparse.Namespace) -> str | None:
    """`--session`, иначе `session_id` из лога сессии (`--session-log` / `PIG_SESSION_LOG`)."""
    explicit = getattr(a, "session", None)
    if explicit:
        return explicit
    path = ctx.session_log or os.environ.get(lib.SESSION_LOG_ENV)
    if not path:
        return None
    try:
        sid = json.loads(Path(path).read_text(encoding="utf-8")).get("session_id")
    except (OSError, ValueError, AttributeError):
        return None
    return sid if isinstance(sid, str) and sid else None


def is_own_claim(claim: dict, handle: str, session: str | None) -> bool:
    return claim.get("holder") == handle and claim.get("session") == session


def issue_state_denial(labels: list[str], kind: str) -> str | None:
    """Причина отказа `claim` по меткам issue или None."""
    if "needs-human" in labels:
        return "задача needs-human: её берёт человек"
    if "lock" in labels:
        return None
    if "status:blocked" in labels:
        return "задача status:blocked (зависимости не закрыты)"
    want = "status:ready" if kind == "claim" else "status:in-review"
    if want not in labels:
        return f"claim kind={kind} требует {want}; сейчас: {', '.join(l for l in labels if l.startswith('status:')) or 'нет status:*'}"
    return None


# --------------------------------------------------------------------------- работа с GitHub

class Ctx:
    def __init__(self, gh: Any, cfg: dict, repo: str, args: argparse.Namespace) -> None:
        self.gh, self.cfg, self.repo, self.args = gh, cfg, repo, args
        c = cfg["claim"]
        self.lease = float(c["lease_hours"])
        self.unconditional = float(c["takeover_unconditional_hours"])
        self.grace_minutes = float(c.get("reap_grace_minutes", 10))
        self.resume_min_age_minutes = float(c.get("resume_min_age_minutes", 30))
        self.prefix = c["ref_prefix"]  # refs/heads/claim/
        self.branch = cfg.get("default_branch", "main")
        self.participants = cfg.get("participants", {})
        self.cfg = cfg
        self.session_log = getattr(args, "session_log", None)

    def ref_name(self, issue: int | str) -> str:
        return f"{self.prefix}{issue}"

    def api(self, method: str, path: str, fields: dict | None = None, paginate: bool = False):
        return self.gh.api(method, f"repos/{self.repo}/{path}", fields, paginate)

    def ref_path(self, issue: int | str) -> str:
        return self.ref_name(issue)[len("refs/"):]


class Outcome(Exception):
    """Досрочный выход команды с кодом возврата и JSON-ответом."""

    def __init__(self, code: int, result: dict) -> None:
        super().__init__(result.get("error", ""))
        self.code, self.result = code, result


def fail(code: int, error: str, **extra: Any) -> Outcome:
    return Outcome(code, {"ok": False, "error": error, **extra})


def read_commit(ctx: Ctx, sha: str) -> dict:
    status, data, _ = ctx.api("GET", f"git/commits/{sha}")
    if status != 200:
        raise fail(EXIT_ERROR, f"не прочитан коммит {sha}: HTTP {status}")
    return data


def ref_sha(ctx: Ctx, issue: int | str) -> str | None:
    """sha, на который указывает ref клейма, или None, если ref нет."""
    status, ref, _ = ctx.api("GET", f"git/ref/{ctx.ref_path(issue)}")
    if status == 404:
        return None
    if status != 200:
        raise fail(EXIT_ERROR, f"не прочитан ref клейма: HTTP {status}")
    return ref["object"]["sha"]


def read_raw(ctx: Ctx, issue: int, sha_hint: str | None = None) -> dict | None:
    """Содержимое ref клейма, включая надгробие (`tombstone: True`), или None, если ref нет."""
    sha = sha_hint if sha_hint is not None else ref_sha(ctx, issue)
    if sha is None:
        return None
    commit = read_commit(ctx, sha)
    data = parse_claim_message(commit.get("message"))
    if data is None:
        data = {"issue": issue, "holder": None, "kind": "unknown"}
    committed = lib.parse_iso(commit["committer"]["date"])
    age = max(0.0, (ctx.gh.now() - committed).total_seconds() / 3600.0)
    out = dict(data)
    out.update({"sha": sha, "committed_at": lib.iso(committed), "age_hours": round(age, 4),
                "age_minutes": round(age * 60.0, 2), "state": claim_state(age, ctx.lease, ctx.unconditional),
                "tombstone": lib.is_tombstone(data)})
    return out


def read_claim(ctx: Ctx, issue: int, sha_hint: str | None = None) -> dict | None:
    """Текущий живой клейм issue или None (ref нет либо на нём надгробие)."""
    raw = read_raw(ctx, issue, sha_hint)
    if raw is None or raw["tombstone"]:
        return None
    return raw


def public_claim(claim: dict) -> dict:
    keys = ("issue", "task_id", "holder", "letter", "session", "from_session", "machine", "vendor", "kind",
            "repo", "branch", "at", "committed_at", "age_hours", "state", "sha", "epoch", "superseded",
            "handoff_reason", "prior_release_sessions", "zone_pending")
    return {k: claim[k] for k in keys if k in claim}


def try_read_issue(ctx: Ctx, number: int) -> tuple[int, dict | None]:
    status, issue, _ = ctx.api("GET", f"issues/{number}")
    return status, (issue if status == 200 else None)


def read_issue(ctx: Ctx, number: int) -> dict:
    status, issue = try_read_issue(ctx, number)
    if status == 404:
        raise fail(EXIT_ERROR, f"issue #{number} не найден в {ctx.repo}")
    if issue is None:
        raise fail(EXIT_ERROR, f"issue #{number}: HTTP {status}")
    return issue


def main_tree_sha(ctx: Ctx) -> str:
    status, ref, _ = ctx.api("GET", f"git/ref/heads/{ctx.branch}")
    if status != 200:
        raise fail(EXIT_ERROR, f"нет ветки {ctx.branch} в {ctx.repo}: HTTP {status}")
    return read_commit(ctx, ref["object"]["sha"])["tree"]["sha"]


def create_commit(ctx: Ctx, data: dict, parents: list[str], tree: str | None = None) -> str:
    tree = tree or main_tree_sha(ctx)
    status, commit, _ = ctx.api("POST", "git/commits", {
        "message": render_claim_message(data), "tree": tree, "parents": parents})
    if status != 201:
        raise fail(EXIT_ERROR, f"не создан коммит клейма: HTTP {status}")
    return commit["sha"]


def _message(data: Any) -> str:
    return str(data.get("message", "")) if isinstance(data, dict) else ""


def verify_own_write(ctx: Ctx, issue: int | str, sha: str) -> bool:
    """После 5xx/обрыва: указывает ли ref на наш коммит (операция всё же выполнена)."""
    try:
        return ref_sha(ctx, issue) == sha
    except (Outcome, GitHubError):
        return False


def cas_update(ctx: Ctx, issue: int | str, sha: str) -> str:
    """CAS-PATCH ref (force=false). `won` / `lost`; иная ошибка — Outcome(2)."""
    try:
        status, data, _ = ctx.api("PATCH", f"git/refs/{ctx.ref_path(issue)}", {"sha": sha, "force": False})
    except GitHubError:
        status, data = 0, None
    if status == 200:
        return "won"
    if status == 422:
        if "does not exist" in _message(data).lower() and "object" in _message(data).lower():
            raise fail(EXIT_ERROR, f"PATCH ref: {_message(data)}")
        return "lost"
    if verify_own_write(ctx, issue, sha):
        return "won"
    raise fail(EXIT_ERROR, f"PATCH ref: HTTP {status}")


def create_ref(ctx: Ctx, issue: int | str, sha: str) -> str:
    """POST ref. `won` / `lost`; 422 «Object does not exist» и сбои — Outcome(2)."""
    try:
        status, data, _ = ctx.api("POST", "git/refs", {"ref": ctx.ref_name(issue), "sha": sha})
    except GitHubError:
        status, data = 0, None
    if status == 201:
        return "won"
    if status == 422:
        msg = _message(data).lower()
        if "object does not exist" in msg:
            raise fail(EXIT_ERROR, f"POST ref: {_message(data)}")
        return "lost"
    if verify_own_write(ctx, issue, sha):  # 5xx/обрыв, но ref создан нами
        return "won"
    raise fail(EXIT_ERROR, f"POST ref: HTTP {status}")


def apply_ops(ctx: Ctx, ops: list[tuple]) -> list[str]:
    """Выполнить операции зеркала `(method, path, fields, допустимые_статусы)`; вернуть ошибки."""
    errors: list[str] = []
    for method, path, fields, allowed in ops:
        try:
            status, _, _ = ctx.api(method, path, fields)
        except GitHubError as exc:
            errors.append(f"{method} {path}: {exc}")
            continue
        if not (200 <= status < 300) and status not in allowed:
            errors.append(f"{method} {path}: HTTP {status}")
    return errors


def label_remove(ctx: Ctx, issue: int, name: str) -> tuple:
    from urllib.parse import quote
    return ("DELETE", f"issues/{issue}/labels/{quote(name, safe='')}", None, (404,))


def label_add(issue: int, *names: str) -> tuple:
    return ("POST", f"issues/{issue}/labels", {"labels": list(names)}, ())


def claimed_ops(ctx: Ctx, issue: int, handle: str, drop_assignee: str | None = None) -> list[tuple]:
    ops = [label_remove(ctx, issue, n) for n in ("status:ready", "status:in-review", "claim:stale")]
    ops.append(label_add(issue, "status:claimed"))
    if drop_assignee and drop_assignee != handle:
        ops.append(("DELETE", f"issues/{issue}/assignees", {"assignees": [drop_assignee]}, ()))
    ops.append(("POST", f"issues/{issue}/assignees", {"assignees": [handle]}, ()))
    return ops


def comment_op(issue: int, body: str) -> tuple:
    return ("POST", f"issues/{issue}/comments", {"body": body}, ())


def claim_comment(claim: dict, line: str) -> str:
    payload = {k: claim[k] for k in CLAIM_KEYS if k in claim}
    return f"{lib.render_marker('claim', payload)}\n{line}"


def issue_comments(ctx: Ctx, issue: int) -> list[dict]:
    status, comments, _ = ctx.api("GET", f"issues/{issue}/comments", None, True)
    if status != 200 or not isinstance(comments, list):
        return []
    return comments


def comment_login(comment: dict) -> str | None:
    user = comment.get("user")
    return user.get("login") if isinstance(user, dict) else None


def comment_marker(ctx: Ctx, comment: dict, name: str) -> dict | None:
    """Маркер комментария: только в первой строке, комментарий начинается с маркера, автор —
    участник из конфига, а `marker.holder` совпадает с автором."""
    body = comment.get("body") or ""
    if not re.match(r"\A\s*<!--\s*swarm:" + re.escape(name) + r"\s", body):
        return None
    marker = lib.parse_marker(body, name, "first", "first")
    if marker is None:
        return None
    login = comment_login(comment)
    if not login or login not in ctx.participants or marker.get("holder") != login:
        return None
    return marker


def latest_checkpoint(ctx: Ctx, issue: int) -> dict | None:
    for comment in reversed(issue_comments(ctx, issue)):
        marker = comment_marker(ctx, comment, "checkpoint")
        if marker is not None:
            return {"marker": marker, "comment_id": comment.get("id"), "url": comment.get("html_url"),
                    "body": comment.get("body", "")}
    return None


def last_claim_comment(ctx: Ctx, issue: int) -> dict | None:
    for comment in reversed(issue_comments(ctx, issue)):
        marker = comment_marker(ctx, comment, "claim")
        if marker is not None:
            return {"marker": marker, "created_at": comment.get("created_at")}
    return None


def pr_authors_for_issue(ctx: Ctx, issue: int) -> set[str]:
    """Авторы PR (в репозиториях роя), которые закрывают задачу `issue` очереди."""
    authors: set[str] = set()
    repos = {ctx.repo, *ctx.cfg.get("repos", {}).values()}
    for repo in sorted(repos):
        try:
            status, prs, _ = ctx.gh.api("GET", f"repos/{repo}/pulls", {"state": "all", "per_page": 100})
        except GitHubError:
            continue
        if status != 200 or not isinstance(prs, list):
            continue
        for pr in prs:
            numbers = {int(n) for n in re.findall(CLOSES_RE, pr.get("body") or "")}
            if issue in numbers and isinstance(pr.get("user"), dict) and pr["user"].get("login"):
                authors.add(pr["user"]["login"])
    return authors


def event_for(ctx: Ctx, type_: str, issue: int, claim: dict | None, a: argparse.Namespace,
              details: dict | None = None) -> dict:
    return lib.make_event(type_, ctx.repo, issue, (claim or {}).get("task_id"),
                          getattr(a, "handle", None) or "swarm", getattr(a, "machine", None),
                          details, at=lib.iso(ctx.gh.now()))


def emit(ctx: Ctx, event: dict | None) -> None:
    if event is not None:
        lib.emit_event(event, ctx.session_log)


def finish(ctx: Ctx, result: dict, mirror_errors: list[str], event: dict | None) -> tuple[int, dict]:
    result["ok"] = True
    result["mirror"] = "failed" if mirror_errors else "ok"
    if mirror_errors:
        result["mirror_errors"] = mirror_errors
    emit(ctx, event)
    return EXIT_OK, result


# --------------------------------------------------------------------------- команды

def claim_payload(ctx: Ctx, a: argparse.Namespace, task_meta: dict | None, kind: str) -> dict:
    letter = lib.normalize_letter(a.letter, ctx.cfg) or ctx.participants.get(a.handle)
    return {
        "issue": a.issue, "task_id": (task_meta or {}).get("id"), "holder": a.handle, "letter": letter,
        "session": a.session, "machine": a.machine, "vendor": a.vendor, "kind": kind,
        "repo": (task_meta or {}).get("repo") or "development", "branch": a.branch,
        "at": lib.iso(ctx.gh.now()), "epoch": 1, "superseded": [],
    }


def lost_claim(ctx: Ctx, a: argparse.Namespace, payload: dict, stage: str, current: dict | None) -> Outcome:
    """Проигрыш гонки: событие `claim` с `details.result="lost"` и код 3."""
    emit(ctx, event_for(ctx, "claim", a.issue, payload, a,
                        {"result": "lost", "stage": stage, "kind": a.kind,
                         "holder": (current or {}).get("holder")}))
    return fail(EXIT_LOST, "задача уже занята", issue=a.issue,
                claim=public_claim(current) if current else None)


def swarm_repos(ctx: Ctx) -> list[str]:
    """Репозитории роя: очередь и `repos` конфига (PR задачи бывают в обоих)."""
    return list(dict.fromkeys([ctx.repo, *ctx.cfg.get("repos", {}).values()]))


def check_zone(ctx: Ctx, issue: dict, meta: dict) -> None:
    """Зона кандидата против активных зон задач в работе — та же логика, что у `swarm_queue.py next`
    (`lib.active_zone_conflict`): у задачи с открытым PR (оба репозитория) зона — файлы PR, без PR —
    объявленная. Список PR не прочитан или файлы PR не прочитаны — объявленная зона плюс известное."""
    if not lib.zone_can_block(lib.task_files(meta), ctx.cfg):
        return  # ни несливаемых файлов, ни `ext:` — блокировать нечего
    refs = dict(lib.claim_refs(ctx.gh, ctx.repo, ctx.prefix))
    status, active_issues, _ = ctx.api("GET", "issues", {"state": "open"}, paginate=True)
    if status != 200 or not isinstance(active_issues, list):
        raise fail(EXIT_ERROR, f"не прочитан список открытых задач для проверки зон: HTTP {status}")
    blockers: list[tuple[dict, list[str], dict | None]] = []
    for active in active_issues:
        number = active["number"]
        if number == issue["number"] or "pull_request" in active:
            continue
        labels = lib.label_names(active)
        blocker = read_claim(ctx, number, refs[number]) if number in refs else None
        if blocker is None and not {"status:claimed", "status:in-review"}.intersection(labels):
            continue
        blockers.append((active, labels, blocker))
    if not blockers:
        return
    prs, complete = lib.issue_open_prs(ctx.gh, swarm_repos(ctx), ctx.repo,
                                       {active["number"] for active, _, _ in blockers})
    for active, labels, blocker in blockers:
        number = active["number"]
        conflict = lib.active_zone_conflict(
            ctx.cfg, meta, lib.label_names(issue), lib.parse_task_meta(active.get("body")) or {}, labels,
            prs.get(number) or [], complete)
        if not conflict:
            continue
        holder = (blocker or {}).get("holder")
        conflict.update(issue=number, holder=holder)
        raise fail(EXIT_LOST, f"зона файлов пересекается с задачей #{number} ({holder or 'держатель неизвестен'}): "
                              f"{conflict['candidate_path']} и {conflict['active_path']}",
                   issue=issue["number"], reason="file_zone_conflict", file_zone_conflict=conflict)


def check_revision_reserve(ctx: Ctx, a: argparse.Namespace, issue: dict) -> None:
    """Доработка частичной поставки закреплена за автором PR `claim.revision_takeover_hours` после слияния
    (`lib.revision_reserve`, та же проверка у `swarm_queue.py next`: `partial_revision_reserved`)."""
    labels = lib.label_names(issue)
    if lib.PARTIAL_LABEL not in labels or "status:ready" not in labels:
        return
    try:
        status, timeline, _ = ctx.api("GET", f"issues/{a.issue}/timeline", None, paginate=True)
    except GitHubError as exc:
        raise fail(EXIT_ERROR, f"не прочитана лента #{a.issue} для проверки резерва доработки: {exc}",
                   issue=a.issue) from exc
    if status != 200 or not isinstance(timeline, list):
        raise fail(EXIT_ERROR, f"не прочитана лента #{a.issue} для проверки резерва доработки: HTTP {status}",
                   issue=a.issue)
    hours = float(ctx.cfg.get("claim", {}).get("revision_takeover_hours", 24))
    merged = lib.latest_merged_pr(timeline, a.issue, ctx.repo)
    author = lib.revision_reserve(labels, merged, a.issue, ctx.repo, ctx.gh.now(), hours)
    if author and author != a.handle:
        raise fail(EXIT_DENIED, f"доработка #{a.issue} закреплена за автором частичной поставки `{author}` "
                                f"на {hours:g} ч после слияния {merged['repo']}#{merged['number']}",
                   issue=a.issue, reason="partial_revision_reserved", reserved_for=author,
                   pr=f"{merged['repo']}#{merged['number']}", merged_at=merged.get("merged_at"))


def reserve_claim(ctx: Ctx, issue: int, payload: dict, raw: dict | None) -> tuple[str, str]:
    sha = create_commit(ctx, payload, [raw["sha"]] if raw else [])
    outcome = cas_update(ctx, issue, sha) if raw else create_ref(ctx, issue, sha)
    return sha, outcome


def admit_zone(ctx: Ctx, a: argparse.Namespace, issue: dict, meta: dict,
               payload: dict, raw: dict | None) -> tuple[str, str]:
    # Read the generation before scanning, then publish the numbered ref before advancing it.
    # An overlapping attempt either sees this ref or competes for the same generation.
    pending = raw if raw and raw.get("zone_pending") and is_own_claim(raw, a.handle, a.session) else None
    try:
        for _ in range(ZONE_RETRIES):
            generation = ref_sha(ctx, ZONE_REF)
            check_zone(ctx, issue, meta)
            if pending is None:
                sha, outcome = reserve_claim(ctx, a.issue, {**payload, "zone_pending": True}, raw)
                if outcome == "lost":
                    return sha, outcome
                pending = {**payload, "sha": sha}
            token = create_commit(ctx, {"kind": "zone_admission", "claim_sha": pending["sha"]},
                                  [generation] if generation else [])
            outcome = cas_update(ctx, ZONE_REF, token) if generation else create_ref(ctx, ZONE_REF, token)
            if outcome == "won":
                return renew(ctx, a.issue, pending, payload, payload["kind"]), "won"
        raise fail(EXIT_LOST, "зоны изменились одновременно с захватом: повтори claim", issue=a.issue,
                   reason="zone_admission_race")
    except (Outcome, GitHubError):
        if pending is not None and ref_sha(ctx, a.issue) == pending["sha"]:
            # The provisional claim never touched the issue mirror.
            tomb = {**base_data(pending), "at": lib.iso(ctx.gh.now()),
                    "released_by": a.handle}
            renew(ctx, a.issue, pending, tomb, lib.KIND_RELEASED)
        raise


def cmd_claim(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    try:
        frozen, reason = lib.slicing_frozen(ctx.cfg)
    except ValueError as exc:
        raise fail(EXIT_ERROR, str(exc)) from exc
    issue = read_issue(ctx, a.issue)
    if "pull_request" in issue:
        raise fail(EXIT_DENIED, f"#{a.issue} — это PR, а не задача")
    if issue.get("state") != "open":
        raise fail(EXIT_DENIED, f"issue #{a.issue} закрыт")
    meta = lib.parse_task_meta(issue.get("body")) or {}
    if frozen and lib.is_slice_lock_issue(issue, meta):
        raise fail(EXIT_DENIED, f"нарезка очереди заморожена{': ' + reason if reason else ''}",
                   issue=a.issue, reason="slicing_frozen")
    if "lock" not in lib.label_names(issue):
        if "deps" in meta:
            raise fail(EXIT_DENIED, "swarm:task: перенесите зависимости из `deps` в `depends_on`",
                       issue=a.issue, reason="invalid_task_marker", fields=["deps"])
        missing = []
        if not isinstance(meta.get("id"), str) or not meta["id"].strip():
            missing.append("id")
        files = meta.get("files")
        if not isinstance(files, list) or not files or any(not isinstance(f, str) or not f.strip() for f in files):
            missing.append("files")
        if missing:
            raise fail(EXIT_DENIED, "invalid swarm:task: required non-empty fields: " + ", ".join(missing),
                       issue=a.issue, reason="invalid_task_marker", fields=missing)
    zoned = bool(lib.task_files(meta))
    payload = claim_payload(ctx, a, meta, a.kind)
    raw = read_raw(ctx, a.issue)
    existing = None if raw is None or raw["tombstone"] else raw
    if existing is not None and existing.get("holder") != a.handle:
        raise lost_claim(ctx, a, payload, "precheck", existing)
    if existing is not None and not is_own_claim(existing, a.handle, a.session):
        raise fail(EXIT_DENIED, "клейм этого участника уже есть (другая сессия): use heartbeat "
                                "(продолжить свою задачу — `heartbeat --session <новая>`)",
                   issue=a.issue, hint="use heartbeat", claim=public_claim(existing))
    if existing is None and raw is not None and raw.get("holder") == a.handle:  # история владения того же holder
        if a.session in superseded_sessions(raw):
            raise fail(EXIT_DENIED, f"сессия `{a.session}` вытеснена, клейм снят сессией `{raw.get('session')}`",
                       issue=a.issue, reason="session_superseded", claim=public_claim(raw),
                       hint=DENIAL_HINTS["session_superseded"])
        payload["epoch"] = claim_epoch(raw) + 1
        payload["superseded"] = superseded_sessions(raw)
        prior = prior_release_sessions(raw) + [raw.get("session")]  # снявшая сессия не возобновит клейм
        payload["prior_release_sessions"] = [s for i, s in enumerate(prior)
                                             if isinstance(s, str) and s and s != a.session and s not in prior[:i]]
    if existing is None:
        denial = issue_state_denial(lib.label_names(issue), a.kind)
        if denial:
            raise fail(EXIT_DENIED, denial, issue=a.issue)
        check_revision_reserve(ctx, a, issue)
    pending = existing is not None and existing.get("zone_pending")
    if pending:
        zoned = True
        payload.update(ownership(existing))
    if a.dry_run:
        if zoned and (existing is None or pending):
            check_zone(ctx, issue, meta)
        return EXIT_OK, {"ok": True, "dry_run": True, "issue": a.issue,
                         "result": "would_renew" if existing and not pending else "would_claim", "claim": payload}

    if existing is not None and not pending:  # идемпотентный повтор: продлить срок, дозаписать зеркало без комментария
        payload.update(ownership(existing))
        sha = create_commit(ctx, {**payload, "kind": "heartbeat"}, [existing["sha"]])
        if cas_update(ctx, a.issue, sha) == "lost":
            raise fail(EXIT_LOST, "клейм изменился во время продления", issue=a.issue)
        errors = apply_ops(ctx, claimed_ops(ctx, a.issue, a.handle))
        return finish(ctx, {"issue": a.issue, "result": "already_held", "claim": payload}, errors,
                      event_for(ctx, "heartbeat", a.issue, payload, a, {"via": "claim"}))

    if zoned:
        sha, outcome = admit_zone(ctx, a, issue, meta, payload, raw)
    else:
        sha, outcome = reserve_claim(ctx, a.issue, payload, raw)
    if outcome == "lost":
        raise lost_claim(ctx, a, payload, "cas", read_claim(ctx, a.issue))
    ops = claimed_ops(ctx, a.issue, a.handle)
    line = f"Задачу взял `{a.handle}` ({a.machine}, сессия `{a.session}`), ветка `{a.branch or '—'}`."
    ops.append(comment_op(a.issue, claim_comment(payload, line)))
    errors = apply_ops(ctx, ops)
    return finish(ctx, {"issue": a.issue, "result": "claimed", "claim": payload, "sha": sha}, errors,
                  event_for(ctx, "claim", a.issue, payload, a,
                            {"kind": a.kind, "branch": a.branch, "result": "won"}))


def renew(ctx: Ctx, issue: int, claim: dict, new_data: dict, kind: str) -> str:
    """CAS-обновление ref: новый коммит с родителем = текущему, PATCH force=false."""
    sha = create_commit(ctx, {**new_data, "kind": kind}, [claim["sha"]])
    if cas_update(ctx, issue, sha) == "lost":
        raise fail(EXIT_LOST, "клейм изменён другим участником (проиграл гонку)", issue=issue)
    return sha


def require_claim(ctx: Ctx, issue: int) -> dict:
    claim = read_claim(ctx, issue)
    if claim is None:
        raise fail(EXIT_DENIED, "клейма нет", issue=issue)
    return claim


def base_data(claim: dict) -> dict:
    return {**{k: claim.get(k) for k in CLAIM_KEYS}, **ownership(claim)}


def ownership(claim: dict) -> dict:
    return {"epoch": claim_epoch(claim), "superseded": superseded_sessions(claim),
            "prior_release_sessions": prior_release_sessions(claim)}


def cmd_heartbeat(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    claim = require_claim(ctx, a.issue)
    if claim.get("holder") != a.handle:
        raise fail(EXIT_DENIED, "клейм принадлежит другому держателю", issue=a.issue, claim=public_claim(claim))
    if claim.get("zone_pending"):
        raise fail(EXIT_DENIED, "резервирование зоны не подтверждено: повтори claim или выполни release",
                   issue=a.issue, reason="zone_admission_pending")
    resume = claim.get("session") != a.session
    if resume:
        if a.session in superseded_sessions(claim):
            _, text = session_denial(claim, a.session)
            raise fail(EXIT_DENIED, text, issue=a.issue, reason="session_superseded", claim=public_claim(claim),
                       hint=DENIAL_HINTS["session_superseded"])
        if a.session in prior_release_sessions(claim):  # до проверки машины и возраста
            raise fail(EXIT_DENIED, f"сессия `{a.session}` сняла клейм, задачу заново взяла сессия "
                                    f"`{claim.get('session')}`: возобновление запрещено", issue=a.issue,
                       reason="session_superseded", claim=public_claim(claim),
                       hint=DENIAL_HINTS["session_superseded"])
        ok, why = resume_decision(claim["age_minutes"], claim.get("machine"), a.machine,
                                  ctx.resume_min_age_minutes)
        if not ok:
            raise fail(EXIT_DENIED, "у клейма живая сессия на другой машине: возобновить можно после "
                                    f"{ctx.resume_min_age_minutes:g} мин простоя", issue=a.issue,
                       reason=why, claim=public_claim(claim))
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "issue": a.issue,
                         "result": "would_resume" if resume else "would_heartbeat", "claim": public_claim(claim)}
    data = base_data(claim)
    data["at"] = lib.iso(ctx.gh.now())
    if resume:
        old = claim.get("session")
        data.update({"session": a.session, "machine": a.machine, "from_session": old, "handoff_reason": why,
                     "epoch": claim_epoch(claim) + 1,
                     "superseded": [s for s in superseded_sessions(claim) + ([old] if old else [])
                                    if s != a.session]})
    kind = "resume" if resume else "heartbeat"
    sha = renew(ctx, a.issue, claim, data, kind)
    errors = apply_ops(ctx, [label_remove(ctx, a.issue, "claim:stale")])
    data["kind"] = kind
    details = ({"resume": True, "from_session": claim.get("session"), "reason": why, "epoch": data["epoch"]}
               if resume else None)
    return finish(ctx, {"issue": a.issue, "result": kind, "claim": data, "sha": sha}, errors,
                  event_for(ctx, "heartbeat", a.issue, data, a, details))


def cmd_takeover(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    claim = require_claim(ctx, a.issue)
    allowed, why = takeover_decision(claim["state"], a.reason, claim.get("holder") == a.handle)
    if not allowed:
        raise fail(EXIT_DENIED, f"перехват запрещён: {why}", issue=a.issue, claim=public_claim(claim))
    issue = read_issue(ctx, a.issue)
    if issue.get("state") != "open":
        raise fail(EXIT_DENIED, f"issue #{a.issue} закрыт")
    meta = lib.parse_task_meta(issue.get("body"))
    payload = claim_payload(ctx, a, meta, "takeover")
    payload["from"] = claim.get("holder")
    old = claim.get("session")
    payload["epoch"] = claim_epoch(claim) + 1
    payload["superseded"] = [s for s in superseded_sessions(claim) + ([old] if old else []) if s != a.session]
    if lib.task_files(meta or {}) and (a.dry_run or not claim.get("zone_pending")):
        check_zone(ctx, issue, meta)
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "issue": a.issue, "result": "would_takeover",
                         "reason": why, "claim": payload, "previous": public_claim(claim)}
    if claim.get("zone_pending"):
        sha, outcome = admit_zone(ctx, a, issue, meta or {}, payload, claim)
        if outcome == "lost":
            raise fail(EXIT_LOST, "клейм изменился во время резервирования зоны", issue=a.issue)
    else:
        sha = renew(ctx, a.issue, claim, payload, "takeover")
    checkpoint = latest_checkpoint(ctx, a.issue)
    line = (f"Клейм `{claim.get('holder')}` ({claim['state']}, {claim['age_hours']} ч) перехвачен "
            f"`{a.handle}` ({a.machine}), причина: {why}.")
    if checkpoint:
        line += f" Последний чекпоинт: {checkpoint.get('url')}"
    else:
        line += " Чекпоинтов нет."
    ops = claimed_ops(ctx, a.issue, a.handle, drop_assignee=claim.get("holder"))
    ops.append(comment_op(a.issue, claim_comment(payload, line)))
    errors = apply_ops(ctx, ops)
    return finish(ctx, {"issue": a.issue, "result": "taken_over", "reason": why, "claim": payload,
                        "previous": public_claim(claim), "sha": sha,
                        "checkpoint_url": (checkpoint or {}).get("url")}, errors,
                  event_for(ctx, "takeover", a.issue, payload, a,
                            {"from": claim.get("holder"), "state": claim["state"], "reason": why}))


def release_ops(ctx: Ctx, issue: int, to: str, holder: str | None) -> list[tuple]:
    ops = [label_remove(ctx, issue, n) for n in ("status:claimed", "claim:stale")]
    if to == "ready":
        ops += [label_remove(ctx, issue, "status:in-review"), label_add(issue, "status:ready")]
        if holder:
            ops.append(("DELETE", f"issues/{issue}/assignees", {"assignees": [holder]}, ()))
    elif to == "in-review":
        ops += [label_remove(ctx, issue, "status:ready"), label_add(issue, "status:in-review")]
    return ops


def cmd_release(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    raw = read_raw(ctx, a.issue)
    claim = None if raw is None or raw["tombstone"] else raw
    # Любой существующий ref (живой клейм или надгробие) меняет только сессия-владелец его holder:
    # иначе запоздалый release вернул бы задачу из ревью в очередь. Задача без ref — починка меток.
    if raw is not None and raw.get("holder") != a.handle:
        raise fail(EXIT_DENIED, "клейм принадлежит другому держателю" + ("" if claim else ": метки не трогаю"),
                   issue=a.issue, claim=public_claim(raw))
    session = resolve_session(ctx, a)
    if raw is not None:
        denial = session_denial(raw, session)
        if denial:
            text = denial[1] if claim else f"{denial[1]}; клейм уже снят: метки не трогаю"
            raise fail(EXIT_DENIED, text, issue=a.issue, reason=denial[0], claim=public_claim(raw),
                       hint=DENIAL_HINTS[denial[0]])
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "issue": a.issue, "to": a.to,
                         "result": "would_release" if claim else "would_fix_labels"}
    if claim is not None:
        tomb = {**base_data(claim), "kind": lib.KIND_RELEASED, "at": lib.iso(ctx.gh.now()), "to": a.to,
                "released_by": a.handle}
        sha = create_commit(ctx, tomb, [claim["sha"]])
        if cas_update(ctx, a.issue, sha) == "lost":  # клейм перехвачен/обновлён: метки не трогаем
            raise fail(EXIT_LOST, "клейм изменился во время снятия (перехвачен или обновлён)", issue=a.issue)
    errors = apply_ops(ctx, release_ops(ctx, a.issue, a.to, a.handle))
    return finish(ctx, {"issue": a.issue, "to": a.to, "result": "released" if claim else "no_claim"}, errors,
                  event_for(ctx, "release", a.issue, claim, a, {"to": a.to}))


def list_claims(ctx: Ctx, include_released: bool = False) -> list[dict]:
    """Живые клеймы; с `include_released` — и надгробия (`tombstone: True`), для `reap`."""
    try:
        refs = lib.claim_refs(ctx.gh, ctx.repo, ctx.prefix)
    except GitHubError as exc:
        raise fail(EXIT_ERROR, str(exc))
    claims = []
    for number, sha in refs:
        raw = read_raw(ctx, number, sha_hint=sha)
        if raw is None or (raw["tombstone"] and not include_released):
            continue
        raw["issue"] = number
        claims.append(raw)
    claims.sort(key=lambda c: c["issue"])
    return claims


def cmd_list(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    claims = list_claims(ctx)
    if a.handle:
        claims = [c for c in claims if c.get("holder") == a.handle]
    rows = [{"issue": c["issue"], "task_id": c.get("task_id"), "holder": c.get("holder"),
             "kind": c.get("kind"), "age_hours": c["age_hours"], "state": c["state"],
             "session": c.get("session"), "machine": c.get("machine")} for c in claims]
    return EXIT_OK, {"ok": True, "repo": ctx.repo, "claims": rows}


def fetch_issues(ctx: Ctx, label: str) -> list[dict]:
    status, items, _ = ctx.api("GET", "issues", {"state": "open", "labels": label}, True)
    if status != 200 or not isinstance(items, list):
        raise fail(EXIT_ERROR, f"список issues ({label}): HTTP {status}")
    return [i for i in items if "pull_request" not in i]


def _age_minutes(ctx: Ctx, iso_value: str | None) -> float | None:
    if not iso_value:
        return None
    try:
        return max(0.0, (ctx.gh.now() - lib.parse_iso(iso_value)).total_seconds() / 60.0)
    except ValueError:
        return None


def reap_recheck(ctx: Ctx, item: dict) -> str | None:
    """Перед изменением перечитать ref и issue; вернуть причину пропуска или None."""
    n = item["issue"]
    if ref_sha(ctx, n) != item["expect_sha"]:
        return "ref_changed"
    if item["action"] in ("delete_ref_missing_issue",):
        return None
    status, issue = try_read_issue(ctx, n)
    if issue is None:
        return None if status in (404, 410) else f"issue_http_{status}"
    labels = lib.label_names(issue)
    if item["action"] == "delete_ref_closed_issue":
        return "issue_reopened" if issue.get("state") == "open" else None
    if "status:in-review" in labels and item["action"] in ("repair_mirror", "return_to_ready"):
        return "in_review"
    if item["action"] == "return_to_ready" and "status:claimed" not in labels:
        return "labels_changed"
    return None


def cmd_reap(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    items: list[dict] = []  # {issue, action, expect_sha, ops, ...}
    skipped: list[dict] = []

    def add(n: int, action: str, expect_sha: str | None, ops: list[tuple], **extra: Any) -> None:
        items.append({"issue": n, "action": action, "expect_sha": expect_sha, "ops": ops, **extra})

    # 1) сначала issues с метками, 2) потом refs: ref, появившийся между ними, виден с меткой
    labeled: dict[int, dict] = {}
    for label in ("status:claimed", "claim:stale"):
        for issue in fetch_issues(ctx, label):
            labeled.setdefault(issue["number"], issue)
    claims = list_claims(ctx, include_released=True)
    ref_by_issue = {c["issue"]: c for c in claims}

    for c in claims:
        n = c["issue"]
        delete_ref = ("DELETE", f"git/refs/{ctx.ref_path(n)}", None, (404, 422))
        if n in labeled:
            status, issue = 200, labeled[n]
        else:
            status, issue = try_read_issue(ctx, n)
        if status in (404, 410):
            add(n, "delete_ref_missing_issue", c["sha"], [delete_ref])
            continue
        if issue is None:
            raise fail(EXIT_ERROR, f"issue #{n}: HTTP {status}")
        if issue.get("state") != "open":
            add(n, "delete_ref_closed_issue", c["sha"],
                [delete_ref] + [label_remove(ctx, n, x) for x in ("status:claimed", "claim:stale")])
            continue
        if c["tombstone"] or c.get("zone_pending"):
            continue  # предварительный клейм ещё не подтверждён, зеркало не меняем
        labels = lib.label_names(issue)
        if "status:in-review" not in labels and (
                "status:claimed" not in labels or c.get("holder") not in lib.assignee_logins(issue)):
            add(n, "repair_mirror", c["sha"],
                claimed_ops(ctx, n, c["holder"]) if c.get("holder") else [label_add(n, "status:claimed")],
                holder=c.get("holder"))
        if c["state"] != "fresh" and "claim:stale" not in labels:
            add(n, "label_stale", c["sha"], [label_add(n, "claim:stale")])
        elif c["state"] == "fresh" and "claim:stale" in labels:
            add(n, "unlabel_stale", c["sha"], [label_remove(ctx, n, "claim:stale")])

    for n, issue in sorted(labeled.items()):
        ref = ref_by_issue.get(n)
        if ref is not None and not ref["tombstone"]:
            continue
        labels = lib.label_names(issue)
        expect = ref["sha"] if ref else None
        ops = [label_remove(ctx, n, "claim:stale")]
        if "status:claimed" in labels and "status:in-review" not in labels:
            last = [t for t in (
                (ref or {}).get("committed_at"),
                (last_claim_comment(ctx, n) or {}).get("created_at")) if t]
            ages = [m for m in (_age_minutes(ctx, t) for t in last) if m is not None]
            if ages and min(ages) < ctx.grace_minutes:
                skipped.append({"issue": n, "action": "return_to_ready", "reason": "grace",
                                "age_minutes": round(min(ages), 2)})
                continue
            ops += [label_remove(ctx, n, "status:claimed"), label_add(n, "status:ready")]
            add(n, "return_to_ready", expect, ops)
        elif "status:claimed" in labels:  # одновременно in-review: просто убрать лишнюю метку
            ops.append(label_remove(ctx, n, "status:claimed"))
            add(n, "drop_claimed_label_in_review", expect, ops)
        elif "claim:stale" in labels:
            add(n, "unlabel_stale_no_ref", expect, ops)
        # иначе нечего чинить: issue попал в выборку по метке, которой у него уже нет
        # (список по метке отстаёт от issue после release) — ложного действия не создаём

    actions = [{k: v for k, v in it.items() if k not in ("ops", "expect_sha")} for it in items]
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "repo": ctx.repo, "actions": actions, "skipped": skipped}
    errors: list[str] = []
    applied: list[dict] = []
    for item, action in zip(items, actions):
        reason = reap_recheck(ctx, item)
        if reason:
            action["skipped"] = reason
            continue
        errs = apply_ops(ctx, item["ops"])
        applied.append(action)
        if errs:
            action["errors"] = errs
            errors.extend(errs)
    result = {"ok": not errors, "repo": ctx.repo, "actions": actions, "skipped": skipped}
    if errors:
        result["errors"] = errors
    if applied:
        emit(ctx, lib.make_event("reap", ctx.repo, None, None, getattr(a, "handle", None) or "swarm",
                                 getattr(a, "machine", None), {"actions": [{"issue": x["issue"], "action": x["action"]} for x in applied]},
                                 at=lib.iso(ctx.gh.now())))
    return (EXIT_ERROR if errors else EXIT_OK), result


def checkpoint_allowed(ctx: Ctx, issue: int, handle: str, raw: dict | None) -> bool:
    """Без живого клейма публиковать чекпоинт может последний держатель или автор PR задачи."""
    if raw is not None and raw.get("holder") == handle:
        return True
    last = last_claim_comment(ctx, issue)
    if last and last["marker"].get("holder") == handle:
        return True
    return handle in pr_authors_for_issue(ctx, issue)


def cmd_checkpoint(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    if a.latest:
        cp = latest_checkpoint(ctx, a.issue)
        return EXIT_OK, {"ok": True, "issue": a.issue, "checkpoint": cp}
    if not a.handle or not a.file:
        raise fail(EXIT_ERROR, "checkpoint требует --handle и --file (или --latest)")
    path = Path(a.file)
    if not path.is_file():
        raise fail(EXIT_ERROR, f"файл чекпоинта не найден: {a.file}")
    text = path.read_text(encoding="utf-8")
    raw = read_raw(ctx, a.issue)
    claim = None if raw is None or raw["tombstone"] else raw
    if claim is not None and claim.get("holder") != a.handle:
        raise fail(EXIT_DENIED, "клейм принадлежит другому держателю", issue=a.issue, claim=public_claim(claim))
    if claim is not None:  # сессия известна и не владеет клеймом — отказ; неизвестна — как раньше
        session = resolve_session(ctx, a)
        denial = session_denial(claim, session) if session else None
        if denial:
            raise fail(EXIT_DENIED, denial[1], issue=a.issue, reason=denial[0], claim=public_claim(claim),
                       hint=DENIAL_HINTS[denial[0]])
    if claim is None and not checkpoint_allowed(ctx, a.issue, a.handle, raw):
        raise fail(EXIT_DENIED, "клейма нет: чекпоинт публикует последний держатель или автор PR задачи",
                   issue=a.issue)
    branch, head = a.branch, a.head_sha
    m = LATEST_BRANCH_RE.search(text)
    if m:
        branch = branch or m.group(1)
        head = head or m.group(2)
    branch = branch or (claim or raw or {}).get("branch")
    marker = lib.render_marker("checkpoint", {"holder": a.handle, "branch": branch, "head_sha": head,
                                              "at": lib.iso(ctx.gh.now())})
    body = f"{marker}\n{text}"
    if len(body) > 60000:
        raise fail(EXIT_ERROR, "чекпоинт длиннее лимита комментария GitHub (~65000 символов)")
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "issue": a.issue, "result": "would_checkpoint",
                         "marker": marker, "chars": len(body)}
    status, comment, _ = ctx.api("POST", f"issues/{a.issue}/comments", {"body": body})
    if status != 201:
        raise fail(EXIT_ERROR, f"комментарий не опубликован: HTTP {status}")
    return finish(ctx, {"issue": a.issue, "result": "checkpoint", "comment_id": comment.get("id"),
                        "url": comment.get("html_url")}, [],
                  event_for(ctx, "checkpoint", a.issue, claim, a, {"branch": branch, "head_sha": head}))


COMMANDS = {"claim": cmd_claim, "heartbeat": cmd_heartbeat, "release": cmd_release,
            "takeover": cmd_takeover, "list": cmd_list, "reap": cmd_reap, "checkpoint": cmd_checkpoint}


# --------------------------------------------------------------------------- CLI

def build_parser(default_machine: str) -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", default=argparse.SUPPRESS, help="переопределить queue_repo (owner/name)")
    common.add_argument("--config", default=argparse.SUPPRESS, help="путь к swarm_config.json")
    common.add_argument("--session-log", default=argparse.SUPPRESS,
                        help="лог сессии для событий (приоритет над PIG_SESSION_LOG)")

    parser = argparse.ArgumentParser(description="Клейм задач роя (атомарный захват через ref).")
    parser.add_argument("--repo", default=None, help="переопределить queue_repo (owner/name)")
    parser.add_argument("--config", default=None, help="путь к swarm_config.json")
    parser.add_argument("--session-log", default=None,
                        help="лог сессии для событий (приоритет над PIG_SESSION_LOG)")
    sub = parser.add_subparsers(dest="command", required=True)

    def identity(p: argparse.ArgumentParser, full: bool) -> None:
        p.add_argument("--handle", required=True)
        p.add_argument("--session", required=True)
        p.add_argument("--machine", default=default_machine)
        if full:
            p.add_argument("--letter", default=None)
            p.add_argument("--vendor", default="anthropic")
            p.add_argument("--branch", default="")

    p = sub.add_parser("claim", parents=[common], help="атомарно взять задачу")
    p.add_argument("issue", type=int)
    identity(p, True)
    p.add_argument("--kind", choices=("claim", "revision"), default="claim")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("heartbeat", parents=[common],
                       help="продлить свой клейм (другая --session того же handle = возобновление)")
    p.add_argument("issue", type=int)
    identity(p, False)
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("release", parents=[common], help="снять клейм (надгробие, ref остаётся)")
    p.add_argument("issue", type=int)
    p.add_argument("--handle", required=True)
    p.add_argument("--session", default=None, help="по умолчанию session_id из лога сессии")
    p.add_argument("--machine", default=default_machine)
    p.add_argument("--to", required=True, choices=("ready", "in-review", "done"))
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("takeover", parents=[common], help="перехватить зависший клейм")
    p.add_argument("issue", type=int)
    identity(p, True)
    p.add_argument("--reason", choices=TAKEOVER_REASONS, default=None)
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("list", parents=[common], help="все клеймы")
    p.add_argument("--handle", default=None)

    p = sub.add_parser("reap", parents=[common], help="починить клеймы и зеркало меток")
    p.add_argument("--machine", default=default_machine)
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("checkpoint", parents=[common], help="опубликовать/прочитать чекпоинт")
    p.add_argument("issue", type=int)
    p.add_argument("--handle", default=None)
    p.add_argument("--session", default=None, help="по умолчанию session_id из лога сессии")
    p.add_argument("--machine", default=default_machine)
    p.add_argument("--file", default=None)
    p.add_argument("--branch", default=None)
    p.add_argument("--head-sha", default=None)
    p.add_argument("--latest", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    return parser


def run(argv: list[str], gh: Any = None) -> tuple[int, dict]:
    """Выполнить команду; вернуть `(код, результат)`. `gh` — подменяемый клиент (тесты)."""
    args = build_parser(platform.node() or "unknown").parse_args(argv)
    try:
        cfg = lib.load_config(args.config)
        repo = args.repo or cfg["queue_repo"]
        if gh is None:
            gh = GitHub(repo)
        ctx = Ctx(gh, cfg, repo, args)
        return COMMANDS[args.command](ctx, args)
    except Outcome as out:
        return out.code, out.result
    except GitHubError as exc:
        return EXIT_ERROR, {"ok": False, "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    try:
        code, result = run(sys.argv[1:] if argv is None else argv)
    except SystemExit:
        raise
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
