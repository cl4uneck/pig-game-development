"""Recount the SYNTHETIC m4-farm-memory-finalization-cases.md controls.

Usage: python3.12 -B tools/recount/m4_farm_memory.py summary.json
Input is {"schema_version": 1, "cases": [{"id", "before", "journal",
"after", "decision"}, ...]}. See test_m4_farm_memory.fixture for a complete
example. before/after are the document's illustrative farmMemory objects;
journal is {"runOrdinal": 3, "escape_tags": [...], "conditions": [...]}.
This normalization is NOT a RunSave or production save schema.

Required IDs: C-0, C-1, C-2, C-3-applied, C-3-fallback, C-4-old, C-4-new,
C-4-corrupt, C-5, C-6-night, C-6-guest-disconnect, C-6-resume, C-6-stage-save.
C-4-corrupt uses unparseable raw JSON text as before, null as after, and
handled_error as decision. It checks a reported handled parse error only;
checksum recovery and physical atomic writes are outside this recount.
Other decisions are unchanged, finalize, or skip. Repeated journal tags and
conditions count once. Snapshot arrays must match the document exactly.

All controls are fixed independently of submitted results. Missing, duplicate,
unexpected IDs and well-typed mismatches FAIL (1). Malformed summary/schema
is ERROR (2). Complete matching evidence is PASS (0). Output is ASCII JSON,
including errors, so it remains writable with PYTHONIOENCODING=cp1251.
No Sim.Core import, Unity execution, catalog expansion, or production verdict.
"""

import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys

MEASURE = 'countermeasure.welded_gap_v1'
GAP = 'tag.passage.narrow_gap'
VENT = 'tag.passage.vent'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fields(value, names):
    require(isinstance(value, dict) and value.keys() == set(names.split()),
            f'expected object with fields: {names}')


def integer(value):
    require(type(value) is int and value >= 0, 'expected nonnegative integer')


def string(value):
    require(isinstance(value, str) and bool(value.strip()), 'expected nonempty string')


def array(value):
    require(isinstance(value, list), 'expected array')
    return value


def validate_state(value):
    fields(value, 'lastCompletedRunOrdinal observations countermeasures lastApplied')
    integer(value['lastCompletedRunOrdinal'])
    for key, names in [('observations', 'escape_tag observedRunOrdinal'),
                       ('countermeasures', 'id activeFromRunOrdinal expiresBeforeRunOrdinal'),
                       ('lastApplied', 'id runOrdinal')]:
        for row in array(value[key]):
            fields(row, names)
            for name in names.split():
                (string if name in ('id', 'escape_tag') else integer)(row[name])


def as_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'duplicate JSON key: {key!r}')
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f'invalid JSON constant: {value}')


def parse_json(text):
    return json.loads(text, object_pairs_hook=as_object, parse_constant=reject_constant)


def initial_state():
    return {
        'lastCompletedRunOrdinal': 2,
        'observations': [{'escape_tag': GAP, 'observedRunOrdinal': run} for run in (1, 2)],
        'countermeasures': [{'id': MEASURE, 'activeFromRunOrdinal': 3,
                             'expiresBeforeRunOrdinal': 4}],
        'lastApplied': [],
    }


def journal(applied):
    return {'runOrdinal': 3, 'escape_tags': [VENT if applied else GAP],
            'conditions': [MEASURE] if applied else []}


def finalize(before, run):
    """Pure reference transition, limited to this document's single measure.

    Callers pin before/journal to the specified controls; this is not a
    general farm-memory implementation. Build the whole replacement in memory.
    """
    ordinal = run['runOrdinal']
    if ordinal <= before['lastCompletedRunOrdinal']:
        return deepcopy(before), 'skip'
    result = deepcopy(before)
    observed = {(row['escape_tag'], row['observedRunOrdinal'])
                for row in result['observations']}
    for tag in sorted(set(run['escape_tags'])):
        if (tag, ordinal) not in observed:
            result['observations'].append({'escape_tag': tag, 'observedRunOrdinal': ordinal})
    result['observations'] = [row for row in result['observations']
                              if ordinal - 2 <= row['observedRunOrdinal'] <= ordinal]
    applied = MEASURE in run['conditions']
    if applied:
        result['lastApplied'] = [row for row in result['lastApplied'] if row['id'] != MEASURE]
        result['lastApplied'].append({'id': MEASURE, 'runOrdinal': ordinal})
    result['countermeasures'] = ([{'id': MEASURE, 'activeFromRunOrdinal': ordinal + 1,
                                   'expiresBeforeRunOrdinal': ordinal + 2}]
                                 if not applied and GAP in run['escape_tags'] else [])
    result['lastCompletedRunOrdinal'] = ordinal
    return result, 'finalize'


