#!/usr/bin/env python3
"""Атомарный клейм задач роя (раздел 4 спецификации).

Замок — ветка `claim/<issue>` в очереди (`queue_repo`). Создание ref атомарно:
201 — захват удался, 422 — проиграл. Продление/перехват — CAS через PATCH ref
с force=false. Всё состояние клейма живёт в сообщении коммита, на который
указывает ref; зеркало в issue (метки, assignee, комментарий) — производные данные.

Коды возврата: 0 — успех, 2 — ошибка, 3 — проиграл гонку/занято, 4 — запрещено политикой.

Решения, которых нет в спецификации:
- «Свой» клейм = тот же `--handle` И тот же `--session`. Повторный `claim` своим клеймом
  идемпотентен (код 0, `result: already_held`, срок продлевается, метки/assignee
  дозаписываются без нового комментария). Тот же handle из другой сессии — как чужой (код 3).
- `heartbeat` требует handle и session; `release`/`checkpoint` — только handle.
- `takeover` собственного клейма отклоняется (код 4, подсказка: heartbeat).
- `release` без клейма: код 0, `result: no_claim`, метки всё равно выставляются.
- `checkpoint` запрещён (код 4), если клейм есть и принадлежит другому handle.
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarm_lib as lib  # noqa: E402
from swarm_lib import GitHub, GitHubError  # noqa: E402

EXIT_OK, EXIT_ERROR, EXIT_LOST, EXIT_DENIED = 0, 2, 3, 4
MESSAGE_PREFIX = "swarm-claim "
STATUS_LABELS = ("status:ready", "status:blocked", "status:claimed", "status:in-review")
TAKEOVER_REASONS = ("blocking", "no-ready")
LATEST_BRANCH_RE = re.compile(r"Ветка / `HEAD` SHA:\*\*\s*`([^`]+)`\s*@\s*`([0-9a-fA-F]{7,40})`")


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


def render_claim_message(data: dict) -> str:
    return MESSAGE_PREFIX + json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def parse_claim_message(message: str | None) -> dict | None:
    if not message or not message.startswith(MESSAGE_PREFIX):
        return None
    try:
        data = json.loads(message[len(MESSAGE_PREFIX):].strip())
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def is_own_claim(claim: dict, handle: str, session: str | None) -> bool:
    return claim.get("holder") == handle and claim.get("session") == session


# --------------------------------------------------------------------------- работа с GitHub

class Ctx:
    def __init__(self, gh: Any, cfg: dict, repo: str, args: argparse.Namespace) -> None:
        self.gh, self.cfg, self.repo, self.args = gh, cfg, repo, args
        c = cfg["claim"]
        self.lease = float(c["lease_hours"])
        self.unconditional = float(c["takeover_unconditional_hours"])
        self.prefix = c["ref_prefix"]  # refs/heads/claim/
        self.branch = cfg.get("default_branch", "main")

    def ref_name(self, issue: int) -> str:
        return f"{self.prefix}{issue}"

    def api(self, method: str, path: str, fields: dict | None = None, paginate: bool = False):
        return self.gh.api(method, f"repos/{self.repo}/{path}", fields, paginate)

    def ref_path(self, issue: int) -> str:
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


def read_claim(ctx: Ctx, issue: int, sha_hint: str | None = None) -> dict | None:
    """Текущий клейм issue или None. Поля: данные коммита + `sha`, `age_hours`, `state`."""
    sha = sha_hint
    if sha is None:
        status, ref, _ = ctx.api("GET", f"git/ref/{ctx.ref_path(issue)}")
        if status == 404:
            return None
        if status != 200:
            raise fail(EXIT_ERROR, f"не прочитан ref клейма: HTTP {status}")
        sha = ref["object"]["sha"]
    commit = read_commit(ctx, sha)
    data = parse_claim_message(commit.get("message"))
    if data is None:
        data = {"issue": issue, "holder": None, "kind": "unknown"}
    committed = lib.parse_iso(commit["committer"]["date"])
    age = max(0.0, (ctx.gh.now() - committed).total_seconds() / 3600.0)
    out = dict(data)
    out.update({"sha": sha, "committed_at": lib.iso(committed), "age_hours": round(age, 2),
                "state": claim_state(age, ctx.lease, ctx.unconditional)})
    return out


def public_claim(claim: dict) -> dict:
    keys = ("issue", "task_id", "holder", "letter", "session", "machine", "vendor", "kind", "repo",
            "branch", "at", "committed_at", "age_hours", "state", "sha")
    return {k: claim[k] for k in keys if k in claim}


def read_issue(ctx: Ctx, number: int) -> dict:
    status, issue, _ = ctx.api("GET", f"issues/{number}")
    if status == 404:
        raise fail(EXIT_ERROR, f"issue #{number} не найден в {ctx.repo}")
    if status != 200:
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
    payload = {k: claim[k] for k in ("issue", "task_id", "holder", "letter", "session", "machine",
                                       "vendor", "kind", "repo", "branch", "at") if k in claim}
    return f"{lib.render_marker('claim', payload)}\n{line}"


def latest_checkpoint(ctx: Ctx, issue: int) -> dict | None:
    status, comments, _ = ctx.api("GET", f"issues/{issue}/comments", None, True)
    if status != 200 or not isinstance(comments, list):
        return None
    for comment in reversed(comments):
        marker = lib.parse_marker(comment.get("body"), "checkpoint", "last")
        if marker is not None:
            return {"marker": marker, "comment_id": comment.get("id"), "url": comment.get("html_url"),
                    "body": comment.get("body", "")}
    return None


def event_for(ctx: Ctx, type_: str, issue: int, claim: dict | None, a: argparse.Namespace,
              details: dict | None = None) -> dict:
    return lib.make_event(type_, ctx.repo, issue, (claim or {}).get("task_id"),
                          getattr(a, "handle", None) or "swarm", getattr(a, "machine", None),
                          details, at=lib.iso(ctx.gh.now()))


def finish(ctx: Ctx, result: dict, mirror_errors: list[str], event: dict | None) -> tuple[int, dict]:
    result["ok"] = True
    result["mirror"] = "failed" if mirror_errors else "ok"
    if mirror_errors:
        result["mirror_errors"] = mirror_errors
    if event is not None:
        lib.emit_event(event)
    return EXIT_OK, result


# --------------------------------------------------------------------------- команды

def claim_payload(ctx: Ctx, a: argparse.Namespace, task_meta: dict | None, kind: str) -> dict:
    letter = a.letter or ctx.cfg.get("participants", {}).get(a.handle)
    return {
        "issue": a.issue, "task_id": (task_meta or {}).get("id"), "holder": a.handle, "letter": letter,
        "session": a.session, "machine": a.machine, "vendor": a.vendor, "kind": kind,
        "repo": (task_meta or {}).get("repo") or "development", "branch": a.branch,
        "at": lib.iso(ctx.gh.now()),
    }


def cmd_claim(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    issue = read_issue(ctx, a.issue)
    if "pull_request" in issue:
        raise fail(EXIT_DENIED, f"#{a.issue} — это PR, а не задача")
    if issue.get("state") != "open":
        raise fail(EXIT_DENIED, f"issue #{a.issue} закрыт")
    meta = lib.parse_task_meta(issue.get("body"))
    payload = claim_payload(ctx, a, meta, a.kind)
    existing = read_claim(ctx, a.issue)
    if existing is not None and not is_own_claim(existing, a.handle, a.session):
        raise fail(EXIT_LOST, "задача уже занята", issue=a.issue, claim=public_claim(existing))
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "issue": a.issue,
                         "result": "would_renew" if existing else "would_claim", "claim": payload}

    if existing is not None:  # идемпотентный повтор: продлить срок, дозаписать зеркало без комментария
        sha = create_commit(ctx, {**payload, "kind": "heartbeat"}, [existing["sha"]])
        status, _, _ = ctx.api("PATCH", f"git/refs/{ctx.ref_path(a.issue)}", {"sha": sha, "force": False})
        if status == 422:
            raise fail(EXIT_LOST, "клейм изменился во время продления", issue=a.issue)
        if status != 200:
            raise fail(EXIT_ERROR, f"PATCH ref: HTTP {status}")
        errors = apply_ops(ctx, claimed_ops(ctx, a.issue, a.handle))
        return finish(ctx, {"issue": a.issue, "result": "already_held", "claim": payload}, errors,
                      event_for(ctx, "heartbeat", a.issue, payload, a, {"via": "claim"}))

    sha = create_commit(ctx, payload, [])
    status, _, _ = ctx.api("POST", "git/refs", {"ref": ctx.ref_name(a.issue), "sha": sha})
    if status == 422:
        current = read_claim(ctx, a.issue)
        raise fail(EXIT_LOST, "задача уже занята", issue=a.issue,
                   claim=public_claim(current) if current else None)
    if status != 201:
        raise fail(EXIT_ERROR, f"POST ref: HTTP {status}")
    ops = claimed_ops(ctx, a.issue, a.handle)
    line = f"Задачу взял `{a.handle}` ({a.machine}, сессия `{a.session}`), ветка `{a.branch or '—'}`."
    ops.append(comment_op(a.issue, claim_comment(payload, line)))
    errors = apply_ops(ctx, ops)
    return finish(ctx, {"issue": a.issue, "result": "claimed", "claim": payload, "sha": sha}, errors,
                  event_for(ctx, "claim", a.issue, payload, a, {"kind": a.kind, "branch": a.branch}))


def renew(ctx: Ctx, issue: int, claim: dict, new_data: dict, kind: str) -> str:
    """CAS-обновление ref: новый коммит с родителем = текущему, PATCH force=false."""
    sha = create_commit(ctx, {**new_data, "kind": kind}, [claim["sha"]])
    status, _, _ = ctx.api("PATCH", f"git/refs/{ctx.ref_path(issue)}", {"sha": sha, "force": False})
    if status == 422:
        raise fail(EXIT_LOST, "клейм изменён другим участником (проиграл гонку)", issue=issue)
    if status != 200:
        raise fail(EXIT_ERROR, f"PATCH ref: HTTP {status}")
    return sha


def require_claim(ctx: Ctx, issue: int) -> dict:
    claim = read_claim(ctx, issue)
    if claim is None:
        raise fail(EXIT_DENIED, "клейма нет", issue=issue)
    return claim


def base_data(claim: dict) -> dict:
    keys = ("issue", "task_id", "holder", "letter", "session", "machine", "vendor", "kind", "repo", "branch", "at")
    return {k: claim.get(k) for k in keys}


def cmd_heartbeat(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    claim = require_claim(ctx, a.issue)
    if not is_own_claim(claim, a.handle, a.session):
        raise fail(EXIT_DENIED, "клейм принадлежит другому держателю/сессии", issue=a.issue,
                   claim=public_claim(claim))
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "issue": a.issue, "result": "would_heartbeat",
                         "claim": public_claim(claim)}
    data = base_data(claim)
    data["at"] = lib.iso(ctx.gh.now())
    sha = renew(ctx, a.issue, claim, data, "heartbeat")
    errors = apply_ops(ctx, [label_remove(ctx, a.issue, "claim:stale")])
    data["kind"] = "heartbeat"
    return finish(ctx, {"issue": a.issue, "result": "heartbeat", "claim": data, "sha": sha}, errors,
                  event_for(ctx, "heartbeat", a.issue, data, a))


def cmd_takeover(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    claim = require_claim(ctx, a.issue)
    allowed, why = takeover_decision(claim["state"], a.reason, is_own_claim(claim, a.handle, a.session))
    if not allowed:
        raise fail(EXIT_DENIED, f"перехват запрещён: {why}", issue=a.issue, claim=public_claim(claim))
    issue = read_issue(ctx, a.issue)
    if issue.get("state") != "open":
        raise fail(EXIT_DENIED, f"issue #{a.issue} закрыт")
    meta = lib.parse_task_meta(issue.get("body"))
    payload = claim_payload(ctx, a, meta, "takeover")
    payload["from"] = claim.get("holder")
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "issue": a.issue, "result": "would_takeover",
                         "reason": why, "claim": payload, "previous": public_claim(claim)}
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
    claim = read_claim(ctx, a.issue)
    if claim is not None and claim.get("holder") != a.handle:
        raise fail(EXIT_DENIED, "клейм принадлежит другому держателю", issue=a.issue, claim=public_claim(claim))
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "issue": a.issue, "to": a.to,
                         "result": "would_release" if claim else "would_fix_labels"}
    if claim is not None:
        status, _, _ = ctx.api("DELETE", f"git/refs/{ctx.ref_path(a.issue)}")
        if status not in (204, 422, 404):
            raise fail(EXIT_ERROR, f"DELETE ref: HTTP {status}")
    errors = apply_ops(ctx, release_ops(ctx, a.issue, a.to, a.handle))
    return finish(ctx, {"issue": a.issue, "to": a.to, "result": "released" if claim else "no_claim"}, errors,
                  event_for(ctx, "release", a.issue, claim, a, {"to": a.to}))


def list_claims(ctx: Ctx) -> list[dict]:
    status, refs, _ = ctx.api("GET", f"git/matching-refs/{ctx.prefix[len('refs/'):]}", None, True)
    if status != 200 or not isinstance(refs, list):
        raise fail(EXIT_ERROR, f"matching-refs: HTTP {status}")
    claims = []
    for ref in refs:
        m = re.search(r"/claim/(\d+)$", ref["ref"])
        if not m:
            continue
        claim = read_claim(ctx, int(m.group(1)), sha_hint=ref["object"]["sha"])
        claim["issue"] = int(m.group(1))
        claims.append(claim)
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


def cmd_reap(ctx: Ctx, a: argparse.Namespace) -> tuple[int, dict]:
    actions: list[dict] = []
    ops_all: list[tuple[dict, list[tuple]]] = []
    claims = list_claims(ctx)
    ref_issues = {c["issue"] for c in claims}
    for c in claims:
        n = c["issue"]
        issue = read_issue(ctx, n)
        labels = lib.label_names(issue)
        if issue.get("state") != "open":
            actions.append({"issue": n, "action": "delete_ref_closed_issue"})
            ops_all.append((actions[-1], [("DELETE", f"git/refs/{ctx.ref_path(n)}", None, (404, 422))]
                            + [label_remove(ctx, n, x) for x in ("status:claimed", "claim:stale")]))
            continue
        if "status:claimed" not in labels or c.get("holder") not in lib.assignee_logins(issue):
            actions.append({"issue": n, "action": "repair_mirror", "holder": c.get("holder")})
            ops_all.append((actions[-1], claimed_ops(ctx, n, c["holder"]) if c.get("holder")
                            else [label_add(n, "status:claimed")]))
        if c["state"] != "fresh" and "claim:stale" not in labels:
            actions.append({"issue": n, "action": "label_stale"})
            ops_all.append((actions[-1], [label_add(n, "claim:stale")]))
        elif c["state"] == "fresh" and "claim:stale" in labels:
            actions.append({"issue": n, "action": "unlabel_stale"})
            ops_all.append((actions[-1], [label_remove(ctx, n, "claim:stale")]))
    seen: set[int] = set()
    for label in ("status:claimed", "claim:stale"):
        for issue in fetch_issues(ctx, label):
            n = issue["number"]
            if n in ref_issues or n in seen:
                continue
            seen.add(n)
            labels = lib.label_names(issue)
            ops = [label_remove(ctx, n, "claim:stale")]
            if "status:claimed" in labels:
                ops += [label_remove(ctx, n, "status:claimed"), label_add(n, "status:ready")]
                actions.append({"issue": n, "action": "return_to_ready"})
            else:
                actions.append({"issue": n, "action": "unlabel_stale_no_ref"})
            ops_all.append((actions[-1], ops))
    if a.dry_run:
        return EXIT_OK, {"ok": True, "dry_run": True, "repo": ctx.repo, "actions": actions}
    errors: list[str] = []
    for action, ops in ops_all:
        errs = apply_ops(ctx, ops)
        if errs:
            action["errors"] = errs
            errors.extend(errs)
    result = {"ok": not errors, "repo": ctx.repo, "actions": actions}
    if errors:
        result["errors"] = errors
    if actions:
        lib.emit_event(lib.make_event("reap", ctx.repo, None, None, getattr(a, "handle", None) or "swarm",
                                      getattr(a, "machine", None), {"actions": len(actions)},
                                      at=lib.iso(ctx.gh.now())))
    return (EXIT_ERROR if errors else EXIT_OK), result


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
    claim = read_claim(ctx, a.issue)
    if claim is not None and claim.get("holder") != a.handle:
        raise fail(EXIT_DENIED, "клейм принадлежит другому держателю", issue=a.issue, claim=public_claim(claim))
    branch, head = a.branch, a.head_sha
    m = LATEST_BRANCH_RE.search(text)
    if m:
        branch = branch or m.group(1)
        head = head or m.group(2)
    branch = branch or (claim or {}).get("branch")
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

    parser = argparse.ArgumentParser(description="Клейм задач роя (атомарный захват через ref).")
    parser.add_argument("--repo", default=None, help="переопределить queue_repo (owner/name)")
    parser.add_argument("--config", default=None, help="путь к swarm_config.json")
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

    p = sub.add_parser("heartbeat", parents=[common], help="продлить свой клейм")
    p.add_argument("issue", type=int)
    identity(p, False)
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("release", parents=[common], help="снять клейм")
    p.add_argument("issue", type=int)
    p.add_argument("--handle", required=True)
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
