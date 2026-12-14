#!/usr/bin/env python3
"""Find hardcoded player text at explicit C# output points and in UXML.

Usage: python3.12 -B tools/loc/hardcoded_scan.py [PATH ...] [--loc DIR] [--json]
Default input: game/Assets. Exit: 0 clean, 1 findings, 2 input/usage error.

This is a lexical check, not C# type inference or dataflow analysis. Covered
sinks: text/tooltip/label/placeholder assignments (including object initializers),
SetText's text argument, Label/Button/Toggle/Foldout/GUIContent constructors,
and GUI/GUILayout Label, Box, Button, Toggle, TextField and TextArea calls.
Only literal expressions at those points are checked; indirect variables,
custom wrappers, reflection and serialized scene text need the runtime audit.
Diagnostics, names, selectors and localization APIs outside these sinks are
out of scope. Stable dotted keys follow check_strings.KEY_RE; blank strings
are allowed. Interpolated strings are always text, even if they look like keys.

UXML delegates to tools/ui/lint_uxml.py and retains localization/input errors.
Stylesheet and focus rules stay in the UI gate. Explicit {Binding ...} values
are runtime bindings. Only validated input tokens and whitespace may appear in
an input hint without a localization key.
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
LITERAL_START = re.compile(r'''(?:\$+@?|@\$?)?("{3,}|"|')''')
IDENTIFIER = re.compile(r'@?[A-Za-z_][A-Za-z_0-9]*')
ASSIGNMENT_OR_ARROW = re.compile(r'\+=|==|=>|=')
BRACKET_PAIRS = {')': '(', ']': '[', '}': '{'}


@dataclass(frozen=True)
class Token:
    value: str
    offset: int
    literal: bool = False
    interpolated: bool = False

    @property
    def code(self):
        return '' if self.literal else self.value


def skip_comment(source, start):
    if source.startswith('//', start):
        end = source.find('\n', start)
        return len(source) if end < 0 else end
    if source.startswith('/*', start):
        end = source.find('*/', start + 2)
        if end < 0:
            raise ValueError('unterminated C# comment')
        return end + 2
    return start


def interpolation_end(source, start, braces):
    """Skip an interpolation expression and its optional format suffix."""
    closing = '}' * braces
    depth = []
    i = start
    while i < len(source):
        if not depth and source.startswith(closing, i):
            return i + braces
        after_comment = skip_comment(source, i)
        if after_comment != i:
            i = after_comment
            continue
        opening = LITERAL_START.match(source, i)
        if opening:
            i = literal_end(source, opening) + len(opening[1])
            continue
        char = source[i]
        if char in '([{':
            depth.append(char)
        elif char in BRACKET_PAIRS and depth and depth[-1] == BRACKET_PAIRS[char]:
            depth.pop()
        elif not depth and char == ':':
            if source.startswith('::', i):  # Alias qualifier in a C# expression
                i += 2
                continue
            end = source.find(closing, i + 1)
            if end >= 0:
                return end + braces
            break
        i += 1
    raise ValueError('unterminated C# interpolation')


def literal_end(source, opening):
    quote = opening[1]
    raw = len(quote) >= 3
    verbatim = '@' in opening[0]
    braces = opening[0].count('$')
    i = opening.end()
    while i < len(source):
        if source.startswith(quote, i):
            if verbatim and quote == '"' and source.startswith('""', i):
                i += 2
                continue
            return i
        if not raw and not verbatim and source[i] == '\\':
            i += 2
        elif braces and source[i] == '{':
            if raw:
                end = i + 1
                while end < len(source) and source[end] == '{':
                    end += 1
                i = interpolation_end(source, end, braces) if end - i >= braces else end
            elif source.startswith('{{', i):
                i += 2
            else:
                i = interpolation_end(source, i + 1, braces)
        else:
            i += 1
    raise ValueError('unterminated C# literal')


def tokens(source):
    """Tokenize strings/comments before punctuation so fake sinks stay inert."""
    result = []
    i = 0
    while i < len(source):
        if source[i].isspace():
            i += 1
            continue
        after_comment = skip_comment(source, i)
        if after_comment != i:
            i = after_comment
            continue
        opening = LITERAL_START.match(source, i)
        if opening:
            end = literal_end(source, opening)
            # Character literals are opaque but never player text strings.
            if opening[1] == "'":
                result.append(Token('<char>', i))
            else:
                result.append(Token(source[opening.end():end], i, True, '$' in opening[0]))
            i = end + len(opening[1])
            continue
        identifier = IDENTIFIER.match(source, i)
        operator = ASSIGNMENT_OR_ARROW.match(source, i)
        if identifier:
            result.append(Token(identifier[0].lstrip('@'), i))
            i = identifier.end()
        elif operator:
            result.append(Token(operator[0], i))
            i = operator.end()
        else:
            result.append(Token(source[i], i))
            i += 1
    return result


def expression_end(items, start):
    """Stop at this argument/assignment boundary, preserving nested expressions."""
    depth = []
    for i in range(start, len(items)):
        value = items[i].code
        if not depth and value in {',', ';', ')', ']', '}'}:
            return i
        if value in {'(', '[', '{'}:
            depth.append(value)
        elif value in BRACKET_PAIRS and depth and depth[-1] == BRACKET_PAIRS[value]:
            depth.pop()
    return len(items)


def is_constructor(items, index):
    while index >= 2 and items[index - 1].code == '.':
        index -= 2
    return index > 0 and items[index - 1].code == 'new'


def call_arguments(items, start):
    """Return each argument's optional parameter name and expression tokens."""
    arguments = []
    while start < len(items) and items[start].code != ')':
        end = expression_end(items, start)
        parameter = None
        if start + 1 < end and items[start + 1].code == ':':
            parameter = items[start].code
            start += 2
        arguments.append((parameter, items[start:end]))
        if end == len(items) or items[end].code != ',':
            break
        start = end + 1
    return arguments


