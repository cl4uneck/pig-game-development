"""Synthetic checks for the QA recount; these are not simulation evidence."""
import sys
sys.dont_write_bytecode = True

from copy import deepcopy
import itertools
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.recount import m4_herd_leader_loss as recount

SCRIPT = Path(__file__).with_name('m4_herd_leader_loss.py')
ROOT = Path(__file__).resolve().parents[2]


def record(case='L03', intervals=300):
    return dict(caseId='M4LL-' + case, runId='run-1', seed=148170,
                build='abc123', gameVersion='1', contentVersion='1', ticks=1000,
                outcome='incomplete', condition='leader_removed', stateHashes={'1000': 'hash'},
                pathAvailability='reachable', observationComplete=True,
                discrepancy=dict(type='stuck_episode', pigId=47, startTick=0,
                                 endTick=intervals, durationSec=intervals / 30,
                                 thresholdSec=10, tickHz=30, goal='group_goal'),
                verdict='FAIL' if intervals > 300 else 'PASS', note='Проверка 🐷')


def report(*rows):
    return recount.recount_jsonl('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows))


class RecountTests(unittest.TestCase):
    def test_s04_boundaries_and_all_ordinary_cases(self):
        for case, intervals in itertools.product(('L01', 'L02', 'L03', 'S04'), (299, 300, 301)):
            with self.subTest(case=case, intervals=intervals):
                result = report(record(case, intervals))
                self.assertEqual(result['exit_code'], int(intervals > 300))
                self.assertEqual(result['records'][0]['verdict'], 'FAIL' if intervals > 300 else 'PASS')
                self.assertEqual(result['records'][0]['episodes'][0]['exceedsThreshold'], intervals > 300)

    def test_duration_mismatch_and_fixed_threshold(self):
        for key, value in (('durationSec', 9.9), ('thresholdSec', 30)):
            row = record()
            row['discrepancy'][key] = value
            self.assertEqual(report(row)['exit_code'], 2)

    def test_episode_types_and_numbers(self):
        for key, values in {'startTick': [-1, True, 0.0, '0'],
                            'endTick': [-1, 1001, False, '300'],
                            'tickHz': [0, -30, True, '30'],
                            'durationSec': [-1, True, '10'],
                            'pigId': [True, -1], 'goal': ['', None]}.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    row = record()
                    row['discrepancy'][key] = value
                    self.assertEqual(report(row)['exit_code'], 2)
        row = record()
        row['discrepancy'].update(startTick=400, endTick=300)
        self.assertEqual(report(row)['exit_code'], 2)

    def test_incomplete_metadata_and_observation(self):
        for key in record():
            with self.subTest(key=key):
                row = record()
                del row[key]
                self.assertEqual(report(row)['exit_code'], 2)
        for value in (False, None, 1, 'true'):
            row = record()
            row['observationComplete'] = value
            self.assertEqual(report(row)['exit_code'], 2)
        # A witnessed long episode is sufficient to fail without a full PASS window.
        row = record(intervals=301)
        del row['observationComplete']
        self.assertEqual(report(row)['exit_code'], 1)

    def test_invalid_metadata(self):
        for key, value in (('caseId', 'M4LL-X01'), ('runId', ''), ('seed', True),
                           ('ticks', -1), ('stateHashes', []), ('stateHashes', {}),
                           ('stateHashes', {'1001': 'h'}), ('stateHashes', {'x': 'h'}),
                           ('stateHashes', {'1': ''}), ('verdict', 'pass'),
                           ('pathAvailability', 'maybe'), ('discrepancy', []),
                           ('discrepancy', {'type': 'mystery'})):
            with self.subTest(key=key, value=value):
                row = record()
                row[key] = value
                self.assertEqual(report(row)['exit_code'], 2)

    def test_unreachable_and_blocked_never_pass_or_fail(self):
        for path, case in itertools.product(('unreachable', 'blocked'), ('L04', 'L05', 'L03')):
            row = record(case, 360)
            row['pathAvailability'] = path
            self.assertEqual(report(row)['records'][0]['verdict'], 'INCONCLUSIVE')
            self.assertEqual(report(row)['exit_code'], 2)
        row = record('L04')
        self.assertEqual(report(row)['exit_code'], 2)
        row = record('L05')
        row['blocked'] = True
        self.assertEqual(report(row)['exit_code'], 2)

    def test_claimed_verdict_does_not_override_recount(self):
        row = record(intervals=301)
        row['verdict'] = 'PASS'
        self.assertEqual(report(row)['exit_code'], 1)
        row = record()
        row['verdict'] = 'FAIL'
        self.assertEqual(report(row)['exit_code'], 1)

    def test_s02_reopen_window(self):
        for start, expected in ((0, 2), (100, 1), (101, 1)):
            row = record('S02', 360)
            row['pathAvailability'] = 'reachable_after_reopen'
            row['reopenTick'] = 100
            row['discrepancy'].update(startTick=start, endTick=start + 360)
            self.assertEqual(report(row)['exit_code'], expected)
        row.pop('reopenTick')
        self.assertEqual(report(row)['exit_code'], 2)
        row = record('S02')
        row['pathAvailability'] = 'reachable_after_reopen'
        row['discrepancy'] = dict(type='group_split_unresolved')
        row['verdict'] = 'INCONCLUSIVE'
        self.assertEqual(report(row)['exit_code'], 2)

    def test_s02_qualitative_failure_requires_post_reopen_observation(self):
        row = record('S02')
        row.update(pathAvailability='reachable_after_reopen', reopenTick=100,
                   verdict='FAIL', discrepancy=dict(type='movement_not_resumed'))
        self.assertEqual(report(row)['exit_code'], 2)
        for start, expected in ((0, 2), (100, 1), (1000, 2)):
            row['observationStartTick'] = start
            self.assertEqual(report(row)['exit_code'], expected)
        row['observationStartTick'] = 100
        row['observationComplete'] = False
        self.assertEqual(report(row)['exit_code'], 2)

    def test_s04_requires_detector_episode(self):
        row = record('S04')
        row['discrepancy'] = dict(type='none', episodes=[])
        self.assertEqual(report(row)['exit_code'], 2)
        self.assertEqual(report(row)['records'][0]['verdict'], 'INCONCLUSIVE')

    def test_s02_mixed_episodes_use_only_post_reopen_evidence(self):
        row = record('S02', 360)
        before = deepcopy(row['discrepancy'])
        after = deepcopy(before)
        after.update(startTick=150, endTick=510)
        row.update(pathAvailability='reachable_after_reopen', reopenTick=100)
        row['discrepancy'] = dict(type='group_split_unresolved', episodes=[before, after])
        for episodes in itertools.permutations([before, after]):
            row['discrepancy']['episodes'] = list(episodes)
            result = report(row)
            self.assertEqual(result['exit_code'], 1)
            self.assertEqual(result['records'][0]['verdict'], 'FAIL')
        after.update(endTick=450, durationSec=10)
        row['verdict'] = 'PASS'
        self.assertEqual(report(row)['exit_code'], 0)

    def test_s02_qualitative_window_is_checked_even_with_episodes(self):
        row = record('S02')
        episode = row['discrepancy']
        episode.update(startTick=100, endTick=400)
        row.update(pathAvailability='reachable_after_reopen', reopenTick=100,
                   verdict='FAIL', discrepancy=dict(type='movement_not_resumed', episodes=[episode]))
        for start in (None, 0, 1000):
            row['observationStartTick'] = start
            self.assertEqual(report(row)['exit_code'], 2)
        row['observationStartTick'] = 100
        self.assertEqual(report(row)['exit_code'], 1)

    def test_multiple_episodes_and_subgroups(self):
        for case in ('S01', 'S03'):
            row = record(case)
            episode = row['discrepancy']
            row['discrepancy'] = dict(type='group_split_unresolved', subgroups=[
                dict(count=34, goal='a', pathAvailability='reachable', episodes=[episode]),
                dict(count=66, goal='b', pathAvailability='reachable', episodes=[]),
            ])
            self.assertEqual(report(row)['exit_code'], 0)
            row['discrepancy']['subgroups'][1]['pathAvailability'] = 'unreachable'
            self.assertEqual(report(row)['exit_code'], 2)
            row['discrepancy']['subgroups'][1]['pathAvailability'] = 'reachable'
            row['discrepancy']['subgroups'][1]['episodes'] = [record(intervals=301)['discrepancy']]
            row['verdict'] = 'FAIL'
            self.assertEqual(report(row)['exit_code'], 1)
            row['discrepancy']['subgroups'].pop()
            self.assertEqual(report(row)['exit_code'], 2)

    def test_no_recovery_time_threshold(self):
        for seconds in (0, 10, 10000):
            row = record('L05')
            row['discrepancy'] = dict(type='none', recoverySec=seconds)
            self.assertEqual(report(row)['exit_code'], 0)
        row['discrepancy'] = dict(type='movement_not_resumed')
        row['verdict'] = 'FAIL'
        self.assertEqual(report(row)['exit_code'], 1)

    def test_repeatability_cases(self):
        row = record('C01')
        row.update(runtime='python-test', commands=['step(1000)'])
        row['discrepancy'] = dict(type='none')
        row['repeat'] = {key: deepcopy(row[key]) for key in
                         ('seed', 'build', 'runtime', 'commands', 'stateHashes', 'ticks', 'outcome')}
        self.assertEqual(report(row)['exit_code'], 0)
        row['repeat']['stateHashes']['1000'] = 'different'
        row['verdict'] = 'FAIL'
        self.assertEqual(report(row)['exit_code'], 1)
        row['repeat']['build'] = 'other'
        self.assertEqual(report(row)['exit_code'], 2)
        row['repeat']['build'] = row['build']
        row['caseId'] = 'M4LL-C02'
        row['repeat']['verdict'] = 'PASS'
        self.assertEqual(report(row)['exit_code'], 2)
        row['repeat']['verdict'] = 'FAIL'
        self.assertEqual(report(row)['exit_code'], 2)
        row['caseId'] = 'M4LL-C03'
        self.assertEqual(report(row)['exit_code'], 2)

    def test_c02_requires_matching_observed_discrepancies(self):
        row = record('C02', 360)
        row.update(runtime='test', commands=['step'])
        row['repeat'] = {key: deepcopy(row[key]) for key in
                         ('seed', 'build', 'runtime', 'commands', 'stateHashes', 'ticks',
                          'outcome', 'verdict', 'condition', 'pathAvailability', 'discrepancy')}
        self.assertEqual(report(row)['exit_code'], 1)
        for key, value in (('discrepancy', None), ('discrepancy', {'type': 'none'}),
                           ('pathAvailability', 'unreachable'), ('condition', 'other')):
            with self.subTest(key=key, value=value):
                changed = deepcopy(row)
                changed['repeat'][key] = value
                self.assertEqual(report(changed)['exit_code'], 2)
        for key, value in (('pigId', 48), ('goal', 'other'), ('durationSec', 11),
                           ('startTick', 1)):
            changed = deepcopy(row)
            changed['repeat']['discrepancy'][key] = value
            self.assertEqual(report(changed)['exit_code'], 2)
        for discrepancy in ({'type': 'none'}, record(intervals=300)['discrepancy']):
            changed = deepcopy(row)
            changed['discrepancy'] = changed['repeat']['discrepancy'] = discrepancy
            self.assertEqual(report(changed)['exit_code'], 2)

    def test_untimed_diagnostic_is_not_a_pass(self):
        row = record('L03')
        row['discrepancy'] = dict(type='movement_not_resumed')
        self.assertEqual(report(row)['exit_code'], 2)

    def test_repeat_missing_checkpoint_is_not_hash_mismatch(self):
        row = record('C01')
        row.update(runtime='test', commands=['step'])
        row['discrepancy'] = dict(type='none')
        row['repeat'] = {key: deepcopy(row[key]) for key in
                         ('seed', 'build', 'runtime', 'commands', 'stateHashes', 'ticks', 'outcome')}
        row['repeat']['stateHashes'] = {'500': 'hash'}
        self.assertEqual(report(row)['exit_code'], 2)

    def test_duplicates_are_order_independent_even_when_one_is_invalid(self):
        valid = record()
        invalid = {'runId': valid['runId']}
        for rows in itertools.permutations((valid, invalid)):
            result = report(*rows)
            self.assertEqual(result['exit_code'], 2)
            self.assertTrue(all('duplicate runId' in r['errors'][0] for r in result['records']))

    def test_unicode_separators_inside_json_strings_are_not_record_boundaries(self):
        row = record()
        row['note'] = 'pig\u2028herd\u0085goal'
        self.assertEqual(report(row)['exit_code'], 0)
        self.assertEqual(recount.recount_jsonl(json.dumps(row) + '\r\n')['exit_code'], 0)

    def test_strict_jsonl(self):
        for text in ('', '\n', '{}\n\n{}', '[]', 'null', 'true', '1',
                     '{', '{} {}', '#comment', '{"x":NaN}', '{"x":Infinity}',
                     '{"x":1e999}', '{"x":1,"x":2}', '{"nested":{"a":1,"a":2}}'):
            with self.subTest(text=text):
                self.assertEqual(recount.recount_jsonl(text)['exit_code'], 2)

    def test_aggregate_error_precedence(self):
        good, bad = record(), record(intervals=301)
        bad['runId'] = 'bad'
        self.assertEqual(report(good, bad)['exit_code'], 1)
        missing = {'runId': 'missing'}
        self.assertEqual(report(good, bad, missing)['exit_code'], 2)

    def test_source_examples_are_read_without_treating_notes_as_evidence(self):
        source = ROOT / 'docs/qa/m4-herd-leader-loss-cases.md'
        read_text = Path.read_text

        def cp1251_default(path, *args, **kwargs):
            kwargs.setdefault('encoding', 'cp1251')
            return read_text(path, *args, **kwargs)

        with patch.object(Path, 'read_text', cp1251_default):
            text = source.read_text(encoding="utf-8")
        examples = text.split('```jsonl\n')[1].split('```')[0]
        result = recount.recount_jsonl(examples)
        self.assertEqual([r['verdict'] for r in result['records']],
                         ['FAIL', 'INCONCLUSIVE', 'INCONCLUSIVE'])
        self.assertEqual(result['exit_code'], 2)


class CliTests(unittest.TestCase):
    def run_cli(self, text, encoding='utf-8'):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'свиньи.jsonl'
            path.write_text(text, encoding='utf-8')
            return subprocess.run([sys.executable, '-B', str(SCRIPT), str(path)],
                                  capture_output=True, env={**os.environ, 'PYTHONIOENCODING': encoding})

    def test_cli_codes_and_cp1251(self):
        for row, expected in ((record(), 0), (record(intervals=301), 1), ({}, 2)):
            for encoding in ('utf-8', 'cp1251'):
                with self.subTest(expected=expected, encoding=encoding):
                    proc = self.run_cli(json.dumps(row), encoding)
                    self.assertEqual(proc.returncode, expected, proc.stderr)
                    self.assertEqual(proc.stderr, b'')
                    proc.stdout.decode('ascii')
                    self.assertEqual(json.loads(proc.stdout)['exit_code'], expected)

    def test_unicode_error_is_ascii_safe(self):
        row = record()
        row['discrepancy']['goal'] = None
        proc = self.run_cli(json.dumps(row), 'cp1251')
        self.assertEqual(proc.returncode, 2)
        proc.stdout.decode('ascii')
        proc = self.run_cli('{"🐷":1,"🐷":2}', 'cp1251')
        self.assertEqual(proc.returncode, 2)
        self.assertIn('🐷', json.loads(proc.stdout)['errors'][0])

    def test_missing_file_and_invalid_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '🐷.jsonl'
            for exists in (False, True):
                if exists:
                    path.write_bytes(b'\xff')
                proc = subprocess.run([sys.executable, '-B', str(SCRIPT), str(path)],
                                      capture_output=True, env={**os.environ, 'PYTHONIOENCODING': 'cp1251'})
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(json.loads(proc.stdout)['status'], 'INCONCLUSIVE')


if __name__ == '__main__':
    unittest.main()
