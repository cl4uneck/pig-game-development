#!/usr/bin/env python3
"""Fast Unity .meta & GUID integrity checker (0 Unity startup overhead).

Detects:
- Assets/folders missing a companion .meta file.
- Orphan .meta files with no matching asset/folder.
- Duplicate Unity GUIDs across .meta files.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import os
import re
from collections import defaultdict
from pathlib import Path

GUID_RE = re.compile(r"^guid:\s*([0-9a-fA-F]{32})\s*$", re.MULTILINE)
IGNORED_NAMES = {".DS_Store", "Thumbs.db", ".gitkeep"}


def is_ignored(path: Path) -> bool:
    name = path.name
    if name in IGNORED_NAMES:
        return True
    # Unity ignores hidden files/folders starting with '.' or ending with '~'
    if name.startswith(".") or name.endswith("~"):
        return True
    return False


def scan_unity_assets(assets_root: Path) -> dict:
    missing_meta: list[str] = []
    orphan_meta: list[str] = []
    guid_map: defaultdict[str, list[str]] = defaultdict(list)
    meta_without_guid: list[str] = []

    if not assets_root.exists():
        return {
            "status": "skipped",
            "reason": f"Assets directory not found: {assets_root}",
            "missing_meta": [],
            "orphan_meta": [],
            "duplicate_guids": {},
            "meta_without_guid": [],
        }

    all_entries: list[Path] = []
    for root_str, dirs, files in os.walk(assets_root):
        root = Path(root_str)
        dirs[:] = [d for d in dirs if not is_ignored(root / d)]
        for d in dirs:
            all_entries.append(root / d)
        for f in files:
            p = root / f
            if not is_ignored(p):
                all_entries.append(p)

    for entry in sorted(all_entries):
        rel = entry.relative_to(assets_root).as_posix()
        if entry.suffix == ".meta":
            target = Path(str(entry)[:-5])
            if not target.exists():
                orphan_meta.append(rel)
            text = entry.read_text(encoding="utf-8", errors="replace")
            m = GUID_RE.search(text)
            if m:
                guid_map[m.group(1).lower()].append(rel)
            else:
                meta_without_guid.append(rel)
        else:
            meta_file = Path(str(entry) + ".meta")
            if not meta_file.exists():
                missing_meta.append(rel)

    dup_guids = {g: paths for g, paths in sorted(guid_map.items()) if len(paths) > 1}
    ok = not (missing_meta or orphan_meta or dup_guids or meta_without_guid)
    return {
        "status": "ok" if ok else "failed",
        "assets_root": str(assets_root),
        "missing_meta": missing_meta,
        "orphan_meta": orphan_meta,
        "duplicate_guids": dup_guids,
        "meta_without_guid": meta_without_guid,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check Unity Assets for missing/orphan .meta files and duplicate GUIDs.")
    parser.add_argument("assets_dir", nargs="?", default="Assets", help="Path to Unity Assets directory.")
    args = parser.parse_args(argv)

    result = scan_unity_assets(Path(args.assets_dir).resolve())
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["status"] in ("ok", "skipped") else 1


if __name__ == "__main__":
    sys.exit(main())
