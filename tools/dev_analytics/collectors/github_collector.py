from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import json
import re
import time
from pathlib import Path
from hashlib import sha256
if __package__.startswith("tools."):
    from ...github_reader import GitHub, GitHubError
    from ...team_data import parse_marker
else:
    from github_reader import GitHub, GitHubError
    from team_data import parse_marker
from ..constants import make_scoped_task_key, parse_utc
from ..security import redact_value, validate_safe_export
from ..storage import write_json


def _ci_payload(run, item):
    return dict(branch=item.get('head_branch') or run.get('head_branch'),
                trigger=run.get('event'), workflow_name=run.get('name'),
                name=item.get('name') or run.get('name'),
                run_url=run.get('html_url'), html_url=item.get('html_url') or run.get('html_url'),
                started_at=item.get('started_at') or item.get('run_started_at') or item.get('created_at'),
                updated_at=item.get('updated_at') or run.get('updated_at'),
                completed_at=item.get('completed_at') or (
                    run.get('updated_at') if item is run and run.get('status') == 'completed' else None),
                status=item.get('status'), conclusion=item.get('conclusion'))


_CLOSING_ISSUES = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      closingIssuesReferences(first: 100) {
        nodes { number repository { nameWithOwner } }
        pageInfo { hasNextPage }
      }
    }
  }
}
"""


def _closing_issues(gh, repo_id, number):
    owner, name = repo_id.split("/", 1)
    try:
        status, data, _ = gh.api("POST", "graphql", {
            "query": _CLOSING_ISSUES, "variables": dict(owner=owner, name=name, number=number)})
        if status == 200 and not data.get("errors"):
            return data["data"]["repository"]["pullRequest"]["closingIssuesReferences"]
    except (GitHubError, OSError, KeyError, TypeError, AttributeError):
        pass  # Optional enrichment must not discard the REST results.
    return None


def _linked_issue(marker, detail, repo_id, gh):
    def valid(number):
        return int(number) if re.fullmatch(r"[1-9][0-9]*", str(number)) else None
    number = valid((marker or {}).get("issue"))
    if number:
        return number, True
    refs = detail.get("closingIssuesReferences")
    default_repo = repo_id if refs is not None else None
    if refs is None and gh is not None:
        refs = _closing_issues(gh, repo_id, detail["number"])
    if refs is None or (isinstance(refs, dict) and not isinstance(refs.get("nodes"), list)):
        return None, False
    if isinstance(refs, dict) and refs.get("pageInfo", {}).get("hasNextPage"):
        return None, True
    nodes = (refs.get("nodes") or []) if isinstance(refs, dict) else refs
    issues = {valid(node.get("number")) for node in nodes
              if isinstance(node, dict) and
              (node.get("repository") or {}).get("nameWithOwner", default_repo) == repo_id}
    issues.discard(None)
    return (next(iter(issues)) if len(issues) == 1 else None), True


def collect_github(repo_id: str, *, runner=None, offline: bool = False, cache_dir: Path | None = None, ttl_sec: int = 300, limit: int = 100, max_runs: int = 10) -> tuple[list[dict], dict]:
    cache = Path(cache_dir) / (sha256(f'v4:{repo_id}:{limit}:{max_runs}'.encode()).hexdigest() + '.json') if cache_dir else None
    def cached():
        if cache and cache.exists():
            try:
                data = json.loads(cache.read_text(encoding='utf-8'))
                return data if isinstance(data, list) else []
            except (OSError, ValueError):
                pass
        return []
    def result(rows, status, **extra):
        incomplete = [r['task_key'] for r in rows if r.get('payload', {}).get('timeline_status')
                      in ('cached', 'unavailable')]
        if incomplete:
            return rows, dict(status='partial', incomplete_timelines=incomplete, **extra)
        return rows, dict(status=status, **extra)

    if offline and runner is None:
        return result(cached(), 'cached' if cache and cache.exists() else 'unavailable', offline=True)
    if cache and cache.exists() and time.time() - cache.stat().st_mtime < ttl_sec:
        return result(cached(), 'cached')
    try:
        # Accept the github_reader CLI runner or a path -> decoded JSON fixture map.
        fixtures = runner if isinstance(runner, dict) else None
        gh = GitHub(repo_id, runner=runner) if fixtures is None else None
        def get(path, fields=None, *, optional=False, paginate=False):
            if fixtures is not None:
                url = f'/repos/{repo_id}/{path}'
                return fixtures.get(url, fixtures.get(url[1:], fixtures.get(path, {} if optional else [])))
            status, data, _ = gh.api('GET', 'repos/' + repo_id + '/' + path, fields or {}, paginate=paginate)
            if status != 200 and optional:
                return {}
            if status != 200:
                raise ValueError('github unavailable')
            return data
        rows = []
        previous = None
        issues = get('issues', {'state': 'all', 'per_page': min(limit, 100)})
        for issue in issues[:limit]:
            if 'pull_request' in issue:
                continue
            number = issue['number']; labels = [x.get('name', '') for x in issue.get('labels', []) if isinstance(x, dict)]
            marker = parse_marker(issue.get('body'), 'task') or {}
            payload = {k: marker.get(k) for k in ('task_id', 'depends_on', 'files', 'role', 'size')}
            payload.update(created_at=issue.get('created_at'), closed_at=issue.get('closed_at'),
                           labels=labels, status=issue.get('state'), milestone=(issue.get('milestone') or {}).get('title'), mechanic_ids=[x for label in labels for x in re.findall(r'Р(?:[1-9]|[12][0-9]|3[0-5])\b', label)])
            rows.append(dict(event_type='task_event', source_id='github_issues', repository_id=repo_id, task_id=number, task_key=make_scoped_task_key(repo_id, number), occurred_at=issue['updated_at'], unique_key='issue:' + str(number), payload=payload))
            try:
                timeline = get(f'issues/{number}/timeline', paginate=True)
            except (GitHubError, OSError, ValueError):
                timeline = None
            if not isinstance(timeline, list):
                # An empty 200 response is confirmed history. A failed request is not.
                if previous is None:
                    previous = {}
                    for row in cached():
                        if row.get('source_id') == 'github_issues':
                            previous.setdefault(row['task_key'], []).append(row)
                prior = previous.get(make_scoped_task_key(repo_id, number), [])
                transitions = [r for r in prior if r['payload'].get('action') in ('closed', 'reopened')]
                confirmed = transitions or any(r['payload'].get('timeline_status') in ('available', 'cached')
                                               for r in prior)
                payload['timeline_status'] = 'cached' if confirmed else 'unavailable'
                rows.extend(transitions)
                continue
            payload['timeline_status'] = 'available'
            for entry in timeline:
                if not isinstance(entry, dict) or entry.get('event') not in ('closed', 'reopened'):
                    continue
                if not entry.get('id') or not entry.get('created_at'):
                    continue
                rows.append(dict(event_type='task_event', source_id='github_issues',
                                 repository_id=repo_id, task_id=number,
                                 task_key=make_scoped_task_key(repo_id, number),
                                 occurred_at=entry['created_at'], unique_key=f"issue:{number}:timeline:{entry['id']}",
                                 payload=dict(action=entry['event'])))
        prs = get('pulls', {'state': 'all', 'per_page': min(limit, 100)})
        prior_links = None
        for pr in prs[:limit]:
            number = pr['number']
            detail = {**pr, **(get('pulls/' + str(number)) or {})}
            files = get('pulls/' + str(number) + '/files', {'per_page': 100})
            reviews = get('pulls/' + str(number) + '/reviews', paginate=True)
            payload = {k: detail.get(k) for k in ('state', 'created_at', 'additions', 'deletions', 'changed_files', 'merged_at', 'closed_at', 'merge_commit_sha')}
            body = detail.get('body') or ''
            marker = parse_marker(body, 'pr')
            labels = [x.get('name', '') if isinstance(x, dict) else x for x in detail.get('labels') or []]
            mechanics = re.findall(r'\bР(?:[1-9]|[12][0-9]|3[0-5])\b',
                                   '\n'.join([body, detail.get('title') or '', *labels]))
            submitted = [r for r in reviews if r.get('submitted_at') and r.get('state') != 'PENDING']
            first = min((r['submitted_at'] for r in submitted), default=None, key=parse_utc)
            duration = None
            if first and detail.get('created_at'):
                duration = (parse_utc(first)-parse_utc(detail['created_at'])).total_seconds()
            payload.update(
                files=[f.get('filename') for f in files],
                reviews=[dict(state=x.get('state'), submitted_at=x.get('submitted_at'),
                              round=x.get('commit_id') or x.get('submitted_at')) for x in reviews],
                swarm_pr={k: marker[k] for k in ('task_id', 'task_key', 'mechanic_ids', 'role', 'size')
                          if k in marker} if marker is not None else None, has_swarm_pr=marker is not None,
                mechanic_ids=sorted(set(mechanics), key=lambda m: int(m[1:])),
                review_rounds=len({r.get('commit_id') or r['submitted_at'] for r in submitted}),
                review_comments=detail.get('review_comments'), first_review_at=first,
                review_duration_seconds=duration,
                approvals=sum(r.get('state') == 'APPROVED' for r in reviews),
                changes_requested=sum(r.get('state') == 'CHANGES_REQUESTED' for r in reviews))
            issue_id, payload["issue_link_checked"] = _linked_issue(marker, detail, repo_id, gh)
            if payload["issue_link_checked"] is False:
                # Preserve the verified association in the offline rebuild source too.
                if prior_links is None:
                    prior_links = {r["pr_id"]: r.get("issue_id") for r in cached()
                                   if r.get("event_type") == "pr_event" and r.get("repository_id") == repo_id}
                issue_id = prior_links.get(number)
            rows.append(dict(event_type='pr_event', source_id='github', repository_id=repo_id,
                             pr_id=number, issue_id=issue_id,
                             task_key=make_scoped_task_key(repo_id, issue_id) if issue_id else None,
                             occurred_at=detail['updated_at'], unique_key='pr:' + str(number), payload=payload))
        bound = max(0, min(max_runs, limit, 100))
        runs = get('actions/runs', {'per_page': bound}, optional=True) if bound else {}
        checked = set()
        for run in runs.get('workflow_runs', [])[:bound]:
            rid = run['id']; attempt = run.get('run_attempt', 1)
            rows.append(dict(event_type='ci_workflow_run', source_id='github_actions', repository_id=repo_id, run_id=str(rid), commit_sha=run.get('head_sha'), occurred_at=run['created_at'], unique_key=f'run:{rid}:{attempt}', payload=dict(_ci_payload(run, run), run_attempt=attempt)))
            jobs = get(f'actions/runs/{rid}/jobs', {'per_page': 100}, optional=True).get('jobs', [])
            for job in jobs:
                rows.append(dict(event_type='ci_job', source_id='github_actions', commit_sha=run.get('head_sha'), repository_id=repo_id, run_id=str(rid), occurred_at=job.get('started_at') or run['created_at'], unique_key=f'job:{job["id"]}', payload=dict(_ci_payload(run, job), job_id=job['id'], run_attempt=attempt)))
            sha = run.get('head_sha')
            if not sha or sha in checked:
                continue
            checked.add(sha)
            checks = get(f'commits/{sha}/check-runs', {'per_page': 100}, optional=True)
            for check in checks.get('check_runs', []):
                payload = _ci_payload(run, check)
                payload['check_id'] = check['id']
                rows.append(dict(event_type='check_run', source_id='github_actions', repository_id=repo_id,
                                 commit_sha=sha, occurred_at=check.get('started_at') or run['created_at'],
                                 unique_key=f'check:{check["id"]}', payload=payload))
        rows = redact_value(rows)
        validate_safe_export(rows)
        if cache:
            write_json(cache, rows)
        return result(rows, 'available')
    except Exception:
        data = cached()
        return result(data, 'cached' if data else 'unavailable')
