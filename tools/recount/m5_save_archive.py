#!/usr/bin/env python3
"""Validate M5 historical save fixture archive completeness and ADR-006 metadata.

Exit codes:
    0: Archive completeness, metadata, and on-disk SHA-256 checks passed (PASS).
    1: Completeness, metadata, ADR-006 envelope, SHA-256, or JSON format check failed (FAIL).
    2: CLI usage error or I/O error reading/writing CLI paths.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Any

ALLOWED_KINDS = frozenset({"HostMetaSave", "RunSave", "GuestJournal"})
EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE_OR_IO = 2

_HEX40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def as_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Decode JSON object while rejecting duplicate keys."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def reject_nonfinite_constant(text: str) -> Any:
    """Reject non-standard JSON constants such as NaN and Infinity."""
    raise ValueError(f"non-finite JSON constant {text!r}")


def loads_strict(text: str) -> Any:
    """Parse JSON strictly without duplicate keys or non-finite numbers."""
    return json.loads(
        text,
        object_pairs_hook=as_object,
        parse_constant=reject_nonfinite_constant,
    )


def load_json_file(path: Path) -> Any:
    """Read UTF-8 JSON file with strict parsing.

    Raises OSError on file access errors, and ValueError/UnicodeDecodeError on
    malformed JSON or duplicate keys.
    """
    raw_text = path.read_text(encoding="utf-8")
    return loads_strict(raw_text)


def is_strict_int(value: Any) -> bool:
    """Return True only for int values that are not bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def _require_non_empty_str(
    obj: dict[str, Any], key: str, where: str, errors: list[str]
) -> str | None:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{where}/{key}: expected non-empty string")
        return None
    return value


def _require_positive_int(
    obj: dict[str, Any], key: str, where: str, errors: list[str]
) -> int | None:
    value = obj.get(key)
    if not is_strict_int(value) or value < 1:
        errors.append(f"{where}/{key}: expected positive integer (bool is not allowed)")
        return None
    return value


def _require_hex(
    obj: dict[str, Any],
    key: str,
    pattern: re.Pattern[str],
    expected_desc: str,
    where: str,
    errors: list[str],
) -> str | None:
    value = _require_non_empty_str(obj, key, where, errors)
    if value is None:
        return None
    if not pattern.match(value):
        errors.append(f"{where}/{key}: expected {expected_desc}")
        return None
    return value.lower()


def _validate_relative_path(
    raw_path: str, archive_root: Path | None, where: str, errors: list[str]
) -> Path | None:
    if "\x00" in raw_path:
        errors.append(f"{where}/fixturePath: NUL byte is not allowed")
        return None
    normalized_slashes = raw_path.replace("\\", "/")
    if (
        normalized_slashes.startswith("/")
        or _DRIVE_PREFIX_RE.match(normalized_slashes)
        or Path(raw_path).is_absolute()
    ):
        errors.append(f"{where}/fixturePath: must be a relative path, got {raw_path!r}")
        return None

    posix_parts = PurePosixPath(normalized_slashes).parts
    if ".." in posix_parts:
        errors.append(f"{where}/fixturePath: path traversal '..' is not allowed")
        return None

    if archive_root is None:
        return Path(*posix_parts)

    root_resolved = archive_root.resolve()
    candidate = (root_resolved / Path(*posix_parts)).resolve()
    if not candidate.is_relative_to(root_resolved):
        errors.append(f"{where}/fixturePath: escapes archive root")
        return None
    return candidate


