#!/usr/bin/env python3
"""Unit and CLI tests for tools/narrative/verify_event_catalog.py.

Red-then-Green per architecture/m4-event-catalog-template.md section 6: a
valid package verifies clean (exit 0), every injected single violation is
reported and exits nonzero, and repairing the package restores exit 0.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

TOOL = Path(__file__).with_name('verify_event_catalog.py')
sys.path.insert(0, str(TOOL.parent))
import verify_event_catalog as vec  # noqa: E402


def valid_event(event_id='event.stage1.feeder_inspection', **overrides):
    event = {
        'id': event_id,
        'stageId': 1,
        'phases': ['phase.feeding'],
        'trigger': {'id': 'trigger.phase_entered', 'params': {}},
        'conditions': [
            {'id': 'condition.module_present',
             'params': {'moduleTag': 'tag.module.feeder'}},
        ],
        'selection': {'mode': 'weighted', 'poolId': 'pool.stage1.feeding'},
        'weight': 1,
        'effects': [
            {'handlerId': 'presentation.cue', 'target': 'stage',
             'params': {'cueId': 'cue.feeder_inspection'}},
        ],
        'choices': [],
        'limits': {'cooldownTicks': 1800, 'maxPerDay': 1,
                   'maxPerStage': 2, 'maxPerRun': 2},
        'exclusiveGroup': 'group.stage1.feeding_scene',
        'playModes': ['solo', 'coop'],
        'playerCount': {'min': 1, 'max': 4},
        'tags': ['tag.event.farm_routine', 'tag.event.shared'],
        'text': {'titleKey': 'event.stage1.feeder_inspection.title',
                 'bodyKey': 'event.stage1.feeder_inspection.body'},
    }
    event.update(overrides)
    return event


def valid_package(**overrides):
    package = {
        'catalogVersion': 1,
        'stageId': 1,
        'events': [valid_event()],
    }
    package.update(overrides)
    return package


def codes(problems):
    return sorted(p['code'] for p in problems)


class VerifyFunctionTests(unittest.TestCase):
    def assertClean(self, package):
        self.assertEqual(vec.verify_package(package), [])

    def assertSingleProblem(self, package, code):
        problems = vec.verify_package(package)
        self.assertEqual(codes(problems), [code],
                         json.dumps(problems, indent=2))
        return problems[0]

    def test_valid_package_is_clean(self):
        self.assertClean(valid_package())

    def test_valid_package_without_optional_fields(self):
        event = valid_event()
        del event['exclusiveGroup']
        self.assertClean(valid_package())

    def test_event_with_choices_and_resolution_is_clean(self):
        event = valid_event(
            choices=[
                {'id': 'branch.open_passage', 'textKey': 'event.stage1.x.branch.open',
                 'conditions': [], 'effects': []},
                {'id': 'branch.stay_quiet', 'textKey': 'event.stage1.x.branch.quiet',
                 'conditions': [], 'effects': []},
            ],
            resolution={'policy': 'vote', 'timeoutTicks': 300,
                        'defaultBranchId': 'branch.stay_quiet'},
            exclusiveGroup=None)
        del event['exclusiveGroup']
        event['choices'][0]['effects'] = [
            {'handlerId': 'sim.open_route', 'target': 'litter', 'params': {}}]
        self.assertClean(valid_package(events=[event]))

    def test_catalog_version_must_be_positive_int(self):
        for version in [1.5, '1', True, None]:
            with self.subTest(version=version):
                self.assertSingleProblem(
                    valid_package(catalogVersion=version), 'type')
        for version in [0, -1]:
            with self.subTest(version=version):
                self.assertSingleProblem(
                    valid_package(catalogVersion=version), 'catalog_version')

    def test_stage_id_must_be_one_and_match(self):
        problems = vec.verify_package(valid_package(stageId=2))
        self.assertEqual(codes(problems), ['stage_id', 'stage_mismatch'])
        event = valid_event(stageId=2)
        problem = self.assertSingleProblem(
            valid_package(events=[event]), 'stage_mismatch')
        self.assertEqual(problem['pointer'], '/events/0/stageId')

    def test_duplicate_event_ids_are_rejected(self):
        events = [valid_event(), valid_event()]
        problem = self.assertSingleProblem(
            valid_package(events=events), 'duplicate_id')
        self.assertIn('duplicate event id', problem['message'])

    def test_id_format(self):
        for bad, expected in [('stage1.feeder', 'id_format'),
                              ('event.stage2.feeder', 'id_format'),
                              ('event.stage1.', 'id_format'),
                              ('', 'type'), (5, 'type')]:
            with self.subTest(bad=bad):
                self.assertSingleProblem(
                    valid_package(events=[valid_event(bad)]), expected)

    def test_selection_mode(self):
        for bad in ['random', 'always', None]:
            with self.subTest(bad=bad):
                problems = vec.verify_package(valid_package(events=[
                    valid_event(selection={'mode': bad,
                                           'poolId': 'pool.x'})]))
                self.assertIn('selection_mode', codes(problems))

    def test_weight_rules(self):
        for bad in [-1, float('nan'), float('inf'), '1', True, None]:
            with self.subTest(bad=bad):
                problems = vec.verify_package(
                    valid_package(events=[valid_event(weight=bad)]))
                self.assertTrue(codes(problems), bad)
        problems = vec.verify_package(valid_package(events=[
            valid_event(weight=2,
                        selection={'mode': 'guaranteed',
                                   'poolId': 'pool.g'})]))
        self.assertIn('guaranteed_weight', codes(problems))
        self.assertClean(valid_package(events=[
            valid_event(weight=0,
                        selection={'mode': 'weighted', 'poolId': 'pool.a'}),
            valid_event('event.stage1.feeder_rush', weight=1,
                        selection={'mode': 'guaranteed', 'poolId': 'pool.a'}),
        ]))

    def test_zero_weight_pool_without_guaranteed_cannot_launch(self):
        problem = self.assertSingleProblem(valid_package(events=[
            valid_event(weight=0,
                        selection={'mode': 'weighted', 'poolId': 'pool.a'}),
        ]), 'dead_pool')
        self.assertIn('pool.a', problem['message'])

    def test_limits_must_be_nonnegative_integers(self):
        for key in ['cooldownTicks', 'maxPerDay', 'maxPerStage', 'maxPerRun']:
            with self.subTest(key=key):
                limits = {'cooldownTicks': 10, 'maxPerDay': 1,
                          'maxPerStage': 2, 'maxPerRun': 2}
                limits[key] = -1
                problems = vec.verify_package(
                    valid_package(events=[valid_event(limits=limits)]))
                self.assertIn('limits', codes(problems))
                limits[key] = 1.5
                problems = vec.verify_package(
                    valid_package(events=[valid_event(limits=limits)]))
                self.assertIn('limits', codes(problems))

    def test_play_modes_and_player_count_consistency(self):
        problems = vec.verify_package(valid_package(events=[
            valid_event(playModes=['solo'], playerCount={'min': 1, 'max': 1})]))
        self.assertEqual(problems, [])
        problems = vec.verify_package(valid_package(events=[
            valid_event(playModes=['solo'], playerCount={'min': 2, 'max': 4})]))
        self.assertIn('player_count', codes(problems))
        problems = vec.verify_package(valid_package(events=[
            valid_event(playModes=['coop'], playerCount={'min': 1, 'max': 1})]))
        self.assertIn('player_count', codes(problems))
        for bad in [['solo', 'solo'], ['solo', 'versus'], [], 'solo']:
            with self.subTest(bad=bad):
                problems = vec.verify_package(
                    valid_package(events=[valid_event(playModes=bad)]))
                self.assertTrue(codes(problems), bad)
        for bad in [{'min': 0, 'max': 4}, {'min': 1, 'max': 5},
                    {'min': 3, 'max': 2}, {'min': 1.5, 'max': 4}]:
            with self.subTest(bad=bad):
                problems = vec.verify_package(valid_package(events=[
                    valid_event(playerCount=bad)]))
                self.assertIn('player_count', codes(problems))

    def test_choices_and_resolution_contract(self):
        branch = {'id': 'branch.a', 'textKey': 'event.stage1.x.a',
                  'conditions': [], 'effects': []}
        problems = vec.verify_package(valid_package(events=[
            valid_event(choices=[dict(branch)])]))
        self.assertIn('missing_resolution', codes(problems))
        problems = vec.verify_package(valid_package(events=[
            valid_event(resolution={'policy': 'vote', 'timeoutTicks': 60,
                                    'defaultBranchId': 'branch.a'})]))
        self.assertIn('extra_resolution', codes(problems))
        problems = vec.verify_package(valid_package(events=[
            valid_event(choices=[dict(branch)],
                        resolution={'policy': 'vote', 'timeoutTicks': 60,
                                    'defaultBranchId': 'branch.missing'})]))
        self.assertIn('dangling_branch', codes(problems))
        problems = vec.verify_package(valid_package(events=[
            valid_event(choices=[dict(branch), dict(branch)],
                        resolution={'policy': 'vote', 'timeoutTicks': 60,
                                    'defaultBranchId': 'branch.a'})]))
        self.assertIn('duplicate_branch', codes(problems))
        problems = vec.verify_package(valid_package(events=[
            valid_event(choices=[dict(branch)],
                        resolution={'policy': 'vote', 'timeoutTicks': -1,
                                    'defaultBranchId': 'branch.a'})]))
        self.assertIn('limits', codes(problems))

    def test_effect_target_registry(self):
        for bad in ['litter', 'initiator']:
            problems = vec.verify_package(valid_package(events=[
                valid_event(effects=[
                    {'handlerId': 'presentation.cue', 'target': bad,
                     'params': {}}])]))
            self.assertEqual(problems, [])
        problems = vec.verify_package(valid_package(events=[
            valid_event(effects=[
                {'handlerId': 'presentation.cue', 'target': 'player',
                 'params': {}}])]))
        self.assertIn('target', codes(problems))

    def test_unknown_fields_are_rejected_everywhere(self):
        for pointer, mutation in [
            ('/', lambda p: p.update(unknown='x')),
            ('/events/0', lambda p: p['events'][0].update(scripts='run()')),
            ('/events/0/limits',
             lambda p: p['events'][0]['limits'].update(extra=1)),
            ('/events/0/text',
             lambda p: p['events'][0]['text'].update(en='hardcoded')),
            ('/events/0/selection',
             lambda p: p['events'][0]['selection'].update(bonus=2)),
        ]:
            with self.subTest(pointer=pointer):
                package = valid_package()
                mutation(package)
                problems = vec.verify_package(package)
                self.assertIn('unknown_field', codes(problems), pointer)
                self.assertTrue(
                    any(p['pointer'].startswith(pointer)
                        for p in problems), pointer)

    def test_empty_events_list_is_not_success(self):
        self.assertSingleProblem(valid_package(events=[]), 'shape')

    def test_duplicate_json_members_rejected(self):
        text = ('{"catalogVersion": 1, "stageId": 1, "catalogVersion": 2,'
                ' "events": []}')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'dup.json'
            path.write_text(text, encoding='utf-8')
            with self.assertRaises(ValueError):
                vec.load_package(path)

    def test_nan_and_infinity_rejected(self):
        for literal in ['NaN', 'Infinity']:
            with self.subTest(literal=literal):
                text = (f'{{"catalogVersion": 1, "stageId": 1,'
                        f' "weight": {literal},'
                        f' "events": [{json.dumps(valid_event())}]}}')
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / 'bad.json'
                    path.write_text(text, encoding='utf-8')
                    with self.assertRaises(ValueError):
                        vec.load_package(path)

    def test_missing_required_event_field(self):
        for key in ['id', 'phases', 'trigger', 'conditions', 'selection',
                    'weight', 'effects', 'choices', 'limits', 'playModes',
                    'playerCount', 'tags', 'text']:
            with self.subTest(key=key):
                event = valid_event()
                del event[key]
                problems = vec.verify_package(valid_package(events=[event]))
                self.assertTrue(codes(problems), key)


class CliTests(unittest.TestCase):
    def run_tool(self, *paths, extra=()):
        return subprocess.run(
            [sys.executable, str(TOOL), *paths, *extra],
            capture_output=True, text=True, timeout=60)

    def write_package(self, root, name, package):
        path = root / name
        path.write_text(json.dumps(package), encoding='utf-8')
        return path

    def test_valid_package_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self.write_package(root, 'ok.json', valid_package())
            result = self.run_tool(str(path))
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(result.stderr, '')
            report = json.loads(result.stdout)
            self.assertEqual(report['status'], 'pass')
            self.assertEqual(report['problems'], [])
            self.assertEqual(report['summary']['files'], 1)

    def test_violation_exits_nonzero_and_repairs_green(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = valid_package()
            package['events'].append(valid_event())
            red = self.write_package(root, 'red.json', package)
            result = self.run_tool(str(red))
            self.assertEqual(result.returncode, 1, result.stdout)
            report = json.loads(result.stdout)
            self.assertEqual(report['status'], 'fail')
            self.assertIn('duplicate_id',
                          [p['code'] for p in report['problems']])
            green = self.write_package(root, 'green.json', valid_package())
            result = self.run_tool(str(green))
            self.assertEqual(result.returncode, 0, result.stdout)

    def test_multiple_files_aggregate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok = self.write_package(root, 'ok.json', valid_package())
            bad = self.write_package(root, 'bad.json', valid_package(stageId=3))
            result = self.run_tool(str(ok), str(bad))
            self.assertEqual(result.returncode, 1, result.stdout)
            report = json.loads(result.stdout)
            self.assertEqual(report['summary']['files'], 2)
            self.assertEqual(
                {p['file'] for p in report['problems']}, {str(bad)})

    def test_broken_json_is_violation_not_tool_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'broken.json'
            path.write_text('{"catalogVersion": 1,', encoding='utf-8')
            result = self.run_tool(str(path))
            self.assertEqual(result.returncode, 1, result.stdout)
            report = json.loads(result.stdout)
            self.assertIn('json_parse',
                          [p['code'] for p in report['problems']])

    def test_unreadable_file_is_tool_error(self):
        result = self.run_tool(str(Path(tempfile.gettempdir()) / 'nope-1212.json'))
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertEqual(report['status'], 'error')

    def test_out_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self.write_package(root, 'red.json',
                                      valid_package(catalogVersion=0))
            out = root / 'report.json'
            result = self.run_tool(str(path), extra=('--out', str(out)))
            self.assertEqual(result.returncode, 1, result.stdout)
            report = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(report['status'], 'fail')
            self.assertIn('catalog_version',
                          [p['code'] for p in report['problems']])

    def test_no_args_fails_with_argparse_error(self):
        result = self.run_tool()
        self.assertEqual(result.returncode, 2)
        self.assertNotEqual(result.stderr, '')


if __name__ == '__main__':
    unittest.main()
