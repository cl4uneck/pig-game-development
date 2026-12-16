#!/usr/bin/env python3
"""Save complete consecutive UTC weekly reports and their source observations.

Usage: python3 tools/metrics/weekly.py week1.json week2.json --output-dir /tmp/metrics
Input schema: docs/qa/m1b-lead-time-fixture.md. See tools/metrics/USAGE.md.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.lead_time import report, timestamp
from tools.metrics.recalculate import verify


def generate(paths, output_dir):
    now = datetime.now(timezone.utc)
    prepared = []
    previous_end = None
    for path in paths:
        raw = Path(path).read_bytes()
        data = json.loads(raw)
        metrics = report(data)
        verify(data, metrics)
        start, end = map(timestamp, data['week'])
        if start.weekday() != 0 or any((start.hour, start.minute, start.second, start.microsecond)):
            raise ValueError('weeks must start Monday at 00:00 UTC')
        if end > now:
            raise ValueError('week is not complete: ' + data['week'][1])
        if previous_end is not None and start != previous_end:
            raise ValueError('weeks must be consecutive, ordered and unique')
        previous_end = end
        kind = data.get('evidence_kind', 'unverified')
        if kind not in ('observed', 'synthetic', 'unverified'):
            raise ValueError('invalid evidence_kind')
        sources = data.get('sources')
        if kind == 'observed' and (not isinstance(sources, list) or not sources or
                                   not all(isinstance(s, str) and s.strip() for s in sources)):
            raise ValueError('observed inputs need a nonempty list of sources for audit')
        json.dumps(metrics, allow_nan=False)  # Reject non-finite observations before writing.
        stem = start.strftime('%Y-%m-%d')
        item = dict(week=data['week'], evidence_kind=kind, source_sha256=hashlib.sha256(raw).hexdigest(),
                    input=stem + '.input.json', json=stem + '.json', markdown=stem + '.md')
        prepared.append((item, raw, metrics))

    # Validate the whole series before writing anything. Existing reports are immutable;
    # refreshes use a new directory so older observations remain independently auditable.
    output = Path(output_dir)
    targets = [output / item[key] for item, _, _ in prepared for key in ('input', 'json', 'markdown')]
    targets.append(output / 'series.json')
    if any(p.exists() for p in targets):
        raise ValueError('output artifacts already exist; use a new output directory')
    manifest = dict(generated_at=now.isoformat(), consecutive_weeks=len(prepared),
                    two_observed_weeks=len(prepared) >= 2 and all(
                        item['evidence_kind'] == 'observed' for item, _, _ in prepared),
                    reports=[item for item, _, _ in prepared])
    output.mkdir(parents=True, exist_ok=True)
    for item, raw, metrics in prepared:
        (output / item['input']).write_bytes(raw)
        (output / item['json']).write_text(json.dumps(metrics, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        lines = ['# Недельный отчёт A8', '', 'Период: ' + ' → '.join(item['week']), '',
                 'Тип доказательств: ' + item['evidence_kind'], '',
                 'Независимый пересчёт: OK. Неизвестные значения: null.', '',
                 'Входные наблюдения: [' + item['input'] + '](' + item['input'] + ').', '',
                 'SHA-256 входа: `' + item['source_sha256'] + '`.', '',
                 '```json', json.dumps(metrics, ensure_ascii=False, indent=2, allow_nan=False), '```', '']
        (output / item['markdown']).write_text('\n'.join(lines), encoding='utf-8')
    (output / 'series.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', nargs='+', help='observations JSON files, oldest first')
    parser.add_argument('--output-dir', required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(generate(args.inputs, args.output_dir), ensure_ascii=False, indent=2))
        return 0
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print('weekly: ' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
