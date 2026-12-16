from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import json
from datetime import datetime, timedelta
from hashlib import sha256
from .. import SCHEMA_VERSION
import re
import subprocess
import uuid
from pathlib import Path
from ..constants import PROJECT_ID, MECHANIC_IDS, DEV_REPO_ID, BASE_REPO_ID, now_utc
from ..security import redact_value, validate_safe_export
from ..storage import file_lock, write_json


def validate_manifest(manifest: dict) -> list[str]:
    if not isinstance(manifest, dict):
        return ['invalid manifest']
    errors = []
    for key in ('schema_version', 'build_id', 'project_id', 'game_version', 'repo_commits',
                'created_at', 'source'):
        if key not in manifest:
            errors.append('missing ' + key)
    if type(manifest.get('schema_version')) is not int or manifest['schema_version'] != SCHEMA_VERSION:
        errors.append('invalid schema_version')
    if manifest.get('project_id') != PROJECT_ID:
        errors.append('invalid project_id')
    build = manifest.get('build_id')
    if not isinstance(build, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', build):
        errors.append('invalid build_id')
    for key in ('game_version', 'source'):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            errors.append('invalid ' + key)
    try:
        stamp = manifest['created_at']
        if 'T' not in stamp or datetime.fromisoformat(stamp).utcoffset() != timedelta(0):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        errors.append('invalid created_at')
    commits = manifest.get('repo_commits')
    repos = (DEV_REPO_ID, BASE_REPO_ID)
    if not isinstance(commits, dict) or set(commits) != set(repos) or any(
            not isinstance(sha, str) or not re.fullmatch(r'[a-fA-F0-9]{40}', sha)
            for sha in commits.values()):
        errors.append('invalid repo_commits')
    mechanics = manifest.get('mechanic_ids', [])
    if not isinstance(mechanics, list) or any(not isinstance(m, str) or m not in MECHANIC_IDS for m in mechanics):
        errors.append('invalid mechanic_ids')
    prs = manifest.get('linked_prs', [])
    if not isinstance(prs, list) or any(
            not isinstance(p, dict) or p.get('repository_id', p.get('repo')) not in repos
            or not re.fullmatch(r'[1-9][0-9]*', str(p.get('pr_id', p.get('number')))) for p in prs):
        errors.append('invalid linked_prs')
    tasks = manifest.get('linked_tasks', [])
    if not isinstance(tasks, list) or any(
            not isinstance(t, str) or t.partition('#')[0] not in repos
            or not re.fullmatch(r'[1-9][0-9]*', t.partition('#')[2]) for t in tasks):
        errors.append('invalid linked_tasks')
    try:
        validate_safe_export(manifest)
    except (TypeError, ValueError):
        errors.append('unsafe manifest')
    return errors


def _setting(path, pattern):
    if path.is_file():
        match = re.search(pattern, path.read_text(encoding='utf-8-sig'), re.M)
        if match:
            return match.group(1).strip().strip("\"'")
    return None


def _content_version(root):
    version = _setting(root / 'sim/Sim.Core/ContentVersion.cs',
                       r'\bconst\s+string\s+\w+\s*=\s*"([^"]+)"')
    if version:
        return version
    # Match Sim.Core.ContentVersion.Compute (UTF-8 BOM and line-ending normalization).
    content = root / 'content'
    files = {p.relative_to(content).as_posix(): p for p in content.rglob('*') if p.is_file()}
    digest = sha256()
    for name in sorted(files, key=lambda s: s.encode('utf-16-be')):
        raw = files[name].read_bytes().removeprefix(b'\xef\xbb\xbf')
        normalized = raw.replace(b'\r\n', b'\n').replace(b'\r', b'\n')
        digest.update(f'{sha256(normalized).hexdigest()} {name}\n'.encode())
    return digest.hexdigest() if files else None


def export_build_manifest(dev_root: Path, base_root: Path | None, *, build_id: str | None = None, game_version: str | None = None, release_id: str | None = None, milestone_id: str | None = None, mechanic_ids: list[str] | None = None, linked_prs: list[dict] | None = None, linked_tasks: list[str] | None = None, out_dir: Path | None = None) -> dict:
    def sha(root):
        return subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True,
                              text=True, check=True, timeout=30).stdout.strip()
    commits = {DEV_REPO_ID: sha(dev_root)}
    if base_root:
        commits[BASE_REPO_ID] = sha(base_root)
    settings = Path(dev_root) / 'game/ProjectSettings'
    unity_version = _setting(settings / 'ProjectVersion.txt', r'^m_EditorVersion:[ \t]*(\S+)')
    content_version = None
    if game_version is None:
        bundle = _setting(settings / 'ProjectSettings.asset', r'^[ \t]*bundleVersion:[ \t]*(.*)$')
        content_version = _content_version(Path(dev_root))
        game_version = bundle or content_version or unity_version
    manifest = dict(schema_version=SCHEMA_VERSION, source='dev_analytics', content_version=content_version,
        project_id=PROJECT_ID, build_id=build_id or uuid.uuid4().hex,
        game_version=game_version, release_id=release_id, milestone_id=milestone_id,
        mechanic_ids=mechanic_ids or [], repo_commits=commits, unity_version=unity_version,
        linked_prs=linked_prs or [], linked_tasks=linked_tasks or [], created_at=now_utc())
    out = Path(out_dir or Path(dev_root) / 'logs/analytics/manifests') / (manifest['build_id'] + '.json')
    return save_manifest(out, manifest)


