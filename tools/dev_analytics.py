#!/usr/bin/env python3
"""Development analytics CLI (ADR-018): build manifest validation and cost aggregation.

Implements the stdlib-only skeleton from ADR-018 and
architecture/development-analytics-contract.md:
- Build manifest validation (required fields, both repo 40-hex SHAs, UTC timestamp,
  and recursive PII / secrets / local paths blocking without echoing sensitive values).
- Link classification (confirmed, inferred, missing) without promoting inferred to confirmed.
- Cost aggregation without double counting by unique (repository_id, task_id, run_id),
  splitting into direct single-mechanic, shared_multi_mechanic_cost, and
  unattributed_mechanic_cost with an exact Decimal invariant check.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # Keep tools/ free of __pycache__ (tests/test_no_bytecode.py).

import argparse
import ipaddress
import json
import math
import re
import unicodedata
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import unquote

REQUIRED_MANIFEST_FIELDS = (
    "schema_version",
    "build_id",
    "project_id",
    "game_version",
    "repo_commits",
    "created_at",
    "source",
)
REQUIRED_REPOS = (
    "cl4uneck/pig-game-development",
    "cl4uneck/pig-game-base",
)
LINK_CLASSES = ("confirmed", "inferred", "missing")
CONFIDENCE_LEVELS = ("exact", "estimated", "unavailable", "not_applicable")
GAME_TELEMETRY_SYSTEMS = frozenset({"game_telemetry", "game_analytics"})

RE_HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")
RE_BUILD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
RE_REPO_KEY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

MAX_SCAN_DEPTH = 32
STEAM64_MIN = 76561197960265728
STEAM64_MAX = 76561202255233023

SHA_EXEMPT_KEYS = frozenset({
    "game_version",
    "commit_sha",
    "cl4uneck/pig-game-development",
    "cl4uneck/pig-game-base",
})

SECRET_KEYS = frozenset({
    "token",
    "accesstoken",
    "authtoken",
    "apikey",
    "secret",
    "secretkey",
    "privatekey",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "cookies",
    "sessiontoken",
    "credential",
    "credentials",
    "signature",
    "signedurl",
    "lobbykey",
    "joincode",
    "invitecode",
    "logincode",
    "authcode",
})

PII_KEYS = frozenset({
    "displayname",
    "steampersona",
    "personaname",
    "persona",
    "playername",
    "nickname",
    "nick",
    "username",
    "hostname",
    "computername",
    "devicename",
    "machinename",
    "discordhandle",
    "discordid",
    "authplayerid",
    "unityplayerid",
    "osuser",
    "osusername",
    "accountname",
    "steamid",
    "email",
    "phone",
    "phonenumber",
    "ip",
    "ipaddress",
    "ipv4",
    "ipv6",
    "endpoint",
    "userpath",
    "homedir",
})

RE_UNIX_LOCAL_PATH = re.compile(
    r"(?i)(?:/Users/|/home/|/root/|/private/var/|/var/folders/|/tmp/|/Volumes/|~/)"
)
RE_WIN_LOCAL_PATH = re.compile(r"(?i)(?:^|[\s\"'=:(,])[A-Za-z]:[\\/]")
RE_UNC_PATH = re.compile(r"\\\\[A-Za-z0-9_.-]+\\[A-Za-z0-9_.$ -]+")
RE_URL = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.\-]*://\S+|www\.[a-z0-9\-]+\.\S+)")
RE_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
RE_PHONE = re.compile(
    r"(?<![\w.+])(?:\+\d[\d\s().\-]{6,}\d|\(\d{2,4}\)[\s.\-]?\d{3}[\s.\-]?\d{2,4}(?:[\s.\-]?\d{2,4})?)(?![\w])"
)
RE_STEAM = re.compile(r"\bSTEAM_[0-5]:[01]:\d+\b|\[[A-Za-z]:\d+:\d+(?::\d+)?\]")
RE_STEAM64 = re.compile(r"(?<!\d)\d{17}(?!\d)")
RE_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d])")
RE_V6CAND = re.compile(r"(?<![0-9A-Fa-f:.])[0-9A-Fa-f:.]{2,}(?![0-9A-Fa-f:])")
RE_V4PORT = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}:\d{1,5}(?!\d)")
RE_V6PORT = re.compile(r"\[[0-9A-Fa-f:.]+\]:\d{1,5}")
RE_SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
    r"|\beyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}(?:\.[A-Za-z0-9_\-]*)?"
    r"|(?i:\b(?:bearer|basic)\s+[A-Za-z0-9._~+/\-]{8,}=*)"
    r"|\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abposr]-[A-Za-z0-9\-]{10,}|AKIA[0-9A-Z]{16})\b"
    r"|\bsk-(?:ant-)?(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,}"
    r"|(?i:\b(?:\w*[_-])?(?:access[_-]?token|auth[_-]?token|api[_-]?key|secret(?:[_-]?(?:access[_-]?)?key)?|password|passwd|authorization|cookie|signature)\b\s*[:=]\s*\S+)"
)
RE_LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-+/=]{32,}")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def _reject_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant not allowed: {token}")


def loads_strict_json(text: str) -> Any:
    """Parse JSON rejecting duplicate keys and NaN/Infinity constants."""
    return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)


def load_records_file(path: Path) -> list[dict[str, Any]]:
    """Load records from a .json (array or {'records'|'runs': [...]}) or .jsonl file."""
    raw = path.read_text(encoding="utf-8")
    stripped = raw.strip()
    if not stripped:
        return []
    if path.suffix.lower() == ".jsonl":
        records: list[dict[str, Any]] = []
        for idx, line in enumerate(raw.splitlines(), 1):
            if not line.strip():
                continue
            item = loads_strict_json(line)
            if not isinstance(item, dict):
                raise ValueError(f"{path.name}:{idx}: expected JSON object")
            records.append(item)
        return records

    payload = loads_strict_json(stripped)
    if isinstance(payload, list):
        for idx, item in enumerate(payload):
            if not isinstance(item, dict):
                raise ValueError(f"{path.name}[{idx}]: expected JSON object")
        return payload
    if isinstance(payload, dict):
        for key in ("records", "runs", "manifests"):
            if key in payload:
                items = payload[key]
                if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
                    raise ValueError(f"{path.name}: '{key}' must be a list of objects")
                return items
        return [payload]
    raise ValueError(f"{path.name}: expected JSON object or array")


def parse_utc_timestamp(value: Any) -> datetime:
    """Parse an ISO-8601 UTC timestamp (must carry explicit UTC offset)."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be a non-empty string")
    raw = value.strip()
    if "T" not in raw and "t" not in raw and " " not in raw:
        raise ValueError("timestamp must include date and time")
    normalized = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("timestamp must be in UTC")
    return parsed


