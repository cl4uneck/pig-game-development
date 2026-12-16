#!/usr/bin/env python3
"""Calculate a weekly report from observed events (JSON on stdin or a file).

See docs/qa/m1b-lead-time-fixture.md for the input schema. Missing collections
mean unknown coverage, not zero. Times are UTC ISO 8601; intervals are minutes.
A success in checks/main_runs must represent the entire required check set.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import json
import statistics
from datetime import datetime, timedelta, timezone


def timestamp(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None or dt.utcoffset() != timedelta(0):
        raise ValueError('timestamps must be UTC: ' + value)
    return dt


def minutes(start, end):
    value = (timestamp(end) - timestamp(start)).total_seconds() / 60
    if value < 0:
        raise ValueError('negative interval: %s to %s' % (start, end))
    return value


def median(values):
    return statistics.median(values) if values else None


def report(data):
    start, end = map(timestamp, data['week'])
    if end - start != timedelta(days=7):
        raise ValueError('week must be a seven-day half-open interval')
    def in_week(value):
        return start <= timestamp(value) < end
    prs = [p for p in data.get('prs', []) if in_week(p['first'])]
    rows = []
    for pr in prs:
        checks = pr.get('checks') or []
        durations = [minutes(c['push'], c['end']) for c in checks]
        last = checks[-1] if checks else None
        review = pr.get('review')
        merge = pr.get('merge')
        valid_review = bool(last and review and last['sha'] == review['sha'])
        green = []
        if merge:
            green = [r['end'] for r in pr.get('main_runs', [])
                     if r['sha'] == merge['sha'] and r['result'] == 'success'
                     and timestamp(r['end']) >= timestamp(merge['at'])]
        accepted = min(green, key=timestamp) if green else None
        matching = [r for r in pr.get('main_runs', []) if merge and r['sha'] == merge['sha'] and timestamp(r['end']) >= timestamp(merge['at'])]
        contract = pr.get('contract')
        post_contract = [c for c in checks if contract and timestamp(c['push']) >= timestamp(contract['at'])]
        rows.append({'id': pr['id'], 'work_minutes': minutes(pr['first'], pr['opened']) if pr.get('opened') else None,
                     'checks_minutes': durations, 'checks_total_minutes': sum(durations) if durations else None,
                     'review_minutes': minutes(last['push'], review['at']) if valid_review else None,
                     'merge_minutes': minutes(review['at'], merge['at']) if valid_review and merge else None,
                     'main_minutes': minutes(merge['at'], accepted) if accepted else None,
                     'lead_minutes': minutes(pr['first'], accepted) if accepted else None,
                     'state': 'accepted' if accepted else ('unmerged' if not merge else 'non-green' if matching else 'missing-main'),
                     'contract_to_push_minutes': minutes(contract['at'], post_contract[0]['push']) if post_contract else None,
                     'rebases': pr.get('rebases'), 'reruns': pr.get('reruns')})
    def events(name, field='at'):
        return [x for x in data[name] if in_week(x[field])] if name in data else None
    interventions = events('interventions')
    acceptance = events('acceptance', 'first_run')
    defects = events('defects')
    cycles = events('cycle_samples')
    def unique(items, key):
        if items is not None and len({x[key] for x in items}) != len(items):
            raise ValueError('duplicate ' + key)
    unique(interventions, 'id'); unique(acceptance, 'task'); unique(defects, 'id')
    if acceptance is not None:
        for a in acceptance: minutes(a['ready'], a['first_run'])
    leads = [r['lead_minutes'] for r in rows if r['lead_minutes'] is not None]
    false = sum(a['result'] == 'fail' for a in acceptance) if acceptance is not None else None
    escaped = sum(d['detected'] == 'manual_after_green' for d in defects) if defects is not None else None
    cycle_median = median([c['seconds'] for c in cycles]) if cycles is not None else None
    return {'week': data['week'], 'prs': rows, 'cohort': len(rows) if 'prs' in data else None,
            'accepted': len(leads) if 'prs' in data else None, 'incomplete': len(rows)-len(leads) if 'prs' in data else None,
            'lead_median_minutes': median(leads), 'lead_n': len(leads),
            'interventions': len(interventions) if interventions is not None else None,
            'intervention_clicks': sum(x.get('clicks', 0) for x in interventions) if interventions is not None and all('clicks' in x for x in interventions) else None,
            'acceptance_n': len(acceptance) if acceptance is not None else None, 'false_ready': false,
            'false_ready_percent': 100 * false / len(acceptance) if acceptance else None,
            'first_pass_percent': 100 * sum(a['result'] == 'pass' for a in acceptance) / len(acceptance) if acceptance else None,
            'defects_n': len(defects) if defects is not None else None, 'escaped_defects': escaped,
            'escaped_defects_percent': 100 * escaped / len(defects) if defects else None,
            'cycle_median_seconds': cycle_median, 'cycle_n': len(cycles) if cycles is not None else None,
            'swap_with_two_editors': data.get('swap_with_two_editors'),
            'signals': {'interventions_gt_1': len(interventions) > 1 if interventions is not None else None,
                        'false_ready_gt_25_percent': false / len(acceptance) > .25 if acceptance else None,
                        'cycle_gt_30_or_swap': True if (cycle_median is not None and cycle_median > 30) or data.get('swap_with_two_editors') is True else False if cycle_median is not None and data.get('swap_with_two_editors') is False else None},
            'contract_rechecks': sum(p['reruns'] > 0 for p in prs) if prs and all(p.get('reruns') is not None for p in prs) else None,
            'rebases': sum(p['rebases'] for p in prs) if all(p.get('rebases') is not None for p in prs) and 'prs' in data else None,
            'reruns': sum(p['reruns'] for p in prs) if all(p.get('reruns') is not None for p in prs) and 'prs' in data else None,
            'unity_queue_p50_minutes': None, 'unity_queue_p95_minutes': None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', nargs='?', help='JSON file; stdin if omitted')
    args = parser.parse_args()
    try:
        if args.input:
            with open(args.input, encoding='utf-8') as f: data = json.load(f)
        else: data = json.load(sys.stdin)
        print(json.dumps(report(data), ensure_ascii=False, indent=2))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print('lead_time: %s' % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
