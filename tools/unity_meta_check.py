#!/usr/bin/env python3
"""Fast Unity .meta & GUID integrity checker (0 Unity startup overhead).

Detects:
- Assets/folders missing a companion .meta file.
- Orphan .meta files with no matching asset/folder.
- Duplicate Unity GUIDs across .meta files.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import os
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

GUID_RE = re.compile(r"^guid:\s*([0-9a-fA-F]{32})\s*$", re.MULTILINE)
PACKAGE_BUILD_DIRS = {"bin", "obj"}


def ignored_by_unity(name: str) -> bool:
    return (
        name.startswith(".")
        or name.endswith("~")
        or name.lower() in {"cvs", "thumbs.db"}
        or name.lower().endswith(".tmp")
    )


def _scan_entries(root: Path, *, package: bool) -> Iterable[tuple[Path, set[str]]]:
    for directory, dirs, files in os.walk(root):
        ignored_dirs = {
            name for name in dirs
            if ignored_by_unity(name) or (package and name.lower() in PACKAGE_BUILD_DIRS)
        }
        dirs[:] = sorted(set(dirs) - ignored_dirs)
        names = set(dirs)
        for name in files:
            target = name.removesuffix(".meta")
            if not ignored_by_unity(target) and target not in ignored_dirs:
                names.add(name)
        yield Path(directory), names


def scan_unity_assets(
    assets_root: Path, *, package_roots: Iterable[Path] = (), relative_to: Path | None = None,
) -> dict:
    missing_meta: list[str] = []
    orphan_meta: list[str] = []
    guid_map: defaultdict[str, set[str]] = defaultdict(set)
    meta_without_guid: list[str] = []

    if not assets_root.is_dir():
        return {
            "status": "skipped",
            "reason": f"Assets directory not found: {assets_root}",
            "missing_meta": [],
            "orphan_meta": [],
            "duplicate_guids": {},
            "meta_without_guid": [],
        }

    base = relative_to if relative_to is not None else assets_root
    packages = sorted(set(package_roots) - {assets_root})
    for root in [assets_root, *packages]:
        for directory, names in _scan_entries(root, package=root != assets_root):
            for name in names:
                entry = directory / name
                path = (entry.relative_to(base) if entry.is_relative_to(base) else entry).as_posix()
                if name.endswith(".meta") and entry.is_file():
                    if name.removesuffix(".meta") not in names:
                        orphan_meta.append(path)
                    match = GUID_RE.search(entry.read_text(encoding="utf-8", errors="replace"))
                    if match:
                        guid_map[match.group(1).lower()].add(path)
                    else:
                        meta_without_guid.append(path)
                elif name + ".meta" not in names or not entry.with_name(name + ".meta").is_file():
                    missing_meta.append(path)

    dup_guids = {guid: sorted(paths) for guid, paths in sorted(guid_map.items()) if len(paths) > 1}
    ok = not (missing_meta or orphan_meta or dup_guids or meta_without_guid)
    return {
        "status": "ok" if ok else "failed",
        "assets_root": str(assets_root),
        "missing_meta": sorted(missing_meta),
        "orphan_meta": sorted(orphan_meta),
        "duplicate_guids": dup_guids,
        "meta_without_guid": sorted(meta_without_guid),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check Unity Assets for missing/orphan .meta files and duplicate GUIDs.")
    default_assets = Path(__file__).resolve().parent.parent / "game" / "Assets"
    parser.add_argument("assets_dir", nargs="?", type=Path, default=default_assets,
                        help="Path to Unity Assets directory (default: this repo's game/Assets).")
    args = parser.parse_args(argv)

    result = scan_unity_assets(args.assets_dir.resolve())
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["status"] in ("ok", "skipped") else 1


if __name__ == "__main__":
    sys.exit(main())
