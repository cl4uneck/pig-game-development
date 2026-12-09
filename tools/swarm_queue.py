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
- Ревью-маркер совпадает с `tools/merge.py`: `<!-- agent-review sha=<полный SHA> verdict=RECOMMEND_MERGE
  reviewer_model=<m> reviewer_vendor=<v> -->` (второй вердикт `RETURN_FOR_REVISION`); атрибуты
  `key=value`, `_`/`-`/пробел в вердикте равнозначны, цитаты (`>`) не считаются.
- Одобрение = как `evaluate_reviews` в `merge.py`: последнее `APPROVED|CHANGES_REQUESTED` ревьюера, SHA
  маркера и `commit_id` равны голове, ревьюер не автор PR и не автор коммитов, `reviewer_model` не равна
  `author_model` из `swarm:pr`; K3 (метка `guard-change` или охранные пути из `merge_policy.json`) —
  два одобрения и хотя бы одно от другого вендора, старше 72 ч — одно от другого вендора.
- Возврат «ждёт автора» — только `CHANGES_REQUESTED`/маркер `RETURN_FOR_REVISION` на текущей голове.
  `CHANGES_REQUESTED` на старой голове — PR снова в `review-queue` с `re_review`.
- Сводка проверок `checks.state`: `failure` | `pending` | `success` | `none` (проверок нет).
  `none` не считается красным: решает `tools/merge --dry-run`. Черновики в очередях не участвуют.
  `merge-queue` пропускает `human-gate` без метки `accepted`.
- Приоритет без метки `prio:*` — `prio:2`. Задача без метки майлстоуна лимит майлстоунов не затрагивает.
  Зависимость без issue не выполнена. `type:task|decision` без `swarm:task` с `id` — не работа.
  Метка `lock` — задача вне очереди агентов (не кандидат, не в лимитах).
- Зоны файлов активных задач = метки `status:claimed|in-review` ∪ живые клеймы.
- Кандидаты на перехват не показываются при `quota_stop` и при исчерпанном лимите своих клеймов.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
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
STATUS_LABELS = ("status:ready", "status:blocked", "status:claimed", "status:in-review")
TASK_TYPES = ("type:task", "type:decision")
MILESTONE_RE = re.compile(r"^M(\d+)([a-z]?)$")
REVIEW_RE = re.compile(r"<!--\s*agent-review:?\s+(.*?)-->", re.DOTALL)
ATTR_RE = re.compile(r'(\w+)=("[^"]*"|[^\s]+)')
LENIENT_VERDICT_RE = re.compile(r"verdict=\"?(RECOMMEND[ _-]MERGE|RETURN[ _-]FOR[ _-]REVISION|APPROVE)\b", re.IGNORECASE)
CLOSES_RE = re.compile(r"(?:Closes|Fixes|Resolves)\s+(?:([\w.-]+/[\w.-]+))?#(\d+)", re.IGNORECASE)
MERGE_OK_VERDICTS = {"RECOMMEND MERGE", "APPROVE"}  # как в tools/merge.py
RETURN_VERDICT = "RETURN FOR REVISION"
MAX_TASKS_NO_LIMIT = 2
LETTER_SHIFT = {"L": 0, "C": 1, "S": 2}
POLICY_PATH = Path(__file__).resolve().parent / "merge_policy.json"
# Запасная политика, если `tools/merge_policy.json` нет рядом (копия охранных путей из него).
_FALLBACK_GUARD_COMMON = ["AGENTS.md", "CLAUDE.md", ".claude/settings.json", ".claude/settings.local.json",
                          ".claude/hooks/**", ".codex/**", ".githooks/**", ".github/workflows/**"]
FALLBACK_POLICY = {
    "approvals": {"K0": 1, "K1": 1, "K2": 1, "K3": 2, "K4": 1},
    "k3_relax_hours": 72,
    "repos": {
        "cl4uneck/pig-game-development": {"guard_paths": _FALLBACK_GUARD_COMMON + [
            ".github/scripts/**", "tools/merge", "tools/merge.cmd", "tools/merge.py", "tools/merge_policy.json",
            "tools/lib/**", "tools/install-agent-guards*", "docs/team/humans.txt"]},
        "cl4uneck/pig-game-base": {"guard_paths": list(_FALLBACK_GUARD_COMMON)},
    },
}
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


