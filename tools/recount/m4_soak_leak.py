"""Classify synthetic M4 soak-series shape; never accept a build or set budgets.

Input: metadata (build, configuration, gameVersion, contentVersion, sha,
warmup_seconds, sample_interval_seconds, conditions) and ordered samples
(time_seconds, cycle_id, conditions and METRICS). Conditions contain machine_id,
resolution, graphics_profile, seed and scenario. Times are seconds, memory is MB.
Only samples at or after warmup_seconds enter the trend. FAIL means at least
one metric never decreases and has positive total growth in that window
(equal steps do not hide a leak; no MB threshold).
"""

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import re
import sys

METRICS = ('process_rss_mb', 'gc_reserved_mb', 'vram_mb')


class InconclusiveDataError(ValueError):
    """The series cannot support a shape verdict."""


def _object(value, field):
    if not isinstance(value, dict):
        raise InconclusiveDataError(f'{field} must be an object')
    return value


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise InconclusiveDataError(f'{field} must be a non-empty string')
    return value


def _number(value, field, positive=False):
    if (type(value) not in (int, float) or
            (isinstance(value, float) and not math.isfinite(value)) or
            value < 0 or (positive and value == 0)):
        raise InconclusiveDataError(f'{field} must be finite and non-negative'
                                    + (' and positive' if positive else ''))
    return Fraction(str(value))


def _conditions(value):
    value = _object(value, 'conditions')
    for key in ('machine_id', 'resolution', 'graphics_profile', 'scenario'):
        _text(value.get(key), key)
    if type(value.get('seed')) is not int:
        raise InconclusiveDataError('seed must be an integer')
    # Validate extra JSON fields too, and compare without Python's True == 1.
    try:
        return json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=True)
    except (ValueError, TypeError) as error:
        raise InconclusiveDataError(str(error)) from error


def _report(status, **fields):
    return dict(status=status, exit_code={'PASS': 0, 'FAIL': 1, 'INCONCLUSIVE': 2}[status],
                scope='series_shape_only', build_acceptance=False,
                absolute_memory_budgets=None, **fields)


def _output_number(value):
    try:
        result = float(value)
    except OverflowError as error:
        raise InconclusiveDataError('calculated result exceeds JSON number range') from error
    if not math.isfinite(result):
        raise InconclusiveDataError('calculated result exceeds JSON number range')
    return result


def recount(data):
    """Validate the entire acquisition before classifying its post-warmup window."""
    data = _object(data, 'root')
    metadata = _object(data.get('metadata'), 'metadata')
    for key in ('build', 'configuration', 'gameVersion', 'contentVersion'):
        _text(metadata.get(key), key)
    if metadata['build'] != 'Windows IL2CPP' or metadata['configuration'] != 'player':
        raise InconclusiveDataError('expected Windows IL2CPP player build')
    if not re.fullmatch(r'[0-9a-fA-F]{40}', _text(metadata.get('sha'), 'sha')):
        raise InconclusiveDataError('sha must be a full 40-digit commit SHA')
    warmup = _number(metadata.get('warmup_seconds'), 'warmup_seconds')
    interval = _number(metadata.get('sample_interval_seconds'), 'sample_interval_seconds', True)
    conditions = _conditions(metadata.get('conditions'))
    samples = data.get('samples')
    if not isinstance(samples, list) or not samples:
        raise InconclusiveDataError('samples must be a non-empty list')
    seen = set()
    previous = None
    window = []
    for sample in samples:
        sample = _object(sample, 'sample')
        cycle = _text(sample.get('cycle_id'), 'cycle_id')
        if cycle in seen:
            raise InconclusiveDataError(f'duplicate cycle_id {cycle!r}')
        seen.add(cycle)
        timestamp = _number(sample.get('time_seconds'), 'time_seconds')
        if previous is not None and timestamp - previous != interval:
            raise InconclusiveDataError('timestamps must increase by sample_interval_seconds')
        previous = timestamp
        if _conditions(sample.get('conditions')) != conditions:
            raise InconclusiveDataError('sample conditions changed')
        values = {key: _number(sample.get(key), key) for key in METRICS}
        if timestamp >= warmup:
            window.append((timestamp, values))
    if len(window) < 3:
        raise InconclusiveDataError('need at least three post-warmup samples for a trend')
    minutes = (window[-1][0] - window[0][0]) / 60
    metrics = {}
    for key in METRICS:
        values = [row[1][key] for row in window]
        delta = values[-1] - values[0]
        metrics[key] = dict(
            delta_mb=_output_number(delta),
            delta_percent=_output_number(delta * 100 / values[0]) if values[0] else None,
            rate_mb_per_minute=_output_number(delta / minutes),
            strictly_increasing=all(b > a for a, b in zip(values, values[1:])),
            nondecreasing_growth=delta > 0 and all(
                b >= a for a, b in zip(values, values[1:])))
    failed = [key for key in METRICS if metrics[key]['nondecreasing_growth']]
    return _report('FAIL' if failed else 'PASS', metrics=metrics, failed_metrics=failed,
                   sample_count=len(window), window_minutes=_output_number(minutes), errors=[])


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InconclusiveDataError(f'duplicate JSON key {key!r}')
        result[key] = value
    return result


def _reject_constant(token):
    raise InconclusiveDataError(f'invalid JSON constant {token!r}')


def _finite_float(token):
    value = float(token)
    if not math.isfinite(value):
        raise InconclusiveDataError('JSON number exceeds finite range')
    return value


def load_json_strict(path):
    with Path(path).open(encoding='utf-8-sig') as handle:
        return json.load(handle, object_pairs_hook=_unique_object,
                         parse_constant=_reject_constant, parse_float=_finite_float)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('series', type=Path, help='UTF-8 JSON series')
    args = parser.parse_args(argv)
    try:
        result = recount(load_json_strict(args.series))
    except (OSError, ValueError, RecursionError) as error:
        result = _report('INCONCLUSIVE', metrics={}, errors=[str(error)])
    # ASCII escapes survive CP1251, ASCII, and redirected Windows consoles.
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
