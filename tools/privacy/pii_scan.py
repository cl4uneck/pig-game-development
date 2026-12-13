#!/usr/bin/env python3
"""Локальный скан экспорта журнала (JSONL) на PII и секреты.

Правила: docs/legal/data-handling.md, раздел «PII-скан экспорта 2.17».
Разбирает JSONL, проверяет распарсенные значения и ключи (в том числе вложенные
и экранированные строки) и имя файла. Отчёт содержит только классы, счётчики и
номера строк; найденные значения в отчёт и в вывод не попадают.

Коды возврата: 0 - чисто, 1 - найдены совпадения, 2 - скан невозможен
(нечитаемый или пустой JSONL, нет списка меток, ошибка записи отчёта).
"""
import argparse
import ipaddress
import json
import re
import sys
from urllib.parse import unquote

CLASSES = (
    "network_name", "steam_id", "email", "phone", "user_path",
    "ipv4", "ipv6", "ip_port", "url", "token", "login_code",
)
MAX_DEPTH = 16
SHA_KEYS = {"gameVersion"}

RE_STEAM = re.compile(
    r"(?<!\d)7656119\d{10}(?!\d)|\bSTEAM_[0-5]:[01]:\d+\b|\[[A-Za-z]:\d+:\d+(?::\d+)?\]")
RE_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
RE_PHONE = re.compile(
    r"(?<![\w.+])(?:\+\d[\d\s().\-]{6,}\d|\(?\d{2,4}\)?[\s.\-]\d{3}[\s.\-]\d{2,4}(?:[\s.\-]\d{2,4})?)(?![\w])")
RE_PATH = re.compile(r"(?i)(?:/Users/|/home/|\b[A-Z]:[\\/]+Users[\\/]+)\S*")
RE_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d])")
RE_V6CAND = re.compile(r"(?<![0-9A-Fa-f:.])[0-9A-Fa-f:.]{2,}(?![0-9A-Fa-f:])")
RE_V4PORT = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}:\d{1,5}(?!\d)")
RE_V6PORT = re.compile(r"\[[0-9A-Fa-f:.]+\]:\d{1,5}")
RE_URL = re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://\S+|\bwww\.[a-z0-9\-]+\.\S+")
RE_TOKEN = re.compile(
    r"\beyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}(?:\.[A-Za-z0-9_\-]*)?"
    r"|(?i:\b(?:bearer|basic)\s+[A-Za-z0-9._~+/\-]{8,}=*)"
    r"|\b(?:ghp|gho|ghs|github_pat|xox[abprs]|sk|AKIA)[_\-]?[A-Za-z0-9_\-]{12,}"
    r"|(?i:\b(?:access[_-]?token|auth[_-]?token|api[_-]?key|secret|password|passwd|authorization|signature)\b\s*[:=]\s*\S+)")
RE_LONG = re.compile(r"[A-Za-z0-9_\-+/=]{32,}")
RE_CODE = re.compile(
    r"(?i)\b(?:lobby[-_ ]?key|join[-_ ]?code|invite[-_ ]?code|login[-_ ]?code|"
    r"auth[-_ ]?code|код\s+входа|код\s+приглашения)\b\s*[:=]?\s*\S+")
RE_CODE_KEY = re.compile(r"(?i)^(?:lobby[-_]?key|join[-_]?code|invite[-_]?code|login[-_]?code|auth[-_]?code)$")
RE_SECRET_KEY = re.compile(r"(?i)^(?:token|access[-_]?token|auth[-_]?token|api[-_]?key|secret|password|authorization)$")
RE_HEX = re.compile(r"^[0-9a-fA-F]{40}$")


class ScanError(Exception):
    """Скан невозможен; текст не содержит данных из журнала."""


def _valid_v4(text):
    try:
        ipaddress.IPv4Address(text)
        return True
    except ValueError:
        return False


def _has_ipv6(text):
    for m in RE_V6CAND.finditer(text):
        cand = m.group(0).strip(".")
        if cand.count(":") < 2:
            continue
        try:
            ipaddress.IPv6Address(cand)
            return True
        except ValueError:
            continue
    return False


