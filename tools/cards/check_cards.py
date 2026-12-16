#!/usr/bin/env python3
"""Lint human task cards, GitHub issue templates and review coverage (stdlib only, draft).

python3 check_cards.py --cards <dir with *.md> [--issues <dir with issue-*.md>]
                       [--coverage coverage.json] [--report out.json] [--allow-prefix EX]

Cards: every '## <ID>. <title>' block in cards/*.md must carry the fields of
plan.json operating_model (owner, goal, unblocks, inputs, procedure with a ready
prompt, outputs, acceptance checklist with a machine and a human item, reviewers,
time, dependencies, milestone). IDs are unique across files. Every card ID that a
card, INDEX.md or coverage.json mentions must exist (no dangling references).
Issue templates: YAML front matter with name (> 3 chars), about, title, labels;
labels from the project list; at least one '## ' section in the body.
Coverage: every review item lists >= 1 card and every listed card exists. An item with
"keywords" (one per discipline of readiness-review section 6a) is covered only if at least one
listed card is about it: its title or goal contains one of the keywords (case-insensitive).
Rules added in workflow 3 (fix-cards, 2026-12-09):
  - a card whose acceptance or reviewers name the other vendor ("другого вендора") must carry the
    template's standard step "Ревью другого вендора — стандартный шаг" in its procedure;
  - no line numbers as references ("строки 26", "строка 130"): use a heading or a quoted anchor;
  - no run-folder paths (toolkit/, checkpoints/, bare readiness-review.md) outside a citation line
    that starts the path with "project-pig-research:";
  - one reply grammar: the old forms /accept, /reject and the label needs-design-review are errors;
  - no dependency cycles between cards ('Зависимости' fields).
Rule added in workflow 3 (toolkit-index, 2026-12-09):
  - the label is the last step: no agent prompt after the step where the human sets `accepted`, and no
    'Я принял ...' prompt (a commit after the label makes accept_check.py exit 1).
--index writes INDEX.md with C-00 (the bootstrap card) first.
Exit 0 = green, 1 = rule broken, 2 = tool error.
"""
import argparse
import json
import os
import re
import sys

CARD_RE = re.compile(r"^## ([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*)\. (.+)$")
STOP_RE = re.compile(r"^#{1,3} ")
LABEL_RE = re.compile(r"\*\*([^*:]{2,40}):\*\*")
REF_RE = re.compile(
    r"(?<![\w-])((?:GD|NR|ALL|L|C)-\d{2}|PROD-(?:S|L|C|ALL)\d|AUI-(?:S|L|C|ALL)\d|ART-S\d|ANIM-(?:S|L|ALL)\d)(?![\w-])"
)

FIELDS = {
    "owner": ["Ведёт"],
    "goal": ["Цель"],
    "unblocks": ["Что открывает", "Что разблокирует"],
    "inputs": ["Входы", "Вход", "Вход (передать агенту)"],
    "procedure": ["Порядок работы", "Порядок"],
    "outputs": ["Выходы", "Выход"],
    "acceptance": ["Приёмка", "Проверка"],
    "reviewers": ["Кто ещё смотрит", "Ревью", "Голосуют", "Голос", "Помогает", "Подписывают",
                  "Ревью до вас", "Соавторы"],
    "time": ["Время"],
    "deps": ["Зависимости"],
    "milestone": ["Майлстоун"],
}
LABEL_TO_FIELD = {lab: f for f, labs in FIELDS.items() for lab in labs}

DOD_TYPES = ["code", "asset-3d", "animation", "level-module", "design-data", "text-loc", "audio",
             "ui", "release", "network", "vfx-lighting", "perf", "legal"]
ALLOWED_LABELS = set(
    [f"type:{t}" for t in DOD_TYPES]
    + [f"owner:{x}" for x in "SOC"] + [f"needs-accept:{x}" for x in "SOC"]
    + ["needs:editor", "needs:gpu", "status:ready", "human-card", "vote", "decision", "bug",
       "escaped-defect", "playtest", "steamworks"]
)
ISSUE_REQUIRED = ["name", "about", "title", "labels"]
STD_STEP = "Ревью другого вендора — стандартный шаг"
LINE_REF_RE = re.compile(r"\bстрок[аиу]?\s+\d+")
RUN_PATH_RE = re.compile(r"(?<![\w/.~-])(toolkit/|checkpoints/|readiness-review\.md)")
OLD_REPLY_RE = re.compile(r"(?:^|[\s`«\"(])/(?:accept|reject)(?![\w./-])|needs-design-review")
BOOTSTRAP_ID = "C-00"
# a step that tells the human to set the label: "поставьте метку `accepted`", "метка `accepted` из своего аккаунта"
LABEL_SET_RE = re.compile(r"(?:постав\w*|ставите)\s+(?:метку\s+)?`accepted`|метка `accepted` из (?:своего|вашего)")
# a human item: "Человек: ...", "Люди: ...", or one of the owners "S, п. 1: ...", "O: ..."
HUMAN_RE = re.compile(r"Человек|Люди|^\s*- \[[ x]\] (?:S|O|C)\b")


