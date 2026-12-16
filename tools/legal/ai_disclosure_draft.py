#!/usr/bin/env python3
"""Build a Steam AI-disclosure draft (Pre-Generated) from assets/provenance.jsonl (ADR-005).

Only records with ai_generated=true are listed; nothing is invented. Exit codes:
0 draft built, 1 validation errors (missing tool/license, denied or forbidden tool), 2 bad input.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_PROVENANCE = REPO / "assets" / "provenance.jsonl"
DEFAULT_ALLOWLIST = REPO / "assets" / "licenses" / "allowlist.json"

CATEGORY_BY_EXT = {
    "model_3d": {".glb", ".gltf", ".fbx", ".obj", ".blend"},
    "image_texture": {".png", ".jpg", ".jpeg", ".tga", ".webp", ".exr"},
    "audio": {".wav", ".ogg", ".mp3", ".flac"},
    "video": {".mp4", ".mov", ".webm", ".mkv"},
    "code_data": {".py", ".json", ".cs", ".shader", ".csv"},
}
CATEGORY_ORDER = ["model_3d", "image_texture", "audio", "video", "code_data", "other"]

# ADR-005: FLUX.1 [dev] is non-commercial and forbidden; [schnell] (Apache-2.0) is allowed.
FORBIDDEN_TOOLS = (
    ("FLUX.1 [dev]", re.compile(r"flux[^a-z0-9]*(?:1[^a-z0-9]*)?\[?\s*dev\b", re.I)),
)
STABILITY_RE = re.compile(r"stability|stable[\s-]*(?:fast|diffusion|3d)|sf3d", re.I)
STABILITY_CREDIT = "Powered by Stability AI"


class InputError(ValueError):
    """Missing or malformed input file."""


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def load_provenance(path: Path) -> list[tuple[int, dict]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"cannot read provenance {path}: {exc}") from exc
    rows = []
    for no, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise InputError(f"provenance:{no}: invalid JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise InputError(f"provenance:{no}: record must be an object")
        rows.append((no, obj))
    return rows


def load_verdicts(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {e["id"]: e["verdict"] for e in data["licenses"]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InputError(f"cannot read allowlist {path}: {exc}") from exc


def categorize(path: str) -> str:
    ext = Path(path).suffix.lower()
    for cat, exts in CATEGORY_BY_EXT.items():
        if ext in exts:
            return cat
    return "other"


def build_draft(rows: list[tuple[int, dict]], verdicts: dict[str, str]) -> tuple[dict, list[dict]]:
    errors: list[dict] = []
    groups: dict[str, list[dict]] = defaultdict(list)
    tools: dict[str, dict] = {}
    stability = False
    for no, rec in rows:
        if rec.get("ai_generated") is not True:
            continue
        path = rec.get("path")
        tool, lic = rec.get("tool"), rec.get("license")

        def err(code: str, reason: str) -> None:
            errors.append({"line": no, "path": path, "error": code, "reason": reason})

        if not _nonempty(path):
            err("missing_path", "ai_generated record has no path")
            continue
        if not _nonempty(tool):
            err("missing_tool", "ai_generated record has no tool/model")
        if not _nonempty(lic):
            err("missing_license", "ai_generated record has no license")
        elif lic not in verdicts:
            err("unknown_license", f"license {lic!r} is not in the allowlist")
        elif verdicts[lic] == "denied":
            err("denied_license", f"license {lic!r} is denied")
        if _nonempty(tool):
            for name, rx in FORBIDDEN_TOOLS:
                if rx.search(tool):
                    err("forbidden_tool", f"tool {tool!r} matches forbidden {name}")
        if not (_nonempty(tool) and _nonempty(lic)):
            continue
        if STABILITY_RE.search(tool) or "stability" in lic.lower():
            stability = True
        groups[categorize(path)].append(
            {"path": path, "tool": tool, "tool_version": rec.get("tool_version"),
             "model_hash": rec.get("model_hash"), "license": lic}
        )
        entry = tools.setdefault(
            tool, {"tool": tool, "versions": set(), "licenses": set(), "assets": 0})
        if rec.get("tool_version"):
            entry["versions"].add(str(rec["tool_version"]))
        entry["licenses"].add(lic)
        entry["assets"] += 1
    categories = []
    for cat in CATEGORY_ORDER:
        if cat in groups:
            items = sorted(groups[cat], key=lambda r: r["path"])
            categories.append({"category": cat, "count": len(items), "assets": items})
    draft = {
        "disclosure_type": "Pre-Generated",
        "total_ai_assets": sum(c["count"] for c in categories),
        "categories": categories,
        "tools": [
            {"tool": t["tool"], "versions": sorted(t["versions"]),
             "licenses": sorted(t["licenses"]), "assets": t["assets"]}
            for _, t in sorted(tools.items())
        ],
        "required_credits": [STABILITY_CREDIT] if stability else [],
    }
    return draft, errors


def render_markdown(draft: dict) -> str:
    out = [
        "# Steam AI disclosure draft",
        "",
        f"Disclosure type: {draft['disclosure_type']}",
        f"AI-generated assets: {draft['total_ai_assets']}",
        "",
        "## Tools and models",
    ]
    if not draft["tools"]:
        out.append("- (none)")
    for t in draft["tools"]:
        ver = f" {', '.join(t['versions'])}" if t["versions"] else ""
        out.append(f"- {t['tool']}{ver} - licenses: {', '.join(t['licenses'])} - {t['assets']} asset(s)")
    for c in draft["categories"]:
        out += ["", f"## {c['category']} ({c['count']})"]
        out += [f"- `{a['path']}` - {a['tool']} ({a['license']})" for a in c["assets"]]
    if draft["required_credits"]:
        out += ["", "## Required credits"] + [f"- {x}" for x in draft["required_credits"]]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--provenance", type=Path, default=DEFAULT_PROVENANCE)
    ap.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST)
    ap.add_argument("--format", choices=("md", "json"), default="md")
    ap.add_argument("--output", type=Path, help="write draft here instead of stdout")
    args = ap.parse_args(argv)
    try:
        rows = load_provenance(args.provenance)
        verdicts = load_verdicts(args.allowlist)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    draft, errors = build_draft(rows, verdicts)
    if errors:
        for e in errors:
            print(f"error: provenance:{e['line']} {e['path']}: {e['error']}: {e['reason']}", file=sys.stderr)
        return 1
    text = json.dumps(draft, indent=2, sort_keys=True) + "\n" if args.format == "json" else render_markdown(draft)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
