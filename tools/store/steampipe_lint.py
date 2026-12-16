#!/usr/bin/env python3
"""Offline synthetic SteamPipe template linter. Never invokes Steam/steamcmd.

Usage: python3.12 -B tools/store/steampipe_lint.py ROOT RELEASE_CARD.json
ROOT is the tree to inspect (including untracked files); card is relative to ROOT.
Scans all VDF templates and the UTF-8 JSON card, not arbitrary source/binary files.
.git metadata is excluded. Symlinks are rejected rather than followed.

Card: nonempty strings AppID, buildId, source_sha, tag, gameVersion,
contentVersion, protocolVersion, closed_branch, public_branch, rollback_version,
rollback_build_id, save_compat_notes. AppID must be <PLACEHOLDER_APP_ID>.
closed_branch_run: {branch, buildId, source_sha, status: "PASS", url: "https://..."}
must match the card. Public branches are default/public. Other SetLive values
must match closed_branch; this contract does not prescribe platform/depot names.
VDF subset: quoted strings, braces, // and /* */ comments; escaped quote and
backslash only. Keys are case insensitive and duplicates are rejected per object.

stdout is deterministic ASCII-escaped JSON, safe for CP1251 consoles. Diagnostics
contain relative filenames, line numbers and fixed codes, never input values or
exception text. Exit 0 PASS, 1 FAIL (policy), 2 ERROR (usage, IO, syntax).
This is a local policy check, not a general-purpose secret scanner.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
from urllib.parse import urlsplit

# Scan both raw comments and decoded values. Never include a match in output.
SECRET = re.compile(
    r"(?:/Users/|/home/|(?<![A-Za-z])[A-Za-z]:[\\/])|SYNTHETIC_DUMMY_NOT_A_SECRET|config\.vdf|gh[pousr]_[A-Za-z0-9_]{16,}|"
    r"github_pat_[A-Za-z0-9_]{16,}|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----|"
    r"\b(?:password|passwd|steam[_ -]?guard|access[_ -]?token|refresh[_ -]?token|"
    r"api[_ -]?key|client[_ -]?secret|secret|token|authorization)\b", re.I)
PLACEHOLDER = re.compile(r"<PLACEHOLDER_DEPOT_[A-Z0-9_]+>\Z")
REQUIRED = ("AppID", "buildId", "source_sha", "tag", "gameVersion", "contentVersion",
            "protocolVersion", "closed_branch", "public_branch", "rollback_version",
            "rollback_build_id", "save_compat_notes")
PATH_KEYS = {"contentroot", "buildoutput", "localpath", "depotpath"}


class ParseError(ValueError):
    def __init__(self, line=1):
        self.line = line


def parse_vdf(text):
    """Return nested case-folded dicts; reject unsupported or ambiguous syntax."""
    tokens = []
    i, line = 0, 1
    while i < len(text):
        c = text[i]
        if c.isspace():
            line += c == '\n'
            i += 1
        elif text.startswith('//', i):
            end = text.find('\n', i)
            i = len(text) if end < 0 else end
        elif text.startswith('/*', i):
            end = text.find('*/', i + 2)
            if end < 0:
                raise ParseError(line)
            line += text[i:end + 2].count('\n')
            i = end + 2
        elif c in '{}':
            tokens.append((c, c, line))
            i += 1
        elif c == '"':
            start, value = line, []
            i += 1
            while i < len(text) and text[i] != '"':
                c = text[i]
                if ord(c) < 32:
                    raise ParseError(line)
                if c == '\\':
                    i += 1
                    if i >= len(text) or text[i] not in '\\"':
                        raise ParseError(line)
                    c = text[i]
                value.append(c)
                i += 1
            if i >= len(text):
                raise ParseError(start)
            tokens.append(('str', ''.join(value), start))
            i += 1
        else:
            raise ParseError(line)
    pos = 0

    def obj(nested=False, depth=0):
        nonlocal pos
        if depth > 64:
            raise ParseError()
        result = {}
        while pos < len(tokens):
            kind, key, loc = tokens[pos]
            if kind == '}' and nested:
                pos += 1
                return result
            if kind != 'str' or key.casefold() in result:
                raise ParseError(loc)
            pos += 1
            if pos >= len(tokens):
                raise ParseError(loc)
            kind, value, loc = tokens[pos]
            pos += 1
            if kind == '{':
                value = obj(True, depth + 1)
            elif kind != 'str':
                raise ParseError(loc)
            result[key.casefold()] = value
        if nested:
            raise ParseError(line)
        return result
    return obj()


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ParseError()
        result[key] = value
    return result


def _bad_constant(value):
    raise ParseError()


def _relative(value):
    if not isinstance(value, str) or not value.strip():
        return False
    p = value.replace('\\', '/')
    return (not p.startswith(('/', '~')) and not re.search(r'[:%$\x00-\x1f]', p)
            and '..' not in PurePosixPath(p).parts)


def _strings(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, str):
        yield value


def lint_package(root, release_card):
    """Inspect a package; all failures have sanitized file/line/code diagnostics."""
    findings, errors = [], []
    texts, vdfs = {}, {}

    def add(file, code, line=1, error=False):
        # Redact credential-like filename components too.
        safe = '/'.join('[redacted]' if SECRET.search(p) and p.lower() != 'config.vdf'
                        else p for p in str(file).split('/'))
        item = {"file": safe, "line": line, "code": code}
        if item not in (errors if error else findings):
            (errors if error else findings).append(item)

    def field_line(file, key):
        for num, raw in enumerate(texts.get(file, '').splitlines(), 1):
            if re.search(r'"' + re.escape(key) + r'"', raw, re.I):
                return num
        return 1

    root = Path(root)
    if root.is_symlink() or not root.is_dir() or not _relative(str(release_card)):
        add('.', 'input', error=True)
    else:
        card_name = Path(release_card).as_posix()
        card_name = str(PurePosixPath(card_name))
        paths = []

        def walk_error(exc):
            add('.', 'io', error=True)

        for directory, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
            dirs.sort()
            files.sort()
            for name in dirs[:]:
                p = Path(directory) / name
                if p.is_symlink():
                    add(p.relative_to(root).as_posix(), 'symlink', error=True)
                    dirs.remove(name)
                elif name == '.git':
                    dirs.remove(name)
            for name in files:
                p = Path(directory) / name
                rel = p.relative_to(root).as_posix()
                if name.lower() == 'config.vdf':
                    add(rel, 'forbidden_config')  # Do not open account config.
                elif p.is_symlink():
                    add(rel, 'symlink', error=True)
                elif name.lower().endswith('.vdf') or rel == card_name:
                    if not p.is_file():
                        add(rel, 'file_type', error=True)
                    else:
                        paths.append((rel, p))
        card = None
        for rel, p in paths:
            try:
                text = p.read_text(encoding='utf-8')
                texts[rel] = text
                for num, raw in enumerate(text.splitlines(), 1):
                    if SECRET.search(raw):
                        add(rel, 'secret', num)
                if rel == card_name:
                    data = json.loads(text, object_pairs_hook=_pairs, parse_constant=_bad_constant)
                    if not isinstance(data, dict):
                        raise ParseError()
                    card = data
                    # Inspect decoded JSON string tokens with their original line.
                    for token in re.finditer(r'"(?:\\.|[^"\\])*"', text):
                        if SECRET.search(json.loads(token.group())):
                            add(rel, 'secret', text.count('\n', 0, token.start()) + 1)
                else:
                    data = parse_vdf(text)
                    vdfs[rel] = data
                if any(SECRET.search(s) for s in _strings(data)):
                    # Escaped JSON secret values cannot bypass the raw scan.
                    if not any(f['file'] == rel and f['code'] == 'secret' for f in findings):
                        add(rel, 'secret')
            except (ParseError, json.JSONDecodeError) as exc:
                add(rel, 'syntax', getattr(exc, 'lineno', getattr(exc, 'line', 1)), error=True)
            except (OSError, UnicodeError):
                add(rel, 'io', error=True)
            except RecursionError:
                add(rel, 'syntax', error=True)
        if card_name not in texts:
            add(card_name, 'card_input', error=True)
        if card is not None:
            for key in REQUIRED:
                if not isinstance(card.get(key), str) or not card[key].strip():
                    add(card_name, 'required_' + key, field_line(card_name, key))
            if card.get('AppID') != '<PLACEHOLDER_APP_ID>':
                add(card_name, 'placeholder', field_line(card_name, 'AppID'))
            if not isinstance(card.get('source_sha'), str) or not re.fullmatch(r'[0-9a-fA-F]{40}', card['source_sha']):
                add(card_name, 'source_sha', field_line(card_name, 'source_sha'))
            if card.get('public_branch') not in ('default', 'public'):
                add(card_name, 'public_branch', field_line(card_name, 'public_branch'))
            if card.get('closed_branch') in ('default', 'public'):
                add(card_name, 'closed_branch', field_line(card_name, 'closed_branch'))
            run = card.get('closed_branch_run')
            valid = isinstance(run, dict)
            if valid:
                valid = (run.get('branch') == card.get('closed_branch') and
                         run.get('buildId') == card.get('buildId') and
                         run.get('source_sha') == card.get('source_sha') and run.get('status') == 'PASS')
                try:
                    url = urlsplit(run.get('url', ''))
                    valid = valid and url.scheme == 'https' and bool(url.hostname) and not url.username and not url.password
                except (ValueError, TypeError, AttributeError):
                    valid = False
            if not valid:
                add(card_name, 'closed_run', field_line(card_name, 'closed_branch_run'))

        apps = 0
        for rel, data in vdfs.items():
            def inspect(obj):
                for key, value in obj.items():
                    if isinstance(value, dict):
                        if key in PATH_KEYS or key in {'appid', 'depotid'}:
                            add(rel, 'field_type', field_line(rel, key))
                        inspect(value)
                    elif key == 'appid' and value != '<PLACEHOLDER_APP_ID>':
                        add(rel, 'placeholder', field_line(rel, key))
                    elif key == 'depotid' and not PLACEHOLDER.fullmatch(value):
                        add(rel, 'placeholder', field_line(rel, key))
                    elif key in PATH_KEYS and not _relative(value):
                        add(rel, 'relative_path', field_line(rel, key))
            inspect(data)
            if set(data) == {'appbuild'} and isinstance(data['appbuild'], dict):
                apps += 1
                app = data['appbuild']
                for key in ('appid', 'contentroot', 'buildoutput', 'setlive', 'depots'):
                    if key != 'depots' and (not isinstance(app.get(key), str) or not app[key].strip()):
                        add(rel, 'app_field', field_line(rel, key))
                if app.get('appid') != '<PLACEHOLDER_APP_ID>':
                    add(rel, 'placeholder', field_line(rel, 'appid'))
                if card and app.get('setlive') not in ('default', 'public', card.get('closed_branch')):
                    add(rel, 'branch', field_line(rel, 'setlive'))
                depots = app.get('depots')
                if not isinstance(depots, dict) or not depots:
                    add(rel, 'depot_reference')
                else:
                    for depot, ref in depots.items():
                        if not PLACEHOLDER.fullmatch(depot.upper()):
                            # VDF keys were case-folded by parser.
                            add(rel, 'placeholder', field_line(rel, depot))
                        if not _relative(ref):
                            add(rel, 'relative_path', field_line(rel, depot))
                            continue
                        target = str(PurePosixPath(rel).parent / ref.replace('\\', '/'))
                        config = vdfs.get(target, {}).get('depotbuildconfig')
                        if (not isinstance(config, dict) or not isinstance(config.get('depotid'), str)
                                or config['depotid'].casefold() != depot):
                            add(rel, 'depot_reference', field_line(rel, depot))
            elif set(data) != {'depotbuildconfig'} or not isinstance(data.get('depotbuildconfig'), dict):
                add(rel, 'template_root')
            elif (not isinstance(data['depotbuildconfig'].get('depotid'), str) or
                  not PLACEHOLDER.fullmatch(data['depotbuildconfig']['depotid'])):
                add(rel, 'placeholder')
        if not apps:
            add('.', 'app_template')
    verdict = 'ERROR' if errors else 'FAIL' if findings else 'PASS'
    return {"verdict": verdict, "findings": sorted(findings + errors, key=lambda x: (x['file'], x['line'], x['code']))}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ParseError()


def main(argv=None):
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('root')
    parser.add_argument('release_card')
    try:
        args = parser.parse_args(argv)
        report = lint_package(args.root, args.release_card)
    except (ParseError, OSError, ValueError):
        report = {"verdict": "ERROR", "findings": [{"file": ".", "line": 1, "code": "input"}]}
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return {'PASS': 0, 'FAIL': 1, 'ERROR': 2}[report['verdict']]


if __name__ == '__main__':
    sys.exit(main())
