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
- Ревью-маркер: `agent-review sha=<SHA> verdict=<RECOMMEND MERGE|RETURN FOR REVISION> …`
  в теле ревью; SHA сравнивается по префиксу. Одобрение = ревью `APPROVED` от не-автора PR
  с маркером на текущей голове и вердиктом `RECOMMEND MERGE`; считается последнее такое
  ревью каждого ревьюера. Возврат = последнее ревью пользователя `CHANGES_REQUESTED`
  или маркер `RETURN FOR REVISION` на текущей голове (последний на ревьюера).
- Сводка проверок `checks.state`: `failure` | `pending` | `success` | `none` (проверок нет).
  `none` не считается красным: решает `tools/merge --dry-run`.
- Одобрений нужно 2 у PR с меткой `guard-change` (K3), иначе 1. Черновики (draft) в очередях
  ревью и слияния не участвуют. `merge-queue` пропускает `human-gate` без метки `accepted`.
- Приоритет без метки `prio:*` считается `prio:2`. Задача без метки майлстоуна лимит
  майлстоунов не затрагивает. Зависимость без issue — не выполнена.
- `review-queue` не показывает PR, на которых `H` уже оставил ревью с маркером на текущей
  голове, и PR с неснятым возвратом (они ждут автора).
- Кандидаты на перехват не показываются при `quota_stop` и при исчерпанном лимите своих клеймов.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarm_claim as sc  # noqa: E402
import swarm_lib as lib  # noqa: E402
from swarm_lib import GitHub, GitHubError  # noqa: E402

EXIT_OK, EXIT_PROBLEMS, EXIT_ERROR = 0, 1, 2
SNAPSHOT_SCHEMA = 1
MERGED_DAYS = 14
STATUS_LABELS = ("status:ready", "status:blocked", "status:claimed", "status:in-review")
TASK_TYPES = ("type:task", "type:decision")
MILESTONE_RE = re.compile(r"^M(\d+)([a-z]?)$")
REVIEW_RE = re.compile(
    r"agent-review\s+sha=([0-9a-fA-F]{7,40})\s+verdict=(RECOMMEND MERGE|RETURN FOR REVISION)")
CLOSES_RE = re.compile(r"(?:Closes|Fixes|Resolves)\s+(?:[\w.-]+/[\w.-]+)?#(\d+)", re.IGNORECASE)
TITLE_ID_RE = re.compile(r"^\s*\[([^\]]+)\]")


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


