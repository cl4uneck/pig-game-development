#!/usr/bin/env python3
"""Compare installed tool versions with tools/versions.json and print a JSON report.

    tools/env-check [--role full|member|ci] [--manifest PATH] [--write docs/team/env/<label>.json]

Exit codes: 0 all required tools ok; 1 a required tool is missing or has the wrong version;
3 tools are ok but human steps are pending (Unity sign-in, license, terms: roadmap 1.9).
The report holds no host name, user name or install paths.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py) (ЗР-01)
import argparse
import json
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

if sys.version_info < (3, 12):  # tools/versions.json
    sys.exit(f"tools/env-check: Python 3.12+ required, this is {sys.version.split()[0]} (see tools/versions.json)")

sys.path.insert(0, str(Path(__file__).resolve().parent))

import plistlib  # noqa: E402

from checks.common import find_dotnet  # noqa: E402
from checks.versions_manifest import check_pins, validate_manifest  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
ROLE_NEEDS = {"full": {"full", "all"}, "member": {"all"}, "ci": {"ci"}}


def resolve(executable: str) -> str | None:
    if executable == "{python}":
        return sys.executable
    if executable == "dotnet":
        return find_dotnet()
    return shutil.which(executable)


def run_cmd(cmd: list[str]) -> tuple[int | None, str]:
    exe = resolve(cmd[0])
    if exe is None:
        return None, f"{cmd[0]}: not found"
    try:
        proc = subprocess.run([exe, *cmd[1:]], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", timeout=90)
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, f"{cmd[0]}: {e}"
    return proc.returncode, proc.stdout.replace(str(Path.home()), "~")


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def matches(found: str, expected: str, mode: str) -> bool:
    if mode == "exact":
        return found == expected
    if mode == "prefix":
        return found.startswith(expected)
    if mode == "min":
        return version_key(found) >= version_key(expected)
    raise ValueError(f"unknown match mode {mode}")


def check_tool(tool: dict, role: str) -> dict:
    result = {
        "id": tool["id"], "name": tool.get("name", tool["id"]), "expected": tool["expected"],
        "match": tool["match"], "required": bool(set(tool["required_for"]) & ROLE_NEEDS[role]),
        "found": None, "ok": False,
    }
    code, output = run_cmd(tool["detect"]["cmd"])
    if code is None:
        result["error"] = "not installed or not on PATH"
        return result
    if code != 0:
        result["error"] = f"exit {code}: {output.strip()[:200]}"
        return result
    versions = re.findall(tool["detect"]["regex"], output, re.M)
    if not versions:
        result["error"] = f"no version in output (exit {code}): {output.strip()[:200]}"
        return result
    good = [v for v in versions if matches(v, tool["expected"], tool["match"])]
    result["found"] = good[0] if good else versions[0]
    if len(versions) > 1:
        result["all_found"] = versions
    result["ok"] = bool(good)
    if result["ok"] and tool.get("changeset"):
        result["changeset_expected"] = tool["changeset"]
        result["changeset_found"] = unity_changeset(output, result["found"])
        if result["changeset_found"] is not None and result["changeset_found"] != tool["changeset"]:
            result["ok"] = False
            result["error"] = f"changeset {result['changeset_found']}, expected {tool['changeset']}"
    return result


def unity_changeset(editors_json: str, version: str) -> str | None:
    """Changeset of an installed editor. The CLI does not print it; macOS keeps it in Info.plist.
    None (unknown) on other systems: the exact version match still applies."""
    try:
        items = json.loads(editors_json)["data"]["items"]
    except (ValueError, KeyError, TypeError):
        return None
    for item in items:
        if item.get("version") != version or not item.get("location"):
            continue
        plist = Path(item["location"].replace("~", str(Path.home()), 1)) / "Contents" / "Info.plist"
        try:
            with open(plist, "rb") as f:
                return plistlib.load(f).get("UnityBuildNumber")
        except (OSError, plistlib.InvalidFileException, ValueError):
            return None
    return None


def unity_readiness(cmd: list[str], editor_version: str | None) -> dict:
    """Unity steps only a human can do. Pending is 'needs human', not a failure."""
    code, output = run_cmd(cmd)
    state = {"auth": False, "license": False, "active": False, "terms": False}
    if code is None:
        return {**state, "ready": False, "needs_human": ["install the Unity CLI"], "error": output}
    try:
        data = json.loads(output)["data"]
    except (ValueError, KeyError, TypeError):
        return {**state, "ready": False, "needs_human": ["inspect 'unity preflight'"], "error": output.strip()[:300]}
    license_data = (data.get("license") or {}).get("data") or {}
    state["auth"] = bool(((data.get("auth") or {}).get("data") or {}).get("loggedIn"))
    state["license"] = bool((data.get("license") or {}).get("success"))
    state["active"] = bool(license_data.get("active"))
    terms = (((data.get("terms") or {}).get("data") or {}).get("items")) or []
    state["terms"] = any(t.get("accepted") and (editor_version is None or t.get("version") == editor_version) for t in terms)
    steps = {"auth": "unity auth login", "license": "unity license activate --personal --accept-eula",
             "active": "unity license activate --personal --accept-eula",
             "terms": f"unity terms accept {editor_version}" if editor_version else "unity terms accept"}
    needs = sorted({steps[k] for k, ok in state.items() if not ok})
    return {**state, "ready": not needs, "needs_human": needs}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools/env-check", description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, default=REPO / "tools" / "versions.json")
    parser.add_argument("--role", choices=sorted(ROLE_NEEDS), default="member",
                        help="full also needs Blender and both agent CLIs; ci needs only CI tools")
    parser.add_argument("--write", type=Path, help="also write the report here, e.g. docs/team/env/<label>.json")
    parser.add_argument("--partial-manifest", action="store_true",
                        help="tests only: accept a manifest without every roadmap tool and pin")
    args = parser.parse_args(argv)

    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8", errors="replace"))
        problems = validate_manifest(manifest)
        if args.partial_manifest:
            problems = [p for p in problems if not p.startswith("missing tools:")]
        elif not problems:
            problems = check_pins(manifest)
    except (OSError, ValueError) as e:
        problems = [f"cannot read manifest: {e}"]
    if problems:
        print(json.dumps({"schema": 1, "ok": False, "exit_code": 1, "manifest_errors": problems}, indent=2))
        return 1
    tools = [check_tool(tool, args.role) for tool in manifest["tools"]]
    missing = [t["id"] for t in tools if t["required"] and not t["ok"]]

    human: dict = {}
    unity_step = (manifest.get("human_steps") or {}).get("unity")
    if unity_step and args.role != "ci":
        editor = next((t["expected"] for t in manifest["tools"] if t["id"] == "unity-editor"), None)
        human["unity"] = unity_readiness(unity_step["detect"], editor)
    pending = [name for name, state in human.items() if not state["ready"]]

    exit_code = 1 if missing else 3 if pending else 0
    report = {
        "schema": 1,
        "role": args.role,
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "ok": exit_code == 0,
        "exit_code": exit_code,
        "missing_or_mismatched": missing,
        "human_pending": pending,
        "tools": tools,
        "human_steps": human,
    }
    text = json.dumps(report, indent=2, ensure_ascii=True) + "\n"
    print(text, end="")
    if args.write:
        target = args.write if args.write.is_absolute() else Path.cwd() / args.write
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
