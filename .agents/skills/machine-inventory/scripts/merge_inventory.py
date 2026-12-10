#!/usr/bin/env python3
"""Дописать или заменить запись машины в docs/team/machines.yaml и поставить отметку на машине.

Запуск (из корня worktree pig-game-development; на Windows вместо python3 — py -3):
  bash machine-inventory.sh <метка> <S|O|C> | python3 merge_inventory.py --file docs/team/machines.yaml
  python3 merge_inventory.py --mark <метка> --pr <URL PR>   # отметка «опись на этой машине снята»
  python3 merge_inventory.py --check                        # код 0, если отметка есть, иначе 1

Без PyYAML. Список machines — ключ верхнего уровня, записи начинаются строкой «- label: ...».
Запись заканчивается перед следующей «- label:» или на первой строке без отступа,
которая не начинается с «- » (комментарий или другой ключ верхнего уровня; они сохраняются).
При повторной описи той же метки поля, которые заполнил человек, сохраняются.
Файл пишется в UTF-8 с переводами строк LF.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import argparse
import datetime as dt
import json
import os
import re
from pathlib import Path

HUMAN_FIELDS = ("at_or_below_reference_pc", "second_steam_account", "runner_candidate", "notes")
EMPTY_VALUES = (None, "", "null", "~", '""', "''")

# Значение поля: строка в двойных или одинарных кавычках (внутри может быть #) или голое значение до комментария.
VALUE = r"""(?:"(?:[^"\\\n]|\\.)*"|'(?:[^'\n]|'')*'|[^#\n]*?)"""
LABEL_RE = re.compile(
    r"""^(?P<indent>[ \t]*)- label:[ \t]*(?:"(?P<dq>[^"\n]*)"|'(?P<sq>[^'\n]*)'|(?P<bare>[^\s#"'][^#\n]*?))[ \t]*(?:#.*)?$"""
)
MACHINES_RE = re.compile(r"^machines:[ \t]*(?P<empty>\[[ \t]*\])?[ \t]*(?P<comment>#.*)?$")


def marker_path() -> Path:
    """Где лежит отметка «опись снята». Одна функция для --mark и --check."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return base / "pig-game" / "machine-inventory.json"


def normalize(text: str) -> str:
    """Убрать BOM, привести CRLF и CR к LF, закончить текст переводом строки."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    return text if text.endswith("\n") or not text else text + "\n"


def is_top_level_end(line: str) -> bool:
    """Строка без отступа, которая не начинается с «- »: конец записи."""
    return bool(line.strip()) and not line[0].isspace() and not line.startswith("- ")


def label_of(entry: str) -> str:
    for line in normalize(entry).splitlines():
        m = LABEL_RE.match(line)
        if m:
            label = next(g for g in (m.group("dq"), m.group("sq"), m.group("bare")) if g is not None)
            return label.strip()
    raise SystemExit("в записи нет строки - label:")


def split_item(lines: list[str]) -> tuple[list[str], list[str]]:
    """Разделить запись на содержимое и хвост (пустые строки и комментарии без отступа после неё)."""
    end = len(lines)
    for i, line in enumerate(lines[1:], start=1):
        if is_top_level_end(line):
            end = i
            break
    while end > 1 and not lines[end - 1].strip():
        end -= 1
    return lines[:end], lines[end:]


def split_entries(text: str) -> tuple[list[str], list[str], list[tuple[list[str], list[str]]], list[str]]:
    """Вернуть (строки до записей включая machines:, строки перед первой записью, записи, хвост файла).

    Каждая запись — пара (содержимое, разделитель после неё).
    """
    lines = normalize(text).splitlines(keepends=True)
    idx = next((i for i, line in enumerate(lines) if MACHINES_RE.match(line.rstrip("\n"))), None)
    if idx is None:
        raise SystemExit("в файле нет ключа machines: верхнего уровня")
    m = MACHINES_RE.match(lines[idx].rstrip("\n"))
    if m.group("empty") is not None:
        lines[idx] = "machines:" + (" " + m.group("comment") if m.group("comment") else "") + "\n"
    head = lines[: idx + 1]

    # Область списка: до первой строки без отступа, которая не «- », не комментарий и не пустая.
    region_end = len(lines)
    for i in range(idx + 1, len(lines)):
        line = lines[i]
        if is_top_level_end(line) and not line.startswith("#"):
            region_end = i
            break
    region, tail = lines[idx + 1 : region_end], lines[region_end:]

    starts = [i for i, line in enumerate(region) if LABEL_RE.match(line.rstrip("\n"))]
    if not starts:
        return head, region, [], tail
    pre = region[: starts[0]]
    items = [split_item(region[s:e]) for s, e in zip(starts, starts[1:] + [len(region)])]
    return head, pre, items, tail


def field_re(name: str) -> re.Pattern[str]:
    return re.compile(rf"^([ \t]+{re.escape(name)}:[ \t]*)({VALUE})([ \t]*(?:#.*)?)$", re.M)


def field(entry: str, name: str) -> str | None:
    m = field_re(name).search(entry)
    return m.group(2) if m else None


