#!/usr/bin/env python3
"""Идемпотентная настройка GitHub для роя агентов: метки, шаблоны, доска Projects v2.

Подкоманды: labels, templates --check, board, board-sync, all.
Вывод: один JSON-объект в stdout, диагностика в stderr.
Без --apply всё работает как --dry-run.

Коды возврата: 0 — успех, 2 — ошибка, 5 — нет scope `project` для доски: у подкоманд
board/board-sync всегда, у `all` только с `--require-board`. Без этого флага `all` пропускает доску,
возвращает 0 и пишет `board: "skipped_missing_scope_project"` (с полями reason/fix в `board_detail`).
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
LABELS_FILE = Path(__file__).resolve().parent / "swarm_labels.json"
DEFAULT_REPOS = ["cl4uneck/pig-game-development", "cl4uneck/pig-game-base"]
QUEUE_REPO = "cl4uneck/pig-game-development"
BOARD_TITLE = "Pig Game — рой"
STATUS_OPTIONS = ["Blocked", "Ready", "Claimed", "In review", "Needs human", "Done"]
FALLBACK_FIELD = "Swarm status"
EXIT_SKIPPED = 5
SCOPE_FIX = "gh auth refresh -s project,read:project"

TEMPLATE_FILES = [
    ".github/ISSUE_TEMPLATE/task.yml",
    ".github/ISSUE_TEMPLATE/playtest-feedback.yml",
    ".github/ISSUE_TEMPLATE/needs-human.yml",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/pull_request_template.md",
]
FORM_FILES = TEMPLATE_FILES[:3]

# Runner: (args, stdin) -> (returncode, stdout, stderr); args без слова `gh`.
Runner = Callable[[list, "str | None"], tuple]


class GhError(Exception):
    pass


class MissingScope(GhError):
    pass


def default_runner(args: list, stdin: "str | None" = None) -> tuple:
    try:
        proc = subprocess.run(
            ["gh", *args], input=stdin, capture_output=True, text=True, encoding="utf-8"
        )
    except FileNotFoundError:
        return 127, "", "gh not found"
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def gh(runner: Runner, args: list, stdin: "str | None" = None, check: bool = True) -> str:
    rc, out, err = runner(args, stdin)
    if rc != 0 and check:
        low = err.lower()
        if "scope" in low and "project" in low:
            raise MissingScope(err.strip())
        raise GhError(f"gh {' '.join(args)}: {err.strip() or out.strip()}")
    return out


def gh_json(runner: Runner, args: list):
    out = gh(runner, args)
    return json.loads(out) if out.strip() else None


# ---------- метки ----------

def load_labels(path: Path = LABELS_FILE) -> list:
    return json.loads(path.read_text(encoding="utf-8"))["labels"]


def plan_labels(current: list, desired: list) -> list:
    """План по репозиторию: create / update / unchanged. Лишние метки не трогаем."""
    cur = {c["name"].lower(): c for c in current}
    plan = []
    for d in desired:
        c = cur.get(d["name"].lower())
        if c is None:
            action = "create"
        elif (
            c.get("name") != d["name"]
            or (c.get("color") or "").lower() != d["color"].lower()
            or (c.get("description") or "") != d["description"]
        ):
            action = "update"
        else:
            action = "unchanged"
        plan.append({"name": d["name"], "action": action})
    return plan


def cmd_labels(runner: Runner, repos: list, apply: bool, labels_path: Path = LABELS_FILE) -> dict:
    desired = load_labels(labels_path)
    result = {"command": "labels", "applied": apply, "repos": {}}
    for repo in repos:
        current = gh_json(
            runner,
            ["label", "list", "--repo", repo, "--json", "name,color,description", "--limit", "200"],
        ) or []
        plan = plan_labels(current, desired)
        by = {d["name"]: d for d in desired}
        if apply:
            for p in plan:
                if p["action"] == "unchanged":
                    continue
                d = by[p["name"]]
                gh(runner, ["label", "create", d["name"], "--repo", repo, "--color", d["color"],
                            "--description", d["description"], "--force"])
        counts = {k: sum(1 for p in plan if p["action"] == k) for k in ("create", "update", "unchanged")}
        result["repos"][repo] = {"counts": counts, "plan": plan}
    return result


# ---------- шаблоны ----------

ITEM_RE = re.compile(r"^(\s*)- ")


def check_form(text: str) -> list:
    """Минимальная проверка YAML-формы подмножества (без PyYAML). Возвращает список ошибок."""
    errors = []
    if "\t" in text:
        errors.append("табуляция в отступах")
    lines = text.splitlines()
    top = {m.group(1) for m in (re.match(r"^([A-Za-z_]+):", ln) for ln in lines) if m}
    for key in ("name", "description", "body"):
        if key not in top:
            errors.append(f"нет ключа верхнего уровня: {key}")
    if "body" not in top:
        return errors
    start = next(i for i, ln in enumerate(lines) if re.match(r"^body:\s*$", ln))
    block = []
    for ln in lines[start + 1:]:
        if ln.strip() and not ln.startswith(" "):
            break
        block.append(ln)
    items = [(i, ITEM_RE.match(ln).group(1)) for i, ln in enumerate(block) if ITEM_RE.match(ln)]
    if not items:
        errors.append("body пуст")
        return errors
    base = min(len(ind) for _, ind in items)
    starts = [i for i, ind in items if len(ind) == base]
    for n, i in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(block)
        chunk = block[i:end]
        head = chunk[0].strip()
        has_type = head.startswith("- type:") or any(
            re.match(r"^\s{%d}type:" % (base + 2), ln) for ln in chunk[1:]
        )
        if not has_type:
            errors.append(f"элемент body #{n + 1} без type")
        if "type: textarea" in "\n".join(chunk) or "type: dropdown" in "\n".join(chunk) or "type: input" in "\n".join(chunk):
            if "label:" not in "\n".join(chunk):
                errors.append(f"элемент body #{n + 1} без attributes.label")
    return errors


def cmd_templates(root: Path = ROOT) -> dict:
    files = {}
    ok = True
    for rel in TEMPLATE_FILES:
        p = root / rel
        entry = {"exists": p.is_file(), "errors": []}
        if p.is_file():
            text = p.read_text(encoding="utf-8")
            if rel in FORM_FILES:
                entry["errors"] = check_form(text)
            elif rel.endswith("config.yml"):
                if "blank_issues_enabled" not in text:
                    entry["errors"].append("нет blank_issues_enabled")
            elif rel.endswith("pull_request_template.md"):
                if "<!-- swarm:pr " not in text:
                    entry["errors"].append("нет машинного блока swarm:pr")
        else:
            entry["errors"].append("файл не найден")
        if entry["errors"]:
            ok = False
        files[rel] = entry
    return {"command": "templates", "ok": ok, "files": files}


# ---------- доска ----------

def board_owner(owner: "str | None") -> str:
    return owner or QUEUE_REPO.split("/")[0]


def find_board(runner: Runner, owner: str):
    data = gh_json(runner, ["project", "list", "--owner", owner, "--format", "json", "--limit", "100"]) or {}
    for p in data.get("projects", []):
        if p.get("title") == BOARD_TITLE:
            return p
    return None


def find_status_field(runner: Runner, number, owner: str):
    """Вернёт (field, нужно_создать). Status подходит, если содержит все варианты."""
    data = gh_json(runner, ["project", "field-list", str(number), "--owner", owner, "--format", "json"]) or {}
    fields = data.get("fields", [])
    for f in fields:
        if f.get("name") == "Status":
            names = {o.get("name") for o in f.get("options", [])}
            if set(STATUS_OPTIONS) <= names:
                return f, False
    for f in fields:
        if f.get("name") == FALLBACK_FIELD:
            return f, False
    return None, True


def cmd_board(runner: Runner, owner: "str | None", apply: bool, repos: list) -> dict:
    owner = board_owner(owner)
    result = {"command": "board", "applied": apply, "owner": owner, "actions": []}
    board = find_board(runner, owner)
    if board is None:
        result["actions"].append("create_board")
        if apply:
            board = gh_json(runner, ["project", "create", "--owner", owner, "--title", BOARD_TITLE,
                                     "--format", "json"])
    else:
        result["actions"].append("board_exists")
    if board is None:
        result["actions"] += [f"link:{r}" for r in repos] + ["create_field"]
        return result
    number = board["number"]
    result["number"] = number
    for repo in repos:
        result["actions"].append(f"link:{repo}")
        if apply:
            rc, _out, err = runner(["project", "link", str(number), "--owner", owner, "--repo", repo], None)
        if rc != 0 and "already" not in err.lower():
            result.setdefault("warnings", []).append(f"project link {repo}: {err.strip()}")
    field, need = find_status_field(runner, number, owner)
    if need:
        result["actions"].append(f"create_field:{FALLBACK_FIELD}")
        if apply:
            gh(runner, ["project", "field-create", str(number), "--owner", owner, "--name", FALLBACK_FIELD,
                        "--data-type", "SINGLE_SELECT", "--single-select-options", ",".join(STATUS_OPTIONS)])
            field = None
            field, _ = find_status_field(runner, number, owner)
    else:
        result["actions"].append(f"field_ok:{field['name']}")
    result["status_field"] = field["name"] if field else FALLBACK_FIELD
    return result


def desired_status(labels: list, state: str, is_pr: bool) -> str:
    if state.upper() in ("CLOSED", "MERGED"):
        return "Done"
    names = set(labels)
    if "needs-human" in names:
        return "Needs human"
    if "status:in-review" in names:
        return "In review"
    if "status:claimed" in names:
        return "Claimed"
    if "status:ready" in names:
        return "Ready"
    if "status:blocked" in names:
        return "Blocked"
    return "In review" if is_pr else "Blocked"


def collect_items(runner: Runner, repos: list) -> list:
    items = []
    issues = gh_json(runner, ["issue", "list", "--repo", QUEUE_REPO, "--state", "all", "--limit", "500",
                              "--json", "number,url,state,labels"]) or []
    for i in issues:
        items.append({"url": i["url"], "state": i["state"], "is_pr": False,
                      "labels": [l["name"] for l in i.get("labels", [])]})
    for repo in repos:
        prs = gh_json(runner, ["pr", "list", "--repo", repo, "--state", "all", "--limit", "200",
                               "--json", "number,url,state,labels"]) or []
        for p in prs:
            items.append({"url": p["url"], "state": p["state"], "is_pr": True,
                          "labels": [l["name"] for l in p.get("labels", [])]})
    return items


def cmd_board_sync(runner: Runner, owner: "str | None", apply: bool, repos: list) -> dict:
    owner = board_owner(owner)
    result = {"command": "board-sync", "applied": apply, "owner": owner, "added": 0,
              "updated": 0, "unchanged": 0, "plan": []}
    board = find_board(runner, owner)
    if board is None:
        result["board"] = "missing"
        result["hint"] = "сначала: swarm_github_setup.py board --apply"
        return result
    number = board["number"]
    field, need = find_status_field(runner, number, owner)
    if field is None:
        result["board"] = "no_status_field"
        result["hint"] = "сначала: swarm_github_setup.py board --apply"
        return result
    options = {o["name"]: o["id"] for o in field.get("options", [])}
    key = field["name"][0].lower() + field["name"][1:]
    listed = gh_json(runner, ["project", "item-list", str(number), "--owner", owner, "--format", "json",
                              "--limit", "1000"]) or {}
    on_board = {}
    for it in listed.get("items", []):
        url = (it.get("content") or {}).get("url")
        if url:
            on_board[url] = it
    for it in collect_items(runner, repos):
        want = desired_status(it["labels"], it["state"], it["is_pr"])
        existing = on_board.get(it["url"])
        closed = it["state"].upper() in ("CLOSED", "MERGED")
        if existing is None:
            if closed:
                continue
            action, item_id = "add", None
            if apply:
                out = gh_json(runner, ["project", "item-add", str(number), "--owner", owner,
                                       "--url", it["url"], "--format", "json"])
                item_id = (out or {}).get("id")
            result["added"] += 1
        else:
            item_id = existing.get("id")
            if existing.get(key) == want:
                result["unchanged"] += 1
                result["plan"].append({"url": it["url"], "action": "unchanged", "status": want})
                continue
            action = "update"
            result["updated"] += 1
        result["plan"].append({"url": it["url"], "action": action, "status": want})
        if apply and item_id and want in options:
            gh(runner, ["project", "item-edit", "--id", item_id, "--project-id", board["id"],
                        "--field-id", field["id"], "--single-select-option-id", options[want]])
    return result


# ---------- all ----------

def cmd_all(runner: Runner, owner: "str | None", apply: bool, repos: list,
            require_board: bool = False) -> tuple:
    done, skipped = [], []
    out = {"command": "all", "applied": apply}
    out["labels"] = cmd_labels(runner, repos, apply)
    done.append("labels")
    out["templates"] = cmd_templates()
    done.append("templates")
    code = 0 if out["templates"]["ok"] else 2
    try:
        out["board"] = cmd_board(runner, owner, apply, repos)
        done.append("board")
    except MissingScope:
        out["board"] = "skipped_missing_scope_project"
        out["board_detail"] = skipped_board()
        skipped.append("board")
        if require_board:
            code = EXIT_SKIPPED
    out["done"], out["skipped"] = done, skipped
    return out, code


def skipped_board() -> dict:
    return {"board": "skipped", "reason": "missing_scope_project", "fix": SCOPE_FIX}


# ---------- CLI ----------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def mode(sp):
        g = sp.add_mutually_exclusive_group()
        g.add_argument("--dry-run", action="store_true", help="только план (по умолчанию)")
        g.add_argument("--apply", action="store_true", help="выполнить изменения")

    sp = sub.add_parser("labels")
    sp.add_argument("--repo", action="append", help="OWNER/NAME, можно несколько")
    mode(sp)
    sp = sub.add_parser("templates")
    sp.add_argument("--check", action="store_true")
    for name in ("board", "board-sync"):
        sp = sub.add_parser(name)
        sp.add_argument("--owner")
        mode(sp)
    sp = sub.add_parser("all")
    sp.add_argument("--owner")
    sp.add_argument("--require-board", action="store_true", help="код 5, если доска пропущена из-за scope")
    mode(sp)
    return p


def main(argv: "list | None" = None, runner: Runner = default_runner, out=None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    apply = bool(getattr(args, "apply", False))
    repos = getattr(args, "repo", None) or DEFAULT_REPOS
    try:
        if args.cmd == "labels":
            res, code = cmd_labels(runner, repos, apply), 0
        elif args.cmd == "templates":
            res = cmd_templates()
            code = 0 if res["ok"] else 2
        elif args.cmd == "board":
            res, code = cmd_board(runner, args.owner, apply, DEFAULT_REPOS), 0
        elif args.cmd == "board-sync":
            res, code = cmd_board_sync(runner, args.owner, apply, DEFAULT_REPOS), 0
        else:
            res, code = cmd_all(runner, args.owner, apply, DEFAULT_REPOS, args.require_board)
    except MissingScope:
        res, code = skipped_board(), EXIT_SKIPPED
    except (GhError, OSError, ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        res, code = {"error": str(e)}, 2
    out.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