def collect_snapshot(gh: Any, cfg: dict) -> dict:
    """Собрать снимок GitHub. Только чтение."""
    queue_repo = cfg["queue_repo"]
    issues = [_issue_row(i) for i in _get(gh, f"repos/{queue_repo}/issues", {"state": "all"})
              if "pull_request" not in i]
    prs: list[dict] = []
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
            row["files"] = _pr_files(gh, repo, number)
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
            "repos": dict(cfg["repos"]), "issues": issues, "prs": prs, "claims": claims}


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

_POLICY_CACHE: dict | None = None


def load_policy() -> dict:
    """Политика слияния: `tools/merge_policy.json`, если есть рядом, иначе запасная."""
    global _POLICY_CACHE
    if _POLICY_CACHE is None:
        try:
            data = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
            _POLICY_CACHE = data if isinstance(data, dict) and data.get("repos") else FALLBACK_POLICY
        except (OSError, json.JSONDecodeError):
            _POLICY_CACHE = FALLBACK_POLICY
    return _POLICY_CACHE


def _glob_re(pattern: str) -> re.Pattern:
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


def guard_files(pr: dict, pol: dict | None = None) -> list[str]:
    pol = pol or load_policy()
    repos = pol.get("repos", {})
    repo_pol = repos.get(pr.get("repo")) or next(iter(repos.values()), {})
    pats = [_glob_re(p) for p in repo_pol.get("guard_paths", [])]
    return [f for f in pr.get("files") or [] if any(p.match(f) for p in pats)]


def unquoted(text: str | None) -> str:
    """Текст без цитат (`>`): цитируемый маркер не считается."""
    return "\n".join(line for line in (text or "").splitlines() if not line.lstrip().startswith(">"))


def parse_attrs(text: str) -> dict:
    return {k.lower(): v.strip('"') for k, v in ATTR_RE.findall(text)}


def _norm_verdict(v: str | None) -> str:
    return (v or "").replace("_", " ").replace("-", " ").upper().strip()


def parse_review_markers(body: str | None) -> list[dict]:
    """Маркеры `agent-review` из тела ревью (без цитат), как `merge.py`.

    `verdict` — по правилам `merge.py` (значение атрибута до пробела); `lenient` — старая форма
    `verdict=RECOMMEND MERGE` с пробелом (для возвратов; одобрением она не считается: `merge.py` её отвергает).
    """
    text = unquoted(body)
    out = []
    for m in REVIEW_RE.finditer(text):
        attrs = parse_attrs(m.group(1))
        verdict = _norm_verdict(attrs.get("verdict"))
        if not verdict and re.search(r"^\s*RECOMMEND MERGE\s*$", text, re.MULTILINE):
            verdict = "RECOMMEND MERGE"
        lenient = LENIENT_VERDICT_RE.search(m.group(1))
        out.append({"sha": attrs.get("sha"), "verdict": verdict,
                    "lenient": _norm_verdict(lenient.group(1)) if lenient else verdict,
                    "model": (attrs.get("reviewer_model") or "").lower(),
                    "vendor": (attrs.get("reviewer_vendor") or attrs.get("vendor") or "").lower()})
    return out


def head_marker(r: dict, head: str | None) -> dict | None:
    """Первый маркер ревью, чей `sha` равен голове (полное равенство)."""
    return next((m for m in parse_review_markers(r.get("body")) if head and m["sha"] == head), None)


def review_markers(pr: dict) -> list[dict]:
    """Ревью PR с маркером на голове (`marker` — dict или None), по порядку."""
    out = []
    for r in pr.get("reviews") or []:
        item = dict(r)
        item["marker"] = head_marker(r, pr.get("head"))
        out.append(item)
    return out


def _sorted_reviews(pr: dict) -> list[dict]:
    return sorted((r for r in pr.get("reviews") or [] if isinstance(r, dict)),
                  key=lambda r: r.get("submitted_at") or "")


def latest_reviews(pr: dict) -> dict[str, dict]:
    """Последнее `APPROVED|CHANGES_REQUESTED` каждого ревьюера."""
    latest: dict[str, dict] = {}
    for r in _sorted_reviews(pr):
        if r.get("user") and r.get("state") in ("APPROVED", "CHANGES_REQUESTED"):
            latest[r["user"]] = r
    return latest


