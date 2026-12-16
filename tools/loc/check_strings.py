#!/usr/bin/env python3
"""check_strings.py - gate for localization CSVs (content/loc/<table>.csv), stdlib only.

  python3 tools/loc/check_strings.py content/loc [--actions content/input/actions.json]
        [--glossary content/glossary.csv] [--baseline-ref origin/main | --baseline DIR]
        [--pseudo-out DIR] [--out report.json] [--strict] [--require-accepted]

One gate for the string tables (wf3 fix-tools-b, 2026-12-09): the four rules of the localization skill's
draft lint_strings.py (glossary, origin, table prefix, legal-locked) now live here; lint_strings.py is gone.
CSV format: UTF-8 without BOM, RFC 4180, header row. Required columns: key, context, max_chars, en, ru,
origin_en, origin_ru, status. Optional: slot, en_one, en_other, ru_one, ru_few, ru_many, ru_other, source_ref, notes.
Compatibility: strings.csv (ADR-003 §4 / ADR-007 shared table) also accepts the core header
(key, context, en, ru, ...) without max_chars/origin_en/origin_ru/status and allows cross-domain keys (e.g. breed.*).
A directory argument means every *.csv in it (glossary.csv and *.pseudo.csv excluded).
Key: <table>.<area>.<name>, table = the CSV file name (ui.csv -> ui.*).
origin_en/origin_ru: human, ai_draft, ai_translated, ai_edited_by_human (AI disclosure, NR-09).
status: draft, review, accepted (one enum for every tool and card).
Glossary: CSV term,ru,en,forbidden_ru,forbidden_en,notes; forbidden variants split by '|'.
Legal-locked: a protected baseline row cannot disappear. A change to protected text or removal of
the mark requires 'legal-approved:O' in notes. This only raises legal_approval_claimed instead of an
import error. CI blocks the claim until O's personal sign-off can be verified (PROD-L2).
Compare against --baseline-ref (git) or --baseline DIR.
A row is a plural row when any *_one/_few/_many/_other column is filled; then en_one, en_other, ru_one, ru_few,
ru_many are required (CLDR: ru one/few/many/other, en one/other) and the base en/ru may be empty.

Errors (exit 1):
  bom, missing_column, bad_key, duplicate_key, missing_en, missing_ru, bad_max_chars, over_max_chars,
  placeholder_mismatch, input_token_mismatch, bad_input_token, unknown_input_action, plural_missing_form,
  plural_count_missing, literal_key_name, bad_status, not_accepted (--require-accepted),
  key_table_mismatch, bad_origin, glossary_forbidden, legal_locked_changed, legal_locked_removed, bad_glossary,
  no_baseline (--baseline-ref cannot be read)
  bad_input_token also covers tokens that never become a placeholder: a truncated `{input:ui_submit`,
  a stray `}`, a typo such as `{Input:ui_submit}` or `{input:ui submit}`. Each damaged form gets its own
  finding with the key, the column and the line, even when en and ru repeat the same defect.
Warnings (exit 0 unless --strict):
  legal_approval_claimed, no_glossary (the --glossary file does not exist yet),
  missing_context, plural_missing_other (ru_other is used for fractions such as 0,5), pseudo_over_max,
  plural_forms_identical (ru one/few/many equal: fine for units like 'кг', suspicious elsewhere)
Length: placeholders count as --ph-len characters (default 4), {input:...} tokens as 2 (a button glyph).
Pseudo-locale: for every row the source text (en forms) gets accents, brackets and padding to >= +40% length;
placeholders stay unchanged. Written as <table>.pseudo.csv (key, form, pseudo) when --pseudo-out is given.

Exit codes: 0 no errors, 1 errors found (or warnings with --strict), 2 usage or I/O error
(a missing file given to --actions is an error, never a silent skip of the action checks).
"""
import argparse
import csv
import io
import json
import math
import os
import re
import subprocess
import sys
from collections import Counter

