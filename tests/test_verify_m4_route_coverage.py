"""Гейт покрытия маршрутов M4 (issue 1211, testing/m4-route-coverage.md).

Проверяет пересчёт из сводного отчёта: >= 2 независимых обязательных
маршрутов без пересечения узких мест для каждой из 3 пород в 4 контекстах,
доля отказов L1 <= 20% и >= 5% использования каждого именованного маршрута.
"""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('verify_m4_route_coverage', ROOT / 'tools/verify_m4_route_coverage.py')
vrc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vrc)

BREEDS = ('breed.large_white', 'breed.mangalitsa', 'breed.pot_bellied')
CONTEXTS = ('solo', 'coop2', 'coop3', 'coop4')
ROUTE_IDS = ('route.common.service_door', 'route.latch.gate', 'route.soft_ground.tunnel')


def cell(breed, context, layouts=200, independent=None, routes=None):
    if independent is None:
        independent = layouts
    if routes is None:
        routes = [
            {'routeId': ROUTE_IDS[0], 'kind': 'common', 'valid': layouts,
             'solo': layouts, 'chokeOverlap': 0},
            {'routeId': ROUTE_IDS[1], 'kind': 'latch', 'valid': layouts,
             'solo': layouts, 'chokeOverlap': 0},
            {'routeId': ROUTE_IDS[2], 'kind': 'soft_ground', 'valid': layouts,
             'solo': layouts, 'chokeOverlap': 1},
        ]
    return {'breed': breed, 'context': context, 'layouts': layouts,
            'layoutsWithTwoIndependent': independent, 'routes': routes}


def valid_report():
    coverage = [cell(b, c) for b in BREEDS for c in CONTEXTS]
    return {
        'schemaVersion': 1,
        'reportKind': 'm4-route-coverage',
        'generatedAt': '2026-12-15',
        'source': {'gitSha': '0' * 40, 'gameVersion': '0.4.0-dev',
                   'contentVersion': 'sha256:' + '0' * 64,
                   'generatorVersion': 'levelgen-v1', 'stageId': 'stage.farm-1'},
        'inputs': {'seeds': {'l1': 1000, 'l2': 200}, 'breeds': list(BREEDS),
                   'contexts': list(CONTEXTS), 'countermeasuresImplemented': 3},
        'l1': {'candidates': 12000, 'rejected': 1200},
        'coverage': coverage,
        'routeUsage': [
            {'routeId': ROUTE_IDS[0], 'runs': 5000, 'usedRuns': 2140, 'share': 0.428},
            {'routeId': ROUTE_IDS[1], 'runs': 5000, 'usedRuns': 1310, 'share': 0.262},
            {'routeId': ROUTE_IDS[2], 'runs': 5000, 'usedRuns': 300, 'share': 0.06},
        ],
        'verdict': 'PASS',
        'failedChecks': [],
        'notes': [],
    }


def failed_checks(report, **kw):
    passed, failed, summary = vrc.verify(report, **kw)
    return passed, failed, summary


class MatrixTests(unittest.TestCase):
    def test_valid_report_passes(self):
        passed, failed, summary = failed_checks(valid_report())
        self.assertTrue(passed, failed)
        self.assertEqual(failed, [])
        self.assertEqual(summary['cells'], 12)
        self.assertEqual(summary['routes'], len(ROUTE_IDS))

    def test_incomplete_matrix_fails(self):
        report = valid_report()
        report['coverage'] = [c for c in report['coverage'] if c['context'] != 'coop4']
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('breed.large_white' in f and 'coop4' in f for f in failed), failed)

    def test_empty_coverage_fails(self):
        report = valid_report()
        report['coverage'] = []
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('пуст' in f for f in failed), failed)

    def test_partial_independence_fails_without_rounding(self):
        report = valid_report()
        report['coverage'][0]['layoutsWithTwoIndependent'] = report['coverage'][0]['layouts'] - 1
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('независим' in f.lower() for f in failed), failed)

    def test_single_route_per_breed_fails(self):
        report = valid_report()
        for c in report['coverage']:
            if c['breed'] == 'breed.large_white':
                c['routes'] = [c['routes'][0]]
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('меньше 2' in f or '< 2' in f for f in failed), failed)

    def test_crowd_route_does_not_count_as_mandatory(self):
        report = valid_report()
        for c in report['coverage']:
            if c['breed'] == 'breed.mangalitsa':
                c['routes'] = [
                    {'routeId': 'route.crowd.yard', 'kind': 'crowd',
                     'valid': c['layouts'], 'solo': c['layouts'], 'chokeOverlap': 0},
                    c['routes'][0],
                ]
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('обязательн' in f.lower() for f in failed), failed)

    def test_chokepoint_overlap_fails_with_diagnostic(self):
        report = valid_report()
        for c in report['coverage']:
            if c['breed'] == 'breed.pot_bellied':
                for r in c['routes']:
                    r['chokeOverlap'] = 1
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('breed.pot_bellied' in f and 'узк' in f.lower() for f in failed), failed)

    def test_unknown_kind_is_not_mandatory_either(self):
        report = valid_report()
        for c in report['coverage']:
            if c['breed'] == 'breed.pot_bellied':
                c['routes'] = [
                    {'routeId': 'route.electric_fence.north', 'kind': 'electric_fence',
                     'valid': c['layouts'], 'solo': c['layouts'], 'chokeOverlap': 0},
                    c['routes'][0],
                ]
        passed, _, _ = failed_checks(report)
        self.assertFalse(passed)


