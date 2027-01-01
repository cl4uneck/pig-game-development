#!/usr/bin/env python3
"""Project-only T3 Code usage. Export daily counters, never thread IDs or messages."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from statistics import median
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIELDS = "turns complete partial input cached output priced micro_usd codex_log pi_log".split()
EXTRA_FIELDS = ("cache_creation_tokens", "reasoning_tokens", "unmeasured_turns")
REPOS = ("pig-game-development", "pig-game-base", "pig-workflow")
MATCHES = {"exact_root", "git_remote", "git_common_dir"}
HANDLE = re.compile(r"[a-zA-Z0-9-]{1,39}")
MODEL = re.compile(r"(?:gpt|gemini|claude|deepseek|muse)-[a-z0-9.+-]{1,35}")
MACHINE = re.compile(r"m-[0-9a-f]{12}")
# T3's built-in instances need not be present in the settings overrides.
# Their switch state is unknown unless stored explicitly.
DRIVERS = {"codex": "Codex", "antigravity": "Antigravity", "claudeAgent": "Claude",
           "opencode": "OpenCode", "pi": "Pi", "cursor": "Cursor", "fx": "FX",
           "kiro": "Kiro", "muse": "Muse"}
ROUTES = {"opencode_openrouter": "OpenRouter", "opencode_freeinference": "FreeInference",
          "pi_packet_ai_token_factory": "Pi Packet"}
PROVIDER = re.compile(r"(?:" + "|".join([*DRIVERS.values(), *ROUTES.values(), "Other"]) + r") [1-9][0-9]{0,3}")
STATES = {"enabled": "включён", "disabled": "выключен", "historical": "только история",
          "unknown": "статус неизвестен"}

# Only provider turns actually executed for this project. Forked history and the
# subagent index are references, never additional usage. tokenUsage is context size.
QUERY = """
SELECT x.provider_turn_id, x.thread_id, x.started_at, {completed} AS completed_at, x.status, p.driver,
       coalesce({instance_column}, json_extract(p.payload_json, '$.providerInstanceId'),
                json_extract(r.payload_json, '$.providerInstanceId'), p.driver, 'unknown') AS instance,
       json_extract(p.payload_json, '$.nativeThreadRef.nativeId') AS session,
       json_extract(x.payload_json, '$.nativeTurnRef.nativeId') AS turn,
       json_extract(x.payload_json, '$.turnTokenUsage') AS usage,
       coalesce(json_extract(x.payload_json, '$.model'),
                json_extract(r.payload_json, '$.modelSelection.model')) AS model
