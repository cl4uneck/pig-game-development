"""Снимок Windows для env_mem_sample.py (2.10). Только локальные запросы CIM."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

MIB = 1024**2

# Имена классов и свойств не зависят от языка Windows. Каждый запрос независим.
# Командные строки остаются внутри PowerShell. В Python передаются только признаки.
CIM_QUERY = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$result = @{}
try {
    $os = Get-CimInstance Win32_OperatingSystem -Property TotalVisibleMemorySize,LastBootUpTime
    $result.TotalVisibleMemorySize = $os.TotalVisibleMemorySize
    $result.boot = $os.LastBootUpTime.ToUniversalTime().ToString('o')
} catch {}
try {
    $result.memory = Get-CimInstance Win32_PerfRawData_PerfOS_Memory |
        Select-Object AvailableBytes,CommittedBytes,CommitLimit,PagesInputPersec,PagesOutputPersec
} catch {}
try {
    $result.files = @(Get-CimInstance Win32_PageFileUsage |
        Select-Object AllocatedBaseSize,CurrentUsage)
} catch {}
try {
    $result.processes = @(Get-CimInstance Win32_Process -Property Name,WorkingSetSize,CommandLine |
        ForEach-Object {
            [pscustomobject]@{
                Name = $_.Name
                WorkingSetSize = $_.WorkingSetSize
                Worker = $_.CommandLine -match '(?:^|\s)"?-name"?\s+"?AssetImportWorker'
                Project = $_.CommandLine -match '(?:^|\s)"?-projectPath"?(?:\s|$)'
                Mcp = $_.CommandLine -match '\bmcp[-_]|[\\/]mcp\b'
            }
        })
} catch {}
$result | ConvertTo-Json -Depth 4 -Compress
"""


def category(proc: dict) -> str | None:
    exe = proc["Name"].lower()
    if exe == "unity.exe":
        if proc.get("Worker"):
            return "unity_import_workers"
        return "unity_editor" if proc.get("Project") else "unity_other"
    if exe in ("unityshadercompiler.exe", "unitycrashhandler64.exe", "unitypackagemanager.exe"):
        return "unity_helpers"
    if exe in ("codex.exe", "claude.exe"):
        return "agent_cli"
    if exe != "powershell.exe" and proc.get("Mcp"):
        return "agent_mcp"
    if exe in ("dotnet.exe", "testhost.exe", "vbcscompiler.exe"):
        return "lane_dotnet"
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?\.exe", exe):
        return "lane_python"
    if exe == "blender.exe":
        return "lane_blender"
    return None


def unsigned(value) -> bool:
    return type(value) is int and value >= 0


def page_files(files, errors: list[str]) -> dict:
    # Не суммируем подмножество файлов, если не прочитан хотя бы один.
    count = len(files) if isinstance(files, list) else None
    missing = {"count": count, "total_mb": None, "used_mb": None, "free_mb": None}
    if not count:
        errors.append("pagefile.empty" if count == 0 else "pagefile")
        return missing
    total = used = 0
    for item in files:
        size = item.get("AllocatedBaseSize") if isinstance(item, dict) else None
        current = item.get("CurrentUsage") if isinstance(item, dict) else None
        if not unsigned(size) or not unsigned(current) or current > size:
            errors.append("pagefile.usage")
            return missing
        total += size
        used += current
    return {"count": count, "total_mb": total, "used_mb": used, "free_mb": total - used}


def categories(processes, errors: list[str]) -> dict | None:
    if not isinstance(processes, list) or not processes:
        errors.append("processes")
        return None
    cats = {}
    for proc in processes:
        if not isinstance(proc, dict) or not isinstance(proc.get("Name"), str):
            errors.append("processes.name")
            return None
        cat = category(proc)
        if not cat:
            continue
        size = proc.get("WorkingSetSize")
        if not unsigned(size):
            errors.append("processes.working_set")
            return None
        group = cats.setdefault(cat, {"count": 0, "working_set_mib": 0, "max_working_set_mib": 0})
        group["count"] += 1
        group["working_set_mib"] += size / MIB
        group["max_working_set_mib"] = max(group["max_working_set_mib"], size / MIB)
    return cats


def parse_snapshot(data: dict) -> dict:
    errors = []
    memory = data.get("memory")
    memory = memory if isinstance(memory, dict) else {}

    def metric(key, source=memory, divisor=1):
        value = source.get(key)
        if not unsigned(value):
            errors.append(key)
            return None
        return value / divisor if divisor != 1 else value

    boot = data.get("boot")
    if not isinstance(boot, str) or not boot:
        errors.append("LastBootUpTime")
        boot = None
    vm = {
        "boot_utc": boot,
        "total_mib": metric("TotalVisibleMemorySize", data, 1024),
        "available_mib": metric("AvailableBytes", divisor=MIB),
        "committed_mib": metric("CommittedBytes", divisor=MIB),
        "commit_limit_mib": metric("CommitLimit", divisor=MIB),
        # В классе PerfRawData это накопительные счётчики страниц, несмотря на Persec.
        "pages_input_raw": metric("PagesInputPersec"),
        "pages_output_raw": metric("PagesOutputPersec"),
    }
    return {"platform": "win32", "vm": vm, "swap": page_files(data.get("files"), errors),
            "categories": categories(data.get("processes"), errors), "errors": errors}


def sample() -> dict:
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", CIM_QUERY],
                                capture_output=True, timeout=60, check=True)
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            raise ValueError
        reading = parse_snapshot(data)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        # Ни stderr, ни текст команды не должны попадать в опубликованный ряд.
        reading = parse_snapshot({})
        reading["errors"] = [type(exc).__name__]
    reading["at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    return reading
