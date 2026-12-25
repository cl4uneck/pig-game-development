"""Shared DoD and evidence contract for the runner, Stop hook and offline validator."""
import json
from pathlib import Path, PurePosixPath
import re
from string import Formatter
import sys

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from checks.minischema import validate as validate_simple

import gatelib as gl

DOD_DIR = TOOLS / "dod"
DOD_SCHEMA = gl.load_json(DOD_DIR / "dod.schema.json")
MANIFEST_SCHEMA = gl.load_json(Path(__file__).with_name("evidence.schema.json"))
TASK_TYPES = frozenset(DOD_SCHEMA["properties"]["type"]["enum"])
PLACEHOLDERS = {"repo", "tools", "evidence", "task", "python", "tools_python", "base", "inputs"}


def schema_errors(value, schema, root=None, where=""):
    """Extend minischema with the keywords used by the two harness schemas."""
    if root is None:
        root = schema
    if "$ref" in schema:
        return schema_errors(value, root["$defs"][schema["$ref"].split("/")[-1]], root, where)

    nested = {"properties", "additionalProperties", "patternProperties", "items"}
    errors = validate_simple(value, {k: v for k, v in schema.items() if k not in nested}, where)
    if errors:
        return errors
    location = where or "/"
    if isinstance(value, dict):
        for key, child in value.items():
            rules = [rule for pattern, rule in schema.get("patternProperties", {}).items()
                     if re.search(pattern, key)]
            if key in schema.get("properties", {}):
                rules.append(schema["properties"][key])
            if not rules and schema.get("additionalProperties") is False:
                errors.append(f"{where}/{key}: unknown property")
            for rule in rules:
                errors.extend(schema_errors(child, rule, root, f"{where}/{key}"))
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{location}: expected at least {schema['minItems']} items")
        if schema.get("uniqueItems") and any(item in value[:i] for i, item in enumerate(value)):
            errors.append(f"{location}: duplicate items")
        if "items" in schema:
            for i, child in enumerate(value):
                errors.extend(schema_errors(child, schema["items"], root, f"{where}/{i}"))
    if "maximum" in schema and value > schema["maximum"]:
        errors.append(f"{location}: must be at most {schema['maximum']}")
    if "anyOf" in schema and all(schema_errors(value, rule, root, where) for rule in schema["anyOf"]):
        errors.append(f"{location}: expected one of {schema['anyOf']}")
    for rule in schema.get("allOf", []):
        errors.extend(schema_errors(value, rule, root, where))
    if "if" in schema and not schema_errors(value, schema["if"], root, where):
        errors.extend(schema_errors(value, schema["then"], root, where))
    return errors


def evidence_path(path):
    parts = PurePosixPath(path).parts
    return (bool(parts) and not path.startswith("/") and "\\" not in path and ".." not in parts
            and path == "/".join(parts) and ":" not in path and not re.search(r"[\0\ud800-\udfff]", path)
            and path not in {"manifest.json", "stop_gate_state.json"})


def evidence_file(ev, rel):
    """Return a regular file inside the evidence directory, including after symlink resolution."""
    if not evidence_path(rel):
        return None
    try:
        root = Path(ev).resolve(strict=True)
        path = (root / rel).resolve(strict=True)
        path.relative_to(root)
        return path if path.is_file() else None
    except (OSError, RuntimeError, ValueError):
        return None


def report_attachment_paths(spec, raw):
    """Parse the exact report bytes supplied by the runner or verified by Stop."""
    data = json.loads(raw.decode("utf-8"))
    key = spec.get("key", "attachments")
    items = data.get(key) if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError(f"no list {key!r}")
    base = PurePosixPath(spec["report"]).parent
    paths = []
    for item in items:
        if not isinstance(item, str) or not evidence_path(item):
            raise ValueError("invalid attachment path")
        paths.append(str(base / item))
    return paths


