#!/usr/bin/env python3
"""Independent recount of docs/qa/m4-herd-leader-loss-cases.md section 5.

Usage: python3.12 -B tools/recount/m4_herd_leader_loss.py records.jsonl
Exit codes: 0 PASS, 1 observed FAIL or incorrect recorded verdict, 2 invalid or
incomplete evidence (INCONCLUSIVE). Code 2 takes precedence in mixed inputs.
No simulation runs, recovery-time threshold or success-share threshold is added.

The QA format is illustrative, not an approved game-report schema. To avoid
inferring evidence from prose, this consumer uses explicit optional extensions:
observationComplete=true for PASS; blocked=true for an unavailable command;
reopenTick for S02 timing; observationStartTick for movement_not_resumed
and episode-free observation after reopening;
discrepancy.episodes or subgroups[].episodes for multiple episodes. S01/S03 require both subgroups, each with count, goal and
pathAvailability. C01/C02 require runtime, commands and a repeat object with
seed/build/runtime/commands/stateHashes/ticks/outcome (plus verdict for C02).
C02 additionally requires identical discrepancy objects, condition and reachable
pathAvailability in both attempts, with a validated episode >10 seconds in each.
This conservative identity check does not confirm qualitative-only failures or
slightly different traces; insufficient evidence remains INCONCLUSIVE.
Missing evidence remains INCONCLUSIVE, including the illustrative C01 example.
These are consumer conventions, not new requirements on the simulation API.

Durations are compared within 1e-9 seconds to permit finite JSON representations
of e.g. 299/30. The >10 comparison uses exact rational arithmetic; output
durationSec is a rational string so even large tick counts cannot overflow.
"""
import sys
sys.dont_write_bytecode = True

import argparse
from collections import Counter
from fractions import Fraction
import json
import math
from pathlib import Path

CASES = {f'M4LL-{group}{number:02}' for group, limit in (('L', 5), ('S', 4), ('C', 3))
         for number in range(1, limit + 1)}
PATHS = {'reachable', 'unreachable', 'blocked', 'reachable_after_reopen'}
TOLERANCE = Fraction(1, 10**9)


class EvidenceError(ValueError):
    """Evidence is malformed, missing or inconsistent."""


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise EvidenceError(f'duplicate JSON key {key!r}')
        obj[key] = value
    return obj


def _reject(value):
    raise EvidenceError(f'non-finite JSON number {value}')


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        _reject(value)
    return number


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise EvidenceError(f'{name}: non-empty string required')
    return value


def _integer(value, name):
    if type(value) is not int or value < 0:
        raise EvidenceError(f'{name}: non-negative integer required')
    return value


def _number(value, name):
    if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
        raise EvidenceError(f'{name}: finite number required')
    number = Fraction(str(value))
    if number < 0:
        raise EvidenceError(f'{name}: non-negative number required')
    return number


def _hashes(value, ticks):
    if not isinstance(value, dict) or not value:
        raise EvidenceError('stateHashes: non-empty object required')
    for tick, digest in value.items():
        if not isinstance(tick, str) or not tick.isascii() or not tick.isdecimal() or int(tick) > ticks:
            raise EvidenceError('stateHashes: checkpoint must be a tick within the run')
        _text(digest, 'stateHashes hash')


def _episode(episode, ticks):
    if not isinstance(episode, dict):
        raise EvidenceError('episode: object required')
    start = _integer(episode.get('startTick'), 'startTick')
    end = _integer(episode.get('endTick'), 'endTick')
    hz = _number(episode.get('tickHz'), 'tickHz')
    duration = _number(episode.get('durationSec'), 'durationSec')
    if hz == 0 or end < start or end > ticks:
        raise EvidenceError('episode: invalid tick range or zero tickHz')
    if _number(episode.get('thresholdSec'), 'thresholdSec') != 10:
        raise EvidenceError('thresholdSec: must be 10 (not the M3 route threshold)')
    _integer(episode.get('pigId'), 'pigId')
    _text(episode.get('goal'), 'goal')
    actual = Fraction(end - start) / hz
    if abs(actual - duration) > TOLERANCE:
        raise EvidenceError('durationSec differs from (endTick - startTick) / tickHz')
    return dict(startTick=start, endTick=end, durationSec=str(actual), exceedsThreshold=actual > 10)