def controls():
    old = initial_state()
    new, _ = finalize(old, journal(True))
    result = {
        'C-0': (old, True, 'unchanged'),
        'C-1': (old, True, 'finalize'),
        'C-2': (old, False, 'finalize'),
        'C-3-applied': (old, True, 'finalize'),
        'C-3-fallback': (old, False, 'finalize'),
        'C-4-old': (old, True, 'finalize'),
        'C-4-new': (new, True, 'skip'),
        'C-4-corrupt': (None, True, 'handled_error'),
        'C-5': (new, True, 'skip'),
    }
    for action in ('night', 'guest-disconnect', 'resume', 'stage-save'):
        result[f'C-6-{action}'] = (old, True, 'unchanged')
    return result


def validate_case(row):
    fields(row, 'id before journal after decision')
    string(row['id'])
    string(row['decision'])
    for side in ('before', 'after'):
        value = row[side]
        # Raw corrupted JSON and null are permitted only on the corrupt control.
        if row['id'] == 'C-4-corrupt' and (value is None or isinstance(value, str)):
            continue
        validate_state(value)
    run = row['journal']
    fields(run, 'runOrdinal escape_tags conditions')
    integer(run['runOrdinal'])
    for key in ('escape_tags', 'conditions'):
        for value in array(run[key]):
            string(value)


def recount(report):
    fields(report, 'schema_version cases')
    require(type(report['schema_version']) is int and report['schema_version'] == 1,
            'expected schema_version 1')
    rows = array(report['cases'])
    for row in rows:
        validate_case(row)
    expected = controls()
    counts = Counter(row['id'] for row in rows)
    duplicates = sorted(key for key, count in counts.items() if count > 1)
    missing = sorted(expected.keys() - counts.keys())
    unexpected = sorted(counts.keys() - expected.keys())
    # Never choose first/last duplicate: exclude all copies from credit.
    unique = {row['id']: row for row in rows if counts[row['id']] == 1}
    results = []
    for case_id, (before, applied, decision) in sorted(expected.items()):
        run = journal(applied)
        after = (None if decision == 'handled_error' else deepcopy(before)
                 if decision == 'unchanged' else finalize(before, run)[0])
        row = unique.get(case_id)
        errors = []
        if counts[case_id] != 1:
            errors.append('missing' if counts[case_id] == 0 else 'duplicate')
        else:
            if decision == 'handled_error':
                damaged = isinstance(row['before'], str)
                if damaged:
                    try:
                        parse_json(row['before'])
                    except (ValueError, RecursionError):
                        pass
                    else:
                        damaged = False
                if not damaged:
                    errors.append('before must contain unparseable raw JSON')
            elif row['before'] != before:
                errors.append('before differs from document')
            actual_run = row['journal']
            if (actual_run['runOrdinal'] != run['runOrdinal'] or
                    set(actual_run['escape_tags']) != set(run['escape_tags']) or
                    set(actual_run['conditions']) != set(run['conditions'])):
                errors.append('journal differs from control')
            if row['after'] != after:
                errors.append('after differs from reference transition')
            if row['decision'] != decision:
                errors.append('incorrect finalization decision')
        results.append({'id': case_id, 'ok': not errors, 'errors': errors,
                        'expected_after': after, 'expected_decision': decision})
    failed = [row['id'] for row in results if not row['ok']]
    return {'verdict': 'FAIL' if failed or unexpected else 'PASS',
            'synthetic_only': True, 'expected': len(expected),
            'passed': len(expected) - len(failed), 'missing': missing,
            'duplicates': duplicates, 'unexpected': unexpected,
            'failed': failed, 'cases': results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('summary', type=Path)
    args = parser.parse_args(argv)
    try:
        report = parse_json(args.summary.read_text(encoding='utf-8'))
        result = recount(report)
    except (OSError, ValueError, RecursionError) as error:
        result = {'verdict': 'ERROR', 'error': str(error), 'synthetic_only': True}
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return {'PASS': 0, 'FAIL': 1, 'ERROR': 2}[result['verdict']]


if __name__ == '__main__':
    sys.exit(main())
