#!/usr/bin/env python3
"""Independently recalculate A8 JSON; optionally compare a saved report.

Uses only the standard library, never the production lead_time calculator.
Exit 1 means invalid input or a mismatch; unknown observations stay null.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import json
from datetime import datetime, timedelta


def recalculate(data):
    def time(value):
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.utcoffset() != timedelta(0):
            raise ValueError('expected UTC timestamp')
        return parsed

    start, end = [time(t) for t in data['week']]
    if end - start != timedelta(days=7):
        raise ValueError('expected a seven-day interval')

    def elapsed(a, b):
        result = (time(b) - time(a)).total_seconds() / 60
        if result < 0:
            raise ValueError('negative interval')
        return result

    def middle(values):
        values = sorted(values)
        n = len(values)
        return (values[(n - 1) // 2] + values[n // 2]) / 2 if n else None

    def cohort(key, date_key):
        if key not in data:
            return None
        return [v for v in data[key] if start <= time(v[date_key]) < end]

    pulls = cohort('prs', 'first')
    rows = []
    for pr in pulls or []:
        runs = pr.get('checks') or []
        merge, review, contract = (pr.get(k) for k in ('merge', 'review', 'contract'))
        matching = [r for r in pr.get('main_runs', [])
                    if merge and r['sha'] == merge['sha'] and time(r['end']) >= time(merge['at'])]
        green = sorted((r['end'] for r in matching if r['result'] == 'success'), key=time)
        accepted = green[0] if green else None
        valid = bool(runs and review and runs[-1]['sha'] == review['sha'])
        post = [c for c in runs if contract and time(c['push']) >= time(contract['at'])]
        durations = [elapsed(c['push'], c['end']) for c in runs]
        rows.append(dict(
            id=pr['id'], work_minutes=elapsed(pr['first'], pr['opened']) if pr.get('opened') else None,
            checks_minutes=durations, checks_total_minutes=sum(durations) if durations else None,
            review_minutes=elapsed(runs[-1]['push'], review['at']) if valid else None,
            merge_minutes=elapsed(review['at'], merge['at']) if valid and merge else None,
            main_minutes=elapsed(merge['at'], accepted) if accepted else None,
            lead_minutes=elapsed(pr['first'], accepted) if accepted else None,
            state='accepted' if accepted else 'unmerged' if not merge else 'non-green' if matching else 'missing-main',
            contract_to_push_minutes=elapsed(contract['at'], post[0]['push']) if post else None,
            rebases=pr.get('rebases'), reruns=pr.get('reruns')))
    groups = {k: cohort(k, 'first_run' if k == 'acceptance' else 'at')
              for k in ('interventions', 'acceptance', 'defects', 'cycle_samples')}
    for key, id_key in (('interventions', 'id'), ('acceptance', 'task'), ('defects', 'id')):
        values = groups[key]
        if values is not None and len({v[id_key] for v in values}) != len(values):
            raise ValueError('duplicate ' + id_key)
    actions, tests, bugs, cycles = [groups[k] for k in groups]
    for test in tests or []:
        elapsed(test['ready'], test['first_run'])
    leads = [r['lead_minutes'] for r in rows if r['lead_minutes'] is not None]
    failed = sum(t['result'] == 'fail' for t in tests) if tests is not None else None
    passed = sum(t['result'] == 'pass' for t in tests) if tests is not None else None
    escaped = sum(b['detected'] == 'manual_after_green' for b in bugs) if bugs is not None else None
    cycle = middle([c['seconds'] for c in cycles]) if cycles is not None else None
    swap = data.get('swap_with_two_editors')
    def count(items):
        return len(items) if items is not None else None
    def percent(n, items):
        return 100 * n / len(items) if items else None
    def total(field):
        return sum(p[field] for p in pulls) if pulls is not None and all(p.get(field) is not None for p in pulls) else None
    return dict(
        week=data['week'], prs=rows, cohort=count(pulls), accepted=len(leads) if pulls is not None else None,
        incomplete=len(rows) - len(leads) if pulls is not None else None,
        lead_median_minutes=middle(leads), lead_n=len(leads), interventions=count(actions),
        intervention_clicks=sum(a['clicks'] for a in actions) if actions is not None and all('clicks' in a for a in actions) else None,
        acceptance_n=count(tests), false_ready=failed, false_ready_percent=percent(failed, tests),
        first_pass_percent=percent(passed, tests), defects_n=count(bugs), escaped_defects=escaped,
        escaped_defects_percent=percent(escaped, bugs), cycle_median_seconds=cycle, cycle_n=count(cycles),
        swap_with_two_editors=swap,
        signals=dict(interventions_gt_1=len(actions) > 1 if actions is not None else None,
                     false_ready_gt_25_percent=failed / len(tests) > .25 if tests else None,
                     cycle_gt_30_or_swap=True if (cycle is not None and cycle > 30) or swap is True
                     else False if cycle is not None and swap is False else None),
        contract_rechecks=sum(p['reruns'] > 0 for p in pulls) if pulls and all(p.get('reruns') is not None for p in pulls) else None,
        rebases=total('rebases'), reruns=total('reruns'),
        unity_queue_p50_minutes=None, unity_queue_p95_minutes=None)


def verify(data, saved):
    expected = recalculate(data)
    def equal(left, right):
        # JSON booleans are not counts, even though Python considers False == 0.
        if isinstance(left, bool) or isinstance(right, bool):
            return type(left) is type(right) and left == right
        if isinstance(left, dict):
            return isinstance(right, dict) and left.keys() == right.keys() and all(
                equal(left[k], right[k]) for k in left)
        if isinstance(left, list):
            return isinstance(right, list) and len(left) == len(right) and all(
                equal(a, b) for a, b in zip(left, right))
        return left == right
    mismatches = [key for key in expected if key not in saved or not equal(saved[key], expected[key])]
    mismatches.extend(key for key in saved if key not in expected)
    if mismatches:
        raise ValueError('report mismatch: ' + ', '.join(sorted(mismatches)))
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', help='observations JSON')
    parser.add_argument('report', nargs='?', help='optional production report to verify')
    args = parser.parse_args()
    try:
        with open(args.input, encoding='utf-8') as stream:
            data = json.load(stream)
        if args.report:
            with open(args.report, encoding='utf-8') as stream:
                result = verify(data, json.load(stream))
        else:
            result = recalculate(data)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print('recalculate: ' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
