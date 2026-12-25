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
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIELDS = "turns complete partial input cached output priced micro_usd codex_log pi_log".split()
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
SELECT x.provider_turn_id, x.started_at, x.status, p.driver,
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


def project_turns(data_dir, workspace):
    roots = {workspace.resolve(), *((workspace / name).resolve() for name in ("pig-game-base", "pig-game-development"))}
    uri = (data_dir / "statev2.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        columns = {r["name"] for r in db.execute("PRAGMA table_info(orchestration_v2_projection_provider_threads)")}
        query = QUERY.format(instance_column="p.provider_instance_id" if "provider_instance_id" in columns else "NULL")
        seen = set()
        for project, path in db.execute("SELECT project_id,workspace_root FROM projection_projects"):
            if not isinstance(path, str) or not Path(path).is_absolute():
                continue
            # T3 and Git can use different aliases of the same workspace (e.g. /var on macOS).
            try:
                project_root = Path(path).resolve()
            except (OSError, RuntimeError, ValueError):
                continue
            if project_root not in roots:
                continue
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


def native_counts(path, driver, turn):
    """Read one Pi session or an exact Codex turn. Count each response once."""
    totals = [0, 0, 0]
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
                    values = [u["input"] + u["cacheRead"] + u["cacheWrite"], u["cacheRead"], u["output"]]
                    if sum(values[::2]) != u.get("totalTokens"):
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
    name = re.sub(r"(:free|-free|-low|-medium|-high)$", "", raw.rsplit("/", 1)[-1])
    if name == "deepseek-ai-deepseek-v4-1-flash-1017":
        return "deepseek-v4.1-flash"
    return name if MODEL.fullmatch(name) else "unknown"


def prices(data_dir):
    """USD per million tokens. Prefer the local provider rate card, then project estimates."""
    project = json.loads((ROOT / "tools/pricing.json").read_bytes())
    rates = {m: tuple(p[k] for k in ("input", "cached_input", "output")) for m, p in project["models"].items()}
    fallback = set(rates)
    stamp = None
    try:
        cache = json.loads((data_dir / "usage-model-rates.json").read_bytes())
        stamp = datetime.fromtimestamp(cache["fetchedAtMs"] / 1000, timezone.utc).date().isoformat()
        for name, price in cache["document"].items():
            if not isinstance(price, dict):
                continue
            values = [price.get(k) for k in ("input_cost_per_token", "cache_read_input_token_cost",
                                              "output_cost_per_token")]
            # Reject implausible text rates (>= $1,000/M), e.g. a schema change
            # from USD/token to USD/million. Never multiply a suspect card by 1M.
            if all(type(v) in (float, int) and 0 <= v < 0.001 for v in values) and values[0] and values[2]:
                model = name.removeprefix("gemini/")
                rates[model] = tuple(v * 1_000_000 for v in values)
                fallback.discard(model)
    except (OSError, TypeError, ValueError, KeyError, OverflowError, AttributeError):
        pass
    return rates, stamp, project["updated_at"], fallback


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
        totals = [0, 0, 0]
        for name, inp, cached, write, output, reasoning in rows:
            if (inp, cached, write, output, reasoning) == (None,) * 5:
                # A cancelled turn can end with an unmetered error after metered replies.
                continue
            # Don't assign a mixed model, cache creation or incompatible format a guessed price.
            if (model_name(name) != model or write != 0 or
                    any(type(n) is not int or n < 0 for n in (inp, cached, output, reasoning))):
                return None
            totals[0] += inp + cached
            totals[1] += cached
            totals[2] += output + reasoning
        if found is not None and totals != found:
            return None
        found = totals
    return found if found and sum(found) else None


def collect(data_dir, workspace, handle, *, homes=None, machine=None, since=None):
    rows = list(project_turns(data_dir, workspace))
    # Count all references before the activation boundary. A Pi session can span it.
    multiplicity = Counter((r["driver"], r["session"]) for r in rows)
    if since is not None:
        start = utc_time(since)
        rows = [r for r in rows if utc_time(r["started_at"]) >= start]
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
        models = usage.get("models") or [r["model"]]
        model = model_name(models[0]) if len(models) == 1 else "mixed"
        day = utc_day(r["started_at"])
        sums = daily[day.isoformat(), names[r["instance"]], model]
        sums["turns"] += 1
        values = [usage.get(k) for k in ("inputTokens", "cachedInputTokens", "outputTokens")]
        status = usage.get("usageStatus")
        if (usage.get("usageScope") != "main_agent" or status not in ("partial", "complete")
                or not valid(values)):
            values = None
        source = (r["driver"], r["session"])
        # Pi logs are per session, so only use them for an unambiguous single turn.
        if not values or status == "partial":
            native = None
            if r["driver"] == "opencode":
                native = opencode_counts(data_dir, r["session"], r["turn"], model)
            elif source in files and (r["turn"] if r["driver"] == "codex" else multiplicity[source] == 1):
                native = native_counts(files[source], r["driver"], r["turn"])
            if native and (not values or all(a >= b for a, b in zip(native, values)) and native != values):
                values = native
                status = "complete" if r["driver"] == "pi" and r["status"] == "completed" else "partial"
                sums[r["driver"] + "_log"] += 1
        if not values:
            continue
        inp, cached, output = values
        sums.update({status: 1, "input": inp, "cached": cached, "output": output})
        if model in rates and not usage.get("cacheCreationTokens"):
            a, b, c = rates[model]
            sums.update(priced=1, micro_usd=round((inp - cached) * a + cached * b + output * c))
    return {"version": 2, "handle": handle, "machine": machine or machine_alias(data_dir), "providers": providers,
            "rates_date": stamp, "fallback_date": fallback_stamp,
            "fallback_models": sorted({model for _, _, model in daily} & fallback),
            "daily": [dict(day=day, provider=provider, model=model, **{k: values[k] for k in FIELDS},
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


def summarize(report, *, allow_empty=False):
    stats = Counter()
    keys = set()
    if not isinstance(report, dict) or type(report.get("version")) is not int or report["version"] not in (1, 2):
        raise ValueError("Invalid usage version")
    v2 = report["version"] == 2
    fields = {"version", "handle", "rates_date", "fallback_date", "fallback_models", "daily"}
    if v2:
        fields.update(("machine", "providers"))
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
        counters = [*FIELDS, "opencode_log"] if v2 and "opencode_log" in row else FIELDS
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contributor", required=True, help="Owner of this local T3 Code account")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--data-dir", type=Path, default=find_data_dir())
    parser.add_argument("--output", type=Path)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--since", help="Only turns started at or after this UTC activation time")
    selection.add_argument("--include-project-history", action="store_true",
                           help="Explicitly include all recorded project turns, even before enrollment")
    args = parser.parse_args()
    handle = args.contributor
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
