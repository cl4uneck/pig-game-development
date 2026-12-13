#!/usr/bin/env python3
"""test_accept.py - red and green cases of tools/harness/accept_check.py on recorded GitHub data (offline).

  python3 tools/tests/test_accept.py [--logs <dir>]

Fixtures: tools/tests/fixtures/accept/<case>.json = {pr, timeline, reviews} shaped like the GitHub REST answers
(pulls/{n}, issues/{n}/timeline, pulls/{n}/reviews); people.json there lists test logins.
Also checks that the shipped tools/harness/people.json (placeholders) fails closed with exit 2.
Writes <logs>/accept_check.log. Exit 0 when every case met its expectation.
"""
import argparse
import datetime as dt
import json
import os
import platform
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
FX = os.path.join(HERE, "fixtures", "accept")
TOOL = os.path.join(TOOLS, "harness", "accept_check.py")

# (case file or None, extra args, expected exit, expected substring in reasons/accepted_by, why)
CASES = [
    ("green_label_by_human", ["--require", "label"], 0, "s-human", "historical label mode (explicit --require label): S labels after the last commit"),
    ("green_approve_on_head", [], 0, "l-human", "another participant approves the current head (default mode, ADR-017)"),
    ("green_label_by_L", ["--require", "label", "--require-role", "O"], 0, "l-human", "legal text: O accepts, --require-role O"),
    ("red_label_by_agent", ["--require", "label"], 1, "agent account", "the machine user labels its own PR"),
    ("red_label_by_bot", ["--require", "label"], 1, "agent account", "a workflow bot adds the label"),
    ("red_label_by_author_human", ["--require", "label"], 1, "PR author", "a human labels the PR they opened"),
    ("red_label_removed", ["--require", "label"], 1, "was removed", "C removes the label after S added it"),
    ("red_agent_relabels", ["--require", "label"], 1, "agent account", "agent removes S's label and adds it again itself"),
    ("red_commit_after_label", ["--require", "label"], 1, "older than", "a commit lands after the label"),
    ("red_unknown_login", ["--require", "label"], 1, "not listed", "label by a login that is not in people.json"),
    ("red_approve_stale", [], 1, "stale", "approval of an older commit"),
    ("red_approve_dismissed", [], 1, "no standing Approve", "approval later dismissed"),
    ("red_approve_by_agent", [], 1, "agent account", "machine user approves a PR opened by a human"),
    ("red_no_acceptance", ["--require", "label"], 1, "never added", "only a comment review"),
    ("green_label_by_human", ["--require", "label", "--require-role", "O"], 1, "needs role O", "legal text accepted by S only"),
    ("green_label_by_human", [], 1, "no standing Approve", "ADR-017 default (approve): a lone label is not acceptance"),
    ("green_label_by_human", ["--require", "approve"], 1, "no standing Approve", "--require approve ignores the label"),
]


def run(args):
    return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logs", default=os.path.join(os.path.dirname(TOOLS), "evidence", "gates"))
    a = ap.parse_args()
    lines = ["# red/green run of accept_check (tools/tests/test_accept.py)",
             "# date_utc %s, host %s, python %s" % (dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                   platform.node(), platform.python_version()), ""]
    bad = n = 0
    people = os.path.join(FX, "people.json")
    for case, extra, want, needle, why in CASES:
        n += 1
        args = ["--people", people, "--from-file", os.path.join(FX, case + ".json"), *extra]
        p = run(args)
        try:
            out = json.loads(p.stdout)
        except ValueError:
            out = {}
        text = json.dumps(out.get("accepted_by")) + " " + " | ".join(out.get("reasons", []))
        problems = []
        if p.returncode != want:
            problems.append("exit %d, expected %d" % (p.returncode, want))
        if needle not in text:
            problems.append("%r not in result" % needle)
        bad += bool(problems)
        kind = "GREEN" if want == 0 else "RED"
        lines += ["== %s %s %s: %s" % (kind, case, " ".join(extra), why),
                  "$ accept_check.py --people fixtures/accept/people.json --from-file fixtures/accept/%s.json %s" % (case, " ".join(extra)),
                  "exit %d (expected %d)" % (p.returncode, want), "  " + text[:300],
                  "RESULT: %s" % ("OK" if not problems else "UNEXPECTED - " + "; ".join(problems)), ""]
    for title, args, needle in (
            ("shipped people.json with placeholders fails closed", ["--from-file", os.path.join(FX, "green_label_by_human.json")], "not filled in"),
            ("a login listed as human and as agent", ["--people", os.path.join(FX, "people.overlap.json"),
                                                      "--from-file", os.path.join(FX, "green_label_by_human.json")], "both as human and as agent"),
            ("live mode without --repo/--pr", ["--people", people], "give --repo")):
        n += 1
        p = run(args)
        ok = p.returncode == 2 and needle in p.stdout
        bad += not ok
        lines += ["== RED %s" % title, "$ accept_check.py %s" % " ".join(x.replace(TOOLS + "/", "tools/") for x in args),
                  "exit %d (expected 2)" % p.returncode, "  " + p.stdout.strip()[:300],
                  "RESULT: %s" % ("OK" if ok else "UNEXPECTED"), ""]
    lines.append("# accept_check: %d cases, %d unexpected" % (n, bad))
    os.makedirs(a.logs, exist_ok=True)
    with open(os.path.join(a.logs, "accept_check.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(json.dumps({"tool": "test_accept", "status": "pass" if not bad else "fail", "cases": n, "unexpected": bad}))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
