"""Standalone PR fields shared with the isolated pre-push verifier."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import re


def unfenced_lines(body):
    fence = None
    for line in (body or "").splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + fence + r"[ \t]*", line):
                fence = None
            continue
        opening = re.match(r" {0,3}(`{3,}(?=[^`]*$)|~{3,})", line)
        if opening:
            marker = opening[1]
            fence = marker[0] + "{" + str(len(marker)) + ",}"
        else:
            yield line


def _field(body, prefix):
    """One standalone field in the PR template. Ignore quoted or fenced examples."""
    found = None
    for line in unfenced_lines(body):
        if line.startswith(prefix):
            if found is not None:
                return ""  # ambiguous
            found = line.removeprefix(prefix).strip()
    return found


def session_id(body):
    return _field(body, "Session-ID:")


def relay_author(body: str) -> str | None:
    return _field(body, "Relay-Author:")
