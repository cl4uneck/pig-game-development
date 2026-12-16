"""Independent golden fixtures for the synthetic M4 finalization recount."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
try:
    from tools.recount import m4_farm_memory as memory
except ImportError:
    import m4_farm_memory as memory

MEASURE = 'countermeasure.welded_gap_v1'
GAP = 'tag.passage.narrow_gap'
VENT = 'tag.passage.vent'


def state(ordinal=2, applied=False):
    return {
        'lastCompletedRunOrdinal': ordinal,
        'observations': [
            {'escape_tag': GAP, 'observedRunOrdinal': 1},
            {'escape_tag': GAP, 'observedRunOrdinal': 2},
        ] + ([{'escape_tag': VENT if applied else GAP, 'observedRunOrdinal': 3}]
             if ordinal == 3 else []),
        'countermeasures': ([] if applied else [{
            'id': MEASURE, 'activeFromRunOrdinal': ordinal + 1,
            'expiresBeforeRunOrdinal': ordinal + 2}]),
        'lastApplied': [{'id': MEASURE, 'runOrdinal': 3}] if applied else [],
    }


def fixture():
    cases = []
    for case_id, before, after, applied, decision in [
        ('C-0', state(), state(), True, 'unchanged'),
        ('C-1', state(), state(3, True), True, 'finalize'),
        ('C-2', state(), state(3), False, 'finalize'),
        ('C-3-applied', state(), state(3, True), True, 'finalize'),
        ('C-3-fallback', state(), state(3), False, 'finalize'),
        ('C-4-old', state(), state(3, True), True, 'finalize'),
        ('C-4-new', state(3, True), state(3, True), True, 'skip'),
        ('C-4-corrupt', '{"payload":', None, True, 'handled_error'),
        ('C-5', state(3, True), state(3, True), True, 'skip'),
    ] + [(f'C-6-{action}', state(), state(), True, 'unchanged')
         for action in ('night', 'guest-disconnect', 'resume', 'stage-save')]:
        cases.append({'id': case_id, 'before': before, 'after': after,
                      'journal': {'runOrdinal': 3,
                                  'escape_tags': [VENT if applied else GAP],
                                  'conditions': [MEASURE] if applied else []},
                      'decision': decision})
    return {'schema_version': 1, 'cases': cases}


class RecountTests(unittest.TestCase):
    def test_all_golden_cases(self):
        report = fixture()
        original = copy.deepcopy(report)
        result = memory.recount(report)
        self.assertEqual(result['verdict'], 'PASS')
        self.assertEqual(result['passed'], 13)
        self.assertEqual(report, original)
        for row in result['cases']:
            golden = next(c for c in report['cases'] if c['id'] == row['id'])
            self.assertEqual(row['expected_after'], golden['after'])
            self.assertEqual(row['expected_decision'], golden['decision'])

    def test_every_field_is_checked_against_spec(self):
        for index, row in enumerate(fixture()['cases']):
            if row['after'] is None:
                continue
            for side in ('before', 'after'):
                for field in ('lastCompletedRunOrdinal', 'observations',
                              'countermeasures', 'lastApplied'):
                    report = fixture()
                    target = report['cases'][index][side]
                    target[field] = 4 if field == 'lastCompletedRunOrdinal' else []
                    if target == row[side]:
                        target[field] = ([{'id': MEASURE, 'runOrdinal': 3}]
                                         if field == 'lastApplied' else
                                         copy.deepcopy(state()[field]))
                    if target == row[side]:
                        continue
                    with self.subTest(case=row['id'], side=side, field=field):
                        self.assertEqual(memory.recount(report)['verdict'], 'FAIL')

    def test_red_false_application_and_green(self):
        report = fixture()
        report['cases'][2]['after']['lastApplied'] = [{'id': MEASURE, 'runOrdinal': 3}]
        self.assertEqual(memory.recount(report)['failed'], ['C-2'])
        report['cases'][2]['after']['lastApplied'] = []
        self.assertEqual(memory.recount(report)['verdict'], 'PASS')

    def test_red_double_finalization_and_partial_atomic_write(self):
        for name in ('C-5', 'C-4-new'):
            for field, value in [('lastCompletedRunOrdinal', 4), ('observations', []),
                                 ('lastApplied', []), ('countermeasures', state()['countermeasures'])]:
                report = fixture()
                row = next(c for c in report['cases'] if c['id'] == name)
                row['after'][field] = value
                self.assertIn(name, memory.recount(report)['failed'])

    def test_decisions_and_journals_cannot_be_substituted(self):
        for index in range(13):
            for key, value in [('decision', 'skip'), ('journal', {
                    'runOrdinal': 4, 'escape_tags': [GAP], 'conditions': []})]:
                report = fixture()
                if report['cases'][index][key] == value:
                    value = 'finalize'
                report['cases'][index][key] = value
                with self.subTest(index=index, key=key):
                    self.assertEqual(memory.recount(report)['verdict'], 'FAIL')

    def test_duplicate_ids_order_invariant(self):
        report = fixture()
        bad = copy.deepcopy(report['cases'][1])
        bad['after']['observations'] = []
        baseline = None
        for extra in (bad, copy.deepcopy(report['cases'][1])):
            rows = report['cases'] + [extra]
            for ordered in (rows, list(reversed(rows)), rows[3:] + rows[:3]):
                result = memory.recount({'schema_version': 1, 'cases': ordered})
                self.assertEqual(result['verdict'], 'FAIL')
                self.assertEqual(result['duplicates'], ['C-1'])
                self.assertEqual(result['passed'], 12)
                if extra == bad:
                    if baseline is None:
                        baseline = result
                    self.assertEqual(result, baseline)

    def test_missing_unexpected_and_empty(self):
        for rows in ([], fixture()['cases'][1:]):
            result = memory.recount({'schema_version': 1, 'cases': rows})
            self.assertEqual(result['verdict'], 'FAIL')
            self.assertIn('C-0', result['missing'])
        report = fixture()
        report['cases'][0]['id'] = 'Неизвестный 🐷'
        self.assertEqual(memory.recount(report)['unexpected'], ['Неизвестный 🐷'])

    def test_repeated_passages_deduplicated_but_snapshot_duplicates_fail(self):
        report = fixture()
        report['cases'][1]['journal']['escape_tags'] *= 3
        report['cases'][1]['journal']['conditions'] *= 3
        self.assertEqual(memory.recount(report)['verdict'], 'PASS')
        report['cases'][1]['after']['observations'].append(
            copy.deepcopy(report['cases'][1]['after']['observations'][-1]))
        self.assertIn('C-1', memory.recount(report)['failed'])

    def test_retention_and_stale_slot_reference_rules(self):
        completed, decision = memory.finalize(state(3, True), {
            'runOrdinal': 4, 'escape_tags': [VENT, VENT], 'conditions': []})
        self.assertEqual(decision, 'finalize')
        self.assertEqual(completed['observations'], [
            {'escape_tag': GAP, 'observedRunOrdinal': 2},
            {'escape_tag': VENT, 'observedRunOrdinal': 3},
            {'escape_tag': VENT, 'observedRunOrdinal': 4}])
        for ordinal in (2, 3):
            old = state(3, True)
            result, decision = memory.finalize(old, {
                'runOrdinal': ordinal, 'escape_tags': [GAP], 'conditions': [MEASURE]})
            self.assertEqual(result, old)
            self.assertEqual(decision, 'skip')
            self.assertIsNot(result, old)

    def test_snapshot_array_order_is_exact(self):
        report = fixture()
        report['cases'][1]['after']['observations'].reverse()
        self.assertIn('C-1', memory.recount(report)['failed'])

    def test_unknown_catalog_not_silently_supported(self):
        report = fixture()
        report['cases'][1]['journal']['conditions'] = ['countermeasure.new']
        self.assertIn('C-1', memory.recount(report)['failed'])

    def test_corrupt_branch_requires_unparseable_file(self):
        for before in ('{}', json.dumps(state()), state()):
            report = fixture()
            report['cases'][7]['before'] = before
            self.assertIn('C-4-corrupt', memory.recount(report)['failed'])

    def test_invalid_shapes_and_types(self):
        mutations = [
            lambda r: r.update(schema_version=True),
            lambda r: r.update(extra=1),
            lambda r: r.update(cases={}),
            lambda r: r['cases'][0].update(id=3),
            lambda r: r['cases'][0].update(decision=False),
            lambda r: r['cases'][0].update(before=[]),
            lambda r: r['cases'][0]['before'].update(lastCompletedRunOrdinal=True),
            lambda r: r['cases'][0]['before'].update(lastCompletedRunOrdinal=-1),
            lambda r: r['cases'][0]['before']['observations'][0].update(observedRunOrdinal=1.0),
            lambda r: r['cases'][0]['before']['countermeasures'][0].update(id=[]),
            lambda r: r['cases'][0]['journal'].update(runOrdinal=False),
            lambda r: r['cases'][0]['journal'].update(conditions=[None]),
            lambda r: r['cases'][0]['journal'].update(escape_tags='vent'),
        ]
        for mutate in mutations:
            report = fixture()
            mutate(report)
            with self.subTest(mutation=mutate), self.assertRaises(ValueError):
                memory.recount(report)


class CliTests(unittest.TestCase):
    def run_cli(self, text, encoding='utf-8'):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'данные-🐷.json'
            path.write_bytes(text.encode('utf-8'))
            return subprocess.run([sys.executable, '-B', str(Path(memory.__file__)), str(path)],
                                  env={**os.environ, 'PYTHONIOENCODING': encoding},
                                  capture_output=True, check=False)

    def test_cli_red_green_error_cp1251(self):
        report = fixture()
        report['cases'][2]['after']['lastApplied'] = [{'id': MEASURE, 'runOrdinal': 3}]
        for data, code, verdict in [(report, 1, 'FAIL'), (fixture(), 0, 'PASS')]:
            proc = self.run_cli(json.dumps(data))
            self.assertEqual(proc.returncode, code, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)['verdict'], verdict)
        for text in ('{', '{"schema_version":1,"schema_version":1,"cases":[]}',
                     '{"schema_version":NaN,"cases":[]}',
                     '{"schema_version":Infinity,"cases":[]}',
                     '{"schema_version":1,"cases":[{"id":"a","id":"b"}]}'):
            proc = self.run_cli(text, 'cp1251')
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)['verdict'], 'ERROR')
            self.assertEqual(proc.stderr, b'')
        report = fixture()
        report['cases'][0]['id'] = 'Поросёнок 🐷'
        proc = self.run_cli(json.dumps(report), 'cp1251')
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertTrue(proc.stdout.isascii())
        self.assertEqual(json.loads(proc.stdout)['unexpected'], ['Поросёнок 🐷'])
        proc = self.run_cli(json.dumps(fixture()), 'cp1251')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.isascii())

    def test_missing_file_and_invalid_utf8(self):
        proc = subprocess.run([sys.executable, '-B', str(Path(memory.__file__)),
                               '/tmp/pig-750-no-such-file-🐷'], capture_output=True,
                              env={**os.environ, 'PYTHONIOENCODING': 'cp1251'})
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)['verdict'], 'ERROR')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'invalid.json'
            path.write_bytes(b'\xff')
            proc = subprocess.run([sys.executable, '-B', str(Path(memory.__file__)), str(path)],
                                  capture_output=True)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(json.loads(proc.stdout)['verdict'], 'ERROR')


if __name__ == '__main__':
    unittest.main()
