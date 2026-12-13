"""gltf-validate: every .glb/.gltf in the repo passes the Khronos glTF-Validator with 0 errors (roadmap 1.13).

The validator is the npm package gltf-validator, installed by 'npm ci' in tools/ (a user-level folder, no sudo);
tools/assets/checks/gltf_validate.js wraps it. The check also writes a JSON report when the environment variable
PIG_GLTF_REPORT names a file. Without node or the package the check is skipped locally and fails in --ci,
but only when the repo holds a glTF file at all. LFS pointers (files not checked out) are skipped.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from .common import candidate_files, finding, parse_lfs_pointer

SUFFIXES = (".glb", ".gltf")
WRAPPER = "tools/assets/checks/gltf_validate.js"
MODULE = "tools/node_modules/gltf-validator"
TIMEOUT = 120


def validate_file(repo: Path, rel: str, node: str) -> dict:
    """Run the wrapper on one file. Returns {path, errors, warnings, generator, exit}."""
    proc = subprocess.run([node, str(repo / WRAPPER), str(repo / rel), str(repo / MODULE)],
                          capture_output=True, text=True, timeout=TIMEOUT)
    result = {"path": rel, "exit": proc.returncode, "errors": None, "warnings": None, "generator": None}
    try:
        result.update(json.loads(proc.stdout.strip().splitlines()[-1]))
    except (IndexError, ValueError):
        result["stderr"] = proc.stderr.strip()[-500:]
    return result


def run(repo: Path, ci: bool) -> list[dict]:
    files = [rel for rel in candidate_files(repo) if rel.lower().endswith(SUFFIXES)
             and parse_lfs_pointer((repo / rel).read_bytes()[:1100]) is None]
    if not files:
        return [finding("skipped", "no glTF files in the repo")]
    node = shutil.which("node")
    if not node or not (repo / MODULE).is_dir() or not (repo / WRAPPER).is_file():
        return [finding("error" if ci else "skipped",
                        "glTF-Validator is not installed: run 'npm ci' in tools/ (needs node)")]
    results = [validate_file(repo, rel, node) for rel in files]
    report = os.environ.get("PIG_GLTF_REPORT")
    if report:
        Path(report).write_text(json.dumps({"tool": "gltf-validate", "files": results}, indent=2) + "\n",
                                encoding="utf-8")
    out = []
    for r in results:
        if r["errors"] is None:
            out.append(finding("error", f"validator did not run: {r.get('stderr', 'no output')}", r["path"]))
        elif r["errors"] or r["exit"]:
            out.append(finding("error", f"glTF-Validator: {r['errors']} error(s)", r["path"]))
    if not out:
        out.append(finding("info", f"{len(results)} glTF file(s), 0 errors"))
    return out
