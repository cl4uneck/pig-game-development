#!/usr/bin/env python3
"""Дописать или заменить запись машины в docs/team/machines.yaml и поставить отметку на машине.

Запуск:
  bash machine-inventory.sh <метка> <S|L|C> | python3 merge_inventory.py --file docs/team/machines.yaml
  python3 merge_inventory.py --mark <метка>      # отметка «опись на этой машине снята»
  python3 merge_inventory.py --check             # код 0, если отметка есть, иначе 1

Без PyYAML: записи списка machines начинаются строкой «- label: "..."» в начале строки.
При повторной описи той же метки поля, которые заполнил человек, сохраняются.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

HUMAN_FIELDS = ("at_or_below_reference_pc", "second_steam_account", "runner_candidate", "notes")
LABEL_RE = re.compile(r'^- label:\s*"?([^"\n]+)"?\s*$', re.M)


def marker_path() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return base / "pig-game" / "machine-inventory.json"


def split_entries(text: str) -> tuple[str, list[str]]:
    """Вернуть (всё до первой записи machines, список записей)."""
    idx = text.find("\nmachines:")
    if idx < 0:
        raise SystemExit("в файле нет ключа machines:")
    head_end = text.index("\n", idx + 1) + 1
    head, body = text[:head_end], text[head_end:]
    starts = [m.start() for m in LABEL_RE.finditer(body)]
    if not starts:
        return head + body, []
    head += body[: starts[0]]
    entries = [body[s:e] for s, e in zip(starts, starts[1:] + [len(body)])]
    return head, entries


def label_of(entry: str) -> str:
    m = LABEL_RE.search(entry)
    if not m:
        raise SystemExit("в записи нет строки - label:")
    return m.group(1).strip()


def field(entry: str, name: str) -> str | None:
    m = re.search(rf"^\s+{name}:\s*(.*?)\s*(#.*)?$", entry, re.M)
    return m.group(1) if m else None


def keep_human_fields(new: str, old: str) -> str:
    for name in HUMAN_FIELDS:
        old_val = field(old, name)
        if old_val in (None, "null", '""'):
            continue
        new = re.sub(rf"^(\s+{name}:\s*)(.*?)(\s*#.*)?$", lambda m: m.group(1) + old_val + (m.group(3) or ""), new, count=1, flags=re.M)
    return new


def merge(text: str, entry: str) -> str:
    entry = entry.rstrip("\n") + "\n"
    head, entries = split_entries(text)
    label = label_of(entry)
    out, replaced = [], False
    for e in entries:
        if label_of(e) == label:
            out.append(keep_human_fields(entry, e))
            replaced = True
        else:
            out.append(e if e.endswith("\n") else e + "\n")
    if not replaced:
        out.append(entry)
    return head + "".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", type=Path, help="docs/team/machines.yaml")
    ap.add_argument("--mark", metavar="LABEL", help="записать отметку, что опись этой машины снята")
    ap.add_argument("--check", action="store_true", help="есть ли отметка на этой машине")
    args = ap.parse_args()

    if args.check:
        p = marker_path()
        if p.exists():
            print(p.read_text(encoding="utf-8").strip())
            return 0
        print(f"нет отметки: {p}")
        return 1
    if args.mark:
        p = marker_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"label": args.mark, "collected_on": dt.date.today().isoformat()}, ensure_ascii=False) + "\n", encoding="utf-8")
        print(p)
        return 0
    if not args.file:
        ap.error("нужен --file, --mark или --check")
    entry = sys.stdin.read()
    if not entry.strip():
        ap.error("на stdin нет записи от machine-inventory.sh/.ps1")
    text = args.file.read_text(encoding="utf-8")
    args.file.write_text(merge(text, entry), encoding="utf-8")
    print(f"{label_of(entry)} → {args.file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
