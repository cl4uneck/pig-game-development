#!/usr/bin/env python3
"""Find hardcoded player text at explicit C# output points and in UXML.

Usage: python3.12 -B tools/loc/hardcoded_scan.py [PATH ...] [--loc DIR] [--json]
Default input: game/Assets. Exit: 0 clean, 1 findings, 2 input/usage error.

This is a lexical check, not C# type inference or dataflow analysis. Covered
sinks: text/tooltip/label/placeholder assignments (including object initializers),
SetText's first argument, Label/Button/Toggle/Foldout/GUIContent constructors,
and GUI/GUILayout Label, Box, Button, Toggle, TextField and TextArea calls.
Only literal expressions at those points are checked; indirect variables,
custom wrappers, reflection and serialized scene text need the runtime audit.
Diagnostics, names, selectors and localization APIs outside these sinks are
out of scope. Stable dotted keys follow check_strings.KEY_RE; blank strings
are allowed. Interpolated strings are always text, even if they look like keys.

UXML delegates to tools/ui/lint_uxml.py and retains localization/input errors.
Stylesheet and focus rules stay in the UI gate. Explicit {Binding ...} values
are runtime bindings rather than literal text; input hints follow lint_uxml.
UXML line numbers identify start tags, as in the existing UI lint.
"""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))
from ui import lint_uxml

PROPERTIES = {'text', 'tooltip', 'label', 'placeholder'}
CONSTRUCTORS = {'Label', 'Button', 'Toggle', 'Foldout', 'GUIContent'}
IMGUI = {'Label', 'Box', 'Button', 'Toggle', 'TextField', 'TextArea'}
BINDING = re.compile(r'^\{[Bb]inding\s+[^{}]+\}$')


@dataclass(frozen=True)
class Token:
    value: str
    offset: int
    literal: bool = False
    interpolated: bool = False


def tokens(source):
    """Tokenize strings/comments before punctuation so fake sinks stay inert."""
    result = []
    i = 0
    while i < len(source):
        if source[i].isspace():
            i += 1
            continue
        if source.startswith('//', i):
            end = source.find('\n', i)
            i = len(source) if end < 0 else end
            continue
        if source.startswith('/*', i):
            end = source.find('*/', i + 2)
            if end < 0:
                raise ValueError('unterminated C# comment')
            i = end + 2
            continue
        start = i
        prefix = re.match(r'(?:\$+@?|@\$?)?("{3,}|"|\')', source[i:])
        if prefix:
            opening = prefix[0]
            quote = prefix[1]
            verbatim = '@' in opening
            interpolated = '$' in opening
            i += len(opening)
            content_start = i
            while i < len(source):
                if source.startswith(quote, i):
                    if verbatim and quote == '"' and source.startswith('""', i):
                        i += 2
                        continue
                    value = source[content_start:i]
                    i += len(quote)
                    # Character literals are opaque but never player text strings.
                    result.append(Token(value if quote != "'" else "<char>", start,
                                        quote != "'", interpolated))
                    break
                if len(quote) == 1 and not verbatim and source[i] == '\\':
                    i += 2
                else:
                    i += 1
            else:
                raise ValueError('unterminated C# literal')
            continue
        identifier = re.match(r'@?[A-Za-z_][A-Za-z_0-9]*', source[i:])
        if identifier:
            i += len(identifier[0])
            result.append(Token(identifier[0].lstrip('@'), start))
        else:
            result.append(Token(source[i], i))
            i += 1
    return result


def expression_end(items, start):
    """Stop at this argument/assignment boundary, preserving nested expressions."""
    depth = []
    pairs = {')': '(', ']': '[', '}': '{'}
    for i in range(start, len(items)):
        token = items[i]
        if token.literal:
            continue
        value = token.value
        if not depth and value in {',', ';', ')', ']', '}'}:
            return i
        if value in {'(', '[', '{'}:
            depth.append(value)
        elif value in pairs and depth and depth[-1] == pairs[value]:
            depth.pop()
    return len(items)


def is_constructor(items, index):
    while index >= 2 and items[index - 1].value == '.':
        index -= 2
    return index > 0 and items[index - 1].value == 'new'


