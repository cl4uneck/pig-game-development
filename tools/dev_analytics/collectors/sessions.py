from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import json
from pathlib import Path
from ..constants import DEV_REPO_ID, format_utc, parse_utc
from ..security import redact_value

if __package__.startswith("tools."):
    from ... import session_store
else:
    import session_store


def collect_session_logs(logs_dir: Path | None = None, *, root=None, repo_id=DEV_REPO_ID, include_team_events_dir: Path | None = None) -> tuple[list[dict], list[dict]]:
    events, diagnostics = [], []
    def diagnostic(path, error):
        diagnostics.append({'source': 'session_logs', 'file': path.name, 'error': error})
    records = (session_store.snapshot_directory(logs_dir) if logs_dir is not None
               else session_store.snapshot(root, include_local=True))
    diagnostics.extend(records.diagnostics)
    for path in records:
        try:
            data = path.decode()
            sid = data.get('session_id') or path.stem
            date = data.get('date')
            if not date:
                raise ValueError('missing date')
            default_at = format_utc(str(date)[:10] + 'T00:00:00Z')
            base = {'repository_id': repo_id, 'source_id': 'session_logs', 'session_id': sid,
                    'contributor': data.get('contributor'), 'machine': data.get('machine'),
                    'environment_type': data.get('environment_type') or 'production', 'visibility_scope': 'repository'}
            def emit(kind, fields, at=None, unique=None):
                stamp = format_utc(at or default_at)
                row = dict(base, event_type=kind, occurred_at=stamp, unique_key=unique,
                           payload=redact_value(fields))
                for field in ('task_id', 'run_id'):
                    if fields.get(field) is not None:
                        row[field] = fields[field]
                if stamp[:10] != str(date)[:10]:
                    row['payload']['crosses_midnight_utc'] = True
                events.append(row)
            emit('session_start', {'machine': data.get('machine'), 'orchestrator_model': data.get('orchestrator_model')}, data.get('started_at'), sid + ':start')
            for index, task in enumerate(data.get('tasks') or []):
                if not isinstance(task, dict):
                    continue
                task_id = task.get('task_id')
                emit('task_event', {'task_id': task_id, 'status': task.get('status')}, task.get('at'), f'{sid}:task:{index}')
                for n, run in enumerate(task.get('runs') or []):
                    if not isinstance(run, dict):
                        continue
                    allowed = ('run_id', 'parent_run_id', 'role', 'provider', 'model', 'requested_model', 'effort', 'active_time_sec', 'tokens', 'estimated_api_cost_usd', 'pricing_version', 'status', 'attempt', 'started_at', 'finished_at')
                    payload = {key: run[key] for key in allowed if key in run}
                    payload.setdefault('status', task.get('status'))
                    payload.update(task_id=task_id, run_id=run.get('run_id') or f'{sid}:{index}:{n}', orchestrator_model=data.get('orchestrator_model'))
                    emit('agent_run', payload, run.get('started_at') or run.get('at'), f'{sid}:run:{index}:{n}')
                for category in ('skills', 'subagents', 'tools'):
                    for n, item in enumerate(task.get(category + '_used') or []):
                        item = item if isinstance(item, dict) else {'name': str(item)}
                        emit('tool_usage', {'name': item.get('name'), 'origin': item.get('origin'), 'category': category, 'task_id': task_id}, task.get('at'), f'{sid}:{index}:{category}:{n}')
            stamps = []
            for n, event in enumerate(data.get('swarm_events') or []):
                if isinstance(event, dict):
                    fields = {**event, 'action': event.get('type') or event.get('action')}
                    kind = 'friction' if fields['action'] == 'friction' else 'swarm_event'
                    if kind == 'friction':
                        fields.update(event.get('details') or {})
                        fields['category'] = fields.get('kind') or fields.get('category')
                    emit(kind, fields, event.get('at'), f'{sid}:swarm:{n}')
                    if event.get('at'):
                        stamps.append(parse_utc(event['at']))
            for n, item in enumerate(data.get('friction') or []):
                if isinstance(item, dict):
                    emit('friction', item, item.get('at'), f'{sid}:friction:{n}')
            swarm = data.get('swarm')
            status = (swarm.get('stop_reason') if isinstance(swarm, dict) else None) or data.get('status')
            if data.get('finished_at') or status:
                finish = data.get('finished_at') or (max(stamps) if stamps else str(date)[:10] + 'T23:59:59Z')
                emit('session_finish', {'status': status}, finish, sid + ':finish')
        except (OSError, ValueError, TypeError, OverflowError):
            diagnostic(path, 'invalid_or_unreadable_session')
    if include_team_events_dir:
        # Prefer the live envelope (parent run, task links) over its file projection.
        positions = {(r['repository_id'], r['event_type'], r['unique_key']): i
                     for i, r in enumerate(events)}
        for path in sorted(Path(include_team_events_dir).glob('*/*.jsonl')):
            try:
                with path.open(encoding='utf-8-sig') as handle:
                    for line in handle:
                        if not line.strip():
                            continue
                        try:
                            row = json.loads(line)
                            if isinstance(row, dict):
                                key = (row.get('repository_id'), row.get('event_type'), row.get('unique_key'))
                                if row.get('source_id') == 'session_logs' and key in positions:
                                    i = positions[key]
                                    live = redact_value(row)
                                    live['payload'] = {**events[i]['payload'], **live.get('payload', {})}
                                    events[i] = live
                                else:
                                    events.append(redact_value(row))
                            else:
                                raise ValueError()
                        except (ValueError, TypeError):
                            diagnostic(path, 'invalid_event')
            except OSError:
                diagnostic(path, 'unreadable_events')
    return events, diagnostics
