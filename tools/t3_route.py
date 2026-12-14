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
PROVIDER_POOLS = {
    'opencode_freeinference': 'opencode_freeinference',
    'acpregistry_qoder_cli': 'qoder_cli',
    'acpregistry_kiro_cli': 'kiro_cli',
}
KIRO_REQUIREMENTS = ('checkpoint_after_each_step', 'compact_read_only_review')


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('timestamp requires timezone')
    return parsed.astimezone(timezone.utc)


# Policy bounds are code, never profile metadata. Dates are exclusive UTC bounds.
POOL_EXPIRY = {'qoder_cli': '2026-12-20T00:00:00Z',
               'kiro_cli': '2027-01-01T00:00:00Z'}
QUOTA_MAX_AGE = 900
DEEPSEEK_MODELS = {'freeinference/deepseek-v4-flash', 'opencode/deepseek-v4.1-flash-free'}
CODEX_MODELS = {'gpt-6-luna', 'gpt-6-1-sol', 'gpt-6-1-terra', 'gpt-6-2-astra', 'gpt-6-3-astra'}
# Recognize Sol 6.2 in past runs without selecting it for new work.
AUTHOR_MODELS = CODEX_MODELS | {'gpt-6-2-sol', 'claude-sonnet-5-5',
    'claude-opus-5-5', 'claude-fable', 'gemini-4-neon', 'gemini-4-hydrogen',
    'deepseek-v4-flash', 'deepseek-v4-1-flash', 'deepseek-v4-1-reasoner'}


def model_identity(value):
    value = value.strip().casefold()
    # Display names, IDs, provider prefixes and trailing effort labels share identity.
    value = re.sub(r'[\s(/:_-]*(?:(?:reasoning[ _-]*)?effort[\s:=_-]*)?'
                   r'(?:low|medium|high|xhigh|max|ultra)[)\s]*$', '', value)
    value = value.rsplit('/', 1)[-1]
    value = re.sub(r'^(?:openai|codex|anthropic|kiro|google)[ :_-]+', '', value)
    value = re.sub(r'[^a-z0-9]+', '-', value).strip('-')
    if value == 'astra':
        value = 'gpt-6-3-astra'
    if value in ('deepseek-v4-1-flash-free', 'deepseek-ai-deepseek-v4-1-flash-1017'):
        value = 'deepseek-v4-1-flash'
    return value if value in AUTHOR_MODELS else None


def known_pool(candidate):
    model = candidate['model']
    provider = candidate['providerInstanceId'].casefold()
    detected = PROVIDER_POOLS.get(provider)
    if detected:
        return detected
    # Aliased provider IDs still obey the model/driver policy.
    if candidate['driverKind'] == 'codex':
        return 'codex'
    if model in ('efficient', 'fast'):
        return 'qoder_cli'
    if model_identity(model) == 'claude-sonnet-5-5':
        return 'kiro_cli'
    return None


def admission(c, task, pool):
    model, options = c['model'], c['options']
    identity = model_identity(model)
    if task == '3d_model':
        if (pool != 'codex' or c['driverKind'] != 'codex'
                or model != 'gpt-6.3-astra'
                or options != {'reasoningEffort': 'high', 'serviceTier': 'default'}):
            return '3d_model_requires_astra_high'
        return None
    if pool == 'codex':
        if identity not in CODEX_MODELS or c['driverKind'] != 'codex':
            return 'model_not_admitted'
        if set(options) != {'reasoningEffort', 'serviceTier'}:
            return 'invalid_codex_options'
        effort = options['reasoningEffort']
        if effort not in ('low', 'medium', 'high') or options['serviceTier'] != 'default':
            return 'invalid_codex_options'
        if identity == 'gpt-6-luna' and (task != 'standalone_runner' or effort not in ('low', 'medium')):
            return 'luna_routine_only'
        if identity == 'gpt-6-3-astra' and effort not in ('medium', 'high'):
            return 'astra_requires_medium_or_high'
    elif pool == 'opencode_freeinference':
        if c['driverKind'] != 'opencode' or model not in DEEPSEEK_MODELS:
            return 'model_not_admitted'
        if task not in ('standalone_runner', 'bounded_public_code'):
            return 'deepseek_routine_only'
        # Never claim high if the capability schema cannot express it.
        if options != {'variant': 'high'}:
            return 'deepseek_requires_high'
    elif pool == 'qoder_cli':
        if c['driverKind'] != 'acpRegistry' or model not in ('efficient', 'fast'):
            return 'model_not_admitted'
        if task in REVIEW_TASKS or options != {'mode': 'auto'}:
            return 'qoder_requires_routine_auto'
    elif pool == 'kiro_cli':
        if c['driverKind'] != 'acpRegistry' or identity != 'claude-sonnet-5-5':
            return 'model_not_admitted'
        if task != 'compact_review' or options != {'mode': 'semantic_reviewer', 'effortLevel': 'medium'}:
            return 'kiro_requires_compact_semantic_review'
    else:
        return 'model_not_admitted'
    return None