VERSION = "0.2.1"
REQUIRED = ("key", "context", "max_chars", "en", "ru", "origin_en", "origin_ru", "status")
LEGACY_STRINGS_REQUIRED = ("key", "context", "en", "ru")
EXTENDED_META = ("max_chars", "origin_en", "origin_ru", "status")
ORIGINS = {"human", "ai_draft", "ai_translated", "ai_edited_by_human"}
LANG_COLS = ("en", "ru") + ("en_one", "en_other", "ru_one", "ru_few", "ru_many", "ru_other")
PLURAL_COLS = ("en_one", "en_other", "ru_one", "ru_few", "ru_many", "ru_other")
PLURAL_REQUIRED = ("en_one", "en_other", "ru_one", "ru_few", "ru_many")
STATUS = {"draft", "review", "accepted"}
KEY_RE = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+){2,}$")
PH_RE = re.compile(r"\{[^{}]+\}")
INPUT_RE = re.compile(r"^\{input:([^{}]*)\}$")
INPUT_PREFIX_RE = re.compile(r"^\{\s*input(?=[:_\s}]|$)", re.IGNORECASE)
BRACE_SCAN_RE = re.compile(r"\{[^{}]*\}|[{}]")
ACTION_RE = re.compile(r"^[a-z][a-z0-9_]*$")
# Literal key or button names a player would see. Must be {input:<action>} tokens instead.
ALWAYS_BAD = r"LMB|RMB|MMB|WASD|Spacebar|Ctrl|Esc|ЛКМ|ПКМ|RT|LT|RB|LB|L1|R1|L2|R2"
VERB = r"(?:[Pp]ress|[Hh]old|[Tt]ap|[Cc]lick|[Нн]ажми(?:те)?|[Уу]держивай(?:те)?|[Кк]лавиш[аеуи]?|[Кк]нопк[аеуи])"
LITERAL_RES = [
    re.compile(r"(?<![\w{:])(?:%s)(?![\w}])" % ALWAYS_BAD),
    re.compile(r"%s\s+[«\"'\[(]?([A-ZА-Я0-9]|F\d{1,2}|Shift|Alt|Tab|Enter|Space|Пробел[а]?)[»\"'\])]?(?!\w)" % VERB),
    re.compile(r"\[[A-Z]\]"),
    re.compile(r"\b(?:the\s+)?[ABXY]\s+button\b"),
]
ACCENTS = str.maketrans("aceinorsuyzACEINORSUYZ", "åçéîñöŕšüýžÅÇÉÎÑÖŔŠÜÝŽ")


def placeholders(text):
    return [m.group(0) for m in PH_RE.finditer(text or "")]


def broken_input_tokens(text):
    """Yield (token, reason) for damaged input tokens that PH_RE cannot see.

    PH_RE only finds completed brace groups, so a truncated `{input:ui_submit` or a stray `}`
    leaves no placeholder at all; a typo such as `{Input:ui_submit}` does not match INPUT_RE.
    """
    s = text or ""
    for m in BRACE_SCAN_RE.finditer(s):
        token = m.group(0)
        if token == "{":
            frag = s[m.start():m.start() + 32]
            nxt = re.search(r"[{}]", frag[1:])
            if nxt:
                frag = frag[:1 + nxt.start()]
            frag = frag.rstrip()
            if INPUT_PREFIX_RE.match(frag):
                yield frag, "unclosed input token"
        elif token == "}":
            yield token, "stray '}'"
        elif INPUT_PREFIX_RE.match(token):
            if m.start() > 0 and s[m.start() - 1] == "{":
                yield "{" + token, "extra opening brace before input token"
            elif not INPUT_RE.match(token):
                yield token, "bad input token syntax"


def visible_len(text, ph_len):
    n = len(text)
    for p in placeholders(text):
        n += (2 if INPUT_RE.match(p) else ph_len) - len(p)
    return n


def pseudo(text):
    """Accent letters, keep placeholders, pad to >= 140% of the source length, wrap in ⟦ ⟧."""
    body, pos = [], 0
    for m in PH_RE.finditer(text):
        body.append(text[pos:m.start()].translate(ACCENTS))
        body.append(m.group(0))
        pos = m.end()
    body.append(text[pos:].translate(ACCENTS))
    s = "".join(body)
    pad = max(0, math.ceil(len(text) * 1.4) - len(s) - 2)
    return "⟦" + s + "·" * pad + "⟧"


