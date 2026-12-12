"""dotnet-test: builds and tests sim/Sim.sln (Sim.Core, determinism, content validation).

Restore is always locked (sim/Directory.Build.props plus --locked-mode), so a local run behaves like CI
and never rewrites packages.lock.json. A lock file that changes anyway fails the check.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from .common import find_dotnet, finding

RESULTS_DIR = "Reports/dotnet-test"
SOLUTION = "sim/Sim.sln"
MESSAGE_LIMIT = 1500


def summarize_trx(results: Path) -> tuple[dict, list[str]]:
    totals, failures = summarize_trx_details(results)
    return totals, [name for name, _ in failures]


def summarize_trx_details(results: Path) -> tuple[dict, list[tuple[str, str]]]:
    """Totals plus (test name, assertion message) for each failed test."""
    totals = {"total": 0, "passed": 0, "failed": 0}
    failed = []
    for trx in sorted(results.glob("*.trx")):
        root = ET.parse(trx).getroot()
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag == "Counters":
                for key in totals:
                    totals[key] += int(el.get(key, "0"))
            elif tag == "UnitTestResult" and el.get("outcome") == "Failed":
                message = ""
                for child in el.iter():
                    if child.tag.split("}")[-1] == "Message" and child.text:
                        message = child.text.strip()
                        break
                failed.append((el.get("testName", "?"), message[:MESSAGE_LIMIT]))
    return totals, failed


def _lock_hashes(repo: Path) -> dict[str, str]:
    return {p.relative_to(repo).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((repo / "sim").rglob("packages.lock.json"))
            if not {"bin", "obj"}.intersection(p.relative_to(repo).parts)}


def _run(cmd: list[str], repo: Path, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=1200)


def run(repo: Path, ci: bool) -> list[dict]:
    dotnet = find_dotnet()
    if dotnet is None:
        return [finding("error", "dotnet not found on PATH, $DOTNET_ROOT or ~/.dotnet (see tools/versions.json)")]
    results = repo / RESULTS_DIR
    results.mkdir(parents=True, exist_ok=True)
    for old in results.glob("*.trx"):
        old.unlink()
    env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1")
    env.pop("RestoreLockedMode", None)  # an env var would become an MSBuild property and unlock restore
    if ci:
        env["CI"] = "true"  # ContinuousIntegrationBuild (sim/Directory.Build.props)
    log = repo / "Reports" / "dotnet-test.log"
    locks_before = _lock_hashes(repo)
    try:
        restore = _run([dotnet, "restore", SOLUTION, "--locked-mode"], repo, env)
        log.write_text(restore.stdout, encoding="utf-8")
        changed = [p for p, h in _lock_hashes(repo).items() if locks_before.get(p) != h]
        changed += [p for p in locks_before if not (repo / p).is_file()]
        if changed:
            return [finding("error", "restore changed lock files; update them on purpose and commit "
                            "(dotnet restore sim/Sim.sln -p:RestoreLockedMode=false)", p) for p in changed]
        if restore.returncode != 0:
            tail = "\n".join(restore.stdout.strip().splitlines()[-30:])
            return [finding("error", "locked restore failed (packages differ from packages.lock.json?), "
                            "see Reports/dotnet-test.log", "sim/", output_tail=tail)]
        proc = _run([dotnet, "test", SOLUTION, "-c", "Release", "--no-restore", "--logger", "trx",
                     "--results-directory", RESULTS_DIR], repo, env)
    except subprocess.TimeoutExpired:
        return [finding("error", "dotnet restore/test timed out after 20 minutes")]
    log.write_text(restore.stdout + proc.stdout, encoding="utf-8")
    totals, failed = summarize_trx_details(results)
    findings = [finding("error", f"test failed: {name}" + (f": {message}" if message else ""), "sim/")
                for name, message in failed]
    if proc.returncode != 0 and not failed:
        tail = "\n".join(proc.stdout.strip().splitlines()[-30:])
        findings.append(finding("error", "dotnet test failed (build?), see Reports/dotnet-test.log",
                                "sim/", output_tail=tail))
    if proc.returncode == 0 and totals["total"] == 0:
        findings.append(finding("error", "no tests ran"))
    findings.append(finding("info", f"{totals['passed']}/{totals['total']} passed, {totals['failed']} failed",
                            "Reports/dotnet-test.log", **totals))
    return findings
