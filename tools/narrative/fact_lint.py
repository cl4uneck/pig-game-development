#!/usr/bin/env python3
"""Lint explicitly annotated facts in localization CSVs; stdlib, offline.

Usage: python3 tools/narrative/fact_lint.py CSV_OR_DIR [CSV_OR_DIR ...]
           --facts facts.json [--out report.json]

Catalog (UTF-8 JSON): {"facts": [{"id": "farm.1", "evidence": "S"}]}.
IDs are unique nonempty strings. Evidence is S (supported), E (estimate),
D (design/fiction), or U (unverified). U entries may be catalogued but never used.
CSV uses existing key/source_ref columns; for S/E claims source_ref is a
pipe-separated list of catalog IDs with S/E evidence. Optional evidence contains
pipe-separated S/E/D/U (also [S], etc.). Bracketed labels in notes, en/ru and plural forms are also annotations.
S/E require source_ref. D and unannotated fiction may use source_ref for event
or card provenance; these references are not treated as fact IDs. U annotations
are always rejected; U catalog entries cannot support S/E claims.
No inference from prose, glossary validation or claim of factual truth is made.

Directories select immediate *.csv except glossary.csv and *.pseudo.csv.
Inputs are UTF-8 (optional BOM). Empty catalogs/header-only tables are valid;
empty file selections, duplicate keys, malformed CSV/JSON and I/O errors fail
closed. Reports use ASCII JSON escapes (safe on ASCII/CP1251 stdout), preserving
Unicode after JSON decoding. Exit 0: pass; 1: fact violations; 2: input/tool error
(argument syntax errors use argparse's stderr). --out also writes the report.
"""
import argparse
import csv
import json
from pathlib import Path
import re
import sys

LABELS = {'S', 'E', 'D', 'U'}
MARKER = re.compile(r'\[([SEDU])\]')
TEXT_COLUMNS = ('notes', 'en', 'ru', 'en_one', 'en_other',
                'ru_one', 'ru_few', 'ru_many', 'ru_other')


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'duplicate JSON member: {key}')
        obj[key] = value
    return obj


def load_facts(path):
    with open(path, encoding='utf-8-sig') as stream:
        data = json.load(stream, object_pairs_hook=unique_object)
    if not isinstance(data, dict) or not isinstance(data.get('facts'), list):
        raise ValueError('catalog requires an object with a facts list')
    facts = {}
    for fact in data['facts']:
        if not isinstance(fact, dict):
            raise ValueError('each fact must be an object with id and evidence')
        fid, evidence = fact.get('id'), fact.get('evidence')
        if not isinstance(fid, str) or not fid.strip() or fid != fid.strip() or '|' in fid:
            raise ValueError('fact id must be nonempty, trimmed and contain no pipe')
        if not isinstance(evidence, str) or evidence not in LABELS:
            raise ValueError(f'fact {fid}: evidence must be S, E, D or U')
        if fid in facts:
            raise ValueError(f'duplicate fact id: {fid}')
        facts[fid] = evidence
    return facts


def select_files(paths):
    files = set()
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            selected = [p for p in path.glob('*.csv') if p.is_file()
                        and p.name != 'glossary.csv' and not p.name.endswith('.pseudo.csv')]
            if not selected:
                raise ValueError(f'no localization CSV files in {path}')
            files.update(p.resolve() for p in selected)
        elif path.is_file():
            files.add(path.resolve())
        else:
            raise ValueError(f'not a file or directory: {path}')
    return sorted(files)


def lint(files, facts):
    findings, seen, rows = [], set(), 0
    for path in files:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream, strict=True)
            cols = reader.fieldnames or []
            if 'key' not in cols or len(set(cols)) != len(cols) or any(not c for c in cols):
                raise ValueError(f'{path}: CSV requires unique nonempty headers including key')
            for row in reader:
                key = (row.get('key') or '').strip()
                if None in row or any(v is None for v in row.values()):
                    raise ValueError(f'{path}:{reader.line_num}: {key}: CSV row width differs from header')
                if not key or key in seen:
                    raise ValueError(f'{path}:{reader.line_num}: empty or duplicate key: {key}')
                seen.add(key)
                rows += 1

                def add(code, message):
                    findings.append({'code': code, 'file': str(path), 'line': reader.line_num,
                                     'key': key, 'message': message})

                labels = set()
                for token in filter(None, (t.strip() for t in row.get('evidence', '').split('|'))):
                    label = token[1:-1] if re.fullmatch(r'\[[SEDU]\]', token) else token
                    if label not in LABELS:
                        add('bad_evidence', f'unknown evidence label: {token}')
                    else:
                        labels.add(label)
                for col in TEXT_COLUMNS:
                    labels.update(MARKER.findall(row.get(col, '')))
                refs_raw = row.get('source_ref', '').strip()
                refs = [r.strip() for r in refs_raw.split('|')] if refs_raw else []
                if 'U' in labels:
                    add('unverified_label', '[U] may not ship')
                factual_claim = bool(labels & {'S', 'E'})
                if factual_claim and not refs:
                    add('missing_source_ref', 'S/E fact claim requires source_ref')
                for ref in dict.fromkeys(refs) if factual_claim else ():
                    if ref not in facts:
                        add('unknown_fact', f'fact id not in supplied catalog: {ref}')
                    elif facts[ref] == 'U':
                        add('unverified_fact', f'fact {ref} is [U]')
                    elif facts[ref] == 'D':
                        add('nonfactual_source', f'fact {ref} is [D]; S/E claim requires S/E source')
    return {'tool': 'fact_lint', 'status': 'fail' if findings else 'pass',
            'summary': {'files': len(files), 'rows': rows, 'errors': len(findings)},
            'findings': findings}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('csv', nargs='+', help='localization CSV files or directories')
    parser.add_argument('--facts', required=True, help='explicit JSON fact catalog')
    parser.add_argument('--out', help='also write JSON report to this file')
    args = parser.parse_args(argv)
    try:
        report = lint(select_files(args.csv), load_facts(args.facts))
        code = 1 if report['findings'] else 0
        if args.out:
            Path(args.out).write_text(json.dumps(report, ensure_ascii=True, indent=2) + '\n',
                                      encoding='utf-8')
    except (OSError, ValueError, UnicodeError, csv.Error) as exc:
        report = {'tool': 'fact_lint', 'status': 'error', 'error': str(exc)}
        code = 2
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
