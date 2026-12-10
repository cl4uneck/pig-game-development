#!/usr/bin/env python3
"""Show model usage limits from the T3 Code provider cache.

T3 Code periodically probes every enabled provider and writes the result to
~/.t3/caches/<instance>.json. The `usageLimits` block there holds the same
windows the T3 UI shows (Claude: five_hour, seven_day, seven_day_<model>):
used percentage and reset time. The agent itself does not see these numbers,
so this script is the way to check the limit from inside a session.

  python3 tools/t3_limits.py                       # table for every provider
  python3 tools/t3_limits.py --provider claudeAgent --threshold 20
  python3 tools/t3_limits.py --json

Exit code: 0 ok, 10 some window is at or below --threshold remaining,
20 no fresh data (cache missing, stale or provider reports no limits).
Without --threshold the exit code is 0 or 20.
Only limit fields are read; account fields (email, workspace) are never printed.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def human_delta(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d}d{h:02d}h"
    if h:
        return f"{h}h{m:02d}m"
    return f"{m}m"


def cache_dir(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser()
    home = os.environ.get("T3_HOME", "~/.t3")
    return Path(home).expanduser() / "caches"


def read_providers(directory: Path, only: list[str] | None, max_age: int, now: datetime) -> list[dict]:
    providers = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or "usageLimits" not in data:
            continue
        instance = data.get("instanceId") or path.stem
        if only and instance not in only:
            continue
        if not only and not data.get("enabled", True):
            continue
        limits = data.get("usageLimits") or {}
        checked = parse_iso(limits.get("checkedAt"))
        age = (now - checked).total_seconds() if checked else None
        entry = {
            "provider": instance,
            "name": data.get("displayName") or instance,
            "plan": (data.get("auth") or {}).get("label"),
            "checked_at": limits.get("checkedAt"),
            "age_s": int(age) if age is not None else None,
            "stale": age is None or age > max_age,
            "windows": [],
        }
        unavailable = limits.get("unavailable")
        if unavailable:
            entry["unavailable"] = unavailable.get("message") or unavailable.get("reason") or "unavailable"
        for w in limits.get("windows") or []:
            used = w.get("usedPercent")
            if not isinstance(used, (int, float)):
                continue
            resets = parse_iso(w.get("resetsAt"))
            reset_passed = resets is not None and resets <= now
            entry["windows"].append({
                "id": w.get("id"),
                "label": w.get("label") or w.get("id"),
                "kind": w.get("kind"),
                "used_pct": used,
                # A window whose reset time already passed has been refilled;
                # the cached percentage is outdated until the next probe.
                "remaining_pct": 100.0 if reset_passed else round(100.0 - used, 1),
                "resets_at": w.get("resetsAt"),
                "resets_in_s": int((resets - now).total_seconds()) if resets and not reset_passed else None,
                "reset_passed": reset_passed,
            })
        providers.append(entry)
    return providers


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", action="append", help="T3 instance id (claudeAgent, opencode, ...); repeatable. Default: all enabled")
    ap.add_argument("--threshold", type=float, help="exit 10 when any fresh window has remaining %% <= this")
    ap.add_argument("--max-age", type=int, default=900, help="seconds after which cached data counts as stale (default 900)")
    ap.add_argument("--cache-dir", help="override ~/.t3/caches (or $T3_HOME/caches)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args()

    now = datetime.now(timezone.utc)
    directory = cache_dir(a.cache_dir)
    providers = read_providers(directory, a.provider, a.max_age, now) if directory.is_dir() else []

    fresh = [(p, w) for p in providers if not p["stale"] for w in p["windows"]]
    lowest = min((w["remaining_pct"] for _, w in fresh), default=None)
    if not fresh:
        decision = "unknown"
    elif a.threshold is not None and lowest <= a.threshold:
        decision = "stop"
    else:
        decision = "continue"

    if a.json:
        print(json.dumps({
            "checked_at": now.isoformat(timespec="seconds"),
            "cache_dir": str(directory),
            "threshold_remaining_pct": a.threshold,
            "lowest_remaining_pct": lowest,
            "decision": decision,
            "providers": providers,
        }, ensure_ascii=False, indent=2))
    else:
        if not providers:
            print(f"no T3 provider caches with usageLimits in {directory}")
        for p in providers:
            age = "age ?" if p["age_s"] is None else f"age {human_delta(p['age_s'])}"
            flag = " STALE" if p["stale"] else ""
            plan = f" ({p['plan']})" if p["plan"] else ""
            print(f"{p['name']} [{p['provider']}]{plan}: {age}{flag}")
            if p.get("unavailable") and not p["windows"]:
                print(f"  limits unavailable: {p['unavailable']}")
            for w in p["windows"]:
                if w["reset_passed"]:
                    tail = "reset already passed, refreshed on next probe"
                else:
                    tail = f"resets in {human_delta(w['resets_in_s'])}" if w["resets_in_s"] is not None else "reset time unknown"
                print(f"  {w['label']:<18} used {w['used_pct']:>5.1f}%  left {w['remaining_pct']:>5.1f}%  {tail}")
        if a.threshold is not None or decision == "unknown":
            print(f"decision: {decision}" + (f" (lowest left {lowest}%, threshold {a.threshold}%)" if lowest is not None and a.threshold is not None else ""))

    if decision == "unknown":
        return 20
    return 10 if decision == "stop" else 0


if __name__ == "__main__":
    sys.exit(main())
