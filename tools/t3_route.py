#!/usr/bin/env python3
"""Read local routing inputs and emit a delegate_task target; never launch tasks."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re

REVIEW_TASKS = {'compact_review', 'final_review'}
ROUTINE_POOLS = {'pi_packet', 'qoder_cli', 'kiro_cli'}
PROVIDER_POOLS = {
    'pi_packet': 'pi_packet',
    'acpregistry_qoder_cli': 'qoder_cli',
    'acpregistry_kiro_cli': 'kiro_cli',
}
KIRO_REQUIREMENTS = ('checkpoint_after_each_step', 'compact_read_only_review')


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('timestamp requires timezone')
    return parsed.astimezone(timezone.utc)


def model_identity(value):
    # Strip provider prefixes only; normalize version punctuation (5.5 / 5-5).
    return re.sub(r'(?<=\d)\.(?=\d)', '-', value.strip().rsplit('/', 1)[-1].lower())


def known_pool(candidate):
    if candidate['model'].startswith('packet-token-factory/'):
        return 'pi_packet'
    return PROVIDER_POOLS.get(candidate['providerInstanceId'].casefold(), candidate['pool'])


def rejection(c, caps, quota, now, task, scope, codex_only, author):
    pool_kind = known_pool(c)
    if codex_only and c['driverKind'] != 'codex':
        return 'codex_only'
    scopes = c['input_scopes']
    if (not isinstance(scopes, list) or scope not in scopes
            or (pool_kind == 'pi_packet' and scope == 'private')):
        return 'input_scope'
    if pool_kind == 'kiro_cli' and task != 'compact_review':
        return 'kiro_compact_review_only'
    if task == 'final_review' and (pool_kind in ROUTINE_POOLS
                                   or model_identity(c['model']) == 'gpt-6-luna'
                                   or c.get('review_level') != 'heavy'):
        return 'final_review_requires_heavy_model'
    if author and model_identity(c['model']) == model_identity(author):
        return 'author_model'
    if c.get('expires_at') and now >= timestamp(c['expires_at']):
        return 'profile_expired'
    pool = quota.get('pools', {}).get(pool_kind, {})
    if pool.get('status') not in (['OK', 'WARN'] if c.get('allow_warn') else ['OK']):
        return 'quota_status'
    if (pool_kind == 'kiro_cli' or c.get('require_positive_credits')) and 'remaining_credits' not in pool:
        return 'quota_credits_missing'
    if 'remaining_credits' in pool:
        raw_credits = pool['remaining_credits']
        if isinstance(raw_credits, bool):
            return 'invalid_quota_credits'
        credits = float(raw_credits)
        if not math.isfinite(credits) or credits <= 0:
            return 'quota_exhausted'
    if pool.get('free_until_utc') is not None and now >= timestamp(pool['free_until_utc']):
        return 'quota_expired'
    if pool.get('trial_end') is not None and now >= timestamp(pool['trial_end'] + 'T00:00:00Z'):
        return 'quota_trial_expired'
    if c.get('fresh_quota_seconds') is not None:
        age = (now - timestamp(quota['checked_at'])).total_seconds()
        if age < 0 or age > c['fresh_quota_seconds']:
            return 'quota_stale'
    p = next((p for p in caps['providers']
              if p['providerInstanceId'] == c['providerInstanceId']), None)
    if p is None or p['driverKind'] != c['driverKind']:
        return 'provider_missing_or_driver_mismatch'
    permission = ('canRunChildTask' if p['providerInstanceId'] == caps['inheritedProviderInstanceId']
                  else 'canRunCrossProviderChildTask')
    if p.get(permission) is not True:
        return 'permission_denied:' + permission
    model = next((m for m in p.get('models', []) if m['id'] == c['model']), None)
    if model is None:
        return 'model_missing'
    schema = {o['id']: o.get('values', []) for o in (model.get('options') or [])}
    for key, value in c['options'].items():
        if key not in schema or value not in schema[key]:
            return 'unsupported_option:' + key
        if value in ('xhigh', 'max', 'ultra', 'ultrathink'):
            return 'effort_above_high'
        if key == 'serviceTier' and value != 'default':
            return 'paid_service_tier'
    if c['driverKind'] == 'codex' and c['options'].get('serviceTier') != 'default':
        return 'codex_requires_default_tier'
    return None


def select(profile, caps, quota, task, *, now=None, input_scope='private',
           prefer=None, codex_only=False, author_model=None):
    now = now or datetime.now(timezone.utc)
    skipped = []

    def refuse(reason):
        return {'ok': False, 'error': reason, 'skipped': skipped}
    try:
        if input_scope not in ('public', 'sanitized', 'private'):
            return refuse('invalid_input_scope')
        names = list(profile['routes'][task])
        if task in REVIEW_TASKS and not (author_model or '').strip():
            return refuse('review_requires_author_model')
        if prefer:
            if prefer not in names:
                return refuse('preference_not_in_route')
            names.remove(prefer)
            names.insert(0, prefer)
        for name in names:
            try:
                c = profile['candidates'][name]
                reason = rejection(c, caps, quota, now, task, input_scope, codex_only,
                                   author_model if task in REVIEW_TASKS else None)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                reason = 'invalid_candidate_or_snapshot'
            if reason:
                skipped.append({'candidate': name, 'reason': reason})
                continue
            requirements = list(c.get('requirements', []))
            if known_pool(c) == 'kiro_cli':
                requirements = list(dict.fromkeys([*requirements, *KIRO_REQUIREMENTS]))
            return {'ok': True, 'candidate': name, 'target': {
                k: c[k] for k in ('providerInstanceId', 'driverKind', 'model', 'options')},
                'requirements': requirements, 'skipped': skipped}
        return refuse('no_eligible_candidate')
    except (KeyError, TypeError, ValueError):
        return refuse('invalid_profile_or_task')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('profile', 'capabilities', 'quota', 'task'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--prefer')
    parser.add_argument('--codex-only', action='store_true')
    parser.add_argument('--input-scope', choices=['public', 'sanitized', 'private'], default='private')
    parser.add_argument('--author-model')
    parser.add_argument('--now', help='timezone-aware ISO timestamp for reproducible checks')
    args = parser.parse_args(argv)
    try:
        inputs = [json.loads(Path(getattr(args, name)).read_text(encoding='utf-8-sig'))
                  for name in ('profile', 'capabilities', 'quota')]
        # Accept the structuredContent object itself or its transport wrapper.
        inputs[1] = inputs[1].get('structuredContent', inputs[1])
        result = select(*inputs, args.task, prefer=args.prefer, codex_only=args.codex_only,
                        input_scope=args.input_scope, author_model=args.author_model,
                        now=timestamp(args.now) if args.now else None)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        result = {'ok': False, 'error': 'invalid_input', 'detail': type(error).__name__, 'skipped': []}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
