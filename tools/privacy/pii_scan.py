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
import math
import re
import sys
import unicodedata
from urllib.parse import unquote

CLASSES = (
    "network_name", "steam_id", "email", "phone", "user_path",
    "ipv4", "ipv6", "ip_port", "url", "token", "login_code",
)
MAX_DEPTH = 16
SHA_KEYS = {"gameVersion"}
# Поля профиля и сетевой идентичности: непустое значение блокирует экспорт
# независимо от списка меток (произвольный ник регулярка не найдёт).
PROFILE_KEYS = {
    "displayname", "steampersona", "personaname", "persona", "playername", "nickname",
    "nick", "username", "hostname", "computername", "devicename", "discordhandle",
    "discordid", "authplayerid", "unityplayerid", "osuser", "osusername", "accountname",
}
# Разрешённое поле с жёстким форматом: метка внутри такого значения не считается ником.
RE_SLOT = re.compile(r"^(?:host|tester-\d{2})$")
STRICT_FORMATS = {"testerSlot": RE_SLOT}
# Структурированные ID-поля телеметрии (session-event.schema.json): исключаются
# только из эвристики RE_LONG (>=32 alnum), при этом RE_TOKEN, метки и все
# остальные классы PII/секретов продолжают проверяться.
RE_TEST_SESSION_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}\Z")
RE_ATTEMPT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
RE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
STRUCTURED_ID_FORMATS = {
    "testSessionId": RE_TEST_SESSION_ID,
    "attemptId": RE_ATTEMPT_ID,
    "layoutId": RE_IDENTIFIER,
    "profileId": RE_IDENTIFIER,
    "farmMemoryId": RE_IDENTIFIER,
    "contentVersion": RE_IDENTIFIER,
    "routeIds": RE_IDENTIFIER,
    "errors": RE_IDENTIFIER,
    "stageId": RE_IDENTIFIER,
    "slotId": RE_IDENTIFIER,
    "variationId": RE_IDENTIFIER,
    "id": RE_IDENTIFIER,
    "deathReason": RE_IDENTIFIER,
    "breed": RE_IDENTIFIER,
    "unlock": RE_IDENTIFIER,
    "trait_source": RE_IDENTIFIER,
    "ability": RE_IDENTIFIER,
    "countermeasure": RE_IDENTIFIER,
    "route": RE_IDENTIFIER,
}
STEAM64_MIN = 76561197960265728  # universe 1, type individual, instance 1, account 0
STEAM64_MAX = 76561202255233023  # + 2**32 - 1

RE_STEAM = re.compile(r"\bSTEAM_[0-5]:[01]:\d+\b|\[[A-Za-z]:\d+:\d+(?::\d+)?\]")
RE_STEAM64 = re.compile(r"(?<!\d)\d{17}(?!\d)")
RE_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
RE_PHONE = re.compile(
    r"(?<![\w.+])(?:\+\d[\d\s().\-]{6,}\d|\(?\d{2,4}\)?[\s.\-]\d{3}[\s.\-]\d{2,4}(?:[\s.\-]\d{2,4})?)(?![\w])")
