#!/usr/bin/env python3
"""Standalone stdlib validator for historical save fixture inventory completeness.

Contract: testing/m5-historical-save-fixture-inventory.md (pig-game-base).

Checks the fixture archive against the immutable list of past internal builds:
exactly one archive entry per listed build, 40-hex commit SHAs, 64-hex SHA-256
fixture file hashes, ADR-006 envelope fields (kind, schemaVersion,
contentVersion, gameVersion). A missing build or a duplicate entry is FAIL even
when every present fixture loaded successfully; equal row counts alone prove
nothing (case 4.3).
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import re
import sys as _sys
from pathlib import Path
from typing import Any, NoReturn

COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

SAVE_KINDS = ("HostMetaSave", "RunSave", "GuestJournal")

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


def _reject_nonfinite_constant(constant: str) -> NoReturn:
    raise ValueError(f"invalid JSON constant: {constant!r}")


def _no_duplicate_keys_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key!r}")
        obj[key] = value
    return obj


def parse_strict_json(text: str) -> Any:
    """Parse JSON strictly, rejecting duplicate keys and NaN/Infinity constants."""
    return json.loads(
        text,
        object_pairs_hook=_no_duplicate_keys_hook,
        parse_constant=_reject_nonfinite_constant,
    )


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and len(value) > 0 and bool(value.strip())


def _as_positive_int(value: Any) -> int | None:
    """JSON integer (int or finite float with .0, never bool) strictly above 0."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer() and value > 0:
        return int(value)
    return None


def _is_relative_posix_path(value: str) -> bool:
    if "\\" in value or value.startswith("/") or value.strip() != value:
        return False
    parts = value.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def validate_builds_document(data: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate the builds catalog. Returns (normalized builds, errors)."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return [], ["builds: root must be a JSON object"]
    raw_builds = data.get("builds")
    if not isinstance(raw_builds, list) or not raw_builds:
        return [], ["builds: 'builds' must be a non-empty array"]
    normalized: list[dict[str, Any]] = []
    seen_ids: dict[str, int] = {}
    for index, item in enumerate(raw_builds):
        prefix = f"builds[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix}: entry must be an object")
            continue
        build_id = item.get("buildId")
        game_version = item.get("gameVersion")
        commit_sha = item.get("commitSha")
        if not _is_nonempty_str(build_id):
            errors.append(f"{prefix}.buildId: must be a non-empty string")
        if not _is_nonempty_str(game_version):
            errors.append(f"{prefix}.gameVersion: must be a non-empty string")
        if not (isinstance(commit_sha, str) and COMMIT_SHA_RE.fullmatch(commit_sha)):
            errors.append(f"{prefix}.commitSha: must be a 40-hex lowercase SHA")
        if isinstance(build_id, str) and build_id in seen_ids:
            errors.append(f"{prefix}.buildId: duplicate build id {build_id!r}")
        elif isinstance(build_id, str):
            seen_ids[build_id] = index
        normalized.append(
            {
                "buildId": build_id if isinstance(build_id, str) else None,
                "gameVersion": game_version if isinstance(game_version, str) else None,
                "commitSha": commit_sha if isinstance(commit_sha, str) else None,
            }
        )
    return normalized, errors


def validate_archive_document(data: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate archive entries. Returns (normalized entries, errors)."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return [], ["archive: root must be a JSON object"]
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        return [], ["archive: 'entries' must be an array"]
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(raw_entries):
        prefix = f"archive[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix}: entry must be an object")
            continue
        entry: dict[str, Any] = {}
        for field in ("buildId", "commitSha", "fixturePath", "fixtureSha256", "kind", "gameVersion", "contentVersion"):
            value = item.get(field)
            if not _is_nonempty_str(value):
                errors.append(f"{prefix}.{field}: must be a non-empty string")
            entry[field] = value if isinstance(value, str) else None
        schema_version = item.get("schemaVersion")
        positive = _as_positive_int(schema_version)
        if positive is None:
            errors.append(f"{prefix}.schemaVersion: must be a positive integer")
        entry["schemaVersion"] = positive
        commit_sha = entry["commitSha"]
        if commit_sha is not None and not COMMIT_SHA_RE.fullmatch(commit_sha):
            errors.append(f"{prefix}.commitSha: must be a 40-hex lowercase SHA")
        fixture_sha = entry["fixtureSha256"]
        if fixture_sha is not None and not SHA256_RE.fullmatch(fixture_sha):
            errors.append(f"{prefix}.fixtureSha256: must be a 64-hex lowercase SHA-256")
        fixture_path = entry["fixturePath"]
        if fixture_path is not None and not _is_relative_posix_path(fixture_path):
            errors.append(f"{prefix}.fixturePath: must be a relative POSIX path")
        kind = entry["kind"]
        if kind is not None and kind not in SAVE_KINDS:
            errors.append(f"{prefix}.kind: must be one of {', '.join(SAVE_KINDS)}")
        normalized.append(entry)
    return normalized, errors


