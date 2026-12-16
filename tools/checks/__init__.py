"""Gate checks run by tools/check. Each module exposes run(repo_root: Path, ci: bool) -> list[dict]."""

# Order matters only for the report; cheap file-level checks first.
CHECKS = [
    "sim-boundary",
    "case-collisions",
    "unity-meta-pairs",
    "lfs-pointers",
    "provenance",
    "gltf-validate",
    "versions-manifest",
    "no-secrets",
    "lfs-usage",
    "tools-tests",
    "dotnet-test",
    "unity-gate",
]


def module_name(check_name: str) -> str:
    return check_name.replace("-", "_")
