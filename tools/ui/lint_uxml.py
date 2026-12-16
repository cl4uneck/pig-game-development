#!/usr/bin/env python3
"""Lint localization keys, stylesheet references and focus names in UXML."""

import sys

sys.dont_write_bytecode = True

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.parsers import expat

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))
from loc.check_strings import ACTION_RE, INPUT_RE, KEY_RE, LITERAL_RES, PH_RE, load_actions

TEXT_ATTRIBUTES = ("text", "label", "tooltip", "placeholder")
INTERACTIVE = frozenset("""
Button RepeatButton Toggle RadioButton RadioButtonGroup TextField
IntegerField LongField FloatField DoubleField Slider SliderInt MinMaxSlider
DropdownField PopupField EnumField EnumFlagsField Foldout Scroller ScrollView
ListView MultiColumnListView TreeView MultiColumnTreeView Tab TabView
BoundsField BoundsIntField RectField RectIntField Vector2Field Vector2IntField
Vector3Field Vector3IntField Vector4Field ColorField CurveField GradientField
ObjectField MaskField LayerField LayerMaskField Hash128Field TagField
""".split())
ERROR_CODES = (
    "hardcoded_text", "unknown_loc_key", "missing_uss_class", "missing_stylesheet",
    "empty_name", "duplicate_name", "invalid_uxml", "input_error",
)
CSS_STRING = r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''
CSS_COMMENT = re.compile(rf"{CSS_STRING}|/\*.*?\*/", re.DOTALL)
CSS_BOUNDARY = re.compile(rf"{CSS_STRING}|[{{}};]", re.DOTALL)
CSS_CLASS = re.compile(r"\.([a-zA-Z_-][a-zA-Z0-9_-]*)")
CSS_IMPORT = re.compile(
    r"""@import\s+(?:url\(\s*(?:"([^"]*)"|'([^']*)'|([^'"\s)]+))\s*\)|"([^"]*)"|'([^']*)')"""
)


def load_keys(directory):
    paths = sorted(
        path for path in directory.glob("*.csv")
        if path.is_file() and path.name != "glossary.csv" and not path.name.endswith(".pseudo.csv")
    )
    if not paths:
        raise ValueError(f"No localization CSV tables found in {directory.as_posix()}")
    keys = set()
    for path in paths:
        try:
            with path.open(encoding="utf-8-sig", newline="") as source:
                rows = csv.DictReader(source, strict=True)
                if "key" not in (rows.fieldnames or []):
                    raise ValueError("missing key column")
                keys.update((row.get("key") or "").strip() for row in rows)
        except (OSError, ValueError, csv.Error) as error:
            raise ValueError(f"{path.as_posix()}: {error}") from error
    return keys


def is_input_hint(value, actions):
    visible_text = PH_RE.sub(" ", value)
    tokens = [token for token in PH_RE.findall(value) if token.startswith("{input:")]
    if not tokens or "{input:" in visible_text:
        return False
    for token in tokens:
        match = INPUT_RE.fullmatch(token)
        if not match:
            return False
        action = match.group(1)
        if not ACTION_RE.fullmatch(action) or (actions is not None and action not in actions):
            return False
    return not any(pattern.search(visible_text) for pattern in LITERAL_RES)


def read_uxml(path):
    # Expat exposes the line of each start tag, including tags with multiline attributes.
    parser = expat.ParserCreate(namespace_separator=" ")
    nodes = []

    def start_element(tag, attributes):
        nodes.append((tag.rsplit(" ", 1)[-1], attributes, parser.CurrentLineNumber))

    parser.StartElementHandler = start_element
    with path.open("rb") as source:
        parser.ParseFile(source)
    return nodes


def stylesheet_path(source, reference):
    url = urlsplit(reference.strip())
    if url.scheme and (url.scheme != "project" or url.netloc != "database"):
        raise ValueError("expected a local USS path")
    asset = unquote(url.path)
    if url.scheme or asset.startswith(("/Assets/", "/Packages/", "Assets/", "Packages/")):
        asset = asset.lstrip("/")
        if asset.startswith(("Assets/", "Packages/")):
            return ROOT / "game" / asset
    elif not url.netloc and asset and not Path(asset).anchor:
        return source.parent / asset
    raise ValueError("expected a local USS path")


def parse_stylesheet(text):
    # Preserve comment line breaks for import diagnostics and ignore delimiters in quotes.
    text = CSS_COMMENT.sub(
        lambda match: re.sub(r"[^\n]", " ", match[0]) if match[0].startswith("/*") else match[0],
        text,
    )
    classes = set()
    imports = []
    depth = 0
    start = 0
    for marker in CSS_BOUNDARY.finditer(text):
        token = marker[0]
        if token == "{":
            if depth == 0:
                selector = re.sub(CSS_STRING, "", text[start:marker.start()])
                classes.update(CSS_CLASS.findall(selector))
            depth += 1
        elif token == "}" and depth:
            depth -= 1
            if depth == 0:
                start = marker.end()
        elif token == ";" and depth == 0:
            statement = text[start:marker.start()]
            match = CSS_IMPORT.fullmatch(statement.strip())
            if match:
                reference = next(group for group in match.groups() if group is not None)
                line = text.count("\n", 0, start + len(statement) - len(statement.lstrip())) + 1
                imports.append((reference, line))
            start = marker.end()
    return classes, imports


