"""lfs-pointers: binary content must reach git as LFS pointers, never as raw blobs.

Two rules over the index:
1. every path that .gitattributes routes to LFS holds a strictly valid pointer;
2. any other blob over LARGE_BINARY bytes that looks binary fails too, so a format missing from
   .gitattributes (or a pattern that only matches on a case-insensitive disk) cannot slip through.
"""
from __future__ import annotations

from pathlib import Path

from .common import cat_file_batch, finding, git, parse_lfs_pointer, split_z

LARGE_BINARY = 100 * 1024
SNIFF_BYTES = 8000  # git's own binary heuristic looks for NUL in the first 8000 bytes


def staged_blobs(repo: Path, symlinks: set[str] | None = None) -> dict[str, str]:
    """Indexed path -> blob id; symlink paths are also added to `symlinks` when given."""
    staged = {}
    for record in git(repo, "ls-files", "-s", "-z").split(b"\0"):
        if record:
            meta, path = record.split(b"\t", 1)
            mode, blob = meta.split()[:2]
            name = path.decode("utf-8", errors="surrogateescape")
            if mode != b"160000":  # submodules are commits, not blobs
                staged[name] = blob.decode()
            if mode == b"120000" and symlinks is not None:
                symlinks.add(name)
    return staged


def lfs_tracked(repo: Path, staged: dict[str, str] | None = None) -> dict[str, str]:
    """Indexed path -> blob id, for paths whose 'filter' attribute is 'lfs'."""
    staged = staged_blobs(repo) if staged is None else staged
    if not staged:
        return {}
    # Working-tree .gitattributes: equals the committed one in CI and also covers a not-yet-staged edit locally.
    out = split_z(git(repo, "check-attr", "-z", "--stdin", "filter",
                      input=b"\0".join(p.encode("utf-8", errors="surrogateescape") for p in staged) + b"\0"))
    result = {}
    for i in range(0, len(out) - 2, 3):
        path, _attr, value = out[i], out[i + 1], out[i + 2]
        if value == "lfs":
            result[path] = staged[path]
    return result


def blob_sizes(repo: Path, blobs: list[str]) -> dict[str, int]:
    if not blobs:
        return {}
    out = git(repo, "cat-file", "--batch-check", input=("\n".join(blobs) + "\n").encode()).decode()
    sizes = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] == "blob":
            sizes[parts[0]] = int(parts[2])
    return sizes


def run(repo: Path, ci: bool) -> list[dict]:
    symlinks: set[str] = set()
    staged = staged_blobs(repo, symlinks)
    tracked = lfs_tracked(repo, staged)
    blobs = cat_file_batch(repo, sorted(set(tracked.values())))
    findings = []
    for path, blob in sorted(tracked.items()):
        if path in symlinks:
            findings.append(finding("error", "symlink where LFS content is expected: commit the file itself", path))
        elif parse_lfs_pointer(blobs.get(blob, b"")) is None:
            findings.append(finding(
                "error",
                "raw content in the index, expected an LFS pointer (run 'git lfs install', then 'git rm --cached' and 'git add' it again)",
                path,
            ))

    others = {p: b for p, b in staged.items() if p not in tracked}
    sizes = blob_sizes(repo, sorted(set(others.values())))
    large = sorted({b for b in others.values() if sizes.get(b, 0) > LARGE_BINARY})
    contents = cat_file_batch(repo, large)
    for path, blob in sorted(others.items()):
        data = contents.get(blob)
        if data is not None and b"\0" in data[:SNIFF_BYTES]:
            findings.append(finding(
                "error",
                f"binary file of {sizes[blob]} bytes outside LFS: add its extension to .gitattributes (LFS section) "
                "and stage it again",
                path,
            ))
    findings.append(finding("info", f"{len(tracked)} LFS file(s) in the index", lfs_files=len(tracked)))
    return findings