def classify_text(text, key=None):
    """Классы совпадений для одной строки (каждый класс один раз)."""
    found = set()
    for variant in {text, unquote(text)}:
        if RE_STEAM.search(variant):
            found.add("steam_id")
        if RE_EMAIL.search(variant):
            found.add("email")
        if RE_PHONE.search(variant):
            found.add("phone")
        if RE_PATH.search(variant):
            found.add("user_path")
        if any(_valid_v4(m.group(0)) for m in RE_IPV4.finditer(variant)):
            found.add("ipv4")
        if _has_ipv6(variant):
            found.add("ipv6")
        if RE_V4PORT.search(variant) or RE_V6PORT.search(variant):
            found.add("ip_port")
        if RE_URL.search(variant):
            found.add("url")
        if RE_TOKEN.search(variant):
            found.add("token")
        elif key in SHA_KEYS and RE_HEX.match(variant):
            pass
        else:
            for m in RE_LONG.finditer(variant):
                s = m.group(0)
                if any(c.isdigit() for c in s) and any(c.isalpha() for c in s):
                    found.add("token")
                    break
        if RE_CODE.search(variant):
            found.add("login_code")
    return found


def _label_hit(text, labels):
    low = text.lower()
    return any(label in low for label in labels)


def _scan_string(text, key, labels, out, where, depth):
    for cls in classify_text(text, key):
        out.add((cls, where))
    if _label_hit(text, labels):
        out.add(("network_name", where))
    stripped = text.strip()
    if depth < MAX_DEPTH and stripped[:1] in ("{", "[") and stripped[-1:] in ("}", "]"):
        try:
            inner = json.loads(stripped)
        except ValueError:
            return
        _walk(inner, key, labels, out, depth + 1)


def _walk(node, key, labels, out, depth):
    if depth > MAX_DEPTH:
        raise ScanError("слишком глубокая вложенность")
    if isinstance(node, dict):
        for k, v in node.items():
            k = str(k)
            _scan_string(k, None, labels, out, "key", depth)
            if RE_CODE_KEY.match(k) and v not in (None, ""):
                out.add(("login_code", "value"))
            if RE_SECRET_KEY.match(k) and v not in (None, ""):
                out.add(("token", "value"))
            _walk(v, k, labels, out, depth)
    elif isinstance(node, list):
        for v in node:
            _walk(v, key, labels, out, depth)
    elif isinstance(node, str):
        _scan_string(node, key, labels, out, "value", depth)
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        if RE_STEAM.search(str(node)):
            out.add(("steam_id", "value"))


def load_labels(path):
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except (OSError, UnicodeDecodeError):
        raise ScanError("список меток недоступен")
    labels = []
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#"):
            labels.append(line.lower())
    if not labels:
        raise ScanError("список меток пуст")
    return labels


def scan_lines(lines, labels, file_name=None):
    """Возвращает отчёт. lines - итерируемое строк JSONL."""
    if not labels:
        raise ScanError("список меток пуст")
    counts = {c: 0 for c in CLASSES}
    findings = []
    scanned = 0
    for number, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        scanned += 1
        try:
            obj = json.loads(raw)
        except ValueError:
            raise ScanError("строка %d не разбирается как JSON" % number)
        hits = set()
        _walk(obj, None, labels, hits, 0)
        for cls, where in sorted(hits):
            counts[cls] += 1
            findings.append({"line": number, "class": cls, "where": where})
    if scanned == 0:
        raise ScanError("файл пуст")
    if file_name is not None:
        name_hits = classify_text(file_name)
        if _label_hit(file_name, labels):
            name_hits.add("network_name")
        for cls in sorted(name_hits):
            counts[cls] += 1
            findings.append({"line": 0, "class": cls, "where": "file_name"})
    return {
        "schema_version": 1,
        "clean": not findings,
        "lines_scanned": scanned,
        "counts": counts,
        "findings": findings,
    }


def scan_file(path, labels):
    import os
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except (OSError, UnicodeDecodeError):
        raise ScanError("файл журнала нечитаем")
    return scan_lines(lines, labels, os.path.basename(path))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("export", help="файл экспорта JSONL")
    p.add_argument("--labels", required=True, help="список известных меток (одна на строку)")
    p.add_argument("--report", default="pii-scan.json", help="куда писать отчёт (по умолчанию pii-scan.json)")
    args = p.parse_args(argv)
    try:
        labels = load_labels(args.labels)
        report = scan_file(args.export, labels)
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
    except ScanError as exc:
        print("pii_scan: ошибка: %s" % exc, file=sys.stderr)
        return 2
    except OSError:
        print("pii_scan: ошибка: отчёт не записан", file=sys.stderr)
        return 2
    shown = {k: v for k, v in report["counts"].items() if v}
    print("pii_scan: %s, строк %d, совпадения: %s" % (
        "чисто" if report["clean"] else "НАЙДЕНО", report["lines_scanned"],
        json.dumps(shown, sort_keys=True)))
    return 0 if report["clean"] else 1


if __name__ == "__main__":
    sys.exit(main())