def keep_human_fields(new: str, old: str) -> str:
    """Перенести в новую запись заполненные человеком поля вместе с его комментарием."""
    for name in HUMAN_FIELDS:
        old_m = field_re(name).search(old)
        if not old_m or old_m.group(2) in EMPTY_VALUES:
            continue
        old_val, old_comment = old_m.group(2), old_m.group(3)
        new = field_re(name).sub(
            lambda m: m.group(1) + old_val + (old_comment if old_comment.strip() else m.group(3)),
            new,
            count=1,
        )
        if old_val.strip()[:1] in ("|", ">"):
            new = _carry_block(new, old, name)
    return new


def _block_lines(text: str, name: str) -> tuple[int, list[str], list[str]]:
    """Найти строку поля и строки продолжения блочного скаляра (отступ больше, чем у поля)."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if re.match(rf"^\s+{re.escape(name)}:", line):
            ind = len(line) - len(line.lstrip(" "))
            j = i + 1
            while j < len(lines) and (lines[j].strip() == "" or len(lines[j]) - len(lines[j].lstrip(" ")) > ind):
                j += 1
            while j > i + 1 and lines[j - 1].strip() == "":
                j -= 1
            return i, lines[i + 1 : j], lines
    return -1, [], lines


def _carry_block(new: str, old: str, name: str) -> str:
    """Перенести многострочное значение (`notes: |`) из старой записи в новую."""
    _, block, _ = _block_lines(old, name)
    i, cur, lines = _block_lines(new, name)
    if i < 0:
        return new
    return "\n".join(lines[: i + 1] + block + lines[i + 1 + len(cur) :])


def indent_of(entry: str) -> str:
    for line in entry.splitlines():
        m = LABEL_RE.match(line)
        if m:
            return m.group("indent")
    return ""


def reindent(entry: str, indent: str) -> str:
    """Сдвинуть запись так, чтобы «- label:» стояла с тем же отступом, что и записи в файле."""
    cur = indent_of(entry)
    if cur == indent:
        return entry
    out = []
    for line in entry.splitlines(keepends=True):
        if line.startswith(cur):
            line = line[len(cur) :]
        out.append(indent + line if line.strip() else line)
    return "".join(out)


def merge(text: str, entry: str) -> str:
    entry = normalize(entry).rstrip("\n") + "\n"
    head, pre, items, tail = split_entries(text)
    label = label_of(entry)
    entry = reindent(entry, indent_of(items[0][0][0]) if items else "")
    out_items, replaced = [], False
    for content, sep in items:
        old = "".join(content)
        if label_of(old) == label:
            out_items.append((keep_human_fields(entry, old), sep))
            replaced = True
        else:
            out_items.append((old, sep))
    if not replaced:
        if out_items:
            last_content, last_sep = out_items[-1]
            out_items[-1] = (last_content, [])
            out_items.append((entry, last_sep))
        else:
            # Пустой список: запись сразу после machines:, строки за ним остаются после неё.
            return "".join(head) + entry + "".join(pre) + "".join(tail)
    body = "".join(content + "".join(sep) for content, sep in out_items)
    return "".join(head) + "".join(pre) + body + "".join(tail)


def use_utf8_streams() -> None:
    """stdin читаем как UTF-8, stdout и stderr пишем в UTF-8: на Windows кодировка консоли бывает cp1252 или cp866."""
    for stream, kwargs in ((sys.stdin, {}), (sys.stdout, {"errors": "backslashreplace"}), (sys.stderr, {"errors": "backslashreplace"})):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", **kwargs)
            except (ValueError, OSError):
                pass


def main() -> int:
    use_utf8_streams()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", type=Path, help="docs/team/machines.yaml")
    ap.add_argument("--mark", metavar="LABEL", help="записать отметку, что опись этой машины снята")
    ap.add_argument("--pr", metavar="URL", help="с --mark: ссылка на PR с описью, сохраняется в отметке")
    ap.add_argument("--check", action="store_true", help="есть ли отметка на этой машине")
    args = ap.parse_args()

    marker = marker_path()
    if args.check:
        if marker.exists():
            print(marker.read_text(encoding="utf-8").strip())
            return 0
        print(f"no marker: {marker}")
        return 1
    if args.mark:
        record = {"label": args.mark, "collected_on": dt.date.today().isoformat()}
        if args.pr:
            record["pr"] = args.pr
        marker.parent.mkdir(parents=True, exist_ok=True)
        with marker.open("w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(marker)
        return 0
    if args.pr:
        ap.error("--pr используется только вместе с --mark")
    if not args.file:
        ap.error("нужен --file, --mark или --check")
    entry = sys.stdin.read()
    if not entry.strip():
        ap.error("на stdin нет записи от machine-inventory.sh/.ps1")
    text = args.file.read_text(encoding="utf-8")
    merged = merge(text, entry)
    with args.file.open("w", encoding="utf-8", newline="\n") as f:
        f.write(merged)
    print(f"{label_of(entry)} -> {args.file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
