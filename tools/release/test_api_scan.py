#!/usr/bin/env python3
"""Release artifact scanner for ADR-008 Game Test API removal.

Pure Python stdlib CLI and library that scans release binaries, directories, or
zip archives for leftover ADR-008 Game Test API entrypoints, test CLI flags,
and command transport signatures, while binding the report to the artifact's
SHA-256 and release candidate metadata. UTF-16BE signatures are not supported.
Nested archives and symbolic links in directory artifacts are inconclusive.

Exit codes:
    0 - PASS (clean artifact, valid metadata, all checks completed)
    1 - FAIL (one or more Test API signatures detected)
    2 - INCONCLUSIVE (missing/unreadable/empty artifact, invalid/missing metadata,
        corrupted archive, invalid rules, or operational error)
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import zipfile
from typing import Iterable, Sequence

SCANNER_VERSION = "1.0.0"
DEFAULT_RULES_VERSION = "adr-008-v1"
SCHEMA_VERSION = 1

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_INCONCLUSIVE = 2

REQUIRED_METADATA_FIELDS = ("commitSha", "buildId", "version", "platform")
CORE_CHECK_CATEGORIES = (
    "gameApiEntrypoints",
    "adr008CliArguments",
    "commandTransport",
)

ADR008_COMMANDS = (
    "seed",
    "load",
    "state",
    "step",
    "input",
    "bot",
    "setCondition",
    "validate",
    "save",
    "screenshot",
    "metrics",
    "quit",
)

ADR008_CLI_FLAGS = (
    "--role",
    "--connect",
    "--port",
    "--lobby-key",
    "--netprofile",
    "--bot",
    "--seed",
    "--report",
    "--transport",
    "--join-code",
    "--ugs-env",
    "--test-session",
    "--attempt-id",
)

CHUNK_SIZE = 4 * 1024 * 1024
CHUNK_OVERLAP = 4096
MAX_CONTEXT_CHARS = 80
ZIP_EXTENSIONS = {".zip", ".apk", ".jar"}


@dataclass(frozen=True)
class ScanRule:
    """Single compiled detection rule."""

    rule_id: str
    category: str
    description: str
    utf8_pattern: re.Pattern[bytes]
    utf16le_pattern: re.Pattern[bytes] | None
    utf16le_regex: bool = False


@dataclass(frozen=True)
class Finding:
    """Single signature match inside an artifact."""

    rule_id: str
    category: str
    value: str
    encoding: str
    location: str
    offset: int | None
    context: str

    def to_dict(self) -> dict:
        return {
            "ruleId": self.rule_id,
            "category": self.category,
            "value": self.value,
            "encoding": self.encoding,
            "location": self.location,
            "offset": self.offset,
            "context": self.context,
        }


def _compile_literal_rule(
    rule_id: str,
    category: str,
    literal: str,
    description: str,
    *,
    boundary_chars: str = r"A-Za-z0-9_-",
    case_sensitive: bool = True,
) -> ScanRule:
    """Compile a literal signature with boundary guards for UTF-8 and UTF-16LE."""
    escaped_utf8 = re.escape(literal.encode("utf-8"))
    flags = 0 if case_sensitive else re.IGNORECASE
    left_b = rf"(?<![{boundary_chars}])".encode("ascii")
    right_b = rf"(?![{boundary_chars}])".encode("ascii")
    utf8_pat = re.compile(left_b + escaped_utf8 + right_b, flags)

    # UTF-16LE: each ASCII char is <byte>\x00. Boundary check on 2-byte units
    # is approximated by checking preceding/following 2-byte ASCII letter/digit
    # units so words like "--bot-extra" do not match "--bot".
    utf16_bytes = literal.encode("utf-16-le")
    if all(b < 128 for b in literal.encode("utf-8")):
        char_class = f"[{boundary_chars}]".encode("ascii")
        u16_left = b"(?<!" + char_class + b"\x00)"
        u16_right = b"(?!" + char_class + b"\x00)"
        utf16_pat = re.compile(u16_left + re.escape(utf16_bytes) + u16_right, flags)
    else:
        utf16_pat = None

    return ScanRule(
        rule_id=rule_id,
        category=category,
        description=description,
        utf8_pattern=utf8_pat,
        utf16le_pattern=utf16_pat,
    )


def _compile_regex_rule(
    rule_id: str,
    category: str,
    pattern_text: str,
    description: str,
    *,
    case_sensitive: bool = True,
) -> ScanRule:
    """Compile a regex signature for UTF-8 bytes."""
    flags = 0 if case_sensitive else re.IGNORECASE
    utf8_pat = re.compile(pattern_text.encode("utf-8"), flags)
    return ScanRule(
        rule_id=rule_id,
        category=category,
        description=description,
        utf8_pattern=utf8_pat,
        utf16le_pattern=None,
        utf16le_regex=True,
    )


def build_default_rules() -> tuple[str, list[ScanRule]]:
    """Build the default ADR-008 Game Test API ruleset."""
    rules: list[ScanRule] = []

    for flag in ADR008_CLI_FLAGS:
        slug = flag.lstrip("-").replace("-", "_")
        rules.append(
            _compile_literal_rule(
                rule_id=f"cli.{slug}",
                category="adr008CliArguments",
                literal=flag,
                description=f"ADR-008 test CLI flag {flag}",
                boundary_chars=r"A-Za-z0-9_-",
                case_sensitive=True,
            )
        )

    unambiguous_symbols = (
        ("api.game_test_api", "GameTestApi", "Game Test API symbol", True),
        ("api.test_bot_handler", "TestBotArgumentHandler", "Test bot handler symbol", True),
        ("api.test_api_server", "TestApiServer", "Test API server symbol", True),
        ("api.test_api_controller", "TestApiController", "Test API controller symbol", True),
        ("api.enable_test_api", "ENABLE_TEST_API", "Test API preprocessor/define symbol", True),
        ("api.pig_test_api", "PIG_TEST_API", "Pig Game Test API symbol", True),
        ("api.dev_test_api", "DEV_TEST_API", "Dev Test API symbol", True),
        ("api.set_condition", "setCondition", "ADR-008 setCondition command symbol", True),
    )
    for rule_id, sym, desc, cs in unambiguous_symbols:
        rules.append(
            _compile_literal_rule(
                rule_id=rule_id,
                category="gameApiEntrypoints",
                literal=sym,
                description=desc,
                boundary_chars=r"A-Za-z0-9_",
                case_sensitive=cs,
            )
        )

    cmd_alt = "|".join(re.escape(c) for c in ADR008_COMMANDS)
    rules.append(
        _compile_regex_rule(
            rule_id="api.qualified_command",
            category="gameApiEntrypoints",
            pattern_text=rf"(?:GameTestApi|test_api|testapi|test-api)[./:](?:{cmd_alt})(?![A-Za-z0-9_])",
            description="Qualified Game Test API command entrypoint",
            case_sensitive=True,
        )
    )

    rules.append(
        _compile_regex_rule(
            rule_id="transport.json_command",
            category="commandTransport",
            pattern_text=rf'"{r"(?:cmd|command|action|method)"}"\s*:\s*"{rf"(?:{cmd_alt})"}"',
            description="ADR-008 JSON command transport payload",
            case_sensitive=True,
        )
    )

    transport_symbols = (
        ("transport.test_api_socket", "TestApiSocket", "Test API socket transport"),
        ("transport.test_api_stdin", "TestApiStdin", "Test API stdin transport"),
        ("transport.test_api_pipe", "TestApiPipe", "Test API pipe transport"),
        ("transport.snake_socket", "test_api_socket", "Test API socket identifier"),
        ("transport.snake_stdin", "test_api_stdin", "Test API stdin identifier"),
        ("transport.snake_pipe", "test_api_pipe", "Test API pipe identifier"),
    )
    for rule_id, sym, desc in transport_symbols:
        rules.append(
            _compile_literal_rule(
                rule_id=rule_id,
                category="commandTransport",
                literal=sym,
                description=desc,
                boundary_chars=r"A-Za-z0-9_",
                case_sensitive=True,
            )
        )

    return DEFAULT_RULES_VERSION, rules


def load_rules_file(path: Path) -> tuple[str, list[ScanRule]]:
    """Load custom rules from a JSON file.

    Expected JSON structure:
    {
      "rulesVersion": "custom-1",
      "includeDefaults": true,
      "rules": [
        {
          "id": "custom.foo",
          "category": "gameApiEntrypoints",
          "pattern": "myTestHook",
          "type": "literal" | "regex",
          "caseSensitive": true,
          "description": "..."
        }
      ]
    }
    """
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid rules file '{path}': {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"Rules file '{path}' must be a JSON object")

    include_defaults = data.get("includeDefaults", True)
    if not isinstance(include_defaults, bool):
        raise ValueError("'includeDefaults' must be a boolean")

    rules_version = str(data.get("rulesVersion") or DEFAULT_RULES_VERSION)
    rules: list[ScanRule] = []
    if include_defaults:
        _, default_rules = build_default_rules()
        rules.extend(default_rules)

    custom_list = data.get("rules", [])
    if not isinstance(custom_list, list):
        raise ValueError("'rules' must be a list")

    for idx, entry in enumerate(custom_list):
        if not isinstance(entry, dict):
            raise ValueError(f"Rule at index {idx} must be an object")
        rule_id = entry.get("id")
        category = entry.get("category")
        pattern = entry.get("pattern")
        if not isinstance(rule_id, str) or not rule_id.strip():
            raise ValueError(f"Rule at index {idx} missing non-empty 'id'")
        if not isinstance(category, str) or not category.strip():
            raise ValueError(f"Rule '{rule_id}' missing non-empty 'category'")
        if not isinstance(pattern, str) or not pattern:
            raise ValueError(f"Rule '{rule_id}' missing non-empty 'pattern'")

        match_type = entry.get("type", "literal")
        case_sensitive = bool(entry.get("caseSensitive", True))
        description = str(entry.get("description") or rule_id)
        if match_type == "literal":
            rules.append(
                _compile_literal_rule(
                    rule_id=rule_id,
                    category=category,
                    literal=pattern,
                    description=description,
                    case_sensitive=case_sensitive,
                )
            )
        elif match_type == "regex":
            try:
                rules.append(
                    _compile_regex_rule(
                        rule_id=rule_id,
                        category=category,
                        pattern_text=pattern,
                        description=description,
                        case_sensitive=case_sensitive,
                    )
                )
            except re.error as exc:
                raise ValueError(f"Invalid regex in rule '{rule_id}': {exc}") from exc
        else:
            raise ValueError(f"Unsupported rule type '{match_type}' in '{rule_id}'")

    if not rules:
        raise ValueError("Ruleset produced zero active rules")

    return rules_version, rules


def _format_context(data: bytes, start: int, end: int, encoding: str) -> str:
    """Extract a clean printable context snippet around a byte match."""
    ctx_start = max(0, start - 24)
    ctx_end = min(len(data), end + 24)
    snippet_bytes = data[ctx_start:ctx_end]
    if encoding == "utf-16le":
        # Align to 2-byte boundary relative to match start for readable decode.
        if (start - ctx_start) % 2 != 0:
            ctx_start = max(0, ctx_start - 1)
        snippet_bytes = data[ctx_start:ctx_end]
        text = snippet_bytes.decode("utf-16-le", errors="replace")
    else:
        text = snippet_bytes.decode("utf-8", errors="replace")

    cleaned = "".join(ch if 32 <= ord(ch) < 127 or ch in "\t" else "." for ch in text)
    if len(cleaned) > MAX_CONTEXT_CHARS:
        cleaned = cleaned[: MAX_CONTEXT_CHARS - 3] + "..."
    return cleaned


def _decode_match_value(raw: bytes, encoding: str) -> str:
    if encoding == "utf-16le":
        return raw.decode("utf-16-le", errors="replace")
    return raw.decode("utf-8", errors="replace")


def scan_bytes_stream(
    stream_factory,
    location: str,
    rules: Sequence[ScanRule],
) -> tuple[list[Finding], str, int]:
    """Stream-scan a binary stream, returning (findings, sha256_hex, size_bytes)."""
    hasher = hashlib.sha256()
    findings: list[Finding] = []
    seen_keys: set[tuple[str, str, int]] = set()
    total_size = 0
    tail = b""
    tail_offset = 0

    with stream_factory() as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
            total_size += len(chunk)
            window = tail + chunk
            window_base = tail_offset

            for rule in rules:
                for match in rule.utf8_pattern.finditer(window):
                    global_off = window_base + match.start()
                    key = (rule.rule_id, "utf-8", global_off)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    findings.append(
                        Finding(
                            rule_id=rule.rule_id,
                            category=rule.category,
                            value=_decode_match_value(match.group(0), "utf-8"),
                            encoding="utf-8",
                            location=location,
                            offset=global_off,
                            context=_format_context(window, match.start(), match.end(), "utf-8"),
                        )
                    )

                if rule.utf16le_regex:
                    # Match ASCII regexes on each possible UTF-16LE alignment,
                    # validating every high byte and preserving byte offsets.
                    for alignment in (0, 1):
                        low = window[alignment::2]
                        for match in rule.utf8_pattern.finditer(low):
                            start = alignment + 2 * match.start()
                            end = alignment + 2 * match.end()
                            raw = window[start:end]
                            if len(raw) != 2 * len(match.group()) or any(raw[1::2]):
                                continue
                            global_off = window_base + start
                            key = (rule.rule_id, "utf-16le", global_off)
                            if key in seen_keys:
                                continue
                            seen_keys.add(key)
                            findings.append(Finding(
                                rule_id=rule.rule_id, category=rule.category,
                                value=_decode_match_value(raw, "utf-16le"),
                                encoding="utf-16le", location=location,
                                offset=global_off,
                                context=_format_context(window, start, end, "utf-16le"),
                            ))

                if rule.utf16le_pattern is not None:
                    for match in rule.utf16le_pattern.finditer(window):
                        global_off = window_base + match.start()
                        key = (rule.rule_id, "utf-16le", global_off)
                        if key in seen_keys:
                            continue
                        seen_keys.add(key)
                        findings.append(
                            Finding(
                                rule_id=rule.rule_id,
                                category=rule.category,
                                value=_decode_match_value(match.group(0), "utf-16le"),
                                encoding="utf-16le",
                                location=location,
                                offset=global_off,
                                context=_format_context(window, match.start(), match.end(), "utf-16le"),
                            )
                        )

            if len(window) > CHUNK_OVERLAP:
                tail = window[-CHUNK_OVERLAP:]
                tail_offset = total_size - len(tail)
            else:
                tail = window
                tail_offset = 0

    return findings, hasher.hexdigest(), total_size


def _is_suspicious_filename(rel_path: str) -> bool:
    name = Path(rel_path).name.lower()
    if "gametestapi" in name:
        return True
    return bool(re.search(r"(?:^|[._-])test[_-]?api(?:[._-]|$)", name))


def _scan_single_file(path: Path, rules: Sequence[ScanRule]) -> tuple[list[Finding], str, int, str]:
    """Scan a single file (regular or zip archive)."""
    if path.suffix.lower() in ZIP_EXTENSIONS:
        # Compute archive SHA-256 and size first.
        hasher = hashlib.sha256()
        total_size = 0
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
                total_size += len(chunk)

        if total_size == 0:
            raise ValueError(f"Artifact archive '{path}' is empty (0 bytes)")

        findings: list[Finding] = []
        try:
            with zipfile.ZipFile(path, "r") as zf:
                entries = sorted(
                    (info for info in zf.infolist() if not info.is_dir()),
                    key=lambda info: info.filename,
                )
                if not entries:
                    raise ValueError(f"Artifact archive '{path}' contains no files")
                for info in entries:
                    if Path(info.filename).suffix.lower() in ZIP_EXTENSIONS:
                        raise ValueError(f"Nested archive is not supported: {info.filename}")
                    if _is_suspicious_filename(info.filename):
                        findings.append(
                            Finding(
                                rule_id="file.test_api_artifact",
                                category="gameApiEntrypoints",
                                value=Path(info.filename).name,
                                encoding="filename",
                                location=info.filename,
                                offset=None,
                                context=f"archive entry: {info.filename}",
                            )
                        )
                    entry_findings, _, _ = scan_bytes_stream(
                        lambda entry=info: zf.open(entry, "r"),
                        location=info.filename,
                        rules=rules,
                    )
                    findings.extend(entry_findings)
        except zipfile.BadZipFile as exc:
            raise ValueError(f"Corrupted archive '{path}': {exc}") from exc

        return findings, hasher.hexdigest(), total_size, "archive"

    findings, sha256_hex, total_size = scan_bytes_stream(
        lambda: path.open("rb"),
        location=path.name,
        rules=rules,
    )
    if total_size == 0:
        raise ValueError(f"Artifact file '{path}' is empty (0 bytes)")
    return findings, sha256_hex, total_size, "file"


def _scan_directory(root: Path, rules: Sequence[ScanRule]) -> tuple[list[Finding], str, int, str]:
    """Recursively scan a directory artifact in deterministic order."""
    paths = list(root.rglob("*"))
    for path in paths:
        if path.is_symlink():
            raise ValueError(f"Symbolic link is not supported: {path}")
        if path.is_file() and path.suffix.lower() in ZIP_EXTENSIONS:
            raise ValueError(f"Nested archive is not supported: {path}")
    files = sorted(
        (p for p in paths if p.is_file()),
        key=lambda p: p.relative_to(root).as_posix(),
    )
    if not files:
        raise ValueError(f"Artifact directory '{root}' contains no files")

    manifest_hasher = hashlib.sha256()
    all_findings: list[Finding] = []
    total_size = 0

    for file_path in files:
        rel = file_path.relative_to(root).as_posix()
        if _is_suspicious_filename(rel):
            all_findings.append(
                Finding(
                    rule_id="file.test_api_artifact",
                    category="gameApiEntrypoints",
                    value=file_path.name,
                    encoding="filename",
                    location=rel,
                    offset=None,
                    context=f"file path: {rel}",
                )
            )
        file_findings, file_sha, file_size = scan_bytes_stream(
            lambda p=file_path: p.open("rb"),
            location=rel,
            rules=rules,
        )
        all_findings.extend(file_findings)
        total_size += file_size
        manifest_hasher.update(f"{rel}:{file_sha}:{file_size}\n".encode("utf-8"))

    if total_size == 0:
        raise ValueError(f"Artifact directory '{root}' has 0 total bytes")

    return all_findings, manifest_hasher.hexdigest(), total_size, "directory"


def validate_release_metadata(metadata: dict) -> list[str]:
    """Return list of missing/invalid required release metadata fields."""
    missing: list[str] = []
    for field in REQUIRED_METADATA_FIELDS:
        val = metadata.get(field)
        if not isinstance(val, str) or not val.strip():
            missing.append(field)
    return missing


def load_metadata(
    metadata_path: Path | None,
    *,
    commit_sha: str | None = None,
    build_id: str | None = None,
    version: str | None = None,
    platform: str | None = None,
) -> dict[str, str]:
    """Load metadata from optional JSON file and apply explicit CLI overrides."""
    data: dict[str, str] = {}
    if metadata_path is not None:
        try:
            raw = metadata_path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid metadata file '{metadata_path}': {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"Metadata file '{metadata_path}' must be a JSON object")
        for key in REQUIRED_METADATA_FIELDS:
            if key in parsed and parsed[key] is not None:
                data[key] = str(parsed[key])

    overrides = {
        "commitSha": commit_sha,
        "buildId": build_id,
        "version": version,
        "platform": platform,
    }
    for key, val in overrides.items():
        if val is not None:
            data[key] = val

    return data


def _build_checks_summary(
    findings: Iterable[Finding],
    completed: bool,
    rules: Sequence[ScanRule],
) -> dict[str, str]:
    categories = list(CORE_CHECK_CATEGORIES)
    for rule in rules:
        if rule.category not in categories:
            categories.append(rule.category)

    if not completed:
        return {cat: "not_run" for cat in categories}

    detected_cats = {f.category for f in findings}
    return {cat: ("detected" if cat in detected_cats else "absent") for cat in categories}


def run_scan(
    artifact_path: Path,
    metadata: dict[str, str],
    *,
    rules_path: Path | None = None,
    command_argv: Sequence[str] | None = None,
    scanned_at_utc: str | None = None,
) -> tuple[int, dict]:
    """Execute the full scan and return (exit_code, report_dict)."""
    timestamp = scanned_at_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    errors: list[str] = []
    findings: list[Finding] = []
    artifact_sha256: str | None = None
    artifact_size: int | None = None
    artifact_type = "unknown"
    rules_version = DEFAULT_RULES_VERSION
    rules: list[ScanRule] = []
    checks_completed = False

    try:
        if rules_path is not None:
            rules_version, rules = load_rules_file(rules_path)
        else:
            rules_version, rules = build_default_rules()
    except ValueError as exc:
        errors.append(str(exc))

    missing_meta = validate_release_metadata(metadata)
    if missing_meta:
        errors.append(
            "Missing required release metadata fields: " + ", ".join(missing_meta)
        )

    if not errors:
        try:
            if not artifact_path.exists():
                raise ValueError(f"Artifact does not exist: '{artifact_path}'")
            if artifact_path.is_dir():
                findings, artifact_sha256, artifact_size, artifact_type = _scan_directory(
                    artifact_path, rules
                )
            elif artifact_path.is_file():
                findings, artifact_sha256, artifact_size, artifact_type = _scan_single_file(
                    artifact_path, rules
                )
            else:
                raise ValueError(f"Unsupported artifact path type: '{artifact_path}'")
            checks_completed = True
        except (OSError, ValueError) as exc:
            errors.append(str(exc))

    findings_sorted = sorted(
        findings,
        key=lambda f: (
            f.category,
            f.location,
            -1 if f.offset is None else f.offset,
            f.rule_id,
            f.value,
        ),
    )

    if errors or not checks_completed:
        verdict = "INCONCLUSIVE"
        exit_code = EXIT_INCONCLUSIVE
    elif findings_sorted:
        verdict = "FAIL"
        exit_code = EXIT_FAIL
    else:
        verdict = "PASS"
        exit_code = EXIT_PASS

    report = {
        "schemaVersion": SCHEMA_VERSION,
        "verdict": verdict,
        "exitCode": exit_code,
        "artifact": str(artifact_path.name) if artifact_path.name else str(artifact_path),
        "artifactPath": str(artifact_path),
        "artifactType": artifact_type,
        "artifactSizeBytes": artifact_size,
        "artifactSha256": artifact_sha256,
        "releaseCandidate": {
            "commitSha": metadata.get("commitSha", ""),
            "buildId": metadata.get("buildId", ""),
            "version": metadata.get("version", ""),
            "platform": metadata.get("platform", ""),
        },
        "scannerVersion": SCANNER_VERSION,
        "rulesVersion": rules_version,
        "scannedAtUtc": timestamp,
        "command": list(command_argv) if command_argv is not None else list(sys.argv),
        "checks": _build_checks_summary(findings_sorted, checks_completed, rules),
        "findings": [f.to_dict() for f in findings_sorted],
        "errors": errors,
    }
    return exit_code, report


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="release-test-api-scan",
        description="Scan release artifacts for leftover ADR-008 Game Test API.",
    )
    parser.add_argument(
        "--artifact",
        required=True,
        help="Path to release binary, directory, or zip archive.",
    )
    parser.add_argument(
        "--report",
        help="Optional output path for deterministic JSON report.",
    )
    parser.add_argument(
        "--metadata",
        help="Optional JSON file with releaseCandidate metadata.",
    )
    parser.add_argument("--commit-sha", help="Release candidate commit SHA.")
    parser.add_argument("--build-id", help="Release candidate build ID.")
    parser.add_argument("--version", help="Release candidate product version.")
    parser.add_argument("--platform", help="Target platform and architecture.")
    parser.add_argument("--rules", help="Optional custom rules JSON file.")
    parser.add_argument(
        "--timestamp-utc",
        help="Optional fixed UTC timestamp (ISO-8601) for deterministic reports.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _parse_args(argv)
    except SystemExit as exc:
        # Ensure argparse usage errors return EXIT_INCONCLUSIVE (2).
        code = exc.code if isinstance(exc.code, int) else EXIT_INCONCLUSIVE
        return EXIT_INCONCLUSIVE if code != 0 else EXIT_PASS

    artifact_path = Path(args.artifact)
    rules_path = Path(args.rules) if args.rules else None
    metadata_path = Path(args.metadata) if args.metadata else None

    metadata_error: str | None = None
    metadata: dict[str, str] = {}
    try:
        metadata = load_metadata(
            metadata_path,
            commit_sha=args.commit_sha,
            build_id=args.build_id,
            version=args.version,
            platform=args.platform,
        )
    except ValueError as exc:
        metadata_error = str(exc)

    if metadata_error is not None:
        # Still produce a structured INCONCLUSIVE report.
        exit_code, report = run_scan(
            artifact_path,
            {
                "commitSha": args.commit_sha or "",
                "buildId": args.build_id or "",
                "version": args.version or "",
                "platform": args.platform or "",
            },
            rules_path=rules_path,
            command_argv=["release-test-api-scan", *(argv if argv is not None else sys.argv[1:])],
            scanned_at_utc=args.timestamp_utc,
        )
        if metadata_error not in report["errors"]:
            report["errors"].insert(0, metadata_error)
        report["verdict"] = "INCONCLUSIVE"
        report["exitCode"] = EXIT_INCONCLUSIVE
        exit_code = EXIT_INCONCLUSIVE
    else:
        exit_code, report = run_scan(
            artifact_path,
            metadata,
            rules_path=rules_path,
            command_argv=["release-test-api-scan", *(argv if argv is not None else sys.argv[1:])],
            scanned_at_utc=args.timestamp_utc,
        )

    if args.report:
        report_path = Path(args.report)
        try:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            serialized = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
            report_path.write_text(serialized, encoding="utf-8")
        except OSError as exc:
            report["errors"].append(f"Failed to write report '{report_path}': {exc}")
            report["verdict"] = "INCONCLUSIVE"
            report["exitCode"] = EXIT_INCONCLUSIVE
            exit_code = EXIT_INCONCLUSIVE

    print(f"Scanning: {args.artifact}")
    print(f"Artifact type: {report['artifactType']}")
    if report["artifactSha256"]:
        print(f"SHA-256: {report['artifactSha256']}")
    for finding in report["findings"]:
        off_str = "filename" if finding["offset"] is None else f"offset={finding['offset']}"
        print(
            f"Match: category={finding['category']}, value={finding['value']!r}, "
            f"location={finding['location']} ({off_str})"
        )
        print(f"Context: {finding['context']}")
    for err in report["errors"]:
        print(f"Error: {err}", file=sys.stderr)
    print(f"Verdict: {report['verdict']}")
    print(f"Exit code: {exit_code}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