class Report:
    def __init__(self):
        self.findings = []

    def add(self, sev, code, file, line, key, column, msg):
        self.findings.append({"severity": sev, "code": code, "file": file, "line": line, "key": key,
                              "column": column, "message": msg})


def load_actions(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("actions", [])
    return {a["id"] if isinstance(a, dict) else a for a in data}


def load_glossary(path):
    rules = []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rd = csv.DictReader(fh)
        if not {"term", "forbidden_ru", "forbidden_en"} <= set(rd.fieldnames or []):
            raise ValueError("glossary needs columns term, ru, en, forbidden_ru, forbidden_en")
        for row in rd:
            for lang in ("ru", "en"):
                for bad in filter(None, (x.strip() for x in (row.get("forbidden_" + lang) or "").split("|"))):
                    rules.append((lang, bad, (row.get(lang) or "").strip(), row.get("term") or ""))
    return rules


def read_rows(text):
    return list(csv.DictReader(io.StringIO(text, newline="")))


def is_legacy_strings(table, cols):
    return table == "strings" and not any(c in cols for c in EXTENDED_META)


def baseline_from_ref(dirs, ref):
    """Read every baseline table or fail the whole comparison, never a partial one."""
    base = {}
    for d in sorted({os.path.realpath(path) for path in dirs}):
        def git(*args):
            return subprocess.check_output(["git", "-C", d, *args], stderr=subprocess.PIPE).decode("utf-8")

        sha = git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").strip()
        prefix = git("rev-parse", "--show-prefix").rstrip("\n")
        tree = f"{sha}:{prefix}"
        # Address the tree itself: a missing directory must not look like zero matches.
        names = git("ls-tree", "-z", "--name-only", "--full-tree", tree)
        for fn in names.split("\0"):
            if not fn.endswith(".csv") or fn == "glossary.csv" or fn.endswith(".pseudo.csv"):
                continue
            try:
                text = git("show", tree + fn).removeprefix("\ufeff")
                reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
                cols = reader.fieldnames or []
                req = LEGACY_STRINGS_REQUIRED if is_legacy_strings(fn[:-4], cols) else REQUIRED
                if len(set(cols)) != len(cols) or not set(req).issubset(cols):
                    raise ValueError("invalid CSV header")
                for row in reader:
                    key = (row.get("key") or "").strip()
                    if not key or key in base or None in row or None in row.values():
                        raise ValueError(f"invalid row or duplicate key at line {reader.line_num}")
                    base[key] = (fn, row)
            except (ValueError, csv.Error) as exc:
                raise ValueError(f"{prefix}{fn}: {exc}") from exc
    return base


def baseline_from_dir(d):
    base = {}
    for fn in sorted(os.listdir(d)):
        if fn.endswith(".csv") and fn != "glossary.csv" and not fn.endswith(".pseudo.csv"):
            with open(os.path.join(d, fn), encoding="utf-8-sig") as fh:
                for r in read_rows(fh.read()):
                    base[(r.get("key") or "").strip()] = (fn, r)
    return base


def check_file(path, rep, seen_keys, actions, ph_len, require_accepted, pseudo_rows, stats, glossary=None,
               baseline=None, current=None):
    raw = open(path, "rb").read()
    if raw.startswith(b"\xef\xbb\xbf"):
        rep.add("error", "bom", path, 1, None, None, "UTF-8 BOM found; save as UTF-8 without BOM")
        raw = raw[3:]
    text = raw.decode("utf-8")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    cols = reader.fieldnames or []
    table = os.path.basename(path)[:-4]
    legacy_strings = is_legacy_strings(table, cols)
    req = LEGACY_STRINGS_REQUIRED if legacy_strings else REQUIRED
    missing = [c for c in req if c not in cols]
    if missing:
        rep.add("error", "missing_column", path, 1, None, None, "missing columns: %s" % ", ".join(missing))
        return
    for row in reader:
        line = reader.line_num
        key = (row.get("key") or "").strip()
        g = lambda c: (row.get(c) or "")  # noqa: E731
        stats["rows"] += 1
        if not KEY_RE.match(key):
            rep.add("error", "bad_key", path, line, key, "key", "key must match %s" % KEY_RE.pattern)
        if key in seen_keys:
            rep.add("error", "duplicate_key", path, line, key, "key", "already defined at %s" % seen_keys[key])
        else:
            seen_keys[key] = "%s:%d" % (os.path.basename(path), line)
        if not g("context").strip():
            rep.add("warning", "missing_context", path, line, key, "context", "context helps translators and the reviewer")
        st = g("status").strip()
        if "status" in cols:
            if st and st not in STATUS:
                rep.add("error", "bad_status", path, line, key, "status", "status must be one of %s" % sorted(STATUS))
            if not st:
                rep.add("error", "bad_status", path, line, key, "status", "status is empty; use one of %s" % sorted(STATUS))
        if table != "strings" and KEY_RE.match(key) and key.split(".")[0] != table:
            rep.add("error", "key_table_mismatch", path, line, key, "key", "key must start with the table name '%s.'" % table)
        if not legacy_strings:
            for oc in ("origin_en", "origin_ru"):
                if g(oc).strip() not in ORIGINS:
                    rep.add("error", "bad_origin", path, line, key, oc, "%s must be one of %s (AI disclosure, NR-09)" % (oc, sorted(ORIGINS)))
        notes = g("notes")
        if current is not None:
            current[key] = notes
        if baseline is not None and key in baseline:
            old = baseline[key][1]
            locked = "legal-locked" in (old.get("notes") or "") or "legal-locked" in notes
            changed = any((old.get(c) or "") != g(c) for c in LANG_COLS) or ("legal-locked" in (old.get("notes") or "") and "legal-locked" not in notes)
            if locked and changed:
                if "legal-approved:O" in notes:
                    rep.add("warning", "legal_approval_claimed", path, line, key, "notes",
                            "legal-locked row changed with 'legal-approved:O': the PR needs acceptance by O")
                else:
                    rep.add("error", "legal_locked_changed", path, line, key, "notes",
                            "legal-locked text or mark changed without 'legal-approved:O' (PROD-L2)")
        for lang, bad, good, term in glossary or []:
            for c in LANG_COLS:
                v = g(c) if c in cols else ""
                if c.startswith(lang) and v and re.search(r"(?<!\w)" + re.escape(bad) + r"(?!\w)", v, re.IGNORECASE):
                    rep.add("error", "glossary_forbidden", path, line, key, c,
                            "glossary: '%s' is forbidden in %s, use '%s' (%s)" % (bad, lang, good, term))
                    break
        if require_accepted and st != "accepted":
            rep.add("error", "not_accepted", path, line, key, "status", "build mode: only accepted strings ship")
        mc_raw = g("max_chars").strip()
        max_chars = None
        if mc_raw:
            if mc_raw.isdigit() and int(mc_raw) > 0:
                max_chars = int(mc_raw)
            else:
                rep.add("error", "bad_max_chars", path, line, key, "max_chars", "max_chars must be a positive integer or empty")
        plural = any(g(c).strip() for c in PLURAL_COLS if c in cols)
        if plural:
            stats["plural_rows"] += 1
            forms = {c: g(c) for c in PLURAL_COLS if c in cols}
            for c in PLURAL_REQUIRED:
                if not forms.get(c, "").strip():
                    rep.add("error", "plural_missing_form", path, line, key, c, "plural row needs %s" % c)
            if not forms.get("ru_other", "").strip():
                rep.add("warning", "plural_missing_other", path, line, key, "ru_other", "ru_other is used for fractions (0,5 кг)")
            for c in ("ru_one", "ru_few", "ru_many", "en_other"):
                if forms.get(c, "").strip() and "{n}" not in forms[c]:
                    rep.add("error", "plural_count_missing", path, line, key, c,
                            "%s must contain {n} (ru one also covers 21, 31, ...)" % c)
            ruf = [forms.get(c, "").strip() for c in ("ru_one", "ru_few", "ru_many")]
            if all(ruf) and len(set(ruf)) == 1:
                rep.add("warning", "plural_forms_identical", path, line, key, "ru_one", "ru one/few/many are identical: copy-paste?")
            texts = {c: v for c, v in forms.items() if v.strip()}
            en_ok = forms.get("en_one", "").strip() or forms.get("en_other", "").strip()
            ru_ok = forms.get("ru_one", "").strip() or forms.get("ru_many", "").strip()
        else:
            texts = {c: g(c) for c in ("en", "ru") if g(c).strip()}
            en_ok, ru_ok = g("en").strip(), g("ru").strip()
        if en_ok:
            stats["en"] += 1
        else:
            rep.add("error", "missing_en", path, line, key, "en", "no English text")
        if ru_ok:
            stats["ru"] += 1
        else:
            rep.add("error", "missing_ru", path, line, key, "ru", "no Russian text")
        # placeholders: non-count placeholders identical in every filled form of both languages
        ref_col, ref = None, None
        for c, v in texts.items():
            for token, why in broken_input_tokens(v):
                rep.add("error", "bad_input_token", path, line, key, c, "%s: %r" % (why, token))
            phs = placeholders(v)
            for p in phs:
                mi = INPUT_RE.match(p)
                if mi:
                    if not ACTION_RE.match(mi.group(1)):
                        rep.add("error", "bad_input_token", path, line, key, c, "bad input token %s" % p)
                    elif actions is not None and mi.group(1) not in actions:
                        rep.add("error", "unknown_input_action", path, line, key, c, "%s is not in the actions list" % p)
            norm = Counter(p for p in phs if not (plural and p == "{n}"))
            if ref is None:
                ref_col, ref = c, norm
            elif norm != ref:
                inp = lambda cnt: Counter({k: v for k, v in cnt.items() if k.startswith("{input:")})  # noqa: E731
                code = "input_token_mismatch" if inp(norm) != inp(ref) else "placeholder_mismatch"
                rep.add("error", code, path, line, key, c, "%s has %s, %s has %s" % (c, sorted(norm.elements()), ref_col, sorted(ref.elements())))
            for rx in LITERAL_RES:
                m = rx.search(PH_RE.sub(" ", v))
                if m:
                    rep.add("error", "literal_key_name", path, line, key, c,
                            "literal key/button name %r: use {input:<action>} so the glyph matches the device" % m.group(0))
                    break
            if max_chars is not None:
                vl = visible_len(v, ph_len)
                if vl > max_chars:
                    rep.add("error", "over_max_chars", path, line, key, c, "%d > max_chars %d" % (vl, max_chars))
        for c, v in texts.items():
            if c.startswith("en"):
                ps = pseudo(v)
                pseudo_rows.append({"key": key, "form": c, "pseudo": ps})
                if max_chars is not None and visible_len(ps, ph_len) > max_chars:
                    rep.add("warning", "pseudo_over_max", path, line, key, c,
                            "pseudo %d > max_chars %d: check the layout under pseudo-locale" % (visible_len(ps, ph_len), max_chars))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="+", help="CSV files or directories with *.csv")
    ap.add_argument("--actions", help="JSON list of input action ids (or {actions:[...]}) for {input:<action>} tokens")
    ap.add_argument("--glossary", help="content/glossary.csv; a missing file is the warning no_glossary")
    ap.add_argument("--baseline-ref", help="git ref (gate: {base}) whose tables are the legal-locked baseline")
    ap.add_argument("--baseline", help="directory with the baseline tables (tests and offline use)")
    ap.add_argument("--pseudo-out", help="directory for <table>.pseudo.csv")
    ap.add_argument("--out", help="write the JSON report here as well as to stdout")
    ap.add_argument("--ph-len", type=int, default=4, help="visible length of one placeholder (default 4)")
    ap.add_argument("--strict", action="store_true", help="warnings fail too")
    ap.add_argument("--require-accepted", action="store_true", help="build mode: every row must have status=accepted")
    ap.add_argument("--version", action="version", version=VERSION)
    a = ap.parse_args()

    files, dirs = [], set()
    for p in a.csv:
        if os.path.isdir(p):
            files += sorted(os.path.join(p, n) for n in os.listdir(p)
                            if n.endswith(".csv") and not n.endswith(".pseudo.csv") and n != "glossary.csv")
            dirs.add(p)
        elif os.path.isfile(p):
            files.append(p)
            dirs.add(os.path.dirname(os.path.abspath(p)))
        else:
            print(json.dumps({"tool": "check_strings", "error": "not found: %s" % p}))
            return 2
    actions = None
    if a.actions:
        if os.path.isfile(a.actions):
            try:
                actions = load_actions(a.actions)
            except (OSError, ValueError, KeyError, TypeError) as e:
                print(json.dumps({"tool": "check_strings", "error": "bad actions file: %s" % e}))
                return 2
        else:
            print(json.dumps({"tool": "check_strings", "error": "actions file not found: %s" % a.actions}))
            return 2
    rep, seen = Report(), {}
    glossary = None
    if a.glossary:
        if os.path.isfile(a.glossary):
            try:
                glossary = load_glossary(a.glossary)
            except (OSError, ValueError, csv.Error) as e:
                rep.add("error", "bad_glossary", a.glossary, 1, None, None, str(e))
        else:
            rep.add("warning", "no_glossary", a.glossary, None, None, None, "glossary file not found: glossary rules not checked")
    baseline = None
    if a.baseline:
        baseline = baseline_from_dir(a.baseline)
    elif a.baseline_ref is not None:
        try:
            baseline = baseline_from_ref(dirs, a.baseline_ref)
        except (OSError, subprocess.CalledProcessError, ValueError, csv.Error) as exc:
            rep.add("error", "no_baseline", None, None, None, None,
                    f"cannot read baseline ref {a.baseline_ref!r}: {exc}")
    current = {}
    stats_all = {"rows": 0, "plural_rows": 0, "en": 0, "ru": 0}
    per_file = []
    try:
        for f in files:
            st = {"rows": 0, "plural_rows": 0, "en": 0, "ru": 0}
            prow = []
            check_file(f, rep, seen, actions, a.ph_len, a.require_accepted, prow, st, glossary, baseline, current)
            for k in stats_all:
                stats_all[k] += st[k]
            per_file.append({"file": f, **st})
            if a.pseudo_out:
                os.makedirs(a.pseudo_out, exist_ok=True)
                outp = os.path.join(a.pseudo_out, os.path.basename(f)[:-4] + ".pseudo.csv")
                with open(outp, "w", encoding="utf-8", newline="") as fh:
                    w = csv.DictWriter(fh, fieldnames=["key", "form", "pseudo"])
                    w.writeheader()
                    w.writerows(prow)
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        print(json.dumps({"tool": "check_strings", "error": "%s: %s" % (type(e).__name__, e)}))
        return 2
    if baseline is not None:
        for key, (fn, old) in sorted(baseline.items()):
            if "legal-locked" in (old.get("notes") or "") and key not in current:
                rep.add("error", "legal_locked_removed", fn, None, key, "key", "legal-locked row was removed (PROD-L2)")
    errors = [x for x in rep.findings if x["severity"] == "error"]
    warnings = [x for x in rep.findings if x["severity"] == "warning"]
    rows = stats_all["rows"] or 1
    result = {
        "tool": "check_strings", "version": VERSION,
        "status": "fail" if errors or (a.strict and warnings) else "pass",
        "summary": {"files": len(files), "rows": stats_all["rows"], "plural_rows": stats_all["plural_rows"],
                    "errors": len(errors), "warnings": len(warnings),
                    "coverage": {"en": round(stats_all["en"] / rows, 4), "ru": round(stats_all["ru"] / rows, 4)},
                    "codes": dict(Counter(x["code"] for x in rep.findings))},
        "files": per_file, "pseudo_out": a.pseudo_out, "findings": rep.findings,
    }
    js = json.dumps(result, ensure_ascii=False, indent=2)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(js + "\n")
    print(js)
    return 1 if result["status"] == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())
