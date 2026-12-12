#!/usr/bin/env python3
"""Собирает локальный план карточек в формате swarm_seed.py."""

import json
import sys

sys.dont_write_bytecode = True

from validate_backlog import command_parser, swarm_seed, validate


def main() -> int:
    parser = command_parser(__doc__)
    parser.add_argument("--dry-run", action="store_true", help="локальный план (единственный режим)")
    args = parser.parse_args()
    report, data = validate(args.backlog, args.kb)
    if data is None:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    tasks, excluded = [], []
    for task in swarm_seed.topo_order(data["tasks"]):
        if task["status"] in ("done", "deferred"):
            excluded.append(task)
        else:
            tasks.append(task)
    external = set(data["external_dependencies"])
    external.update(task["id"] for task in excluded if task["status"] == "done")
    plan = {
        "schema_version": 1,
        "dry_run": True,
        "milestone": data["milestone"],
        "external_dependencies": sorted({dep for task in tasks for dep in task["depends_on"]} & external),
        "tasks": tasks,
        "excluded": excluded,
    }
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
