#!/usr/bin/env python3
"""Свободные слоты редактора Unity на этой машине (только stdlib).

Всего слотов: поле `unity_editor_slots` записи машины в docs/team/machines.yaml, иначе
max(1, (ram_gb - ram_reserve_gb) // ram_per_editor_gb) из tools/team_config.json.
Занято: число запущенных редакторов Unity. На Windows tasklist не показывает
аргументы, поэтому все Unity.exe считаются консервативно, включая worker-процессы.

  python3 unity_slots.py [--label МЕТКА] [--repo-root DIR] [--running N]
Вывод: один JSON. Код 0 всегда, если данные прочитаны; 2 — нет team_config.json.
Метка по умолчанию — из отметки машины (merge_inventory.py --mark), см. whoami.py.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: см. tests/test_no_bytecode.py
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
DEFAULT_ROOT = HERE.parent


def parse_machines(text: str) -> list[dict]:
    """Минимальный разбор списка machines: записи '- label: …' с полями 'ключ: значение' первого уровня."""
    machines: list[dict] = []
    current: dict | None = None
    in_list = False
    for raw in text.splitlines():
        if re.match(r"^machines:\s*(\[\s*\])?\s*(#.*)?$", raw):
            in_list = True
            continue
        if not in_list:
            continue
        if raw and not raw[0].isspace() and not raw.startswith("- "):
            break
        m = re.match(r"^- (\w+):\s*(.*)$", raw)
        if m:
            current = {}
            machines.append(current)
            current[m.group(1)] = clean(m.group(2))
            continue
        m = re.match(r"^\s+(\w+):\s*(.*)$", raw)
        if m and current is not None:
            current[m.group(1)] = clean(m.group(2))
    return machines


def clean(value: str):
    value = re.sub(r"\s+#.*$", "", value).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    if value in ("null", "~", ""):
        return None
    if value in ("true", "false"):
        return value == "true"
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    return value


def total_slots(machine: dict | None, unity_cfg: dict) -> tuple[int, str]:
    slots = machine.get("unity_editor_slots") if machine else None
    if isinstance(slots, int) and not isinstance(slots, bool):
        return max(0, slots), "machines.yaml:unity_editor_slots"
    reserve = int(unity_cfg.get("ram_reserve_gb", 8))
    per = max(1, int(unity_cfg.get("ram_per_editor_gb", 8)))
    ram_gb = machine.get("ram_gb") if machine else None
    if isinstance(ram_gb, int) and not isinstance(ram_gb, bool):
        return max(1, (ram_gb - reserve) // per), "formula(ram_gb)"
    return 1, "default(no inventory)"


def count_running_editors(ps_output: str | None = None) -> int:
    """Число запущенных редакторов Unity. ps_output — для тестов."""
    if ps_output is None:
        try:
            if os.name == "nt":
                ps_output = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                                           text=True, errors="replace", timeout=20).stdout
            else:
                ps_output = subprocess.run(["ps", "-axo", "command"], capture_output=True,
                                           text=True, errors="replace", timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            return 0
    count = 0
    for line in ps_output.splitlines():
        low = line.lower()
        if "unityhub" in low or "unity hub" in low or "unitycrashhandler" in low or "unity.licensing" in low:
            continue
        if os.name == "nt":
            if low.startswith('"unity.exe"'):
                count += 1
        elif "-projectpath" in low and ("/unity" in low or "unity.app" in low):
            # Unity запускает AssetImportWorker тем же бинарником и с -projectPath.
            # Проверяем отдельные аргументы, а не совпадения внутри пути проекта.
            if re.search(r"(?:^|\s)-assetimportworker(?:\s|$)", low):
                continue
            if re.search(r"(?:^|\s)-name\s+['\"]?assetimportworker\d+['\"]?(?:\s|$)", low):
                continue
            count += 1
    return count


def compute(root: Path, label: str | None, running: int | None, ps_output: str | None = None) -> dict:
    cfg = json.loads((root / "tools" / "team_config.json").read_text(encoding="utf-8"))
    if label is None:
        from whoami import machine_label
        label = machine_label()
    machines_file = root / "docs" / "team" / "machines.yaml"
    machine = None
    if machines_file.is_file():
        for m in parse_machines(machines_file.read_text(encoding="utf-8")):
            if m.get("label") == label:
                machine = m
    total, source = total_slots(machine, cfg.get("unity", {}))
    run = count_running_editors(ps_output) if running is None else running
    return {"label": label, "slots_total": total, "running_editors": run,
            "slots_free": max(0, total - run), "source": source}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", help="метка машины из описи (по умолчанию из отметки машины)")
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--running", type=int, help="подставить число запущенных редакторов (для проверки)")
    a = ap.parse_args(argv)
    try:
        print(json.dumps(compute(a.repo_root, a.label, a.running), ensure_ascii=False))
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
