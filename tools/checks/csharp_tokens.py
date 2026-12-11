"""Just enough C# lexing for boundary checks: drop comments and literal text, keep code.

Interpolation holes ({expr} in $"...") stay code. Raw interpolated strings are kept whole as code:
a false positive there is cheaper than a hole the scanner cannot see.
"""
from __future__ import annotations

import re

_IDENT = re.compile(r"@?(?:\w|\\u[0-9a-fA-F]{4}|\\U[0-9a-fA-F]{8})+")
_STRING_START = re.compile(r'(\$*)(@?)(\$*)("+)')
_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})|\\U([0-9a-fA-F]{8})")


def strip_literals(src: str) -> str:
    """Return src with comments and string/char literal text blanked (newlines kept for line numbers)."""
    out = list(src)
    n = len(src)

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    def code(i: int, in_hole: bool) -> int:
        depth = 0
        while i < n:
            c = src[i]
            if c == "/" and src.startswith("//", i):
                end = src.find("\n", i)
                end = n if end < 0 else end
                blank(i, end)
                i = end
            elif c == "/" and src.startswith("/*", i):
                end = src.find("*/", i + 2)
                end = n if end < 0 else end + 2
                blank(i, end)
                i = end
            elif c == "'":
                j = i + 1
                while j < n and src[j] not in "'\n":
                    j += 2 if src[j] == "\\" else 1
                blank(i, j + 1)
                i = j + 1
            elif c in '"$@':
                m = _STRING_START.match(src, i)
                if not m:
                    i += 1
                    continue
                dollars = len(m.group(1)) + len(m.group(3))
                verbatim = bool(m.group(2))
                quotes = 1 if verbatim else len(m.group(4))  # @""" is verbatim, not raw
                start = i
                i = m.end() - len(m.group(4))
                if quotes >= 3:  # raw string literal
                    end = src.find('"' * quotes, i + quotes)
                    end = n if end < 0 else end + quotes
                    if not dollars:
                        blank(start, end)
                    i = end
                else:
                    i = string(start, i, dollars > 0, verbatim)
            elif in_hole and c == "{":
                depth += 1
                i += 1
            elif in_hole and c == "}":
                if depth == 0:
                    return i
                depth -= 1
                i += 1
            else:
                i += 1
        return i

    def string(start: int, i: int, interpolated: bool, verbatim: bool) -> int:
        """i points at the opening quote; blank literal text, recurse into holes."""
        i += 1
        seg = start
        while i < n:
            c = src[i]
            if c == "\\" and not verbatim:
                i += 2
            elif c == '"':
                if verbatim and src.startswith('""', i):
                    i += 2
                    continue
                blank(seg, i + 1)
                return i + 1
            elif c == "\n" and not verbatim:
                blank(seg, i)
                return i
            elif interpolated and c == "{":
                if src.startswith("{{", i):
                    i += 2
                    continue
                blank(seg, i + 1)
                i = code(i + 1, True)
                seg = i
                i += 1
            else:
                i += 1
        blank(seg, n)
        return n

    code(0, False)
    return "".join(out)


def decode_ident(token: str) -> str:
    token = token.lstrip("@")
    return _ESCAPE.sub(lambda m: chr(int(m.group(1) or m.group(2), 16)), token)


def qualified_names(code_text: str):
    """Yield (offset, [parts], previous_token) for every dotted name: 'global::', '@', escapes and spaces normalized."""
    pos = 0
    n = len(code_text)
    prev = ""
    ws = re.compile(r"\s*")
    while pos < n:
        m = _IDENT.match(code_text, pos)
        if not m or (pos > 0 and (code_text[pos - 1].isalnum() or code_text[pos - 1] == "_")):
            if not code_text[pos].isspace():
                prev = code_text[pos]
            pos += 1
            continue
        start = pos
        parts = [decode_ident(m.group())]
        pos = m.end()
        if parts[0] == "global":
            after = ws.match(code_text, pos).end()
            if code_text.startswith("::", after):
                nxt = _IDENT.match(code_text, ws.match(code_text, after + 2).end())
                if nxt:
                    parts = [decode_ident(nxt.group())]
                    pos = nxt.end()
        while True:
            after = ws.match(code_text, pos).end()
            if after < n and code_text[after] == "." or code_text.startswith("::", after):
                after = ws.match(code_text, after + (2 if code_text[after] == ":" else 1)).end()
                nxt = _IDENT.match(code_text, after)
                if nxt:
                    parts.append(decode_ident(nxt.group()))
                    pos = nxt.end()
                    continue
            break
        yield start, parts, prev
        prev = parts[-1]
