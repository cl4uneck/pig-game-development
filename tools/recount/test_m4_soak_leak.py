"""Synthetic #601 fixtures; no player measurements or absolute budgets."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.recount import m4_soak_leak as soak


def fixture(leak=False):
    columns = ([1125,1260,1335,1412,1490,1568,1645],
               [242,296,332,368,404,440,476],
               [612,690,725,760,796,832,868]) if leak else (
                   [1120,1240,1252,1248,1256,1250,1254],
                   [240,288,292,288,292,288,290],
                   [610,680,684,682,685,683,684])
    conditions = {'machine_id':'ref-win11-01','resolution':'1920x1080',
                  'graphics_profile':'reference','seed':4201,'scenario':'C5'}
    return {'metadata':{'build':'Windows IL2CPP','configuration':'player',
                        'gameVersion':'1','contentVersion':'1','sha':'a'*40,
                        'warmup_seconds':60,'sample_interval_seconds':600,
                        'conditions':conditions},
            'samples':[{'time_seconds':i*600,'cycle_id':'warmup' if i==0 else f'C{i}',
                        'conditions':copy.deepcopy(conditions),
                        **dict(zip(soak.METRICS,(c[i] for c in columns)))}
                       for i in range(7)]}


class SoakTests(unittest.TestCase):
    def test_reference_plateau(self):
        r = soak.recount(fixture())
        self.assertEqual((r['status'],r['exit_code']),('PASS',0))
        self.assertEqual(r['window_minutes'],50)
        for name, delta, rate in zip(soak.METRICS,[14,2,4],[.28,.04,.08]):
            self.assertEqual(r['metrics'][name]['delta_mb'],delta)
            self.assertAlmostEqual(r['metrics'][name]['rate_mb_per_minute'],rate)
        self.assertFalse(r['build_acceptance'])
        self.assertIsNone(r['absolute_memory_budgets'])

    def test_reference_leak(self):
        r = soak.recount(fixture(True))
        self.assertEqual((r['status'],r['exit_code']),('FAIL',1))
        for name, delta, rate in zip(soak.METRICS,[385,180,178],[7.7,3.6,3.56]):
            self.assertEqual(r['metrics'][name]['delta_mb'],delta)
            self.assertAlmostEqual(r['metrics'][name]['rate_mb_per_minute'],rate)
            self.assertTrue(r['metrics'][name]['strictly_increasing'])

    def test_stepped_leak_with_equal_interval_is_failure(self):
        data = fixture(True)
        for name in soak.METRICS:
            data['samples'][3][name] = data['samples'][2][name]
        # RSS after warmup: 1260, 1335, 1335, 1490, 1568, 1645.
        report = soak.recount(data)
        self.assertEqual((report['status'], report['exit_code']), ('FAIL', 1))
        self.assertEqual(report['failed_metrics'], list(soak.METRICS))
        self.assertEqual(report['metrics']['process_rss_mb']['delta_mb'], 385)
        for metric in report['metrics'].values():
            self.assertFalse(metric['strictly_increasing'])
            self.assertTrue(metric['nondecreasing_growth'])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'stepped-leak.json'
            path.write_text(json.dumps(data), encoding='utf-8')
            result = subprocess.run([sys.executable, '-B', soak.__file__, str(path)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout)['status'], 'FAIL')

    def test_one_stepped_metric_is_failure(self):
        for name in soak.METRICS:
            for values in ([100, 101, 101, 102, 103, 104],
                           [100, 100, 100, 100, 100, 101],
                           [100, 101, 101, 101, 101, 101]):
                with self.subTest(metric=name, values=values):
                    data = fixture()
                    for sample, value in zip(data['samples'][1:], values):
                        sample[name] = value
                    report = soak.recount(data)
                    self.assertEqual((report['status'], report['exit_code']), ('FAIL', 1))
                    self.assertEqual(report['failed_metrics'], [name])

    def test_one_metric_leak_is_failure(self):
        data = fixture()
        for i,s in enumerate(data['samples']):
            s['vram_mb'] = i
        self.assertEqual(soak.recount(data)['status'],'FAIL')

    def test_flat_and_decreasing_are_not_leaks(self):
        for direction in (0,-1):
            data = fixture()
            for i,s in enumerate(data['samples']):
                for name in soak.METRICS:
                    s[name] = 100+i*direction
            self.assertEqual(soak.recount(data)['status'],'PASS')

    def test_warmup_excluded_at_boundary(self):
        data = fixture()
        data['metadata']['warmup_seconds'] = 600
        self.assertEqual(soak.recount(data)['sample_count'],6)

    def test_percentages_and_zero_baseline(self):
        for leak, expected in ((False, [14/1240*100, 2/288*100, 4/680*100]),
                               (True, [385/1260*100, 180/296*100, 178/690*100])):
            r = soak.recount(fixture(leak))
            for name, percent in zip(soak.METRICS, expected):
                self.assertAlmostEqual(r['metrics'][name]['delta_percent'], percent)
        data = fixture()
        data['samples'][1]['vram_mb'] = 0
        self.assertIsNone(soak.recount(data)['metrics']['vram_mb']['delta_percent'])

    def test_exact_decimal_interval_and_no_absolute_budget(self):
        data = fixture()
        data['metadata'].update(warmup_seconds=.1, sample_interval_seconds=.1)
        for i, sample in enumerate(data['samples']):
            sample['time_seconds'] = i / 10
            for name in soak.METRICS:
                sample[name] *= 1000000
        self.assertEqual(soak.recount(data)['status'], 'PASS')

    def test_duplicate_cycle_order_and_warmup_do_not_hide_invalid_data(self):
        for first, second in ((0,1), (1,2), (5,6)):
            for reverse in (False, True):
                data = fixture()
                data['samples'][second]['cycle_id'] = data['samples'][first]['cycle_id']
                if reverse:
                    data['samples'].reverse()
                with self.assertRaises(soak.InconclusiveDataError):
                    soak.recount(data)
        data = fixture()
        data['samples'][0]['conditions']['seed'] = True
        with self.assertRaises(soak.InconclusiveDataError):
            soak.recount(data)

    def test_metadata_and_types(self):
        for field in ('build','configuration','gameVersion','contentVersion','sha'):
            for value in (None, '', ' ', 1, []):
                data = fixture()
                data['metadata'][field] = value
                with self.subTest(field=field, value=value):
                    with self.assertRaises(soak.InconclusiveDataError):
                        soak.recount(data)
        for value in (None, [], 'x'):
            data = fixture()
            data['metadata'] = value
            with self.assertRaises(soak.InconclusiveDataError):
                soak.recount(data)
        for field in ('machine_id','resolution','graphics_profile','seed','scenario'):
            data = fixture()
            data['metadata']['conditions'].pop(field)
            with self.assertRaises(soak.InconclusiveDataError):
                soak.recount(data)
        for field, value in (('build','Linux'), ('configuration','editor'),
                             ('sample_interval_seconds',0)):
            data = fixture()
            data['metadata'][field] = value
            with self.assertRaises(soak.InconclusiveDataError):
                soak.recount(data)

    def test_short_window_and_overflow_are_inconclusive(self):
        data = fixture()
        data['samples'] = data['samples'][:2]
        with self.assertRaises(soak.InconclusiveDataError):
            soak.recount(data)
        data = fixture()
        data['samples'][1]['vram_mb'] = 10**400
        with self.assertRaises(soak.InconclusiveDataError):
            soak.recount(data)

    def test_cli_cp1251_and_ascii_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'серия_🐷.json'
            data = fixture()
            data['samples'][2]['cycle_id'] = 'цикл_🐷'
            data['samples'][3]['cycle_id'] = 'цикл_🐷'
            path.write_text(json.dumps(data), encoding='utf-8-sig')
            for encoding in ('cp1251','ascii'):
                r = subprocess.run([sys.executable,'-B',soak.__file__,str(path)],
                                   env={**os.environ,'PYTHONIOENCODING':encoding},
                                   capture_output=True)
                self.assertEqual(r.returncode,2,r.stderr)
                report = json.loads(r.stdout.decode(encoding))
                self.assertIn('цикл_🐷',report['errors'][0])
                self.assertTrue(r.stdout.isascii())

    def test_invalid_series(self):
        mutations = [
            lambda d:d['samples'].pop(3),
            lambda d:d['samples'].reverse(),
            lambda d:d['samples'][2].update(time_seconds=600),
            lambda d:d['samples'][2].update(time_seconds=1201),
            lambda d:d['samples'][2]['conditions'].update(seed=999),
            lambda d:d['samples'][2].pop('conditions'),
            lambda d:d['samples'][2].pop('cycle_id'),
            lambda d:d['samples'][2].update(cycle_id='C1'),
            lambda d:d['samples'][2].pop('gc_reserved_mb'),
            lambda d:d['metadata'].pop('gameVersion'),
            lambda d:d['metadata'].update(sha='short'),
            lambda d:d['metadata'].update(warmup_seconds=99999),
            lambda d:d.update(samples=[]),
            lambda d:d['samples'].__setitem__(2,None),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                data = fixture(True)
                mutate(data)
                with self.assertRaises(soak.InconclusiveDataError):
                    soak.recount(data)

    def test_invalid_numeric_values(self):
        for value in (True,None,'12',-1,float('nan'),float('inf')):
            for field in ('time_seconds',*soak.METRICS):
                with self.subTest(value=value,field=field):
                    data = fixture()
                    data['samples'][2][field] = value
                    with self.assertRaises(soak.InconclusiveDataError):
                        soak.recount(data)
        for field in ('sample_interval_seconds','warmup_seconds'):
            for value in (True,None,'1',-1,float('inf')):
                data = fixture()
                data['metadata'][field] = value
                with self.assertRaises(soak.InconclusiveDataError):
                    soak.recount(data)

    def test_cli_contract(self):
        cases = [(json.dumps(fixture()),0,'PASS'),
                 (json.dumps(fixture(True)),1,'FAIL'),
                 ('{"metadata":{},"metadata":{}}',2,'INCONCLUSIVE'),
                 ('{"samples":[{"x":1,"x":2}]}',2,'INCONCLUSIVE'),
                 ('{',2,'INCONCLUSIVE'),('NaN',2,'INCONCLUSIVE'),
                 ('[]',2,'INCONCLUSIVE'),('"x"',2,'INCONCLUSIVE'),
                 ('{"x":1e9999}',2,'INCONCLUSIVE'),
                 ('{"x":Infinity}',2,'INCONCLUSIVE'),
                 ('{"x":-Infinity}',2,'INCONCLUSIVE'),
                 ('{"x":1,"x":2}',2,'INCONCLUSIVE'),
                 ('{"x":2,"x":1}',2,'INCONCLUSIVE')]
        invalid = fixture()
        invalid['samples'].pop(3)
        cases.append((json.dumps(invalid),2,'INCONCLUSIVE'))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'input.json'
            for raw,code,status in cases:
                with self.subTest(raw=raw):
                    path.write_text(raw)
                    r = subprocess.run([sys.executable,'-B',soak.__file__,str(path)],
                                       capture_output=True,text=True)
                    self.assertEqual(r.returncode,code,r.stderr)
                    self.assertEqual(json.loads(r.stdout)['status'],status)
            path.write_bytes(b'\xff')
            r = subprocess.run([sys.executable,'-B',soak.__file__,str(path)],capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            r = subprocess.run([sys.executable,'-B',soak.__file__,str(path)+'missing'],capture_output=True,text=True)
            self.assertEqual(r.returncode,2)


if __name__ == '__main__':
    unittest.main()
