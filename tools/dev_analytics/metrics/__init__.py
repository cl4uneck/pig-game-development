from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from collections import Counter, defaultdict
from math import ceil, isfinite
import json

from ..constants import DEV_REPO_ID, make_scoped_task_key, parse_utc


def normalize(events):
    if hasattr(events, "conn"):
        events = events.conn.execute("SELECT * FROM events ORDER BY occurred_at, rowid")
    rows, seen = [], set()
    for raw in events:
        row = dict(raw)
        payload = row.pop("payload", None) or json.loads(row.pop("payload_json", None) or "{}")
        e = {k: v for k, v in {**payload, **{k: v for k, v in row.items() if v is not None}}.items() if v is not None}
        if e.get("event_id") in seen:
            continue
        if e.get("event_id"):
            seen.add(e["event_id"])
        repo = e.setdefault("repository_id", DEV_REPO_ID)
        task = e.get("task_id") or e.get("issue_id")
        if task is not None:
            e["task_key"] = make_scoped_task_key(repo, task)
        if e.get("event_type") == "playtest_signal" and "gameVersion" in e:
            e.setdefault("game_version", e.pop("gameVersion"))
        if "milestone" in e:
            e.setdefault("milestone_id", e["milestone"])
        if "effort" in e:
            e.setdefault("reasoning_effort", e["effort"])
        if "reasoning_effort" in e:
            e.setdefault("effort", e["reasoning_effort"])
        if "role" in e:
            e.setdefault("agent_role", e["role"])
        rows.append(e)
    return sorted(rows, key=lambda e: parse_utc(e.get("occurred_at", "0001-01-01")))


def select(rows, *types):
    return [e for e in rows if e.get("event_type") in types]


def group(rows, *keys):
    result = defaultdict(list)
    for e in rows:
        key = tuple(e.get(k) for k in keys)
        result[key[0] if len(keys) == 1 else key].append(e)
    return result


def counts(rows, key):
    return dict(Counter(str(e[key]) for e in rows if e.get(key) is not None))


def items(value):
    return value if isinstance(value, (list, tuple)) else ([] if value is None else [value])


def numeric(x):
    return type(x) in (int, float) and isfinite(x)


def total(values):
    values = list(values)
    return sum(values) if values and all(map(numeric, values)) else None


def ratio(a, b):
    return a / b if numeric(a) and b else None


def seconds(start, end):
    if start and end:
        value = (parse_utc(end) - parse_utc(start)).total_seconds()
        if value >= 0:
            return value


def nearest_rank(values, p):
    data = sorted(x for x in values if numeric(x))
    return data[max(0, ceil(len(data) * p / 100) - 1)] if data else None


def distribution(values):
    data = [x for x in values if numeric(x)]
    return dict(sample_size=len(data), availability="exact" if data else "unavailable",
                median=nearest_rank(data, 50), **{f"p{p}": nearest_rank(data, p) for p in (75, 90, 95)})


def merge_intervals(intervals):
    merged = []
    for a, b in sorted((parse_utc(a), parse_utc(b)) for a, b in intervals if a and b):
        if b < a:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(b, merged[-1][1])
        else:
            merged.append((a, b))
    return merged


def duration(intervals):
    return total(seconds(a, b) for a, b in merge_intervals(intervals))


def overlay(rows):
    return {k: v for row in rows for k, v in row.items() if v is not None}
