#!/usr/bin/env python3
"""Manage contributor profiles in logs/contributors/<handle>.json."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HANDLE_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]{0,38}\Z")


def repo_root(override: str | None = None) -> Path:
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parent.parent


def profile_path(root: Path, handle: str) -> Path:
    if not HANDLE_RE.match(handle):
        raise ValueError(f"Invalid contributor handle: {handle!r}")
    return root / "logs" / "contributors" / f"{handle}.json"


def empty_profile(handle: str, display_name: str | None = None) -> dict:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return {
        "schema_version": 1,
        "handle": handle,
        "display_name": display_name or handle,
        "created_at": now,
        "updated_at": now,
        "sessions_count": 0,
        "tasks_completed": 0,
        "milestones": [],
        "active_time_sec": 0,
        "top_model": None,
        "top_effort": None,
        "estimated_api_cost_usd": 0.0,
        "models_breakdown": {},
        "tokens": {
            "input": 0,
            "cached_input": 0,
            "output": 0,
            "total": 0,
            "accuracy": "n/a",
        },
    }


def ensure_profile(root: Path, handle: str, display_name: str | None = None) -> tuple[Path, bool]:
    path = profile_path(root, handle)
    if path.exists():
        return path, False
    path.parent.mkdir(parents=True, exist_ok=True)
    data = empty_profile(handle, display_name)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(payload)
            tmp.flush()
        try:
            # Atomic create-without-overwrite: an existing (concurrent) profile wins.
            os.link(tmp_path, path)
        except FileExistsError:
            return path, False
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return path, True


def list_profiles(root: Path) -> list[dict]:
    directory = root / "logs" / "contributors"
    if not directory.exists():
        return []
    result = []
    for path in sorted(directory.glob("*.json")):
        result.append(json.loads(path.read_text(encoding="utf-8")))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage pig-game-development contributor profiles.")
    parser.add_argument("--root", help="Repository root override (default: parent of tools/).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="Check whether a contributor profile exists (exit 0 or 2).")
    p_check.add_argument("handle")

    p_ensure = sub.add_parser("ensure", help="Create contributor profile if missing.")
    p_ensure.add_argument("handle")
    p_ensure.add_argument("--name", dest="display_name", default=None)

    sub.add_parser("list", help="List all contributor profiles as JSON.")

    args = parser.parse_args(argv)
    root = repo_root(args.root)

    if args.cmd == "check":
        path = profile_path(root, args.handle)
        exists = path.exists()
        print(json.dumps({"handle": args.handle, "exists": exists, "path": str(path)}, ensure_ascii=False))
        return 0 if exists else 2

    if args.cmd == "ensure":
        path, created = ensure_profile(root, args.handle, args.display_name)
        print(
            json.dumps(
                {
                    "handle": args.handle,
                    "status": "created" if created else "exists",
                    "path": str(path),
                },
                ensure_ascii=False,
            )
        )
        return 0

    if args.cmd == "list":
        print(json.dumps(list_profiles(root), indent=2, ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