def _episode_evidence(discrepancy, ticks):
    kind = discrepancy.get('type')
    raw_episodes = discrepancy.get('episodes', [])
    if not isinstance(raw_episodes, list):
        raise EvidenceError('episodes: array required')
    raw_episodes = list(raw_episodes)
    if kind in ('stuck_episode', 'stuck_episode_exceeds_threshold') or any(
            key in discrepancy for key in ('startTick', 'endTick', 'durationSec')):
        raw_episodes.append(discrepancy)
    groups = discrepancy.get('subgroups', [])
    if not isinstance(groups, list):
        raise EvidenceError('subgroups: array required')
    paths = []
    for group in groups:
        if not isinstance(group, dict):
            raise EvidenceError('subgroup: object required')
        if _integer(group.get('count'), 'subgroup.count') == 0:
            raise EvidenceError('subgroup.count: must be positive')
        _text(group.get('goal'), 'subgroup.goal')
        if group.get('pathAvailability') not in PATHS:
            raise EvidenceError('subgroup.pathAvailability: required')
        paths.append(group['pathAvailability'])
        if not isinstance(group.get('episodes', []), list):
            raise EvidenceError('subgroup.episodes: array required')
        raw_episodes.extend(group.get('episodes', []))
    episodes = [_episode(episode, ticks) for episode in raw_episodes]
    return episodes, groups, paths


def _repeat_verdict(row, case):
    repeat = row.get('repeat')
    if not isinstance(repeat, dict):
        raise EvidenceError('repeat: object required for C01/C02')
    for key in ('build', 'runtime'):
        _text(row.get(key), key)
        _text(repeat.get(key), 'repeat.' + key)
    for run in (row, repeat):
        _integer(run.get('seed'), 'seed')
        _hashes(run.get('stateHashes'), _integer(run.get('ticks'), 'ticks'))
        _text(run.get('outcome'), 'outcome')
        if not isinstance(run.get('commands'), list) or not run['commands']:
            raise EvidenceError('commands: non-empty array required for repeatability')
    if any(row[key] != repeat[key] for key in ('build', 'runtime', 'seed', 'commands')):
        return 'INCONCLUSIVE', 'repeat has different build/runtime/seed/commands'
    if case == 'C02':
        if repeat.get('verdict') not in ('PASS', 'FAIL', 'INCONCLUSIVE'):
            raise EvidenceError('repeat.verdict: required for C02')
        if row['verdict'] == 'FAIL' and repeat['verdict'] == 'FAIL':
            discrepancy = row['discrepancy']
            if (discrepancy.get('type') == 'none' or repeat.get('discrepancy') != discrepancy
                    or repeat.get('condition') != row['condition']
                    or row['pathAvailability'] != 'reachable'
                    or repeat.get('pathAvailability') != 'reachable'):
                return 'INCONCLUSIVE', 'repeat lacks matching discrepancy and reachable-path evidence'
            # FAIL labels alone cannot establish that the same defect occurred.
            # This consumer can verify timed stuck failures; qualitative failures
            # without a timed witness remain inconclusive for reproduction.
            for run in (row, repeat):
                episodes, _, paths = _episode_evidence(run['discrepancy'], run['ticks'])
                if (any(path != 'reachable' for path in paths)
                        or not any(episode['exceedsThreshold'] for episode in episodes)):
                    return 'INCONCLUSIVE', 'repeat lacks matching timed failure evidence'
            return 'FAIL', 'same-seed discrepancy reproduced'
        return 'INCONCLUSIVE', 'original FAIL not reproduced on the same seed'
    if row['stateHashes'].keys() != repeat['stateHashes'].keys():
        return 'INCONCLUSIVE', 'repeat is missing matching control checkpoints'
    same = all(row[key] == repeat[key] for key in ('stateHashes', 'ticks', 'outcome'))
    return ('PASS', 'same-build repeat matches') if same else ('FAIL', 'same-build repeat differs')


