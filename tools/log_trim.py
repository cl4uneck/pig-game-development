#!/usr/bin/env python3
"""Compress long Unity/CI/test logs to save LLM input tokens.

Extracts error lines, compiler diagnostics (CSxxxx), exceptions, tracebacks,
assertion failures, and final summary lines while dropping repetitive noise.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import re
from pathlib import Path

ERROR_PATTERNS = re.compile(
    r"(error\s+CS\d+|warning\s+CS\d+|\bERROR\b|\bFAIL(?:ED|URE)?\b|Exception:|Traceback \(most recent call last\)|"
    r"AssertionError|NullReferenceException|MissingReferenceException|BuildFailedException|"
    r"Exit code:\s*[1-9]|##\[error\]|Tests run:|\bRan \d+ tests\b)",
    re.IGNORECASE,
)


def trim_log_lines(lines: list[str], context: int = 2, max_lines: int = 120) -> str:
    total = len(lines)
    keep_indices: set[int] = set()

    for idx, line in enumerate(lines):
        if ERROR_PATTERNS.search(line):
            for near in range(max(0, idx - context), min(total, idx + context + 1)):
                keep_indices.add(near)

    # Always preserve the last 10 lines for final summary / exit status.
    for idx in range(max(0, total - 10), total):
        keep_indices.add(idx)

    selected: list[str] = []
    last_idx = -2
    for idx in sorted(keep_indices):
        if idx > last_idx + 1 and last_idx >= 0:
            selected.append(f"... ({idx - last_idx - 1} lines omitted) ...")
        selected.append(f"L{idx + 1}: {lines[idx]}")
        last_idx = idx
        if len(selected) >= max_lines:
            selected.append(f"... (truncated at max_lines={max_lines}; original={total} lines) ...")
            break

    header = f"[log_trim] original_lines={total} kept_lines={len(selected)}"
    return header + "\n" + "\n".join(selected)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Trim noisy Unity/CI logs down to actionable errors.")
    parser.add_argument("logfile", nargs="?", help="Path to log file (reads stdin if omitted).")
    parser.add_argument("--context", type=int, default=2, help="Context lines around each error.")
    parser.add_argument("--max-lines", type=int, default=120, help="Maximum output lines.")
    args = parser.parse_args(argv)

    if args.logfile:
        raw = Path(args.logfile).read_text(encoding="utf-8", errors="replace")
    else:
        raw = sys.stdin.read()

    print(trim_log_lines(raw.splitlines(), context=args.context, max_lines=args.max_lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
