#!/usr/bin/env python3
"""Verify a stage-1 event catalog package against the M4 template contract.

Usage: python3 tools/narrative/verify_event_catalog.py PACKAGE [PACKAGE ...]
           [--out report.json]

Contract: architecture/m4-event-catalog-template.md (pig-game-base), sections
3 and 6. A package is a UTF-8 JSON object with exactly the keys catalogVersion
(positive integer), stageId (integer 1) and events (nonempty list). Each event
carries exactly the fields of the template table: required id (unique,
event.stage1.<name>), stageId (equals the package stage), phases (nonempty list
of phase ids), trigger {id, params}, conditions (list of {id, params}, [] means
always), selection {mode, poolId} with mode weighted|guaranteed, weight (finite
number >= 0; in guaranteed mode it must be 1), effects (list of
{handlerId, target, params} with target stage|litter|initiator, [] allowed),
choices (list of branches {id, textKey, conditions, effects} with ids unique
inside the event, [] means no choice), limits {cooldownTicks, maxPerDay,
maxPerStage, maxPerRun} (integers >= 0), playModes (nonempty subset of
solo|coop, no duplicates), playerCount {min, max} (integers 1..4, min <= max,
consistent with playModes), tags (list of strings, [] allowed) and text
{titleKey, bodyKey}. Optional: exclusiveGroup, cutsceneId, branchId and
resolution (required exactly when choices is nonempty; its defaultBranchId must
name an existing branch of the same event). Unknown fields anywhere are
rejected (template 6: no silent ignoring), as are NaN/Infinity and duplicate
JSON members. A weighted pool whose weighted events sum to zero and hold no
guaranteed event can never launch and is reported as a conflict.

JSON parsing errors are violations (exit 1), not tool errors: the package
simply fails verification. Unreadable files are tool errors (exit 2).
Exit 0: pass; 1: violations; 2: tool/I/O error (argument syntax errors use
argparse's stderr). --out also writes the report. The report lists every
problem with code, JSON pointer and message; no absence of events is reported
as success (template 6: empty packages fail via the nonempty events rule).
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True

ID_PATTERN = re.compile(r'^event\.stage1\.[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$')
MODES = ('weighted', 'guaranteed')
TARGETS = ('stage', 'litter', 'initiator')
PLAY_MODES = ('solo', 'coop')
PACKAGE_KEYS = {'catalogVersion', 'stageId', 'events'}
EVENT_KEYS = {'id', 'stageId', 'phases', 'trigger', 'conditions', 'selection',
              'weight', 'effects', 'choices', 'limits', 'playModes',
              'playerCount', 'tags', 'text'}
EVENT_OPTIONAL_KEYS = {'exclusiveGroup', 'cutsceneId', 'branchId', 'resolution'}
TRIGGER_KEYS = {'id', 'params'}
CONDITION_KEYS = {'id', 'params'}
SELECTION_KEYS = {'mode', 'poolId'}
EFFECT_KEYS = {'handlerId', 'target', 'params'}
BRANCH_KEYS = {'id', 'textKey', 'conditions', 'effects'}
LIMIT_KEYS = {'cooldownTicks', 'maxPerDay', 'maxPerStage', 'maxPerRun'}
RESOLUTION_KEYS = {'policy', 'timeoutTicks', 'defaultBranchId'}
PLAYER_COUNT_KEYS = {'min', 'max'}
TEXT_KEYS = {'titleKey', 'bodyKey'}


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'duplicate JSON member: {key}')
        obj[key] = value
    return obj


def reject_constant(name):
    raise ValueError(f'non-finite JSON number: {name}')


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) \
        and math.isfinite(value)


def is_plain_str(value):
    return isinstance(value, str) and value != ''


def add(problems, code, pointer, message):
    problems.append({'code': code, 'pointer': pointer, 'message': message})


def check_keys(obj, allowed, pointer, problems, code='unknown_field'):
    extra = sorted(set(obj) - allowed)
    for key in extra:
        add(problems, code, f'{pointer}/{key}', f'unknown field: {key}')
    return extra


def check_object(obj, allowed, pointer, problems):
    """Report unknown and missing keys separately; True when exact."""
    if not isinstance(obj, dict):
        return False
    extra = check_keys(obj, allowed, pointer, problems)
    missing = sorted(allowed - set(obj))
    if missing:
        add(problems, 'shape', pointer,
            f'missing required fields: {", ".join(missing)}')
    return not extra and not missing


def check_condition_list(conditions, pointer, problems):
    if not isinstance(conditions, list):
        add(problems, 'type', pointer, 'conditions must be a list')
        return
    for i, condition in enumerate(conditions):
        at = f'{pointer}/{i}'
        if not isinstance(condition, dict):
            add(problems, 'shape', at,
                'condition must be an object with exactly id and params')
            continue
        if not check_object(condition, CONDITION_KEYS, at, problems):
            continue
        if not is_plain_str(condition['id']):
            add(problems, 'type', f'{at}/id', 'condition id must be a nonempty string')
        if not isinstance(condition['params'], dict):
            add(problems, 'type', f'{at}/params', 'condition params must be an object')


def check_effects(effects, pointer, problems):
    if not isinstance(effects, list):
        add(problems, 'type', pointer, 'effects must be a list')
        return
    for i, effect in enumerate(effects):
        at = f'{pointer}/{i}'
        if not isinstance(effect, dict):
            add(problems, 'shape', at,
                'effect must be an object with exactly handlerId, target, params')
            continue
        if not check_object(effect, EFFECT_KEYS, at, problems):
            continue
        if not is_plain_str(effect['handlerId']):
            add(problems, 'type', f'{at}/handlerId',
                'handlerId must be a nonempty string')
        if effect['target'] not in TARGETS:
            add(problems, 'target', f'{at}/target',
                f"target must be one of {', '.join(TARGETS)}")
        if not isinstance(effect['params'], dict):
            add(problems, 'type', f'{at}/params', 'effect params must be an object')


def check_event(event, index, stage_id, problems):
    pointer = f'/events/{index}'
    if not isinstance(event, dict):
        add(problems, 'shape', pointer, 'event must be an object')
        return None
    check_keys(event, EVENT_KEYS | EVENT_OPTIONAL_KEYS, pointer, problems)
    event_id = event.get('id')
    if not is_plain_str(event_id):
        add(problems, 'type', f'{pointer}/id', 'id must be a nonempty string')
    elif not ID_PATTERN.match(event_id):
        add(problems, 'id_format', f'{pointer}/id',
            'id must match event.stage1.<name>')
    if 'stageId' not in event or not is_int(event.get('stageId')):
        add(problems, 'type', f'{pointer}/stageId', 'stageId must be an integer')
    elif event['stageId'] != stage_id:
        add(problems, 'stage_mismatch', f'{pointer}/stageId',
            f'stageId must equal the package stageId ({stage_id})')
    phases = event.get('phases')
    if not isinstance(phases, list) or not phases:
        add(problems, 'shape', f'{pointer}/phases', 'phases must be a nonempty list')
    else:
        seen_phases = set()
        dup_phase = False
        for i, phase in enumerate(phases):
            if not is_plain_str(phase):
                add(problems, 'type', f'{pointer}/phases/{i}',
                    'phase id must be a nonempty string')
            elif phase in seen_phases:
                dup_phase = True
            else:
                seen_phases.add(phase)
        if dup_phase:
            add(problems, 'duplicate_phase', f'{pointer}/phases',
                'phase ids must be unique inside an event')
    trigger = event.get('trigger')
    if not isinstance(trigger, dict):
        add(problems, 'shape', f'{pointer}/trigger',
            'trigger must be an object with exactly id and params')
    elif check_object(trigger, TRIGGER_KEYS, f'{pointer}/trigger', problems):
        if not is_plain_str(trigger['id']):
            add(problems, 'type', f'{pointer}/trigger/id',
                'trigger id must be a nonempty string')
        if not isinstance(trigger['params'], dict):
            add(problems, 'type', f'{pointer}/trigger/params',
                 'trigger params must be an object')
    check_condition_list(event.get('conditions'), f'{pointer}/conditions',
                         problems)
    selection = event.get('selection')
    if not isinstance(selection, dict):
        add(problems, 'shape', f'{pointer}/selection',
            'selection must be an object with exactly mode and poolId')
    elif check_object(selection, SELECTION_KEYS, f'{pointer}/selection',
                      problems):
        if selection['mode'] not in MODES:
            add(problems, 'selection_mode', f'{pointer}/selection/mode',
                f"mode must be one of {', '.join(MODES)}")
        if not is_plain_str(selection['poolId']):
            add(problems, 'type', f'{pointer}/selection/poolId',
                'poolId must be a nonempty string')
    weight = event.get('weight')
    if not is_number(weight):
        add(problems, 'type', f'{pointer}/weight', 'weight must be a finite number')
    elif weight < 0:
        add(problems, 'negative_weight', f'{pointer}/weight', 'weight must be >= 0')
    elif isinstance(selection, dict) and selection.get('mode') == 'guaranteed' \
            and weight != 1:
        add(problems, 'guaranteed_weight', f'{pointer}/weight',
            'a guaranteed event requires weight 1')
    check_effects(event.get('effects'), f'{pointer}/effects', problems)
    choices = event.get('choices')
    branch_ids = set()
    if not isinstance(choices, list):
        add(problems, 'type', f'{pointer}/choices', 'choices must be a list')
        choices = None
    elif choices:
        seen_branches = set()
        for i, branch in enumerate(choices):
            at = f'{pointer}/choices/{i}'
            if not isinstance(branch, dict):
                add(problems, 'shape', at,
                    'branch must be an object with exactly id, textKey,'
                    ' conditions, effects')
                continue
            if not check_object(branch, BRANCH_KEYS, at, problems):
                continue
            branch_id = branch['id']
            if not is_plain_str(branch_id):
                add(problems, 'type', f'{at}/id', 'branch id must be a nonempty string')
            elif branch_id in seen_branches:
                add(problems, 'duplicate_branch', f'{at}/id',
                    f'duplicate branch id inside the event: {branch_id}')
            else:
                seen_branches.add(branch_id)
                branch_ids.add(branch_id)
            if not is_plain_str(branch.get('textKey')):
                add(problems, 'type', f'{at}/textKey',
                    'textKey must be a nonempty string')
            check_condition_list(branch.get('conditions'), f'{at}/conditions',
                                 problems)
            check_effects(branch.get('effects'), f'{at}/effects', problems)
    resolution = event.get('resolution')
    if choices == [] and 'resolution' in event:
        add(problems, 'extra_resolution', f'{pointer}/resolution',
            'resolution is allowed only when the event has choices')
    if choices and 'resolution' not in event:
        add(problems, 'missing_resolution', f'{pointer}/resolution',
            'an event with choices requires resolution')
    if isinstance(resolution, dict) and check_object(
            resolution, RESOLUTION_KEYS, f'{pointer}/resolution', problems):
        if not is_plain_str(resolution.get('policy')):
            add(problems, 'type', f'{pointer}/resolution/policy',
                'resolution policy must be a nonempty string')
        timeout = resolution.get('timeoutTicks')
        if not is_int(timeout) or timeout < 0:
            add(problems, 'limits', f'{pointer}/resolution/timeoutTicks',
                'timeoutTicks must be an integer >= 0')
        default_branch = resolution.get('defaultBranchId')
        if not is_plain_str(default_branch):
            add(problems, 'type', f'{pointer}/resolution/defaultBranchId',
                'defaultBranchId must be a nonempty string')
        elif default_branch not in branch_ids:
            add(problems, 'dangling_branch', f'{pointer}/resolution/defaultBranchId',
                f'defaultBranchId does not name a branch of this event:'
                f' {default_branch}')
    limits = event.get('limits')
    if not isinstance(limits, dict):
        add(problems, 'shape', f'{pointer}/limits',
            'limits must be an object with exactly cooldownTicks, maxPerDay,'
            ' maxPerStage, maxPerRun')
    elif check_object(limits, LIMIT_KEYS, f'{pointer}/limits', problems):
        for key in sorted(LIMIT_KEYS):
            value = limits[key]
            if not is_int(value) or value < 0:
                add(problems, 'limits', f'{pointer}/limits/{key}',
                    f'{key} must be an integer >= 0')
    group = event.get('exclusiveGroup')
    if 'exclusiveGroup' in event and not is_plain_str(group):
        add(problems, 'type', f'{pointer}/exclusiveGroup',
            'exclusiveGroup must be a nonempty string')
    play_modes = event.get('playModes')
    if not isinstance(play_modes, list) or not play_modes:
        add(problems, 'shape', f'{pointer}/playModes',
            'playModes must be a nonempty list')
    else:
        seen_modes = set()
        dup_mode = False
        for i, mode in enumerate(play_modes):
            if not isinstance(mode, str) or mode not in PLAY_MODES:
                add(problems, 'play_mode', f'{pointer}/playModes/{i}',
                    f"play mode must be one of {', '.join(PLAY_MODES)}")
            elif mode in seen_modes:
                dup_mode = True
            else:
                seen_modes.add(mode)
        if dup_mode:
            add(problems, 'duplicate_play_mode', f'{pointer}/playModes',
                'play modes must be unique inside an event')
    player_count = event.get('playerCount')
    if not isinstance(player_count, dict):
        add(problems, 'shape', f'{pointer}/playerCount',
            'playerCount must be an object with exactly min and max')
    elif check_object(player_count, PLAYER_COUNT_KEYS,
                      f'{pointer}/playerCount', problems):
        minimum, maximum = player_count.get('min'), player_count.get('max')
        for key, value in (('min', minimum), ('max', maximum)):
            if not is_int(value) or not 1 <= value <= 4:
                add(problems, 'player_count', f'{pointer}/playerCount/{key}',
                    f'{key} must be an integer from 1 to 4')
        if is_int(minimum) and is_int(maximum) and minimum > maximum:
            add(problems, 'player_count', f'{pointer}/playerCount',
                'playerCount min must not exceed max')
        if isinstance(play_modes, list):
            if 'solo' in play_modes and minimum != 1:
                add(problems, 'player_count', f'{pointer}/playerCount',
                    'solo support requires playerCount min == 1')
            if 'coop' in play_modes and is_int(maximum) and maximum < 2:
                add(problems, 'player_count', f'{pointer}/playerCount',
                    'coop support requires playerCount max >= 2')
    tags = event.get('tags')
    if not isinstance(tags, list):
        add(problems, 'type', f'{pointer}/tags', 'tags must be a list')
    else:
        for i, tag in enumerate(tags):
            if not is_plain_str(tag):
                add(problems, 'type', f'{pointer}/tags/{i}',
                    'tag must be a nonempty string')
    text = event.get('text')
    if not isinstance(text, dict):
        add(problems, 'shape', f'{pointer}/text',
            'text must be an object with exactly titleKey and bodyKey')
    elif check_object(text, TEXT_KEYS, f'{pointer}/text', problems):
        for key in sorted(TEXT_KEYS):
            if not is_plain_str(text[key]):
                add(problems, 'type', f'{pointer}/text/{key}',
                    f'{key} must be a nonempty string')
    if 'cutsceneId' in event and not is_plain_str(event['cutsceneId']):
        add(problems, 'type', f'{pointer}/cutsceneId',
            'cutsceneId must be a nonempty string')
    if 'branchId' in event and not is_plain_str(event['branchId']):
        add(problems, 'type', f'{pointer}/branchId',
            'branchId must be a nonempty string')
    return selection if isinstance(selection, dict) else None


def verify(data):
    """Verify one parsed package; return the list of problems."""
    problems = []
    if not isinstance(data, dict):
        add(problems, 'shape', '', 'package must be a JSON object')
        return problems
    check_keys(data, PACKAGE_KEYS, '', problems)
    version = data.get('catalogVersion')
    if 'catalogVersion' not in data or not is_int(version):
        add(problems, 'type', '/catalogVersion',
            'catalogVersion must be an integer')
    elif version <= 0:
        add(problems, 'catalog_version', '/catalogVersion',
            'catalogVersion must be > 0')
    stage_id = data.get('stageId')
    if 'stageId' not in data or not is_int(stage_id):
        add(problems, 'type', '/stageId', 'stageId must be an integer')
    elif stage_id != 1:
        add(problems, 'stage_id', '/stageId', 'stageId must be 1 for this package')
    events = data.get('events')
    if not isinstance(events, list) or not events:
        add(problems, 'shape', '/events', 'events must be a nonempty list')
        return problems
    seen_ids = set()
    for index, event in enumerate(events):
        check_event(event, index, stage_id, problems)
        if isinstance(event, dict) and is_plain_str(event.get('id')):
            event_id = event['id']
            if event_id in seen_ids:
                add(problems, 'duplicate_id', f'/events/{index}/id',
                    f'duplicate event id: {event_id}')
            seen_ids.add(event_id)
    return problems


def check_pools(data, problems):
    """Flag weighted pools that can never launch (zero total weight, no
    guaranteed event); separated from verify() so weights stay visible."""
    events = data.get('events') if isinstance(data, dict) else None
    if not isinstance(events, list):
        return
    pool_weights = {}
    guaranteed_pools = set()
    for event in events:
        if not isinstance(event, dict):
            continue
        selection = event.get('selection')
        if not isinstance(selection, dict) or not is_plain_str(selection.get('poolId')):
            continue
        pool_id = selection['poolId']
        if selection.get('mode') == 'guaranteed':
            guaranteed_pools.add(pool_id)
        elif selection.get('mode') == 'weighted' and is_number(event.get('weight')):
            pool_weights[pool_id] = pool_weights.get(pool_id, 0) + event['weight']
    for pool_id, total in pool_weights.items():
        if pool_id not in guaranteed_pools and total <= 0:
            add(problems, 'dead_pool', f'/events',
                f'weighted pool {pool_id} has total weight 0 and no guaranteed'
                ' event: nothing can ever launch')


def verify_package(data):
    problems = verify(data)
    check_pools(data, problems)
    return problems


def load_package(path):
    with open(path, encoding='utf-8-sig') as stream:
        return json.load(stream, object_pairs_hook=unique_object,
                         parse_constant=reject_constant)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('package', nargs='+', help='catalog package JSON files')
    parser.add_argument('--out', help='also write JSON report to this file')
    args = parser.parse_args(argv)
    problems = []
    files = 0
    tool_error = None
    for raw in args.package:
        files += 1
        try:
            data = load_package(raw)
        except (OSError, UnicodeError) as exc:
            tool_error = f'{raw}: {exc}'
            break
        except ValueError as exc:
            add(problems, 'json_parse', f'/{Path(raw).name}',
                f'package does not parse as strict JSON: {exc}')
            continue
        for problem in verify_package(data):
            problems.append({'file': raw, **problem})
    if tool_error is not None:
        report = {'tool': 'verify_event_catalog', 'status': 'error',
                  'error': tool_error}
        code = 2
    else:
        report = {'tool': 'verify_event_catalog',
                  'status': 'fail' if problems else 'pass',
                  'summary': {'files': files, 'problems': len(problems)},
                  'problems': problems}
        code = 1 if problems else 0
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=True, indent=2)
                                  + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
