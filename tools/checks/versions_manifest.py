"""versions-manifest: tools/versions.json is valid, lists every tool of roadmap task 1.3 and keeps its pins.

PINS is the reviewed copy of roadmap 1.3. Changing a pin means editing both files in one reviewed PR.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .common import finding

MANIFEST = "tools/versions.json"
REQUIRED_TOOLS = {
    "blender", "t3code", "claude-code", "codex", "git-lfs", "gh",
    "unity-cli", "unity-editor", "dotnet-sdk", "python",
}
# id -> (expected, match, extra fields that must be equal). claude-code and codex float: any recent version.
PINS = {
    "blender": ("5.2.", "prefix", {}),
    "t3code": ("0.1.15", "min", {}),
    "git-lfs": ("3.8.1", "exact", {}),
    "gh": ("2.106.0", "min", {}),
    "unity-cli": ("1.3.0", "exact", {}),
    "unity-editor": ("6000.3.30f1", "exact", {"changeset": "2fdaaa454674"}),
    "dotnet-sdk": ("10.0.", "prefix", {}),
    "python": ("3.12", "min", {}),
}
MATCH_MODES = {"exact", "min", "prefix"}
ROLES = {"full", "all", "ci"}


def validate_manifest(data) -> list[str]:
    errors = []
    if not isinstance(data, dict) or not isinstance(data.get("tools"), list):
        return ["top level must be an object with a 'tools' array"]
    seen = set()
    for i, tool in enumerate(data["tools"]):
        where = f"tools[{i}]"
        if not isinstance(tool, dict):
            errors.append(f"{where}: must be an object")
            continue
        tool_id = tool.get("id")
        where = f"tools[{i}] ({tool_id})"
        if not isinstance(tool_id, str) or not tool_id:
            errors.append(f"{where}: 'id' is required")
        elif tool_id in seen:
            errors.append(f"{where}: duplicate id")
        seen.add(tool_id)
        if not isinstance(tool.get("expected"), str) or not tool.get("expected"):
            errors.append(f"{where}: 'expected' must be a non-empty string")
        if tool.get("match") not in MATCH_MODES:
            errors.append(f"{where}: 'match' must be one of {sorted(MATCH_MODES)}")
        roles = tool.get("required_for")
        if (not isinstance(roles, list) or not roles
                or not all(isinstance(r, str) for r in roles)
                or not set(roles) <= ROLES):
            errors.append(f"{where}: 'required_for' must be a non-empty subset of {sorted(ROLES)}")
        detect = tool.get("detect")
        if not isinstance(detect, dict) or not isinstance(detect.get("cmd"), list) or not detect["cmd"] \
                or not all(isinstance(a, str) for a in detect["cmd"]):
            errors.append(f"{where}: 'detect.cmd' must be a non-empty array of strings")
        else:
            try:
                if re.compile(detect.get("regex", "")).groups < 1:
                    errors.append(f"{where}: 'detect.regex' needs one capture group for the version")
            except re.error as e:
                errors.append(f"{where}: bad 'detect.regex': {e}")
    missing = REQUIRED_TOOLS - seen
    if missing:
        errors.append(f"missing tools: {sorted(missing)}")
    return errors


def check_pins(data) -> list[str]:
    """The manifest still says what roadmap 1.3 says. Call after validate_manifest() passed."""
    errors = []
    by_id = {t.get("id"): t for t in data["tools"]}
    for tool_id, (expected, match, extra) in sorted(PINS.items()):
        tool = by_id.get(tool_id)
        if tool is None:
            continue  # reported by validate_manifest
        if (tool.get("expected"), tool.get("match")) != (expected, match):
            errors.append(f"{tool_id}: pin is {match} {expected!r}, manifest says {tool.get('match')} {tool.get('expected')!r}")
        for key, value in extra.items():
            if tool.get(key) != value:
                errors.append(f"{tool_id}: '{key}' must be {value!r}, manifest says {tool.get(key)!r}")
    if "ci" not in (by_id.get("dotnet-sdk") or {}).get("required_for", []):
        errors.append("dotnet-sdk: must stay required_for ci")
    return errors


def run(repo: Path, ci: bool) -> list[dict]:
    path = repo / MANIFEST
    if not path.is_file():
        return [finding("error", "missing", MANIFEST)]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return [finding("error", f"invalid JSON: {e}", MANIFEST)]
    errors = validate_manifest(data)
    if not errors:
        errors = check_pins(data)
    return [finding("error", error, MANIFEST) for error in errors]