def validate_catalog(raw_catalog: Any) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Parse and validate the fixed catalog of past internal builds."""
    errors: list[str] = []
    if isinstance(raw_catalog, dict):
        builds = raw_catalog.get("builds")
        if not isinstance(builds, list):
            return {}, ["/catalog/builds: expected list of build objects"]
    elif isinstance(raw_catalog, list):
        builds = raw_catalog
    else:
        return {}, ["/catalog: expected JSON object with 'builds' or JSON array"]

    if not builds:
        return {}, ["/catalog/builds: catalog must contain at least one build"]

    builds_by_id: dict[str, dict[str, str]] = {}
    for index, entry in enumerate(builds):
        where = f"/catalog/builds/{index}"
        if not isinstance(entry, dict):
            errors.append(f"{where}: expected JSON object")
            continue

        build_id = _require_non_empty_str(entry, "buildId", where, errors)
        game_version = _require_non_empty_str(entry, "gameVersion", where, errors)
        commit_sha = _require_hex(entry, "commitSha", _HEX40_RE, "40-char hex SHA", where, errors)

        if build_id is None:
            continue
        if build_id in builds_by_id:
            errors.append(f"{where}/buildId: duplicate catalog buildId {build_id!r}")
            continue
        if game_version is not None and commit_sha is not None:
            builds_by_id[build_id] = {
                "buildId": build_id,
                "gameVersion": game_version,
                "commitSha": commit_sha,
            }

    return builds_by_id, errors


def _extract_archive_records(raw_archive: Any) -> tuple[list[Any] | None, str | None]:
    if isinstance(raw_archive, list):
        return raw_archive, None
    if isinstance(raw_archive, dict):
        for key in ("entries", "records"):
            if key in raw_archive:
                records = raw_archive[key]
                if not isinstance(records, list):
                    return None, f"/archive/{key}: expected list of archive records"
                return records, None
        return None, "/archive: expected 'entries' or 'records' list"
    return None, "/archive: expected JSON object or JSON array"


def _validate_disk_fixture(
    fixture_file: Path,
    record_meta: dict[str, Any],
    where: str,
    errors: list[str],
) -> None:
    try:
        raw_bytes = fixture_file.read_bytes()
    except OSError as exc:
        errors.append(f"{where}/fixturePath: cannot read file {fixture_file}: {exc}")
        return

    actual_sha256 = hashlib.sha256(raw_bytes).hexdigest().lower()
    expected_sha256 = record_meta["fileSha256"]
    if expected_sha256 is not None and actual_sha256 != expected_sha256:
        errors.append(
            f"{where}/fileSha256: mismatch for {fixture_file.name} "
            f"(expected {expected_sha256}, actual {actual_sha256})"
        )

    try:
        envelope = loads_strict(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        errors.append(f"{where}/fixturePath: invalid ADR-006 JSON in {fixture_file.name}: {exc}")
        return

    if not isinstance(envelope, dict):
        errors.append(f"{where}/fixturePath: ADR-006 fixture must be a JSON object")
        return

    if "format" in envelope and envelope["format"] != "pig-save":
        errors.append(
            f"{where}/fixturePath/format: expected 'pig-save', got {envelope['format']!r}"
        )

    env_where = f"{where}/envelope"
    env_kind = _require_non_empty_str(envelope, "kind", env_where, errors)
    if env_kind is not None and env_kind not in ALLOWED_KINDS:
        errors.append(f"{env_where}/kind: unsupported kind {env_kind!r}")
    elif env_kind is not None and record_meta["kind"] is not None and env_kind != record_meta["kind"]:
        errors.append(
            f"{env_where}/kind: envelope kind {env_kind!r} does not match record {record_meta['kind']!r}"
        )

    env_schema = _require_positive_int(envelope, "schemaVersion", env_where, errors)
    if (
        env_schema is not None
        and record_meta["schemaVersion"] is not None
        and env_schema != record_meta["schemaVersion"]
    ):
        errors.append(
            f"{env_where}/schemaVersion: envelope {env_schema} != record {record_meta['schemaVersion']}"
        )

    env_content = _require_positive_int(envelope, "contentVersion", env_where, errors)
    if (
        env_content is not None
        and record_meta["contentVersion"] is not None
        and env_content != record_meta["contentVersion"]
    ):
        errors.append(
            f"{env_where}/contentVersion: envelope {env_content} != record {record_meta['contentVersion']}"
        )

    env_game = _require_non_empty_str(envelope, "gameVersion", env_where, errors)
    if (
        env_game is not None
        and record_meta["gameVersion"] is not None
        and env_game != record_meta["gameVersion"]
    ):
        errors.append(
            f"{env_where}/gameVersion: envelope {env_game!r} != record {record_meta['gameVersion']!r}"
        )

    env_checksum = _require_non_empty_str(envelope, "checksum", env_where, errors)
    if (
        env_checksum is not None
        and record_meta["checksum"] is not None
        and env_checksum != record_meta["checksum"]
    ):
        errors.append(
            f"{env_where}/checksum: envelope checksum does not match record checksum"
        )


def validate_archive(
    raw_catalog: Any,
    raw_archive: Any,
    *,
    archive_root: Path | None = None,
    require_files: bool = False,
) -> dict[str, Any]:
    """Validate historical save archive completeness and ADR-006 metadata.

    Completeness is evaluated strictly against the fixed build catalog and is
    kept independent of migration/load status.
    """
    builds_by_id, catalog_errors = validate_catalog(raw_catalog)
    errors: list[str] = list(catalog_errors)

    records, archive_err = _extract_archive_records(raw_archive)
    if archive_err is not None:
        errors.append(archive_err)
        records = []
    assert records is not None

    counts_by_build: Counter[str] = Counter({build_id: 0 for build_id in builds_by_id})
    unknown_builds: list[str] = []
    seen_paths: set[str] = set()
    load_status_counts: Counter[str] = Counter()
    migration_status_counts: Counter[str] = Counter()

    for index, record in enumerate(records):
        where = f"/archive/entries/{index}"
        if not isinstance(record, dict):
            errors.append(f"{where}: expected JSON object")
            continue

        load_status = record.get("loadStatus")
        if isinstance(load_status, str) and load_status.strip():
            load_status_counts[load_status] += 1
        migration_status = record.get("migrationStatus")
        if isinstance(migration_status, str) and migration_status.strip():
            migration_status_counts[migration_status] += 1

        build_id = _require_non_empty_str(record, "buildId", where, errors)
        game_version = _require_non_empty_str(record, "gameVersion", where, errors)
        commit_sha = _require_hex(record, "commitSha", _HEX40_RE, "40-char hex SHA", where, errors)
        fixture_path_raw = _require_non_empty_str(record, "fixturePath", where, errors)
        file_sha256 = _require_hex(
            record, "fileSha256", _HEX64_RE, "64-char hex SHA-256", where, errors
        )
        kind = _require_non_empty_str(record, "kind", where, errors)
        if kind is not None and kind not in ALLOWED_KINDS:
            errors.append(f"{where}/kind: unsupported kind {kind!r}")
            kind = None
        schema_version = _require_positive_int(record, "schemaVersion", where, errors)
        content_version = _require_positive_int(record, "contentVersion", where, errors)
        checksum = _require_non_empty_str(record, "checksum", where, errors)

        resolved_fixture: Path | None = None
        if fixture_path_raw is not None:
            norm_path = PurePosixPath(fixture_path_raw.replace("\\", "/")).as_posix()
            if norm_path in seen_paths:
                errors.append(f"{where}/fixturePath: duplicate fixturePath {norm_path!r}")
            else:
                seen_paths.add(norm_path)
            resolved_fixture = _validate_relative_path(
                fixture_path_raw, archive_root, where, errors
            )

        if build_id is not None:
            if build_id in builds_by_id:
                counts_by_build[build_id] += 1
                expected = builds_by_id[build_id]
                if game_version is not None and game_version != expected["gameVersion"]:
                    errors.append(
                        f"{where}/gameVersion: expected {expected['gameVersion']!r} "
                        f"for {build_id}, got {game_version!r}"
                    )
                if commit_sha is not None and commit_sha != expected["commitSha"]:
                    errors.append(
                        f"{where}/commitSha: expected {expected['commitSha']} "
                        f"for {build_id}, got {commit_sha}"
                    )
            else:
                unknown_builds.append(build_id)
                errors.append(f"{where}/buildId: unknown buildId {build_id!r} not in catalog")

        if resolved_fixture is not None and archive_root is not None:
            if resolved_fixture.is_file():
                _validate_disk_fixture(
                    resolved_fixture,
                    {
                        "fileSha256": file_sha256,
                        "kind": kind,
                        "schemaVersion": schema_version,
                        "contentVersion": content_version,
                        "gameVersion": game_version,
                        "checksum": checksum,
                    },
                    where,
                    errors,
                )
            elif require_files:
                errors.append(
                    f"{where}/fixturePath: fixture file missing on disk: {resolved_fixture}"
                )

    missing_builds = sorted(bid for bid, count in counts_by_build.items() if count == 0)
    duplicate_builds = sorted(bid for bid, count in counts_by_build.items() if count > 1)
    unique_matched_builds = sum(1 for count in counts_by_build.values() if count >= 1)

    for bid in missing_builds:
        errors.append(f"/completeness: missing archive entry for build {bid!r}")
    for bid in duplicate_builds:
        errors.append(
            f"/completeness: duplicate archive entries ({counts_by_build[bid]}) for build {bid!r}"
        )

    is_pass = (
        not missing_builds
        and not duplicate_builds
        and not unknown_builds
        and not errors
    )

    return {
        "completenessStatus": "PASS" if is_pass else "FAIL",
        "catalogBuildCount": len(builds_by_id),
        "archiveRecordCount": len(records),
        "uniqueMatchedBuildCount": unique_matched_builds,
        "missingBuilds": missing_builds,
        "duplicateBuilds": duplicate_builds,
        "unknownBuilds": sorted(set(unknown_builds)),
        "errors": errors,
        "migrationSummary": {
            "note": "Migration/load status is tracked separately and does not affect completenessStatus.",
            "byLoadStatus": dict(sorted(load_status_counts.items())),
            "byMigrationStatus": dict(sorted(migration_status_counts.items())),
        },
    }


def format_report_json(report: dict[str, Any]) -> str:
    """Serialize report as deterministic UTF-8 JSON."""
    return json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False)


def _format_text_summary(report: dict[str, Any]) -> str:
    status = report["completenessStatus"]
    lines = [
        f"{status}: catalog={report['catalogBuildCount']} "
        f"records={report['archiveRecordCount']} "
        f"unique_matched={report['uniqueMatchedBuildCount']} "
        f"missing={len(report['missingBuilds'])} "
        f"duplicate={len(report['duplicateBuilds'])} "
        f"unknown={len(report['unknownBuilds'])}"
    ]
    for err in report["errors"]:
        lines.append(f"  - {err}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate M5 historical save archive completeness and ADR-006 metadata."
    )
    parser.add_argument("--catalog", type=Path, required=True, help="Path to build catalog JSON.")
    parser.add_argument("--archive", type=Path, required=True, help="Path to archive manifest JSON.")
    parser.add_argument(
        "--archive-root",
        type=Path,
        default=None,
        help="Root directory for relative fixturePath files (defaults to --archive parent).",
    )
    parser.add_argument(
        "--require-files",
        action="store_true",
        help="Fail if any fixturePath file does not exist on disk.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print deterministic JSON report to stdout.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write deterministic JSON report.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        raw_catalog = load_json_file(args.catalog)
    except OSError as exc:
        print(f"ERROR: cannot read catalog {args.catalog}: {exc}", file=sys.stderr)
        return EXIT_USAGE_OR_IO
    except (UnicodeDecodeError, ValueError) as exc:
        report = {
            "completenessStatus": "FAIL",
            "catalogBuildCount": 0,
            "archiveRecordCount": 0,
            "uniqueMatchedBuildCount": 0,
            "missingBuilds": [],
            "duplicateBuilds": [],
            "unknownBuilds": [],
            "errors": [f"/catalog: invalid JSON: {exc}"],
            "migrationSummary": {
                "note": "Migration/load status is tracked separately and does not affect completenessStatus.",
                "byLoadStatus": {},
                "byMigrationStatus": {},
            },
        }
        return _emit_and_exit(report, args)

    try:
        raw_archive = load_json_file(args.archive)
    except OSError as exc:
        print(f"ERROR: cannot read archive {args.archive}: {exc}", file=sys.stderr)
        return EXIT_USAGE_OR_IO
    except (UnicodeDecodeError, ValueError) as exc:
        report = {
            "completenessStatus": "FAIL",
            "catalogBuildCount": 0,
            "archiveRecordCount": 0,
            "uniqueMatchedBuildCount": 0,
            "missingBuilds": [],
            "duplicateBuilds": [],
            "unknownBuilds": [],
            "errors": [f"/archive: invalid JSON: {exc}"],
            "migrationSummary": {
                "note": "Migration/load status is tracked separately and does not affect completenessStatus.",
                "byLoadStatus": {},
                "byMigrationStatus": {},
            },
        }
        return _emit_and_exit(report, args)

    archive_root = args.archive_root if args.archive_root is not None else args.archive.resolve().parent
    report = validate_archive(
        raw_catalog,
        raw_archive,
        archive_root=archive_root,
        require_files=args.require_files,
    )
    return _emit_and_exit(report, args)


def _emit_and_exit(report: dict[str, Any], args: argparse.Namespace) -> int:
    json_text = format_report_json(report)
    if args.output is not None:
        try:
            args.output.write_text(json_text + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"ERROR: cannot write output {args.output}: {exc}", file=sys.stderr)
            return EXIT_USAGE_OR_IO

    if args.json:
        print(json_text)
    else:
        print(_format_text_summary(report))

    return EXIT_PASS if report["completenessStatus"] == "PASS" else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
