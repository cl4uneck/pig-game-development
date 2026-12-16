#!/usr/bin/env python3
"""Пассивный замер памяти и свопа по категориям процессов (macOS и Windows, задача 2.10).

Windows: PowerShell/CIM, рабочие наборы в МиБ, загрузка pagefile в МБ, сырые счётчики страниц.
Ошибки Windows остаются в errors каждой точки, при неполном ряде код возврата 1.
macOS: читает `sysctl vm.swapusage`, `vm_stat`,
`memory_pressure` и `footprint <pid>` (физическая память с учётом сжатой, в отличие от RSS).
Вывод - JSON в stdout. Категории: unity_editor (с -projectpath, в том числе -batchmode), unity_import_workers (AssetImportWorker),
unity_helpers (остальные процессы внутри Unity.app), agent_cli (claude/codex CLI),
agent_mcp (MCP-серверы агентов), lane_dotnet (dotnet, testhost, VBCSCompiler), lane_python (Python, включая сборщик),
на Windows также lane_blender.
Для нагрузочного прогона: `--out <файл.ndjson>` дописывает каждый замер строкой сразу (ряд не теряется при обрыве),
`--duration <с>` задаёт длительность вместо `--samples`. На macOS системные счётчики `vm_stat` (Swapins, Swapouts, Pageouts,
сжатая память) пишутся в каждом замере: своп во времени - это рост `swap.used_mb` и `vm.swapouts`.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import json
import math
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


def vm_counters(text: str | None = None) -> dict:
    """Счётчики vm_stat: накопительные pageouts/swapins/swapouts и сжатая память в МБ."""
    text = run("vm_stat") if text is None else text
    page = re.search(r"page size of (\d+) bytes", text)
    out: dict = {}
    for key, label in (("pageouts", "Pageouts"), ("swapins", "Swapins"), ("swapouts", "Swapouts")):
        m = re.search(rf"{label}:\s+(\d+)", text)
        out[key] = int(m[1]) if m else None
    m = re.search(r"Pages occupied by compressor:\s+(\d+)", text)
    out["compressor_mb"] = round(int(m[1]) * int(page[1]) / (1024 * 1024), 1) if m and page else None
    return out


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
    if re.search(r"mcp[-_]|/mcp\b|\bmcp-server", cmd, re.IGNORECASE):
        return "agent_mcp"
    if exe in ("dotnet", "testhost", "VBCSCompiler") or "VBCSCompiler.dll" in cmd or "testhost.dll" in cmd:
        return "lane_dotnet"
    if re.fullmatch(r"[Pp]ython(3(\.\d+)?)?", exe):
        return "lane_python"
    return None


def footprint_mb(pid: int) -> float | None:
    m = re.search(r"phys_footprint:\s+([\d.]+)\s+(KB|MB|GB)", run("footprint", str(pid)))
    if not m:
        return None
    return float(m[1]) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[m[2]]


def sample() -> dict:
    if sys.platform == "win32":
        if __package__:
            from .env_mem_windows import sample as windows_sample
        else:
            from env_mem_windows import sample as windows_sample
        return windows_sample()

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
    vm = vm_counters()
    return {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "swap": swap(), "pageouts": vm["pageouts"],
            "vm": vm, "free_pct": free_pct(), "categories": cats}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--interval", type=float, default=10.0)
    ap.add_argument("--duration", type=float, default=None,
                    help="окно начала замеров в секундах; --interval — пауза между ними, --samples игнорируется")
    ap.add_argument("--out", default=None, help="NDJSON: каждый замер дописывается строкой сразу")
    args = ap.parse_args()
    if args.duration is None and args.samples <= 0:
        ap.error("--samples должно быть положительным")
    if args.duration is not None and (not math.isfinite(args.duration) or args.duration <= 0):
        ap.error("--duration должна быть конечной и положительной")
    if not math.isfinite(args.interval) or args.interval < 0:
        ap.error("--interval должен быть конечным и неотрицательным")
    deadline = time.monotonic() + args.duration if args.duration is not None else None
    out = []
    while deadline is not None or len(out) < args.samples:
        if out:
            if deadline is not None and time.monotonic() + args.interval >= deadline:
                break
            time.sleep(args.interval)
            if deadline is not None and time.monotonic() >= deadline:
                break
        reading = sample()
        out.append(reading)
        if args.out:
            with open(args.out, "a+b") as stream:
                if len(out) == 1 and stream.tell():
                    stream.seek(-1, 2)
                    if stream.read(1) != b"\n":
                        ap.error("последняя строка --out не завершена, укажите новый файл")
                stream.write((json.dumps(reading, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps({"samples": out}, ensure_ascii=False, indent=2))
    return int(any(point.get("errors") for point in out))


if __name__ == "__main__":
    sys.exit(main())
