#!/usr/bin/env python3
"""Standalone stdlib validator for M5 two-machine Steam Cloud transfer blanks."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import re
from pathlib import Path
from typing import Any, NoReturn

VALID_SCENARIOS = frozenset({"S1", "S2", "S3"})
VALID_VERDICTS = frozenset({"NOT_RUN", "PASS", "FAIL", "BLOCKED_UNDEFINED_RULE"})
VALID_ROLES = frozenset({"host", "guest"})
FORBIDDEN_APP_ID = 480

SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
HOST_ACCOUNT_RE = re.compile(r"^acc-H-[a-z0-9_-]+$")
GUEST_ACCOUNT_RE = re.compile(r"^acc-G-[a-z0-9_-]+$")
HOST_ACCOUNT_TEMPLATE_RE = re.compile(r"^acc-H-(?:[a-z0-9_-]+|<[^<>]+>)$")
GUEST_ACCOUNT_TEMPLATE_RE = re.compile(r"^acc-G-(?:[a-z0-9_-]+|<[^<>]+>)$")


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


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and len(value.strip()) > 0


def _is_placeholder(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    return stripped.startswith("<") and stripped.endswith(">")


def _is_concrete_str(value: Any) -> bool:
    return _is_nonempty_str(value) and not _is_placeholder(value)


def _validate_build(build: Any, *, allow_not_run: bool, errors: list[str]) -> None:
    if not isinstance(build, dict):
        errors.append("build must be an object")
        return

    app_id = build.get("appId")
    if app_id == FORBIDDEN_APP_ID or (isinstance(app_id, str) and app_id.strip() == str(FORBIDDEN_APP_ID)):
        errors.append("build.appId must not be 480 (AppID 480 from M1a is forbidden for M5 Cloud)")
    elif app_id is None:
        if not allow_not_run:
            errors.append("build.appId must be a positive integer (not null)")
    elif not _is_int(app_id) or app_id <= 0:
        errors.append(f"build.appId must be a positive integer, got {app_id!r}")

    sha = build.get("repoDevelopmentSha")
    if not allow_not_run:
        if not isinstance(sha, str) or not SHA40_RE.fullmatch(sha):
            errors.append("build.repoDevelopmentSha must be a 40-char hex SHA")
    elif not _is_nonempty_str(sha):
        errors.append("build.repoDevelopmentSha must be a non-empty string")

    for field in ("gameVersion", "contentVersion", "branch", "steamClientVersion"):
        val = build.get(field)
        if allow_not_run:
            if not _is_nonempty_str(val):
                errors.append(f"build.{field} must be a non-empty string")
        else:
            if not _is_concrete_str(val):
                errors.append(f"build.{field} must be a non-empty concrete string")

    schema_ver = build.get("schemaVersion")
    if schema_ver is not None and (not _is_int(schema_ver) or schema_ver < 1):
        errors.append(f"build.schemaVersion must be an integer >= 1, got {schema_ver!r}")
    elif schema_ver is None and not allow_not_run:
        errors.append("build.schemaVersion must be an integer >= 1 (not null)")

    dev_flag = build.get("cloudDevOnlyFlag")
    if dev_flag is not None and not isinstance(dev_flag, bool):
        errors.append("build.cloudDevOnlyFlag must be a boolean or null")
    elif dev_flag is None and not allow_not_run:
        errors.append("build.cloudDevOnlyFlag must be a boolean (not null)")


def _validate_accounts(accounts: Any, *, allow_not_run: bool, errors: list[str]) -> None:
    if not isinstance(accounts, dict):
        errors.append("accounts must be an object")
        return

    host_re = HOST_ACCOUNT_TEMPLATE_RE if allow_not_run else HOST_ACCOUNT_RE
    guest_re = GUEST_ACCOUNT_TEMPLATE_RE if allow_not_run else GUEST_ACCOUNT_RE

    host = accounts.get("host")
    if not isinstance(host, str) or not host_re.fullmatch(host):
        errors.append("accounts.host must be an anonymized label matching acc-H-<label>")

    guest = accounts.get("guest")
    if guest is not None:
        if not isinstance(guest, str) or not guest_re.fullmatch(guest):
            errors.append("accounts.guest must be null or an anonymized label matching acc-G-<label>")


def _validate_machines(machines: Any, *, allow_not_run: bool, errors: list[str]) -> None:
    if not isinstance(machines, dict):
        errors.append("machines must be an object with 'a' and 'b'")
        return

    names: list[str] = []
    for key in ("a", "b"):
        entry = machines.get(key)
        if not isinstance(entry, dict):
            errors.append(f"machines.{key} must be an object")
            continue

        name = entry.get("name")
        os_name = entry.get("os")
        role = entry.get("role")

        if allow_not_run:
            if not _is_nonempty_str(name):
                errors.append(f"machines.{key}.name must be a non-empty string")
            if not _is_nonempty_str(os_name):
                errors.append(f"machines.{key}.os must be a non-empty string")
        else:
            if not _is_concrete_str(name):
                errors.append(f"machines.{key}.name must be a non-empty concrete string")
            else:
                names.append(name.strip())
            if not _is_concrete_str(os_name):
                errors.append(f"machines.{key}.os must be a non-empty concrete string")

        if not allow_not_run and role not in VALID_ROLES:
            errors.append(f"machines.{key}.role must be one of {sorted(VALID_ROLES)}, got {role!r}")
        elif allow_not_run and not _is_nonempty_str(role):
            errors.append(f"machines.{key}.role must be a non-empty string")

    if len(names) == 2 and names[0] == names[1]:
        errors.append(f"machines.a.name and machines.b.name must refer to two distinct machines ({names[0]!r})")


def _validate_sync(
    sync: Any,
    *,
    verdict: str,
    build: Any,
    allow_not_run: bool,
    errors: list[str],
) -> None:
    if not isinstance(sync, dict):
        errors.append("sync must be an object")
        return

    files = sync.get("files")
    if not isinstance(files, list):
        errors.append("sync.files must be a list")
        return

    by_kind: dict[str, dict[str, Any]] = {}
    for idx, item in enumerate(files):
        if not isinstance(item, dict):
            errors.append(f"sync.files[{idx}] must be an object")
            continue
        kind = item.get("kind")
        if not _is_nonempty_str(kind):
            errors.append(f"sync.files[{idx}].kind must be a non-empty string")
            continue
        if kind in by_kind:
            errors.append(f"sync.files contains duplicate kind {kind!r}")
            continue
        by_kind[kind] = item

    for required_kind in ("HostMetaSave", "RunSave"):
        if required_kind not in by_kind:
            errors.append(f"sync.files must include a separate {required_kind} entry")
            continue
        entry = by_kind[required_kind]
        if entry.get("cloudScope") != "host-account":
            errors.append(f"sync.files[{required_kind}].cloudScope must be 'host-account'")

        appeared = entry.get("appearedOnOtherMachine")
        if verdict == "PASS":
            if appeared is not True:
                errors.append(f"sync.files[{required_kind}].appearedOnOtherMachine must be true for verdict PASS")
            if not _is_int(entry.get("schemaVersion")) or entry["schemaVersion"] < 1:
                errors.append(f"sync.files[{required_kind}].schemaVersion must be an integer >= 1 for verdict PASS")
            elif isinstance(build, dict) and _is_int(build.get("schemaVersion")):
                if entry["schemaVersion"] != build["schemaVersion"]:
                    errors.append(
                        f"sync.files[{required_kind}].schemaVersion ({entry['schemaVersion']}) "
                        f"must match build.schemaVersion ({build['schemaVersion']})"
                    )
            if not _is_concrete_str(entry.get("checksum")):
                errors.append(f"sync.files[{required_kind}].checksum must be a non-empty string for verdict PASS")
        elif not allow_not_run:
            if not isinstance(appeared, bool):
                errors.append(
                    f"sync.files[{required_kind}].appearedOnOtherMachine must be a boolean (not null) for {verdict}"
                )

    if "GuestJournal" in by_kind:
        if by_kind["GuestJournal"].get("cloudScope") != "open-question-v1":
            errors.append("sync.files[GuestJournal].cloudScope must be 'open-question-v1'")

    run_continued = sync.get("runContinued")
    if verdict == "PASS":
        if run_continued is not True:
            errors.append("sync.runContinued must be true for verdict PASS (files arriving alone is not enough)")
    elif not allow_not_run:
        if not isinstance(run_continued, bool):
            errors.append(f"sync.runContinued must be a boolean (not null) for verdict {verdict}")

    observables = sync.get("observables")
    if not isinstance(observables, dict):
        errors.append("sync.observables must be an object")
        return

    if not allow_not_run:
        if not _is_concrete_str(observables.get("farmId")):
            errors.append("sync.observables.farmId must be a non-empty concrete string")
        if not _is_concrete_str(observables.get("contentVersion")):
            errors.append("sync.observables.contentVersion must be a non-empty concrete string")
        elif isinstance(build, dict) and _is_concrete_str(build.get("contentVersion")):
            if observables["contentVersion"] != build["contentVersion"]:
                errors.append(
                    f"sync.observables.contentVersion ({observables['contentVersion']!r}) "
                    f"must match build.contentVersion ({build['contentVersion']!r})"
                )
        ordinal = observables.get("lastCompletedRunOrdinal")
        if not _is_int(ordinal) or ordinal < 0:
            errors.append("sync.observables.lastCompletedRunOrdinal must be a non-negative integer")


def extract_observables(data: Any) -> dict[str, Any]:
    """Extract farmId, contentVersion, and lastCompletedRunOrdinal from a blank, envelope, or flat dict."""
    if not isinstance(data, dict):
        return {}

    obs: dict[str, Any] = {}
    nested_obs = data.get("observables") if isinstance(data.get("observables"), dict) else {}
    sync_obs = (
        data["sync"]["observables"]
        if isinstance(data.get("sync"), dict) and isinstance(data["sync"].get("observables"), dict)
        else {}
    )
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    farm_memory = payload.get("farmMemory") if isinstance(payload.get("farmMemory"), dict) else {}
    build = data.get("build") if isinstance(data.get("build"), dict) else {}

    for candidate in (
        data.get("farmId"),
        nested_obs.get("farmId"),
        sync_obs.get("farmId"),
        payload.get("farmId"),
    ):
        if candidate is not None:
            obs["farmId"] = candidate
            break

    for candidate in (
        data.get("contentVersion"),
        nested_obs.get("contentVersion"),
        sync_obs.get("contentVersion"),
        build.get("contentVersion"),
    ):
        if candidate is not None:
            obs["contentVersion"] = candidate
            break

    for candidate in (
        data.get("lastCompletedRunOrdinal"),
        nested_obs.get("lastCompletedRunOrdinal"),
        sync_obs.get("lastCompletedRunOrdinal"),
        farm_memory.get("lastCompletedRunOrdinal"),
        payload.get("lastCompletedRunOrdinal"),
    ):
        if candidate is not None:
            obs["lastCompletedRunOrdinal"] = candidate
            break

    return obs


def compare_machine_observables(
    obs_a: dict[str, Any],
    obs_b: dict[str, Any],
    *,
    expected_content_version: str | None = None,
    expected_farm_id: str | None = None,
    expected_ordinal: int | None = None,
) -> list[str]:
    """Compare farmId, contentVersion, and lastCompletedRunOrdinal between machine A and machine B."""
    errors: list[str] = []
    norm_a = extract_observables(obs_a)
    norm_b = extract_observables(obs_b)

    for label, norm in (("machine A", norm_a), ("machine B", norm_b)):
        if not _is_concrete_str(norm.get("farmId")):
            errors.append(f"{label} observables.farmId must be a non-empty string")
        if not _is_concrete_str(norm.get("contentVersion")):
            errors.append(f"{label} observables.contentVersion must be a non-empty string")
        ordinal = norm.get("lastCompletedRunOrdinal")
        if not _is_int(ordinal) or ordinal < 0:
            errors.append(f"{label} observables.lastCompletedRunOrdinal must be a non-negative integer")

    if errors:
        return errors

    if norm_a["farmId"] != norm_b["farmId"]:
        errors.append(
            f"farmId mismatch between machine A ({norm_a['farmId']!r}) and machine B ({norm_b['farmId']!r})"
        )
    if norm_a["contentVersion"] != norm_b["contentVersion"]:
        errors.append(
            f"contentVersion mismatch between machine A ({norm_a['contentVersion']!r}) "
            f"and machine B ({norm_b['contentVersion']!r})"
        )
    if norm_a["lastCompletedRunOrdinal"] != norm_b["lastCompletedRunOrdinal"]:
        errors.append(
            f"lastCompletedRunOrdinal mismatch between machine A ({norm_a['lastCompletedRunOrdinal']!r}) "
            f"and machine B ({norm_b['lastCompletedRunOrdinal']!r})"
        )

    if _is_concrete_str(expected_farm_id) and norm_a["farmId"] != expected_farm_id:
        errors.append(
            f"machine farmId ({norm_a['farmId']!r}) does not match blank observables ({expected_farm_id!r})"
        )
    if _is_concrete_str(expected_content_version) and norm_a["contentVersion"] != expected_content_version:
        errors.append(
            f"machine contentVersion ({norm_a['contentVersion']!r}) "
            f"does not match blank contentVersion ({expected_content_version!r})"
        )
    if expected_ordinal is not None and _is_int(expected_ordinal) and norm_a["lastCompletedRunOrdinal"] != expected_ordinal:
        errors.append(
            f"machine lastCompletedRunOrdinal ({norm_a['lastCompletedRunOrdinal']!r}) "
            f"does not match blank ({expected_ordinal!r})"
        )

    return errors


def validate_blank(blank: Any, *, allow_not_run: bool = False) -> list[str]:
    """Validate an M5 Steam Cloud transfer result blank dictionary."""
    errors: list[str] = []
    if not isinstance(blank, dict):
        return ["root JSON value must be an object"]

    if blank.get("resultSchemaVersion") != 1:
        errors.append(f"resultSchemaVersion must be 1, got {blank.get('resultSchemaVersion')!r}")

    verdict = blank.get("verdict")
    if verdict not in VALID_VERDICTS:
        errors.append(f"verdict must be one of {sorted(VALID_VERDICTS)}, got {verdict!r}")
        return errors

    if verdict == "NOT_RUN" and not allow_not_run:
        errors.append("verdict is NOT_RUN (pass --allow-not-run only when checking an unexecuted template)")

    effective_allow_not_run = allow_not_run and verdict == "NOT_RUN"

    scenario = blank.get("scenario")
    if effective_allow_not_run:
        if not _is_nonempty_str(scenario):
            errors.append("scenario must be a non-empty string")
    elif scenario not in VALID_SCENARIOS:
        errors.append(f"scenario must be one of {sorted(VALID_SCENARIOS)}, got {scenario!r}")

    run_id = blank.get("runId")
    if effective_allow_not_run:
        if not _is_nonempty_str(run_id):
            errors.append("runId must be a non-empty string")
    elif not _is_concrete_str(run_id):
        errors.append("runId must be a non-empty concrete string")

    slot = blank.get("slot")
    if not isinstance(slot, dict):
        errors.append("slot must be an object")
    else:
        if slot.get("slotCount") != 1:
            errors.append(f"slot.slotCount must be 1 (Р13), got {slot.get('slotCount')!r}")
        if effective_allow_not_run:
            if not _is_nonempty_str(slot.get("runId")):
                errors.append("slot.runId must be a non-empty string")
        elif not _is_concrete_str(slot.get("runId")):
            errors.append("slot.runId must be a non-empty concrete string")

    build = blank.get("build")
    _validate_build(build, allow_not_run=effective_allow_not_run, errors=errors)
    _validate_accounts(blank.get("accounts"), allow_not_run=effective_allow_not_run, errors=errors)

    machines = blank.get("machines")
    _validate_machines(machines, allow_not_run=effective_allow_not_run, errors=errors)

    sync = blank.get("sync")
    _validate_sync(sync, verdict=verdict, build=build, allow_not_run=effective_allow_not_run, errors=errors)

    artifacts = blank.get("artifacts")
    if not isinstance(artifacts, list):
        errors.append("artifacts must be a list")
    elif verdict == "PASS" and len(artifacts) == 0:
        errors.append("artifacts must be non-empty for verdict PASS")

    if isinstance(machines, dict):
        mach_a = machines.get("a")
        mach_b = machines.get("b")
        if (
            isinstance(mach_a, dict)
            and isinstance(mach_b, dict)
            and "observables" in mach_a
            and "observables" in mach_b
        ):
            sync_obs = sync.get("observables") if isinstance(sync, dict) and isinstance(sync.get("observables"), dict) else {}
            build_cv = build.get("contentVersion") if isinstance(build, dict) else None
            errors.extend(
                compare_machine_observables(
                    mach_a["observables"],
                    mach_b["observables"],
                    expected_content_version=sync_obs.get("contentVersion") or build_cv,
                    expected_farm_id=sync_obs.get("farmId"),
                    expected_ordinal=sync_obs.get("lastCompletedRunOrdinal"),
                )
            )

    return errors


def _load_json_file(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    return parse_strict_json(text)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(
        prog="verify_m5_cloud_transfer.py",
        description="Validate M5 two-machine Steam Cloud transfer result blanks and A/B observables.",
    )
    parser.add_argument(
        "blank",
        nargs="?",
        help="Path to the M5 transfer result blank JSON file.",
    )
    parser.add_argument(
        "--machine-a",
        help="Optional JSON file with machine A observables or save envelope.",
    )
    parser.add_argument(
        "--machine-b",
        help="Optional JSON file with machine B observables or save envelope.",
    )
    parser.add_argument(
        "--allow-not-run",
        action="store_true",
        help="Allow verdict NOT_RUN with template placeholders.",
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

    if not args.blank and not args.machine_a and not args.machine_b:
        sys.stderr.write("ERROR: provide a blank JSON path and/or --machine-a with --machine-b\n")
        return 2

    if bool(args.machine_a) != bool(args.machine_b):
        sys.stderr.write("ERROR: --machine-a and --machine-b must be provided together\n")
        return 2

    errors: list[str] = []
    blank_data: Any = None

    if args.blank:
        blank_path = Path(args.blank)
        if not blank_path.is_file():
            sys.stderr.write(f"ERROR: file not found or not a regular file: {blank_path}\n")
            return 2
        try:
            blank_data = _load_json_file(blank_path)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            errors.append(f"failed to parse blank {blank_path}: {exc}")
        else:
            errors.extend(validate_blank(blank_data, allow_not_run=args.allow_not_run))

    if args.machine_a and args.machine_b:
        path_a = Path(args.machine_a)
        path_b = Path(args.machine_b)
        for p in (path_a, path_b):
            if not p.is_file():
                sys.stderr.write(f"ERROR: file not found or not a regular file: {p}\n")
                return 2
        try:
            data_a = _load_json_file(path_a)
            data_b = _load_json_file(path_b)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            errors.append(f"failed to parse machine file: {exc}")
        else:
            expected_cv = None
            expected_farm = None
            expected_ord = None
            if isinstance(blank_data, dict):
                b_obs = extract_observables(blank_data)
                expected_cv = b_obs.get("contentVersion")
                expected_farm = b_obs.get("farmId")
                expected_ord = b_obs.get("lastCompletedRunOrdinal")
            errors.extend(
                compare_machine_observables(
                    data_a,
                    data_b,
                    expected_content_version=expected_cv,
                    expected_farm_id=expected_farm,
                    expected_ordinal=expected_ord,
                )
            )

    ok = len(errors) == 0
    if args.json:
        report = {
            "blank": Path(args.blank).as_posix() if args.blank else None,
            "errors": errors,
            "machineA": Path(args.machine_a).as_posix() if args.machine_a else None,
            "machineB": Path(args.machine_b).as_posix() if args.machine_b else None,
            "ok": ok,
        }
        sys.stdout.write(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    else:
        if ok:
            sys.stdout.write("OK: M5 Steam Cloud transfer check passed\n")
        else:
            sys.stdout.write("FAIL: M5 Steam Cloud transfer check failed\n")
            for err in errors:
                sys.stdout.write(f"  - {err}\n")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
