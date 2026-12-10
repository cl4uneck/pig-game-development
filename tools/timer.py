#!/usr/bin/env python3
"""Track pure active agent execution time (excluding human idle gaps)."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(ts: str) -> datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def default_state_path() -> Path:
    return Path(__file__).resolve().parent.parent / "logs" / ".timer_state.json"


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"tasks": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    valid = sorted((s, e) for s, e in intervals if e > s)
    if not valid:
        return []
    merged = [valid[0]]
    for start, end in valid[1:]:
        prev_s, prev_e = merged[-1]
        if start <= prev_e:
            merged[-1] = (prev_s, max(prev_e, end))
        else:
            merged.append((start, end))
    return merged


def compute_runs_seconds(runs: list[dict], merge_overlaps: bool = False) -> dict:
    intervals: list[tuple[float, float]] = []
    raw_sum = 0.0
    for run in runs:
        s_raw = run.get("startedAt") or run.get("started_at")
        e_raw = run.get("completedAt") or run.get("completed_at")
        if not s_raw or not e_raw:
            continue
        start = parse_iso(s_raw).timestamp()
        end = parse_iso(e_raw).timestamp()
        if end > start:
            intervals.append((start, end))
            raw_sum += end - start

    merged = merge_intervals(intervals)
    wall_active = sum(e - s for s, e in merged)
    return {
        "runs_counted": len(intervals),
        "agent_seconds_total": round(raw_sum),
        "wall_active_seconds": round(wall_active),
        "selected_seconds": round(wall_active if merge_overlaps else raw_sum),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Track active agent time without human idle gaps.")
    parser.add_argument("--state", help="Path to local timer state JSON (gitignored).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser("start", help="Start an active interval for a task/label.")
    p_start.add_argument("--task", required=True)
    p_start.add_argument("--label", default="orchestrator")

    p_stop = sub.add_parser("stop", help="Stop an active interval and accumulate seconds.")
    p_stop.add_argument("--task", required=True)
    p_stop.add_argument("--label", default="orchestrator")

    p_status = sub.add_parser("status", help="Show accumulated active seconds for a task.")
    p_status.add_argument("--task", required=True)

    p_reset = sub.add_parser("reset", help="Clear timer state for a task.")
    p_reset.add_argument("--task", required=True)

    p_runs = sub.add_parser("from-runs", help="Compute active seconds from JSON array of {startedAt, completedAt}.")
    p_runs.add_argument("--input", required=True, help="JSON file with list of runs or {recentRuns: [...]}.")
    p_runs.add_argument("--merge-overlaps", action="store_true", help="Report wall-clock active time instead of sum.")

    args = parser.parse_args(argv)
    state_path = Path(args.state).resolve() if args.state else default_state_path()

    if args.cmd == "from-runs":
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        runs = raw if isinstance(raw, list) else raw.get("recentRuns", raw.get("runs", []))
        print(json.dumps(compute_runs_seconds(runs, args.merge_overlaps), indent=2))
        return 0

    state = load_state(state_path)
    tasks = state.setdefault("tasks", {})

    if args.cmd == "start":
        entry = tasks.setdefault(args.task, {"accumulated_sec": 0.0, "active": {}, "intervals": []})
        if args.label in entry["active"]:
            print(json.dumps({"status": "already_running", "task": args.task, "label": args.label}))
            return 0
        now_iso = utc_now().isoformat()
        entry["active"][args.label] = now_iso
        save_state(state_path, state)
        print(json.dumps({"status": "started", "task": args.task, "label": args.label, "at": now_iso}))
        return 0

    if args.cmd == "stop":
        entry = tasks.get(args.task)
        if not entry or args.label not in entry.get("active", {}):
            print(json.dumps({"status": "not_running", "task": args.task, "label": args.label}), file=sys.stderr)
            return 2
        start_iso = entry["active"].pop(args.label)
        end_dt = utc_now()
        delta = max(0.0, (end_dt - parse_iso(start_iso)).total_seconds())
        entry["accumulated_sec"] = round(float(entry.get("accumulated_sec", 0.0)) + delta, 3)
        entry.setdefault("intervals", []).append(
            {"label": args.label, "started_at": start_iso, "completed_at": end_dt.isoformat(), "sec": round(delta, 3)}
        )
        save_state(state_path, state)
        print(
            json.dumps(
                {
                    "status": "stopped",
                    "task": args.task,
                    "label": args.label,
                    "interval_sec": round(delta),
                    "total_active_sec": round(entry["accumulated_sec"]),
                }
            )
        )
        return 0

    if args.cmd == "status":
        entry = tasks.get(args.task, {"accumulated_sec": 0.0, "active": {}, "intervals": []})
        live_extra = 0.0
        now = utc_now()
        for start_iso in entry.get("active", {}).values():
            live_extra += max(0.0, (now - parse_iso(start_iso)).total_seconds())
        print(
            json.dumps(
                {
                    "task": args.task,
                    "accumulated_sec": round(float(entry.get("accumulated_sec", 0.0))),
                    "live_total_sec": round(float(entry.get("accumulated_sec", 0.0)) + live_extra),
                    "active_labels": sorted(entry.get("active", {}).keys()),
                    "intervals_count": len(entry.get("intervals", [])),
                }
            )
        )
        return 0

    if args.cmd == "reset":
        existed = args.task in tasks
        tasks.pop(args.task, None)
        save_state(state_path, state)
        print(json.dumps({"status": "reset" if existed else "not_found", "task": args.task}))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