def pr_author_meta(pr: dict) -> dict | None:
    """`swarm:pr` с `author_model` и `author_vendor` или None (как `pr_marker` в `merge.py`)."""
    data = lib.parse_marker(unquoted(pr.get("body")), "pr")
    if not data or not data.get("author_model") or not data.get("author_vendor"):
        return None
    return data


def pr_class(labels: list[str], pr: dict | None = None) -> str:
    if "guard-change" in labels or (pr is not None and guard_files(pr)):
        return "K3"
    if "contract-change" in labels:
        return "K2"
    if "human-gate" in labels:
        return "K4"
    return "K0/K1"


def pr_age_hours(pr: dict, now) -> float:
    created = pr.get("created_at")
    return (now - lib.parse_iso(created)).total_seconds() / 3600.0 if created and now else 0.0


def evaluate_approvals(pr: dict, now=None, pol: dict | None = None) -> dict:
    """Правила `evaluate_reviews` из `merge.py`: `{approved, rejected, needed, ok, reasons, class}`."""
    pol = pol or load_policy()
    cls = pr_class(pr.get("labels", []), pr)
    head, author = pr.get("head"), pr.get("author")
    info: dict = {"approved": [], "rejected": [], "reasons": [], "class": cls, "needed": 1,
                  "other_vendor": False, "relaxed": False}
    meta = pr_author_meta(pr)
    if meta is None:
        info["reasons"].append("no_author_marker")
        info["ok"] = False
        info["needed"] = 2 if cls == "K3" else 1
        return info
    latest = latest_reviews(pr)
    for who, r in latest.items():
        if r["state"] == "CHANGES_REQUESTED":
            info["reasons"].append(f"changes_requested:{who}")
    author_model = str(meta["author_model"]).lower()
    author_vendor = str(meta["author_vendor"]).lower()
    approved: dict[str, dict] = {}
    for r in _sorted_reviews(pr):
        who = r.get("user")
        if r.get("state") != "APPROVED" or latest.get(who) is not r:
            continue
        if who == author:
            info["rejected"].append({"login": who, "why": "author"})
        elif who in (pr.get("commit_authors") or []):
            info["rejected"].append({"login": who, "why": "commit_author"})
        elif r.get("commit_id") != head:
            info["rejected"].append({"login": who, "why": "not_on_head"})
        else:
            mk = head_marker(r, head)
            if not mk:
                info["rejected"].append({"login": who, "why": "no_marker"})
            elif mk["verdict"] not in MERGE_OK_VERDICTS:
                info["rejected"].append({"login": who, "why": "verdict"})
            elif not mk["model"]:
                info["rejected"].append({"login": who, "why": "no_reviewer_model"})
            elif mk["model"] == author_model:
                info["rejected"].append({"login": who, "why": "same_model"})
            else:
                approved[who] = mk
    info["approved"] = sorted(approved)
    n = len(approved)
    info["other_vendor"] = any(m["vendor"] and m["vendor"] != author_vendor for m in approved.values())
    if cls == "K3":
        relax = pol.get("k3_relax_hours", 72)
        relaxed = bool(now) and pr_age_hours(pr, now) > relax
        info["relaxed"] = relaxed
        info["needed"] = 1 if relaxed else 2
        if n < info["needed"] or not info["other_vendor"]:
            info["reasons"].append("k3_approvals")
    else:
        info["needed"] = pol.get("approvals", {}).get("K2" if cls == "K2" else "K4" if cls == "K4" else "K1", 1)
        if n < info["needed"]:
            info["reasons"].append("approvals")
    info["ok"] = not info["reasons"]
    return info


def pr_approvals(pr: dict, now=None) -> list[str]:
    """Логины ревьюеров с действующим по правилам `merge.py` одобрением на текущей голове."""
    return evaluate_approvals(pr, now)["approved"]


def approvals_needed(pr: dict, now=None) -> int:
    return evaluate_approvals(pr, now)["needed"]


def blocking_changes(pr: dict) -> list[str]:
    """Ревьюеры с последним `CHANGES_REQUESTED` (на любой голове): `merge.py` такой PR не сливает."""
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
        if r["marker"]["lenient"] == RETURN_VERDICT:
            return {"since": r.get("submitted_at"), "by": user, "via": "agent-review"}
    return None


