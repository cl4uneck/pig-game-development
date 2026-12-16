#!/usr/bin/env python3
"""Render a research run's checkpoints into one Markdown report.

Each checkpoint is <run>/checkpoints/<item>.<step>.json, written by the agent
that produced it: {"item": "...", "step": "research|verify", "title": "...", "result": {...}}.
Items are grouped by <item>, steps in the order research, verify, anything else.

  python3 -I checkpoints_to_md.py <run-dir> <out.md> [--title "..."] [--note "..."]
"""
import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import glob
import importlib.util
import json
import os

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("j2m", os.path.join(here, "json2md.py"))
j2m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(j2m)

ORDER = {"research": 0, "verify": 1}
NAMES = {"research": "Исследование", "verify": "Проверка фактчекером"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("out")
    ap.add_argument("--title", default="Результаты исследования")
    ap.add_argument("--note", default="Текст на английском, как его вернули агенты. Пункты без проверки считаются непроверенными.")
    a = ap.parse_args()
    items = {}
    for p in sorted(glob.glob(os.path.join(a.run, "checkpoints", "*.json"))):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception as e:
            print(f"skip {p}: {e}")
            continue
        base = os.path.basename(p)[:-5]
        item, _, step = base.partition(".")
        items.setdefault(d.get("item", item), []).append((d.get("step", step or "result"), d))
    body = [f"# {a.title}", "", f"> {a.note}", ""]
    for item, steps in items.items():
        steps.sort(key=lambda s: ORDER.get(s[0], 9))
        title = next((d.get("title") for _, d in steps if d.get("title")), "")
        body += [f"## {item}. {title}".rstrip(". "), ""]
        names = [s for s, _ in steps]
        if "verify" not in names:
            body += ["_Проверка фактчекером не выполнялась._", ""]
        for step, d in steps:
            body += [f"### {NAMES.get(step, step)}", "", j2m.render(d.get("result", d), "", 4), ""]
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(body))
    print(f"wrote {a.out}: {len(items)} items")


if __name__ == "__main__":
    main()
