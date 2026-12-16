"""Validate the M2 corpus and export a deterministic pre-Unity projection.

Run from the repo root. Resolve {input:action} with the active device before
Smart formatting. The cutscene references the 2.7 timeline, never a second
copy of its timing data. This tool does not edit Unity assets.
"""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import subprocess
import sys
import unicodedata

from check_strings import PLURAL_COLS, placeholders


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write("\n")


def project(row):
    plural = any((row.get(field) or "").strip() for field in PLURAL_COLS)
    result = {"key": row["key"].strip(), "status": row.get("status", "draft")}
    for lang, forms in (("en", ("one", "other")), ("ru", ("one", "few", "many", "other"))):
        if plural:
            values = [row[lang + "_" + form] for form in forms]
            if any("|" in value for value in values):
                raise ValueError(f"{result['key']}: unescaped plural separator")
            text = "{n:plural:" + "|".join(values) + "}"
        else:
            text = row[lang]
        result[lang] = unicodedata.normalize("NFC", text)
    result["smart_string"] = plural or any(
        not token.startswith("{input:") for token in placeholders(result["en"]))
    return result


def references(node):
    if isinstance(node, list):
        for child in node:
            yield from references(child)
    elif isinstance(node, dict):
        for field, value in node.items():
            if field == "textKeys":
                if not isinstance(value, list):
                    raise ValueError("textKeys must be an array")
                yield from value
            elif field in ("nameKey", "descKey", "textKey"):
                yield value
            else:
                yield from references(value)


def check_content(content, records, errors):
    def require(path, key):
        if key not in records:
            errors.append(dict(code="missing_key", file=str(path), key=key, severity="error"))

    for folder in ("data", "narrative"):
        for path in sorted((content / folder).rglob("*.json")):
            for key in references(json.loads(path.read_text(encoding="utf-8"))):
                require(path, key)

    spec_path = content / "loc/electric_fence.cutscene.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    clips = {}
    for path in sorted((content / "deathclips").glob("*.json")):
        clip = json.loads(path.read_text(encoding="utf-8"))
        clips[clip["id"]] = clip
        for step in clip["steps"]:
            if step["type"] in ("tag", "card", "caption"):
                require(path, step["key"])
    clip = clips.get(spec["clip"])
    if not clip:
        errors.append(dict(code="missing_clip", file=str(spec_path), severity="error"))
        return
    steps = [s for s in clip["steps"] if s["type"] in ("tag", "card")]
    if not (spec["player"] == "DeathClipSequencePlayer" and
            spec["format"] == clip["schema"] == "deathclip.v1" and
            spec["lateJoin"] == "in_world_only" and spec["skip"] == "local_only" and
            clip["skippable"] is True and 2 <= clip["duration_s"] <= 4 and
            clip["coop_visibility"] == "victim_fullscreen_others_inworld" and
            [s["type"] for s in steps] == ["tag", "card"] and
            spec["captions"] == {s["type"]: s["key"] for s in steps}):
        errors.append(dict(code="clip_mismatch", file=str(spec_path), severity="error"))
    for key in spec["captions"].values():
        require(spec_path, key)
        if key in records and any(sorted(placeholders(records[key][lang])) !=
                                  sorted("{" + p + "}" for p in spec["parameters"])
                                  for lang in ("en", "ru")):
            errors.append(dict(code="clip_parameters", file=str(spec_path), key=key, severity="error"))
    return {**spec, "sequence": clip}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--content", type=Path, default=Path("content"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--baseline-ref")
    parser.add_argument("--pseudo-out")
    args = parser.parse_args()
    loc = args.content / "loc"
    actions = args.content / "input/actions.json"
    if not actions.exists():
        actions = loc / "actions.json"
    glossary = args.content / "glossary.csv"
    if not glossary.exists():
        glossary = loc / "glossary.csv"
    if not actions.is_file() or not glossary.is_file():
        raise ValueError("missing actions.json or glossary.csv")
    cmd = [sys.executable, "-X", "utf8", Path(__file__).with_name("check_strings.py"),
           loc, "--actions", actions, "--glossary", glossary]
    if args.baseline_ref is not None:
        cmd.extend(["--baseline-ref", args.baseline_ref])
    if args.pseudo_out:
        cmd.extend(["--pseudo-out", args.pseudo_out])
    run = subprocess.run(cmd, stdout=subprocess.PIPE, encoding="utf-8")
    report = json.loads(run.stdout)
    if run.returncode:
        if args.report:
            save(args.report, report)
        print(run.stdout)
        return run.returncode
    findings = report["findings"]
    for item in findings:
        if item["code"] in ("no_baseline", "plural_missing_other"):
            item["severity"] = "error"
    records = {}
    scene = None
    if not any(item["severity"] == "error" for item in findings):
        for table in report["files"]:
            with open(table["file"], encoding="utf-8", newline="") as source:
                for row in csv.DictReader(source, strict=True):
                    record = project(row)
                    records[record["key"]] = record
        if not records:
            raise ValueError("empty corpus")
        scene = check_content(args.content, records, findings)
    summary = report["summary"]
    summary["errors"] = sum(item["severity"] == "error" for item in findings)
    summary["warnings"] = sum(item["severity"] == "warning" for item in findings)
    summary["codes"] = dict(Counter(item["code"] for item in findings))
    report["status"] = "fail" if summary["errors"] else "pass"
    if scene is not None and not summary["errors"]:
        save(args.out, dict(fields=["en", "ru", "smart_string", "status"],
                            records=[records[k] for k in sorted(records)], cutscene=scene))
    if args.report:
        save(args.report, report)
    print(json.dumps(dict(summary=summary, findings=findings), ensure_ascii=True))
    return int(bool(summary["errors"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, KeyError, csv.Error) as exc:
        print(f"Import error: {exc}", file=sys.stderr)
        sys.exit(2)
