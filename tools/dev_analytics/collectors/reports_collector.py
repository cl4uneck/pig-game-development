from __future__ import annotations
import sys
sys.dont_write_bytecode = True

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree
from ..constants import DEV_REPO_ID, format_utc
from ..security import redact_value


def _mtime(path):
    return format_utc(datetime.fromtimestamp(path.stat().st_mtime, timezone.utc))


def _duration_ms(value):
    parts = re.fullmatch(r'(?:(\d+)\.)?(\d+):(\d+):(\d+(?:\.\d+)?)', value or '')
    if not parts:
        return None
    days, hours, minutes, seconds = parts.groups()
    return round((((int(days or 0)*24 + int(hours))*60 + int(minutes))*60 + float(seconds))*1000, 4)


def collect_local_reports(dev_root: Path, *, extra_report_dirs: list[Path] | None = None) -> list[dict]:
    result = []
    seen = set()
    for root in [Path(dev_root) / 'Reports', *(extra_report_dirs or [])]:
        root = Path(root)
        checks = sorted((root / 'runs').glob('*/check.json')) + [root / 'check.json']
        for path in checks:
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding='utf-8-sig'))
                if not isinstance(data, dict):
                    continue
                identity = data.get('run_id') or (path.parent.name if path.parent != root else None)
                content = json.dumps(data, sort_keys=True, ensure_ascii=False)
                if (identity and ('id', identity) in seen) or ('content', content) in seen:
                    continue
                seen.add(('id', identity))
                seen.add(('content', content))
                result.append(redact_value(dict(event_type='test_result', source_id='local_reports', repository_id=DEV_REPO_ID,
                    occurred_at=data.get('finished_utc') or data.get('finished_at') or data.get('timestamp') or _mtime(path),
                    unique_key=f"check:{identity or path}", payload={'test_id': identity or path.name, 'status': data.get('status') or (
                        'passed' if data.get('ok') is True else 'failed' if data.get('ok') is False else 'unknown'), 'check': data})))
            except (OSError, ValueError, TypeError):
                continue
        for path in root.rglob('*.trx'):
            if path.resolve() in seen:
                continue
            seen.add(path.resolve())
            try:
                tree = ElementTree.parse(path)
                def local(element):
                    return element.tag.rsplit('}', 1)[-1]
                counters = next((e for e in tree.iter() if local(e) == 'Counters'), None)
                times = next((e for e in tree.iter() if local(e) == 'Times'), None)
                stamp = (times.get('finish') or times.get('creation')) if times is not None else None
                tests = []
                for node in tree.iter():
                    if local(node) != 'UnitTestResult':
                        continue
                    errors = [e.text for e in node.findall('./{*}Output/{*}ErrorInfo/{*}Message') if e.text]
                    tests.append(dict(test_id=node.get('testId') or node.get('testName'), name=node.get('testName'),
                                      status=node.get('outcome'), duration=node.get('duration'), duration_ms=_duration_ms(node.get('duration')), errors=errors))
                result.append(redact_value(dict(event_type='test_result', source_id='local_reports', repository_id=DEV_REPO_ID,
                    occurred_at=stamp or _mtime(path), unique_key=str(path), payload={'test_id': path.name,
                    'status': 'completed', 'counts': dict(counters.attrib) if counters is not None else {}, 'tests': tests})))
            except (OSError, ElementTree.ParseError, ValueError):
                continue
        for path in root.rglob('*.log'):
            if path.resolve() in seen:
                continue
            seen.add(path.resolve())
            try:
                lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
                findings = [line for line in lines if re.search(r'\b(?:warning|error)\s+CS\d+', line, re.I)]
                if findings:
                    result.append(redact_value(dict(event_type='test_result', source_id='local_reports', repository_id=DEV_REPO_ID,
                        occurred_at=_mtime(path), unique_key=str(path), payload={'test_id': path.name, 'status': 'completed', 'compiler_findings': findings})))
            except OSError:
                continue
    return result
