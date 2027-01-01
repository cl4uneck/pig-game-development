#!/usr/bin/env python3
"""Gate 2.13: measure escapes among classified milestone defects.

Exit 0: within explicit threshold. Exit 1: input/runtime error.
Exit 2: review required. Exit 3: incomplete evidence or unset threshold.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import datetime as dt
import json
import subprocess
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from checks.common import git_report_metadata
else:
    from .common import git_report_metadata

DEFAULT_REPO = "cl4uneck/pig-game-development"
ESCAPE_LABELS = {"escaped-defect", "found-after-green"}
DIAGNOSTIC_LABELS = {"type:playtest-feedback", "fix-main"}
EXIT_PASS = 0
EXIT_ERROR = 1
EXIT_REVIEW_REQUIRED = 2
EXIT_INSUFFICIENT_DATA = 3


def _label_names(items: Any) -> set[str]:
    if not isinstance(items, list):
        raise ValueError("Expected a list of labels")
    names = set()
    for item in items:
        name = item.get("name") if isinstance(item, dict) else item
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Invalid label name")
        names.add(name.casefold())
    return names


def _run_gh_json(args: list[str]) -> Any:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True,
                          encoding="utf-8", timeout=120)
    if proc.returncode:
        raise RuntimeError(f"gh {args[0]} failed ({proc.returncode}): {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def _classify(labels: set[str], body: str) -> str | None:
    if labels & {"invalid", "duplicate"}:
        return None
    # Match checked answers in .github/ISSUE_TEMPLATE/issue-bug.md only.
    answers = {line.strip().casefold() for line in body.splitlines()}
    before = "- [x] нет: баг нашли до слияния." in answers
    after = any(line.startswith("- [x] да: гейт был зелёный") for line in answers)
    if labels & ESCAPE_LABELS:
        return "unclassified" if before else "escaped"
    if "bug" in labels:
        return "caught" if before and not after else "unclassified"
    if labels & DIAGNOSTIC_LABELS:
        return "diagnostic"
    return None


def evaluate_defect_escape(
    issues: list[dict[str, Any]],
    *,
    milestone: str = "M2",
    threshold: float | None = None,
    repo_label_catalog: set[str] | None = None,
    truncated: bool = False,
    repo_name: str = DEFAULT_REPO,
    source_kind: str = "issues-json",
    source_ref: str | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    if threshold is not None and not 0 <= threshold <= 1:
        raise ValueError("threshold must be between 0 and 1")
    if not milestone.strip() or not isinstance(issues, list):
        raise ValueError("Expected a milestone and an issue list")

    groups = {"escaped": [], "caught": [], "unclassified": [], "diagnostic": []}
    seen = set()
    cohort = closed_tasks = 0
    for issue in issues:
        number = issue.get("number") if isinstance(issue, dict) else None
        if type(number) is not int or number <= 0 or number in seen or "pull_request" in issue:
            raise ValueError("Expected a unique positive issue number and no pull requests")
        seen.add(number)
        labels = _label_names(issue.get("labels"))
        if milestone.casefold() not in labels:
            continue
        cohort += 1
        if "type:task" in labels and str(issue.get("state")).upper() == "CLOSED":
            closed_tasks += 1
        body = issue.get("body", "")
        if not isinstance(body, str):
            raise ValueError(f"Invalid body for issue #{number}")
        category = _classify(labels, body)
        if category:
            groups[category].append(number)

    defects = sorted(groups["escaped"] + groups["caught"])
    numerator, denominator = len(groups["escaped"]), len(defects)
    missing = None
    reasons = []
    if not denominator:
        reasons.append("no_classified_defects")
    if groups["unclassified"]:
        reasons.append("unclassified_defects")
    if truncated:
        reasons.append("issue_limit_exceeded")
    if repo_label_catalog is not None:
        catalog = {name.casefold() for name in repo_label_catalog}
        missing = sorted(ESCAPE_LABELS - catalog)
        if not ESCAPE_LABELS & catalog:
            reasons.append("missing_escape_labels")
        if "bug" not in catalog:
            reasons.append("missing_bug_label")

    # A missing decision threshold prevents a verdict, not a valid measurement.
    rate = None if reasons else numerator / denominator
    if threshold is None:
        reasons.append("threshold_unset")
    if rate is None or threshold is None:
        status, code, review = "insufficient_data", EXIT_INSUFFICIENT_DATA, None
    elif rate > threshold:
        status, code, review = "review_required", EXIT_REVIEW_REQUIRED, True
    else:
        status, code, review = "pass", EXIT_PASS, False

    return {
        "schema": "defect-escape-gate.v2",
        "gate": "2.13",
        "repo_name": repo_name,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": {"kind": source_kind, "ref": source_ref, "issues_scanned": len(issues),
                   "truncated": truncated},
        "git": git_report_metadata(repo_root) if repo_root else None,
        "milestone": milestone,
        "milestone_cohorts": {"all_milestone": cohort, "closed_tasks": closed_tasks},
        "escaped_labels_checked": sorted(ESCAPE_LABELS),
        "catalog_missing_escaped": missing,
        "threshold": threshold,
        "threshold_source": "caller" if threshold is not None else None,
        "numerator": numerator,
        "denominator": denominator,
        "denominator_issues": defects,
        **{f"{name}_issues": sorted(numbers) for name, numbers in groups.items()},
        "escaped_rate": rate,
        "escaped_rate_percent": round(rate * 100, 2) if rate is not None else None,
        "status": status,
        "reasons": reasons,
        "review_triggered": review,
        "exit_code": code,
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally exits with 2, reserved for a measured breach.
        self.exit(EXIT_ERROR, f"defect_escape_gate: {message}\n")


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description=__doc__)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--issues-json", help="Complete offline issue list or object with an issues list.")
    parser.add_argument("--labels-json", help="Optional offline repository label catalog.")
    parser.add_argument("--milestone", default="M2")
    parser.add_argument("--threshold", type=float, help="Explicit maximum rate in [0,1]. No ADR default.")
    parser.add_argument("--limit", type=int, default=2000, help="Maximum live issues to evaluate.")
    parser.add_argument("--out", help="Write JSON report to this file.")
    parser.add_argument("--json", action="store_true", help="Print JSON even with --out.")
    args = parser.parse_args(argv)
    try:
        if args.limit < 1:
            raise ValueError("--limit must be positive")
        truncated = False
        catalog = None
        if args.issues_json:
            path = Path(args.issues_json)
            raw = json.loads(path.read_text(encoding="utf-8"))
            issues = raw.get("issues") if isinstance(raw, dict) else raw
            if isinstance(raw, dict):
                truncated = raw.get("truncated", False)
                if not isinstance(truncated, bool):
                    raise ValueError("truncated must be a boolean")
            source_kind, source_ref = "issues-json", path.name
            if args.labels_json:
                catalog = _label_names(json.loads(Path(args.labels_json).read_text(encoding="utf-8")))
        else:
            if args.labels_json:
                raise ValueError("--labels-json requires --issues-json")
            raw = _run_gh_json([
                "issue", "list", "--repo", args.repo, "--state", "all",
                "--limit", str(args.limit + 1), "--json", "number,state,labels,body",
            ])
            if not isinstance(raw, list):
                raise ValueError("Expected gh issue list results")
            truncated = len(raw) > args.limit
            issues = raw[:args.limit]
            source_kind = "gh-live"
            source_ref = f"gh issue list --repo {args.repo} --state all --limit {args.limit + 1}"
            catalog = _label_names(_run_gh_json([
                "label", "list", "--repo", args.repo, "--limit", "1000", "--json", "name",
            ]))

        report = evaluate_defect_escape(
            issues, milestone=args.milestone, threshold=args.threshold,
            repo_label_catalog=catalog, truncated=truncated, repo_name=args.repo,
            source_kind=source_kind, source_ref=source_ref, repo_root=Path(__file__).resolve().parents[2],
        )
        rendered = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(rendered, encoding="utf-8")
        if args.json or not args.out:
            sys.stdout.write(rendered)
        return report["exit_code"]
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"defect_escape_gate: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