def _normalize_key(key: str) -> str:
    return re.sub(r"[\s_\-]", "", key).casefold()


def _text_variants(text: str) -> set[str]:
    variants = {text}
    current = text
    for _ in range(4):
        decoded = unquote(current)
        variants.add(decoded)
        variants.add(unicodedata.normalize("NFKC", decoded))
        if decoded == current:
            break
        current = decoded
    variants.add(unicodedata.normalize("NFKC", text))
    return variants


def _valid_ipv4(text: str) -> bool:
    try:
        ipaddress.IPv4Address(text)
        return True
    except ValueError:
        return False


def _has_ipv6(text: str) -> bool:
    for match in RE_V6CAND.finditer(text):
        cand = match.group(0).strip(".")
        if cand.count(":") < 2 or len(cand) > 200:
            continue
        starts = {0} | {i + 1 for i, ch in enumerate(cand) if ch == ":"}
        starts |= {i for i in range(len(cand) - 1) if cand[i:i + 2] == "::"}
        for idx in sorted(starts):
            tail = cand[idx:]
            for candidate in (tail, tail.rstrip(":.")):
                try:
                    ipaddress.IPv6Address(candidate)
                    return True
                except ValueError:
                    pass
    return False


def _has_steam64(text: str) -> bool:
    for match in RE_STEAM64.finditer(text):
        if STEAM64_MIN <= int(match.group(0)) <= STEAM64_MAX:
            return True
    return False


def _classify_string(text: str, key: str | None = None) -> set[str]:
    classes: set[str] = set()
    for variant in _text_variants(text):
        if RE_UNIX_LOCAL_PATH.search(variant) or RE_WIN_LOCAL_PATH.search(variant) or RE_UNC_PATH.search(variant):
            classes.add("local_path")
        if RE_URL.search(variant):
            classes.add("url")
        if RE_EMAIL.search(variant):
            classes.add("email")
        if RE_PHONE.search(variant):
            classes.add("phone")
        if RE_STEAM.search(variant) or _has_steam64(variant):
            classes.add("steam_id")
        if any(_valid_ipv4(m.group(0)) for m in RE_IPV4.finditer(variant)):
            classes.add("ipv4")
        if _has_ipv6(variant):
            classes.add("ipv6")
        if RE_V4PORT.search(variant) or RE_V6PORT.search(variant):
            classes.add("ip_port")
        if RE_SECRET.search(variant):
            classes.add("secret")
        elif key in SHA_EXEMPT_KEYS and RE_HEX40.match(variant):
            pass
        else:
            for m in RE_LONG_TOKEN.finditer(variant):
                token = m.group(0)
                if any(ch.isdigit() for ch in token) and any(ch.isalpha() for ch in token):
                    classes.add("secret")
                    break
    return classes


