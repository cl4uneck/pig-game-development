#!/usr/bin/env python3
"""Open or update the lfs-usage issue from Reports/check.json.

The alarm fires when the lfs-usage check failed (ok=false, >= 9 GiB) or has a
finding of severity warning or error (>= 6 GiB). Its usual `info` summary
finding is not an alarm. Usage: lfs_usage_alarm.py Reports/check.json (GH_REPO set).
Exit 0 when quiet or the issue was updated, 2 on errors.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/lib"))
from github import GhError, gh, gh_json  # noqa: E402

TITLE = "lfs-usage: объём LFS близок к квоте"


def find_check(report):
    checks = report.get("checks", []) if isinstance(report, dict) else report
    return next((c for c in checks if c.get("name") == "lfs-usage"), None)


def main(argv):
    path = Path(argv[1]) if len(argv) > 1 else Path("Reports/check.json")
    try:
        check = find_check(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        print(f"lfs-usage: нет отчёта {path}: {exc}", file=sys.stderr)
        return 2
    if check is None:
        print("lfs-usage: в отчёте нет проверки lfs-usage", file=sys.stderr)
        return 2
    alarms = [f for f in check.get("findings") or []
              if (f.get("severity") or "").lower() in ("warning", "error")]
    if check.get("ok") and not alarms:
        print("lfs-usage: ниже порога, тревоги нет")
        return 0
    body = "\n".join(["Проверка `lfs-usage` (порог 6 ГиБ, квота 10 ГиБ):", "", "```json",
                      json.dumps(check, ensure_ascii=False, indent=2), "```"])
    try:
        gh("label", ["label", "create", "lfs-usage", "--color", "c5def5", "--force",
                     "--description", "Объём LFS близок к квоте"], write=True)
        issues = gh_json("issue-list", ["issue", "list", "--label", "lfs-usage", "--state",
                                        "open", "--json", "number", "--limit", "1"]) or []
        if issues:
            gh("issue-comment", ["issue", "comment", str(issues[0]["number"]), "--body", body],
               write=True)
        else:
            gh("issue-create", ["issue", "create", "--title", TITLE, "--label", "lfs-usage",
                                "--body", body], write=True)
    except GhError as exc:
        print(f"lfs-usage: ошибка gh: {exc}", file=sys.stderr)
        return 2
    print("lfs-usage: тревога, issue обновлён")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