def save_manifest(path, manifest):
    if errors := validate_manifest(manifest):
        raise ValueError(', '.join(errors))
    path = Path(path)
    with file_lock(path.parent):
        # created_at is generated on export. An identical retry keeps the original timestamp.
        for existing in path.parent.glob('*.json'):
            if existing == path:
                continue
            try:
                other = json.loads(existing.read_text(encoding='utf-8-sig'))
            except ValueError:
                continue  # Unparseable files have no usable ID and are reported by list.
            if isinstance(other, dict) and other.get('build_id') == manifest['build_id']:
                raise ValueError('Conflicting build_id or output path')
        if path.exists():
            prior = json.loads(path.read_text(encoding='utf-8-sig'))
            if validate_manifest(prior) or prior != dict(manifest, created_at=prior['created_at']):
                raise ValueError('Conflicting build_id or output path')
            return prior
        write_json(path, manifest)
    return manifest


def load_manifests(manifests_dir: Path, *, cached=(), diagnostics=None) -> list[dict]:
    result = {}
    diagnostics = diagnostics if diagnostics is not None else []
    def add(data, origin):
        errors = validate_manifest(data)
        if errors:
            diagnostics.append(f"{origin}: {', '.join(errors)}")
            return
        row = dict(mechanic_ids=[], linked_prs=[], linked_tasks=[])
        row.update(data)
        if result.setdefault(row['build_id'], row) != row:
            diagnostics.append(f"{origin}: conflicting build_id")

    for path in sorted(Path(manifests_dir).glob('*.json')):
        try:
            add(json.loads(path.read_text(encoding='utf-8-sig')), path.name)
        except (ValueError, OSError):
            diagnostics.append(f"{path.name}: unreadable manifest")
    for raw in cached:
        try:
            add(json.loads(raw), 'SQLite')
        except (ValueError, TypeError):
            diagnostics.append("SQLite: unreadable manifest")
    return list(result.values())


def load_playtest_fixtures(fixture_path: Path) -> list[dict]:
    path = Path(fixture_path)
    text = path.read_text(encoding='utf-8-sig')
    data = [json.loads(line) for line in text.splitlines() if line.strip()] if path.suffix == '.jsonl' else json.loads(text)
    if isinstance(data, dict):
        data = [data]
    return [redact_value(dict(row, environment='fixture', is_synthetic=True)) for row in data if isinstance(row, dict)]