def collect_snapshot(gh: Any, cfg: dict) -> dict:
    """Собрать снимок GitHub. Только чтение."""
    queue_repo = cfg["queue_repo"]
    issues = [_issue_row(i) for i in _get(gh, f"repos/{queue_repo}/issues", {"state": "all"})
              if "pull_request" not in i]
    prs: list[dict] = []
    merged: list[dict] = []
    for repo in dict.fromkeys(cfg["repos"].values()):
        for pr in _get(gh, f"repos/{repo}/pulls", {"state": "open"}):
            row = _pr_row(repo, pr)
            number = pr["number"]
            reviews = _get(gh, f"repos/{repo}/pulls/{number}/reviews")
            row["reviews"] = [{"user": _login(r.get("user")), "state": r.get("state"),
                               "commit_id": r.get("commit_id"), "body": r.get("body") or "",
                               "submitted_at": r.get("submitted_at")} for r in reviews]
            authors: list[str] = []
            for c in _get(gh, f"repos/{repo}/pulls/{number}/commits"):
                for who in (_login(c.get("author")), _login(c.get("committer"))):
                    if who and who not in authors:
                        authors.append(who)
            row["commit_authors"] = authors
            runs = _get(gh, f"repos/{repo}/commits/{row['head']}/check-runs", None, False)
            status = _get(gh, f"repos/{repo}/commits/{row['head']}/status", None, False)
            row["checks"] = summarize_checks((runs or {}).get("check_runs", []), (status or {}).get("state"))
            prs.append(row)
    now = gh.now()
    cutoff = now.timestamp() - MERGED_DAYS * 86400
    for repo in dict.fromkeys(cfg["repos"].values()):
        for page in range(1, 6):
            batch = _get(gh, f"repos/{repo}/pulls",
                         {"state": "closed", "sort": "updated", "direction": "desc",
                          "per_page": 100, "page": page}, False)
            for pr in batch:
                if pr.get("merged_at") and lib.parse_iso(pr["merged_at"]).timestamp() >= cutoff:
                    row = _pr_row(repo, pr)
                    row["merged_at"] = pr["merged_at"]
                    merged.append(row)
            if len(batch) < 100 or (batch and lib.parse_iso(batch[-1]["updated_at"]).timestamp() < cutoff):
                break
    ctx = sc.Ctx(gh, cfg, queue_repo, argparse.Namespace())
    try:
        claims = [sc.public_claim(c) for c in sc.list_claims(ctx)]
    except sc.Outcome as exc:
        raise QueueError(exc.result.get("error", "клеймы не прочитаны")) from exc
    for claim in claims:
        cp = sc.latest_checkpoint(ctx, claim["issue"])
        claim["checkpoint"] = ({"url": cp.get("url"), "marker": cp["marker"]} if cp else None)
    return {"schema": SNAPSHOT_SCHEMA, "now": lib.iso(gh.now()), "queue_repo": queue_repo,
            "repos": dict(cfg["repos"]), "issues": issues, "prs": prs, "merged_prs": merged,
            "claims": claims}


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


def _norm_glob(g: str) -> str:
    g = g.strip().replace("\\", "/")
    while g.startswith("./"):
        g = g[2:]
    if g.endswith("/"):
        g += "**"
    return g


def _has_glob(g: str) -> bool:
    return any(c in g for c in "*?[")


def globs_overlap(a: str, b: str) -> bool:
    a, b = _norm_glob(a), _norm_glob(b)
    if not a or not b:
        return False
    ga, gb = _has_glob(a), _has_glob(b)
    if not ga and not gb:
        return a == b
    if not ga:
        return fnmatch.fnmatchcase(a, b)
    if not gb:
        return fnmatch.fnmatchcase(b, a)
    if fnmatch.fnmatchcase(a, b) or fnmatch.fnmatchcase(b, a):
        return True
    da, db = glob_dir(a), glob_dir(b)
    return da.startswith(db) or db.startswith(da)


def zones_overlap(zone_a: list[str], zone_b: list[str]) -> bool:
    """Пустая зона никого не блокирует; иначе пересечение любой пары глобов."""
    if not zone_a or not zone_b:
        return False
    return any(globs_overlap(x, y) for x in zone_a for y in zone_b)


def review_markers(pr: dict) -> list[dict]:
    """Ревью PR с разобранным маркером `agent-review`, по порядку."""
    out = []
    for r in pr.get("reviews") or []:
        m = REVIEW_RE.search(r.get("body") or "")
        item = dict(r)
        item["marker"] = {"sha": m.group(1), "verdict": m.group(2)} if m else None
        out.append(item)
    return out


def _sha_match(a: str | None, b: str | None) -> bool:
    return bool(a and b and (a.startswith(b) or b.startswith(a)))


def pr_approvals(pr: dict) -> list[str]:
    """Логины ревьюеров с действующим одобрением на текущей голове."""
    latest: dict[str, dict] = {}
    for r in review_markers(pr):
        user = r.get("user")
        if user and user != pr.get("author") and r["marker"] and _sha_match(r["marker"]["sha"], pr.get("head")) \
                and r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED"):
            latest[user] = r
    return sorted(u for u, r in latest.items()
                  if r["state"] == "APPROVED" and r["marker"]["verdict"] == "RECOMMEND MERGE")


