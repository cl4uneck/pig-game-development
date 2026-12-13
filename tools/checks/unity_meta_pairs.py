"""unity-meta-pairs: every asset under game/Assets and game/Packages has a .meta, and every .meta its asset."""
from __future__ import annotations

from pathlib import Path

from .common import finding


def _ignored_by_unity(name: str) -> bool:
    # Unity skips hidden files, names ending in '~', 'cvs' folders and *.tmp files.
    return name.startswith(".") or name.endswith("~") or name.lower() == "cvs" or name.lower().endswith(".tmp")


def _check_tree(root: Path, repo: Path, findings: list[dict]) -> None:
    for directory in sorted([root, *[p for p in root.rglob("*") if p.is_dir()]]):
        if any(_ignored_by_unity(part) for part in directory.relative_to(root).parts):
            continue
        names = {p.name for p in directory.iterdir()}
        for name in sorted(names):
            if _ignored_by_unity(name):
                continue
            rel = (directory / name).relative_to(repo).as_posix()
            if name.endswith(".meta"):
                if name[:-5] not in names:
                    findings.append(finding("error", ".meta without its asset (deleted or empty folder?)", rel))
            elif name + ".meta" not in names:
                findings.append(finding("error", "asset without .meta (create assets through the Unity editor API)", rel))


def run(repo: Path, ci: bool) -> list[dict]:
    assets = repo / "game" / "Assets"
    if not assets.is_dir():
        return [finding("skipped", "game/Assets is absent: no Unity project yet")]
    findings: list[dict] = []
    _check_tree(assets, repo, findings)
    packages = repo / "game" / "Packages"
    if packages.is_dir():
        # manifest.json and the embedded package folders themselves have no .meta; their contents do.
        for package in sorted(p for p in packages.iterdir() if p.is_dir() and not _ignored_by_unity(p.name)):
            _check_tree(package, repo, findings)
    return findings
