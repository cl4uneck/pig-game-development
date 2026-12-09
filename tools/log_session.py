#!/usr/bin/env python3
"""Create and append per-session JSON logs without merge conflicts.

Enforces:
- Ban on ultra-heavy flagship models (Astra, Fable, etc.) as subagents.
- Effort tracking alongside model name.
- Automatic home vs external origin classification against skills.md / subagents.md.
- Equivalent API cost estimation from tools/pricing.json.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

VALID_EFFORTS = {"low", "medium", "high", "default", "none", "n/a"}


def repo_root(override: str | None = None) -> Path:
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parent.parent


def load_pricing(root: Path) -> dict:
    pricing_file = root / "tools" / "pricing.json"
    if not pricing_file.exists():
        return {"banned_subagent_patterns": ["astra", "fable"], "models": {}}
    return json.loads(pricing_file.read_text(encoding="utf-8"))


def is_banned_subagent_model(model: str, pricing: dict, role: str = "") -> str | None:
    allowed_roles = set(pricing.get("ultra_allowed_roles", ["orchestrator", "pr-reviewer"]))
    if role in allowed_roles:
        return None
    lowered = model.lower()
    for pattern in pricing.get("banned_subagent_patterns", ["astra", "fable"]):
        if pattern.lower() in lowered:
            return pattern
    return None


def estimate_cost_usd(
    model: str,
    tokens_in: int | None,
    tokens_cached: int | None,
    tokens_out: int | None,
    pricing: dict,
) -> float | None:
    if tokens_in is None and tokens_cached is None and tokens_out is None:
        return None
    lowered = model.lower()
    matched = None
    for canonical, spec in pricing.get("models", {}).items():
        if canonical.lower() in lowered:
            matched = spec
            break
        for alias in spec.get("aliases", []):
            if alias.lower() in lowered:
                matched = spec
                break
        if matched:
            break
    if not matched:
        return None
    uncached_in = max(0, (tokens_in or 0) - (tokens_cached or 0))
    cached = max(0, tokens_cached or 0)
    out = max(0, tokens_out or 0)
    cost = (
        (uncached_in / 1_000_000.0) * float(matched["input"])
        + (cached / 1_000_000.0) * float(matched["cached_input"])
        + (out / 1_000_000.0) * float(matched["output"])
    )
    return round(cost, 6)


def parse_home_catalog(root: Path) -> dict[str, set[str]]:
    catalog: dict[str, set[str]] = {"skill": set(), "subagent": set(), "tool": set()}
    skills_md = root / "skills.md"
    if skills_md.exists():
        section = None
        for line in skills_md.read_text(encoding="utf-8").splitlines():
            if line.startswith("## 1."):
                section = "skill"
            elif line.startswith("## 2."):
                section = "tool"
            elif line.startswith("| `") and section in ("skill", "tool"):
                m = re.match(r"^\|\s*`([^`]+)`", line)
                if m:
                    name = m.group(1)
                    catalog[section].add(name)
                    if "/" in name:
                        catalog[section].add(Path(name).name)
    subagents_md = root / "subagents.md"
    if subagents_md.exists():
        for line in subagents_md.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\|\s*\*\*`([^`]+)`\*\*", line)
            if m:
                catalog["subagent"].add(m.group(1))
    return catalog


def classify_items(names: list[str], category: str, catalog: dict[str, set[str]]) -> list[dict]:
    items = []
    known = catalog.get(category, set())
    for raw in names:
        name = raw.strip()
        if not name or name.lower() == "none":
            continue
        origin = "home" if (name in known or Path(name).name in known) else "external"
        items.append({"name": name, "origin": origin})
    return items


def validate_and_enrich_session(data: dict, root: Path) -> dict:
    pricing = load_pricing(root)
    catalog = parse_home_catalog(root)

    lead_effort = str(data.get("lead_effort", "n/a")).lower()
    if lead_effort not in VALID_EFFORTS:
        raise ValueError(f"Invalid lead_effort: {lead_effort!r}")
    data["lead_effort"] = lead_effort

    for task in data.get("tasks", []):
        for run in task.get("runs", []):
            role = str(run.get("role", "")).strip()
            model = str(run.get("model", "")).strip()
            effort = str(run.get("effort", "n/a")).lower()
            if effort not in VALID_EFFORTS:
                raise ValueError(f"Invalid run effort {effort!r} for role {role!r}")
            run["effort"] = effort
            banned = is_banned_subagent_model(model, pricing, role=role)
            if banned:
                raise ValueError(
                    f"Forbidden ultra-model {model!r} (matched {banned!r}) cannot be launched as subagent {role!r}"
                )
            tok = run.get("tokens") or {}
            if run.get("estimated_api_cost_usd") is None:
                cost = estimate_cost_usd(
                    model,
                    tok.get("input"),
                    tok.get("cached_input"),
                    tok.get("output"),
                    pricing,
                )
                run["estimated_api_cost_usd"] = cost

        for key, cat in (("skills_used", "skill"), ("subagents_used", "subagent"), ("tools_used", "tool")):
            normalized = []
            for item in task.get(key, []):
                if isinstance(item, str):
                    normalized.extend(classify_items([item], cat, catalog))
                elif isinstance(item, dict) and item.get("name"):
                    name = str(item["name"]).strip()
                    origin = item.get("origin")
                    if origin not in ("home", "external"):
                        origin = "home" if (name in catalog[cat] or Path(name).name in catalog[cat]) else "external"
                    normalized.append({"name": name, "origin": origin})
            task[key] = normalized
    return data


def session_file_path(root: Path, session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", session_id).strip("-")
    return root / "logs" / "sessions" / f"{safe}.json"


def split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create or update per-session telemetry logs.")
    parser.add_argument("--root", help="Repository root override.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Create a new unique session log file.")
    p_init.add_argument("--contributor", required=True)
    p_init.add_argument("--milestone", required=True)
    p_init.add_argument("--branch", required=True)
    p_init.add_argument("--base-sha", default="unknown")
    p_init.add_argument("--lead-model", required=True)
    p_init.add_argument("--lead-effort", default="high")
    p_init.add_argument("--worktree", action="store_true", default=True)
    p_init.add_argument("--session-id", default=None)

    p_task = sub.add_parser("add-task", help="Append a task and run record to an existing session file.")
    p_task.add_argument("--session", required=True, help="Path to session JSON file.")
    p_task.add_argument("--task-id", required=True)
    p_task.add_argument("--title", required=True)
    p_task.add_argument("--summary", default="")
    p_task.add_argument("--status", default="completed")
    p_task.add_argument("--role", required=True)
    p_task.add_argument("--model", required=True)
    p_task.add_argument("--effort", required=True)
    p_task.add_argument("--active-sec", type=int, required=True)
    p_task.add_argument("--tokens-in", type=int, default=None)
    p_task.add_argument("--tokens-cached", type=int, default=None)
    p_task.add_argument("--tokens-out", type=int, default=None)
    p_task.add_argument("--accuracy", choices=["exact", "estimated", "n/a"], default="n/a")
    p_task.add_argument("--skills", default="")
    p_task.add_argument("--subagents", default="")
    p_task.add_argument("--tools", default="")
    p_task.add_argument("--parallel-tests", action="store_true")
    p_task.add_argument("--suites-total", type=int, default=0)
    p_task.add_argument("--suites-passed", type=int, default=0)

    p_from = sub.add_parser("from-json", help="Validate and write a complete session log JSON.")
    p_from.add_argument("--input", required=True)

    args = parser.parse_args(argv)
    root = repo_root(args.root)

    try:
        if args.cmd == "init":
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            sid = args.session_id or f"{today}_{args.contributor}_{args.milestone}_{uuid.uuid4().hex[:6]}"
            path = session_file_path(root, sid)
            if path.exists():
                raise ValueError(f"Session file already exists: {path}")
            payload = {
                "schema_version": 1,
                "session_id": sid,
                "date": today,
                "contributor": args.contributor,
                "milestone": args.milestone,
                "branch": args.branch,
                "worktree": bool(args.worktree),
                "base_sha": args.base_sha,
                "lead_model": args.lead_model,
                "lead_effort": args.lead_effort,
                "tasks": [],
            }
            payload = validate_and_enrich_session(payload, root)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(json.dumps({"status": "created", "session_id": sid, "path": str(path)}, ensure_ascii=False))
            return 0

        if args.cmd == "add-task":
            path = Path(args.session).resolve()
            data = json.loads(path.read_text(encoding="utf-8"))
            subagent_list = split_csv(args.subagents)
            if args.role != "orchestrator" and args.role not in subagent_list:
                subagent_list.append(args.role)
            task = {
                "task_id": args.task_id,
                "title": args.title,
                "summary": args.summary,
                "status": args.status,
                "runs": [
                    {
                        "role": args.role,
                        "model": args.model,
                        "effort": args.effort,
                        "active_time_sec": max(0, args.active_sec),
                        "tokens": {
                            "input": args.tokens_in,
                            "cached_input": args.tokens_cached,
                            "output": args.tokens_out,
                            "accuracy": args.accuracy,
                        },
                        "estimated_api_cost_usd": None,
                    }
                ],
                "skills_used": split_csv(args.skills),
                "subagents_used": subagent_list,
                "tools_used": split_csv(args.tools),
                "parallel_tests": {
                    "used": bool(args.parallel_tests),
                    "suites_total": args.suites_total,
                    "suites_passed": args.suites_passed,
                    "fail_fast_disabled": bool(args.parallel_tests),
                },
            }
            data.setdefault("tasks", []).append(task)
            data = validate_and_enrich_session(data, root)
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            last_run = data["tasks"][-1]["runs"][-1]
            print(
                json.dumps(
                    {
                        "status": "updated",
                        "task_id": args.task_id,
                        "estimated_api_cost_usd": last_run["estimated_api_cost_usd"],
                        "path": str(path),
                    },
                    ensure_ascii=False,
                )
            )
            return 0

        if args.cmd == "from-json":
            raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
            data = validate_and_enrich_session(raw, root)
            sid = data.get("session_id") or f"{data.get('date', 'session')}_{uuid.uuid4().hex[:6]}"
            path = session_file_path(root, sid)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(json.dumps({"status": "written", "session_id": sid, "path": str(path)}, ensure_ascii=False))
            return 0
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    return 1


if __name__ == "__main__":
    sys.exit(main())