def pr_return(pr: dict) -> dict | None:
    """Неснятый возврат: `{since, by, via}` или None."""
    last_any: dict[str, dict] = {}
    for r in pr.get("reviews") or []:
        if r.get("user") and r.get("state") in ("APPROVED", "CHANGES_REQUESTED"):
            last_any[r["user"]] = r
    for user, r in last_any.items():
        if r["state"] == "CHANGES_REQUESTED":
            return {"since": r.get("submitted_at"), "by": user, "via": "changes_requested"}
    last_marker: dict[str, dict] = {}
    for r in review_markers(pr):
        if r.get("user") and r["marker"] and _sha_match(r["marker"]["sha"], pr.get("head")):
            last_marker[r["user"]] = r
    for user, r in last_marker.items():
        if r["marker"]["verdict"] == "RETURN FOR REVISION":
            return {"since": r.get("submitted_at"), "by": user, "via": "agent-review"}
    return None


def pr_class(labels: list[str]) -> str:
    if "guard-change" in labels:
        return "K3"
    if "contract-change" in labels:
        return "K2"
    if "human-gate" in labels:
        return "K4"
    return "K0/K1"


def approvals_needed(pr: dict) -> int:
    return 2 if "guard-change" in pr.get("labels", []) else 1


def checks_state(pr: dict) -> str:
    return (pr.get("checks") or {}).get("state", "none")


