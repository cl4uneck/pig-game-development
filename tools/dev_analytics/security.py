from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import html
import json
import math
import re
from urllib.parse import unquote

if __package__.startswith("tools."):
    from tools.privacy import pii_scan
else:
    from privacy import pii_scan


class SecurityViolationError(ValueError):
    pass


_FORBIDDEN = {
    "hostname", "computername", "computer_name", "host_name", "username", "user_name",
    "prompt", "system_prompt", "user_prompt", "raw_prompt", "messages",
    "transcript", "raw_response", "env", "environ", "environment_variables",
    "env_dump", "environment_dump", "raw_request", "raw_messages", "raw_transcript",
    "cookies", "cookie", "x_session_id", "x_session_token", "session_token", "authorization", "set_cookie", "proxy_authorization",
}
_SECRET_KEY = re.compile(
    r"(?:^|_)(?:password(?:_hash)?|passwd(?:_hash)?|secret|token|api_?key|private_key|"
    r"session_id_cookie|access_key|lobby_?key|join_?code|invite_?code|login_?code|auth_?code)$",
    re.I,
)
_RULES = {
    "environment_dump": r"(?-i:^(?:[ \t]*(?:export +)?[A-Z_][A-Z_0-9]*=[^\r\n]*(?:\r?\n|\Z)){2,})",
    "private_key": r"-----BEGIN [\w -]*PRIVATE KEY-----.*?(?:-----END [\w -]*PRIVATE KEY-----|\Z)",
    "header": r"""\b(?:authorization|(?:set-)?cookies?|(?:x-)?session(?:-id|-token)?|x-api-key)["']?\s*[:=][^\r\n]*""",
    "credentials": r"""[a-z][a-z0-9+.-]*://[^\s/]+@[^\s/]+""",
    "auth": r"\b(?:Bearer|Basic)\s+[^\s,;]+",
    "token": r"(?:gh[pousr]_|github_pat_|xox[abprs]-|\bsk-|AIza|AKIA)[\w.-]+",
    "assignment": (
        r"""(?<!\w)["']?(?:[\w.-]*[_-])?(?:password|passwd|secret|token|api[_-]?key|"""
        r"""prompt|messages|transcript|raw_response|env|sessionid|session_id_cookie)["']?\s*[:=]\s*"""
        r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\{.*?\}|\[.*?\]|[^\s,;]+)"""
    ),
    "home": r"(?:[a-z]:[\\/]+Users|/(?:Users|home))[\\/]+[^\\/\r\n\"']+[\\/]*",
}
_PATTERNS = {key: re.compile(value, re.I | re.S | re.M) for key, value in _RULES.items()}


def _forbidden(key):
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", str(key)).lower().replace("-", "_")
    return name in _FORBIDDEN or bool(_SECRET_KEY.search(name))


def _is_steam64_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    integral = isinstance(value, int) or (math.isfinite(value) and value.is_integer())
    return integral and pii_scan.STEAM64_MIN <= value <= pii_scan.STEAM64_MAX


def _pii(text):
    # The generic long-token heuristic also matches commit SHAs and event IDs.
    # Check raw, single-unquoted, and normalized forms so casefolding cannot hide JWTs.
    found = set()
    for variant in {text, unquote(text), pii_scan.normalize(text)}:
        if "@" in variant and pii_scan.RE_EMAIL.search(variant):
            found.add("email")
        if variant.count(".") >= 3 and any(pii_scan._valid_v4(m[0]) for m in pii_scan.RE_IPV4.finditer(variant)):
            found.add("ipv4")
        if variant.count(":") >= 2 and pii_scan._has_ipv6(variant):
            found.add("ipv6")
        if pii_scan.RE_STEAM.search(variant) or pii_scan._has_steam64(variant):
            found.add("steam_id")
        if pii_scan.RE_PHONE.search(variant):
            found.add("phone")
        if pii_scan.RE_TOKEN.search(variant):
            found.add("token")
        if pii_scan.RE_CODE.search(variant):
            found.add("login_code")
    return found


def redact_text(text: str) -> str:
    if _pii(text):
        return "[REDACTED]"
    for pattern in _PATTERNS.values():
        text = pattern.sub("[REDACTED]", text)
    return text


def _env_dump(value):
    return len({"PATH", "HOME", "USER", "SHELL", "USERPROFILE", "APPDATA", "TEMP", "PWD"}
               .intersection(value)) >= 2


def redact_value(value):
    if isinstance(value, dict):
        if _env_dump(value):
            return {}
        return {redact_text(str(k)): redact_value(v) for k, v in value.items()
                if not _forbidden(k) and not (k == "environment" and isinstance(v, dict))}
    if isinstance(value, (list, tuple)):
        return [redact_value(v) for v in value]
    if _is_steam64_number(value):
        return "[REDACTED]"
    return redact_text(value) if isinstance(value, str) else value


def scan_for_secrets(value) -> list[str]:
    """Return only rule names. Never include secret material in diagnostics."""
    found = set()
    if isinstance(value, dict):
        if _env_dump(value):
            found.add("environment_dump")
        for key, child in value.items():
            if _forbidden(key) or (key == "environment" and isinstance(child, dict)):
                found.add("forbidden_field")
            found.update(scan_for_secrets(str(key)))
            found.update(scan_for_secrets(child))
    elif isinstance(value, (list, tuple)):
        for child in value:
            found.update(scan_for_secrets(child))
    elif isinstance(value, str):
        found.update(_pii(value))
        found.update(name for name, pattern in _PATTERNS.items() if pattern.search(value))
    elif _is_steam64_number(value):
        found.add("steam_id")
    return sorted(found)


def validate_safe_export(obj):
    findings = scan_for_secrets(obj)
    if findings:
        raise SecurityViolationError(", ".join(findings))
    json.dumps(obj, allow_nan=False)


def escape_html(value):
    return html.escape(str(value), quote=True)


def safe_json_for_html(obj):
    data = redact_value(obj)
    validate_safe_export(data)
    return json.dumps(data, ensure_ascii=False).translate({
        ord(c): f"\\u{ord(c):04x}" for c in "<>&\u2028\u2029"
    })