def direct_literals(expression):
    """Ignore helper call arguments and indexers in an ambiguous image/tooltip slot."""
    opaque = []
    previous = ''
    for token in expression:
        code = token.code
        if code in {'(', '[', '{'}:
            invocation = code == '(' and (IDENTIFIER.fullmatch(previous) is not None
                                          or previous in {'>', ')', ']'})
            opaque.append((bool(opaque) and opaque[-1]) or invocation or code == '[')
        elif code in BRACKET_PAIRS and opaque:
            opaque.pop()
        elif token.literal and (not opaque or not opaque[-1]):
            yield token
        previous = code


def ui_arguments(items, index):
    name = items[index].code
    previous = items[index - 1].code if index else ''
    owner = items[index - 2].code if index >= 2 and previous == '.' else ''
    constructor = name in CONSTRUCTORS and is_constructor(items, index)
    if name == 'SetText' and previous == '.':
        positions, parameters = {0}, {'text', 'sourceText'}
    elif constructor:
        positions, parameters = {0}, {'text'}
    elif name in IMGUI and owner in {'GUI', 'GUILayout'}:
        positions = {int(owner == 'GUI') + int(name == 'Toggle')}
        parameters = {'text', 'content'}
    else:
        return

    arguments = call_arguments(items, index + 2)
    gui_content = constructor and name == 'GUIContent'
    if gui_content:
        # GUIContent(text|image, tooltip) and GUIContent(text, image, tooltip).
        positions.add(2 if len(arguments) == 3 else 1)
        parameters.add('tooltip')
    for position, (parameter, expression) in enumerate(arguments):
        if parameter is None:
            if position not in positions:
                continue
        elif parameter not in parameters:
            continue
        # Callbacks contain code. The outer loop still visits any sinks inside.
        if constructor and any(token.code == '=>' for token in expression):
            continue
        if gui_content and len(arguments) == 2 and position == 1 and parameter is None:
            yield from direct_literals(expression)
        else:
            yield from expression