class Queue:
    """Производные данные снимка. Не ходит в сеть."""

    def __init__(self, snapshot: dict, cfg: dict) -> None:
        self.snap, self.cfg = snapshot, cfg
        self.now = lib.parse_iso(snapshot["now"])
        self.limits = cfg.get("limits", {})
        self.issues = {i["number"]: i for i in snapshot.get("issues", [])}
        self.prs = snapshot.get("prs", [])
        self.claims = {c["issue"]: c for c in snapshot.get("claims", [])}
        self.participants = cfg.get("participants", {})
        self.meta: dict[int, dict] = {}
        self.human_meta: dict[int, dict] = {}
        self.ids: dict[int, str | None] = {}
        for n, issue in self.issues.items():
            body = issue.get("body")
            self.meta[n] = lib.parse_marker(body, "task") or {}
            self.human_meta[n] = lib.parse_marker(body, "human") or {}
            self.ids[n] = self._issue_id(issue, n)
        self.index: dict[str, int] = {}
        self.duplicates: dict[str, list[int]] = {}
        for n in sorted(self.issues):
            ident = self.ids[n]
            if not ident or not self.is_queue_issue(n):
                continue
            if ident in self.index:
                self.duplicates.setdefault(ident, [self.index[ident]]).append(n)
            else:
                self.index[ident] = n
        self.by_id_all: dict[str, list[int]] = {}
        for n in self.issues:
            if self.ids[n] and self.is_queue_issue(n):
                self.by_id_all.setdefault(self.ids[n], []).append(n)

    # ---- разбор issue
    def _issue_id(self, issue: dict, n: int) -> str | None:
        ident = self.meta[n].get("id") or self.human_meta[n].get("id")
        if ident:
            return str(ident)
        m = TITLE_ID_RE.match(issue.get("title") or "")
        return m.group(1).strip() if m else None

    def labels(self, n: int) -> list[str]:
        return list(self.issues[n].get("labels") or [])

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
                return l[4:]
        v = self.meta[n].get("for") or self.human_meta[n].get("for")
        return str(v) if v else None

    def unity_editor(self, n: int) -> bool:
        return "unity-editor" in self.labels(n) or bool(self.meta[n].get("unity_editor"))

    def letter_of(self, handle: str) -> str | None:
        return self.participants.get(handle)

    # ---- зависимости
    def done(self, ident: str) -> bool:
        n = self.index.get(ident)
        if n is None:
            return False
        issue = self.issues[n]
        return issue.get("state") == "closed" and issue.get("state_reason") == "completed"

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
        return [n for n in self.issues if self.is_open(n)
                and any(s in self.labels(n) for s in ("status:claimed", "status:in-review"))]

    def swarm_milestones(self) -> set[str]:
        out: set[str] = set()
        for n in self.active_zone_issues():
            out.update(self.milestone_labels(n))
        return out

    def own_claims(self, handle: str) -> list[dict]:
        return [c for c in self.claims.values() if c.get("holder") == handle]

    def own_prs(self, handle: str) -> list[dict]:
        return [p for p in self.prs if p.get("author") == handle]

    # ---- PR
    def pr_issue(self, pr: dict) -> int | None:
        marker = lib.parse_marker(pr.get("body"), "pr") or {}
        n = marker.get("issue")
        if isinstance(n, int) and n > 0:
            return n
        m = CLOSES_RE.search(pr.get("body") or "")
        return int(m.group(1)) if m else None

    def pr_row(self, pr: dict) -> dict:
        marker = lib.parse_marker(pr.get("body"), "pr") or {}
        issue = self.pr_issue(pr)
        task_id = marker.get("task_id") or (self.ids.get(issue) if issue else None)
        return {
            "repo": pr["repo"], "pr": pr["number"], "title": pr.get("title"), "issue": issue, "task_id": task_id,
            "author": pr.get("author"), "author_model": marker.get("author_model"),
            "author_vendor": marker.get("author_vendor"), "session": marker.get("session"),
            "head": pr.get("head"), "labels": pr.get("labels", []),
            "class": pr_class(pr.get("labels", [])), "checks": checks_state(pr),
            "approvals": len(pr_approvals(pr)), "approvals_needed": approvals_needed(pr),
        }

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
        if pr_return(pr) or pr.get("draft") or checks_state(pr) in ("failure", "pending"):
            continue
        if len(pr_approvals(pr)) >= approvals_needed(pr):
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
            continue
        if any(r["user"] == handle and r["marker"] and _sha_match(r["marker"]["sha"], pr.get("head"))
               for r in review_markers(pr)):
            continue
        if len(pr_approvals(pr)) >= approvals_needed(pr):
            continue
        row = q.pr_row(pr)
        blocked = q.unblocks(row["task_id"]) if row["task_id"] else 0
        rows.append((pr, row, blocked))
    rows.sort(key=lambda t: (0 if "fix-main" in t[0].get("labels", []) else 1, -t[2],
                             t[0].get("created_at") or "", t[0]["repo"], t[0]["number"]))
    out = []
    for pr, row, blocked in rows:
        row["blocks"] = blocked
        row["fix_main"] = "fix-main" in pr.get("labels", [])
        out.append(row)
    return EXIT_OK, {"ok": True, "handle": handle, "count": len(out), "prs": out}


