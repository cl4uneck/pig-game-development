from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import json
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from ..constants import format_utc, now_utc
from ..security import redact_value

_COLUMNS = {
    'runs': 'run_id thread_id ordinal provider status requested_at completed_at provider_instance_id',
    'subagents': ('subagent_id thread_id run_id parent_node_id provider child_thread_id '
                  'origin status started_at completed_at driver provider_instance_id'),
}
_COUNTS = ('uncachedInputTokens', 'cachedInputTokens', 'cacheCreationTokens', 'outputTokens',
           'reasoningTokens', 'inputTokens', 'totalTokens', 'input_tokens', 'output_tokens',
           'cached_input_tokens', 'total_tokens', 'records', 'sessions')


def _stamp(value):
    if isinstance(value, (float, int)):
        value = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
    return format_utc(value)


def _event(kind, key, stamp, payload):
    return redact_value(dict(event_type=kind, source_id='t3', visibility_scope='local_machine',
                             occurred_at=_stamp(stamp), unique_key=key, payload=payload))


def _projections(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2.0)) as db:
        db.row_factory = sqlite3.Row
        for table, columns in _COLUMNS.items():
            try:
                rows = db.execute(f"SELECT {','.join(columns.split())} FROM orchestration_v2_projection_{table}")
                for row in rows:
                    data = dict(row)
                    for field in ('provider', 'driver', 'origin', 'provider_instance_id'):
                        value = data.get(field)
                        if isinstance(value, str) and value.lstrip().startswith(('{', '[')):
                            del data[field]
                            try:
                                obj = json.loads(value)
                            except ValueError:
                                continue
                            if isinstance(obj, dict):
                                for k in ('model', 'reasoningEffort', 'effort'):
                                    if isinstance(obj.get(k), str) and re.fullmatch(r'[\w./:+-]{1,150}', obj[k]):
                                        data[k] = obj[k]
                    try:
                        for k in ('requested_at', 'started_at', 'completed_at'):
                            if data.get(k) is not None:
                                data[k] = _stamp(data[k])
                        data['started_at'] = data.get('started_at') or data.get('requested_at')
                        data['finished_at'] = data.get('completed_at')
                        key = data.get('subagent_id') or data['run_id']
                        event = _event('agent_run', f'{table}:{key}', data['started_at'], data)
                        event['run_id'] = event['payload']['run_id']
                        yield event
                    except (ValueError, OverflowError, OSError):
                        continue
            except sqlite3.Error:
                continue


def _usage(path):
    stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    raw = json.loads(path.read_bytes())
    entries = raw.get('entries', [raw]) if isinstance(raw, dict) else raw
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        summary = entry.get('summary', entry)
        for j, bucket in enumerate(summary.get('buckets', [summary])):
            if not isinstance(bucket, dict):
                continue
            counts = bucket.get('totals', bucket)
            safe = {k: counts[k] for k in _COUNTS if type(counts.get(k)) is int and counts[k] >= 0}
            for k in ('model', 'provider'):
                if isinstance(bucket.get(k), str) and re.fullmatch(r'[\w./:+-]{1,150}', bucket[k]):
                    safe[k] = bucket[k]
            if safe:
                yield _event('quota_snapshot', f'usage:{i}:{j}', stamp, safe)


def _limits():
    script = Path(__file__).resolve().parents[2] / 't3_limits.py'
    result = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(script), '--json', '--api', 'never'],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=False)
    if result.returncode in (0, 10, 20) and result.stdout:
        return json.loads(result.stdout)
    return {}


def _quotas(data):
    for i, record in enumerate(data.get('providers', [])):
        safe = {k: record[k] for k in ('provider', 'model') if isinstance(record.get(k), str)}
        if data.get('decision') in ('stop', 'unknown', 'continue'):
            safe['decision'] = data['decision']
        for k in ('remaining', 'remaining_pct', 'used_pct', '5h', 'weekly'):
            if type(record.get(k)) in (int, float):
                safe[k] = record[k]
        windows = record.get('windows', [])
        if isinstance(windows, dict):
            windows = [dict(value, kind=key) if isinstance(value, dict) else dict(kind=key, remaining_pct=value)
                       for key, value in windows.items()]
        for window in windows:
            kind = window.get('kind') or window.get('id')
            key = {'session': '5h', 'five_hour': '5h', '5h': '5h',
                   'weekly': 'weekly', 'seven_day': 'weekly'}.get(kind)
            pct = window.get('remaining_pct')
            if key and type(pct) in (int, float) and 0 <= pct <= 100:
                safe[key] = min(safe.get(key, 100), pct)
        remaining = [safe[k] for k in ('5h', 'weekly', 'remaining_pct') if k in safe]
        if remaining:
            safe.setdefault('remaining', min(remaining))
            safe['limit'] = 100
        if safe:
            yield _event('quota_snapshot', f'limits:{i}', data.get('checked_at') or now_utc(), safe)


def collect_t3_telemetry(*, t3_data_dirs: list[Path] | None = None, limits_runner=None) -> tuple[list[dict], dict]:
    if t3_data_dirs is None:
        t3_data_dirs = [Path.home() / '.t3', Path.home() / '.config' / 't3']
        t3_data_dirs.extend(Path(os.environ[k]) for k in ('PIG_T3_DATA_DIR', 'T3_USERDATA', 'T3_HOME') if os.getenv(k))
        t3_data_dirs.extend(Path(os.environ[k]) / 't3' for k in ('APPDATA', 'LOCALAPPDATA') if os.getenv(k))
    events = []
    for directory in dict.fromkeys(map(Path, t3_data_dirs)):
        for reader, name in ((_projections, 'statev2.sqlite'), (_usage, 'usage-summary-cache-v1.json'),
                             (_usage, 'caches/usage-summary-cache-v1.json')):
            path = directory / name
            try:
                if path.is_file():
                    events.extend(reader(path))
            except (OSError, ValueError, TypeError, AttributeError, sqlite3.Error):
                continue
    diagnostic = {}
    try:
        raw = (limits_runner or _limits)()
        data = json.loads(raw) if isinstance(raw, (bytes, str)) else raw
        if data.get('decision') in ('stop', 'unknown', 'continue'):
            diagnostic['decision'] = data['decision']
        events.extend(_quotas(data))
    except Exception:
        pass  # Quota telemetry must never block local collection.
    diagnostic['status'] = 'available' if events else 'unavailable'
    return events, redact_value(diagnostic)
