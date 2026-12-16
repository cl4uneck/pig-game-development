from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import time
from ..activation import record_first_events
from ..constants import DEV_REPO_ID, BASE_REPO_ID
from ..storage import AnalyticsPaths, AnalyticsStore
from . import sessions, git_collector, github_collector, reports_collector, t3_collector, quality_collector


def run_collection(paths: AnalyticsPaths, store: AnalyticsStore, *, offline: bool = False, include_github: bool = True, include_git: bool = True, include_reports: bool = True, include_t3: bool = True, include_quality: bool = True, since: str | None = None, github_runner=None, extra_report_dirs=None) -> dict:
    summary = {'collectors': {}, 'errors': []}
    def run(name, function):
        start = time.perf_counter()
        try:
            result = function()
            if isinstance(result, tuple):
                events, diagnostic = result
            else:
                events, diagnostic = result, None
            stats = store.upsert_events(events)
            summary['collectors'][name] = dict(count=len(events), **stats, diagnostic=diagnostic)
        except Exception as exc:
            summary['errors'].append({'collector': name, 'error': type(exc).__name__})
            summary['collectors'][name] = {'count': 0, 'status': 'error'}
        summary['collectors'][name]['overhead_ms'] = round((time.perf_counter()-start)*1000, 2)
    run('sessions', lambda: sessions.collect_session_logs(paths.dev_root / 'logs/sessions', include_team_events_dir=paths.team_events_dir))
    if include_git:
        for name, root, repo in [('git_dev', paths.dev_root, DEV_REPO_ID), ('git_base', paths.base_root, BASE_REPO_ID)]:
            if root.exists(): run(name, lambda root=root, repo=repo: git_collector.collect_git_history(root, repo, since=since))
    if include_github:
        for name, repo in [('github_dev', DEV_REPO_ID), ('github_base', BASE_REPO_ID)]:
            run(name, lambda repo=repo: github_collector.collect_github(repo, runner=github_runner, offline=offline, cache_dir=paths.local_dir / 'github-cache'))
    if include_reports: run('reports', lambda: reports_collector.collect_local_reports(paths.dev_root, extra_report_dirs=extra_report_dirs))
    if include_t3: run('t3', lambda: t3_collector.collect_t3_telemetry())
    if include_quality:
        def quality():
            sha = git_collector._git(paths.dev_root, 'rev-parse', 'HEAD').strip()
            return [quality_collector.make_quality_event(quality_collector.collect_code_quality(paths.dev_root), sha)]
        run('quality', quality)
    try:
        record_first_events(paths.team_store_dir, store)
    except (ValueError, OSError, KeyError) as exc:
        summary['errors'].append({'collector': 'first_events', 'error': type(exc).__name__})
    summary['overhead_ms'] = sum(row['overhead_ms'] for row in summary['collectors'].values())
    return summary