def rejection(c, caps, quota, now, task, scope, codex_only, author, expected_seconds):
    pool_kind = known_pool(c)
    reason = admission(c, task, pool_kind)
    if reason:
        return reason
    if codex_only and c['driverKind'] != 'codex':
        return 'codex_only'
    scopes = c['input_scopes']
    if (not isinstance(scopes, list) or scope not in scopes
            or (pool_kind == 'opencode_freeinference' and scope == 'private')):
        return 'input_scope'
    if author and model_identity(c['model']) == author:
        return 'author_model'
    pool = quota.get('pools', {}).get(pool_kind, {})
    expiry_bounds = [
        ('policy', POOL_EXPIRY.get(pool_kind)),
        ('profile', c.get('expires_at')),
        ('quota', pool.get('free_until_utc')),
    ]
    if pool.get('trial_end') is not None:
        expiry_bounds.append(('quota_trial', pool['trial_end'] + 'T00:00:00Z'))
    for source, expiry in expiry_bounds:
        if expiry is None:
            continue
        remaining = (timestamp(expiry) - now).total_seconds()
        if remaining <= 0:
            return source + '_expired'
        if expected_seconds is None:
            return 'runtime_estimate_required'
        if remaining <= expected_seconds:
            return source + '_would_reach_expiry'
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
    max_age = c.get('fresh_quota_seconds', QUOTA_MAX_AGE)
    if type(max_age) not in (int, float) or not math.isfinite(max_age) or max_age < 0:
        return 'invalid_quota_freshness'
    timestamps = [quota['checked_at']]
    if 'checked_at' in pool:
        timestamps.append(pool['checked_at'])
    for checked_at in timestamps:
        age = (now - timestamp(checked_at)).total_seconds()
        if age < 0 or age > min(QUOTA_MAX_AGE, max_age):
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
           prefer=None, codex_only=False, author_model=None, expected_seconds=None):
    now = now or datetime.now(timezone.utc)
    skipped = []

    def refuse(reason):
        return {'ok': False, 'error': reason, 'skipped': skipped}
    try:
        if input_scope not in ('public', 'sanitized', 'private'):
            return refuse('invalid_input_scope')
        if expected_seconds is not None and (type(expected_seconds) is not int or expected_seconds < 1):
            return refuse('invalid_expected_seconds')
        names = list(profile['routes'][task])
        author = None
        if task in REVIEW_TASKS:
            if not (author_model or '').strip():
                return refuse('review_requires_author_model')
            author = model_identity(author_model)
            if author is None:
                return {**refuse('unknown_author_model'),
                        'detail': 'Pass the actual model ID used by the author. '
                                  'Qoder mode labels such as efficient and fast do not identify a model.'}
        if prefer:
            if prefer not in names:
                return refuse('preference_not_in_route')
            names.remove(prefer)
            names.insert(0, prefer)
        for name in names:
            try:
                c = profile['candidates'][name]
                reason = rejection(c, caps, quota, now, task, input_scope, codex_only,
                                   author, expected_seconds)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                reason = 'invalid_candidate_or_snapshot'
            if reason:
                skipped.append({'candidate': name, 'reason': reason})
                continue
            requirements = list(KIRO_REQUIREMENTS) if known_pool(c) == 'kiro_cli' else []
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
    parser.add_argument('--expected-seconds', type=int,
                        help=('upper bound in seconds from selector invocation to delegate completion, '
                              'including remaining checks, dispatch, startup wait and execution; '
                              'recalculate and rerun after delays; skip expiry-bound candidates '
                              'if the upper bound is unknown'))
    parser.add_argument('--now', help='timezone-aware ISO timestamp for reproducible checks')
    args = parser.parse_args(argv)
    try:
        inputs = [json.loads(Path(getattr(args, name)).read_text(encoding='utf-8-sig'))
                  for name in ('profile', 'capabilities', 'quota')]
        # Accept the structuredContent object itself or its transport wrapper.
        inputs[1] = inputs[1].get('structuredContent', inputs[1])
        result = select(*inputs, args.task, prefer=args.prefer, codex_only=args.codex_only,
                        input_scope=args.input_scope, author_model=args.author_model,
                        expected_seconds=args.expected_seconds,
                        now=timestamp(args.now) if args.now else None)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        result = {'ok': False, 'error': 'invalid_input', 'detail': type(error).__name__, 'skipped': []}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