FROM orchestration_v2_projection_provider_turns x
JOIN orchestration_v2_projection_threads t ON x.thread_id=t.thread_id
LEFT JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id=x.provider_thread_id
LEFT JOIN orchestration_v2_projection_run_attempts a ON a.attempt_id=x.run_attempt_id
LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=a.run_id
WHERE t.project_id=? AND x.status != 'running'
ORDER BY x.started_at, x.provider_turn_id
"""


def machine_alias(data_dir=None):
    # Never transport a hostname, hardware ID, account ID or T3 instance ID.
    data_dir = data_dir or find_data_dir()
    for path in (data_dir.parent / "usage-host-id", data_dir / "environment-id"):
        try:
            seed = path.read_bytes().strip()
            if seed:
                break
        except OSError:
            pass
    else:
        seed = socket.gethostname().casefold().encode()
    return "m-" + hashlib.sha256(b"PigGame/T3/v2/" + seed).hexdigest()[:12]


def inventory(data_dir, rows):
    """Read only the driver and enabled flag. Never export display names or settings."""
    configured = {}
    settings = data_dir / "settings.json"
    if settings.is_file():
        instances = json.loads(settings.read_bytes()).get("providerInstances", {})
        if not isinstance(instances, dict):
            raise ValueError("Invalid provider settings")
        for key, item in instances.items():
            if isinstance(item, dict):
                enabled = item.get("enabled")
                state = ("enabled" if enabled else "disabled") if isinstance(enabled, bool) else "unknown"
                configured[key] = (item.get("driver", key), state)
        for key in DRIVERS:
            configured.setdefault(key, (key, "unknown"))
    for row in rows:
        configured.setdefault(row["instance"], (row["driver"], "historical" if settings.is_file() else "unknown"))
    names, states = {}, {}
    counts = Counter()
    for key, (driver, state) in sorted(configured.items()):
        family = next((name for prefix, name in ROUTES.items()
                       if key == prefix or key.startswith(prefix + "_")), DRIVERS.get(driver, "Other"))
        counts[family] += 1
        names[key] = f"{family} {counts[family]}"
        states[names[key]] = state
    return names, states


def canonical(path):
    return os.path.normcase(os.path.realpath(path.resolve()))


def git_common_dir(root):
    git = root / ".git"
    if git.is_file():
        prefix, _, target = git.read_text(encoding="utf-8").strip().partition(":")
        if prefix != "gitdir" or not target.strip():
            return None
        git = root / target.strip()
    if not git.is_dir():
        return None
    common = git / "commondir"
    if common.is_file():
        git = git / common.read_text(encoding="utf-8").strip()
    return git.resolve() if git.is_dir() else None


# Only the fetch URL in the origin section. Never follow config includes.
ORIGIN = re.compile(
    r"(?:https?://(?:[^/@\s]+@)?github\.com/|(?:git@)?github\.com:|(?:ssh|git)://(?:git@)?github\.com(?::\d+)?/)"
    r"(?:cl4uneck/(?:pig-game-development|pig-game-base|pig-workflow)|o-e-lytvynskyi/pig-workflow)(?:\.git)?/?",
    re.I,
)


def project_origin(common):
    config = common / "config"
    if not config.is_file():
        return False
    origin = False
    urls = []
    with config.open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            line = line.strip()
            if line.startswith("["):
                origin = bool(re.fullmatch(r'\[remote\s+"origin"\]\s*(?:[#;].*)?', line, re.I))
            elif origin:
                key, sep, value = line.partition("=")
                if sep and key.strip().lower() == "url":
                    urls.append(value.strip().strip('"'))
    return len(urls) == 1 and bool(ORIGIN.fullmatch(urls[0]))


def match_project(path, roots, common_dirs):
    if not isinstance(path, str) or not Path(path).is_absolute() or "\0" in path:
        return None
    try:
        root = Path(path).resolve()
        # Stop at the nearest repo, including an unrelated repo nested inside Pig Game.
        top = next((p for p in (root, *root.parents) if (p / ".git").exists()), None)
        if top is not None:
            common = git_common_dir(top)
            if not common:
                return None
            match = ("git_common_dir" if canonical(common) in common_dirs else
                     "git_remote" if project_origin(common) else None)
            if not match:
                return None
            return "exact_root" if canonical(root) in roots else match
        if canonical(root) in roots:
            return "exact_root"
        if not root.is_dir() or root == root.parent or root == Path.home().resolve():
            return None
        for candidate in (root / name for name in REPOS):
            if candidate.is_symlink():
                continue
            common = git_common_dir(candidate)
            if common:
                if canonical(common) in common_dirs:
                    return "git_common_dir"
                if project_origin(common):
                    return "git_remote"
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def project_turns(data_dir, workspace, diagnostics=None):
    roots = {canonical(workspace)}
    current = git_common_dir(ROOT)
    common_dirs = {canonical(current)} if current else set()
    for name in REPOS:
        candidate = workspace / name
        if candidate.is_symlink():
            continue
        top = next((p for p in (candidate, *candidate.parents) if (p / '.git').exists()), None)
        if top is not None:
            common = git_common_dir(top)
            if not common or (canonical(common) not in common_dirs and not project_origin(common)):
                continue
            common_dirs.add(canonical(common))
        elif not candidate.is_dir():
            continue
        roots.add(canonical(candidate))
    if diagnostics is None:
        diagnostics = {}
    diagnostics.update(total_projects=0, matched_projects=0, matched_by=[])
    uri = (data_dir / "statev2.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        columns = {r["name"] for r in db.execute("PRAGMA table_info(orchestration_v2_projection_provider_threads)")}
        turns = {r["name"] for r in db.execute("PRAGMA table_info(orchestration_v2_projection_provider_turns)")}
        query = QUERY.format(instance_column="p.provider_instance_id" if "provider_instance_id" in columns else "NULL",
                             completed="x.completed_at" if "completed_at" in turns else "NULL")
        seen = set()
        for project, path in db.execute("SELECT project_id,workspace_root FROM projection_projects"):
            diagnostics["total_projects"] += 1
            match = match_project(path, roots, common_dirs)
            if not match:
                continue
            diagnostics["matched_projects"] += 1
            if match not in diagnostics["matched_by"]:
                diagnostics["matched_by"].append(match)
            for row in db.execute(query, (project,)):
                key = (row["driver"], row["session"], row["turn"])
                if not all(key):
                    key = row["provider_turn_id"]
                if key not in seen:
                    seen.add(key)
                    yield row


def valid(values):
    return all(type(n) is int and n >= 0 for n in values) and values[1] <= values[0]


def utc_time(value):
    """T3 v2 stores ISO text. Also accept an explicitly sized Unix millisecond stamp."""
    if type(value) in (float, int) or isinstance(value, str) and value.isdecimal():
        stamp = float(value)
        if 1e12 <= stamp < 1e13:
            return datetime.fromtimestamp(stamp / 1000, timezone.utc)
        raise ValueError("Expected milliseconds")
    if not isinstance(value, str):
        raise ValueError("Missing T3 turn timestamp")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("T3 turn timestamp lacks a zone")
    return stamp.astimezone(timezone.utc)


def utc_day(value):
    return utc_time(value).date()


DAY_MS = 86_400_000
TURN_LIMIT_MS = 7_200_000


def daily_time(rows, diagnostics):
    intervals = []
    for row in rows:
        if row["status"] != "completed":
            continue
        try:
            start = utc_time(row["started_at"])
            end = utc_time(row["completed_at"])
        except (ValueError, OSError, OverflowError):
            continue
        if end >= start:
            intervals.append((start, (end - start) // timedelta(milliseconds=1), row["thread_id"]))

    normal = [duration for _, duration, _ in intervals if duration <= TURN_LIMIT_MS]
    replacement = (int(median(normal)) or 300_000) if normal else 300_000
    days = defaultdict(list)
    diagnostics["clamped_outlier_turns"] = 0
    for start, duration, thread in intervals:
        if duration > TURN_LIMIT_MS:
            diagnostics["clamped_outlier_turns"] += 1
            duration = replacement
        day = start.date()
        offset = (start - start.replace(hour=0, minute=0, second=0, microsecond=0)) // timedelta(milliseconds=1)
        stop = offset + duration
        days[day].append((offset, min(stop, DAY_MS), thread))
        if stop > DAY_MS:
            days[day + timedelta(days=1)].append((0, stop - DAY_MS, thread))

    result = []
    for day, parts in sorted(days.items()):
        exec_ms = active_ms = sessions = 0
        last = None
        for start, end, _ in sorted(parts, key=lambda part: part[0]):
            if last is None or start - last > 900_000:
                sessions += 1
                last = start
            active_ms += max(0, end - last)
            exec_ms += max(0, end - max(last, start))
            last = max(last, end)
        result.append(dict(date=day.isoformat(), exec_ms=exec_ms, active_ms=active_ms,
                           compute_ms=sum(end - start for start, end, _ in parts), sessions=sessions,
                           threads=len({thread for _, _, thread in parts}), turns=len(parts)))
    return result


def native_counts(path, driver, turn):
    """Read one Pi session or an exact Codex turn. Count each response once."""
    totals = [0] * 5
    seen = set()
    current = None
    try:
        with path.open("rb") as stream:
            for line in stream:
                if driver == "codex" and not any(k in line for k in (b'token_count', b'turn_context', b'task_started')):
                    continue
                obj = json.loads(line)
                if driver == "pi":
                    msg = obj.get("message", {})
                    if msg.get("role") != "assistant":
                        continue
                    u = msg.get("usage") or {}
                    key = obj.get("id")
                    values = [u["input"] + u["cacheRead"] + u["cacheWrite"], u["cacheRead"], u["output"],
                              u["cacheWrite"], 0]
                    if values[0] + values[2] != u.get("totalTokens"):
                        return None
                else:
                    p = obj.get("payload") or {}
                    if obj.get("type") == "turn_context" or p.get("type") == "task_started":
                        current = p.get("turn_id")
                    if current != turn or p.get("type") != "token_count" or not p.get("info"):
                        continue
                    info = p["info"]
                    key = info["total_token_usage"]["total_tokens"]
                    u = info["last_token_usage"]
                    values = [u.get(k) for k in ("input_tokens", "cached_input_tokens", "output_tokens")]
                    values.extend((0, 0 if u.get("reasoning_output_tokens") is None else u["reasoning_output_tokens"]))
                if not valid(values):
                    return None
                if key and key not in seen:
                    seen.add(key)
                    totals = [a + b for a, b in zip(totals, values)]
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return None
    return totals if sum(totals) else None


def native_files(data_dir, homes):
    # Never open an arbitrary path from a database field.
    for home in homes:
        for sub in ("sessions", "archived_sessions"):
            for path in (home / sub).rglob("rollout-*.jsonl"):
                yield ("codex", path.stem[-36:]), path
    for path in (data_dir / "providers").glob("*/agent/sessions/**/*.jsonl"):
        yield ("pi", str(path)), path


def model_name(raw):
    if not isinstance(raw, str):
        return "unknown"
    name = re.sub(r"(?::free|-free|-low|-medium|-high|-xhigh)+$", "", raw.rsplit("/", 1)[-1].lower())
    name = re.sub(r"^(claude-(?:sonnet|opus|haiku|fable)-\d+)\.(\d+)$", r"\1-\2", name)
    name = re.sub(r"^gpt-6-(\d+)-", r"gpt-6.\1-", name)
    if re.fullmatch(r"(?:deepseek-ai-)?deepseek-v4[.-]1-flash(?:-1017)?", name):
        return "deepseek-v4.1-flash"
    return name if MODEL.fullmatch(name) else "unknown"


# pig-workflow/server/model-prices.json, USD per million (input, cache read, output).
# Keep a local copy so standalone checkouts and isolated validation need no sibling repo.
WORKFLOW_DATE = "2026-12-22"
WORKFLOW_PRICES = {
    "claude-opus": (4, 0.2, 20),
    "claude-opus-5-5": (4, 0.2, 20),
    "claude-opus-5-6": (4, 0.2, 20),
    "claude-sonnet": (2, 0.1, 10),
    "claude-sonnet-5-5": (2, 0.1, 10),
    "claude-sonnet-5-6": (2, 0.1, 10),
    "claude-haiku": (0.1, 0.01, 0.5),
    "claude-haiku-5-5": (0.1, 0.01, 0.5),
    "claude-fable-5-2": (8, 0.2, 40),
    "gpt-5": (1.25, 0.125, 10),
    "gpt-5-mini": (0.25, 0.025, 2),
    "gpt-5.1": (1.25, 0.125, 10),
    "gpt-5.2": (1.75, 0.175, 14),
    "gpt-5.3-codex": (1.75, 0.175, 14),
    "gpt-5.4": (2.5, 0.25, 15),
    "gpt-6-luna": (0.1, 0.01, 0.5),
    "gpt-6.1-terra": (1, 0.05, 5),
    "gpt-6.2-sol": (2, 0.1, 10),
    "gpt-6.2-astra": (8, 0.4, 40),
    "gpt-6.3-astra": (8, 0.4, 40),
    "gemini-4-carbon": (4, 0.2, 20),
    "gemini-4-neon": (3, 0.15, 15),
    "gemini-4-hydrogen": (1.5, 0.075, 7.5),
    "gemini-helium": (1.5, 0.075, 7.5),
    "gemini-pro": (2, 0.2, 12),
    "gemini-flash": (0.75, 0.075, 3.75),
    "deepseek-v4.1-flash": (0.3, 0.006, 1.2),
}


def prices(data_dir):
    """USD per million tokens. Prefer the local provider rate card, then project estimates."""
    project = json.loads((ROOT / "tools/pricing.json").read_bytes())
    rates = {m: tuple(p[k] for k in ("input", "cached_input", "output")) for m, p in project["models"].items()}
    rates.update(WORKFLOW_PRICES)
    for name in ("gpt-6", "deepseek-v4.1-reasoner"):
        rates.pop(name, None)  # No published workflow estimate.
    fallback = set(rates)
    stamp = None
    try:
        cache = json.loads((data_dir / "usage-model-rates.json").read_bytes())
        stamp = datetime.fromtimestamp(cache["fetchedAtMs"] / 1000, timezone.utc).date().isoformat()
        canonical_cache = set()
        for name, price in cache["document"].items():
            if not isinstance(price, dict):
                continue
            values = [price.get(k) for k in ("input_cost_per_token", "cache_read_input_token_cost",
                                              "output_cost_per_token")]
            # Reject implausible text rates (>= $1,000/M), e.g. a schema change
            # from USD/token to USD/million. Never multiply a suspect card by 1M.
            if all(type(v) in (float, int) and 0 <= v < 0.001 for v in values) and values[0] and values[2]:
                model = model_name(name)
                if model == "unknown":
                    continue
                variant = bool(re.search(r"(?::free|-free|-low|-medium|-high|-xhigh)+$", name.lower()))
                if variant and model in canonical_cache:
                    continue
                if not variant:
                    canonical_cache.add(model)
                rates[model] = tuple(v * 1_000_000 for v in values)
                write = price.get("cache_creation_input_token_cost")
                if type(write) in (float, int) and 0 < write < 0.001:
                    rates[model] += (write * 1_000_000,)
                fallback.discard(model)
    except (OSError, TypeError, ValueError, KeyError, OverflowError, AttributeError):
        pass
    for model, rate in rates.items():
        if len(rate) == 3:
            rates[model] = (*rate, rate[0] * (1.25 if model.startswith("claude-") else 1))
    return rates, stamp, WORKFLOW_DATE, fallback


OPENCODE_USAGE = """
SELECT json_extract(m.data, '$.model.id'), json_extract(m.data, '$.tokens.input'),
       json_extract(m.data, '$.tokens.cache.read'), json_extract(m.data, '$.tokens.cache.write'),
       json_extract(m.data, '$.tokens.output'), json_extract(m.data, '$.tokens.reasoning')
