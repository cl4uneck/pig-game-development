#!/usr/bin/env python3
"""Проверка схемы, графа и покрытия таблиц роадмапы."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import card_validation

DEFAULT_BACKLOG = ROOT / "backlog/M2.yaml"
SCHEMA = ROOT / "backlog/schema.json"
ROADMAP = Path("production/roadmap/README.md")
PARALLEL = Path("production/roadmap/parallel-plan.md")
QUEUE_SNAPSHOT = Path("production/swarm/queue-seed-2026-12-10.json")
ROADMAP_ID = re.compile(r"\d+\.\d+[a-z]?(?:\.\d+)*\+?")
PARALLEL_ID = re.compile(r"([A-Z]\d+[a-z]?)(?:\s*\(.*\))?")


def kb_path(explicit: Path | None) -> Path:
    configured = explicit or os.environ.get("PIG_KB_PATH")
    if configured:
        return Path(configured)
    for parent in ROOT.parents:
        candidate = parent / "pig-game-base"
        if (candidate / ROADMAP).is_file():
            return candidate
    raise ValueError("pig-game-base не найден. Укажите --kb или PIG_KB_PATH.")


def roadmap_rows(path: Path, milestone: str) -> set[str]:
    heading = re.compile(r"^##\s+" + re.escape(milestone) + r"\.(?:\s|$)")
    in_section = False
    ids = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            if in_section:
                break
            in_section = bool(heading.match(line))
        if in_section and line.startswith("|"):
            cell = line.split("|", 2)[1]
            task_id = re.sub(r"<[^>]+>", "", cell).strip()
            if ROADMAP_ID.fullmatch(task_id):
                ids.add(task_id)
    if not ids:
        raise ValueError(f"{path}: не найдены строки {milestone}")
    return ids


def parallel_rows(path: Path, milestone: str) -> set[str]:
    ids = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = line.split("|", 3)
        if len(cells) == 4 and not cells[0].strip() and cells[2].strip() == milestone:
            match = PARALLEL_ID.fullmatch(cells[1].strip())
            if not match:
                raise ValueError(f"{path}: неизвестный формат ID: {cells[1].strip()}")
            ids.add(match[1])
    if not ids and milestone == "M2":
        raise ValueError(f"{path}: не найдены строки {milestone}")
    return ids


def coverage(expected: set[str], actual: set[str]) -> dict:
    covered = len(expected & actual)
    return {
        "covered": covered,
        "total": len(expected),
        "coverage": round(100 * covered / len(expected), 2) if expected else None,
        "missing": sorted(expected - actual),
    }


def read_yaml(path: Path):
    import yaml

    class UniqueKeyLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            mapping = super().construct_mapping(node, deep)
            if len(mapping) != len(node.value):
                raise yaml.constructor.ConstructorError(
                    None, None, "повторяющийся ключ YAML", node.start_mark,
                )
            return mapping

    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def validate_external_graph(tasks: list[dict], snapshot: dict[str, dict], external: set[str]) -> None:
    """Сверить транзитивные зависимости деклараций за границей бэклога."""
    graph = {task["id"]: task["depends_on"] for task in tasks}
    pending = sorted(external)
    while pending:
        task_id = pending.pop()
        if task_id in graph:
            continue
        if task_id not in snapshot:
            raise ValueError(f"транзитивная зависимость {task_id} отсутствует в снимке очереди")
        deps = snapshot[task_id]["depends_on"]
        graph[task_id] = deps
        pending.extend(dep for dep in deps if dep not in graph)
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise ValueError("цикл зависимостей через снимок очереди: " + " -> ".join(exc.args[1])) from exc


def validate(path: Path, kb: Path | None) -> tuple[dict, dict | None]:
    report = {"ok": False, "errors": []}
    errors = report["errors"]
    try:
        from jsonschema import Draft202012Validator

        data = read_yaml(path)
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        validator = Draft202012Validator(schema)
        for error in sorted(validator.iter_errors(data), key=lambda error: error.json_path):
            errors.append(f"{error.json_path}: {error.message}")
        if errors:
            return report, None

        kb = kb_path(kb)
        milestone = data["milestone"]
        tasks = data["tasks"]
        ids = {task["id"] for task in tasks}
        mapped = {row for task in tasks for row in task["roadmap_rows"]}
        expected_roadmap = roadmap_rows(kb / ROADMAP, milestone)
        expected_parallel = parallel_rows(kb / PARALLEL, milestone)
        report["roadmap"] = coverage(expected_roadmap, mapped)
        report["parallel_plan"] = coverage(expected_parallel, ids)
        report.update(milestone=milestone, coverage=report["roadmap"]["coverage"], tasks=len(tasks))
        for section in ("roadmap", "parallel_plan"):
            missing = report[section]["missing"]
            if missing:
                errors.append(f"{section}: отсутствуют строки {', '.join(missing)}")
        if unknown := mapped - expected_roadmap:
            errors.append(f"roadmap: неизвестные строки {', '.join(sorted(unknown))}")

        external = set(data["external_dependencies"])
        snapshot, _ = card_validation.load_seed(kb / QUEUE_SNAPSHOT)
        snapshot_by_id = {task["id"]: task for task in snapshot}
        if unknown := external - snapshot_by_id.keys():
            errors.append(f"нет в снимке очереди: {', '.join(sorted(unknown))}")
        if overlaps := external & (ids | expected_parallel | expected_roadmap):
            errors.append(f"внешними объявлены локальные ID: {', '.join(sorted(overlaps))}")
        for task in tasks:
            task_id = task["id"]
            if task["milestone"] != milestone:
                errors.append(f"{task_id}: milestone отличается от {milestone}")
            # The imported card schema names JSON. This repository stores the same
            # DoD identifiers as YAML (see tools/migrate/path-map.json).
            if not (ROOT / task["dod"]).with_suffix(".yaml").is_file():
                errors.append(f"{task_id}: отсутствует DoD {task['dod']}")
        deferred = {task["id"] for task in tasks if task["status"] == "deferred"}
        seed = card_validation.validate_seed(tasks, known_ids=external & snapshot_by_id.keys())
        errors.extend(seed["errors"])
        for task in tasks:
            if task["status"] in ("ready", "blocked") and (waiting := deferred.intersection(task["depends_on"])):
                errors.append(f"{task['id']}: зависит от отложенных карточек: {', '.join(sorted(waiting))}")
        if not errors:
            validate_external_graph(tasks, snapshot_by_id, external)
        report["ok"] = not errors
        return report, data if report["ok"] else None
    except ImportError as exc:
        errors.append(f"{exc}. Установите зависимости из tools/backlog/requirements.txt.")
    except (OSError, ValueError, card_validation.SeedError) as exc:
        errors.append(str(exc))
    return report, None


def command_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("backlog", nargs="?", type=Path, default=DEFAULT_BACKLOG)
    parser.add_argument("--kb", type=Path, help="checkout pig-game-base с роадмапой и снимком очереди")
    parser.add_argument("--json", action="store_true", help="отчёт JSON (формат по умолчанию)")
    return parser


def main() -> int:
    args = command_parser(__doc__).parse_args()
    report, _ = validate(args.backlog, args.kb)
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