class L1RejectionsTests(unittest.TestCase):
    def test_missing_l1_block_fails(self):
        report = valid_report()
        del report['l1']
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('L1' in f and 'отказ' in f.lower() for f in failed), failed)

    def test_rejections_over_20_percent_fail(self):
        report = valid_report()
        report['l1']['rejected'] = 2500
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('20' in f and 'L1' in f for f in failed), failed)

    def test_exactly_20_percent_passes(self):
        report = valid_report()
        report['l1'] = {'candidates': 100, 'rejected': 20}
        passed, failed, _ = failed_checks(report)
        self.assertTrue(passed, failed)

    def test_zero_candidates_fail(self):
        report = valid_report()
        report['l1'] = {'candidates': 0, 'rejected': 0}
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)


class RouteUsageTests(unittest.TestCase):
    def test_missing_route_usage_entry_fails(self):
        report = valid_report()
        report['routeUsage'] = report['routeUsage'][:2]
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any(ROUTE_IDS[2] in f for f in failed), failed)

    def test_share_below_5_percent_fails(self):
        report = valid_report()
        report['routeUsage'][2] = {'routeId': ROUTE_IDS[2], 'runs': 5000,
                                   'usedRuns': 200, 'share': 0.04}
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any(ROUTE_IDS[2] in f and '5%' in f for f in failed), failed)

    def test_exactly_5_percent_passes(self):
        report = valid_report()
        report['routeUsage'][2] = {'routeId': ROUTE_IDS[2], 'runs': 5000,
                                   'usedRuns': 250, 'share': 0.05}
        passed, failed, _ = failed_checks(report)
        self.assertTrue(passed, failed)

    def test_share_mismatch_with_runs_fails(self):
        report = valid_report()
        report['routeUsage'][2] = {'routeId': ROUTE_IDS[2], 'runs': 5000,
                                   'usedRuns': 300, 'share': 0.5}
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any(ROUTE_IDS[2] in f and 'share' in f for f in failed), failed)

    def test_zero_runs_fail(self):
        report = valid_report()
        report['routeUsage'][2] = {'routeId': ROUTE_IDS[2], 'runs': 0,
                                   'usedRuns': 0, 'share': 0.0}
        passed, _, _ = failed_checks(report)
        self.assertFalse(passed)


class StructuralTests(unittest.TestCase):
    def test_wrong_report_kind_fails(self):
        report = valid_report()
        report['reportKind'] = 'm3-route-coverage'
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('reportKind' in f for f in failed), failed)

    def test_unsupported_schema_version_fails(self):
        report = valid_report()
        report['schemaVersion'] = 2
        passed, failed, _ = failed_checks(report)
        self.assertFalse(passed)
        self.assertTrue(any('schemaVersion' in f for f in failed), failed)

    def test_not_a_dict_fails(self):
        passed, failed, _ = failed_checks([])
        self.assertFalse(passed)

    def test_verdict_fail_fail(self):
        report = valid_report()
        report['verdict'] = 'FAIL'
        passed, failed, summary = failed_checks(report)
        self.assertFalse(passed)
        self.assertEqual(summary['verdict'], 'FAIL')


class CliTests(unittest.TestCase):
    def run_cli(self, data, extra=()):
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as f:
            path = f.name
            json.dump(data, f, ensure_ascii=False)
        try:
            return subprocess.run(
                [sys.executable, str(ROOT / 'tools/verify_m4_route_coverage.py'), path, *extra],
                capture_output=True, text=True, timeout=60, cwd=ROOT,
                stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        finally:
            Path(path).unlink(missing_ok=True)

    def test_cli_valid_report_exit_zero(self):
        proc = self.run_cli(valid_report())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn('PASS', proc.stdout)

    def test_cli_invalid_report_exit_nonzero(self):
        report = valid_report()
        report['routeUsage'] = report['routeUsage'][:1]
        proc = self.run_cli(report)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(ROUTE_IDS[2], proc.stdout + proc.stderr)

    def test_cli_json_output(self):
        proc = self.run_cli(valid_report(), extra=('--json',))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload['passed'])
        self.assertEqual(payload['verdict'], 'PASS')

    def test_cli_missing_file_exit_two(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / 'tools/verify_m4_route_coverage.py'), '/nonexistent/report.json'],
            capture_output=True, text=True, timeout=60, cwd=ROOT,
            stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 2)

    def test_cli_stdin(self):
        report = valid_report()
        report['coverage'] = []
        proc = subprocess.run(
            [sys.executable, str(ROOT / 'tools/verify_m4_route_coverage.py'), '-'],
            input=json.dumps(report), capture_output=True, text=True, timeout=60, cwd=ROOT, encoding="utf-8", errors="replace")
        self.assertNotEqual(proc.returncode, 0)

    def test_cli_broken_json_exit_two(self):
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as f:
            path = f.name
            f.write('{not json')
        try:
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'tools/verify_m4_route_coverage.py'), path],
                capture_output=True, text=True, timeout=60, cwd=ROOT,
                stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
            self.assertEqual(proc.returncode, 2)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_deep_copy_independence(self):
        report = valid_report()
        snapshot = copy.deepcopy(report)
        failed_checks(report)
        self.assertEqual(report, snapshot)


if __name__ == '__main__':
    unittest.main()
