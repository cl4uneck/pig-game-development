#!/usr/bin/env python3
"""Compare synthetic IL2CPP build/symbol cards, offline (stdlib only).

Usage: python3.12 -B tools/release/symbol_archive_check.py BUILD.json ARCHIVE.json
Always emits one ASCII-escaped JSON report; exit PASS=0, FAIL=1, ERROR=2.

PROPOSED input format, not a new ADR-012 decision: BUILD is a flat object
with tag, sha (40 hex), gameVersion, contentVersion, netProtoVersion (nonempty
strings), platform. ARCHIVE follows production/m4-il2cpp-symbol-archive-check.md
in pig-game-base: archiveId, createdAt (ISO timestamp with timezone), platform,
sha256 (64 hex), access, build (version fields), symbolFiles (path, sha256,
sizeBytes), distributableInventoryRef, symbolization (fixture, restored).
artifactId is optional only when absent on BOTH sides; if declared, it must be
a nonempty string and match. BUILD may also declare archiveId and sha256 to
compare its archive reference, and distributableFiles (list of artifact paths)
to scan the proposed X-2 exclusions. Extra fields are ignored.

Platform spellings and X-2 patterns remain proposals: win-* expects PDB,
osx-*/macos-* expects a nonempty dSYM Contents/Resources/DWARF payload
(not a PDB); bundle metadata alone is insufficient. Windows PDBs must be nonempty.
Any dSYM bundle content is still forbidden in distributables. Other platform families
are unsupported (ERROR); adding them needs a real build protocol. SHA values
compare case-insensitively; all version/ID/platform strings compare exactly.

PASS attests only to card consistency and declared checks. This tool neither
reads archive bytes nor proves hashes, access restrictions, inventory provenance
or actual symbolization. It does not scan Git, touch secrets or call Steamworks.
Real IL2CPP verification remains due on the first M4 build.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys

BIND_FIELDS = ('tag', 'sha', 'gameVersion', 'contentVersion', 'netProtoVersion')
HEX40 = re.compile(r'[0-9a-fA-F]{40}')
HEX64 = re.compile(r'[0-9a-fA-F]{64}')


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f'{label}: expected object')
    return value


def _text(obj, field, label):
    value = obj.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{label}.{field}: required nonempty string')
    return value


def _hash(obj, field, label, pattern):
    if not pattern.fullmatch(_text(obj, field, label)):
        raise ValueError(f'{label}.{field}: invalid hex digest')


def _binding(obj, label):
    _object(obj, label)
    for field in BIND_FIELDS:
        _text(obj, field, label)
    _hash(obj, 'sha', label, HEX40)
    if 'artifactId' in obj:
        _text(obj, 'artifactId', label)


def _kind(path):
    parts = path.replace('\\', '/').lower().split('/')
    if any(part.endswith('.dsym') for part in parts):
        return 'dsym'
    if parts[-1].endswith('.pdb'):
        return 'pdb'
    return None


def _dwarf_payload(path):
    # Archive payload rules are narrower than the inventory leak patterns.
    parts = path.replace(chr(92), '/').lower().split('/')
    return (len(parts) >= 5 and parts[-5].endswith('.dsym') and
            parts[-4:-1] == ['contents', 'resources', 'dwarf'] and
            parts[-1] not in ('', '.', '..') and not parts[-1].endswith('.pdb'))


def _platform(value):
    # Family only: architecture vocabulary has not been ratified yet.
    if value.startswith('win-') and len(value) > 4:
        return 'pdb'
    if ((value.startswith('osx-') and len(value) > 4) or
            (value.startswith('macos-') and len(value) > 6)):
        return 'dsym'
    raise ValueError(f'platform: unsupported proposed platform {value!r}')


def _validate(build, archive):
    _binding(build, 'build')
    _object(archive, 'archive')
    _binding(archive.get('build'), 'archive.build')
    _text(build, 'platform', 'build')
    archive_platform = _text(archive, 'platform', 'archive')
    try:
        _platform(archive_platform)
    except ValueError as exc:
        raise ValueError(f'{exc}; build.platform={build["platform"]!r}, '
                         f'archive.platform={archive_platform!r}') from exc
    for field in ('archiveId', 'access', 'distributableInventoryRef'):
        _text(archive, field, 'archive')
    _hash(archive, 'sha256', 'archive', HEX64)
    created = _text(archive, 'createdAt', 'archive')
    try:
        date = datetime.fromisoformat(created)
        if 'T' not in created or date.tzinfo is None:
            raise ValueError('timestamp needs time and timezone')
    except ValueError as exc:
        raise ValueError('archive.createdAt: expected ISO timestamp with timezone') from exc
    files = archive.get('symbolFiles')
    if not isinstance(files, list) or not files:
        raise ValueError('archive.symbolFiles: required nonempty list')
    for i, entry in enumerate(files):
        label = f'archive.symbolFiles[{i}]'
        _object(entry, label)
        _text(entry, 'path', label)
        _hash(entry, 'sha256', label, HEX64)
        if type(entry.get('sizeBytes')) is not int or entry['sizeBytes'] < 0:
            raise ValueError(f'{label}.sizeBytes: required nonnegative integer')
    symbolization = _object(archive.get('symbolization'), 'archive.symbolization')
    _text(symbolization, 'fixture', 'archive.symbolization')
    if type(symbolization.get('restored')) is not bool:
        raise ValueError('archive.symbolization.restored: required boolean')
    for field in ('archiveId', 'sha256'):
        if field in build:
            _text(build, field, 'build')
    if 'sha256' in build:
        _hash(build, 'sha256', 'build', HEX64)
    if 'distributableFiles' in build:
        inventory = build['distributableFiles']
        if not isinstance(inventory, list) or any(
                not isinstance(p, str) or not p.strip() for p in inventory):
            raise ValueError('build.distributableFiles: expected list of nonempty paths')


def check_cards(build, archive):
    """Return (report, exit code); malformed inputs raise ValueError."""
    _validate(build, archive)
    findings = []

    def compare(field, left, right):
        normalized = (left, right)
        if field in ('sha', 'sha256'):
            normalized = (left.lower(), right.lower())
        if normalized[0] != normalized[1]:
            findings.append({'field': field, 'build': left, 'archive': right,
                             'reason': 'mismatch'})

    for field in BIND_FIELDS:
        compare(field, build[field], archive['build'][field])
    if 'artifactId' in build or 'artifactId' in archive['build']:
        compare('artifactId', build.get('artifactId'), archive['build'].get('artifactId'))
    compare('platform', build['platform'], archive['platform'])
    for field in ('archiveId', 'sha256'):
        if field in build:
            compare(field, build[field], archive[field])
    expected_kind = _platform(archive['platform'])
    for entry in archive['symbolFiles']:
        if (_kind(entry['path']) != expected_kind or
                (expected_kind == 'pdb' and entry['sizeBytes'] == 0)):
            findings.append({'field': 'symbolFiles', 'path': entry['path'],
                             'reason': f'expected nonempty {expected_kind} for {archive["platform"]}'})
    if expected_kind == 'dsym' and not any(
            _dwarf_payload(entry['path']) and entry['sizeBytes'] > 0
            for entry in archive['symbolFiles']):
        findings.append({'field': 'symbolFiles',
                         'reason': 'expected nonempty dSYM Contents/Resources/DWARF payload (not PDB)'})
    for path in build.get('distributableFiles', []):
        if _kind(path) or 'backupthisfolder_butdontshipitwithyourgame' in path.lower():
            findings.append({'field': 'distributableFiles', 'path': path,
                             'reason': 'proposed X-2 forbidden symbol path'})
    if not archive['symbolization']['restored']:
        findings.append({'field': 'symbolization.restored', 'reason': 'not restored'})
    code = 1 if findings else 0
    return {'status': 'FAIL' if code else 'PASS', 'findings': findings,
            'formatStatus': 'proposal', 'scope': 'card consistency only',
            'inventoryChecked': 'distributableFiles' in build}, code


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON key: {key}')
        result[key] = value
    return result


def _constant(value):
    raise ValueError(f'invalid JSON constant: {value}')


def _float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f'nonfinite JSON number: {value}')
    return number


def load_card(path):
    return json.loads(Path(path).read_text(encoding='utf-8'),
                      object_pairs_hook=_pairs, parse_constant=_constant, parse_float=_float)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv=None):
    parser = _Parser(description=__doc__)
    parser.add_argument('build_card')
    parser.add_argument('archive_card')
    try:
        args = parser.parse_args(argv)
        report, code = check_cards(load_card(args.build_card), load_card(args.archive_card))
    except (ValueError, OSError, UnicodeError, RecursionError) as exc:
        report, code = {'status': 'ERROR', 'error': str(exc)}, 2
    print(json.dumps(report, ensure_ascii=True, sort_keys=True, allow_nan=False))
    return code


if __name__ == '__main__':
    sys.exit(main())
