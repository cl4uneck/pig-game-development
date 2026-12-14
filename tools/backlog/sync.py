#!/usr/bin/env python3
"""Сверка бэклога `backlog/M<n>.yaml` со снимком очереди GitHub, граф зависимостей и лимит WIP.

Команды (по умолчанию `sync`; вывод — JSON в stdout, если не задан `--format`):
  sync [--backlog F] (--snapshot F | --live) [--wip-limit N]
  graph [--backlog F] [--kb F] [--snapshot F] [--format json|text|mermaid|dot]
  wip (--snapshot F | --live) [--wip-limit N]

`sync.py` только читает: GitHub не мутирует ни один режим. Для `sync` и `wip` нужен ровно один
источник снимка: `--snapshot` читает готовый файл (офлайн-режим для тестов и CI), `--live` собирает
свежий снимок через `tools/swarm_queue.py snapshot` во временный уникальный каталог. `graph`
обращается к GitHub не умеет и принимает только `--snapshot` (или ни одного флага).
Коды возврата: 0 — успех, 1 — расхождение с лимитом WIP или ошибка графа/валидации бэклога,
2 — ошибка сети, файла снимка или неверные флаги CLI.

Весь JSON печатается с `ensure_ascii=True`, все файлы читаются как UTF-8: вывод не падает
при `PYTHONIOENCODING=cp1251` (урок ревью #94 / PR #366).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarm_lib
from validate_backlog import DEFAULT_BACKLOG, read_yaml, validate

EXIT_OK, EXIT_INVALID, EXIT_NETWORK = 0, 1, 2
ACTIVE_LABELS = ("status:claimed", "status:in-review")
STATUS_LABELS = {"status:ready": "ready", "status:blocked": "blocked",
                 "status:claimed": "claimed", "status:in-review": "in_review"}
TITLE_ID = re.compile(r"^\[([^\]\s]+)\]")


class SyncError(Exception):
    """Ошибка данных снимка или бэклога (код 1)."""


class NetworkError(Exception):
    """Ошибка сети, файла снимка или флагов CLI (код 2)."""


class CliError(NetworkError):
    """Неверное сочетание флагов CLI: снимок не читается и GitHub не трогается (код 2)."""


# --------------------------------------------------------------------------- снимок

def load_snapshot(path: Path) -> dict:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise NetworkError(f"снимок не прочитан: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SyncError(f"{path}: снимок не разобран как JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        raise SyncError(f"{path}: файл не похож на снимок очереди (нет списка issues)")
    return data


def issue_id(issue: dict) -> str | None:
    body = issue.get("body")
    for name in ("task", "human"):
        meta = swarm_lib.parse_marker(body, name)
        if meta and isinstance(meta.get("id"), str) and meta["id"].strip():
            return meta["id"].strip()
    match = TITLE_ID.match(issue.get("title") or "")
    return match.group(1) if match else None


def issue_deps(issue: dict) -> list[str]:
    for name in ("task", "human"):
        meta = swarm_lib.parse_marker(issue.get("body"), name)
        if meta:
            return [str(d).strip() for d in (meta.get("depends_on") or []) if str(d).strip()]
    return []


def index_issues(snapshot: dict) -> dict[str, dict]:
    """ID -> issue; при дубле — меньший номер (как `swarm_seed.build_index`)."""
    index: dict[str, dict] = {}
    for issue in sorted(snapshot["issues"], key=lambda i: i.get("number") or 0):
        if "pull_request" in issue:
            continue
        sid = issue_id(issue)
        if sid and sid not in index:
            index[sid] = issue
    return index


def github_status(issue: dict) -> str:
    if issue.get("state") == "closed":
        return "done" if issue.get("state_reason") in ("completed", None) else "closed"
    labels = swarm_lib.label_names(issue)
    for label in ACTIVE_LABELS:
        if label in labels:
            return STATUS_LABELS[label]
    for label, status in STATUS_LABELS.items():
        if label in labels:
            return status
    return "none"


def is_done(issue: dict) -> bool:
    return issue.get("state") == "closed" and issue.get("state_reason") in ("completed", None)


# --------------------------------------------------------------------------- sync

def cmd_sync(backlog: Path, snapshot: dict, wip_limit: int | None) -> dict:
    data = read_yaml(backlog)
    milestone = data["milestone"]
    tasks = data["tasks"]
    index = index_issues(snapshot)
    backlog_ids = {card["id"] for card in tasks}
    report: dict = {"ok": True, "command": "sync", "backlog": str(backlog), "milestone": milestone,
                    "snapshot_now": snapshot.get("now"), "counts": {}, "errors": [],
                    "in_sync": [], "missing_in_github": [], "extra_in_github": [],
                    "status_drift": [], "deps_drift": [], "deferred": [], "wip": None}
    active = 0
    for card in tasks:
        task_id, status = card["id"], card["status"]
        if status == "deferred":
            report["deferred"].append(task_id)
            continue
        active += 1
        issue = index.get(task_id)
        if issue is None:
            report["missing_in_github"].append({"id": task_id})
            continue
        number = issue.get("number")
        gh_status = github_status(issue)
        drift = False
        if status != gh_status:
            report["status_drift"].append({"id": task_id, "issue": number,
                                           "backlog": status, "github": gh_status})
            drift = True
        gh_deps = sorted(issue_deps(issue))
        local_deps = sorted(str(d) for d in card.get("depends_on") or [])
        if gh_deps != local_deps:
            report["deps_drift"].append({"id": task_id, "issue": number,
                                         "backlog": local_deps, "github": gh_deps})
            drift = True
        if not drift:
            report["in_sync"].append({"id": task_id, "issue": number})
    for sid, issue in sorted(index.items()):
        if sid in backlog_ids:
            continue
        if milestone in swarm_lib.label_names(issue):
            report["extra_in_github"].append({"id": sid, "issue": issue.get("number")})
    for key in ("in_sync", "missing_in_github", "extra_in_github", "status_drift", "deps_drift"):
        report["counts"][key] = len(report[key])
    report["counts"].update(cards=len(tasks), active=active, deferred=len(report["deferred"]))
    if wip_limit is not None:
        report["wip"] = cmd_wip(snapshot, wip_limit)
        report["ok"] = report["ok"] and report["wip"]["ok"]
    return report


# --------------------------------------------------------------------------- WIP

def participant_of(issue: dict, claim: dict | None, cfg: dict) -> str:
    """Буква исполнителя: клейм (`letter` → `holder`) → известный assignee → `unassigned`."""
    participants = cfg.get("participants") or {}
    if claim:
        letter = swarm_lib.normalize_letter(claim.get("letter"), cfg)
        if isinstance(letter, str) and letter:
            return letter
        holder = claim.get("holder")
        if isinstance(holder, str) and holder:
            return participants.get(holder, holder)
    for login in swarm_lib.assignee_logins(issue):
        if login in participants:
            return participants[login]
    return "unassigned"


def active_wip(snapshot: dict) -> tuple[dict[str, int], list[dict]]:
    """(счёт по участникам, список активных issue).

    Активны: метки claimed/in-review ИЛИ запись в `claims` любого состояния (`fresh`/`stale`/
    `expired`) — как `swarm_queue.Queue.active_zone_issues`: при `release --to in-review` ref
    клейма снимается, а при отставшей метке `status:ready` клейм переживает метку.
    """
    claims = {c["issue"]: c for c in snapshot.get("claims") or [] if c.get("issue") is not None}
    cfg = swarm_lib.load_config()
    counts: dict[str, int] = {}
    active: list[dict] = []
    for issue in snapshot["issues"]:
        number = issue.get("number")
        if issue.get("state") != "open" or "pull_request" in issue:
            continue
        claim = claims.get(number)
        labels = swarm_lib.label_names(issue)
        if not ({*ACTIVE_LABELS} & set(labels)) and claim is None:
            continue
        participant = participant_of(issue, claim, cfg)
        counts[participant] = counts.get(participant, 0) + 1
        active.append({"issue": number, "id": issue_id(issue), "participant": participant,
                       "status": github_status(issue), "claim_state": (claim or {}).get("state")})
    return counts, active


def cmd_wip(snapshot: dict, limit: int | None) -> dict:
    if limit is None:
        limits = swarm_lib.load_config().get("limits") or {}
        limit = limits.get("wip_total")
    counts, active = active_wip(snapshot)
    total = len(active)
    violators = []
    if limit is not None:
        if total > limit:
            violators.append({"scope": "total", "participant": None, "count": total, "limit": limit})
        for participant, count in sorted(counts.items()):
            if count > limit:
                violators.append({"scope": "participant", "participant": participant,
                                  "count": count, "limit": limit})
    return {"ok": not violators, "command": "wip", "limit": limit, "total": total,
            "per_participant": dict(sorted(counts.items())), "violators": violators,
            "active": active}


# --------------------------------------------------------------------------- граф

def build_graph(tasks: list[dict], snapshot: dict | None) -> dict:
    """Граф активных карточек: топосортировка, критический путь, готовые и заблокированные."""
    index = index_issues(snapshot) if snapshot else {}
    by_id = {card["id"]: card for card in tasks}
    done = {card["id"] for card in tasks if card["status"] == "done"}
    for sid, issue in index.items():
        if is_done(issue):
            done.add(sid)

    order: list[str] = []
    state: dict[str, int] = {}

    def visit(card: dict) -> None:
        if state.get(card["id"]):
            return
        state[card["id"]] = 1
        for dep in card.get("depends_on") or []:
            if dep in by_id:
                visit(by_id[dep])
        order.append(card["id"])

    for card in tasks:
        visit(card)

    length: dict[str, int] = {}
    prev: dict[str, str | None] = {}
    for task_id in order:
        best = None
        for dep in by_id[task_id].get("depends_on") or []:
            if dep in by_id and (best is None or length[dep] > length[best]):
                best = dep
        length[task_id] = 1 + (length[best] if best else 0)
        prev[task_id] = best
    critical: list[str] = []
    if order:
        end = max(order, key=lambda task_id: length[task_id])
        while end:
            critical.append(end)
            end = prev[end]
        critical.reverse()

    ready: list[str] = []
    blocked: list[dict] = []
    for card in tasks:
        task_id = card["id"]
        unmet = [dep for dep in card.get("depends_on") or [] if dep not in done]
        if unmet:
            blocked.append({"id": task_id, "unmet_deps": unmet})
        else:
            ready.append(task_id)
    return {"topo_order": order, "critical_path": critical, "critical_path_length": len(critical),
            "ready_to_start": ready, "blocked": blocked, "nodes": len(tasks)}


def render_text(graph: dict, backlog: Path) -> str:
    lines = [
        f"Бэклог: {backlog}",
        f"Задач в графе: {graph['nodes']}",
        f"Готовы к старту ({len(graph['ready_to_start'])}): " + ", ".join(graph["ready_to_start"]),
        f"Заблокированы ({len(graph['blocked'])}):",
    ]
    lines.extend(f"  {item['id']} -> unmet: {', '.join(item['unmet_deps'])}" for item in graph["blocked"])
    lines.append("Критический путь ("
                 f"{graph['critical_path_length']}): " + " -> ".join(graph["critical_path"]))
    lines.append("Топосортировка: " + ", ".join(graph["topo_order"]))
    return "\n".join(lines)


def render_mermaid(graph: dict, tasks_by_id: dict) -> str:
    lines = ["graph TD"]
    for task_id in graph["topo_order"]:
        for dep in tasks_by_id[task_id].get("depends_on") or []:
            if dep in tasks_by_id:
                lines.append(f'  "{dep}" --> "{task_id}"')
    for task_id in graph["ready_to_start"]:
        lines.append(f'  style "{task_id}" fill:#9f9')
    return "\n".join(lines)


def render_dot(graph: dict, tasks_by_id: dict) -> str:
    lines = ["digraph backlog {"]
    for task_id in graph["topo_order"]:
        for dep in tasks_by_id[task_id].get("depends_on") or []:
            if dep in tasks_by_id:
                lines.append(f'  "{dep}" -> "{task_id}";')
    lines.append("}")
    return "\n".join(lines)


def cmd_graph(backlog: Path, kb: Path | None, snapshot: dict | None) -> tuple[dict, int]:
    report, data = validate(backlog, kb)
    if data is None:
        return {"ok": False, "command": "graph", "backlog": str(backlog),
                "errors": report["errors"]}, EXIT_INVALID
    tasks = [card for card in data["tasks"] if card["status"] != "deferred"]
    graph = build_graph(tasks, snapshot)
    graph.update(ok=True, command="graph", backlog=str(backlog), nodes_total=len(data["tasks"]),
                 deferred=len(data["tasks"]) - len(tasks), errors=[])
    return graph, EXIT_OK


# --------------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sync.py", description=__doc__.split("\n")[0])
    parser.add_argument("command", nargs="?", choices=("sync", "graph", "wip"), default="sync")
    parser.add_argument("--backlog", type=Path, default=DEFAULT_BACKLOG, help="бэклог M<n>.yaml")
    parser.add_argument("--snapshot", type=Path,
                        help="файл снимка очереди (офлайн); для sync/wip — ровно один источник с "
                             "--live, для graph — единственный")
    parser.add_argument("--live", action="store_true",
                        help="собрать свежий снимок через tools/swarm_queue.py snapshot (только чтение); "
                             "ровно один источник с --snapshot")
    parser.add_argument("--kb", type=Path, help="checkout pig-game-base для валидации графа")
    parser.add_argument("--wip-limit", type=int, help="лимит WIP: суммарно и на участника")
    parser.add_argument("--format", choices=("json", "text", "mermaid", "dot"), default="json")
    parser.add_argument("--json", action="store_true", help="вывести JSON (формат по умолчанию)")
    return parser


def fetch_live_snapshot() -> dict:
    """Свежий снимок через `swarm_queue.py snapshot` в уникальный временный каталог (убирается сам)."""
    with tempfile.TemporaryDirectory(prefix="pig-backlog-sync-") as tmp:
        path = Path(tmp) / "snapshot.json"
        result = subprocess.run(
            [sys.executable, str(TOOLS / "swarm_queue.py"), "snapshot", "--out", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()[:300]
            raise NetworkError(f"swarm_queue snapshot: rc={result.returncode}: {detail}")
        return load_snapshot(path)


def snapshot_source(args: argparse.Namespace) -> str | None:
    """Проверяет флаги источника: `graph` без `--live`, для `sync`/`wip` ровно один из двух."""
    if args.command == "graph":
        if args.live:
            raise CliError("graph не обращается к GitHub: снимок передавай флагом --snapshot FILE, "
                           "флаг --live убери")
        return "snapshot" if args.snapshot is not None else None
    if args.snapshot is not None and args.live:
        raise CliError("--snapshot и --live взаимно исключаются: нужен ровно один источник снимка")
    if args.snapshot is None and not args.live:
        raise CliError("нужен ровно один источник снимка: --snapshot FILE (офлайн) "
                       "или --live (свежий снимок через swarm_queue.py, только чтение)")
    return "live" if args.live else "snapshot"


def main() -> int:
    args = build_parser().parse_args()
    try:
        source = snapshot_source(args)
        if args.command == "graph":
            snapshot = load_snapshot(args.snapshot) if source else None
            report, code = cmd_graph(args.backlog, args.kb, snapshot)
        else:
            snapshot = fetch_live_snapshot() if source == "live" else load_snapshot(args.snapshot)
            report = (cmd_wip(snapshot, args.wip_limit) if args.command == "wip"
                      else cmd_sync(args.backlog, snapshot, args.wip_limit))
            code = EXIT_OK if report["ok"] else EXIT_INVALID
        if args.command == "graph" and code == EXIT_OK and not args.json and args.format != "json":
            data = read_yaml(args.backlog)
            tasks_by_id = {card["id"]: card for card in data["tasks"] if card["status"] != "deferred"}
            if args.format == "text":
                print(render_text(report, args.backlog))
            elif args.format == "mermaid":
                print(render_mermaid(report, tasks_by_id))
            else:
                print(render_dot(report, tasks_by_id))
            return code
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return code
    except CliError as exc:
        print(f"sync.py: error: {exc}", file=sys.stderr)
        return EXIT_NETWORK
    except (SyncError, ValueError) as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)]}, ensure_ascii=True, indent=2))
        return EXIT_INVALID
    except NetworkError as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)]}, ensure_ascii=True, indent=2))
        return EXIT_NETWORK


if __name__ == "__main__":
    sys.exit(main())