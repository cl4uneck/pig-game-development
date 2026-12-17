#!/usr/bin/env python3
"""Prepare or verify a local, shareable copy of unity_gate.py evidence. Never uploads."""
from __future__ import annotations

import argparse
import getpass
import json
import re
import socket
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from checks.no_secrets import PATTERNS

# Only the text artifacts written by unity_gate.py. In particular, never walk build/.
REQUIRED = {"gate.json", "Editor.log", "build.log", "editmode-Editor.log", "playmode-Editor.log",
            "editmode.xml", "playmode.xml"}
OPTIONAL = {"editmode.junit.xml", "playmode.junit.xml"}
MASK = "***"
HOME = re.compile(r"""(?i)[\\/]+(?:users|home)[\\/]+([^\\/"'\r\n]+)""")
EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
QUOTED_PATH = re.compile(r"""(["'])(?:[A-Za-z]:[\\/]|\\\\|/|~/|file:/)[^"'\r\n]*\1""", re.I)
# Unquoted paths have no reliable end delimiter in log messages. Keep the next line intact.
UNQUOTED_PATH = (
    r"""(?:file:/+ | [a-z]:[\\/] | \\\\ | /(?:Users|home|private|var|tmp|Volumes|Applications|Library)/ """
    # Allow a leading space in a directory, but keep separators like "passed / failed".
    r"""| (?m:^[ \t]*/) | (?<![\w./\\])(?:~/|/(?=\S|[^/\r\n]*/\S))) [^\r\n]*"""
)
PATH = re.compile(UNQUOTED_PATH, re.I | re.X)
LOCAL_IP = re.compile(r"\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01])|169\.254)\.\d+\.\d+\b")
KEY = (r"(?:(?:access|refresh|auth|id|bearer)?[-_]?token|hub[-_]?session[-_]?id|"
       r"(?:unity[-_]?)?(?:password|serial|license)|passwd|user(?:name)?|email|api[-_]?key|secret|client[-_]?secret|"
       r"(?:machine|device|session|correlation|user|organization)[ _-]?id|licensingIpc|channel|"
       r"machine[-_]?name|hostname|user[-_]?domain)")
FIELD = re.compile(KEY, re.I)
FLAG = re.compile(r"--?" + KEY, re.I)
ASSIGNED = re.compile(r"(--?" + KEY + r"[:=]).*", re.I | re.S)
# Unity logs one argument per line. Spaces on the value line belong to the argument.
LINE_SECRET = re.compile(rf"^([ \t]*--?{KEY}[ \t]*\r?\n)[^\r\n]+", re.I | re.M)
# Diagnostic answers after a label ("License key: not found") are messages, not values: keep them.
DIAG = r"(?i:(?:not[ \t]+(?:found|set|available|present|configured|activated)|missing|none|null|unset|empty|unavailable|n/a)(?![\w/-]))"
SECRET = re.compile(
    rf"""(?ix)(--?{KEY}\b["']?(?:\s*[:=,]\s*|\s+) | \b{KEY}["']?\s*[:=]\s* | \bBearer\s+ | \bAuthorization:\s*Basic\s+)"""
    rf"""(?!{DIAG})"""
    rf"""(?:<redacted\ by\ unity-gate>|"[^"\r\n]*"|'[^'\r\n]*'|{UNQUOTED_PATH}|\S+)"""
)
# Unity licensing prints values after these phrases, sometimes truncated ("<prefix>...") and
# without ":" or "=". The value must stay on the same line: a phrase that ends the line keeps the next one,
# except that an explicit "-flag=value" on that next line is still masked by its own rule.
# Underscores count as separators, so UNITY_LICENSE_KEY is a phrase too.
LICENSE_LABEL = (r"(?i:(?<![^\W_])(?:(?:access|activation)[ \t_-]*token|license[ \t_-]*(?:serial|key)|"
                 r"serial[ \t_-]*number)(?![^\W_]))")
