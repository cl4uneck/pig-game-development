from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import ast
import hashlib
import json
import os
import re
from collections import Counter
from bisect import bisect_right
if __package__.startswith("tools."):
    from ...unity_meta_check import _scan_entries
else:
    from unity_meta_check import _scan_entries
from pathlib import Path
from ..constants import DEV_REPO_ID, now_utc
from ..security import redact_value

_SKIP = {'.git', 'bin', 'obj', 'Library', 'Temp', '.analytics-local', 'node_modules', '.venv', '__pycache__'}
_MARKER = re.compile(r'\b(TODO|FIXME|HACK|XXX)\b')
_CS_LITERAL = re.compile(r'//[^\n]*|/\*.*?\*/|@"(?:""|[^"])*"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)
_CS_DECL = re.compile(
    r'\b(?:class|struct|record(?:\s+class|\s+struct)?)\s+(?P<cls>\w+)[^;{}]*?(?=\{)'
    r'|(?:^|(?<=[{};]))[ \t]*(?:\[[^\]\n]+\]\s*)*'
    r'(?!(?:return|throw|new|if|for|foreach|while|switch|catch|using|lock|else|do)\b)'
    r'(?:(?:public|protected|private|internal|static|virtual|sealed|async|override|partial|unsafe|extern|new)\s+)*'
    r'(?:[\w.?\[\]]+(?:<[^;{}()]+>)?\s+)?(?P<method>\w+)(?:<[^;{}()]+>)?\s*'
    r'\((?:[^;{}()]|\([^()]*\))*\)\s*(?:[^;{}=]*?)?(?=\{|=>)', re.M)
_CS_BRANCH = re.compile(r'\b(?:if|for|foreach|while|case|catch)\b|&&|\|\||\?\?|\?(?![?.\[])')
_UNITY = re.compile(r'\busing\s+(?:static\s+|\w+\s*=\s*)?(?:global::)?UnityEngine\b')
_SPACE = re.compile(r'\s+')


def _csharp(text, rel, boundaries, sizes):
    code = _CS_LITERAL.sub(lambda m: ' ' + '\n' * m.group().count('\n'), text)
    breaks = [m.start() for m in re.finditer('\n', code)]
    if rel.startswith('sim/'):
        for match in _UNITY.finditer(code):
            boundaries.append(dict(file=rel, line=1+bisect_right(breaks, match.start()), rule='sim_references_unity'))
    stack, ends = [], {}
    for brace in re.finditer('[{}]', code):
        if brace.group() == '{':
            stack.append(brace.start())
        elif stack:
            ends[stack.pop()] = brace.start()
    for match in _CS_DECL.finditer(code):
        start = match.start()
        end = ends.get(match.end()) if code[match.end()] == '{' else code.find(';', match.end())
        if end is None or end < 0:
            continue
        line = 1 + bisect_right(breaks, start)
        sizes.append(dict(file=rel, line=line, name=match['cls'] or match['method'],
                          kind='class' if match['cls'] else 'method',
                          lines=2+bisect_right(breaks, end)-line,
                          complexity=1+len(_CS_BRANCH.findall(code, match.end(), end)), heuristic=True))


def _python(text, rel, sizes):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    decisions = (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)
    def visit(node):
        kind = type(node)
        score = int(kind in decisions)
        if kind is ast.BoolOp:
            score += len(node.values)-1
        elif kind is ast.comprehension:
            score += 1+len(node.ifs)
        elif kind is ast.match_case and not isinstance(node.pattern, ast.MatchAs):
            score += 1
        for field in node._fields:
            value = getattr(node, field, None)
            if type(value) is list:
                for child in value:
                    if isinstance(child, ast.AST):
                        child_score = visit(child)
                        if kind is ast.ClassDef or type(child) not in scopes:
                            score += child_score
            elif isinstance(value, ast.AST) and value._fields:
                score += visit(value)
        if kind in scopes:
            sizes.append(dict(file=rel, name=node.name, line=node.lineno,
                              kind='class' if kind is ast.ClassDef else 'function',
                              lines=node.end_lineno-node.lineno+1, complexity=score+1, heuristic=True))
        return score

    visit(tree)


def collect_code_quality(dev_root: Path) -> dict:
    root = Path(dev_root)
    markers, sizes, boundaries = [], [], []
    blocks, duplicates = {}, {}
    dependencies = Counter()
    for area in ('sim', 'game/Assets/Scripts', 'tools', 'content'):
        folder = root / area
        if not folder.exists():
            continue
        for directory, dirs, files in os.walk(folder):
            dirs[:] = [name for name in dirs if name not in _SKIP]
            for name in files:
                path = Path(directory) / name
                rel = path.relative_to(root).as_posix()
                if path.suffix.lower() not in ('.py', '.cs'):
                    continue
                try:
                    text = path.read_text(encoding='utf-8-sig', errors='replace')
                    lines = text.splitlines()
                except OSError:
                    continue
                for number, line in enumerate(lines, 1):
                    for match in _MARKER.finditer(line):
                        markers.append(dict(file=rel, area=area, line=number, marker=match.group()))
                normalized = [_SPACE.sub(' ', line.strip()) for line in lines if line.strip()
                              and not line.lstrip().startswith(('#', '//', '/*', '*', 'using ', 'import ', 'from '))]
                for i in range(len(normalized)-5):
                    window = tuple(normalized[i:i+6])
                    if window in blocks:
                        duplicates.setdefault(window, [blocks[window]]).append(rel)
                    else:
                        blocks[window] = rel
                if path.suffix.lower() == '.py':
                    _python(text, rel, sizes)
                else:
                    _csharp(text, rel, boundaries, sizes)
    for directory, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if name not in _SKIP]
        for name in files:
            path = Path(directory) / name
            try:
                if name.endswith(('.csproj', '.props')):
                    dependencies['PackageReference'] += len(re.findall(r'<PackageReference\b', path.read_text(encoding='utf-8-sig', errors='replace')))
                elif name == 'requirements.txt':
                    dependencies['requirements'] += sum(bool(line.strip()) and not line.lstrip().startswith(('#', '-')) for line in path.read_text(encoding='utf-8-sig', errors='replace').splitlines())
                elif name in ('packages.json', 'manifest.json'):
                    obj = json.loads(path.read_text(encoding='utf-8-sig'))
                    dependencies[name] += len(obj.get('dependencies', {})) if isinstance(obj, dict) else 0
            except (OSError, ValueError, TypeError):
                pass
    missing, orphan = [], []
    assets = root / 'game/Assets'
    for directory, names in _scan_entries(assets, package=False):
        for name in sorted(names):
            if name.endswith('.meta'):
                if name[:-5] not in names:
                    orphan.append((directory/name).relative_to(root).as_posix())
            elif name+'.meta' not in names:
                missing.append((directory/name).relative_to(root).as_posix())
    repeated = [{'hash': hashlib.sha256('\n'.join(block).encode()).hexdigest(), 'files': files}
                for block, files in duplicates.items()]
    return dict(markers=markers, sizes=sizes, duplicated_blocks=repeated, dependencies=dict(dependencies),
                boundaries=boundaries, missing_meta=missing, orphan_meta=orphan, heuristic=True)


def make_quality_event(quality: dict, commit_sha: str, repository_id: str = DEV_REPO_ID, occurred_at: str | None = None) -> dict:
    return dict(event_type='quality_snapshot', source_id='quality', repository_id=repository_id, commit_sha=commit_sha, occurred_at=occurred_at or now_utc(), unique_key=commit_sha, payload=redact_value(quality))
