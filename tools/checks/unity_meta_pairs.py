"""Check .meta pairs and GUIDs across Assets, embedded packages and local packages."""
from __future__ import annotations

import json
from pathlib import Path

from unity_meta_check import ignored_by_unity, scan_unity_assets

from .common import finding


def run(repo: Path, ci: bool) -> list[dict]:
    repo = repo.resolve()
    assets = repo / "game" / "Assets"
    if not assets.is_dir():
        return [finding("skipped", "game/Assets is absent: no Unity project yet")]

    findings: list[dict] = []
    packages = repo / "game" / "Packages"
    package_roots = set()
    if packages.is_dir():
        # Package roots and the project manifest need no sidecars.
        package_roots.update(
            path.resolve() for path in packages.iterdir() if path.is_dir() and not ignored_by_unity(path.name)
        )

    manifest = packages / "manifest.json"
    artifacts = (repo / "sim" / ".artifacts").resolve()
    if manifest.is_file():
        dependencies = json.loads(manifest.read_text(encoding="utf-8-sig")).get("dependencies", {})
        for name, source in sorted(dependencies.items()):
            if not source.startswith("file:"):
                continue
            # Unity interprets relative file: dependencies from the manifest's directory.
            root = (packages / source.removeprefix("file:")).resolve()
            if root.is_relative_to(artifacts):
                continue
            if root.is_dir():
                package_roots.add(root)
            else:
                findings.append(finding("error", f"Local package {name} is not a directory: {source}",
                                        "game/Packages/manifest.json"))

    result = scan_unity_assets(assets, package_roots=package_roots, relative_to=repo)
    for key, message in (
        ("missing_meta", "asset without .meta (create assets through the Unity editor API)"),
        ("orphan_meta", ".meta without its asset (deleted or empty folder?)"),
        ("meta_without_guid", ".meta without a valid GUID"),
    ):
        findings.extend(finding("error", message, path) for path in result[key])
    for guid, paths in result["duplicate_guids"].items():
        findings.append(finding("error", f"duplicate Unity GUID {guid}: {', '.join(paths)}", paths[0]))
    return findings
