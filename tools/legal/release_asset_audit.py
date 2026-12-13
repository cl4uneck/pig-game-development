#!/usr/bin/env python3
"""Audit release build manifest against assets/provenance.jsonl, M5 license rules, and AI disclosure trace."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_PROVENANCE = REPO / "assets" / "provenance.jsonl"
DEFAULT_ALLOWLIST = REPO / "assets" / "licenses" / "allowlist.json"
DEFAULT_NOTICES = REPO / "THIRD_PARTY_NOTICES.md"

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RECORD_REF_RE = re.compile(r"^R-(\d+)$")
MD_ROW_RE = re.compile(r"^\|(.+)\|$")

STABILITY_LICENSE = "Stability-AI-Community"
STABILITY_NOTICE = (
    "This Stability AI Model is licensed under the Stability AI Community License, "
    "Copyright (c) Stability AI Ltd. All Rights Reserved"
)

ERROR_CLASSES = (
    "uncovered_file",
    "duplicate_record",
    "sha256_mismatch",
    "disallowed_license",
    "missing_attribution",
    "invalid_terms_snapshot_sha256",
    "missing_stability_notice",
    "incomplete_ai_disclosure",
)


class InputError(ValueError):
    """Raised when input files are missing, empty, or syntactically invalid (exit code 2)."""


def _nonempty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _read_json(path: Path, label: str) -> object:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"{label}: cannot read {path}: {exc}") from exc
    if not text.strip():
        raise InputError(f"{label}: file is empty: {path}")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise InputError(f"{label}: invalid JSON in {path}: {exc}") from exc


def load_manifest(path: Path) -> list[dict[str, str]]:
    data = _read_json(path, "manifest")
    if not isinstance(data, dict):
        raise InputError("manifest: expected a JSON object")
    shipped = data.get("shipped")
    if not isinstance(shipped, list) or not shipped:
        raise InputError("manifest: 'shipped' must be a non-empty list")

    items: list[dict[str, str]] = []
    seen_paths: set[str] = set()
    for idx, entry in enumerate(shipped):
        if not isinstance(entry, dict):
            raise InputError(f"manifest: shipped[{idx}] must be an object")
        rel_path = entry.get("path")
        sha256 = entry.get("sha256")
        if not _nonempty_str(rel_path):
            raise InputError(f"manifest: shipped[{idx}].path must be a non-empty string")
        if not isinstance(sha256, str) or not SHA256_RE.fullmatch(sha256):
            raise InputError(f"manifest: shipped[{idx}].sha256 must be 64 lowercase hex chars")
        if rel_path in seen_paths:
            raise InputError(f"manifest: duplicate shipped path '{rel_path}'")
        seen_paths.add(rel_path)
        items.append({"path": rel_path, "sha256": sha256})
    return items


def load_provenance(path: Path) -> list[tuple[int, dict]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"provenance: cannot read {path}: {exc}") from exc
    if not text.strip():
        raise InputError(f"provenance: file is empty: {path}")

    records: list[tuple[int, dict]] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except ValueError as exc:
            raise InputError(f"provenance:{line_no}: invalid JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise InputError(f"provenance:{line_no}: expected a JSON object")
        if not _nonempty_str(obj.get("path")):
            raise InputError(f"provenance:{line_no}: missing non-empty 'path'")
        if not isinstance(obj.get("sha256"), str):
            raise InputError(f"provenance:{line_no}: missing string 'sha256'")
        if not _nonempty_str(obj.get("license")):
            raise InputError(f"provenance:{line_no}: missing non-empty 'license'")
        if not isinstance(obj.get("ai_generated"), bool):
            raise InputError(f"provenance:{line_no}: 'ai_generated' must be a boolean")
        records.append((line_no, obj))

    if not records:
        raise InputError(f"provenance: no records found in {path}")
    return records


def load_allowlist(path: Path) -> dict[str, dict]:
    data = _read_json(path, "allowlist")
    if not isinstance(data, dict) or not isinstance(data.get("licenses"), list) or not data["licenses"]:
        raise InputError("allowlist: 'licenses' must be a non-empty list")
    result: dict[str, dict] = {}
    for idx, entry in enumerate(data["licenses"]):
        if not isinstance(entry, dict) or not _nonempty_str(entry.get("id")) or not _nonempty_str(entry.get("verdict")):
            raise InputError(f"allowlist: licenses[{idx}] must have non-empty 'id' and 'verdict'")
        result[entry["id"]] = entry
    return result


def _resolve_trace_target(ref: str, by_record_id: dict[str, str]) -> str:
    ref = ref.strip().strip("`")
    if RECORD_REF_RE.fullmatch(ref):
        return by_record_id.get(ref, ref)
    return ref


def _parse_json_trace(data: object, by_record_id: dict[str, str]) -> list[tuple[str, str]]:
    if isinstance(data, dict):
        for key in ("entries", "trace", "phrases", "records"):
            if key in data:
                data = data[key]
                break
        else:
            if not data:
                raise InputError("disclosure-trace: JSON object is empty")
            entries: list[tuple[str, str]] = []
            for k, v in data.items():
                if not _nonempty_str(k) or not _nonempty_str(v):
                    raise InputError("disclosure-trace: mapping keys and phrases must be non-empty strings")
                entries.append((_resolve_trace_target(k, by_record_id), v.strip()))
            return entries

    if not isinstance(data, list) or not data:
        raise InputError("disclosure-trace: expected a non-empty list of trace entries")

    entries = []
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            raise InputError(f"disclosure-trace: entry[{idx}] must be an object")
        target = item.get("path") or item.get("record") or item.get("id")
        phrase = item.get("phrase") or item.get("text") or item.get("disclosure")
        if not _nonempty_str(target) or not _nonempty_str(phrase):
            raise InputError(f"disclosure-trace: entry[{idx}] must have non-empty target ('path'/'record') and 'phrase'")
        entries.append((_resolve_trace_target(target, by_record_id), phrase.strip()))
    return entries


def _parse_markdown_trace(text: str, by_record_id: dict[str, str]) -> list[tuple[str, str]]:
    rows: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not MD_ROW_RE.match(stripped):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
            continue
        rows.append(cells)

    if len(rows) < 2:
        raise InputError("disclosure-trace: markdown table must have a header and at least one data row")

    header = [c.lower() for c in rows[0]]
    phrase_idx = next((i for i, h in enumerate(header) if h in ("phrase", "фраза", "text")), 1)
    ref_idx = next((i for i, h in enumerate(header) if h in ("record", "path", "запись", "asset")), 2)

    entries: list[tuple[str, str]] = []
    for row_num, cells in enumerate(rows[1:], start=1):
        if len(cells) <= max(phrase_idx, ref_idx):
            raise InputError(f"disclosure-trace: markdown row {row_num} has too few columns")
        phrase = cells[phrase_idx].strip()
        target = cells[ref_idx].strip()
        if not phrase or not target:
            raise InputError(f"disclosure-trace: markdown row {row_num} has empty phrase or record reference")
        entries.append((_resolve_trace_target(target, by_record_id), phrase))
    return entries


def load_disclosure_trace(path: Path, by_record_id: dict[str, str]) -> list[tuple[str, str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"disclosure-trace: cannot read {path}: {exc}") from exc
    if not text.strip():
        raise InputError(f"disclosure-trace: file is empty: {path}")

    stripped = text.lstrip()
    if path.suffix.lower() == ".json" or stripped.startswith(("{", "[")):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise InputError(f"disclosure-trace: invalid JSON in {path}: {exc}") from exc
        return _parse_json_trace(data, by_record_id)
    return _parse_markdown_trace(text, by_record_id)


def audit(
    manifest_items: list[dict[str, str]],
    provenance_records: list[tuple[int, dict]],
    allowlist: dict[str, dict],
    notices_text: str | None,
    trace_entries: list[tuple[str, str]] | None,
) -> dict:
    errors: dict[str, list[dict]] = {cls: [] for cls in ERROR_CLASSES}

    by_path: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    by_record_id: dict[str, str] = {}
    for idx, (line_no, record) in enumerate(provenance_records, start=1):
        by_path[record["path"]].append((line_no, record))
        by_record_id[f"R-{idx:02d}"] = record["path"]
        by_record_id[f"R-{line_no:02d}"] = record["path"]

    for rel_path, matches in sorted(by_path.items()):
        if len(matches) > 1:
            errors["duplicate_record"].append({
                "path": rel_path,
                "count": len(matches),
                "lines": [line_no for line_no, _ in matches],
            })

    shipped_paths = {item["path"] for item in manifest_items}
    covered_count = 0
    matched_shipped_records: list[tuple[int, dict]] = []

    for item in manifest_items:
        rel_path = item["path"]
        expected_sha = item["sha256"]
        matches = by_path.get(rel_path, [])
        if not matches:
            errors["uncovered_file"].append({"path": rel_path, "reason": "no provenance record"})
            continue
        if len(matches) > 1:
            # Duplicate already recorded above; still inspect unique/first? No, duplicate means not uniquely covered.
            continue

        line_no, record = matches[0]
        actual_sha = record.get("sha256")
        if actual_sha != expected_sha:
            errors["sha256_mismatch"].append({
                "path": rel_path,
                "line": line_no,
                "manifest_sha256": expected_sha,
                "registry_sha256": actual_sha,
            })
        else:
            covered_count += 1

        matched_shipped_records.append((line_no, record))

    uses_stability = False
    ai_shipped_paths: set[str] = set()

    for line_no, record in matched_shipped_records:
        rel_path = record["path"]
        license_id = record["license"]
        entry = allowlist.get(license_id)
        if entry is None:
            errors["disallowed_license"].append({
                "path": rel_path,
                "line": line_no,
                "license": license_id,
                "reason": "license not found in allowlist",
            })
        elif entry["verdict"] not in ("allowed", "conditional"):
            errors["disallowed_license"].append({
                "path": rel_path,
                "line": line_no,
                "license": license_id,
                "reason": entry.get("reason", f"verdict is '{entry['verdict']}'"),
            })
        elif entry.get("requires_attribution") or license_id.lower().startswith("cc-by-"):
            if not _nonempty_str(record.get("attribution")):
                errors["missing_attribution"].append({
                    "path": rel_path,
                    "line": line_no,
                    "license": license_id,
                    "reason": "non-empty attribution required by license",
                })

        snapshot_sha = record.get("terms_snapshot_sha256")
        if license_id != "project-owned":
            if not isinstance(snapshot_sha, str) or not SHA256_RE.fullmatch(snapshot_sha):
                errors["invalid_terms_snapshot_sha256"].append({
                    "path": rel_path,
                    "line": line_no,
                    "license": license_id,
                    "terms_snapshot_sha256": snapshot_sha,
                    "reason": "must be 64 lowercase hex chars for external licenses",
                })
        elif snapshot_sha is not None and (not isinstance(snapshot_sha, str) or not SHA256_RE.fullmatch(snapshot_sha)):
            errors["invalid_terms_snapshot_sha256"].append({
                "path": rel_path,
                "line": line_no,
                "license": license_id,
                "terms_snapshot_sha256": snapshot_sha,
                "reason": "must be null or 64 lowercase hex chars",
            })

        if license_id == STABILITY_LICENSE:
            uses_stability = True

        if record.get("ai_generated") is True:
            ai_shipped_paths.add(rel_path)

    if uses_stability:
        if not notices_text or STABILITY_NOTICE not in notices_text:
            errors["missing_stability_notice"].append({
                "license": STABILITY_LICENSE,
                "required_notice": STABILITY_NOTICE,
                "reason": "required Stability AI Community License NOTICE text not found",
            })

    traced_counts: dict[str, int] = defaultdict(int)
    if trace_entries is not None:
        for target_path, _phrase in trace_entries:
            traced_counts[target_path] += 1

    ai_traced_paths = {p for p in ai_shipped_paths if traced_counts.get(p, 0) == 1}

    for rel_path in sorted(ai_shipped_paths):
        count = traced_counts.get(rel_path, 0)
        if count == 0:
            errors["incomplete_ai_disclosure"].append({
                "path": rel_path,
                "reason": "shipped ai_generated=true record has no disclosure phrase",
            })
        elif count > 1:
            errors["incomplete_ai_disclosure"].append({
                "path": rel_path,
                "count": count,
                "reason": "shipped ai_generated=true record has duplicate disclosure phrases",
            })

    for target_path, count in sorted(traced_counts.items()):
        if target_path not in ai_shipped_paths:
            errors["incomplete_ai_disclosure"].append({
                "path": target_path,
                "count": count,
                "reason": "disclosure phrase does not map to a shipped ai_generated=true record",
            })

    extra_registry_records = sorted(set(by_path.keys()) - shipped_paths)
    errors_by_class = {cls: len(items) for cls, items in errors.items() if items}
    total_errors = sum(errors_by_class.values())
    shipped_total = len(manifest_items)
    coverage_percent = round(100.0 * covered_count / shipped_total, 2) if shipped_total else 0.0

    ok = total_errors == 0
    return {
        "ok": ok,
        "exit_code": 0 if ok else 1,
        "summary": {
            "shipped_total": shipped_total,
            "covered_total": covered_count,
            "coverage_percent": coverage_percent,
            "ai_shipped_total": len(ai_shipped_paths),
            "ai_traced_total": len(ai_traced_paths),
            "error_count": total_errors,
            "errors_by_class": errors_by_class,
        },
        "errors": errors,
        "extra_registry_records": extra_registry_records,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Exit codes: 0 = PASS, 1 = audit failure (JSON summary), 2 = invalid/empty/corrupt input.",
    )
    parser.add_argument("--manifest", type=Path, required=True, help="Build manifest JSON with 'shipped' list")
    parser.add_argument("--provenance", type=Path, default=DEFAULT_PROVENANCE,
                        help="Provenance JSONL registry (default: assets/provenance.jsonl)")
    parser.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST,
                        help="License allowlist JSON (default: assets/licenses/allowlist.json)")
    parser.add_argument("--notices", type=Path, default=None,
                        help="THIRD_PARTY_NOTICES.md path (default: repo THIRD_PARTY_NOTICES.md if present)")
    parser.add_argument("--disclosure-trace", type=Path, default=None,
                        help="AI disclosure trace table (JSON or Markdown) for 1-to-1 verification")
    args = parser.parse_args(argv)

    try:
        manifest_items = load_manifest(args.manifest)
        provenance_records = load_provenance(args.provenance)
        allowlist = load_allowlist(args.allowlist)

        by_record_id: dict[str, str] = {}
        for idx, (line_no, record) in enumerate(provenance_records, start=1):
            by_record_id[f"R-{idx:02d}"] = record["path"]
            by_record_id[f"R-{line_no:02d}"] = record["path"]

        notices_text: str | None = None
        if args.notices is not None:
            try:
                notices_text = args.notices.read_text(encoding="utf-8")
            except OSError as exc:
                raise InputError(f"notices: cannot read {args.notices}: {exc}") from exc
        elif DEFAULT_NOTICES.is_file():
            notices_text = DEFAULT_NOTICES.read_text(encoding="utf-8")

        trace_entries = None
        if args.disclosure_trace is not None:
            trace_entries = load_disclosure_trace(args.disclosure_trace, by_record_id)

        report = audit(manifest_items, provenance_records, allowlist, notices_text, trace_entries)
    except InputError as exc:
        report = {
            "ok": False,
            "exit_code": 2,
            "input_errors": [str(exc)],
        }
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return 2

    print(json.dumps(report, ensure_ascii=True, indent=2))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
