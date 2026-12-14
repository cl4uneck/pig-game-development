"""Synthetic acceptance evidence only; no Unity runs are represented here."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount import m5_transition_500 as verifier


def fixture():
    seeds = list(range(500))
    header = {
        'runId': 'synthetic',
        'reproducibility': {
            'repoBase': {'commitSha': 'a' * 40, 'branch': 'main', 'treeDirty': False},
            'repoDevelopment': {'commitSha': 'b' * 40, 'branch': 'main', 'treeDirty': False},
            'runnerVersion': 'runner-1',
            'simulatorVersion': {'contentVersion': 1, 'gameVersion': 'test-1'}},
        'config': {'configFile': 'content/synthetic.json', 'configSha256': 'c' * 64,
                   'ticksLimit': 100, 'timeoutPerSeedSec': 10},
        'seeds': {'count': 500, 'specType': 'range', 'range': {'start': 0, 'end': 499}, 'replaced': []},
        'results': {'total': 500, 'passed': 500, 'failed': 0, 'anomalous': 0}}
    reports = [{'seed': s, 'runId': 'synthetic', 'runnerVersion': 'runner-1',
                'contentVersion': 1, 'gameVersion': 'test-1', 'ticks': 30,
                'outcome': 'success', 'errors': [],
                'stateHashes': [{'tick': 10, 'hash': 'a' * 64}, {'tick': 20, 'hash': 'b' * 64}],
                'transition': {'fromStage': 1, 'toStage': 2, 'startTick': 10,
                               'stableTick': 20, 'stableStage': 2}} for s in seeds]
    bundle = {'summary': [{'seed': s, 'status': 'transition_ok'} for s in seeds], 'reports': reports}
    return seeds, header, bundle


class AcceptanceTests(unittest.TestCase):
    def check(self, data, rule=None):
        result = verifier.verify(*data)
        self.assertEqual('FAIL' if rule else 'PASS', result['verdict'], result)
        if rule:
            self.assertIn(rule, result['rules'])
        return result

    def test_k1_pass(self):
        result = self.check(fixture())
        self.assertEqual({'passed': 500, 'failed': 0, 'anomalous': 0}, result['results'])
        self.assertEqual(500, result['denominator'])

    def test_k2_missing(self):
        data = fixture()
        for key in ('summary', 'reports'):
            data[2][key].pop(217)
        result = self.check(data, 'R5')
        self.assertEqual(499, result['results']['passed'])
        self.assertEqual('no_report', result['classifications'][217]['status'])

    def test_k3_duplicate(self):
        data = fixture()
        data[2]['summary'].append(copy.deepcopy(data[2]['summary'][217]))
        self.check(data, 'R3')

    def test_range_rejects_unhashed_list(self):
        data = fixture()
        data[0][217] = 4999
        data[1]['seeds']['range'] = list(data[0])
        for key in ('summary', 'reports'):
            data[2][key][217]['seed'] = 4999
        self.check(data, 'R2')
        for bounds in ({'start': True, 'end': 500}, {'start': 0.0, 'end': 499},
                       {'start': 0, 'end': '499'}, {'start': 0},
                       {'start': 0, 'end': 499, 'extra': 1}):
            with self.subTest(bounds=bounds):
                data = fixture()
                data[1]['seeds']['range'] = bounds
                self.check(data, 'R2')

    def test_config_file_and_hash_required(self):
        for field, values in (
                ('configFile', (None, '', '  ', 1)),
                ('configSha256', (None, '', 'not-a-hash', 'c' * 63, 'z' * 64, 1))):
            for value in values:
                with self.subTest(field=field, value=value):
                    data = fixture()
                    data[1]['config'][field] = value
                    self.check(data, 'R6')
            data = fixture()
            del data[1]['config'][field]
            self.check(data, 'R6')

    def test_missing_evidence_counts_as_failed(self):
        for missing_summary in (False, True):
            with self.subTest(missing_summary=missing_summary):
                data = fixture()
                data[2]['reports'].pop(217)
                if missing_summary:
                    data[2]['summary'].pop(217)
                else:
                    data[2]['summary'][217]['status'] = 'no_report'
                data[1]['results'].update(passed=499, failed=1)
                result = self.check(data, 'R6')
                self.assertEqual({'passed': 499, 'failed': 1, 'anomalous': 0}, result['results'])
                self.assertEqual({'seed': 217, 'status': 'no_report', 'anomalous': False},
                                 result['classifications'][217])
                self.assertNotIn('R7', result['rules'])

    def test_crash_and_timeout_without_transition(self):
        for outcome in ('timeout', 'crashed'):
            for absent in (('transition',), ('transition', 'stateHashes')):
                with self.subTest(outcome=outcome, absent=absent):
                    data = fixture()
                    data[2]['reports'][217]['outcome'] = outcome
                    for field in absent:
                        del data[2]['reports'][217][field]
                    data[2]['summary'][217]['status'] = 'crashed'
                    data[1]['results'].update(passed=499, failed=1)
                    result = self.check(data, 'R6')
                    self.assertEqual('crashed', result['classifications'][217]['status'])
                    self.assertEqual({'passed': 499, 'failed': 1, 'anomalous': 0}, result['results'])
                    self.assertNotIn('R7', result['rules'])

    def test_k4_replacement(self):
        data = fixture()
        data[1]['seeds']['replaced'] = [{'from': 217, 'to': 4999}]
        for key in ('summary', 'reports'):
            data[2][key][217]['seed'] = 4999
        self.check(data, 'R4')

    def test_k5_stuck(self):
        data = fixture()
        data[2]['reports'][217]['ticks'] = 20
        data[2]['summary'][217]['status'] = 'stuck'
        self.check(data, 'R5')

    def test_k6_half_run(self):
        data = fixture()
        data[0][:] = data[0][:250]
        data[1]['seeds']['count'] = 250
        self.check(data, 'R2')

    def test_r1_fields(self):
        for repo in ('repoBase', 'repoDevelopment'):
            for field, value in [('commitSha', 'a'*39), ('commitSha', 'z'*40),
                                 ('branch', ''), ('treeDirty', 0), ('treeDirty', True)]:
                with self.subTest(repo=repo, field=field, value=value):
                    data = fixture()
                    data[1]['reproducibility'][repo][field] = value
                    self.check(data, 'R1')

    def test_r2_list_hash_and_range(self):
        data = fixture()
        raw = json.dumps(data[0]).encode()
        data[1]['seeds'].update(specType='list', listSha256=hashlib.sha256(raw).hexdigest())
        self.assertEqual('PASS', verifier.verify(*data, seeds_bytes=raw)['verdict'])
        self.check(data, 'R2')  # no original file bytes
        self.assertIn('R2', verifier.verify(*data, seeds_bytes=raw+b' ')['rules'])
        for value in (True, 499, '500'):
            bad = fixture()
            bad[1]['seeds']['count'] = value
            self.check(bad, 'R2')
        data = fixture()
        data[0][217] = 216
        self.check(data, 'R2')
        data = fixture()
        data[1]['seeds']['range']['end'] = 500
        self.check(data, 'R2')

    def test_r6_summary_disagreement(self):
        data = fixture()
        data[2]['summary'][0]['status'] = 'crashed'
        self.check(data, 'R6')

    def test_r7_counts_are_strict(self):
        for field in ('total', 'passed', 'failed', 'anomalous'):
            for value in (True, -1, 1.0, '0', None):
                with self.subTest(field=field, value=value):
                    data = fixture()
                    data[1]['results'][field] = value
                    self.check(data, 'R7')

    def test_r8_runtime_and_run_identity(self):
        for field, value in [('runId', 'other'), ('runnerVersion', 'other'),
                             ('contentVersion', 2), ('contentVersion', True), ('gameVersion', 'other')]:
            data = fixture()
            data[2]['reports'][217][field] = value
            self.check(data, 'R8')
        for field in ('runnerVersion', 'simulatorVersion'):
            data = fixture()
            del data[1]['reproducibility'][field]
            self.check(data, 'R8')

    def test_incomplete_report_is_not_success(self):
        for field in fixture()[2]['reports'][0]:
            data = fixture()
            del data[2]['reports'][217][field]
            with self.subTest(field=field):
                result = self.check(data, 'R6')
                self.assertLess(result['results']['passed'], 500)

    def test_transition_and_hash_validation(self):
        mutations = [('fromStage', 2), ('toStage', 1), ('stableStage', 1),
                     ('startTick', True), ('startTick', -1), ('stableTick', 10),
                     ('stableTick', 30), ('stableTick', '20')]
        for key, value in mutations:
            data = fixture()
            data[2]['reports'][217]['transition'][key] = value
            self.check(data, 'R5')
        for value in ([], [{'tick': 10, 'hash': ''}], [{'tick': True, 'hash': 'a'*64}]):
            data = fixture()
            data[2]['reports'][217]['stateHashes'] = value
            self.check(data, 'R5')

    def test_continuing_ticks_required(self):
        report = fixture()[2]['reports'][217]
        report['ticks'] = report['transition']['stableTick']
        self.assertEqual('stuck', verifier.classify(report, 100))
        report['ticks'] += 1
        self.assertEqual('transition_ok', verifier.classify(report, 100))

    def test_seed_range_input(self):
        data = fixture()
        self.assertEqual('PASS', verifier.verify({'start': 0, 'end': 499}, *data[1:])['verdict'])
        for value in (True, '0', 0.0):
            self.assertEqual('FAIL', verifier.verify({'start': value, 'end': 499}, *data[1:])['verdict'])

    def test_duplicate_seed_input_order_invariance(self):
        data = fixture()
        data[0].append(217)
        before = verifier.verify(*data)
        data[0].reverse()
        self.assertEqual(before, verifier.verify(*data))
        self.assertEqual('FAIL', before['verdict'])

    def test_anomalous_and_failed_counts(self):
        data = fixture()
        data[2]['reports'][217]['runnerVersion'] = 'other'
        data[1]['results'].update(passed=499, anomalous=1)
        result = self.check(data, 'R8')
        self.assertNotIn('R7', result['rules'])
        data = fixture()
        data[2]['reports'][217]['outcome'] = 'crashed'
        data[2]['summary'][217]['status'] = 'crashed'
        data[1]['results'].update(passed=499, failed=1)
        result = self.check(data, 'R5')
        self.assertNotIn('R7', result['rules'])

    def test_outcome_classes(self):
        for outcome, expected in [('crashed', 'crashed'), ('timeout', 'crashed'),
                                  ('failed', 'stuck'), ('unknown', 'stuck')]:
            data = fixture()
            data[2]['reports'][217]['outcome'] = outcome
            data[2]['summary'][217]['status'] = expected
            result = self.check(data, 'R5')
            self.assertEqual(expected, result['classifications'][217]['status'])
        data = fixture()
        data[2]['reports'][217]['errors'] = ['error']
        self.check(data, 'R5')
        data = fixture()
        data[2]['reports'][217] = {'seed': 217, 'text': 'everything passed'}
        self.check(data, 'R6')

    def test_duplicate_order_invariance(self):
        for key in ('summary', 'reports'):
            data = fixture()
            duplicate = copy.deepcopy(data[2][key][217])
            duplicate['status' if key == 'summary' else 'outcome'] = 'crashed'
            data[2][key].append(duplicate)
            before = verifier.verify(*data)
            data[2][key].reverse()
            self.assertEqual(before, verifier.verify(*data))
            self.assertEqual('FAIL', before['verdict'])
        data = fixture()
        data[2]['reports'][0]['id'] = 'same'
        data[2]['reports'][217]['id'] = 'same'
        before = verifier.verify(*data)
        data[2]['reports'].reverse()
        self.assertEqual(before, verifier.verify(*data))
        self.assertEqual('FAIL', before['verdict'])

    def test_malformed_shapes_fail_without_exception(self):
        for i in range(3):
            for bad in (None, True, 1, 'text', {}, []):
                data = list(fixture())
                data[i] = bad
                self.assertEqual('FAIL', verifier.verify(*data)['verdict'])
        for key in ('reports', 'summary'):
            for bad in ([None], [{'seed': []}], [{'seed': True}], 'text'):
                data = fixture()
                data[2][key] = bad
                self.check(data, 'R6' if key == 'reports' else 'R3')


class CliTests(unittest.TestCase):
    def run_cli(self, files=None, encoding='utf-8'):
        data = fixture()
        with tempfile.TemporaryDirectory(prefix='m5-') as tmp:
            paths = [Path(tmp)/name for name in ('seeds.json', 'header.json', 'reports.json')]
            for i, path in enumerate(paths):
                path.write_bytes((files or {}).get(i, json.dumps(data[i]).encode()))
            return subprocess.run([sys.executable, '-B', str(Path(verifier.__file__)),
                                   '--seeds', str(paths[0]), '--header', str(paths[1]),
                                   '--reports', str(paths[2])], capture_output=True,
                                  env={**os.environ, 'PYTHONIOENCODING': encoding})

    def test_cli_pass_fail_error_cp1251(self):
        self.assertEqual(0, self.run_cli().returncode)
        data = fixture()
        data[1]['seeds']['replaced'] = ['подмена 🐷']
        result = self.run_cli({1: json.dumps(data[1]).encode()}, 'cp1251')
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertTrue(result.stdout.isascii())
        self.assertEqual('FAIL', json.loads(result.stdout)['verdict'])
        for raw in (b'{', b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}', b'\xff'):
            for index in range(3):
                result = self.run_cli({index: raw}, 'cp1251')
                self.assertEqual(2, result.returncode, result.stderr)
                self.assertEqual('ERROR', json.loads(result.stdout)['verdict'])
        result = self.run_cli({1: '{"🐷":1,"🐷":2}'.encode()}, 'cp1251')
        self.assertEqual(2, result.returncode)
        self.assertTrue(result.stdout.isascii())

    def test_cli_missing_and_usage(self):
        result = subprocess.run([sys.executable, '-B', verifier.__file__], capture_output=True)
        self.assertEqual(2, result.returncode)
        result = subprocess.run([sys.executable, '-B', verifier.__file__, '--seeds', '/missing',
                                 '--header', '/missing', '--reports', '/missing'], capture_output=True)
        self.assertEqual(2, result.returncode)
        self.assertEqual('ERROR', json.loads(result.stdout)['verdict'])


if __name__ == '__main__':
    unittest.main()