# Without ":" or "=" an ordinary word (letters only, no ellipsis) is a message, not a value.
WORD = r"""[(\[]?(?:[A-Z]?[a-z]{1,20}|[A-Z]{2,5})[.,;:!?)\]]?(?![^\s])"""
LICENSE_VALUE = r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|\S+)"""
LICENSING = re.compile(
    rf"""({LICENSE_LABEL}["']?(?:[ \t]*[:=][ \t]*(?!{DIAG})|[ \t]+(?!{WORD})))(?=\S){LICENSE_VALUE}""")
LICENSE_EOL = re.compile(LICENSE_LABEL + r"""["']?[ \t]*[:=]?[ \t]*\r?\Z""")
LICENSE_EOL_LINE = re.compile(LICENSE_LABEL + r"""["']?[ \t]*[:=]?[ \t]*(?=\r?\n)""")
LICENSE_TAIL = re.compile(LICENSE_LABEL + r"""["']?[ \t]*[:=]?([^\r\n]*)""")
TRUNCATED = re.compile(r"(.*?)(?:\.{2,}|…)")
OPAQUE = re.compile(r"(?=[^\d]*\d)(?=.*[A-Za-z])[\w+/=-]{6,}")
ISO_DATE = re.compile(r"\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])")
HYPHEN_GROUPED = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+")
PASCAL_WORD = re.compile(r"(?:[A-Z][a-z]{2,})+")
NEXT_LINE_VALUE = re.compile(rf"""([ \t]*)({LICENSE_VALUE})([^\r\n]*)""")
LINE_SPLIT = re.compile(r"[^\n]*\n|[^\n]+")


def _is_explicit_token(token: str) -> bool:
    """True if a single unquoted token looks like a licensing value or truncated prefix."""
    if not token or token[0] in "[-<" or token.endswith(":"):
        return False
    core = token.strip("\"'()[]{}<>,;:!?")
    if not core or core == MASK:
        return False
    if MASK in core and core.rstrip(".") != MASK:
        return True
    stripped = core.rstrip(".")
    if truncated := TRUNCATED.fullmatch(core):
        # A plain word before an ellipsis ("user...", "license...") is a message. Dotted or mixed ones are cut values.
        return bool(re.fullmatch(r"[\w+/=.-]{3,}", truncated[1]) and not re.fullmatch(WORD, truncated[1]))
    if HYPHEN_GROUPED.fullmatch(stripped) and len(stripped) >= 6:
        if ISO_DATE.fullmatch(stripped):
            return False
        if not any(c.isdigit() for c in stripped) and not stripped.isupper() and stripped.count("-") == 1:
            return False
        return True
    if re.fullmatch(r"\d{6,}", stripped) or OPAQUE.fullmatch(stripped) or re.fullmatch(r"[A-Z]{8,}", stripped):
        return True
    return bool(
        re.fullmatch(r"[A-Za-z0-9_+/=-]{8,}", stripped)
        and not re.fullmatch(WORD, stripped)
        and not PASCAL_WORD.fullmatch(stripped)
    )


def _is_next_line_value(token: str) -> bool:
    """True if the first token on a continuation line is an explicit licensing value."""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        inner = token[1:-1].strip()
        # A quoted cut value ("<prefix>...") stays a value even when the prefix is letters only.
        cut = TRUNCATED.fullmatch(inner)
        if cut and re.fullmatch(r"[\w+/=.-]{3,}", cut[1]):
            return True
        return bool(inner and inner != MASK and any(_is_explicit_token(part) for part in inner.split()))
    return _is_explicit_token(token)


def mask_next_line_licensing(text: str) -> str:
    """Mask an explicit licensing value on the line right after an empty-tail licensing phrase."""
    if not LICENSE_EOL_LINE.search(text):
        return text
    lines = LINE_SPLIT.findall(text)
    for i in range(len(lines) - 1):
        if not LICENSE_EOL.search(lines[i].rstrip("\r\n")):
            continue
        ending = "\r\n" if lines[i + 1].endswith("\r\n") else "\n" if lines[i + 1].endswith("\n") else ""
        body = lines[i + 1][:-len(ending)] if ending else lines[i + 1]
        if match := NEXT_LINE_VALUE.fullmatch(body):
            indent, token, rest = match[1], match[2], match[3]
            if _is_next_line_value(token):
                lines[i + 1] = f"{indent}{MASK}{rest}{ending}"
    return "".join(lines)


def _has_residual_token(segment: str) -> bool:
    tokens = segment.split()
    # Near the label any value-like token counts; further along only a cut ("<prefix>...") value does.
    return (any(_is_explicit_token(token) for token in tokens[:3])
            or any(TRUNCATED.fullmatch(t.strip("\"'()[]{}<>,;:!?")) and _is_explicit_token(t) for t in tokens[3:]))


def mask_trailing_truncated(text: str) -> str:
    """Mask a cut value ("<prefix>...") later on the same line as a licensing phrase."""
    def fix(line_match: re.Match) -> str:
        line = line_match[0]
        label = LICENSE_TAIL.search(line)
        if not label:
            return line
        head, tail = line[:label.start(1)], line[label.start(1):]
        def tok(m: re.Match) -> str:
            t = m[0]
            return MASK if TRUNCATED.fullmatch(t.strip("\"'()[]{}<>,;:!?")) and _is_explicit_token(t) else t
        return head + re.sub(r"\S+", tok, tail)
    return re.sub(r"[^\n]+", fix, text)


def licensing_residual(text: str) -> bool:
    """A value-like token left near a licensing phrase: truncated prefix or explicit/opaque value."""
    lines = LINE_SPLIT.findall(text)
    for i, line in enumerate(lines):
        for match in LICENSE_TAIL.finditer(line.rstrip("\r\n")):
            tail = match[1]
            if not tail.strip():
                if i + 1 < len(lines) and _has_residual_token(lines[i + 1].rstrip("\r\n")):
                    return True
            elif _has_residual_token(tail):
                return True
    return False


FACTS = {"head", "status", "exit_code", "error_code", "result", "total", "passed", "failed",
         "skipped", "inconclusive", "tests", "errors", "failures", "testcasecount", "asserts"}


class Unsafe(ValueError):
    """Only fixed, non-sensitive diagnostics may reach the terminal."""


def parse_xml(raw: str) -> ET.Element:
    if "<!DOCTYPE" in raw:
        raise Unsafe("Unexpected XML declaration.")
    return ET.fromstring(raw)


def _json_strings(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _json_strings(v)
    elif isinstance(value, list):
        for item in value:
            yield from _json_strings(item)
    elif isinstance(value, str):
        yield value


def identity_sources(name: str, text: str):
    if name.endswith(".xml"):
        root = parse_xml(text)
        yield from root.itertext()
        for node in root.iter():
            yield from node.attrib.values()
    elif name == "gate.json":
        yield from _json_strings(json.loads(text))
    else:
        yield text


def identities(files: dict[str, str], extra: list[str]) -> re.Pattern:
    host = socket.gethostname()
    names = {getpass.getuser(), Path.home().name, host, host.split(".")[0], *extra}
    # Learn account names across the entire bundle before cleaning even the first file.
    for name, text in files.items():
        for part in identity_sources(name, text):
            names.update(account.strip() for account in HOME.findall(part))
    names.discard("")
    return re.compile(r"(?<![^\W_])(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
                      + r")(?![^\W_])", re.I)


def secret_mask(match: re.Match) -> str:
    # "<licensing phrase>:" that ends its line has no value. Keep the next line intact.
    # Flags ("-password\n<value>") keep the one-argument-per-line rule.
    newline = match[1].find("\n")
    if newline >= 0 and not match[1].startswith("-") and re.search("[:=]", match[1][:newline]):
        line_start = match.string.rfind("\n", 0, match.start()) + 1
        if LICENSE_EOL.search(match.string, line_start, match.start(1) + newline):
            # Keep a plain next-line value as is, but an explicit "-flag=value" there still needs its own rule.
            return match[1] + SECRET.sub(secret_mask, match[0][len(match[1]):])
    return match[1] + MASK


def clean_file(name: str, raw: str, identity: re.Pattern) -> str:
    def clean(text: str, key: str = "") -> str:
        if FIELD.fullmatch(key):
            return MASK
        value = LICENSING.sub(lambda m: m[1] + MASK, text)
        value = mask_trailing_truncated(value)
        value = mask_next_line_licensing(value)
        value = LINE_SECRET.sub(lambda m: m[1] + MASK, value)
        value = SECRET.sub(secret_mask, value)
        value = QUOTED_PATH.sub(MASK, value)
        value = PATH.sub(MASK, value)
        value = EMAIL.sub(MASK, value)
        value = identity.sub(MASK, value)
        value = LOCAL_IP.sub(MASK, value)
        if key in FACTS and text != value:
            raise Unsafe("A privacy rule conflicts with a gate result.")
        return value

    def clean_value(text: str, key: str = "") -> str:
        # JSON strings and XML attributes delimit the entire value, even across line breaks.
        if PATH.match(text.lstrip()):
            if key in FACTS:
                raise Unsafe("A privacy rule conflicts with a gate result.")
            return MASK
        return clean(text, key)

    def visit(value, key=""):
        if FIELD.fullmatch(key):
            return MASK
        if isinstance(value, dict):
            return {k: visit(v, k) for k, v in value.items()}
        if isinstance(value, list):
            if key != "argv":
                return [visit(item) for item in value]
            if not all(isinstance(item, str) for item in value):
                raise Unsafe("Malformed command arguments.")
            result = []
            for i, item in enumerate(value):
                if i and FLAG.fullmatch(value[i - 1]):
                    result.append(MASK)
                elif match := ASSIGNED.fullmatch(item):
                    result.append(match[1] + MASK)
                else:
                    option, sep, arg = item.partition("=")
                    if sep and option.startswith("-") and PATH.match(arg):
                        result.append(clean(option) + "=" + MASK)
                    else:
                        result.append(clean_value(item))
            return result
        return clean_value(value, key) if isinstance(value, str) else value

    if name == "gate.json":
        gate = json.loads(raw)
        if not isinstance(gate, dict) or not {"head", "status", "exit_code", "steps"} <= gate.keys():
            raise Unsafe("Missing gate results.")
        return json.dumps(visit(gate), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if name.endswith(".xml"):
        root = parse_xml(raw)
        for node in root.iter():
            prop = node.get("name", "") if node.tag == "property" else ""
            for key, value in node.items():
                node.set(key, clean_value(value, prop if key == "value" else key))
            if node.text:
                node.text = clean(node.text, node.tag)
            if node.tail:
                node.tail = clean(node.tail)
        return ET.tostring(root, encoding="unicode") + "\n"
    return clean(raw)


def read_file(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise Unsafe("Missing or unsafe report file.")
    return path.read_bytes()


def process(source: Path, dest: Path, extra: list[str], *, prepare: bool) -> int:
    target = dest.resolve()
    if dest.is_symlink() or any(source.samefile(p) for p in (target, *target.parents) if p.exists()):
        raise Unsafe("Use a separate directory outside the source.")
    names = REQUIRED | (OPTIONAL & {p.name for p in source.iterdir()})
    files = {name: read_file(source / name).decode("utf-8-sig") for name in names}
    identity = identities(files, extra)
    expected = {}
    for name, raw in files.items():
        clean = clean_file(name, raw, identity)
        # Parse the serialized copy again. Also block secrets outside known Unity fields.
        parts = tuple(identity_sources(name, clean)) if name.endswith(".xml") or name == "gate.json" else (clean,)
        if (clean_file(name, clean, identity) != clean
                or any(identity.search(part) for part in parts)
                or EMAIL.search(clean)
                or any(licensing_residual(part) for part in parts)
                or any(pattern.search(clean) for _, pattern in PATTERNS)):
            raise Unsafe(f"Residual sensitive data in {name}.")
        expected[name] = clean.encode("utf-8")
    if prepare:
        dest.mkdir(mode=0o700)
        for name, data in expected.items():
            with (dest / name).open("xb") as out:
                out.write(data)
    if {p.name for p in dest.iterdir()} != names:
        raise Unsafe("Unexpected or missing files in copy.")
    for name, data in expected.items():
        if read_file(dest / name) != data:
            raise Unsafe(f"Copy differs from sanitized source in {name}.")
    return len(names)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "check"))
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--name", action="append", default=[], help="additional local name (repeatable)")
    args = parser.parse_args(argv)
    try:
        count = process(args.source, args.dest, args.name, prepare=args.action == "prepare")
    except Unsafe as exc:
        print(f"Privacy check failed. {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, KeyError, ET.ParseError, RuntimeError):
        # Paths, parse errors and malformed values can themselves contain private data.
        print("Privacy check failed. Check report format, paths and permissions.", file=sys.stderr)
        return 1
    print(f"Privacy check OK ({count} files). Review manually before sharing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