def scan_cs(path, keys=None):
    source = path.read_text(encoding='utf-8-sig')
    items = tokens(source)
    findings = []
    seen = set()
    for i, token in enumerate(items):
        name = token.code
        previous = items[i - 1].code if i else ''
        following = items[i + 1].code if i + 1 < len(items) else ''
        if name in PROPERTIES and following in {'=', '+='} and previous in {'.', '{', ','}:
            start = i + 2
            expression = items[start:expression_end(items, start)]
        elif following == '(':
            expression = ui_arguments(items, i)
        else:
            continue
        for literal in expression:
            if not literal.literal or literal.offset in seen or not literal.value.strip():
                continue
            is_key = not literal.interpolated and lint_uxml.KEY_RE.fullmatch(literal.value)
            if is_key and (keys is None or literal.value in keys):
                continue
            seen.add(literal.offset)
            findings.append(dict(file=path.as_posix(),
                                 line=source.count('\n', 0, literal.offset) + 1,
                                 code='missing_key' if is_key else 'hardcoded_text', sink=name, value=literal.value,
                                 message=f'{name}: unknown key {literal.value!r}' if is_key else
                                 f'{name}: expected a localization key, got {literal.value!r}'))
    return sorted(findings, key=lambda item: (item['line'], item['file']))


def scan_uxml(path, keys, actions):
    report = lint_uxml.Report()
    lint_uxml.lint(path, keys, actions, report)
    if any(item['code'] in {'invalid_uxml', 'input_error'} for item in report.findings):
        return [{**item, 'sink': 'UXML'} for item in report.findings
                if item['code'] in {'invalid_uxml', 'input_error'}]

    nodes = lint_uxml.read_uxml(path)
    allowed_bindings = {
        (line, f'{sink}: expected a localization key, got {value!r}')
        for _, attrs, line in nodes
        for sink in lint_uxml.TEXT_ATTRIBUTES
        if BINDING.fullmatch(value := attrs.get(sink, '').strip())
    }
    findings = []
    for item in report.findings:
        if item['code'] not in {'hardcoded_text', 'unknown_loc_key'}:
            continue
        if (item['line'], item['message']) in allowed_bindings:
            continue
        findings.append({**item, 'sink': item['message'].split(':', 1)[0]})

    for _, attrs, line in nodes:
        for sink in lint_uxml.TEXT_ATTRIBUTES:
            value = attrs.get(sink, '').strip()
            if not lint_uxml.is_input_hint(value, actions):
                continue
            remaining = lint_uxml.PH_RE.sub(
                lambda match: '' if lint_uxml.INPUT_RE.fullmatch(match[0]) else match[0], value)
            if remaining.strip():
                findings.append(dict(file=path.as_posix(), line=line, code='hardcoded_text',
                                     sink=sink, message=f'{sink}: expected a localization key, got {value!r}'))
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='*', type=Path)
    parser.add_argument('--loc', type=Path, default=ROOT / 'content/loc')
    parser.add_argument('--coverage', action='store_true', help='also resolve C# keys against --loc')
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
    if args.coverage or any(p.suffix.lower() == '.uxml' for p in files):
        try:
            keys = lint_uxml.load_keys(args.loc)
            actions_path = ROOT / 'content/input/actions.json'
            if not actions_path.is_file():
                actions_path = args.loc / 'actions.json'
            actions = lint_uxml.load_actions(actions_path) if actions_path.is_file() else None
        except (OSError, ValueError, KeyError, TypeError) as error:
            loc_error = str(error)
    for path in sorted(files):
        checked.append(path.as_posix())
        try:
            if loc_error and (args.coverage or path.suffix.lower() == '.uxml'):
                raise ValueError(loc_error)
            if path.suffix.lower() == '.cs':
                findings.extend(scan_cs(path, keys if args.coverage else None))
            else:
                findings.extend(scan_uxml(path, keys, actions))
        except (OSError, ValueError) as error:
            findings.append(dict(file=path.as_posix(), line=1, code='input_error',
                                 sink='input', message=str(error)))
    exit_code = 2 if any(f['code'] == 'input_error' for f in findings) else int(bool(findings))
    if args.json:
        print(json.dumps(dict(tool='hardcoded_scan', checked_files=checked,
                              findings=findings, exit_code=exit_code), ensure_ascii=True, indent=2))
    else:
        for item in findings:
            print('{file}:{line}: {code}: {message}'.format(**item))
        print(f'hardcoded_scan: {len(checked)} file(s), {len(findings)} finding(s)')
    return exit_code


if __name__ == '__main__':
    sys.stdout.reconfigure(errors='backslashreplace')
    sys.exit(main())