def _evaluate(row):
    if row.get('caseId') not in CASES:
        raise EvidenceError('caseId: unknown control case')
    case = row['caseId'].split('-')[-1]
    for key in ('runId', 'build', 'gameVersion', 'contentVersion', 'outcome', 'condition', 'note'):
        _text(row.get(key), key)
    _integer(row.get('seed'), 'seed')
    ticks = _integer(row.get('ticks'), 'ticks')
    _hashes(row.get('stateHashes'), ticks)
    if row.get('pathAvailability') not in PATHS:
        raise EvidenceError('pathAvailability: unknown or missing')
    if row.get('verdict') not in ('PASS', 'FAIL', 'INCONCLUSIVE'):
        raise EvidenceError('verdict: unknown or missing')
    for flag in ('blocked', 'observationComplete'):
        if flag in row and type(row[flag]) is not bool:
            raise EvidenceError(f'{flag}: boolean required')
    discrepancy = row.get('discrepancy')
    if not isinstance(discrepancy, dict):
        raise EvidenceError('discrepancy: object required')
    kind = discrepancy.get('type')
    if kind not in ('none', 'stuck_episode', 'stuck_episode_exceeds_threshold',
                    'group_split_unresolved', 'movement_not_resumed', 'blocked'):
        raise EvidenceError('discrepancy.type: unknown or missing')

    episodes, groups, paths = _episode_evidence(discrepancy, ticks)
    result = dict(episodes=episodes)

    def verdict(value, reason):
        return dict(result, verdict=value, reason=reason)

    if (row.get('blocked') or kind == 'blocked' or row['pathAvailability'] in ('blocked', 'unreachable')
            or any(path in ('blocked', 'unreachable') for path in paths) or case == 'L04'):
        return verdict('INCONCLUSIVE', 'blocked case or unreachable goal')
    if case in ('S01', 'S03') and len(groups) < 2:
        raise EvidenceError('S01/S03: observations of both subgroups required')
    if case == 'C03':
        return verdict('INCONCLUSIVE', 'no success-share threshold is defined for this series')
    if case == 'S04' and not episodes:
        return verdict('INCONCLUSIVE', 'S04 requires an observed detector episode')
    if case in ('C01', 'C02'):
        value, reason = _repeat_verdict(row, case)
    else:
        reopened = (row['pathAvailability'] == 'reachable_after_reopen' or case == 'S02'
                    or 'reachable_after_reopen' in paths)
        timed_episodes = episodes
        if reopened:
            reopen = _integer(row.get('reopenTick'), 'reopenTick')
            if reopen >= ticks:
                return verdict('INCONCLUSIVE', 'path did not reopen within the run')
            timed_episodes = [episode for episode in episodes
                              if reopen <= episode['startTick'] < ticks]
            if episodes and not timed_episodes:
                return verdict('INCONCLUSIVE', 'no episode observed wholly after reopening')
        if any(episode['exceedsThreshold'] for episode in timed_episodes):
            value, reason = 'FAIL', 'reachable-goal episode exceeds 10 seconds'
        elif kind == 'movement_not_resumed' and case in ('L02', 'L05', 'S02'):
            if reopened:
                start = _integer(row.get('observationStartTick'), 'observationStartTick')
                if not reopen <= start < ticks:
                    return verdict('INCONCLUSIVE', 'movement observation must start after reopening')
            if row.get('observationComplete') is not True:
                return verdict('INCONCLUSIVE', 'movement-not-resumed requires complete observation')
            value, reason = 'FAIL', 'movement did not resume (no recovery-time threshold applied)'
        elif kind == 'movement_not_resumed':
            value, reason = 'INCONCLUSIVE', 'this case needs timed stuck-episode evidence'
        elif kind == 'group_split_unresolved' and not episodes:
            value, reason = 'INCONCLUSIVE', 'split alone establishes no timed failure'
        else:
            if reopened and not timed_episodes:
                start = _integer(row.get('observationStartTick'), 'observationStartTick')
                if not reopen <= start < ticks:
                    return verdict('INCONCLUSIVE', 'observation must start after reopening')
            value, reason = 'PASS', 'no episode exceeds 10 seconds'
    if value == 'PASS' and row.get('observationComplete') is not True:
        return verdict('INCONCLUSIVE', 'PASS requires explicit complete observation')
    return verdict(value, reason)


def recount_jsonl(text):
    """Parse strict JSONL and recount every row; duplicate run IDs poison all copies."""
    parsed, errors = [], []
    lines = text.split('\n')
    if lines[-1] == '':
        lines.pop()  # A single final LF terminates the last record.
    for line_number, line in enumerate(lines, 1):
        try:
            row = json.loads(line, object_pairs_hook=_unique, parse_constant=_reject,
                             parse_float=_finite_float)
            if not isinstance(row, dict):
                raise EvidenceError('each JSONL line must be an object')
            parsed.append((line_number, row))
        except (ValueError, RecursionError) as error:
            errors.append(f'line {line_number}: {error}')
    if not lines:
        errors.append('empty JSONL input')
    counts = Counter(row['runId'] for _, row in parsed if isinstance(row.get('runId'), str))
    records = []
    for line_number, row in parsed:
        item = dict(line=line_number, runId=row.get('runId'), recordedVerdict=row.get('verdict'),
                    verdict='INCONCLUSIVE', episodes=[], errors=[])
        try:
            if isinstance(row.get('runId'), str) and counts[row['runId']] > 1:
                raise EvidenceError('duplicate runId: all copies are inconclusive')
            item.update(_evaluate(row))
            item['verdictMatches'] = item['verdict'] == row['verdict']
        except (ValueError, TypeError, ArithmeticError, RecursionError) as error:
            item['errors'].append(str(error))
        records.append(item)
    incomplete = bool(errors) or any(row['verdict'] == 'INCONCLUSIVE' or row['errors'] for row in records)
    failed = any(row['verdict'] == 'FAIL' or row.get('verdictMatches') is False for row in records)
    code = 2 if incomplete else 1 if failed else 0
    return dict(status=('PASS', 'FAIL', 'INCONCLUSIVE')[code], exit_code=code, records=records, errors=errors)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('records', type=Path, help='UTF-8 JSONL discrepancy records')
    args = parser.parse_args(argv)
    try:
        result = recount_jsonl(args.records.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError, RecursionError) as error:
        result = dict(status='INCONCLUSIVE', exit_code=2, records=[], errors=[str(error)])
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