class Report:
    def __init__(self):
        self.files = set()
        self.findings = []

    def add(self, path, line, code, message):
        self.findings.append(dict(file=path.as_posix(), line=line, code=code, message=message))

    def output(self, as_json):
        counts = Counter(finding["code"] for finding in self.findings)
        if as_json:
            print(json.dumps({
                "tool": "lint_uxml",
                "counts": {code: counts[code] for code in ERROR_CODES},
                "checked_files": sorted(path.as_posix() for path in self.files),
                "findings": self.findings,
            }, indent=2))
        else:
            for finding in self.findings:
                print("{file}:{line}: {code}: {message}".format(**finding))
            print(f"lint_uxml: {len(self.files)} file(s) checked, {len(self.findings)} error(s)")


def collect_classes(source, reference, line, report, loaded, classes):
    try:
        path = stylesheet_path(source, reference).resolve()
        if path.suffix.lower() != ".uss":
            raise ValueError("expected a .uss file")
        if path in loaded:
            return
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError, RuntimeError) as error:
        detail = error.strerror if isinstance(error, OSError) else str(error)
        report.add(source, line, "missing_stylesheet", f"cannot load stylesheet {reference!r} ({detail})")
        return
    loaded.add(path)
    display = path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path
    report.files.add(display)
    declared, imports = parse_stylesheet(text)
    classes.update(declared)
    for imported, import_line in imports:
        collect_classes(display, imported, import_line, report, loaded, classes)


def lint(path, keys, actions, report):
    report.files.add(path)
    try:
        nodes = read_uxml(path)
    except expat.ExpatError as error:
        report.add(path, error.lineno, "invalid_uxml", str(error))
        return
    except OSError as error:
        report.add(path, 1, "input_error", str(error))
        return

    classes = set()
    loaded = set()
    for tag, attributes, line in nodes:
        if tag == "Style":
            collect_classes(path, attributes.get("src", ""), line, report, loaded, classes)

    names = {}
    for tag, attributes, line in nodes:
        for attribute in TEXT_ATTRIBUTES:
            value = attributes.get(attribute, "").strip()
            if not value:
                continue
            if KEY_RE.fullmatch(value):
                if value not in keys:
                    report.add(path, line, "unknown_loc_key", f"{attribute}: key {value!r} is absent from localization")
            elif not is_input_hint(value, actions):
                report.add(path, line, "hardcoded_text", f"{attribute}: expected a localization key, got {value!r}")

        for name in dict.fromkeys(attributes.get("class", "").split()):
            if name not in classes:
                report.add(path, line, "missing_uss_class", f"class {name!r} is absent from linked stylesheets")

        name = attributes.get("name", "").strip()
        if name:
            if name in names:
                report.add(path, line, "duplicate_name", f"name {name!r} first appears at line {names[name]}")
            else:
                names[name] = line
        elif (attributes["focusable"].strip().lower() == "true"
              if "focusable" in attributes else tag in INTERACTIVE):
            report.add(path, line, "empty_name", f"focusable {tag} needs a non-empty name")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("uxml", nargs="?", type=Path, default=ROOT / "game/Assets/UI",
                        help="UXML file or directory to scan recursively (default: game/Assets/UI)")
    parser.add_argument("--loc", type=Path, default=ROOT / "content/loc",
                        help="localization CSV directory (default: content/loc)")
    parser.add_argument("--json", action="store_true", help="write a JSON report to stdout")
    args = parser.parse_args()
    report = Report()
    input_path = args.uxml
    if input_path.is_dir():
        files = sorted(path for path in input_path.rglob("*.uxml") if path.is_file())
    else:
        files = [input_path] if input_path.suffix == ".uxml" and input_path.is_file() else []
    if not files:
        report.add(input_path, 1, "input_error", "no .uxml files found")
    else:
        actions_path = ROOT / "content/input/actions.json"
        try:
            keys = load_keys(args.loc)
        except (OSError, ValueError) as error:
            report.add(args.loc, 1, "input_error", str(error))
        else:
            try:
                actions = load_actions(actions_path) if actions_path.is_file() else None
            except (OSError, ValueError, KeyError, TypeError) as error:
                report.add(actions_path, 1, "input_error", str(error))
            else:
                for path in files:
                    lint(path, keys, actions, report)
    report.output(args.json)
    if any(finding["code"] == "input_error" for finding in report.findings):
        return 2
    return int(bool(report.findings))


if __name__ == "__main__":
    sys.exit(main())
