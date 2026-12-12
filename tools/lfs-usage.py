#!/usr/bin/env python3
"""Print LFS storage used over all history as JSON, computed from pointers without downloading.

Exit 0 below the 6 GiB alarm, 1 at or above 9 GiB, 3 between (alarm). Same logic as 'tools/check --only lfs-usage'.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge (ЗР-01)
import argparse
import json
import sys
from pathlib import Path

if sys.version_info < (3, 12):  # tools/versions.json
    sys.exit(f"tools/lfs-usage: Python 3.12+ required, this is {sys.version.split()[0]} (see tools/versions.json)")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from checks import lfs_usage  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(prog="tools/lfs-usage", description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    usage = lfs_usage.measure(args.repo.resolve())
    findings = lfs_usage.evaluate(usage)
    severity = findings[0]["severity"] if findings else "info"
    usage["status"] = {"info": "ok", "warning": "alarm", "error": "over-limit"}[severity]
    print(json.dumps(usage, indent=2))
    return {"info": 0, "warning": 3, "error": 1}[severity]


if __name__ == "__main__":
    sys.exit(main())
