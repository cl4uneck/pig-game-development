"""Roadmap and the formal GitHub acceptance record for the README."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True
import json
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

ROADMAP = "https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/README.md"
ISSUES = "https://github.com/cl4uneck/pig-game-development/issues"
STAGES = {
    "M0": ("Решения и выбор движка", None),
    "M1a": ("Можно работать", 73),
    "M1b": ("Полная среда", 99),
    "M2": ("Технические пробы", 130),
    "M3": ("Kill-тест в greybox", 142),
    "M4": ("MVP · стадия 1", 145),
    "M5": ("Внутренний EA · стадии 1–2", 146),
    "M6": ("Релиз 1.0", 147),
}
SNAPSHOT = "logs/milestone-gates.json"


def canonical_stage(value):
    label = str(value or "—").strip() or "—"
    return next((key for key in STAGES if key.casefold() == label.casefold()), label)


def fetch_gates():
    """One bounded read. Only retain the states of the seven known gate issues."""
    fields = " ".join(
        f"{name}:issue(number:{number}){{state stateReason closedAt}}"
        for name, (_, number) in STAGES.items() if number
    )
    query = 'query{repository(owner:"cl4uneck",name:"pig-game-development"){' + fields + '}}'
    response = subprocess.run(
        ["gh", "api", "graphql", "-f", "query=" + query],
        capture_output=True, check=True, timeout=30, encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    issues = json.loads(response.stdout)["data"]["repository"]
    gates = {}
    for name, (_, number) in STAGES.items():
        if not number:
            continue
        issue = issues[name]
        if issue["state"] not in ("CLOSED", "OPEN"):
            raise ValueError("Invalid gate state")
        status = "open"
        if issue["state"] == "CLOSED":
            status = "completed" if issue.get("stateReason") == "COMPLETED" else "closed"
        closed = issue.get("closedAt")
        gates[name] = {"issue": number, "status": status, "closed_on": closed[:10] if closed else None}
    return {"checked_on": datetime.now(timezone.utc).date().isoformat(), "gates": gates}


def load_gates(root: Path, *, refresh=False, write=False):
    path = root / SNAPSHOT
    if refresh:
        try:
            data = fetch_gates()
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            print("Не удалось обновить статусы GitHub. Использован последний снимок, если он есть.", file=sys.stderr)
        else:
            if write:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            return data
    data = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        date.fromisoformat(data["checked_on"])
    if refresh:
        data["refresh_failed"] = True
    return data


def gate_label(name, snapshot):
    number = STAGES[name][1]
    if not number:
        return "[Решение от 09.12.2026](https://github.com/cl4uneck/pig-game-development/blob/main/docs/decisions/M0.md)"
    record = snapshot.get("gates", {}).get(name, {})
    status = record.get("status") if record.get("issue") == number else None
    if status == "completed":
        label = "Принято"
        if record.get("closed_on"):
            label += " " + date.fromisoformat(record["closed_on"]).strftime("%d.%m.%Y")
    elif status == "closed":
        label = "Закрыто без приёмки"
    else:
        label = "Приёмка открыта" if status == "open" else "Статус неизвестен"
    return f"[{label} · #{number}]({ISSUES}/{number})"