RE_PATH = re.compile(r"(?i)(?:/Users/|/home/|\b[A-Z]:[\\/]+Users[\\/]+)\S*")
# Inspect the preceding dotted segment separately so numeric version chains do
# not yield an IPv4 slice, while identifiers ending in digits or underscores do.
RE_IPV4 = re.compile(r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
RE_ID_SEGMENT = re.compile(r"[\w-]+$")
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



def _has_ipv4(text):
    for match in RE_IPV4.finditer(text):
        prefix = text[:match.start()]
        if prefix.endswith("."):
            segment = RE_ID_SEGMENT.search(prefix[:-1])
            if segment and segment.group().isdigit():
                continue
        if _valid_v4(match.group()):
            return True
    return False


def _has_steam64(text):
    for m in RE_STEAM64.finditer(text):
        if STEAM64_MIN <= int(m.group(0)) <= STEAM64_MAX:
            return True
    return False


def _valid_v6(text):
    try:
        ipaddress.IPv6Address(text)
        return True
    except ValueError:
        return False


def _has_ipv6(text):
    for m in RE_V6CAND.finditer(text):
        cand = m.group(0).strip(".")
        if cand.count(":") < 2 or len(cand) > 200:
            continue
        # Кандидат может захватить разделитель (ip:2001:db8::1): пробуем начала
        # после каждого двоеточия и начало на '::'.
        starts = {0} | {i + 1 for i, c in enumerate(cand) if c == ":"}
        starts |= {i for i in range(len(cand) - 1) if cand[i:i + 2] == "::"}
        for i in sorted(starts):
            tail = cand[i:]
            if _valid_v6(tail) or _valid_v6(tail.rstrip(":.")):
                return True
    return False


def normalize(text):
    """Единая нормализация для меток и текста: многократный URL-decode, NFKC, casefold."""
    for _ in range(4):
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    return unicodedata.normalize("NFKC", text).casefold()


def classify_text(text, key=None):
    """Классы совпадений для одной строки (каждый класс один раз)."""
    found = set()
    for variant in {text, unquote(text), normalize(text)}:
        if RE_STEAM.search(variant) or _has_steam64(variant):
            found.add("steam_id")
        if RE_EMAIL.search(variant):
            found.add("email")
        if RE_PHONE.search(variant):
            found.add("phone")
        if RE_PATH.search(variant):
            found.add("user_path")
        if _has_ipv4(variant):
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
        elif (
            key in STRUCTURED_ID_FORMATS
            and STRUCTURED_ID_FORMATS[key].match(text)
            and STRUCTURED_ID_FORMATS[key].match(variant)
        ):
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
    low = normalize(text)
    return any(label in low for label in labels)


def _profile_key(key):
    return re.sub(r"[\s_\-]", "", key).casefold() in PROFILE_KEYS


class _Pairs(list):
    """JSON-объект как список пар: повторные ключи не теряются."""


def _loads(text):
    return json.loads(text, object_pairs_hook=_Pairs)


def _scan_string(text, key, labels, out, where, depth):
    for cls in classify_text(text, key):
        out.add((cls, where))
    fmt = STRICT_FORMATS.get(key)
    if where == "key" and text in STRICT_FORMATS:
        pass  # имя разрешённого поля, не ник
    elif where == "value" and fmt is not None and fmt.match(text):
        pass
    elif _label_hit(text, labels):
        out.add(("network_name", where))
    stripped = text.strip()
    if depth < MAX_DEPTH and stripped[:1] in ("{", "[") and stripped[-1:] in ("}", "]"):
        try:
            inner = _loads(stripped)
        except ValueError:
            return
        _walk(inner, key, labels, out, depth + 1)


def _walk(node, key, labels, out, depth):
    if depth > MAX_DEPTH:
        raise ScanError("слишком глубокая вложенность")
    if isinstance(node, _Pairs):
        for k, v in node:
            k = str(k)
            _scan_string(k, None, labels, out, "key", depth)
            if _profile_key(k) and v not in (None, "", False):
                out.add(("network_name", "value"))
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
        # JSON numbers can spell the same integer in decimal or exponent form.
        integral = isinstance(node, int) or (math.isfinite(node) and node.is_integer())
        if ((integral and STEAM64_MIN <= node <= STEAM64_MAX)
                or RE_STEAM.search(str(node)) or _has_steam64(str(node))):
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
            labels.append(normalize(line))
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
            obj = _loads(raw)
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
        # Итератор файла делит только по LF/CRLF; splitlines() рвал бы U+2028 в строках.
        with open(path, encoding="utf-8") as fh:
            return scan_lines(fh, labels, os.path.basename(path))
    except (OSError, UnicodeDecodeError):
        raise ScanError("файл журнала нечитаем")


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
