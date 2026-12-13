#!/usr/bin/env python3
"""Standalone stdlib validator for ADR-006 save envelopes and ЗР-13 countermeasures."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import datetime as dt
import json
import math
import re
from pathlib import Path
from typing import Any, NoReturn

COUNTERMEASURE_ID_RE = re.compile(r"^countermeasure\.[a-z0-9_]+$")
ESCAPE_TAG_RE = re.compile(r"^tag\.passage\.[a-z0-9_]+$")
MODULE_ID_RE = re.compile(r"^module\.[a-z0-9_.]+$")
CHECKSUM_RE = re.compile(r"^[0-9a-f]{16}$")
UTC_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)

SAVE_KINDS = ("HostMetaSave", "RunSave", "GuestJournal")
SAVE_ENVELOPE_KEYS = frozenset(
    {
        "$schema",
        "format",
        "kind",
        "schemaVersion",
        "contentVersion",
        "gameVersion",
        "createdUtc",
        "payload",
        "checksum",
    }
)
SAVE_ENVELOPE_REQUIRED = (
    "format",
    "kind",
    "schemaVersion",
    "contentVersion",
    "gameVersion",
    "createdUtc",
    "payload",
    "checksum",
)
FARM_MEMORY_KEYS = frozenset(
    {
        "lastCompletedRunOrdinal",
        "observations",
        "countermeasures",
        "lastApplied",
    }
)
COUNTERMEASURE_KEYS = frozenset(
    {
        "$schema",
        "schemaVersion",
        "id",
        "trigger",
        "target",
        "effect",
        "durationRuns",
    }
)
COUNTERMEASURE_REQUIRED = (
    "schemaVersion",
    "id",
    "trigger",
    "target",
    "effect",
    "durationRuns",
)


def _no_duplicate_keys_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key!r}")
        obj[key] = value
    return obj


def _reject_nonfinite_constant(constant: str) -> NoReturn:
    raise ValueError(f"invalid JSON constant: {constant!r}")


def parse_strict_json(text: str) -> Any:
    """Parse JSON strictly, rejecting duplicate keys and NaN/Infinity constants."""
    return json.loads(
        text,
        object_pairs_hook=_no_duplicate_keys_hook,
        parse_constant=_reject_nonfinite_constant,
    )


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and len(value) > 0 and bool(value.strip())


def _as_json_integer(value: Any) -> int | None:
    """Convert JSON integer (int or finite float with .0, never bool) to int."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def compute_envelope_checksum(envelope: dict[str, Any], payload_text: str | None = None) -> str:
    """Hash length-prefixed UTF-8 fields; payload_text is the exact JSON object text."""
    if payload_text is None:
        payload_text = json.dumps(envelope["payload"], ensure_ascii=False, separators=(",", ":"))
    fields = (envelope["format"], str(SAVE_KINDS.index(envelope["kind"])),
              str(_as_json_integer(envelope["schemaVersion"])), envelope["contentVersion"],
              envelope["gameVersion"], envelope["createdUtc"], payload_text)
    h = 0xcbf29ce484222325
    for field in fields:
        encoded = field.encode("utf-8")
        for byte in len(encoded).to_bytes(4, "little") + encoded:
            h = ((h ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return f"{h:016x}"


def _payload_text(raw: str) -> str | None:
    """Extract the top-level payload value without changing its JSON representation."""
    decoder = json.JSONDecoder()
    pos = len(raw) - len(raw.lstrip()) + 1
    while True:
        while pos < len(raw) and raw[pos] in " \t\r\n,":
            pos += 1
        if pos >= len(raw) or raw[pos] == "}":
            return None
        key, pos = decoder.raw_decode(raw, pos)
        while raw[pos] in " \t\r\n":
            pos += 1
        pos += 1  # colon
        while raw[pos] in " \t\r\n":
            pos += 1
        start = pos
        _, pos = decoder.raw_decode(raw, pos)
        if key == "payload":
            return raw[start:pos]


def _validate_active_countermeasure(
    item: Any,
    prefix: str,
    errors: list[str],
) -> None:
    if not isinstance(item, dict):
        errors.append(f"{prefix}: must be an object")
        return

    allowed = {"id", "activeFromRunOrdinal", "expiresBeforeRunOrdinal"}
    unknown = sorted(set(item.keys()) - allowed)
    if unknown:
        errors.append(f"{prefix}: unknown properties: {', '.join(unknown)}")

    for req in ("id", "activeFromRunOrdinal", "expiresBeforeRunOrdinal"):
        if req not in item:
            errors.append(f"{prefix}.{req}: missing required property")

    cm_id = item.get("id")
    if "id" in item and (not isinstance(cm_id, str) or not COUNTERMEASURE_ID_RE.match(cm_id)):
        errors.append(f"{prefix}.id: must match ^countermeasure\\.[a-z0-9_]+$")

    active_from: int | None = None
    if "activeFromRunOrdinal" in item:
        active_from = _as_json_integer(item["activeFromRunOrdinal"])
        if active_from is None or active_from < 1:
            errors.append(f"{prefix}.activeFromRunOrdinal: must be integer >= 1")
            active_from = None

    expires_before: int | None = None
    if "expiresBeforeRunOrdinal" in item:
        expires_before = _as_json_integer(item["expiresBeforeRunOrdinal"])
        if expires_before is None or expires_before < 2:
            errors.append(f"{prefix}.expiresBeforeRunOrdinal: must be integer >= 2")
            expires_before = None

    if active_from is not None and expires_before is not None:
        if active_from >= expires_before:
            errors.append(
                f"{prefix}: empty or inverted interval "
                f"[{active_from}, {expires_before}); activeFromRunOrdinal must be < expiresBeforeRunOrdinal"
            )


def _validate_farm_memory(farm_memory: Any, prefix: str, errors: list[str]) -> None:
    if not isinstance(farm_memory, dict):
        errors.append(f"{prefix}: must be an object")
        return

    unknown = sorted(set(farm_memory.keys()) - FARM_MEMORY_KEYS)
    if unknown:
        errors.append(f"{prefix}: unknown properties: {', '.join(unknown)}")

    for req in ("lastCompletedRunOrdinal", "observations", "countermeasures", "lastApplied"):
        if req not in farm_memory:
            errors.append(f"{prefix}.{req}: missing required property")

    last_ordinal: int | None = None
    if "lastCompletedRunOrdinal" in farm_memory:
        last_ordinal = _as_json_integer(farm_memory["lastCompletedRunOrdinal"])
        if last_ordinal is None or last_ordinal < 0:
            errors.append(f"{prefix}.lastCompletedRunOrdinal: must be integer >= 0")
            last_ordinal = None

    if "observations" in farm_memory:
        observations = farm_memory["observations"]
        if not isinstance(observations, list):
            errors.append(f"{prefix}.observations: must be an array")
        else:
            seen_obs: set[tuple[str, int]] = set()
            for idx, obs in enumerate(observations):
                item_prefix = f"{prefix}.observations[{idx}]"
                if not isinstance(obs, dict):
                    errors.append(f"{item_prefix}: must be an object")
                    continue
                obs_unknown = sorted(set(obs.keys()) - {"escape_tag", "observedRunOrdinal"})
                if obs_unknown:
                    errors.append(f"{item_prefix}: unknown properties: {', '.join(obs_unknown)}")
                for req in ("escape_tag", "observedRunOrdinal"):
                    if req not in obs:
                        errors.append(f"{item_prefix}.{req}: missing required property")
                tag = obs.get("escape_tag")
                valid_tag = isinstance(tag, str) and bool(ESCAPE_TAG_RE.match(tag))
                if "escape_tag" in obs and not valid_tag:
                    errors.append(
                        f"{item_prefix}.escape_tag: must match ^tag\\.passage\\.[a-z0-9_]+$"
                    )
                obs_ord: int | None = None
                if "observedRunOrdinal" in obs:
                    obs_ord = _as_json_integer(obs["observedRunOrdinal"])
                    if obs_ord is None or obs_ord < 1:
                        errors.append(f"{item_prefix}.observedRunOrdinal: must be integer >= 1")
                        obs_ord = None
                    elif last_ordinal is not None and obs_ord > last_ordinal:
                        errors.append(
                            f"{item_prefix}.observedRunOrdinal: {obs_ord} exceeds "
                            f"lastCompletedRunOrdinal ({last_ordinal})"
                        )
                if valid_tag and obs_ord is not None:
                    pair = (tag, obs_ord)
                    if pair in seen_obs:
                        errors.append(
                            f"{item_prefix}: duplicate observation ({tag}, {obs_ord})"
                        )
                    seen_obs.add(pair)

    if "countermeasures" in farm_memory:
        cms = farm_memory["countermeasures"]
        if not isinstance(cms, list):
            errors.append(f"{prefix}.countermeasures: must be an array")
        else:
            if len(cms) > 1:
                errors.append(
                    f"{prefix}.countermeasures: at most 1 active countermeasure allowed, got {len(cms)}"
                )
            for idx, cm in enumerate(cms):
                _validate_active_countermeasure(cm, f"{prefix}.countermeasures[{idx}]", errors)

    if "lastApplied" in farm_memory:
        applied = farm_memory["lastApplied"]
        if not isinstance(applied, list):
            errors.append(f"{prefix}.lastApplied: must be an array")
        else:
            seen_ids: set[str] = set()
            seen_pairs: set[tuple[str, int]] = set()
            for idx, entry in enumerate(applied):
                item_prefix = f"{prefix}.lastApplied[{idx}]"
                if not isinstance(entry, dict):
                    errors.append(f"{item_prefix}: must be an object")
                    continue
                entry_unknown = sorted(set(entry.keys()) - {"id", "runOrdinal"})
                if entry_unknown:
                    errors.append(f"{item_prefix}: unknown properties: {', '.join(entry_unknown)}")
                for req in ("id", "runOrdinal"):
                    if req not in entry:
                        errors.append(f"{item_prefix}.{req}: missing required property")
                cm_id = entry.get("id")
                valid_id = isinstance(cm_id, str) and bool(COUNTERMEASURE_ID_RE.match(cm_id))
                if "id" in entry and not valid_id:
                    errors.append(
                        f"{item_prefix}.id: must match ^countermeasure\\.[a-z0-9_]+$"
                    )
                run_ord: int | None = None
                if "runOrdinal" in entry:
                    run_ord = _as_json_integer(entry["runOrdinal"])
                    if run_ord is None or run_ord < 1:
                        errors.append(f"{item_prefix}.runOrdinal: must be integer >= 1")
                        run_ord = None
                    elif last_ordinal is not None and run_ord > last_ordinal:
                        errors.append(
                            f"{item_prefix}.runOrdinal: {run_ord} exceeds "
                            f"lastCompletedRunOrdinal ({last_ordinal})"
                        )
                if valid_id and run_ord is not None:
                    if (cm_id, run_ord) in seen_pairs:
                        errors.append(
                            f"{item_prefix}: duplicate lastApplied entry ({cm_id}, {run_ord})"
                        )
                    seen_pairs.add((cm_id, run_ord))
                if valid_id:
                    if cm_id in seen_ids:
                        errors.append(
                            f"{item_prefix}: duplicate lastApplied id {cm_id!r}"
                        )
                    seen_ids.add(cm_id)


def validate_save_envelope(data: Any, payload_text: str | None = None) -> list[str]:
    """Validate an ADR-006 save envelope and its payload invariants."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["root: must be a JSON object"]

    unknown = sorted(set(data.keys()) - SAVE_ENVELOPE_KEYS)
    if unknown:
        errors.append(f"root: unknown properties: {', '.join(unknown)}")

    if "$schema" in data and not isinstance(data["$schema"], str):
        errors.append("$schema: must be a string")

    for req in SAVE_ENVELOPE_REQUIRED:
        if req not in data:
            errors.append(f"{req}: missing required property")

    if "format" in data and data["format"] != "pig-save":
        errors.append("format: must equal 'pig-save'")

    kind = data.get("kind")
    if "kind" in data and kind not in SAVE_KINDS:
        errors.append(f"kind: must be one of {', '.join(SAVE_KINDS)}")

    if "schemaVersion" in data:
        sv = _as_json_integer(data["schemaVersion"])
        if sv is None or sv < 0 or sv > 2147483647:
            errors.append("schemaVersion: must be integer between 0 and 2147483647")

    for str_field in ("contentVersion", "gameVersion"):
        if str_field in data and not _is_nonempty_str(data[str_field]):
            errors.append(f"{str_field}: must be a non-empty string")

    if "createdUtc" in data:
        created = data["createdUtc"]
        if not isinstance(created, str) or not UTC_TIMESTAMP_RE.match(created):
            errors.append("createdUtc: must be an ISO-8601 UTC/offset timestamp string")
        else:
            try:
                parsed_dt = dt.datetime.fromisoformat(created.replace("Z", "+00:00"))
                if parsed_dt.tzinfo is None:
                    errors.append("createdUtc: must include timezone offset or 'Z'")
            except ValueError as exc:
                errors.append(f"createdUtc: invalid timestamp ({exc})")

    if "checksum" in data:
        checksum = data["checksum"]
        if not isinstance(checksum, str) or not CHECKSUM_RE.fullmatch(checksum):
            errors.append("checksum: must be a 16-character lowercase hex FNV-1a64 digest")
        elif (data.get("format") == "pig-save" and kind in SAVE_KINDS
              and _as_json_integer(data.get("schemaVersion")) is not None
              and all(isinstance(data.get(k), str) for k in ("contentVersion", "gameVersion", "createdUtc"))
              and isinstance(data.get("payload"), dict)):
            try:
                expected = compute_envelope_checksum(data, payload_text)
            except UnicodeEncodeError:
                errors.append("checksum: fields must be valid UTF-8")
            else:
                if checksum != expected:
                    errors.append(f"checksum: mismatch (expected {expected}, got {checksum})")

    payload = data.get("payload")
    if "payload" in data:
        if not isinstance(payload, dict):
            errors.append("payload: must be an object")
        elif kind == "HostMetaSave":
            if "farmMemory" in payload:
                _validate_farm_memory(payload["farmMemory"], "payload.farmMemory", errors)
        elif kind == "RunSave":
            if "runOrdinal" in payload:
                ro = _as_json_integer(payload["runOrdinal"])
                if ro is None or ro < 1:
                    errors.append("payload.runOrdinal: must be integer >= 1")
            if "activeCountermeasures" in payload:
                acm = payload["activeCountermeasures"]
                if not isinstance(acm, list):
                    errors.append("payload.activeCountermeasures: must be an array")
                else:
                    if len(acm) > 1:
                        errors.append(
                            f"payload.activeCountermeasures: at most 1 item allowed, got {len(acm)}"
                        )
                    for idx, cm in enumerate(acm):
                        _validate_active_countermeasure(
                            cm, f"payload.activeCountermeasures[{idx}]", errors
                        )
        elif kind == "GuestJournal":
            if "farmId" in payload and not _is_nonempty_str(payload["farmId"]):
                errors.append("payload.farmId: must be a non-empty string")

    return errors


def validate_countermeasure(data: Any) -> list[str]:
    """Validate a ЗР-13 countermeasure catalog entry."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["root: must be a JSON object"]

    unknown = sorted(set(data.keys()) - COUNTERMEASURE_KEYS)
    if unknown:
        errors.append(f"root: unknown properties: {', '.join(unknown)}")

    if "$schema" in data and not isinstance(data["$schema"], str):
        errors.append("$schema: must be a string")

    for req in COUNTERMEASURE_REQUIRED:
        if req not in data:
            errors.append(f"{req}: missing required property")

    if "schemaVersion" in data:
        sv = _as_json_integer(data["schemaVersion"])
        if sv != 1:
            errors.append("schemaVersion: must be integer 1")

    if "id" in data:
        cm_id = data["id"]
        if not isinstance(cm_id, str) or not COUNTERMEASURE_ID_RE.match(cm_id):
            errors.append("id: must match ^countermeasure\\.[a-z0-9_]+$")

    if "durationRuns" in data:
        dr = _as_json_integer(data["durationRuns"])
        if dr != 1:
            errors.append("durationRuns: must be integer 1")

    if "trigger" in data:
        trigger = data["trigger"]
        if not isinstance(trigger, dict):
            errors.append("trigger: must be an object")
        else:
            t_unknown = sorted(set(trigger.keys()) - {"escape_tag"})
            if t_unknown:
                errors.append(f"trigger: unknown properties: {', '.join(t_unknown)}")
            if "escape_tag" not in trigger:
                errors.append("trigger.escape_tag: missing required property")
            elif (
                not isinstance(trigger["escape_tag"], str)
                or not ESCAPE_TAG_RE.match(trigger["escape_tag"])
            ):
                errors.append(
                    "trigger.escape_tag: must match ^tag\\.passage\\.[a-z0-9_]+$"
                )

    variation_id: str | None = None
    if "target" in data:
        target = data["target"]
        if not isinstance(target, dict):
            errors.append("target: must be an object")
        else:
            target_allowed = {"stageId", "moduleId", "variationId", "passageEdgeIds"}
            t_unknown = sorted(set(target.keys()) - target_allowed)
            if t_unknown:
                errors.append(f"target: unknown properties: {', '.join(t_unknown)}")
            for req in ("stageId", "moduleId", "variationId", "passageEdgeIds"):
                if req not in target:
                    errors.append(f"target.{req}: missing required property")
            if "stageId" in target and not _is_nonempty_str(target["stageId"]):
                errors.append("target.stageId: must be a non-empty string")
            if "moduleId" in target and (
                not isinstance(target["moduleId"], str)
                or not MODULE_ID_RE.match(target["moduleId"])
            ):
                errors.append("target.moduleId: must match ^module\\.[a-z0-9_.]+$")
            if "variationId" in target:
                if not _is_nonempty_str(target["variationId"]):
                    errors.append("target.variationId: must be a non-empty string")
                else:
                    variation_id = target["variationId"]
            if "passageEdgeIds" in target:
                edges = target["passageEdgeIds"]
                if not isinstance(edges, list):
                    errors.append("target.passageEdgeIds: must be an array")
                else:
                    seen_edges: set[str] = set()
                    for idx, edge in enumerate(edges):
                        if not _is_nonempty_str(edge):
                            errors.append(
                                f"target.passageEdgeIds[{idx}]: must be a non-empty string"
                            )
                        elif edge in seen_edges:
                            errors.append(
                                f"target.passageEdgeIds[{idx}]: duplicate edge id {edge!r}"
                            )
                        else:
                            seen_edges.add(edge)

    if "effect" in data:
        effect = data["effect"]
        if not isinstance(effect, dict):
            errors.append("effect: must be an object")
        else:
            e_unknown = sorted(set(effect.keys()) - {"replacementVariationId"})
            if e_unknown:
                errors.append(f"effect: unknown properties: {', '.join(e_unknown)}")
            if "replacementVariationId" not in effect:
                errors.append("effect.replacementVariationId: missing required property")
            elif not _is_nonempty_str(effect["replacementVariationId"]):
                errors.append("effect.replacementVariationId: must be a non-empty string")
            elif variation_id is not None and effect["replacementVariationId"] == variation_id:
                errors.append(
                    "effect.replacementVariationId: must differ from target.variationId"
                )

    return errors


def detect_document_kind(data: Any, path: Path) -> str | None:
    """Infer whether a parsed JSON document is a 'save' envelope or 'countermeasure'."""
    if isinstance(data, dict):
        if "format" in data or "kind" in data or "checksum" in data:
            return "save"
        if any(k in data for k in ("trigger", "target", "effect", "durationRuns")):
            return "countermeasure"
    if path.name.endswith(".countermeasure.json"):
        return "countermeasure"
    return None


def validate_file(path: Path, kind: str = "auto") -> tuple[str, list[str]]:
    """Read and validate a single JSON file. Raises OSError if file cannot be read."""
    with path.open(encoding="utf-8", newline="") as stream:
        raw = stream.read()
    try:
        data = parse_strict_json(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        return kind, [f"json: {exc}"]

    resolved_kind = kind
    if resolved_kind == "auto":
        inferred = detect_document_kind(data, path)
        if inferred is None:
            return "unknown", ["unable to infer document kind; pass --kind save|countermeasure"]
        resolved_kind = inferred

    if resolved_kind == "save":
        return "save", validate_save_envelope(data, _payload_text(raw) if isinstance(data, dict) else None)
    if resolved_kind == "countermeasure":
        return "countermeasure", validate_countermeasure(data)
    return resolved_kind, [f"unsupported kind: {resolved_kind}"]


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(
        prog="validate_save_memory.py",
        description="Validate ADR-006 save envelopes and ЗР-13 countermeasure entries.",
    )
    parser.add_argument(
        "paths",
        nargs="+",
        help="One or more JSON files to validate.",
    )
    parser.add_argument(
        "--kind",
        choices=("auto", "save", "countermeasure"),
        default="auto",
        help="Document kind to validate (default: auto).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit deterministic JSON report to stdout.",
    )

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    results: list[dict[str, Any]] = []
    has_validation_error = False

    for raw_path in args.paths:
        path = Path(raw_path)
        if not path.is_file():
            sys.stderr.write(f"ERROR: file not found or not a regular file: {path}\n")
            return 2
        try:
            resolved_kind, errors = validate_file(path, kind=args.kind)
        except (OSError, UnicodeDecodeError) as exc:
            sys.stderr.write(f"ERROR: failed to read {path}: {exc}\n")
            return 2

        ok = len(errors) == 0
        if not ok:
            has_validation_error = True
        results.append(
            {
                "errors": errors,
                "kind": resolved_kind,
                "ok": ok,
                "path": path.as_posix(),
            }
        )

    if args.json:
        report = {
            "ok": not has_validation_error,
            "results": results,
        }
        sys.stdout.write(
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        )
    else:
        for item in results:
            if item["ok"]:
                sys.stdout.write(f"OK [{item['kind']}]: {item['path']}\n")
            else:
                sys.stdout.write(f"FAIL [{item['kind']}]: {item['path']}\n")
                for err in item["errors"]:
                    sys.stdout.write(f"  - {err}\n")

    return 1 if has_validation_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
