#!/usr/bin/env python3
"""Check Unity package license records and assemble build notices offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
NOTICES = "THIRD_PARTY_NOTICES.md"


def read_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return require_object(data, str(path))


def require_object(data: object, label: str) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"{label}: expected a JSON object")
    return data


def nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def collect_embedded_packages(packages_dir: Path) -> dict[str, str]:
    """Read name and version from immediate subdirectories containing package.json."""
    embedded: dict[str, str] = {}
    for entry in sorted(packages_dir.iterdir()):
        if not entry.is_dir():
            continue
        package_json = entry / "package.json"
        if not package_json.is_file():
            continue
        data = read_object(package_json)
        name = data.get("name")
        if not nonempty_text(name):
            raise ValueError(f"{package_json}: expected a nonempty name")
        version = data.get("version")
        if not nonempty_text(version):
            raise ValueError(f"{package_json}: expected a nonempty version")
        if name in embedded:
            raise ValueError(f"{package_json}: duplicate embedded package {name}")
        embedded[name] = version
    return embedded


def collect_packages(manifest: Path, lock_file: Path) -> list[dict]:
    direct = require_object(read_object(manifest).get("dependencies"), f"{manifest}: dependencies")
    locked = require_object(read_object(lock_file).get("dependencies"), f"{lock_file}: dependencies")
    embedded = collect_embedded_packages(manifest.parent)

    packages = []
    for name in sorted(direct.keys() | locked.keys() | embedded.keys()):
        requested = direct.get(name)
        if name in direct and not nonempty_text(requested):
            raise ValueError(f"{manifest}: {name}: expected a nonempty version")

        version, source = requested, "manifest"
        if name in locked:
            entry = require_object(locked[name], f"{lock_file}: {name}")
            version = entry.get("version")
            if not nonempty_text(version):
                raise ValueError(f"{lock_file}: {name}: expected a nonempty version")
            source = entry.get("source", "lock")
            if not nonempty_text(source):
                raise ValueError(f"{lock_file}: {name}: expected a nonempty source")

        if name in embedded:
            version = embedded[name]
            source = "embedded"

        packages.append({"name": name, "version": version, "source": source, "direct": name in direct})
    return packages


def check_licenses(packages: list[dict], records: dict) -> tuple[list[str], list[str]]:
    errors = []
    sections = []
    for package in packages:
        name, version = package["name"], package["version"]
        label = f"{name}@{version}"
        versions = require_object(records.get(name, {}), f"license records for {name}")
        record = require_object(versions.get(version, {}), f"license record for {label}")
        license_name, notice = record.get("license"), record.get("notice")
        if not nonempty_text(license_name) or not nonempty_text(notice):
            package["license"] = None
            errors.append(f"{label}: missing confirmed license or notice text")
            continue
        package["license"] = license_name.strip()
        sections.append(f"### {label}\n\nLicense: {package['license']}\n\n{notice.strip()}")
    return errors, sections


def ships_font(output_dir: Path, font_path: str, digest: str) -> bool:
    """Match loose files by their actual bytes, including renamed copies."""
    registered_name = Path(font_path).name.casefold()
    found = False
    for path in output_dir.rglob("*"):
        named = path.name.casefold() == registered_name
        if (found and not named) or not path.is_file():
            continue
        # Stream large build files. An LFS pointer's declared oid is not proof
        # that the build contains the font. Still check every named copy.
        with path.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() == digest:
                found = True
            elif named:
                raise ValueError(f"{path}: shipped font differs from the registered file")
    return found


def font_license(output_dir: Path) -> str:
    """Include the registered terms only when the registered font is shipped."""
    registry = REPO / "assets/provenance.jsonl"
    records = [json.loads(line) for line in registry.read_text(encoding="utf-8").splitlines() if line.strip()]
    font_path = "assets/fonts/ofl/SourceSans3-Regular.ttf"
    license_path = "assets/fonts/ofl/OFL.txt"
    font = next((record for record in records if record.get("path") == font_path), None)
    if not font or not nonempty_text(font.get("sha256")):
        raise ValueError(f"{font_path}: missing font provenance record or digest")
    if not ships_font(output_dir, font_path, font["sha256"]):
        return ""
    license_record = next((record for record in records if record.get("path") == license_path), None)
    terms_digest = font.get("terms_snapshot_sha256")
    if not nonempty_text(terms_digest) or not license_record or terms_digest != license_record.get("sha256"):
        raise ValueError(f"{license_path}: missing or inconsistent license provenance record")
    content = (REPO / license_path).read_bytes()
    if not content.strip() or hashlib.sha256(content).hexdigest() != terms_digest:
        raise ValueError(f"{license_path}: missing or modified registered license text")
    return content.decode("utf-8").rstrip("\n")


def write_notices(
    output: Path, asset_notices: Path, sections: list[str], *, asset_required: bool, font_terms: str = ""
) -> None:
    if asset_notices.resolve() == output.resolve():
        raise ValueError(f"{output}: asset notices and build output must use different paths")

    try:
        assets = asset_notices.read_text(encoding="utf-8").rstrip("\n")
    except FileNotFoundError:
        if asset_required:
            raise
        assets = ""
    document = [assets or "# Third-party notices", "## Unity package notices"]
    document.extend(sections or ["No Unity packages."])
    if font_terms:
        document.extend(["## Source Sans 3 license", font_terms])

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=output.parent, delete=False
    ) as handle:
        temporary = Path(handle.name)
        try:
            handle.write("\n\n".join(document) + "\n")
            handle.close()
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            'License JSON format: {"package-name": {"resolved-version": '
            '{"license": "identifier", "notice": "reviewed notice text"}}}. '
            "Add records only after confirming the terms for that package and version. "
            "Lock entries supply resolved versions and sources, including builtin. "
            "Embedded packages in manifest directory supply their own package.json name and version. "
            "Manifest-only packages use the manifest version. Source Sans 3 is detected by SHA-256 "
            "as a standalone file in the output tree. Packed Unity assets are not inspected. "
            "The report is JSON on stdout."
        ),
    )
    parser.add_argument("--manifest", type=Path, default=REPO / "game" / "Packages" / "manifest.json",
                        help="Unity manifest.json (default: game/Packages/manifest.json)")
    parser.add_argument("--lock", type=Path, help="Unity packages-lock.json (default: beside the manifest)")
    parser.add_argument("--licenses", type=Path, required=True, help="JSON file of confirmed license records")
    parser.add_argument("--asset-notices", type=Path, help=f"asset notices input (default: repo {NOTICES}, if present)")
    parser.add_argument("--output-dir", type=Path, required=True, help=f"build directory for {NOTICES}")
    args = parser.parse_args(argv)

    packages = []
    errors = []
    try:
        packages = collect_packages(args.manifest, args.lock or args.manifest.with_name("packages-lock.json"))
        errors, sections = check_licenses(packages, read_object(args.licenses))
        if not errors:
            write_notices(
                args.output_dir / NOTICES, args.asset_notices or REPO / NOTICES, sections,
                asset_required=args.asset_notices is not None, font_terms=font_license(args.output_dir),
            )
    except (OSError, ValueError) as exc:
        errors.append(str(exc))

    print(json.dumps({"ok": not errors, "packages": packages, "errors": errors}, ensure_ascii=True, indent=2))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