def _is_non_empty_value(value: Any) -> bool:
    return value not in (None, "", False, [], {})


def scan_for_sensitive_data(node: Any) -> list[str]:
    """Scan an object recursively for PII, secrets, and local paths.

    Returns sanitized error descriptions containing only violation classes and field paths,
    never raw values.
    """
    findings: set[tuple[str, str]] = set()

    def walk(cur: Any, path: str, key_name: str | None, depth: int) -> None:
        if depth > MAX_SCAN_DEPTH:
            findings.add(("max_depth_exceeded", path))
            return
        if isinstance(cur, dict):
            for raw_k, val in cur.items():
                k = str(raw_k)
                child_path = f"{path}.{k}" if path else k
                for cls in sorted(_classify_string(k, None)):
                    findings.add((cls, f"{child_path} (key)"))
                norm_k = _normalize_key(k)
                if norm_k in SECRET_KEYS and _is_non_empty_value(val):
                    findings.add(("secret_key", child_path))
                if norm_k in PII_KEYS and _is_non_empty_value(val):
                    findings.add(("pii_key", child_path))
                walk(val, child_path, k, depth + 1)
        elif isinstance(cur, list):
            for idx, item in enumerate(cur):
                walk(item, f"{path}[{idx}]", key_name, depth + 1)
        elif isinstance(cur, str):
            for cls in sorted(_classify_string(cur, key_name)):
                findings.add((cls, path or "<root>"))
            stripped = cur.strip()
            if depth < MAX_SCAN_DEPTH and stripped[:1] in ("{", "[") and stripped[-1:] in ("}", "]"):
                try:
                    nested = loads_strict_json(stripped)
                except ValueError:
                    return
                walk(nested, f"{path}<json>", key_name, depth + 1)
        elif isinstance(cur, (int, float)) and not isinstance(cur, bool):
            integral = isinstance(cur, int) or (math.isfinite(cur) and cur.is_integer())
            if (integral and STEAM64_MIN <= cur <= STEAM64_MAX) or _has_steam64(str(cur)):
                findings.add(("steam_id", path or "<root>"))

    walk(node, "", None, 0)
    return [f"forbidden {cls} at {loc}" for cls, loc in sorted(findings)]


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_manifest(data: Any) -> dict[str, Any]:
    """Validate a build manifest dict against ADR-018 and development-analytics-contract.md."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return {"valid": False, "build_id": None, "errors": ["manifest must be a JSON object"]}

    for field in REQUIRED_MANIFEST_FIELDS:
        if field not in data or data[field] is None:
            errors.append(f"missing required field: {field}")

    schema_ver = data.get("schema_version")
    if "schema_version" in data and (
        isinstance(schema_ver, bool) or not isinstance(schema_ver, int) or schema_ver < 1
    ):
        errors.append("schema_version must be an integer >= 1")

    build_id = data.get("build_id")
    if "build_id" in data:
        if not isinstance(build_id, str) or not RE_BUILD_ID.match(build_id):
            errors.append("build_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

    for str_field in ("project_id", "game_version", "source"):
        if str_field in data and not _is_non_empty_str(data[str_field]):
            errors.append(f"{str_field} must be a non-empty string")

    if "release_id" in data and data["release_id"] is not None:
        if not _is_non_empty_str(data["release_id"]):
            errors.append("release_id must be null or a non-empty string")

    if "created_at" in data and data["created_at"] is not None:
        try:
            parse_utc_timestamp(data["created_at"])
        except ValueError as exc:
            errors.append(f"created_at invalid: {exc}")

    if "repo_commits" in data and data["repo_commits"] is not None:
        commits = data["repo_commits"]
        if not isinstance(commits, dict):
            errors.append("repo_commits must be an object mapping repository to 40-hex SHA")
        else:
            for repo_name in REQUIRED_REPOS:
                if repo_name not in commits:
                    errors.append(f"repo_commits missing required repository: {repo_name}")
            for repo_name, sha in commits.items():
                if not isinstance(repo_name, str) or not RE_REPO_KEY.match(repo_name):
                    errors.append(f"repo_commits has invalid repository key: {repo_name!r}")
                if not isinstance(sha, str) or not RE_HEX40.match(sha):
                    errors.append(f"repo_commits[{repo_name!r}] must be a 40-hex SHA")

    for opt_str in ("content_version", "milestone_id"):
        if opt_str in data and data[opt_str] is not None and not _is_non_empty_str(data[opt_str]):
            errors.append(f"{opt_str} must be a non-empty string or null")

    if "notes" in data and data["notes"] is not None and not isinstance(data["notes"], str):
        errors.append("notes must be a string or null")

    if "linked_prs" in data and data["linked_prs"] is not None:
        prs = data["linked_prs"]
        if not isinstance(prs, list) or not all(
            (isinstance(item, int) and not isinstance(item, bool)) or _is_non_empty_str(item)
            for item in prs
        ):
            errors.append("linked_prs must be a list of PR numbers or identifiers")

    for list_field in ("linked_tasks", "mechanic_ids"):
        if list_field in data and data[list_field] is not None:
            items = data[list_field]
            if not isinstance(items, list) or not all(_is_non_empty_str(item) for item in items):
                errors.append(f"{list_field} must be a list of non-empty strings")

    if "build_window" in data and data["build_window"] is not None:
        win = data["build_window"]
        if not isinstance(win, dict) or "start" not in win or "end" not in win:
            errors.append("build_window must be an object with 'start' and 'end'")
        else:
            try:
                start_dt = parse_utc_timestamp(win["start"])
                end_dt = parse_utc_timestamp(win["end"])
                if start_dt > end_dt:
                    errors.append("build_window.start must be <= build_window.end")
            except ValueError as exc:
                errors.append(f"build_window invalid: {exc}")

    if ("window_start" in data) != ("window_end" in data):
        errors.append("window_start and window_end must be provided together")
    elif "window_start" in data and (data["window_start"] is not None or data["window_end"] is not None):
        try:
            ws = parse_utc_timestamp(data["window_start"])
            we = parse_utc_timestamp(data["window_end"])
            if ws > we:
                errors.append("window_start must be <= window_end")
        except ValueError as exc:
            errors.append(f"window_start/window_end invalid: {exc}")

    errors.extend(scan_for_sensitive_data(data))

    return {
        "valid": len(errors) == 0,
        "build_id": build_id if isinstance(build_id, str) else None,
        "errors": errors,
    }


def validate_manifest_file(path: Path) -> dict[str, Any]:
    """Read and strictly validate a build manifest JSON file."""
    try:
        raw = path.read_text(encoding="utf-8")
        data = loads_strict_json(raw)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return {"valid": False, "build_id": None, "errors": [f"cannot parse manifest: {exc}"]}
    return validate_manifest(data)


def _extract_build_window(
    manifest: dict[str, Any],
    window_hours: float | None,
) -> tuple[datetime, datetime] | None:
    if isinstance(manifest.get("build_window"), dict):
        win = manifest["build_window"]
        return parse_utc_timestamp(win["start"]), parse_utc_timestamp(win["end"])
    if manifest.get("window_start") is not None and manifest.get("window_end") is not None:
        return parse_utc_timestamp(manifest["window_start"]), parse_utc_timestamp(manifest["window_end"])
    if window_hours is not None:
        if isinstance(window_hours, bool) or not math.isfinite(window_hours) or window_hours < 0:
            raise ValueError("window_hours must be a non-negative finite number")
        center = parse_utc_timestamp(manifest["created_at"])
        delta = timedelta(hours=window_hours)
        return center - delta, center + delta
    return None


def _run_timestamp(run: dict[str, Any]) -> datetime | None:
    for key in ("created_at", "tUtc", "timestamp"):
        val = run.get(key)
        if val is not None and str(val).strip():
            return parse_utc_timestamp(val)
    return None


def classify_link(
    run: dict[str, Any],
    manifest: dict[str, Any],
    window_hours: float | None = None,
) -> dict[str, Any]:
    """Classify a run's link to a single build manifest (confirmed, inferred, missing).

    Rules (development-analytics-contract.md §4):
    - confirmed: build_id matches manifest (without conflicting SHA) OR game_version equals
      a 40-hex SHA in manifest.repo_commits. Confidence = 'exact'.
    - inferred: no build_id and no game_version, milestone_id matches, and timestamp falls
      inside the build window. Confidence = 'estimated'. Never upgraded to 'confirmed'.
    - missing: no identifier match and no valid window/milestone match. Confidence = 'unavailable'.
    """
    manifest_check = validate_manifest(manifest)
    if not manifest_check["valid"]:
        raise ValueError("invalid manifest: " + "; ".join(manifest_check["errors"]))

    manifest_build_id = manifest["build_id"]
    manifest_shas = {sha.lower() for sha in manifest["repo_commits"].values()}
    run_id = run.get("run_id") or run.get("id")

    raw_build_id = run.get("build_id")
    run_build_id = raw_build_id.strip() if isinstance(raw_build_id, str) and raw_build_id.strip() else None

    raw_gv = run.get("game_version")
    run_gv = raw_gv.strip() if isinstance(raw_gv, str) and raw_gv.strip() else None

    if run_build_id is not None:
        if run_build_id != manifest_build_id:
            return {
                "run_id": run_id,
                "link_class": "missing",
                "confidence": "unavailable",
                "build_id": None,
                "reason": "build_id_mismatch",
            }
        if run_gv is not None and RE_HEX40.match(run_gv) and run_gv.lower() not in manifest_shas:
            return {
                "run_id": run_id,
                "link_class": "missing",
                "confidence": "unavailable",
                "build_id": None,
                "reason": "conflicting_game_version_sha",
            }
        return {
            "run_id": run_id,
            "link_class": "confirmed",
            "confidence": "exact",
            "build_id": manifest_build_id,
            "reason": "build_id",
        }

    if run_gv is not None:
        if RE_HEX40.match(run_gv) and run_gv.lower() in manifest_shas:
            return {
                "run_id": run_id,
                "link_class": "confirmed",
                "confidence": "exact",
                "build_id": manifest_build_id,
                "reason": "game_version_sha",
            }
        return {
            "run_id": run_id,
            "link_class": "missing",
            "confidence": "unavailable",
            "build_id": None,
            "reason": "game_version_not_manifest_sha",
        }

    window = _extract_build_window(manifest, window_hours)
    if window is None:
        return {
            "run_id": run_id,
            "link_class": "missing",
            "confidence": "unavailable",
            "build_id": None,
            "reason": "no_identifier_and_no_window",
        }

    manifest_ms = manifest.get("milestone_id")
    raw_ms = run.get("milestone_id")
    run_ms = raw_ms.strip() if isinstance(raw_ms, str) and raw_ms.strip() else None
    if not manifest_ms or not run_ms or run_ms != manifest_ms:
        return {
            "run_id": run_id,
            "link_class": "missing",
            "confidence": "unavailable",
            "build_id": None,
            "reason": "milestone_mismatch_or_missing",
        }

    try:
        run_dt = _run_timestamp(run)
    except ValueError:
        run_dt = None
    if run_dt is None:
        return {
            "run_id": run_id,
            "link_class": "missing",
            "confidence": "unavailable",
            "build_id": None,
            "reason": "missing_or_invalid_timestamp",
        }

    win_start, win_end = window
    if win_start <= run_dt <= win_end:
        return {
            "run_id": run_id,
            "link_class": "inferred",
            "confidence": "estimated",
            "build_id": manifest_build_id,
            "reason": "time_window_and_milestone",
        }

    return {
        "run_id": run_id,
        "link_class": "missing",
        "confidence": "unavailable",
        "build_id": None,
        "reason": "outside_build_window",
    }


def classify_link_against_manifests(
    run: dict[str, Any],
    manifests: list[dict[str, Any]],
    window_hours: float | None = None,
) -> dict[str, Any]:
    """Classify a run against a collection of manifests without upgrading inferred to confirmed."""
    if not manifests:
        return {
            "run_id": run.get("run_id") or run.get("id"),
            "link_class": "missing",
            "confidence": "unavailable",
            "build_id": None,
            "reason": "no_manifests",
        }

    confirmed: list[dict[str, Any]] = []
    inferred: list[tuple[float, str, dict[str, Any]]] = []

    run_dt: datetime | None = None
    try:
        run_dt = _run_timestamp(run)
    except ValueError:
        run_dt = None

    for manifest in manifests:
        res = classify_link(run, manifest, window_hours=window_hours)
        if res["link_class"] == "confirmed":
            confirmed.append(res)
        elif res["link_class"] == "inferred":
            center = parse_utc_timestamp(manifest["created_at"])
            distance = abs((run_dt - center).total_seconds()) if run_dt is not None else float("inf")
            inferred.append((distance, manifest["build_id"], res))

    if confirmed:
        confirmed.sort(key=lambda item: (0 if item["reason"] == "build_id" else 1, item["build_id"] or ""))
        best = dict(confirmed[0])
        if len(confirmed) > 1:
            best["matched_build_ids"] = [item["build_id"] for item in confirmed]
        return best

    if inferred:
        inferred.sort(key=lambda item: (item[0], item[1]))
        best = dict(inferred[0][2])
        if len(inferred) > 1:
            best["candidate_build_ids"] = [item[1] for item in inferred]
        return best

    return {
        "run_id": run.get("run_id") or run.get("id"),
        "link_class": "missing",
        "confidence": "unavailable",
        "build_id": None,
        "reason": "no_matching_manifest",
    }


def _parse_cost(record: dict[str, Any]) -> Decimal | None:
    if "cost" in record:
        raw = record["cost"]
    elif "cost_usd" in record:
        raw = record["cost_usd"]
    else:
        return None

    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("cost must not be a boolean")
    if isinstance(raw, float) and not math.isfinite(raw):
        raise ValueError("cost must be finite")
    if not isinstance(raw, (int, float, str)):
        raise ValueError(f"unsupported cost type: {type(raw).__name__}")
    try:
        value = Decimal(str(raw).strip())
    except InvalidOperation as exc:
        raise ValueError(f"invalid decimal cost: {raw!r}") from exc
    if not value.is_finite() or value < 0:
        raise ValueError("cost must be finite and non-negative")
    return value


def _normalize_mechanics(record: dict[str, Any]) -> list[str]:
    has_plural = "mechanic_ids" in record and record["mechanic_ids"] is not None
    has_singular = "mechanic_id" in record and record["mechanic_id"] is not None

    plural_list: list[str] | None = None
    if has_plural:
        raw_list = record["mechanic_ids"]
        if not isinstance(raw_list, list):
            raise ValueError("mechanic_ids must be a list")
        plural_list = []
        for item in raw_list:
            if not _is_non_empty_str(item):
                raise ValueError("mechanic_ids entries must be non-empty strings")
            cleaned = item.strip()
            if cleaned not in plural_list:
                plural_list.append(cleaned)

    singular_list: list[str] | None = None
    if has_singular:
        raw_single = record["mechanic_id"]
        if not _is_non_empty_str(raw_single):
            raise ValueError("mechanic_id must be a non-empty string")
        singular_list = [raw_single.strip()]

    if plural_list is not None and singular_list is not None:
        if set(plural_list) != set(singular_list):
            raise ValueError("conflicting mechanic_id and mechanic_ids on the same record")
        return plural_list
    if plural_list is not None:
        return plural_list
    if singular_list is not None:
        return singular_list
    return []


def _decimal_to_number(value: Decimal) -> float:
    return float(value)


def _combine_confidence(confidences: list[str]) -> str:
    if not confidences:
        return "unavailable"
    if all(c == "unavailable" for c in confidences):
        return "unavailable"
    if "estimated" in confidences or "unavailable" in confidences:
        return "estimated"
    return "exact"


def aggregate_costs(
    records: list[dict[str, Any]],
    manifests: list[dict[str, Any]] | None = None,
    window_hours: float | None = None,
    include_synthetic: bool = False,
) -> dict[str, Any]:
    """Aggregate development costs without double counting.

    Enforces:
    - Deduplication by unique (repository_id, task_id, run_id)
    - Exclusion of synthetic/test runs by default (ADR-018 §3)
    - Rejection of game telemetry records carrying cost (no double count)
    - No zero-substitution for unavailable (None) costs
    - Split into direct single-mechanic, shared_multi_mechanic_cost, and
      unattributed_mechanic_cost with an exact Decimal invariant check.
    """
    excluded_synthetic = 0
    duplicate_skipped = 0
    seen_records: dict[tuple[str, str, str], dict[str, Any]] = {}

    for manifest in manifests or []:
        check = validate_manifest(manifest)
        if not check["valid"]:
            raise ValueError("invalid manifest: " + "; ".join(check["errors"]))

    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError(f"record[{idx}] must be an object")

        is_synth = bool(rec.get("synthetic") or rec.get("is_synthetic") or rec.get("is_test"))
        if is_synth and not include_synthetic:
            excluded_synthetic += 1
            continue

        repo_id = rec.get("repository_id")
        task_id = rec.get("task_id")
        run_id = rec.get("run_id")
        if not _is_non_empty_str(repo_id) or not _is_non_empty_str(task_id) or not _is_non_empty_str(run_id):
            raise ValueError(f"record[{idx}] requires non-empty repository_id, task_id, and run_id")
        key = (repo_id.strip(), task_id.strip(), run_id.strip())

        cost = _parse_cost(rec)
        source_sys = str(rec.get("source_system") or rec.get("system") or "").strip().lower()
        if source_sys in GAME_TELEMETRY_SYSTEMS and cost is not None:
            raise ValueError(f"double-count violation: {source_sys} record must not carry cost")

        raw_conf = rec.get("confidence") or rec.get("reliability")
        if raw_conf is not None:
            if raw_conf not in CONFIDENCE_LEVELS:
                raise ValueError(f"invalid confidence {raw_conf!r}")
            if cost is None and raw_conf in ("exact", "estimated"):
                raise ValueError("unavailable (null) cost cannot have exact/estimated confidence")
            if cost is not None and raw_conf == "unavailable":
                raise ValueError("numeric cost cannot have unavailable confidence")
            confidence = raw_conf
        else:
            confidence = "exact" if cost is not None else "unavailable"

        mechanics = _normalize_mechanics(rec)
        milestone_raw = rec.get("milestone_id")
        milestone = milestone_raw.strip() if isinstance(milestone_raw, str) and milestone_raw.strip() else "unspecified"

        signature = {
            "cost": cost,
            "mechanics": tuple(sorted(mechanics)),
            "milestone": milestone,
            "confidence": confidence,
        }
        if key in seen_records:
            existing = seen_records[key]
            if (
                existing["cost"] != signature["cost"]
                or existing["mechanics"] != signature["mechanics"]
                or existing["milestone"] != signature["milestone"]
            ):
                raise ValueError(f"conflicting duplicate record for key {key}")
            duplicate_skipped += 1
            continue

        link_info = (
            classify_link_against_manifests(rec, manifests, window_hours=window_hours)
            if manifests is not None
            else None
        )
        effective_confidence = confidence
        if link_info is not None and link_info["link_class"] == "inferred" and effective_confidence == "exact":
            effective_confidence = "estimated"

        seen_records[key] = {
            **signature,
            "raw_mechanics": mechanics,
            "link_class": link_info["link_class"] if link_info is not None else "missing",
            "effective_confidence": effective_confidence,
        }

    direct_buckets: dict[str, dict[str, Any]] = {}
    shared_groups: dict[tuple[str, ...], dict[str, Any]] = {}
    unattributed_milestones: dict[str, dict[str, Any]] = {}

    total_unique = Decimal("0")
    direct_total = Decimal("0")
    shared_total = Decimal("0")
    unattributed_total = Decimal("0")

    priced_records = 0
    unavailable_records = 0
    link_summary = {cls: 0 for cls in LINK_CLASSES}
    all_confidences: list[str] = []

    for entry in seen_records.values():
        cost = entry["cost"]
        mechanics = entry["mechanics"]
        milestone = entry["milestone"]
        conf = entry["effective_confidence"]
        link_summary[entry["link_class"]] += 1
        all_confidences.append(conf)

        if cost is None:
            unavailable_records += 1
        else:
            priced_records += 1
            total_unique += cost

        if len(mechanics) == 1:
            mech = mechanics[0]
            bucket = direct_buckets.setdefault(
                mech, {"cost": Decimal("0"), "priced": 0, "records": 0, "unavailable": 0, "confs": []}
            )
            bucket["records"] += 1
            bucket["confs"].append(conf)
            if cost is None:
                bucket["unavailable"] += 1
            else:
                bucket["priced"] += 1
                bucket["cost"] += cost
                direct_total += cost
        elif len(mechanics) >= 2:
            group = shared_groups.setdefault(
                mechanics, {"cost": Decimal("0"), "priced": 0, "records": 0, "unavailable": 0, "confs": []}
            )
            group["records"] += 1
            group["confs"].append(conf)
            if cost is None:
                group["unavailable"] += 1
            else:
                group["priced"] += 1
                group["cost"] += cost
                shared_total += cost
        else:
            ms_bucket = unattributed_milestones.setdefault(
                milestone, {"cost": Decimal("0"), "priced": 0, "records": 0, "unavailable": 0, "confs": []}
            )
            ms_bucket["records"] += 1
            ms_bucket["confs"].append(conf)
            if cost is None:
                ms_bucket["unavailable"] += 1
            else:
                ms_bucket["priced"] += 1
                ms_bucket["cost"] += cost
                unattributed_total += cost

    invariant_sum = direct_total + shared_total + unattributed_total
    invariant_diff = total_unique - invariant_sum
    invariant_ok = invariant_diff == Decimal("0")
    if not invariant_ok:
        raise ValueError(f"cost invariant violated: diff={invariant_diff}")

    direct_out = {
        mech: {
            "cost": _decimal_to_number(b["cost"]) if b["priced"] > 0 else None,
            "records": b["records"],
            "unavailable_records": b["unavailable"],
            "confidence": _combine_confidence(b["confs"]),
        }
        for mech, b in sorted(direct_buckets.items())
    }

    shared_out = [
        {
            "mechanic_ids": list(mechs),
            "cost": _decimal_to_number(g["cost"]) if g["priced"] > 0 else None,
            "records": g["records"],
            "unavailable_records": g["unavailable"],
            "confidence": _combine_confidence(g["confs"]),
        }
        for mechs, g in sorted(shared_groups.items())
    ]

    unattributed_out = {
        ms: {
            "cost": _decimal_to_number(b["cost"]) if b["priced"] > 0 else None,
            "records": b["records"],
            "unavailable_records": b["unavailable"],
            "link_class": "missing",
            "confidence": _combine_confidence(b["confs"]),
        }
        for ms, b in sorted(unattributed_milestones.items())
    }

    has_priced = priced_records > 0
    return {
        "schema_version": 1,
        "unique_records": len(seen_records),
        "priced_records": priced_records,
        "unavailable_records": unavailable_records,
        "duplicate_records_skipped": duplicate_skipped,
        "excluded_synthetic_count": excluded_synthetic,
        "total_unique_cost": _decimal_to_number(total_unique) if has_priced else None,
        "direct_mechanic_total": _decimal_to_number(direct_total) if has_priced else None,
        "direct_mechanic_costs": direct_out,
        "shared_multi_mechanic_cost": _decimal_to_number(shared_total) if has_priced else None,
        "shared_multi_mechanic_groups": shared_out,
        "unattributed_mechanic_cost": _decimal_to_number(unattributed_total) if has_priced else None,
        "unattributed_by_milestone": unattributed_out,
        "link_summary": link_summary,
        "confidence": _combine_confidence(all_confidences) if has_priced else "unavailable",
        "invariant_ok": invariant_ok,
        "invariant_diff": _decimal_to_number(invariant_diff),
    }


def _load_manifests(paths: list[str] | None) -> list[dict[str, Any]] | None:
    if not paths:
        return None
    manifests: list[dict[str, Any]] = []
    for raw_path in paths:
        manifests.extend(load_records_file(Path(raw_path)))
    return manifests


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dev_analytics",
        description="ADR-018 development analytics CLI: build manifest validation, link classification, and cost aggregation.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate-manifest", help="Validate a build manifest JSON file.")
    p_val.add_argument("manifest", type=Path, help="Path to build manifest JSON.")
    p_val.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_cls = sub.add_parser("classify-links", help="Classify run links against build manifests.")
    p_cls.add_argument("--manifest", action="append", required=True, help="Build manifest JSON path (repeatable).")
    p_cls.add_argument("--runs", type=Path, required=True, help="Runs JSON or JSONL file.")
    p_cls.add_argument("--window-hours", type=float, default=None, help="Symmetric build time window in hours.")
    p_cls.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_agg = sub.add_parser("aggregate-costs", help="Aggregate unique costs by mechanic without double counting.")
    p_agg.add_argument("--input", type=Path, required=True, help="Cost records JSON or JSONL file.")
    p_agg.add_argument("--manifest", action="append", default=None, help="Optional build manifest JSON path (repeatable).")
    p_agg.add_argument("--window-hours", type=float, default=None, help="Symmetric build time window in hours.")
    p_agg.add_argument("--include-synthetic", action="store_true", help="Include synthetic/test records.")
    p_agg.add_argument("--json", action="store_true", help="Emit JSON output.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "validate-manifest":
            result = validate_manifest_file(args.manifest)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                status = "OK" if result["valid"] else "INVALID"
                print(f"validate-manifest: {status} ({len(result['errors'])} error(s))")
                for err in result["errors"]:
                    print(f"  - {err}", file=sys.stderr)
            return 0 if result["valid"] else 1

        if args.command == "classify-links":
            manifests = _load_manifests(args.manifest) or []
            runs = load_records_file(args.runs)
            results = [
                classify_link_against_manifests(run, manifests, window_hours=args.window_hours)
                for run in runs
            ]
            counts = {cls: sum(1 for item in results if item["link_class"] == cls) for cls in LINK_CLASSES}
            payload = {"counts": counts, "results": results}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        if args.command == "aggregate-costs":
            records = load_records_file(args.input)
            manifests = _load_manifests(args.manifest)
            summary = aggregate_costs(
                records,
                manifests=manifests,
                window_hours=args.window_hours,
                include_synthetic=args.include_synthetic,
            )
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0 if summary["invariant_ok"] else 1
    except (OSError, ValueError) as exc:
        print(f"dev_analytics: {exc}", file=sys.stderr)
        return 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