FROM session_message u JOIN session_message m ON u.session_id = m.session_id
WHERE u.session_id=? AND u.type='user' AND u.id=? AND m.type='assistant' AND m.seq > u.seq
  AND m.seq < coalesce((SELECT min(b.seq) FROM session_message b
                        WHERE b.session_id=u.session_id AND b.seq>u.seq AND b.type IN ('user','idle')), 1e18)
"""


def opencode_counts(data_dir, session, turn, model):
    """Use an exact OpenCode user message, ending at idle even if the session continues."""
    if not session or not turn or model in ("mixed", "unknown"):
        return None
    locations = [Path.home() / ".local/share/opencode/opencode.db",
                 *(data_dir.parent / "tools/opencode").glob("*/data/opencode/opencode.db"),
                 *(data_dir / "providers").glob("*/data/opencode/opencode.db")]
    found = None
    for path in set(locations):
        if not path.is_file():
            continue
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                rows = list(db.execute(OPENCODE_USAGE, (session, turn)))
        except (OSError, sqlite3.Error):
            continue
        if not rows:
            continue
        totals = [0] * 5
        for name, inp, cached, write, output, reasoning in rows:
            if (inp, cached, write, output, reasoning) == (None,) * 5:
                # A cancelled turn can end with an unmetered error after metered replies.
                continue
            if (model_name(name) != model or
                    any(type(n) is not int or n < 0 for n in (inp, cached, write, output, reasoning))):
                return None
            totals[0] += inp + cached + write
            totals[1] += cached
            totals[2] += output + reasoning
            totals[3] += write
            totals[4] += reasoning
        if found is not None and totals != found:
            return None
        found = totals
    return found if found and sum(found) else None


def collect(data_dir, workspace, handle, *, homes=None, machine=None, since=None, checks=None):
    diagnostics = {"excluded_before_since_turns": 0}
    rows = list(project_turns(data_dir, workspace, diagnostics))
    # Count all references before the activation boundary. A Pi session can span it.
    multiplicity = Counter((r["driver"], r["session"]) for r in rows)
    start = utc_time(since) if since is not None else None
    included = []
    for row in rows:
        try:
            instant = utc_time(row["started_at"])
        except (ValueError, OSError, OverflowError):
            continue
        if start is not None and instant < start:
            diagnostics["excluded_before_since_turns"] += 1
        else:
            included.append(row)
    if checks is not None:
        checks["invalid_start"] = len(rows) - len(included) - diagnostics["excluded_before_since_turns"]
    rows = included
    names, providers = inventory(data_dir, rows)
    rates, stamp, fallback_stamp, fallback = prices(data_dir)
    if homes is None:
        homes = [Path.home() / ".codex", *Path.home().glob(".codex-t3-workspace*")]
        if os.getenv("CODEX_HOME"):
            homes.append(Path(os.environ["CODEX_HOME"]))
    files = dict(native_files(data_dir, homes)) if rows else {}
    daily = defaultdict(Counter)
    for r in rows:
        usage = json.loads(r["usage"] or "{}")
        if not isinstance(usage, dict):
            usage = {}
        models = usage.get("models") or [r["model"]]
        model = model_name(models[0]) if len(models) == 1 else "mixed"
        day = utc_day(r["started_at"])
        sums = daily[day.isoformat(), names[r["instance"]], model]
        sums["turns"] += 1
        values = [usage.get(k, 0) for k in ("inputTokens", "cachedInputTokens", "outputTokens",
                                            "cacheCreationTokens", "reasoningTokens")]
        values[3:] = [0 if value is None else value for value in values[3:]]
        status = usage.get("usageStatus") or "partial"
        if (usage.get("usageScope") not in ("main_agent", None) or status not in ("partial", "complete")
                or not ("inputTokens" in usage or "outputTokens" in usage) or not valid(values)):
            values = None
        elif "inputTokens" not in usage or "outputTokens" not in usage:
            status = "partial"
        # Normalize writes explicitly reported outside the input total before comparing sources.
        if values and values[3]:
            inp, cached, output, write, _ = values
            total = usage.get("totalTokens")
            if type(total) is int and total == inp + output:
                pass  # Input already contains both cached and cache creation tokens.
            elif type(total) is int and total == inp + write + output:
                values[0] += write
            elif type(total) is int and total == inp + cached + write + output:
                values[0] += cached + write
            elif inp < cached + write:
                values[0] += write
        source = (r["driver"], r["session"])
        # Pi logs are per session, so only use them for an unambiguous single turn.
        if not values or status == "partial":
            native = None
            if r["driver"] == "opencode":
                native = opencode_counts(data_dir, r["session"], r["turn"], model)
            elif source in files and (r["turn"] if r["driver"] == "codex" else multiplicity[source] == 1):
                native = native_counts(files[source], r["driver"], r["turn"])
            if native and (not values or (all(a >= b for a, b in zip(native[:3], values[:3]))
                                          and (native[:3] != values[:3] or native[3] > values[3]
                                               or native[4] > values[4]))):
                if values:
                    native[3:] = [max(a, b) for a, b in zip(native[3:], values[3:])]
                values = native
                status = "complete" if r["driver"] == "pi" and r["status"] == "completed" else "partial"
                sums[r["driver"] + "_log"] += 1
        if not values:
            sums["unmeasured_turns"] += 1
            continue
        inp, cached, output, write, reasoning = values
        sums.update({status: 1, "input": inp, "cached": cached, "output": output,
                     "cache_creation_tokens": write, "reasoning_tokens": reasoning})
        if model in rates:
            a, b, c, cache_write = rates[model]
            price = max(0, inp - cached - write) * a + cached * b + output * c + write * cache_write
            sums.update(priced=1, micro_usd=round(price))
    return {"version": 2, "handle": handle, "machine": machine or machine_alias(data_dir), "providers": providers,
            "daily_time": daily_time(rows, diagnostics), "diagnostics": diagnostics,
            "rates_date": stamp, "fallback_date": fallback_stamp,
            "fallback_models": sorted({model for _, _, model in daily} & fallback),
            "daily": [dict(day=day, provider=provider, model=model, **{k: values[k] for k in (*FIELDS, *EXTRA_FIELDS)},
                           **({"opencode_log": values["opencode_log"]} if values["opencode_log"] else {}))
                      for (day, provider, model), values in sorted(daily.items())]}


def iso_day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("Invalid date")
    return value


def report_rows(report):
    return report["daily"]


def row_end(row):
    return row.get("through", row["day"])


def report_end(report):
    return max(map(row_end, report_rows(report)), default="")


def validate_activity(report):
    days = report.get("daily_time", [])
    if not isinstance(days, list):
        raise ValueError("Invalid daily time")
    previous = ""
    counters = {"active_ms", "exec_ms", "compute_ms", "sessions", "threads", "turns"}
    for row in days:
        if (not isinstance(row, dict) or set(row) != counters | {"date"}
                or any(type(row[k]) is not int or row[k] < 0 for k in counters)
                or not row["exec_ms"] <= row["active_ms"] <= DAY_MS
                or row["compute_ms"] < row["exec_ms"] or row["sessions"] > row["turns"]
                or row["threads"] > row["turns"]
                or (row["turns"] == 0 and any(row[k] for k in ("active_ms", "exec_ms", "compute_ms")))
                or iso_day(row["date"]) <= previous):
            raise ValueError("Invalid daily time row")
        previous = row["date"]
    if "diagnostics" in report:
        diag = report["diagnostics"]
        counts = {"matched_projects", "total_projects", "excluded_before_since_turns", "clamped_outlier_turns"}
        if (not isinstance(diag, dict) or set(diag) != counts | {"matched_by"}
                or any(type(diag[k]) is not int or diag[k] < 0 for k in counts)
                or diag["matched_projects"] > diag["total_projects"]
                or not isinstance(diag["matched_by"], list)
                or any(not isinstance(key, str) or key not in MATCHES for key in diag["matched_by"])
                or len(set(diag["matched_by"])) != len(diag["matched_by"])
                or (diag["matched_projects"] == 0 and diag["matched_by"])):
            raise ValueError("Invalid T3 diagnostics")


def summarize(report, *, allow_empty=False):
    stats = Counter()
    keys = set()
    if not isinstance(report, dict) or type(report.get("version")) is not int or report["version"] not in (1, 2):
        raise ValueError("Invalid usage version")
    v2 = report["version"] == 2
    fields = {"version", "handle", "rates_date", "fallback_date", "fallback_models", "daily"}
    if v2:
        fields.update(("machine", "providers"))
    fields.update({"daily_time", "diagnostics"} & report.keys())
    validate_activity(report)
    if (set(report) != fields or not isinstance(report["handle"], str) or not HANDLE.fullmatch(report["handle"])
            or not isinstance(report_rows(report), list) or not isinstance(report["fallback_models"], list)
            or any(not isinstance(model, str) or not MODEL.fullmatch(model) for model in report["fallback_models"])):
        raise ValueError("Invalid usage report")
    if v2 and (not isinstance(report["machine"], str) or not MACHINE.fullmatch(report["machine"])
               or not isinstance(report["providers"], dict)
               or any(not isinstance(name, str) or not PROVIDER.fullmatch(name)
                      or not isinstance(state, str) or state not in STATES
                      for name, state in report["providers"].items())):
        raise ValueError("Invalid usage source")
    if report["rates_date"] is not None:
        iso_day(report["rates_date"])
    iso_day(report["fallback_date"])
    for row in report_rows(report):
        if not isinstance(row, dict):
            raise ValueError("Invalid usage row")
        counters = [*FIELDS, *(key for key in EXTRA_FIELDS if key in row)]
        if v2 and "opencode_log" in row:
            counters.append("opencode_log")
        expected = {"day", "model", *counters}
        if v2:
            expected.add("provider")
        if v2 and "through" in row:
            expected.add("through")
        if (set(row) != expected
                or v2 and (not isinstance(row["provider"], str) or row["provider"] not in report["providers"])
                or not isinstance(row["model"], str)
                or row["model"] not in ("unknown", "mixed") and not MODEL.fullmatch(row["model"])
                or any(type(row[k]) is not int or row[k] < 0 for k in counters)):
            raise ValueError("Invalid usage fields")
        key = iso_day(row["day"]), row.get("provider"), row["model"]
        known = row["complete"] + row["partial"]
        if iso_day(row_end(row)) < row["day"]:
            raise ValueError("Invalid usage period")
        if (key in keys or (v2 and not row["turns"])
                or ("unmeasured_turns" in row and row["unmeasured_turns"] != row["turns"] - known)
                or not row["priced"] <= known <= row["turns"] or row["cached"] > row["input"]
                or not row["priced"] and row["micro_usd"] or not known and (row["input"] or row["output"])
                or row["codex_log"] + row["pi_log"] + row.get("opencode_log", 0) > known):
            raise ValueError("Invalid usage bucket")
        keys.add(key)
        stats.update({k: row[k] for k in counters})
    if not allow_empty and not stats["complete"] + stats["partial"]:
        raise ValueError("No measured T3 Code turns for this workspace")
    return stats


def reports(root, snapshots=None):
    if snapshots is None:
        from session_usage import reports as load_snapshots
        snapshots = load_snapshots(root)
    result = {}
    for (handle, machine), doc in sorted(snapshots.items()):
        stats, machines = result.setdefault(handle, (Counter(), {}))
        stats.update(summarize(doc, allow_empty=True))
        machines[machine] = doc
    return result


def cost(stats):
    if not stats["priced"]:
        return "н/д"
    partial = "+" if stats["priced"] < stats["turns"] or stats["partial"] else ""
    price = "<$0.01" if 0 < stats["micro_usd"] < 10_000 else f"~${stats['micro_usd'] / 1_000_000:,.2f}"
    return f"{price}{partial} ({stats['priced']}/{stats['turns']})"


def api_summary(root, snapshots=None):
    totals = sum((stats for stats, _ in reports(root, snapshots).values()), Counter())
    return f"T3 Code · {cost(totals)}" if totals else ""


def render_usage(root, manual_rows, manual_totals_for, snapshots=None):
    data = reports(root, snapshots)
    if not data:
        return []

    def amount(n):
        return f"{n:,}".replace(",", " ")

    def t3_row(label, s):
        known = s["complete"] + s["partial"]
        if not known:
            return label, *(["н/д"] * 5), f"0/{s['turns']}" if s["turns"] else "нет ходов"
        hit = f" ({s['cached']/s['input']:.0%})" if s["input"] else ""
        return (label, amount(s["input"]), amount(s["cached"]) + hit, amount(s["output"]),
                amount(s["input"] + s["output"]), cost(s),
                f"{known}/{s['turns']} · {s['partial']} част.")

    lines = ["### Расход токенов", "",
             "С 16.12.2026 для участника с измеренными ходами T3 Code берём счётчики провайдера, "
             "для остальных — журналы сессий. У каждого участника один источник.", ""]
    totals = Counter()
    models = defaultdict(Counter)
    rows = []
    providers = []
    measured = set()
    for handle, (stats, machines) in data.items():
        for machine, doc in machines.items():
            label = f"`{handle}` · `{machine}`" if doc["version"] == 2 else f"`{handle}` · снимок v1"
            counters = defaultdict(Counter)
            dates = defaultdict(list)
            for r in report_rows(doc):
                values = {k: r[k] for k in FIELDS}
                models[r["model"]].update(values)
                provider = r.get("provider", "Без разбивки")
                counters[provider].update(values)
                if r["complete"] + r["partial"]:
                    dates[provider].extend((r["day"], row_end(r)))
            for name, state in sorted(doc.get("providers", {"Без разбивки": "unknown"}).items()):
                first = min(dates[name], default="н/д")
                providers.append((label, name, STATES[state], first, *t3_row("", counters[name])[1:]))
            days = [day for items in dates.values() for day in items]
            period = f"{min(days)} — {max(days)} UTC" if days else "нет измерений"
            note = f"{label} · {period} · тарифы T3 от {doc['rates_date'] or 'н/д'}."
            if doc["fallback_models"]:
                note += f" Для {', '.join(doc['fallback_models'])} взяты ставки проекта от {doc['fallback_date']}."
            lines.extend([note, ""])
        totals.update(stats)
        if stats["complete"] + stats["partial"]:
            measured.add(handle)
            rows.append((f"`{handle}`", "T3 Code", *t3_row("", stats)[1:]))
    manual = [r for r in manual_rows[:-1] if r[0].strip("`") not in measured]
    for r in manual:
        reason = "нет измерений T3" if r[0].strip("`") in data else "нет снимка T3"
        rows.append((r[0], f"Журналы · {reason}", *r[1:]))
    rows.append(("**Итого**", "T3 Code", *t3_row("", totals)[1:]))
    if manual:
        subtotal = manual_totals_for({r[0].strip("`") for r in manual})
        rows.append(("**Итого**", "Журналы", *subtotal[1:]))
    lines.extend(["| Контрибьютор | Источник | Input | Cached (hit %) | Output | Всего | API-оценка | Покрытие / точность |",
                  "|---|---|---:|---:|---:|---:|---:|---|"])
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    lines.extend(["", "T3 Code считает ходы агентов и субагентов с данными / все окончившиеся ходы. "
                  "«част.» — ходы с неполными счётчиками. Журналы считают запуски. "
                  "Cached уже входит в Input, reasoning — в Output. API показывает расчётный эквивалент в USD. "
                  "Оценка по базовым ставкам не отражает списания по подпискам и бесплатным квотам. "
                  "Знак + означает неполные данные. При неизвестном тарифе токены учитываются без цены.", "",
                  "#### Провайдеры T3 Code по участникам и машинам", "",
                  "С 17.12.2026 показаны также выключенные и архивные подключения. "
                  "Статус относится к моменту снимка. Номера различают подключения на одной машине. "
                  "Первая дата — первый измеренный ход в этом снимке, в том числе исторический.", "",
                  "| Участник · машина | Провайдер | Состояние | Первые данные UTC | Input | Cached | Output | Всего | API-оценка | Ходы |",
                  "|---|---|---|---|---:|---:|---:|---:|---:|---|"])
    lines.extend("| " + " | ".join(row) + " |" for row in providers)
    lines.extend(["",
                  "<details><summary>По моделям T3 Code</summary>", "",
                  "| Модель | Input | Cached | Output | Всего | API-оценка | Ходы |",
                  "|---|---:|---:|---:|---:|---:|---|"])
    for model, stats in sorted(models.items(), key=lambda item: -item[1]["input"]):
        row = t3_row(model, stats)
        if not stats["complete"] + stats["partial"]:
            row = (model, *(["н/д"] * 5), row[-1])
        lines.append("| " + " | ".join(row) + " |")
    lines.extend(["", f"По нативным журналам восстановлено ходов Codex — {totals['codex_log']}, "
                  f"Pi — {totals['pi_log']}, OpenCode — {totals['opencode_log']}. "
                  f"Без счётчиков — {totals['turns'] - totals['complete'] - totals['partial']}.",
                  "", "</details>", ""])
    return lines


def find_workspace():
    common = subprocess.check_output(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                     cwd=ROOT, encoding="utf-8").strip()
    return Path(common).parent.parent


def find_data_dir():
    for var in ("PIG_T3_DATA_DIR", "T3_USERDATA", "T3CODE_HOME", "T3_HOME"):
        if os.getenv(var):
            root = Path(os.environ[var]).expanduser()
            break
    else:
        root = Path.home() / ".t3"
    return root / "userdata" if (root / "userdata/statev2.sqlite").is_file() else root


def output_path(root, handle, machine):
    if not HANDLE.fullmatch(handle) or not MACHINE.fullmatch(machine):
        raise ValueError("Invalid T3 Code report owner")
    target = root / f"logs/usage/{handle}.json"
    if target.is_file() and json.loads(target.read_bytes()).get("machine", machine) != machine:
        return target.with_name(f"{handle}.{machine}.json")
    return target


def doctor(args):
    """Inspect the enrolled source without creating bindings, reports or logs."""
    from session_usage import binding_path, present, utc

    workspace = args.workspace or find_workspace()
    path = binding_path(workspace)
    if path.is_symlink():
        raise ValueError("Invalid binding")
    binding = json.loads(path.read_bytes()) if present(path) else None
    data_dir = args.data_dir or (Path(binding["data"]) if binding else find_data_dir())
    found = (data_dir / "statev2.sqlite").is_file()
    print("T3 DB found:", "yes" if found else "no")
    if not found:
        print("Check the T3 data directory and run tools/session_usage.py enroll.")
        return 1
    enrolled = binding and Path(binding["data"]).resolve() == data_dir.resolve()
    if args.include_project_history:
        since = None
    elif enrolled:
        since = binding["since"]
        if since is not None:
            utc(since)
        if args.since and (since is None or utc_time(args.since) > utc_time(since)):
            since = args.since
    else:
        since = args.since or datetime.now(timezone.utc).isoformat()
        print("No enrollment for this database. Run tools/session_usage.py enroll before syncing.")
    checks = {}
    doc = collect(data_dir, workspace, "doctor", since=since, checks=checks)
    stats = summarize(doc, allow_empty=True)
    diag = doc["diagnostics"]
    matched, total = diag["matched_projects"], diag["total_projects"]
    turns, excluded = stats["turns"], diag["excluded_before_since_turns"]
    known = stats["complete"] + stats["partial"]
    hours = sum(row["active_ms"] for row in doc["daily_time"]) / 3_600_000
    print(f"Pig Game projects matched: {matched}/{total}")
    print(f"Turns before since: {excluded}, at/after since: {turns}")
    print(f"Daily rows: {len(doc['daily'])}, daily_time rows: {len(doc['daily_time'])}, active hours: {hours:.2f}")
    print(f"Token coverage: {known / turns if turns else 0:.1%} ({known}/{turns}), unpriced turns: {turns - stats['priced']}")
    if total and not matched:
        print("Check the Pig Game workspace, Git origin and selected T3 database.")
        return 1
    if excluded:
        print("Older Pig Game turns excluded. Only with owner consent use sync-usage --include-history.")
    if not doc["daily"] and (turns or excluded or checks.get("invalid_start")):
        print("No daily rows. Check enrollment time and turn timestamps.")
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=["doctor"])
    parser.add_argument("--contributor", help="Owner of this local T3 Code account")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--output", type=Path)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--since", help="Only turns started at or after this UTC activation time")
    selection.add_argument("--include-project-history", "--include-history", action="store_true",
                           help="Explicitly include all recorded project turns, even before enrollment")
    args = parser.parse_args(argv)
    if args.command == "doctor":
        try:
            return doctor(args)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError,
                sqlite3.Error, subprocess.SubprocessError):
            print("T3 check failed. Check the local binding, database access and schema.", file=sys.stderr)
            return 1
    args.data_dir = args.data_dir or find_data_dir()
    handle = args.contributor or ""
    if not HANDLE.fullmatch(handle) or not (ROOT / f"logs/contributors/{handle}.json").is_file():
        parser.error("Unknown contributor")
    if args.since is None and not args.include_project_history:
        print("Choose --since <activation-time> or explicitly --include-project-history.", file=sys.stderr)
        return 2
    try:
        machine = machine_alias(args.data_dir)
        target = args.output or output_path(ROOT, handle, machine)
        doc = collect(args.data_dir, args.workspace or find_workspace(), handle, machine=machine, since=args.since)
        stats = summarize(doc, allow_empty=True)
        if target.exists():
            previous = json.loads(target.read_bytes())
            before = summarize(previous, allow_empty=True)
            if (previous["handle"] != handle or previous.get("machine", machine) != machine
                    or before["turns"] > stats["turns"]
                    or before["input"] + before["output"] > stats["input"] + stats["output"]):
                raise ValueError("Refusing to replace a broader or different T3 Code report")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as tmp:
            tmp.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp.name, target)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.CalledProcessError):
        print("T3 Code usage unavailable or inconsistent. Previous snapshot kept.", file=sys.stderr)
        return 2
    tokens = stats["input"] + stats["output"] if stats["complete"] + stats["partial"] else "n/a"
    print(f"{handle}: {tokens} tokens, {cost(stats)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
