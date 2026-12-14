#!/usr/bin/env python3
"""Пассивный замер памяти и свопа по категориям процессов (macOS, задача 2.10).

Ничего не запускает и не трогает: читает `sysctl vm.swapusage`, `vm_stat`,
`memory_pressure` и `footprint <pid>` (физическая память с учётом сжатой, в отличие от RSS).
Вывод - JSON в stdout. Категории: unity_editor (с -projectpath, в том числе -batchmode), unity_import_workers (AssetImportWorker),
unity_helpers (остальные процессы внутри Unity.app), agent_cli (claude/codex CLI), прочее не считается.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import json
import re
import subprocess
import time

MB = 1.0


def run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def swap() -> dict:
    m = re.search(r"total = ([\d.]+)M\s+used = ([\d.]+)M\s+free = ([\d.]+)M", run("sysctl", "vm.swapusage"))
    return {"total_mb": float(m[1]), "used_mb": float(m[2]), "free_mb": float(m[3])} if m else {}


def pageouts() -> int | None:
    m = re.search(r"Pageouts:\s+(\d+)", run("vm_stat"))
    return int(m[1]) if m else None


def free_pct() -> int | None:
    m = re.search(r"free percentage:\s+(\d+)%", run("memory_pressure"))
    return int(m[1]) if m else None


def category(cmd: str) -> str | None:
    if "Unity.app/Contents/MacOS/Unity" in cmd:
        low = cmd.lower()
        if "-name assetimportworker" in low:
            return "unity_import_workers"
        return "unity_editor" if "-projectpath" in low else "unity_other"
    if "Unity.app/" in cmd:
        return "unity_helpers"
    exe = cmd.split(" ", 1)[0].rsplit("/", 1)[-1]
    if exe in ("claude", "codex") and "Applications" not in cmd.split(" ", 1)[0]:
        return "agent_cli"
    return None


def footprint_mb(pid: int) -> float | None:
    m = re.search(r"phys_footprint:\s+([\d.]+)\s+(KB|MB|GB)", run("footprint", str(pid)))
    if not m:
        return None
    return float(m[1]) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[m[2]]


def sample() -> dict:
    cats: dict[str, dict] = {}
    for line in run("ps", "-axo", "pid=,command=").splitlines():
        pid_s, _, cmd = line.strip().partition(" ")
        cat = category(cmd.strip())
        if not cat or not pid_s.isdigit():
            continue
        fp = footprint_mb(int(pid_s))
        if fp is None:
            continue
        c = cats.setdefault(cat, {"count": 0, "footprint_mb": 0.0, "max_mb": 0.0})
        c["count"] += 1
        c["footprint_mb"] = round(c["footprint_mb"] + fp, 1)
        c["max_mb"] = round(max(c["max_mb"], fp), 1)
    return {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "swap": swap(), "pageouts": pageouts(),
            "free_pct": free_pct(), "categories": cats}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--interval", type=float, default=10.0)
    args = ap.parse_args()
    out = []
    for i in range(args.samples):
        if i:
            time.sleep(args.interval)
        out.append(sample())
    print(json.dumps({"samples": out}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