def cmd_merge_queue(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    rows = []
    for pr in q.prs:
        marker = lib.parse_marker(pr.get("body"), "pr") or {}
        if pr.get("draft") or pr_return(pr) or checks_state(pr) in ("failure", "pending"):
            continue
        if marker.get("session") and marker.get("session") == a.session:
            continue
        if "human-gate" in pr.get("labels", []) and "accepted" not in pr.get("labels", []):
            continue
        approvals = pr_approvals(pr)
        if len(approvals) < approvals_needed(pr):
            continue
        row = q.pr_row(pr)
        row["approved_by"] = approvals
        rows.append(row)
    rows.sort(key=lambda r: (0 if "fix-main" in r["labels"] else 1, r["repo"], r["pr"]))
    return EXIT_OK, {"ok": True, "handle": a.handle, "session": a.session, "count": len(rows),
                     "prs": rows, "note": "кандидаты; решает tools/merge --dry-run"}


def _reason(code: str, detail: Any = None) -> dict:
    return {"code": code, "detail": detail} if detail is not None else {"code": code}


def next_reasons(q: Queue, n: int, a: argparse.Namespace, letter: str | None,
                 own_claims: int, own_prs: int, swarm_ms: set[str]) -> list[dict]:
    labels = q.labels(n)
    reasons: list[dict] = []
    if not q.is_open(n):
        return [_reason("not_open")]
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
    if own_claims >= q.limits.get("tasks_per_contributor", 3):
        reasons.append(_reason("claim_limit"))
    if own_prs >= q.limits.get("open_prs_per_contributor", 5):
        reasons.append(_reason("pr_limit"))
    ms = q.milestone_labels(n)
    if ms and not set(ms) <= swarm_ms and len(swarm_ms | set(ms)) > q.limits.get("milestones_global", 3):
        reasons.append(_reason("milestone_limit", sorted(swarm_ms)))
    if a.left_pct is not None and a.left_pct <= 50 and q.prio(n) != 1:
        reasons.append(_reason("quota_prio_only"))
    return reasons


def cmd_next(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    handle, letter = a.handle, q.letter_of(a.handle)
    base = {"ok": True, "handle": handle, "letter": letter, "now": q.snap["now"]}
    stop = q.limits.get("quota_stop_percent", 20)
    if a.left_pct is not None and a.left_pct <= stop:
        return EXIT_OK, {**base, "reason": "quota_stop", "candidates": [], "refused": [],
                         "takeover_candidates": [], "revision_candidates": []}
    own_claims = len(q.own_claims(handle))
    own_prs = len(q.own_prs(handle))
    swarm_ms = q.swarm_milestones()
    candidates, refused = [], []
    for n in sorted(q.issues):
        if not q.is_open(n) or not q.is_queue_issue(n) or (not q.meta[n] and not q.human_meta[n]
                                                          and not any(t in q.labels(n) for t in TASK_TYPES)):
            continue
        reasons = next_reasons(q, n, a, letter, own_claims, own_prs, swarm_ms)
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
    candidates.sort(key=lambda c: (c["prio"], -c["unblocks"], milestone_key(c["milestone"]), c["issue"]))
    ordinary_empty = not candidates
    if a.max is not None:
        candidates = candidates[:a.max]
    takeovers = []
    suppressed = None
    if own_claims >= q.limits.get("tasks_per_contributor", 3):
        suppressed = "claim_limit"
    else:
        for n, claim in sorted(q.claims.items()):
            if claim.get("holder") == handle or n not in q.issues or not q.is_open(n):
                continue
            filt = [r for r in next_reasons(q, n, a, letter, 0, 0, swarm_ms)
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
    return EXIT_OK, result


def plan_unblock(q: Queue) -> tuple[list[dict], list[dict]]:
    plan, missing = [], []
    for n in sorted(q.issues):
        if not q.is_open(n) or not q.is_queue_issue(n):
            continue
        gone = q.missing(n)
        if gone:
            missing.append({**_issue_ref(q, n), "missing": gone})
        labels = q.labels(n)
        if q.needs_human(n) or "status:claimed" in labels or "status:in-review" in labels or n in q.claims:
            continue
        unmet = q.unmet(n)
        if not unmet and "status:blocked" in labels:
            plan.append({**_issue_ref(q, n), "from": "status:blocked", "to": "status:ready", "unmet": []})
        elif unmet and "status:ready" in labels:
            plan.append({**_issue_ref(q, n), "from": "status:ready", "to": "status:blocked", "unmet": unmet})
    return plan, missing


def cmd_unblock(q: Queue, a: argparse.Namespace, gh: Any = None) -> tuple[int, dict]:
    plan, missing = plan_unblock(q)
    result = {"ok": True, "dry_run": not a.apply, "plan": plan, "missing_dependencies": missing, "applied": []}
    if a.apply:
        if gh is None:
            raise QueueError("--apply требует доступ к GitHub (без --snapshot)")
        repo = q.snap["queue_repo"]
        errors = []
        for item in plan:
            try:
                gh.cli("issue", "edit", str(item["issue"]), "--repo", repo,
                       "--remove-label", item["from"], "--add-label", item["to"])
            except GitHubError as exc:
                errors.append({"issue": item["issue"], "error": str(exc)})
                continue
            result["applied"].append(item["issue"])
            lib.emit_event(lib.make_event("unblock", repo, item["issue"], item["id"], a.handle or "swarm_queue",
                                          platform.node() or None, {"from": item["from"], "to": item["to"]}))
        if errors:
            result["ok"] = False
            result["errors"] = errors
            return EXIT_ERROR, result
    return EXIT_OK, result


def ready_issues(q: Queue) -> list[int]:
    """Готовые к захвату агентом: открыта, `status:ready`, тип задачи, без `needs-human` и клейма."""
    return [n for n in sorted(q.issues)
            if q.is_open(n) and "status:ready" in q.labels(n) and any(t in q.labels(n) for t in TASK_TYPES)
            and not q.needs_human(n) and n not in q.claims]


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
    opened = [n for n in q.issues if q.is_open(n) and q.is_queue_issue(n)]

    def count(label: str) -> int:
        return sum(1 for n in opened if label in q.labels(n) and not q.needs_human(n))

    minimum = q.limits.get("queue_min_ready", 6)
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
    for n in sorted(q.issues):
        if not q.is_open(n) or not q.needs_human(n):
            continue
        target = q.for_letter(n) or "any"
        if a.letter and target not in (a.letter, "any"):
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
    return EXIT_OK, {"ok": True, "letter": a.letter, "total": sum(len(v) for v in groups.values()),
                     "groups": groups}


def build_index(snapshot: dict, cfg: dict | None = None) -> dict:
    """`ID → {issue, state, state_reason, status, title}` (первый по номеру при дубле)."""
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


def cmd_check(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    problems: list[dict] = []
    for ident, nums in sorted(q.duplicates.items()):
        problems.append({"type": "duplicate_id", "id": ident, "issues": nums})
    graph = {ident: q.depends_on(n) for ident, n in q.index.items()}
    for cyc in find_cycles(graph):
        problems.append({"type": "dependency_cycle", "cycle": cyc})
    for n in sorted(q.issues):
        if not q.is_open(n) or not q.is_queue_issue(n):
            continue
        ref = _issue_ref(q, n)
        for d in q.missing(n):
            problems.append({"type": "missing_dependency", **ref, "dependency": d})
        statuses = q.statuses(n)
        if len(statuses) > 1:
            problems.append({"type": "multiple_status", **ref, "statuses": statuses})
        elif not statuses and not q.needs_human(n):
            problems.append({"type": "no_status", **ref})
        if "status:claimed" in statuses and n not in q.claims:
            problems.append({"type": "claimed_without_claim", **ref})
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
    p.add_argument("--left-pct", type=float, default=None)
    p.add_argument("--max", type=int, default=None)
    p = sub.add_parser("unblock", parents=[common], help="blocked ↔ ready по зависимостям")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    p.add_argument("--handle", default=None)
    sub.add_parser("depth", parents=[common], help="глубина очереди")
    p = sub.add_parser("humans", parents=[common], help="задачи needs-human")
    p.add_argument("--letter")
    sub.add_parser("index", parents=[common], help="таблица ID → issue")
    sub.add_parser("check", parents=[common], help="целостность очереди")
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
        return COMMANDS[args.command](q, args)
    except (QueueError, GitHubError, KeyError) as exc:
        return EXIT_ERROR, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


COMMANDS = {
    "mine": cmd_mine, "review-queue": cmd_review_queue, "merge-queue": cmd_merge_queue,
    "next": cmd_next, "depth": cmd_depth, "humans": cmd_humans, "index": cmd_index, "check": cmd_check,
}


def main(argv: list[str] | None = None) -> int:
    code, result = run(sys.argv[1:] if argv is None else argv)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
