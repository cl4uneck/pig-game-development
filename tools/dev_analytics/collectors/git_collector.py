from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from pathlib import Path
import subprocess
from ..security import redact_value


def _git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True,
                          encoding='utf-8', errors='replace', check=True, timeout=60).stdout


def _classify(path, binary):
    low = path.lower()
    if binary:
        return 'binary'
    if low.endswith('.meta'):
        return 'unity_meta'
    if any('/' + part + '/' in '/' + low for part in ('library', 'obj', 'bin', 'generated')):
        return 'generated'
    if low.endswith(('.md', '.rst', '.txt', '.adoc')) or low.startswith(('docs/', 'decisions/', 'architecture/', 'production/')):
        return 'docs'
    return 'code'


def collect_git_history(repo_path: Path, repository_id: str, *, since: str | None = None, max_commits: int = 500) -> list[dict]:
    args = ['log', '--numstat', '--no-renames', '--format=%x1e%H%x00%cI%x00%s', '-n', str(max_commits)]
    if since:
        args.append('--since=' + since)
    result = []
    for block in _git(repo_path, *args).split('\x1e'):
        if not block.strip():
            continue
        lines = block.strip().splitlines()
        parts = lines[0].split('\0', 2)
        if len(parts) != 3:
            continue
        sha, stamp, subject = parts
        files = []
        for line in lines[1:]:
            fields = line.split('\t', 2)
            if len(fields) != 3:
                continue
            added, deleted, path = fields
            binary = added == '-' or deleted == '-'
            files.append(dict(path=path, category=_classify(path, binary), module=path.split('/')[0],
                              added=None if binary else int(added), deleted=None if binary else int(deleted)))
        lower = subject.lower()
        result.append(redact_value(dict(event_type='git_commit', source_id='git', repository_id=repository_id,
                           commit_sha=sha, occurred_at=stamp, unique_key=sha,
                           payload=dict(files=files, rollback=lower.startswith('revert'),
                                        post_merge_fix=lower.startswith(('fix:', 'fix(', 'hotfix')),
                                        heuristic=True))))
    return result


def collect_worktrees(repo_path: Path, repository_id: str) -> list[dict]:
    rows = []
    for block in _git(repo_path, 'worktree', 'list', '--porcelain').strip().split('\n\n'):
        values = dict(line.split(' ', 1) if ' ' in line else (line, True) for line in block.splitlines())
        path = values.get('worktree')
        if not path:
            continue
        try:
            dirty = bool(_git(path, 'status', '--porcelain'))
            branch_updated_at = _git(path, 'log', '-1', '--format=%cI').strip()
        except (OSError, subprocess.SubprocessError):
            dirty, branch_updated_at = None, None
        rows.append(redact_value(dict(repository_id=repository_id, path=path, branch=values.get('branch'),
                                      head=values.get('HEAD'), dirty=dirty, branch_updated_at=branch_updated_at)))
    return rows