def parse_cards(path):
    """Return list of (id, title, lineno, body_lines) for one markdown file."""
    cards, cur = [], None
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    for i, line in enumerate(lines, 1):
        m = CARD_RE.match(line)
        if m:
            if cur:
                cards.append(cur)
            cur = [m.group(1), m.group(2), i, []]
            continue
        if cur and (STOP_RE.match(line) or line.strip() == "---"):
            cards.append(cur)
            cur = None
            continue
        if cur:
            cur[3].append(line)
    if cur:
        cards.append(cur)
    return cards, "\n".join(lines)


def split_fields(body_lines):
    """Map field -> text of that field (until the next bold label at list level)."""
    out, field = {}, None
    for line in body_lines:
        top = re.match(r"^- (.*)$", line)
        if top:
            labels = LABEL_RE.findall(top.group(1))
            known = [LABEL_TO_FIELD[l.strip()] for l in labels if l.strip() in LABEL_TO_FIELD]
            # a line may hold several labels: "**Ведёт:** S. **Ревью:** O"
            for f in known:
                out.setdefault(f, "")
            if known:
                field = known[0]
                out[field] += top.group(1) + "\n"
                continue
            field = None
            continue
        if field:
            out[field] += line + "\n"
    return out


def lint_card(cid, body_lines):
    errs = []
    if not re.search(r"\d$", cid):
        errs.append("ID must end with a number")
    fields = split_fields(body_lines)
    for f in FIELDS:
        if f not in fields:
            errs.append(f"missing field '{FIELDS[f][0]}'")
    proc = fields.get("procedure", "")
    if proc and not (re.search(r"(?m)^\s*>", proc) or "Промпт" in proc or "промпт" in proc):
        errs.append("procedure has no ready prompt for the agent ('>' block or 'Промпт')")
    acc = fields.get("acceptance", "")
    if acc:
        boxes = [l for l in acc.splitlines() if re.match(r"^\s*- \[[ x]\]", l)]
        if not boxes:
            errs.append("acceptance has no checklist items '- [ ]'")
        if not any("Машина" in b for b in boxes):
            errs.append("acceptance has no machine item ('- [ ] Машина: ...')")
        if not any(HUMAN_RE.search(b) for b in boxes):
            errs.append("acceptance has no human item ('- [ ] Человек: ...')")
    # a non-programmer must be told how to start the other vendor's review (template standard step)
    rev = fields.get("reviewers", "") + fields.get("owner", "")
    if re.search(r"другого вендора|другим вендором", acc + rev, re.IGNORECASE) and STD_STEP not in proc:
        errs.append("acceptance or reviewers name the other vendor's review but the procedure has no standard "
                    "step '" + STD_STEP + "' (template section 'Ревью другого вендора')")
    # the agent never applies `accepted` in the human's name (roadmap rule 4)
    whole = "\n".join(body_lines)
    if re.search(r"accepted`?\s+от (?:моего|вашего|его|её) имени|от (?:моего|вашего) имени[^\n]{0,40}accepted", whole):
        errs.append("the agent must not apply `accepted` in the human's name; the human labels or approves from their own account")
    # the label is the last step: any commit after it makes accept_check exit 1 (label older than HEAD)
    steps = re.split(r"(?m)^  (?=\d+\.\s)", proc)
    labelled = False
    for st in steps:
        if labelled and re.search(r"(?m)^\s*>", st):
            errs.append("a prompt to the agent follows the step where the human sets `accepted`: the agent commits "
                        "first, the label is the last step (template rule 'Метка — последний шаг')")
            break
        if LABEL_SET_RE.search(st) and not re.search(r"готово к метке|последн", st):
            labelled = True
    if re.search(r"(?m)^\s*>.*\bЯ принял", proc):
        errs.append("prompt 'Я принял ...' sends the agent to commit after the label; the label is the last step")
    return errs


