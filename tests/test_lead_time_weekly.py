import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from tools.lead_time import report


ROOT = Path(__file__).resolve().parents[1]


class WeeklyLeadTimeTests(unittest.TestCase):
    def setUp(self):
        text = (ROOT / 'docs/qa/m1b-lead-time-fixture.md').read_text(encoding='utf-8')
        self.data = json.loads(re.search(r'```json\s*\n(.*?)\n```', text, re.S).group(1))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)

    def write(self, name, value):
        path = self.work / name
        path.write_text(json.dumps(value), encoding='utf-8')
        return path

    def run_tool(self, name, *args):
        return subprocess.run([sys.executable, '-B', str(ROOT / 'tools/metrics' / name),
                               *map(str, args)], capture_output=True, text=True, cwd=self.work, encoding="utf-8", errors="replace", timeout=60)

    def shifted(self, days):
        def shift(value):
            if isinstance(value, dict):
                return {k: shift(v) for k, v in value.items()}
            if isinstance(value, list):
                return [shift(v) for v in value]
            if isinstance(value, str) and value.startswith('2026-12-'):
                return (datetime.fromisoformat(value.replace('Z', '+00:00'))
                        + timedelta(days=days)).isoformat().replace('+00:00', 'Z')
            return value
        return shift(self.data)

    def test_independent_recalculation_and_tamper_detection(self):
        source = self.write('input.json', self.data)
        standalone = self.run_tool('recalculate.py', source)
        self.assertEqual(standalone.returncode, 0, standalone.stderr)
        independently_calculated = json.loads(standalone.stdout)
        self.assertEqual((independently_calculated['accepted'], independently_calculated['incomplete'],
                          independently_calculated['lead_median_minutes']), (2, 2, 180))
        self.assertEqual((independently_calculated['interventions'], independently_calculated['intervention_clicks'],
                          independently_calculated['false_ready_percent'], independently_calculated['escaped_defects_percent'],
                          independently_calculated['cycle_median_seconds']), (2, 4, 25, 25, 25))
        result = report(self.data)
        output = self.write('report.json', result)
        good = self.run_tool('recalculate.py', source, output)
        self.assertEqual(good.returncode, 0, good.stderr)
        for field in ('lead_median_minutes', 'false_ready_percent', 'cycle_median_seconds',
                      'unity_queue_p50_minutes', 'contract_rechecks'):
            corrupted = copy.deepcopy(result)
            corrupted[field] = 999
            bad = self.run_tool('recalculate.py', source, self.write('bad.json', corrupted))
            self.assertEqual(bad.returncode, 1, (field, bad.stdout, bad.stderr))
            self.assertIn(field, bad.stderr)
        result['prs'][0]['main_minutes'] = 999
        bad = self.run_tool('recalculate.py', source, self.write('bad.json', result))
        self.assertEqual(bad.returncode, 1, bad.stderr)
        self.assertIn('prs', bad.stderr)

    def test_unknowns_and_wrong_sha_survive_independent_check(self):
        del self.data['interventions']
        self.data['prs'][0]['main_runs'][0]['sha'] = '0' * 40
        result = self.run_tool('recalculate.py', self.write('input.json', self.data),
                               self.write('report.json', report(self.data)))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_two_consecutive_reports_preserve_inputs_and_unknowns(self):
        first, second = self.shifted(-21), self.shifted(-14)
        first['evidence_kind'] = second['evidence_kind'] = 'synthetic'
        del second['interventions']
        output = self.work / 'reports'
        run = self.run_tool('weekly.py', self.write('first.json', first),
                            self.write('second.json', second), '--output-dir', output)
        self.assertEqual(run.returncode, 0, run.stderr)
        manifest = json.loads((output / 'series.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['consecutive_weeks'], 2)
        self.assertFalse(manifest['two_observed_weeks'])
        self.assertEqual(len(manifest['reports']), 2)
        for data, item in zip((first, second), manifest['reports']):
            saved = json.loads((output / item['input']).read_text(encoding='utf-8'))
            self.assertEqual(saved, data)
            result = json.loads((output / item['json']).read_text(encoding='utf-8'))
            self.assertEqual(result, report(data))
            checked = self.run_tool('recalculate.py', output / item['input'], output / item['json'])
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertIn('synthetic', (output / item['markdown']).read_text(encoding='utf-8'))
        self.assertIsNone(result['interventions'])

    def test_gap_duplicate_and_unfinished_weeks_fail_without_artifacts(self):
        for data in (self.shifted(-7), self.shifted(-21), self.shifted(365)):
            with self.subTest(week=data['week']):
                output = self.work / 'rejected'
                run = self.run_tool('weekly.py', self.write('first.json', self.shifted(-21)),
                                    self.write('other.json', data), '--output-dir', output)
                self.assertEqual(run.returncode, 1, (run.stdout, run.stderr))
                self.assertFalse(output.exists())

    def test_empty_input_is_unknown_not_live_baseline(self):
        data = {'week': self.shifted(-21)['week']}
        output = self.work / 'reports'
        run = self.run_tool('weekly.py', self.write('input.json', data), '--output-dir', output)
        self.assertEqual(run.returncode, 0, run.stderr)
        manifest = json.loads((output / 'series.json').read_text(encoding='utf-8'))
        self.assertFalse(manifest['two_observed_weeks'])
        self.assertEqual(manifest['reports'][0]['evidence_kind'], 'unverified')

    def test_existing_reports_cannot_be_overwritten(self):
        source = self.write('input.json', self.shifted(-21))
        output = self.work / 'reports'
        first = self.run_tool('weekly.py', source, '--output-dir', output)
        self.assertEqual(first.returncode, 0, first.stderr)
        original = {p.name: p.read_bytes() for p in output.iterdir()}
        second = self.run_tool('weekly.py', source, '--output-dir', output)
        self.assertEqual(second.returncode, 1, second.stderr)
        self.assertEqual({p.name: p.read_bytes() for p in output.iterdir()}, original)

    def test_observed_label_needs_sources_and_calendar_weeks(self):
        data = self.shifted(-21)
        data['evidence_kind'] = 'observed'
        source = self.write('input.json', data)
        output = self.work / 'reports'
        missing = self.run_tool('weekly.py', source, '--output-dir', output)
        self.assertEqual(missing.returncode, 1, missing.stderr)
        self.assertFalse(output.exists())
        data['sources'] = ['https://github.com/example/repo/pull/1']
        accepted = self.run_tool('weekly.py', self.write('input.json', data), '--output-dir', output)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        noncalendar = self.shifted(-20)
        rejected = self.run_tool('weekly.py', self.write('bad.json', noncalendar),
                                 '--output-dir', self.work / 'bad')
        self.assertEqual(rejected.returncode, 1, rejected.stderr)
        self.assertFalse((self.work / 'bad').exists())

    def test_independent_recalculation_covers_all_fields_and_empty_collections(self):
        for data in ({'week': self.data['week']},
                     {'week': self.data['week'], 'prs': [], 'interventions': [],
                      'acceptance': [], 'defects': [], 'cycle_samples': []}, self.data):
            expected = report(data)
            source = self.write('input.json', data)
            good = self.run_tool('recalculate.py', source, self.write('report.json', expected))
            self.assertEqual(good.returncode, 0, good.stderr)
        for key in expected:
            changed = copy.deepcopy(expected)
            changed[key] = 'corrupted'
            bad = self.run_tool('recalculate.py', source, self.write('bad.json', changed))
            self.assertEqual(bad.returncode, 1, (key, bad.stdout, bad.stderr))
            self.assertIn(key, bad.stderr)

    def test_numeric_boolean_confusion_and_nonfinite_observations_are_rejected(self):
        expected = report(self.data)
        expected['signals']['false_ready_gt_25_percent'] = 0
        bad = self.run_tool('recalculate.py', self.write('input.json', self.data),
                            self.write('bad.json', expected))
        self.assertEqual(bad.returncode, 1, bad.stderr)
        self.assertIn('signals', bad.stderr)
        data = self.shifted(-21)
        for sample in data['cycle_samples']:
            sample['seconds'] = float('inf')
        output = self.work / 'bad-reports'
        rejected = self.run_tool('weekly.py', self.write('nonfinite.json', data), '--output-dir', output)
        self.assertEqual(rejected.returncode, 1, rejected.stderr)
        self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