def scan_cs(path):
    source = path.read_text(encoding='utf-8-sig')
    items = tokens(source)
    findings = []
    seen = set()
    for i, token in enumerate(items):
        if token.literal:
            continue
        name = token.value
        start = None
        previous = items[i - 1].value if i else ''
        following = items[i + 1].value if i + 1 < len(items) else ''
        if (name in PROPERTIES and following == '='
                and (previous in {'.', '{', ','})):
            # Equality tests and expression-bodied lambdas are not assignments.
            if i + 2 < len(items) and items[i + 2].value not in {'=', '>'}:
                start = i + 2
        elif following == '(':
            if name == 'SetText' and previous == '.':
                start = i + 2
            elif name in CONSTRUCTORS and is_constructor(items, i):
                start = i + 2
            elif (name in IMGUI and i >= 2 and previous == '.'
                  and items[i - 2].value in {'GUI', 'GUILayout'}):
                start = i + 2
                if items[i - 2].value == 'GUI':
                    start = expression_end(items, start) + 1  # Rect argument
                if name == 'Toggle':
                    start = expression_end(items, start) + 1  # bool argument
        if start is None:
            continue
        end = expression_end(items, start)
        # Button(Action) and other callback constructors contain code, not text.
        # Sinks inside a callback are still visited independently by the outer loop.
        if name in CONSTRUCTORS and is_constructor(items, i) and any(
                items[j].value == '=' and items[j + 1].value == '>'
                for j in range(start, max(start, end - 1))):
            continue
        for literal in items[start:end]:
            if (not literal.literal or literal.offset in seen or not literal.value.strip()
                    or (not literal.interpolated and lint_uxml.KEY_RE.fullmatch(literal.value))):
                continue
            seen.add(literal.offset)
            findings.append(dict(file=path.as_posix(),
                                 line=source.count('\n', 0, literal.offset) + 1,
                                 code='hardcoded_text', sink=name, value=literal.value,
                                 message=f'{name}: expected a localization key, got {literal.value!r}'))
    return sorted(findings, key=lambda item: (item['line'], item['file']))


def scan_uxml(path, keys, actions):
    report = lint_uxml.Report()
    lint_uxml.lint(path, keys, actions, report)
    findings = []
    nodes = None
    for item in report.findings:
        if item['code'] not in {'hardcoded_text', 'unknown_loc_key', 'invalid_uxml', 'input_error'}:
            continue
        sink = item['message'].split(':', 1)[0] if item['code'] in {
            'hardcoded_text', 'unknown_loc_key'} else 'UXML'
        # Read values from the same parsed nodes; do not build a parallel XML parser.
        if item['code'] == 'hardcoded_text':
            if nodes is None:
                nodes = lint_uxml.read_uxml(path)
            values = [attrs.get(sink, '').strip() for _, attrs, line in nodes
                      if line == item['line']]
            if any(BINDING.fullmatch(value) and repr(value) in item['message'] for value in values):
                continue
        findings.append({**item, 'sink': sink})
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='*', type=Path)
    parser.add_argument('--loc', type=Path, default=ROOT / 'content/loc')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_intermixed_args(argv)
    findings = []
    files = set()
    for path in args.paths or [ROOT / 'game/Assets']:
        if path.is_dir():
            found = {p for p in path.rglob('*') if p.is_file() and p.suffix.lower() in {'.cs', '.uxml'}}
        else:
            found = {path} if path.is_file() and path.suffix.lower() in {'.cs', '.uxml'} else set()
        if not found:
            findings.append(dict(file=path.as_posix(), line=1, code='input_error',
                                 sink='input', message='no .cs or .uxml files found'))
        files.update(p.resolve() for p in found)
    checked = []
    keys = actions = None
    loc_error = None
    if any(p.suffix.lower() == '.uxml' for p in files):
        try:
            keys = lint_uxml.load_keys(args.loc)
            actions_path = ROOT / 'content/input/actions.json'
            actions = lint_uxml.load_actions(actions_path) if actions_path.is_file() else None
        except (OSError, ValueError, KeyError, TypeError) as error:
            loc_error = str(error)
    for path in sorted(files):
        checked.append(path.as_posix())
        try:
            if path.suffix.lower() == '.cs':
                findings.extend(scan_cs(path))
            elif loc_error:
                raise ValueError(loc_error)
            else:
                findings.extend(scan_uxml(path, keys, actions))
        except (OSError, ValueError) as error:
            findings.append(dict(file=path.as_posix(), line=1, code='input_error',
                                 sink='input', message=str(error)))
    exit_code = 2 if any(f['code'] == 'input_error' for f in findings) else int(bool(findings))
    if args.json:
        print(json.dumps(dict(tool='hardcoded_scan', checked_files=checked,
                              findings=findings, exit_code=exit_code), ensure_ascii=False, indent=2))
    else:
        for item in findings:
            print('{file}:{line}: {code}: {message}'.format(**item))
        print(f'hardcoded_scan: {len(checked)} file(s), {len(findings)} finding(s)')
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
