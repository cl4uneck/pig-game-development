#!/usr/bin/env python3
"""Gate 2.13: Defect-escape rate ("ошибки мимо проверок") from GitHub issue labels.

Computes the share of defects discovered by a human or bot after a green gate
within a target milestone (default: M2), compares it against the active ADR-001
review threshold (default: 0.25, ADR-001-engine.md:98), and emits a structured
JSON report.

Exit codes:
  0  pass (escaped_rate <= threshold)
  1  input / CLI / runtime error
  2  review_required (escaped_rate > threshold; triggers ADR-001 review)
  3  insufficient_data (denominator == 0)

Usage:
  python3 -B tools/checks/defect_escape_gate.py --issues-json issues.json --milestone M2
  python3 -B tools/checks/defect_escape_gate.py --milestone M2 --out docs/team/m2-defect-escape-gate.json
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import datetime as dt
import json
import subprocess
from pathlib import Path
from typing import Any

# Support direct execution as `python3 tools/checks/defect_escape_gate.py`
# and import as `from tools.checks import defect_escape_gate`.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from checks.common import git_report_metadata  # type: ignore[no-redef]
else:
    from .common import git_report_metadata

DEFAULT_REPO = "cl4uneck/pig-game-development"
DEFAULT_MILESTONE = "M2"
DEFAULT_THRESHOLD = 0.25
THRESHOLD_SOURCE = "pig-game-base/decisions/adr/ADR-001-engine.md:98"
THRESHOLD_NOTE = (
    "Active ADR-001-engine.md defines >25% (0.25) for 'Ложные «готово»' as the only "
    "percentage review threshold in §«Когда пересматриваем». No separate numeric threshold "
    "for 'ошибки мимо проверок' exists in active ADR-001; archived draft "
    "research/archive/adr-001-artifact.html:227 listed >20% (0.20) for Godot."
)

CANONICAL_ESCAPED_LABEL = "found-after-green"
DEFAULT_HUMAN_ESCAPED_LABELS = ("bug", "type:bug", "type:playtest-feedback")
DEFAULT_BOT_ESCAPED_LABELS = ("fix-main",)
DEFAULT_ESCAPED_LABELS = (
    CANONICAL_ESCAPED_LABEL,
    *DEFAULT_HUMAN_ESCAPED_LABELS,
    *DEFAULT_BOT_ESCAPED_LABELS,
)

EXIT_PASS = 0
EXIT_ERROR = 1
EXIT_REVIEW_REQUIRED = 2
EXIT_INSUFFICIENT_DATA = 3


def _label_names(issue: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for item in issue.get("labels") or []:
        if isinstance(item, str):
            names.add(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            names.add(item["name"])
    return names


def _classify_escape(issue: dict[str, Any], labels: set[str], escaped_labels: set[str]) -> str | None:
    matched = labels & escaped_labels
    if not matched:
        return None
    title = str(issue.get("title") or "")
    if CANONICAL_ESCAPED_LABEL in matched:
        return "found_after_green"
    if matched & set(DEFAULT_HUMAN_ESCAPED_LABELS):
        return "human_or_audit_bug"
    if "fix-main" in matched:
        if title.startswith(("main-red:", "main-audit:")):
            return "bot_main_red_or_audit"
        return "manual_fix_main"
    return "custom_escaped_label"


def _sanitize_source_path(path: str | None) -> str | None:
    if not path:
        return None
    p = Path(path)
    repo_root = Path(__file__).resolve().parent.parent.parent
    try:
        return p.resolve().relative_to(repo_root.resolve()).as_posix()
    except (OSError, ValueError):
        return p.name


def _parse_iso(ts: str | None) -> str | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return ts
    except ValueError:
        return None


def _in_window(ts: str | None, start: str | None, end: str | None) -> bool:
    if not ts or not start or not end:
        return False
    return start <= ts <= end


def _run_gh_json(args: list[str]) -> Any:
    proc = subprocess.run(
        ["gh", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def _load_issues_payload(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict) and isinstance(raw.get("issues"), list):
        items = raw["issues"]
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError("Issues JSON must be a list of issue objects or {'issues': [...]}")
    for idx, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("number"), int):
            raise ValueError(f"Invalid issue object at index {idx}: integer 'number' required")
    return items


def _load_label_names_payload(raw: Any) -> set[str]:
    if isinstance(raw, list):
        out: set[str] = set()
        for item in raw:
            if isinstance(item, str):
                out.add(item)
            elif isinstance(item, dict) and isinstance(item.get("name"), str):
                out.add(item["name"])
        return out
    raise ValueError("Labels JSON must be a list of label objects or strings")


def _safe_rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 6)


def _select_denominator(
    milestone_issues: list[dict[str, Any]],
    mode: str,
) -> list[dict[str, Any]]:
    if mode == "closed_tasks":
        return [
            i for i in milestone_issues
            if str(i.get("state") or "").upper() == "CLOSED" and "type:task" in _label_names(i)
        ]
    if mode == "closed":
        return [i for i in milestone_issues if str(i.get("state") or "").upper() == "CLOSED"]
    if mode == "all":
        return list(milestone_issues)
    raise ValueError(f"Unsupported denominator mode: {mode}")


def evaluate_defect_escape(
    issues: list[dict[str, Any]],
    *,
    milestone: str = DEFAULT_MILESTONE,
    threshold: float = DEFAULT_THRESHOLD,
    denominator_mode: str = "closed_tasks",
    escaped_labels: tuple[str, ...] = DEFAULT_ESCAPED_LABELS,
    repo_label_catalog: set[str] | None = None,
    repo_name: str = DEFAULT_REPO,
    source_kind: str = "issues-json",
    source_ref: str | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    if not (0.0 <= threshold <= 1.0):
        raise ValueError(f"threshold must be between 0.0 and 1.0, got {threshold}")
    if not milestone or not milestone.strip():
        raise ValueError("milestone must be non-empty")

    escaped_set = set(escaped_labels)
    if not escaped_set:
        raise ValueError("escaped_labels must be non-empty")

    milestone_issues = [i for i in issues if milestone in _label_names(i)]
    denominator_issues = _select_denominator(milestone_issues, denominator_mode)

    escaped_by_class: dict[str, list[int]] = {
        "found_after_green": [],
        "human_or_audit_bug": [],
        "bot_main_red_or_audit": [],
        "manual_fix_main": [],
        "custom_escaped_label": [],
    }
    label_counts_milestone: dict[str, int] = {}
    escaped_label_counts_milestone: dict[str, int] = {}
    escaped_issue_numbers: list[int] = []
    partial_delivery_numbers: list[int] = []

    for issue in sorted(milestone_issues, key=lambda x: x["number"]):
        labels = _label_names(issue)
        for name in labels:
            label_counts_milestone[name] = label_counts_milestone.get(name, 0) + 1
            if name in escaped_set:
                escaped_label_counts_milestone[name] = escaped_label_counts_milestone.get(name, 0) + 1
        if "partial-delivery" in labels:
            partial_delivery_numbers.append(issue["number"])
        category = _classify_escape(issue, labels, escaped_set)
        if category is not None:
            escaped_issue_numbers.append(issue["number"])
            escaped_by_class[category].append(issue["number"])

    numerator = len(escaped_issue_numbers)
    denominator = len(denominator_issues)
    escaped_rate = _safe_rate(numerator, denominator)

    if denominator == 0:
        status = "insufficient_data"
        review_triggered = False
        exit_code = EXIT_INSUFFICIENT_DATA
    elif escaped_rate is not None and (numerator / denominator) > threshold:
        status = "review_required"
        review_triggered = True
        exit_code = EXIT_REVIEW_REQUIRED
    else:
        status = "pass"
        review_triggered = False
        exit_code = EXIT_PASS

    # Milestone time window for unlabeled sensitivity diagnostics.
    created_dates = [d for i in milestone_issues if (d := _parse_iso(i.get("createdAt")))]
    closed_dates = [d for i in milestone_issues if (d := _parse_iso(i.get("closedAt")))]
    window_start = min(created_dates) if created_dates else None
    all_end_dates = closed_dates or created_dates
    window_end = max(all_end_dates) if all_end_dates else None

    unlabeled_fix_main_main_red: list[int] = []
    unlabeled_fix_main_main_audit: list[int] = []
    unlabeled_fix_main_manual: list[int] = []
    unlabeled_bug_all: list[int] = []
    unlabeled_bug_in_window: list[int] = []

    for issue in sorted(issues, key=lambda x: x["number"]):
        labels = _label_names(issue)
        if milestone in labels:
            continue
        created = _parse_iso(issue.get("createdAt"))
        title = str(issue.get("title") or "")
        if "fix-main" in labels and _in_window(created, window_start, window_end):
            if title.startswith("main-red:"):
                unlabeled_fix_main_main_red.append(issue["number"])
            elif title.startswith("main-audit:"):
                unlabeled_fix_main_main_audit.append(issue["number"])
            else:
                unlabeled_fix_main_manual.append(issue["number"])
        if labels & set(DEFAULT_HUMAN_ESCAPED_LABELS):
            unlabeled_bug_all.append(issue["number"])
            if _in_window(created, window_start, window_end):
                unlabeled_bug_in_window.append(issue["number"])

    # Label catalog coverage check (prevents silent false-green when labels are missing).
    present_escaped_labels: list[str] | None = None
    missing_escaped_labels: list[str] | None = None
    label_coverage_warning = False
    if repo_label_catalog is not None:
        present_escaped_labels = sorted(escaped_set & repo_label_catalog)
        missing_escaped_labels = sorted(escaped_set - repo_label_catalog)
        label_coverage_warning = (
            CANONICAL_ESCAPED_LABEL in missing_escaped_labels
            or bool(missing_escaped_labels)
        )

    # Alternative cohort sizes for transparent reporting.
    closed_milestone = [i for i in milestone_issues if str(i.get("state") or "").upper() == "CLOSED"]
    closed_tasks = [i for i in closed_milestone if "type:task" in _label_names(i)]
    dev_closed_tasks = [i for i in closed_tasks if "repo:development" in _label_names(i)]

    all_fix_main_in_window = (
        len(unlabeled_fix_main_main_red)
        + len(unlabeled_fix_main_main_audit)
        + len(unlabeled_fix_main_manual)
    )

    meta = (
        git_report_metadata(repo_root)
        if repo_root is not None and (repo_root / ".git").exists()
        else {"repo": {"head": None, "tree": None}, "dirty": None, "branch": None, "merge_base": None}
    )

    return {
        "schema": "defect-escape-gate.v1",
        "gate": "2.13",
        "repo_name": repo_name,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": {
            "kind": source_kind,
            "ref": _sanitize_source_path(source_ref) if source_kind == "issues-json" else source_ref,
            "issues_scanned": len(issues),
        },
        "git": meta,
        "milestone": milestone,
        "denominator_mode": denominator_mode,
        "threshold": threshold,
        "threshold_percent": round(threshold * 100.0, 2),
        "threshold_source": THRESHOLD_SOURCE,
        "threshold_note": THRESHOLD_NOTE,
        "escaped_labels_checked": sorted(escaped_set),
        "numerator": numerator,
        "denominator": denominator,
        "escaped_rate": escaped_rate,
        "escaped_rate_percent": round(escaped_rate * 100.0, 2) if escaped_rate is not None else None,
        "status": status,
        "review_triggered": review_triggered,
        "exit_code": exit_code,
        "escaped_issues": escaped_issue_numbers,
        "escaped_by_class": {k: v for k, v in escaped_by_class.items() if v},
        "denominator_issues": sorted(i["number"] for i in denominator_issues),
        "milestone_cohorts": {
            "all_milestone": len(milestone_issues),
            "closed_milestone": len(closed_milestone),
            "closed_tasks": len(closed_tasks),
            "closed_development_tasks": len(dev_closed_tasks),
        },
        "label_counts": {
            "milestone_total": dict(sorted(label_counts_milestone.items())),
            "milestone_escaped": dict(sorted(escaped_label_counts_milestone.items())),
            "catalog_present_escaped": present_escaped_labels,
            "catalog_missing_escaped": missing_escaped_labels,
            "label_coverage_warning": label_coverage_warning,
        },
        "sensitivity": {
            "note": (
                "Diagnostic sensitivity checks only (NOT the primary label-based gate value). "
                "Shows unlabeled fix-main / bug issues outside the milestone label to guard "
                "against false-green caused by sparse labeling."
            ),
            "milestone_window_utc": {"start": window_start, "end": window_end},
            "milestone_partial_delivery_count": len(partial_delivery_numbers),
            "milestone_partial_delivery_issues": partial_delivery_numbers,
            "unlabeled_fix_main_in_window": {
                "total": all_fix_main_in_window,
                "main_red_count": len(unlabeled_fix_main_main_red),
                "main_audit_count": len(unlabeled_fix_main_main_audit),
                "manual_count": len(unlabeled_fix_main_manual),
                "manual_issues": unlabeled_fix_main_manual,
                "main_audit_issues": unlabeled_fix_main_main_audit,
                "main_red_issues": unlabeled_fix_main_main_red,
            },
            "unlabeled_bug_issues": {
                "in_window_count": len(unlabeled_bug_in_window),
                "in_window_issues": unlabeled_bug_in_window,
                "all_repo_count": len(unlabeled_bug_all),
                "all_repo_issues": unlabeled_bug_all,
            },
            "rates_if_included": {
                "manual_fix_main_in_window": _safe_rate(
                    numerator + len(unlabeled_fix_main_manual), denominator
                ),
                "all_fix_main_in_window": _safe_rate(
                    numerator + all_fix_main_in_window, denominator
                ),
                "all_repo_bug_issues": _safe_rate(
                    numerator + len(unlabeled_bug_all), denominator
                ),
            },
        },
    }


def _parse_escaped_labels(raw: str) -> tuple[str, ...]:
    items = tuple(part.strip() for part in raw.split(",") if part.strip())
    if not items:
        raise ValueError("--escaped-labels must contain at least one label")
    return items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Gate 2.13: evaluate milestone defect-escape rate against ADR-001 threshold."
    )
    parser.add_argument("--repo", default=DEFAULT_REPO, help="GitHub owner/repo for live mode.")
    parser.add_argument("--issues-json", help="Path to offline JSON list of GitHub issues.")
    parser.add_argument("--labels-json", help="Optional path to offline JSON list of repo labels.")
    parser.add_argument("--milestone", default=DEFAULT_MILESTONE, help="Milestone label (default: M2).")
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help="Maximum allowed escaped-defect rate in [0, 1] (default: 0.25, ADR-001-engine.md:98).",
    )
    parser.add_argument(
        "--denominator-mode",
        choices=("closed_tasks", "closed", "all"),
        default="closed_tasks",
        help="How to compute the milestone denominator (default: closed_tasks).",
    )
    parser.add_argument(
        "--escaped-labels",
        default=",".join(DEFAULT_ESCAPED_LABELS),
        help="Comma-separated labels counting as defects found after a green gate.",
    )
    parser.add_argument("--limit", type=int, default=2000, help="Issue fetch limit in live mode.")
    parser.add_argument("--out", help="Write JSON report to this file path.")
    parser.add_argument("--json", action="store_true", help="Print JSON report to stdout.")
    args = parser.parse_args(argv)

    try:
        escaped_labels = _parse_escaped_labels(args.escaped_labels)
        repo_root = Path(__file__).resolve().parent.parent.parent
        repo_label_catalog: set[str] | None = None

        if args.issues_json:
            raw_issues = json.loads(Path(args.issues_json).read_text(encoding="utf-8"))
            issues = _load_issues_payload(raw_issues)
            source_kind = "issues-json"
            source_ref: str | None = args.issues_json
        else:
            raw_issues = _run_gh_json([
                "issue", "list",
                "--repo", args.repo,
                "--state", "all",
                "--limit", str(args.limit),
                "--json", "number,title,state,labels,createdAt,closedAt",
            ])
            issues = _load_issues_payload(raw_issues)
            source_kind = "gh-live"
            source_ref = f"gh issue list --repo {args.repo} --state all --limit {args.limit}"

        if args.labels_json:
            raw_labels = json.loads(Path(args.labels_json).read_text(encoding="utf-8"))
            repo_label_catalog = _load_label_names_payload(raw_labels)
        elif not args.issues_json:
            raw_labels = _run_gh_json([
                "label", "list",
                "--repo", args.repo,
                "--limit", "200",
                "--json", "name",
            ])
            repo_label_catalog = _load_label_names_payload(raw_labels)

        report = evaluate_defect_escape(
            issues,
            milestone=args.milestone,
            threshold=args.threshold,
            denominator_mode=args.denominator_mode,
            escaped_labels=escaped_labels,
            repo_label_catalog=repo_label_catalog,
            repo_name=args.repo,
            source_kind=source_kind,
            source_ref=source_ref,
            repo_root=repo_root,
        )
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"defect_escape_gate: {exc}", file=sys.stderr)
        return EXIT_ERROR

    rendered = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    if args.json or not args.out:
        sys.stdout.write(rendered)
    return int(report["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
