#!/usr/bin/env python3
"""Independent M5 transition acceptance recount (no player invocation).

Usage: python3.12 -B tools/recount/m5_transition_500.py --seeds seeds.json
       --header header.json --reports reports.json
Exit: PASS=0, acceptance FAIL=1, JSON/usage/I/O ERROR=2. Output is ASCII JSON.

Three UTF-8 JSON inputs:
* seeds: an integer array, or {"start": 0, "end": 499} (inclusive).
  For header seeds.specType=list, listSha256 hashes the EXACT input file bytes.
* header: M4 report-template shape, with runId, reproducibility.repoBase and
  repoDevelopment (commitSha, branch, treeDirty), runnerVersion,
  simulatorVersion (contentVersion, gameVersion), config (configFile,
  configSha256, ticksLimit, timeoutPerSeedSec), seeds (count, specType,
  range {start, end} or listSha256, replaced),
  results (total, passed, failed, anomalous).
* reports: {"summary": [{"seed": 0, "status": "transition_ok"}],
  "reports": [raw ADR-008 report objects]}. Summary NEVER proves a transition.
  Each raw report carries seed, runId, runnerVersion, contentVersion,
  gameVersion, ticks, outcome, errors, stateHashes [{tick, hash}], and
  transition {fromStage:1, toStage:2, startTick, stableTick, stableStage:2}.
  This is the concrete event encoding for the spec's open question B-1:
  0 <= startTick < stableTick < ticks <= ticksLimit, with state hashes at
  both checkpoints. outcome=success and errors=[] are required for success.
  crashed/timeout classify as crashed, other unsuccessful outcomes as stuck;
  incomplete raw evidence as no_report. Optional id must be unique if present.
  Duplicate seeds/IDs invalidate ALL implicated records, independent of order.

Anomalous means a summary/raw mismatch, duplicate raw evidence, or mixed
runtime/run identity, counted once per fixed seed (disjoint from passed/failed).
Missing reports remain failed in the fixed denominator of 500. These inputs
cannot prove that evidence was captured before start or that a producer is
honest; no actual Unity acceptance is claimed by this tool or its fixtures.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import sys


def strict_loads(text):
    def pairs(items):
        obj = {}
        for key, value in items:
            if key in obj:
                raise ValueError(f'duplicate JSON key {key!r}')
            obj[key] = value
        return obj

    def constant(value):
        raise ValueError(f'non-finite JSON number {value}')

    def floating(value):
        number = float(value)
        if not math.isfinite(number):
            constant(value)
        return number

    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant, parse_float=floating)


def integer(value):
    return type(value) is int


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def version(value):
    return nonempty(value) or (integer(value) and value > 0)


def obj(value):
    return value if isinstance(value, dict) else {}


def hex_string(value, length):
    return isinstance(value, str) and re.fullmatch('[a-fA-F0-9]{%d}' % length, value) is not None


def seed_list(raw):
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict) and set(raw) == {'start', 'end'}:
        start, end = raw['start'], raw['end']
        # A non-500 range can never pass; bound expansion of hostile inputs.
        if integer(start) and integer(end) and end - start == 499:
            return list(range(start, end + 1))
    return []


def classify(report, limit):
    # A failed launch need not produce transition checkpoints.
    if report.get('outcome') in ('crashed', 'timeout'):
        return 'crashed'
    required = ('seed', 'runId', 'runnerVersion', 'contentVersion', 'gameVersion',
                'ticks', 'outcome', 'errors', 'stateHashes', 'transition')
    if not all(key in report for key in required):
        return 'no_report'
    ticks, outcome, errors = report['ticks'], report['outcome'], report['errors']
    if (not integer(ticks) or ticks < 0 or not nonempty(outcome)
            or not isinstance(errors, list) or not isinstance(report['transition'], dict)
            or not isinstance(report['stateHashes'], list)):
        return 'no_report'
    if outcome != 'success' or errors:
        return 'stuck'
    event = report['transition']
    start, stable = event.get('startTick'), event.get('stableTick')
    if not all(integer(event.get(k)) for k in ('fromStage', 'toStage', 'stableStage')):
        return 'no_report'
    if (event['fromStage'], event['toStage'], event['stableStage']) != (1, 2, 2):
        return 'stuck'
    if not (integer(start) and integer(stable) and integer(limit)
            and 0 <= start < stable < ticks <= limit):
        return 'stuck'
    hashes = report['stateHashes']
    if not hashes or not all(isinstance(h, dict) and integer(h.get('tick'))
                             and 0 <= h['tick'] <= ticks and hex_string(h.get('hash'), 64)
                             for h in hashes):
        return 'no_report'
    counts = Counter(h['tick'] for h in hashes)
    if any(n != 1 for n in counts.values()) or not {start, stable}.issubset(counts):
        return 'no_report'
    return 'transition_ok'


def verify(raw_seeds, raw_header, raw_bundle, *, seeds_bytes=None):
    """Return deterministic diagnostics; never select a first/last duplicate."""
    errors = set()

    def fail(rule, detail):
        errors.add((rule, detail))

    header, bundle = obj(raw_header), obj(raw_bundle)
    repro = obj(header.get('reproducibility'))
    for key in ('repoBase', 'repoDevelopment'):
        repo = obj(repro.get(key))
        if not (hex_string(repo.get('commitSha'), 40) and nonempty(repo.get('branch'))
                and repo.get('treeDirty') is False):
            fail('R1', key + ': full SHA, branch and treeDirty=false required')
    runtime = obj(repro.get('simulatorVersion'))
    identity = {k: runtime.get(k) for k in ('contentVersion', 'gameVersion')}
    identity.update(runId=header.get('runId'), runnerVersion=repro.get('runnerVersion'))
    if not (nonempty(identity['runId']) and nonempty(identity['runnerVersion'])
            and all(version(runtime.get(k)) for k in ('contentVersion', 'gameVersion'))):
        fail('R8', 'one runId, runnerVersion and simulator version pair required')
    config = obj(header.get('config'))
    if not (nonempty(config.get('configFile')) and hex_string(config.get('configSha256'), 64)):
        fail('R6', 'nonempty configFile and SHA-256 configSha256 required')
    limit = config.get('ticksLimit')
    timeout = config.get('timeoutPerSeedSec')
    if not (integer(limit) and limit > 0 and type(timeout) in (int, float)
            and (type(timeout) is int or math.isfinite(timeout)) and timeout > 0):
        fail('R6', 'positive ticksLimit and timeoutPerSeedSec required')
    seeds = seed_list(raw_seeds)
    valid_seeds = [s for s in seeds if integer(s)]
    fixed = set(valid_seeds)
    spec = obj(header.get('seeds'))
    if (len(seeds) != 500 or len(valid_seeds) != len(seeds) or len(fixed) != 500
            or not integer(spec.get('count')) or spec.get('count') != 500):
        fail('R2', 'exactly 500 unique integer seeds and seeds.count=500 required')
    if spec.get('specType') == 'range':
        bounds = spec.get('range')
        expected = seed_list(bounds) if isinstance(bounds, dict) else []
        if not expected or set(expected) != fixed:
            fail('R2', 'seed input does not match fixed range')
    elif spec.get('specType') == 'list':
        digest = spec.get('listSha256')
        if (not hex_string(digest, 64) or seeds_bytes is None
                or hashlib.sha256(seeds_bytes).hexdigest() != digest.lower()):
            fail('R2', 'listSha256 must match exact seed input bytes')
    else:
        fail('R2', 'specType must be range or list')
    if spec.get('replaced') != []:
        fail('R4', 'seeds.replaced must be an empty array')

    def group(key, rule):
        records = bundle.get(key)
        groups = defaultdict(list)
        if not isinstance(records, list):
            fail(rule, key + ': array required')
            return groups
        for record in records:
            if not isinstance(record, dict) or not integer(record.get('seed')):
                fail(rule, key + ': record with integer seed required')
                continue
            groups[record['seed']].append(record)
        return groups

    summaries = group('summary', 'R3')
    reports = group('reports', 'R6')
    if fixed - set(summaries):
        fail('R2', 'summary does not cover the fixed seed list')
    if set(summaries) != fixed:
        fail('R4', 'summary seed set differs from fixed input')
    if len(summaries) != 500 or any(len(v) != 1 for v in summaries.values()):
        fail('R3', 'summary must contain exactly one row per seed, 500 total')
    if set(reports) - fixed:
        fail('R6', 'raw reports contain seeds outside fixed input')
    ids = defaultdict(list)
    for seed, records in reports.items():
        for report in records:
            if 'id' in report:
                if nonempty(report['id']):
                    ids[report['id']].append(seed)
                else:
                    fail('R6', f'seed {seed}: invalid report id')
    duplicate_ids = {s for members in ids.values() if len(members) > 1 for s in members}
    counts = Counter(passed=0, failed=0, anomalous=0)
    classifications = []
    for seed in sorted(fixed):
        raw = reports.get(seed, [])
        rows = summaries.get(seed, [])
        anomaly = False
        status = 'no_report'
        if len(raw) != 1 or seed in duplicate_ids:
            fail('R6', f'seed {seed}: missing or duplicate raw evidence/ID')
            anomaly = bool(raw)
        else:
            report = raw[0]
            status = classify(report, limit)
            if any(type(report.get(k)) is not type(v) or report.get(k) != v for k, v in identity.items()):
                fail('R8', f'seed {seed}: runtime or run identity differs')
                anomaly = True
            if status != 'transition_ok':
                fail('R6', f'seed {seed}: {status}')
        if len(rows) != 1 or rows[0].get('status') != status:
            fail('R6', f'seed {seed}: summary does not match unique raw outcome')
            # Missing both forms of evidence is a failed seed, not a mismatch.
            if rows or raw:
                anomaly = True
        counts['anomalous' if anomaly else 'passed' if status == 'transition_ok' else 'failed'] += 1
        classifications.append({'seed': seed, 'status': status, 'anomalous': anomaly})
    if counts['passed'] != 500:
        fail('R5', 'confirmed transitions must be 500/500')
    declared = obj(header.get('results'))
    for key, value in {'total': 500, **counts}.items():
        if not integer(declared.get(key)) or declared.get(key) != value:
            fail('R7', f'results.{key}: expected {value}')
    return {'verdict': 'FAIL' if errors else 'PASS', 'denominator': 500,
            'results': dict(counts), 'classifications': classifications,
            'rules': sorted({rule for rule, _ in errors}),
            'errors': [{'rule': rule, 'detail': detail} for rule, detail in sorted(errors)]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('seeds', 'header', 'reports'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        raw = [getattr(args, name).read_bytes() for name in ('seeds', 'header', 'reports')]
        inputs = [strict_loads(data.decode('utf-8')) for data in raw]
        result = verify(*inputs, seeds_bytes=raw[0])
        code = 0 if result['verdict'] == 'PASS' else 1
    except (OSError, ValueError, RecursionError) as exc:
        result, code = {'verdict': 'ERROR', 'errors': [str(exc)]}, 2
    print(json.dumps(result, sort_keys=True, ensure_ascii=True))
    return code


if __name__ == '__main__':
    sys.exit(main())
