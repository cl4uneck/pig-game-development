#!/usr/bin/env python3
"""Compact search & index reader for cl4uneck/pig-game-base.

Saves input tokens by returning only section indexes or concise matched lines
instead of dumping entire documents into agent context.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import os
import re
from pathlib import Path


def resolve_kb_path(explicit: str | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_path = os.environ.get("PIG_KB_PATH")
    if env_path:
        candidates.append(Path(env_path))
    repo_parent = Path(__file__).resolve().parent.parent.parent
    candidates.append(repo_parent / "pig-game-base")

    for cand in candidates:
        resolved = cand.resolve()
        if resolved.exists() and (resolved / "README.md").exists():
            return resolved
    return None


def list_sections(kb_root: Path) -> list[dict]:
    sections: list[dict] = []
    for child in sorted(kb_root.iterdir()):
        if child.is_dir() and not child.name.startswith("."):
            files = sorted(
                p.relative_to(kb_root).as_posix()
                for p in child.rglob("*.md")
                if not any(part.startswith(".") for part in p.parts)
            )
            sections.append({"section": child.name, "files_count": len(files), "files": files[:20]})
    return sections


def search_kb(kb_root: Path, query: str, section: str | None = None, limit: int = 25) -> list[dict]:
    pattern = re.compile(query, re.IGNORECASE)
    search_root = (kb_root / section) if section else kb_root
    if not search_root.exists():
        return []
    matches: list[dict] = []
    for path in sorted(search_root.rglob("*.md")):
        if ".git" in path.parts:
            continue
        rel = path.relative_to(kb_root).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if pattern.search(line):
                matches.append({"file": rel, "line": lineno, "text": line.strip()[:220]})
                if len(matches) >= limit:
                    return matches
    return matches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fast compact lookup for pig-game-base.")
    parser.add_argument("--kb", help="Path to local pig-game-base checkout (or set PIG_KB_PATH).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("index", help="List pig-game-base sections and markdown files.")

    p_search = sub.add_parser("search", help="Regex search in pig-game-base (e.g. 'Р12|ADR-007').")
    p_search.add_argument("query")
    p_search.add_argument("--section", default=None, help="Limit search to one directory (e.g. decisions).")
    p_search.add_argument("--limit", type=int, default=25)

    args = parser.parse_args(argv)
    kb_root = resolve_kb_path(args.kb)
    if not kb_root:
        print(
            json.dumps(
                {
                    "error": "pig-game-base not found locally. Pass --kb <path> or set PIG_KB_PATH.",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2

    if args.cmd == "index":
        print(json.dumps({"kb_root": str(kb_root), "sections": list_sections(kb_root)}, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "search":
        hits = search_kb(kb_root, args.query, section=args.section, limit=args.limit)
        print(
            json.dumps(
                {"kb_root": str(kb_root), "query": args.query, "count": len(hits), "matches": hits},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
