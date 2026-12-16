#!/usr/bin/env python3
"""ci-cost: monthly cost estimate for CI on GitHub-hosted runners (roadmap 1.11, issue 88).

    python3 tools/ci_cost.py [--minutes-per-run N] [--prs-per-month N] [--visibility public|private]

Criterion 4 of cl4uneck/pig-game-development#88: "monthly CI cost estimate
(minutes per run x expected PRs per month, taking the tariff into account) < $1".

On GitHub-hosted runners billing depends on repository visibility:
  - public repositories: standard hosted runners are free (no billable minutes);
  - private repositories: each plan includes a shared compute allowance in USD; usage is charged
    at the runner rate (Linux $0.006/min, Windows $0.010/min, macOS $0.062/min).
    Other usage and storage charges are excluded from this estimate.
    Source: https://docs.github.com/en/billing/concepts/product-billing/github-actions

The script takes the estimated total job minutes for one full PR run and the
expected number of PRs per month, applies the tariff, and exits 0 when the
monthly estimate stays under the $1 budget, 1 when it does not, 2 on bad
arguments. Defaults are the observed CI run of PR #1130 (docs/team/bench/
zr07-unity-ci.md: 3 hosted jobs, ~110 s combined job duration per run) and 30 PRs/month.
Stdlib only.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import math

MINUTES_PER_RUN = 2.0        # ~110 s combined job duration (zr07, PR #1130); round up
PRS_PER_MONTH = 30           # swarm of three participants, reasonable upper bound
BUDGET_USD = 1.0             # criterion 4 of issue #88

# GitHub Actions included compute dollars and standard runner rates.
PRIVATE_FREE_MINUTES = {"free": 12, "pro": 18, "team": 18, "enterprise": 300}
PRIVATE_RATE_PER_MINUTE = {"linux": 0.006, "windows": 0.010, "macos": 0.062}


def estimate(minutes_per_run: float, prs_per_month: int, visibility: str,
             plan: str = "free", os_kind: str = "linux") -> dict:
    """Monthly billable minutes and USD for a given visibility/tariff."""
    minutes_per_month = minutes_per_run * prs_per_month
    if visibility == "public":
        return {"minutes_per_month": round(minutes_per_month, 2),
                "free_minutes": None, "overage_minutes": 0, "cost_usd": 0.0}
    free = PRIVATE_FREE_MINUTES[plan]
    rate = PRIVATE_RATE_PER_MINUTE[os_kind]
    overage = max(0.0, minutes_per_month - free / rate)
    return {"minutes_per_month": round(minutes_per_month, 2),
            "free_minutes": free / rate, "overage_minutes": round(overage, 2),
            "cost_usd": overage * rate}


def report(result: dict, minutes_per_run: float, prs_per_month: int,
           visibility: str, plan: str, budget: float = BUDGET_USD) -> str:
    lines = [
        f"CI monthly cost estimate ({minutes_per_run:g} min/run x {prs_per_month} PRs/month, "
        f"visibility={visibility}" + (f", plan={plan}" if visibility == "private" else "") + "):",
        f"  minutes/month: {result['minutes_per_month']:g}",
    ]
    if result["free_minutes"] is not None:
        lines.append(f"  equivalent free minutes/month for this runner (GitHub {plan}): {result['free_minutes']:g}")
        lines.append(f"  overage minutes/month: {result['overage_minutes']:g}")
    lines.append(f"  cost: ${result['cost_usd']:.2f}/month")
    ok = result["cost_usd"] < budget
    lines.append(f"  budget: < ${budget:g} -> {'PASS' if ok else 'FAIL'}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes-per-run", type=float, default=MINUTES_PER_RUN,
                        help="estimated total job minutes per GitHub-hosted PR run (round each job up) (default %(default)s)")
    parser.add_argument("--prs-per-month", type=int, default=PRS_PER_MONTH,
                        help="expected PRs per month (default %(default)s)")
    parser.add_argument("--visibility", choices=["public", "private"], default="public",
                        help="repository visibility (default %(default)s)")
    parser.add_argument("--plan", choices=sorted(PRIVATE_FREE_MINUTES), default="free",
                        help="GitHub billing plan for private repositories (default %(default)s)")
    parser.add_argument("--os", choices=sorted(PRIVATE_RATE_PER_MINUTE), default="linux",
                        help="runner OS for private overage rate (default %(default)s)")
    args = parser.parse_args(argv)
    if not math.isfinite(args.minutes_per_run) or args.minutes_per_run <= 0 or args.prs_per_month <= 0:
        parser.error("--minutes-per-run and --prs-per-month must be positive")
    result = estimate(args.minutes_per_run, args.prs_per_month, args.visibility,
                      args.plan, args.os)
    print(report(result, args.minutes_per_run, args.prs_per_month,
                 args.visibility, args.plan))
    return 0 if result["cost_usd"] < BUDGET_USD else 1


if __name__ == "__main__":
    sys.exit(main())