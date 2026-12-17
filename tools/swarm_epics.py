#!/usr/bin/env python3
"""Эпики майлстоунов («Маяк»): чтение и проверка `pig-game-base/production/roadmap/epics.json`.

Команды (вывод — JSON в stdout):
  validate [--epics-file F]                 проверить схему epics.v1 (код 1 — ошибки)
  list     [--epics-file F] [--status S] [--milestone M#]
  show     EPIC_ID [--epics-file F]
  depth    TASK_ID                          проверить глубину подзадачи (код 1 — глубже одного уровня)

Поиск файла: `--epics-file`, затем `PIG_EPICS_FILE`, затем `$PIG_KB_PATH/production/roadmap/epics.json`,
затем `<repo>/../pig-game-base/...` и `<repo>/../../pig-game-base/...` (worktree в `worktrees/`).
Только stdlib, Python 3.10+.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import os
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
EPICS_REL = Path("production") / "roadmap" / "epics.json"
SCHEMA_VERSION = "epics.v1"
STATUSES = ("locked", "slicing", "sealed", "done")
EXIT_OK, EXIT_INVALID = 0, 1


class EpicsError(Exception):
    """Файл эпиков не найден, не читается или не проходит схему."""


# --------------------------------------------------------------------------- поиск и чтение

def candidate_paths(repo_root: Path | None = None) -> list[Path]:
    """Кандидаты на `epics.json` в порядке приоритета (без явного `--epics-file`)."""
    root = Path(repo_root) if repo_root else REPO_ROOT
    out: list[Path] = []
    env_file = os.environ.get("PIG_EPICS_FILE")
    if env_file:
        out.append(Path(env_file))
    kb = os.environ.get("PIG_KB_PATH")
    if kb:
        out.append(Path(kb) / EPICS_REL)
    out.append(root.parent / "pig-game-base" / EPICS_REL)
    out.append(root.parent.parent / "pig-game-base" / EPICS_REL)
    return out


def find_epics_file(explicit: str | os.PathLike | None = None, repo_root: Path | None = None) -> Path | None:
    """Путь к `epics.json` или None. Явный путь возвращается как есть (наличие проверит загрузка)."""
    if explicit:
        return Path(explicit)
    for path in candidate_paths(repo_root):
        if path.is_file():
            return path
    return None


def load_epics(path: str | os.PathLike | None = None, validate: bool = True) -> dict:
    """Прочитать epics.json; при `validate` ошибки схемы поднимают EpicsError."""
    found = find_epics_file(path)
    if found is None:
        raise EpicsError("epics.json не найден (укажите --epics-file или PIG_KB_PATH)")
    try:
        data = json.loads(Path(found).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EpicsError(f"не прочитан {found}: {exc}") from exc
    if validate:
        errors = validate_epics_data(data)
        if errors:
            raise EpicsError(f"{found}: " + "; ".join(errors))
    return data


# --------------------------------------------------------------------------- проверка схемы

def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_epics_data(data: Any) -> list[str]:
    """Список ошибок схемы epics.v1 (пусто — файл годен)."""
    if not isinstance(data, dict):
        return ["корень epics.json должен быть объектом"]
    errors: list[str] = []
    if data.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version={data.get('schema_version')!r}, ожидается {SCHEMA_VERSION!r}")
    milestones = data.get("milestones", {})
    if not isinstance(milestones, dict):
        errors.append("milestones должен быть объектом")
        milestones = {}
    epics = data.get("epics")
    if not isinstance(epics, list):
        return errors + ["epics должен быть массивом"]
    ids: dict[str, int] = {}
    for epic in epics:
        if isinstance(epic, dict) and isinstance(epic.get("id"), str):
            ids[epic["id"]] = ids.get(epic["id"], 0) + 1
    for eid, n in ids.items():
        if n > 1:
            errors.append(f"{eid}: id повторяется {n} раза")
    for i, epic in enumerate(epics):
        if not isinstance(epic, dict):
            errors.append(f"epics[{i}]: не объект")
            continue
        eid = epic.get("id")
        pre = f"{eid if isinstance(eid, str) and eid else f'epics[{i}]'}: "
        if not isinstance(eid, str) or not eid.strip():
            errors.append(pre + "пустой id")
        elif "." in eid:
            errors.append(pre + "id эпика не должен содержать точку (точка отделяет подзадачу)")
        ms = epic.get("milestone")
        if not isinstance(ms, str) or not ms:
            errors.append(pre + "нет milestone")
        elif milestones and ms not in milestones:
            errors.append(pre + f"milestone {ms} нет в разделе milestones")
        if not isinstance(epic.get("title"), str) or not epic["title"].strip():
            errors.append(pre + "пустой title")
        if epic.get("status") not in STATUSES:
            errors.append(pre + f"status={epic.get('status')!r}, допустимо: {'|'.join(STATUSES)}")
        budget, cap = epic.get("budget_tasks"), epic.get("hard_cap")
        if not _is_int(budget) or budget < 1:
            errors.append(pre + f"budget_tasks={budget!r}: нужно целое ≥ 1")
        if not _is_int(cap):
            errors.append(pre + f"hard_cap={cap!r}: нужно целое")
        elif _is_int(budget) and cap < budget:
            errors.append(pre + f"hard_cap={cap} меньше budget_tasks={budget}")
        base = epic.get("baseline_pct", 0)
        if not (_is_int(base) or isinstance(base, float)) or isinstance(base, bool) or not 0 <= base <= 100:
            errors.append(pre + f"baseline_pct={base!r}: нужно число 0..100")
        deps = epic.get("depends_on", [])
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            errors.append(pre + "depends_on должен быть массивом строк")
        else:
            for dep in deps:
                if dep not in ids:
                    errors.append(pre + f"depends_on: эпик {dep} не найден")
                elif dep == eid:
                    errors.append(pre + "зависит сам от себя")
        existing = epic.get("existing_open_issues", [])
        if not isinstance(existing, list) or not all(_is_int(n) for n in existing):
            errors.append(pre + "existing_open_issues должен быть массивом номеров issues")
        report = epic.get("report_path")
        if not isinstance(report, str) or not report.strip():
            errors.append(pre + "пустой report_path")
        deliverables = epic.get("deliverables")
        if not isinstance(deliverables, list) or not deliverables:
            errors.append(pre + "нет deliverables")
            continue
        seen: set[str] = set()
        total = 0
        for j, d in enumerate(deliverables):
            if not isinstance(d, dict):
                errors.append(pre + f"deliverables[{j}]: не объект")
                continue
            did = d.get("id")
            if not isinstance(did, str) or not did.strip():
                errors.append(pre + f"deliverables[{j}]: пустой id")
            elif did in seen:
                errors.append(pre + f"веха {did} повторяется")
            else:
                seen.add(did)
            weight = d.get("weight")
            if not _is_int(weight) or weight <= 0:
                errors.append(pre + f"веха {did}: weight={weight!r}, нужно целое > 0")
            else:
                total += weight
            if not isinstance(d.get("done", False), bool):
                errors.append(pre + f"веха {did}: done должен быть bool")
        if total != 100:
            errors.append(pre + f"сумма весов вех = {total}, должна быть 100")
    return errors


# --------------------------------------------------------------------------- выборки

def epics_list(data: dict) -> list[dict]:
    return [e for e in data.get("epics", []) if isinstance(e, dict)]


def get_epic(data: dict, epic_id: str) -> dict | None:
    return next((e for e in epics_list(data) if e.get("id") == epic_id), None)


def get_deliverable(epic: dict, deliverable_id: str) -> dict | None:
    return next((d for d in epic.get("deliverables", []) if isinstance(d, dict) and d.get("id") == deliverable_id),
                None)


def slicing_epics(data: dict, milestone: str | None = None) -> list[dict]:
    """Эпики, из которых сейчас разрешена нарезка (`status == "slicing"`)."""
    return [e for e in epics_list(data) if e.get("status") == "slicing"
            and (milestone is None or e.get("milestone") == milestone)]


def check_epic_subtask_depth(task_id: str, epic_id: str | None = None) -> str | None:
    """Ошибка, если ID подзадачи глубже одного уровня после базового ID (`M3-E2.1` ок, `M3-E2.1.2` — нет)."""
    if not isinstance(task_id, str) or not task_id:
        return "пустой id задачи"
    if epic_id and task_id.startswith(epic_id + "."):
        rest = task_id[len(epic_id) + 1:]
        parts = rest.split(".")
    else:
        parts = task_id.split(".")[1:]
    if any(p == "" for p in parts):
        return f"id {task_id}: пустой сегмент после точки"
    if len(parts) > 1:
        return f"id {task_id}: глубина подзадачи {len(parts)} > 1 (допустимо `<ID>.<N>`, без `.1.2`)"
    return None


# --------------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="swarm_epics", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="проверить схему epics.v1")
    v.add_argument("--epics-file")
    ls = sub.add_parser("list", help="список эпиков")
    ls.add_argument("--epics-file")
    ls.add_argument("--status", choices=STATUSES)
    ls.add_argument("--milestone")
    sh = sub.add_parser("show", help="один эпик")
    sh.add_argument("epic_id")
    sh.add_argument("--epics-file")
    d = sub.add_parser("depth", help="проверить глубину ID подзадачи")
    d.add_argument("task_id")
    d.add_argument("--epic")
    return p


def run(argv: list[str]) -> tuple[int, dict]:
    args = build_parser().parse_args(argv)
    if args.cmd == "depth":
        err = check_epic_subtask_depth(args.task_id, args.epic)
        return (EXIT_INVALID if err else EXIT_OK), {"ok": err is None, "task_id": args.task_id, "error": err}
    try:
        data = load_epics(args.epics_file, validate=False)
    except EpicsError as exc:
        return EXIT_INVALID, {"ok": False, "errors": [str(exc)]}
    errors = validate_epics_data(data)
    if args.cmd == "validate":
        counts: dict[str, int] = {s: 0 for s in STATUSES}
        for e in epics_list(data):
            if e.get("status") in counts:
                counts[e["status"]] += 1
        return (EXIT_INVALID if errors else EXIT_OK), {"ok": not errors, "errors": errors,
                                                       "epics": len(epics_list(data)), "by_status": counts}
    if errors:
        return EXIT_INVALID, {"ok": False, "errors": errors}
    if args.cmd == "list":
        rows = [{"id": e["id"], "milestone": e["milestone"], "status": e["status"], "title": e["title"],
                 "budget_tasks": e["budget_tasks"], "hard_cap": e["hard_cap"]}
                for e in epics_list(data)
                if (args.status is None or e["status"] == args.status)
                and (args.milestone is None or e["milestone"] == args.milestone)]
        return EXIT_OK, {"ok": True, "epics": rows}
    epic = get_epic(data, args.epic_id)
    if epic is None:
        return EXIT_INVALID, {"ok": False, "errors": [f"эпик {args.epic_id} не найден"]}
    return EXIT_OK, {"ok": True, "epic": epic}


def main(argv: list[str] | None = None) -> int:
    code, result = run(list(sys.argv[1:] if argv is None else argv))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
