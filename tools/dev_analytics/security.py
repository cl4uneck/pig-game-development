from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import html
import json
import re


class SecurityViolationError(ValueError):
    pass


_FORBIDDEN = {
    "prompt", "system_prompt", "user_prompt", "raw_prompt", "messages",
    "transcript", "raw_response", "env", "environ", "environment_variables",
    "env_dump", "environment_dump", "raw_request", "raw_messages", "raw_transcript",
    "cookies", "cookie", "x_session_id", "x_session_token", "session_token", "authorization", "set_cookie", "proxy_authorization",
}
_SECRET_KEY = re.compile(
    r"(?:^|_)(?:password|passwd|secret|token|api_?key|private_key|session_id_cookie|access_key)$",
    re.I,
)
_RULES = {
    "environment_dump": r"(?-i:^(?:[ \t]*(?:export +)?[A-Z_][A-Z_0-9]*=[^\r\n]*(?:\r?\n|\Z)){2,})",
    "private_key": r"-----BEGIN [\w -]*PRIVATE KEY-----.*?(?:-----END [\w -]*PRIVATE KEY-----|\Z)",
    "header": r"""\b(?:authorization|(?:set-)?cookies?|(?:x-)?session(?:-id|-token)?|x-api-key)["']?\s*[:=][^\r\n]*""",
    "credentials": r"""[a-z][a-z0-9+.-]*://[^\s/]+@[^\s/]+""",
    "auth": r"\b(?:Bearer|Basic)\s+[^\s,;]+",
    "token": r"(?:gh[pousr]_|github_pat_|\bsk-|AIza|AKIA)[\w.-]+",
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


def redact_text(text: str) -> str:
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
        found.update(name for name, pattern in _PATTERNS.items() if pattern.search(value))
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
