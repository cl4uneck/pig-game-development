"""lfs-usage: LFS storage over all history, from pointer blobs only (nothing is downloaded).

GitHub Free gives 10 GiB of LFS storage; ADR-007 alarms at 6 GiB. Fails at 9 GiB.
"""
from __future__ import annotations

from pathlib import Path

from .common import LFS_POINTER_MAX, cat_file_batch, finding, git, parse_lfs_pointer

GIB = 1024 ** 3
WARN_BYTES = 6 * GIB
FAIL_BYTES = 9 * GIB


def measure(repo: Path) -> dict:
    """Unique LFS oids reachable from any ref, plus the index; sizes from the pointers."""
    listing = git(repo, "rev-list", "--objects", "--all").decode()
    object_ids = {line.split(" ", 1)[0] for line in listing.splitlines() if line}
    for record in git(repo, "ls-files", "-s", "-z").split(b"\0"):
        if record:
            object_ids.add(record.split()[1].decode())
    candidates = []
    if object_ids:
        checks = git(repo, "cat-file", "--batch-check", input=("\n".join(sorted(object_ids)) + "\n").encode())
        for line in checks.decode().splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[1] == "blob" and int(parts[2]) <= LFS_POINTER_MAX:
                candidates.append(parts[0])
    oids: dict[str, int] = {}
    for blob in cat_file_batch(repo, candidates).values():
        pointer = parse_lfs_pointer(blob)
        if pointer:
            oids[pointer[0]] = pointer[1]
    total = sum(oids.values())
    return {"unique_oids": len(oids), "total_bytes": total, "total_gib": round(total / GIB, 3),
            "warn_bytes": WARN_BYTES, "fail_bytes": FAIL_BYTES}


def evaluate(usage: dict, warn_bytes: int = WARN_BYTES, fail_bytes: int = FAIL_BYTES) -> list[dict]:
    total = usage["total_bytes"]
    summary = f"LFS over all history: {usage['unique_oids']} object(s), {usage['total_gib']} GiB"
    if total >= fail_bytes:
        return [finding("error", f"{summary} >= {fail_bytes / GIB:g} GiB (quota 10 GiB)", **usage)]
    if total >= warn_bytes:
        return [finding("warning", f"{summary} >= {warn_bytes / GIB:g} GiB alarm (ADR-007)", **usage)]
    # No finding below the alarm: .github/scripts/lfs_usage_alarm.py opens an issue on any finding.
    return []


def run(repo: Path, ci: bool) -> list[dict]:
    return evaluate(measure(repo))