def parse_front_matter(text):
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return None, text
    fm, body = text[4:end], text[end + 5:]
    data = {}
    for line in fm.splitlines():
        m = re.match(r"^([a-z_]+):\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if val.startswith("["):
            try:
                val = json.loads(val)
            except json.JSONDecodeError:
                val = "__bad_list__"
        else:
            val = val.strip('"')
        data[key] = val
    return data, body


def lint_issue(path):
    errs = []
    text = open(path, encoding="utf-8").read()
    fm, body = parse_front_matter(text)
    if fm is None:
        return ["no YAML front matter"]
    for k in ISSUE_REQUIRED:
        if k not in fm or fm[k] in ("", None):
            errs.append(f"front matter misses '{k}'")
    if len(str(fm.get("name", ""))) <= 3:
        errs.append("name must be longer than 3 characters")
    labels = fm.get("labels")
    if labels == "__bad_list__" or (labels is not None and not isinstance(labels, list)):
        errs.append("labels must be a JSON-style list")
    elif labels:
        for lab in labels:
            if lab not in ALLOWED_LABELS:
                errs.append(f"label '{lab}' is not in the project list")
    if not re.search(r"(?m)^## ", body):
        errs.append("body has no '## ' section")
    return errs


def short(text):
    """First sentence of a field, without its bold label."""
    t = LABEL_RE.sub("", text.splitlines()[0] if text else "").strip()
    return t.split(". ")[0].strip().rstrip(".")


def write_index(path, meta, cov_items):
    meta = sorted(meta, key=lambda m: 0 if m[0] == BOOTSTRAP_ID else 1)  # stable: file order otherwise
    out = ["# Индекс карточек людей", "",
           "Файл генерирует `tools/cards/check_cards.py --index`. Руками не правьте: правьте карточки и `coverage.json`.", ""]
    if meta and meta[0][0] == BOOTSTRAP_ID:
        out += [f"**Начните с {BOOTSTRAP_ID}** ({meta[0][1]}, [`{meta[0][2]}`]({meta[0][2]})): без неё входы "
                "остальных карточек не найдутся в репозитории игры.", ""]
    out += ["## Все карточки", "", "| ID | Карточка | Ведёт | Майлстоун | Файл |", "|---|---|---|---|---|"]
    for cid, title, fn, owner, ms in meta:
        out.append(f"| {cid} | {title} | {owner} | {ms} | [`{fn}`]({fn}) |")
    if cov_items:
        out += ["", "## Покрытие пунктов обзора", "",
                "Каждый пункт обзора, где работает человек, и каждая дисциплина раздела 6а закрыты хотя бы одной "
                "карточкой (обзор: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/"
                "readiness-review.md`). У дисциплины карточка засчитывается, только если её название или цель "
                "говорит об этой дисциплине.", "",
                "| Пункт | Источник | Кто | Что | Карточки |", "|---|---|---|---|---|"]
        for it in cov_items:
            out.append(f"| {it.get('id')} | {it.get('source', '')} | {it.get('owner', '')} | {it.get('what', '')} | "
                       f"{', '.join(it.get('cards', []))} |")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")


def find_cycles(graph):
    """Return each dependency cycle once (as a list that starts and ends with the same ID)."""
    color, out, seen = {}, [], set()

    def dfs(u, stack):
        color[u] = 1
        stack.append(u)
        for v in graph.get(u, ()):
            if color.get(v) == 1:
                cyc = stack[stack.index(v):] + [v]
                key = frozenset(cyc)
                if key not in seen:
                    seen.add(key)
                    out.append(cyc)
            elif not color.get(v):
                dfs(v, stack)
        stack.pop()
        color[u] = 2

    for u in sorted(graph):
        if not color.get(u):
            dfs(u, [])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cards", required=True)
    ap.add_argument("--issues")
    ap.add_argument("--coverage")
    ap.add_argument("--report")
    ap.add_argument("--index", help="write a generated markdown index of all cards and coverage")
    ap.add_argument("--warn-only", action="append", default=[],
                    help="card file whose own problems are reported as warnings (owned by another line)")
    ap.add_argument("--allow-prefix", action="append", default=[],
                    help="ID prefixes allowed only as examples (skipped)")
    a = ap.parse_args()
    if not os.path.isdir(a.cards):
        print(f"tool error: no dir {a.cards}", file=sys.stderr)
        return 2

    problems, warnings, ids, texts, meta, topic, deps = [], [], {}, {}, [], {}, {}
    n_cards = 0
    for fn in sorted(os.listdir(a.cards)):
        if not fn.endswith(".md"):
            continue
        p = os.path.join(a.cards, fn)
        cards, full = parse_cards(p)
        texts[fn] = full
        for cid, title, ln, body in cards:
            if any(cid.startswith(px + "-") for px in a.allow_prefix):
                continue
            n_cards += 1
            if cid in ids:
                problems.append({"where": f"{fn}:{ln}", "card": cid,
                                 "error": f"duplicate ID (first in {ids[cid]})"})
            else:
                ids[cid] = f"{fn}:{ln}"
            f = split_fields(body)
            meta.append((cid, title, fn, short(f.get("owner", "")), short(f.get("milestone", ""))))
            topic[cid] = (title + " " + f.get("goal", "")).lower()
            deps[cid] = sorted(set(REF_RE.findall(f.get("deps", ""))) - {cid})
            for e in lint_card(cid, body):
                item = {"where": f"{fn}:{ln}", "card": cid, "error": e}
                (warnings if fn in a.warn_only else problems).append(item)

    # dangling references, line-number refs, run-folder paths, old reply forms (whole files)
    for fn, full in texts.items():
        for i, line in enumerate(full.splitlines(), 1):
            if fn != "INDEX.md":
                m = LINE_REF_RE.search(line)
                if m:
                    problems.append({"where": f"{fn}:{i}", "card": "-",
                                     "error": f"line-number reference '{m.group(0)}': use a heading or a quoted anchor"})
                m = RUN_PATH_RE.search(line)
                if m and "project-pig-research:" not in line:
                    problems.append({"where": f"{fn}:{i}", "card": "-",
                                     "error": f"run-folder path '{m.group(0)}': use a game-repo path or cite "
                                              "'project-pig-research: architecture-docs/research/...'"})
                m = OLD_REPLY_RE.search(line)
                if m:
                    problems.append({"where": f"{fn}:{i}", "card": "-",
                                     "error": f"old reply form '{m.group(0)}': use '<id> ok | ok с замечаниями: … | "
                                              "нет: … | позже' and the needs-accept:S|O|C labels"})
            for ref in REF_RE.findall(line):
                if ref not in ids:
                    problems.append({"where": f"{fn}:{i}", "card": ref,
                                     "error": "reference to a card that does not exist"})

    # dependency cycles: every card ID named in a 'Зависимости' field is an edge (prose there counts too)
    for cyc in find_cycles(deps):
        problems.append({"where": ids.get(cyc[0], "-"), "card": cyc[0],
                         "error": "dependency cycle " + " -> ".join(cyc) + " (name only real prerequisites in 'Зависимости')"})

    n_issues = 0
    if a.issues:
        for fn in sorted(os.listdir(a.issues)):
            if fn.startswith("issue-") and fn.endswith(".md"):
                n_issues += 1
                for e in lint_issue(os.path.join(a.issues, fn)):
                    problems.append({"where": fn, "card": "-", "error": e})
        if n_issues == 0:
            problems.append({"where": a.issues, "card": "-", "error": "no issue-*.md templates"})

    cov_stats, cov_items = None, []
    if a.coverage:
        try:
            cov = json.load(open(a.coverage, encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"tool error: coverage: {exc}", file=sys.stderr)
            return 2
        items = cov["items"]
        cov_items = items
        cov_stats = {"items": len(items), "covered": 0}
        seen = set()
        for it in items:
            iid = it.get("id", "?")
            if iid in seen:
                problems.append({"where": "coverage", "card": iid, "error": "duplicate coverage item id"})
            seen.add(iid)
            cards = it.get("cards", [])
            if not cards:
                problems.append({"where": "coverage", "card": iid, "error": "review item has no card"})
                continue
            missing = [c for c in cards if c not in ids]
            for c in missing:
                problems.append({"where": "coverage", "card": iid,
                                 "error": f"card {c} listed for this item does not exist"})
            kws = [k.lower() for k in it.get("keywords", [])]
            if kws and not missing:
                about = [c for c in cards if any(k in topic.get(c, "") for k in kws)]
                if not about:
                    problems.append({"where": "coverage", "card": iid,
                                     "error": "discipline item: no listed card has one of the keywords "
                                              f"{it['keywords']} in its title or goal"})
                    continue
            if not missing:
                cov_stats["covered"] += 1

    if a.index:
        write_index(a.index, meta, cov_items)
    report = {"cards": n_cards, "card_ids": sorted(ids), "issue_templates": n_issues,
              "coverage": cov_stats, "problems": problems, "warnings": warnings,
              "warn_only_files": a.warn_only,
              "result": "PASS" if not problems else "FAIL"}
    if a.report:
        with open(a.report, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    for p in warnings:
        print(f"WARN {p['where']} [{p['card']}] {p['error']}")
    for p in problems:
        print(f"FAIL {p['where']} [{p['card']}] {p['error']}")
    cov_line = f", coverage {cov_stats['covered']}/{cov_stats['items']}" if cov_stats else ""
    print(f"{report['result']}: {n_cards} cards, {n_issues} issue templates{cov_line}, "
          f"{len(problems)} problems, {len(warnings)} warnings")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