def stale_returns(pr: dict) -> list[str]:
    """Ревьюеры, чей `CHANGES_REQUESTED` остался на старой голове: нужна повторная проверка."""
    head = pr.get("head")
    return sorted(u for u, r in latest_reviews(pr).items()
                  if r["state"] == "CHANGES_REQUESTED" and r.get("commit_id") != head)


def checks_state(pr: dict) -> str:
    return (pr.get("checks") or {}).get("state", "none")


def merge_ready(pr: dict, now=None) -> tuple[bool, dict]:
    """Кандидат на слияние по правилам `merge.py`: (готов, оценка одобрений)."""
    ev = evaluate_approvals(pr, now)
    ok = (not pr.get("draft") and not pr_return(pr) and not blocking_changes(pr)
          and checks_state(pr) not in ("failure", "pending") and ev["ok"])
    return ok, ev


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
                return l[4:]
        v = self.meta[n].get("for") or self.human_meta[n].get("for")
        return str(v) if v else None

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
        queue_repo = str(self.snap.get("queue_repo", "")).lower()
        for m in CLOSES_RE.finditer(unquoted(pr.get("body"))):
            repo = (m.group(1) or "").lower()
            if (repo and repo == queue_repo) or (not repo and str(pr.get("repo", "")).lower() == queue_repo):
                return int(m.group(2))
        return None

    def pr_row(self, pr: dict) -> dict:
        marker = lib.parse_marker(pr.get("body"), "pr") or {}
        issue = self.pr_issue(pr)
        task_id = marker.get("task_id") or (self.ids.get(issue) if issue else None)
        ev = evaluate_approvals(pr, self.now)
        return {
            "repo": pr["repo"], "pr": pr["number"], "title": pr.get("title"), "issue": issue, "task_id": task_id,
            "author": pr.get("author"), "author_model": marker.get("author_model"),
            "author_vendor": marker.get("author_vendor"), "session": marker.get("session"),
            "head": pr.get("head"), "labels": pr.get("labels", []),
            "class": pr_class(pr.get("labels", []), pr), "checks": checks_state(pr),
            "approvals": len(ev["approved"]), "approvals_needed": ev["needed"],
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
        if merge_ready(pr, q.now)[0]:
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
        if merge_ready_approvals(pr, q.now):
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


def merge_ready_approvals(pr: dict, now) -> bool:
    """Одобрений по правилам `merge.py` достаточно и возврата нет (ревью больше не нужно)."""
    return evaluate_approvals(pr, now)["ok"]


def cmd_merge_queue(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    rows = []
    for pr in q.prs:
        marker = lib.parse_marker(unquoted(pr.get("body")), "pr") or {}
        ok, ev = merge_ready(pr, q.now)
        if not ok:
            continue
        if marker.get("session") and marker.get("session") == a.session:
            continue
        if "human-gate" in pr.get("labels", []) and "accepted" not in pr.get("labels", []):
            continue
        row = q.pr_row(pr)
        row["approved_by"] = ev["approved"]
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
        if not q.is_open(n) or not q.is_queue_issue(n) or q.is_lock(n) or (
                not q.meta[n] and not q.human_meta[n] and not q.has_task_type(n)):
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
    candidates = shift_ties(candidates, letter, sorted(set(q.participants.values())))
    ordinary_empty = not candidates
    limit_unknown = a.left_pct is None
    max_effective = a.max
    if limit_unknown:
        max_effective = MAX_TASKS_NO_LIMIT if a.max is None else min(a.max, MAX_TASKS_NO_LIMIT)
    if max_effective is not None:
        candidates = candidates[:max_effective]
    takeovers = []
    suppressed = None
    if own_claims >= q.limits.get("tasks_per_contributor", 3):
        suppressed = "claim_limit"
    else:
        for n, claim in sorted(q.claims.items()):
            if claim.get("holder") == handle or n not in q.issues or not q.is_open(n) or q.is_lock(n):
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
    if limit_unknown:
        result["hint"] = "limit_unknown_max_2_tasks"
        result["max_effective"] = max_effective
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


def cmd_check(q: Queue, a: argparse.Namespace) -> tuple[int, dict]:
    problems: list[dict] = []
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
    p.add_argument("--session-log", default=None, help="лог сессии для событий (приоритет над PIG_SESSION_LOG)")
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
