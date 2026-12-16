#!/usr/bin/env python3
"""Project-only T3 Code usage. Export daily counters, never thread IDs or messages."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import json
import os
import re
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

# Only provider turns actually executed for this project. Forked history and the
# subagent index are references, never additional usage. tokenUsage is context size.
QUERY = """
SELECT x.provider_turn_id, x.started_at, x.status, p.driver,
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


def project_turns(data_dir, workspace):
    roots = {workspace.resolve(), *(workspace.resolve() / name for name in ("pig-game-base", "pig-game-development"))}
    uri = (data_dir / "statev2.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        seen = set()
        for project, path in db.execute("SELECT project_id,workspace_root FROM projection_projects"):
            if not path or Path(path) not in roots:
                continue
            for row in db.execute(QUERY, (project,)):
                key = (row["driver"], row["session"], row["turn"])
                if not all(key):
                    key = row["provider_turn_id"]
                if key not in seen:
                    seen.add(key)
                    yield row


def valid(values):
    return all(type(n) is int and n >= 0 for n in values) and values[1] <= values[0]


def utc_day(value):
    """T3 v2 stores ISO text. Also accept an explicitly sized Unix millisecond stamp."""
    if type(value) in (float, int) or isinstance(value, str) and value.isdecimal():
        stamp = float(value)
        if 1e12 <= stamp < 1e13:
            return datetime.fromtimestamp(stamp / 1000, timezone.utc).date()
        raise ValueError("Expected milliseconds")
    if not isinstance(value, str):
        raise ValueError("Missing T3 turn timestamp")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("T3 turn timestamp lacks a zone")
    return stamp.astimezone(timezone.utc).date()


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


def collect(data_dir, workspace, handle, *, homes=None):
    rows = list(project_turns(data_dir, workspace))
    multiplicity = Counter((r["driver"], r["session"]) for r in rows)
    rates, stamp, fallback_stamp, fallback = prices(data_dir)
    if homes is None:
        homes = [Path.home() / ".codex", *Path.home().glob(".codex-t3-workspace*")]
        if os.getenv("CODEX_HOME"):
            homes.append(Path(os.environ["CODEX_HOME"]))
    files = dict(native_files(data_dir, homes))
    daily = defaultdict(Counter)
    for r in rows:
        usage = json.loads(r["usage"] or "{}")
        models = usage.get("models") or [r["model"]]
        model = model_name(models[0]) if len(models) == 1 else "mixed"
        day = utc_day(r["started_at"])
        sums = daily[day.isoformat(), model]
        sums["turns"] += 1
        values = [usage.get(k) for k in ("inputTokens", "cachedInputTokens", "outputTokens")]
        status = usage.get("usageStatus")
        if (usage.get("usageScope") != "main_agent" or status not in ("partial", "complete")
                or not valid(values)):
            values = None
        source = (r["driver"], r["session"])
        # Pi logs are per session, so only use them for an unambiguous single turn.
        if ((not values or status == "partial") and source in files
                and (r["turn"] if r["driver"] == "codex" else multiplicity[source] == 1)):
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
    return {"version": 1, "handle": handle, "rates_date": stamp, "fallback_date": fallback_stamp,
            "fallback_models": sorted({model for _, model in daily} & fallback),
            "daily": [dict(day=day, model=model, **{k: values[k] for k in FIELDS})
                      for (day, model), values in sorted(daily.items())]}


def summarize(report):
    stats = Counter()
    keys = set()
    if (set(report) != {"version", "handle", "rates_date", "fallback_date", "fallback_models", "daily"}
            or report["version"] != 1 or not HANDLE.fullmatch(report["handle"])
            or any(not MODEL.fullmatch(model) for model in report["fallback_models"])):
        raise ValueError("Invalid usage report")
    for row in report["daily"]:
        key = date.fromisoformat(row["day"]), row["model"]
        if (key in keys or set(row) != {*FIELDS, "day", "model"}
                or key[1] not in ("unknown", "mixed") and not MODEL.fullmatch(key[1])
                or any(type(row[k]) is not int or row[k] < 0 for k in FIELDS)
                or not row["priced"] <= row["complete"] + row["partial"] <= row["turns"]
                or row["cached"] > row["input"]):
            raise ValueError("Invalid usage bucket")
        keys.add(key)
        stats.update({k: row[k] for k in FIELDS})
    if not stats["complete"] + stats["partial"]:
        raise ValueError("No measured T3 Code turns for this workspace")
    return stats


def reports(root):
    result = {}
    for path in sorted((root / "logs/usage").glob("*.json")):
        doc = json.loads(path.read_bytes())
        if path.stem != doc.get("handle") or not (root / "logs/contributors" / path.name).is_file():
            raise ValueError("Unknown contributor in T3 Code usage")
        result[path.stem] = (summarize(doc), doc)
    return result


def cost(stats):
    if not stats["priced"]:
        return "н/д"
    partial = "+" if stats["priced"] < stats["turns"] or stats["partial"] else ""
    return f"~${stats['micro_usd'] / 1_000_000:,.2f}{partial} ({stats['priced']}/{stats['turns']})"


def api_summary(root):
    totals = sum((stats for stats, _ in reports(root).values()), Counter())
    return f"T3 Code · {cost(totals)}" if totals else ""


def render_usage(root, manual_rows, manual_totals_for):
    data = reports(root)
    if not data:
        return []

    def amount(n):
        return f"{n:,}".replace(",", " ")

    def t3_row(label, s):
        known = s["complete"] + s["partial"]
        hit = f" ({s['cached']/s['input']:.0%})" if s["input"] else ""
        return (label, amount(s["input"]), amount(s["cached"]) + hit, amount(s["output"]),
                amount(s["input"] + s["output"]), cost(s),
                f"{known}/{s['turns']} · {s['partial']} част.")

    lines = ["### Расход токенов", "",
             "С 16.12.2026 для участника со снимком T3 Code берём счётчики провайдера, "
             "для остальных — журналы сессий. У каждого участника один источник.", ""]
    totals = Counter()
    models = defaultdict(Counter)
    rows = []
    for handle, (stats, doc) in data.items():
        days = [r["day"] for r in doc["daily"] if r["complete"] + r["partial"]]
        for r in doc["daily"]:
            models[r["model"]].update({k: r[k] for k in FIELDS})
        totals.update(stats)
        rows.append((f"`{handle}`", "T3 Code", *t3_row("", stats)[1:]))
        rates_date = date.fromisoformat(doc["rates_date"]) if doc["rates_date"] else "н/д"
        fallback = date.fromisoformat(doc["fallback_date"])
        note = f"**{handle}** · T3 Code за {min(days)} — {max(days)} UTC · тарифы T3 от {rates_date}."
        if doc["fallback_models"]:
            note += f" Для {', '.join(doc['fallback_models'])} взяты ставки проекта от {fallback}."
        lines.extend([note, ""])
    manual = [r for r in manual_rows[:-1] if r[0].strip("`") not in data]
    rows.extend((r[0], "Журналы", *r[1:]) for r in manual)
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
                  "На бесплатном маршруте (например, Muse Ember :free) списание равно $0, "
                  "даже когда по ставкам проекта показана ненулевая оценка. Знак + означает неполные данные.", "",
                  "<details><summary>По моделям T3 Code</summary>", "",
                  "| Модель | Input | Cached | Output | Всего | API-оценка | Ходы |",
                  "|---|---:|---:|---:|---:|---:|---|"])
    for model, stats in sorted(models.items(), key=lambda item: -item[1]["input"]):
        row = t3_row(model, stats)
        if not stats["complete"] + stats["partial"]:
            row = (model, *(["н/д"] * 5), row[-1])
        lines.append("| " + " | ".join(row) + " |")
    lines.extend(["", f"По нативным журналам восстановлено ходов Codex — {totals['codex_log']}, "
                  f"Pi — {totals['pi_log']}. Без счётчиков — {totals['turns'] - totals['complete'] - totals['partial']}.",
                  "", "</details>", ""])
    return lines


