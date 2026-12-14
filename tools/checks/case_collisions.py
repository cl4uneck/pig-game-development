"""case-collisions: paths that differ only by case or Unicode normalization break checkouts on macOS and Windows."""
from __future__ import annotations

import unicodedata
from collections import defaultdict
from pathlib import Path

from .common import finding, split_z, git


def run(repo: Path, ci: bool) -> list[dict]:
    # precomposeunicode=false: on macOS git would otherwise print NFD index entries as NFC and hide the clash.
    paths = set(split_z(git(repo, "-c", "core.precomposeunicode=false",
                            "ls-files", "-z", "--cached", "--others", "--exclude-standard")))
    groups: dict[str, set[str]] = defaultdict(set)
    for path in paths:
        parts = path.split("/")
        # Directories collide too: a/B/x and a/b/y land in one folder on a case-insensitive disk.
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            # APFS and NTFS treat NFC and NFD spellings (cafe\u0301 vs caf\u00e9) as one name.
            groups[unicodedata.normalize("NFC", prefix).casefold()].add(prefix)
    findings = []
    for variants in groups.values():
        if len(variants) > 1:
            ordered = sorted(variants)
            findings.append(finding("error", "paths differ only by case or Unicode normalization: " + ", ".join(ordered), ordered[0]))
    return sorted(findings, key=lambda f: f["path"])