def check_completeness(
    builds: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    doc_errors: list[str],
) -> tuple[bool, dict[str, Any]]:
    """Compare archive entries against the builds list. Returns (verdict, report)."""
    counts: dict[str, int] = {build["buildId"]: 0 for build in builds if build["buildId"] is not None}
    version_by_id: dict[str, str | None] = {
        build["buildId"]: build["gameVersion"] for build in builds if build["buildId"] is not None
    }
    errors: list[str] = list(doc_errors)
    for index, entry in enumerate(entries):
        build_id = entry["buildId"]
        prefix = f"archive[{index}]"
        if build_id is None:
            continue
        if build_id not in counts:
            errors.append(f"{prefix}: unknown buildId {build_id!r} not in builds list")
            continue
        counts[build_id] += 1
        expected_version = version_by_id[build_id]
        if expected_version is not None and entry["gameVersion"] != expected_version:
            errors.append(
                f"{prefix}.gameVersion: {entry['gameVersion']!r} does not match "
                f"builds entry {expected_version!r} for {build_id}"
            )
    missing = sorted(build_id for build_id, count in counts.items() if count == 0)
    duplicated = sorted(build_id for build_id, count in counts.items() if count > 1)
    for build_id in missing:
        errors.append(f"completeness: missing fixture entry for build {build_id}")
    for build_id in duplicated:
        errors.append(f"completeness: duplicate fixture entries ({counts[build_id]}) for build {build_id}")

    per_build = []
    for build in builds:
        build_id = build["buildId"]
        count = counts.get(build_id, 0)
        per_build.append(
            {
                "buildId": build_id,
                "commitSha": build["commitSha"],
                "entries": count,
                "status": "one entry" if count == 1 else ("missing" if count == 0 else "duplicate"),
            }
        )

    ok = not errors
    report = {
        "ok": ok,
        "verdict": "PASS" if ok else "FAIL",
        "buildsTotal": len(builds),
        "archiveEntries": len(entries),
        "uniqueBuilds": sum(1 for count in counts.values() if count > 0),
        "missing": missing,
        "duplicated": duplicated,
        "perBuild": per_build,
        "errors": errors,
    }
    return ok, report


def verify(builds_text: str, archive_text: str) -> tuple[bool, dict[str, Any]]:
    """Verify the archive against the builds catalog. Returns (verdict, report)."""
    doc_errors: list[str] = []
    try:
        builds_data = parse_strict_json(builds_text)
    except (json.JSONDecodeError, ValueError) as exc:
        return False, {"ok": False, "verdict": "FAIL", "errors": [f"builds: {exc}"]}
    try:
        archive_data = parse_strict_json(archive_text)
    except (json.JSONDecodeError, ValueError) as exc:
        return False, {"ok": False, "verdict": "FAIL", "errors": [f"archive: {exc}"]}
    builds, build_errors = validate_builds_document(builds_data)
    entries, archive_errors = validate_archive_document(archive_data)
    doc_errors.extend(build_errors)
    doc_errors.extend(archive_errors)
    return check_completeness(builds, entries, doc_errors)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def _read_document(path: Path, label: str) -> str:
    if not path.is_file():
        _sys.stderr.write(f"ERROR: {label} file not found or not a regular file: {path}\n")
        raise SystemExit(EXIT_USAGE)
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        _sys.stderr.write(f"ERROR: failed to read {label} file {path}: {exc}\n")
        raise SystemExit(EXIT_USAGE)


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(
        prog="verify_historical_inventory.py",
        description=(
            "Verify the historical save fixture archive against the immutable list of "
            "past internal builds (testing/m5-historical-save-fixture-inventory.md)."
        ),
    )
    parser.add_argument("--builds", required=True, help="Builds catalog JSON: {\"builds\": [...]}")
    parser.add_argument("--archive", required=True, help="Archive inventory JSON: {\"entries\": [...]}")
    parser.add_argument("--json", action="store_true", help="Emit deterministic JSON report to stdout.")

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE

    builds_text = _read_document(Path(args.builds), "builds")
    archive_text = _read_document(Path(args.archive), "archive")

    ok, report = verify(builds_text, archive_text)

    if args.json:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    else:
        sys.stdout.write(f"verdict: {report['verdict']}\n")
        sys.stdout.write(
            f"builds={report['buildsTotal']} entries={report['archiveEntries']} "
            f"unique={report['uniqueBuilds']} missing={len(report['missing'])} "
            f"duplicated={len(report['duplicated'])}\n"
        )
        for item in report["perBuild"]:
            sys.stdout.write(f"  {item['status']}: {item['buildId']} ({item['entries']})\n")
        for err in report["errors"]:
            sys.stdout.write(f"  - {err}\n")

    return EXIT_PASS if ok else EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