def find_workspace():
    common = subprocess.check_output(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                     cwd=ROOT, encoding="utf-8").strip()
    return Path(common).parent.parent


def find_data_dir():
    for var in ("PIG_T3_DATA_DIR", "T3_USERDATA", "T3CODE_HOME", "T3_HOME"):
        if os.getenv(var):
            root = Path(os.environ[var])
            return root / "userdata" if (root / "userdata/statev2.sqlite").is_file() else root
    return Path.home() / ".t3"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contributor", required=True, help="Owner of this local T3 Code account")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--data-dir", type=Path, default=find_data_dir())
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    handle = args.contributor
    if not HANDLE.fullmatch(handle) or not (ROOT / f"logs/contributors/{handle}.json").is_file():
        parser.error("Unknown contributor")
    target = args.output or ROOT / f"logs/usage/{handle}.json"
    try:
        doc = collect(args.data_dir, args.workspace or find_workspace(), handle)
        stats = summarize(doc)
        if target.exists():
            previous = json.loads(target.read_bytes())
            before = summarize(previous)
            if (previous["handle"] != handle or before["turns"] > stats["turns"]
                    or before["input"] + before["output"] > stats["input"] + stats["output"]):
                raise ValueError("Refusing to replace a broader or different T3 Code report")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as tmp:
            tmp.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp.name, target)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.CalledProcessError):
        print("T3 Code usage unavailable or inconsistent. Previous snapshot kept.", file=sys.stderr)
        return 2
    print(f"{handle}: {stats['input'] + stats['output']} tokens, {cost(stats)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