def load_dod(path, tools=TOOLS, check_commands=True):
    # JSON syntax is a subset of YAML 1.2 and needs no dependency on the hook interpreter.
    path = Path(path)
    try:
        dod = gl.load_json(path)
        errors = schema_errors(dod, DOD_SCHEMA)
        if errors:
            raise ValueError("; ".join(errors))
        if path.stem != dod["type"]:
            raise ValueError(f"type {dod['type']!r} does not match the filename")
        ids = {"gate.scope"}
        for check in dod["checks"]:
            cid = check["id"]
            if cid in ids:
                raise ValueError(f"duplicate or reserved check id {cid}")
            ids.add(cid)
            for field in ("cmd", "until_ready_cmd"):
                for arg in check.get(field, []):
                    for _, name, spec, conversion in Formatter().parse(arg):
                        if name is not None and (name not in PLACEHOLDERS or spec or conversion
                                                 or (name == "inputs" and arg != "{inputs}")):
                            raise ValueError(f"{cid}: invalid command placeholder in {arg!r}")
            if check["impl"] == "ready":
                for arg in check.get("cmd", []) + check.get("until_ready_cmd", []):
                    if check_commands and arg.startswith("{tools}/") and arg.endswith((".py", ".sh")):
                        if not (Path(tools) / arg[len("{tools}/"):]).is_file():
                            raise ValueError(f"{cid}: missing command entry point {arg}")
                if "builtin" in check:
                    builtin = check["builtin"]
                    field = {"require_changed": "globs", "files_exist": "paths"}[builtin["kind"]]
                    if not builtin.get(field):
                        raise ValueError(f"{cid}: builtin requires {field}")
            paths = check.get("evidence", [])
            if "report_attachments" in check:
                paths = paths + [check["report_attachments"]["report"]]
            if any(not evidence_path(p) for p in paths):
                raise ValueError(f"{cid}: invalid evidence path")
        paths = [att["path"] for att in dod.get("attachments", [])]
        if len(set(paths)) != len(paths) or any(not evidence_path(p) for p in paths):
            raise ValueError("invalid or duplicate attachment path")
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return dod


def load_dods(directory, tools=TOOLS, complete=False):
    directory = Path(directory)
    paths = {p.stem: p for p in directory.glob("*.yaml")}
    if complete and paths.keys() != TASK_TYPES:
        raise ValueError(f"{directory}: missing DoDs {sorted(TASK_TYPES - paths.keys())}, "
                         f"unknown DoDs {sorted(paths.keys() - TASK_TYPES)}")
    if not complete:
        for path in directory.glob("*.json"):
            if path.name != "dod.schema.json":
                paths.setdefault(path.stem, path)
    return {name: (path.resolve(), load_dod(path, tools)) for name, path in sorted(paths.items())}


def manifest_errors(manifest):
    errors = schema_errors(manifest, MANIFEST_SCHEMA)
    if errors:
        return errors

    types = manifest["types"]
    if manifest["type"] != types[0] or len(manifest["extra_dods"]) != len(types) - 1:
        errors.append("types, type and extra_dods disagree")
    for field in ("files", "attachments"):
        paths = [item["path"] for item in manifest[field]]
        if len(set(paths)) != len(paths) or any(not evidence_path(p) for p in paths):
            errors.append(f"{field}: invalid or duplicate evidence path")
    checks = manifest["checks"]
    if len({c["id"] for c in checks}) != len(checks) or not any(c["id"] == "gate.scope" for c in checks):
        errors.append("checks: duplicate IDs or missing gate.scope")
    if manifest["overall"] not in {"green", "incomplete"}:
        return errors

    files = {item["path"]: item["sha256"] for item in manifest["files"]}
    for check in checks:
        if check["id"] == "gate.scope" and (check["status"] != "pass" or check["exit"] != 0
                                           or not check["required"] or check["impl"] != "ready"):
            errors.append("gate.scope: expected a required ready check with pass and exit 0")
        if check["required"] and check["status"] in {"fail", "not_run", "needs_human"}:
            errors.append(f"{check['id']}: required check is {check['status']}")
        if check["status"] == "pass":
            for path in [check["log"], *check.get("evidence", [])]:
                if path not in files:
                    errors.append(f"{check['id']}: missing indexed evidence {path}")
    for att in manifest["attachments"]:
        if att["required"] and not att["present"]:
            errors.append(f"missing required attachment {att['path']}")
        if att["present"] and files.get(att["path"]) != att["sha256"]:
            errors.append(f"attachment missing or different in file index: {att['path']}")
    planned = {c["id"] for c in checks if c["required"] and c["status"] == "planned"}
    if (manifest["red"] or manifest["needs_human"] or set(manifest["planned"]) != planned
            or (manifest["overall"] == "incomplete") != bool(planned)):
        errors.append("overall status disagrees with red, planned or needs_human checks")
    return errors
