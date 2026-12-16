#!/usr/bin/env python3
"""validate_session_log.py - проверка JSONL-журнала сессии (К-журнал v0, ADR-008) по content/schemas/session-event.schema.json.

  python3 tools/telemetry/validate_session_log.py export.jsonl [more.jsonl ...] [--schema PATH] [--raw] [--out report.json]

Только стандартная библиотека. Проверяются: схема каждой строки (разрешающий список полей по типу события,
закрытые enum, типы без приведения, предел длины ключей) и уникальность первичного ключа клиентской попытки
testSessionId + testerSlot + attemptId (см. README.md). Режим --raw сначала удаляет diagnostics, sessionId, codeHash
(как адаптер экспорта), остальные неизвестные поля остаются и блокируют выдачу.

Код возврата: 0 ошибок нет, 1 есть ошибки, 2 ошибка использования (нет файла/схемы). Отчёт - JSON в stdout:
только классы ошибок, номера строк и указатели JSON, без значений полей. В указателе остаются
только ключи схемы и фиксированный список известных запрещённых полей, любой другой ключ заменён на <key>.
Записи JSONL разделяются только LF или CRLF (U+2028, U+0085, NBSP и т. п. внутри строки не разделители);
пустая строка пропускается, строка из пробелов или мусора - parse_error.
"""
import sys

sys.dont_write_bytecode = True

import argparse
import json
import math
import os
import re
from decimal import DecimalException
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.telemetry import session_json

DEFAULT_SCHEMA = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "content", "schemas", "session-event.schema.json"))
DROP_KEYS = ("diagnostics", "sessionId", "codeHash")
CLIENT_EVENTS = ("connect_attempt", "connect_result", "net_play_started")
# известные запрещённые поля внутреннего журнала: их имена безопасно показывать в указателе
FORBIDDEN_KEYS = ("diagnostics", "sessionId", "codeHash", "displayName", "steamPersona", "hostName", "ipv4", "ipv6",
                  "userPath", "signedUrl", "inviteCode", "exception", "inner", "message")
KEYWORDS = {
    "$schema", "$id", "$defs", "$ref", "title", "description", "type", "required", "properties", "additionalProperties",
    "propertyNames", "pattern", "enum", "const", "minimum", "maximum", "minLength", "maxLength", "allOf", "if", "then",
    "items", "minItems", "maxItems",
}


def is_type(value, kind):
    if kind == "object":
        return isinstance(value, dict)
    if kind == "string":
        return isinstance(value, str)
    if kind == "array":
        return isinstance(value, list)
    if kind == "number":
        # конечное число; bool не число, NaN и бесконечность (их принимает json.loads) отклоняются
        return type(value) is int or (type(value) is float and math.isfinite(value))
    if kind == "integer":
        # как в JSON Schema 2020-12: число с нулевой дробной частью (1.0) - целое; bool не число
        return type(value) is int or (type(value) is float and value.is_integer())
    raise ValueError("unsupported type %r" % kind)


def strict_pattern(pattern):
    # Python's $ also matches before a final LF; schema identifiers require the end.
    return pattern[:-1] + r"\Z" if pattern.endswith("$") and not pattern.endswith(r"\$") else pattern


def check(schema, value, path, root, out):
    """Минимальный интерпретатор поднабора JSON Schema 2020-12; в out кладёт (path, code, message)."""
    unknown = {k for k in schema if k not in KEYWORDS and not k.startswith("x-")}
    if unknown:
        raise ValueError("unsupported schema keywords: %s" % ", ".join(sorted(unknown)))
    if "$ref" in schema:
        node = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        check(node, value, path, root, out)
    if "type" in schema and not is_type(value, schema["type"]):
        out.append((path, "invalid_type", "ожидался тип %s" % schema["type"]))
        return
    if "const" in schema and value != schema["const"]:
        out.append((path, "invalid_value", "значение не равно разрешённой константе"))
    if "enum" in schema and value not in schema["enum"]:
        code = "unknown_event" if path == ("event",) else "invalid_value"
        out.append((path, code, "значение вне закрытого перечня"))
    if isinstance(value, str):
        if "pattern" in schema and not re.search(strict_pattern(schema["pattern"]), value):
            out.append((path, "invalid_value", "значение не соответствует формату"))
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            out.append((path, "invalid_value", "значение длиннее предела %d" % schema["maxLength"]))
        if "minLength" in schema and len(value) < schema["minLength"]:
            out.append((path, "invalid_value", "значение короче минимума"))
    if type(value) in (int, float):
        if "minimum" in schema and value < schema["minimum"]:
            out.append((path, "invalid_value", "значение меньше %s" % schema["minimum"]))
        if "maximum" in schema and value > schema["maximum"]:
            out.append((path, "invalid_value", "значение больше %s" % schema["maximum"]))
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            out.append((path, "invalid_value", "элементов меньше %d" % schema["minItems"]))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            out.append((path, "invalid_value", "элементов больше %d" % schema["maxItems"]))
        if "items" in schema:
            for i, item in enumerate(value):
                check(schema["items"], item, path + (i,), root, out)
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                out.append((path + (key,), "missing_field", "обязательное поле отсутствует"))
        props = schema.get("properties", {})
        names = schema.get("propertyNames")
        for key in value:
            if names and len(key) > names.get("maxLength", len(key)):
                out.append((path + (key,), "key_too_long", "ключ длиннее предела %d" % names["maxLength"]))
            elif key not in props and schema.get("additionalProperties") is False:
                out.append((path + (key,), "unknown_field", "поле не входит в разрешающий список"))
        for key, sub in props.items():
            if key in value:
                check(sub, value[key], path + (key,), root, out)
    for sub in schema.get("allOf", []):
        check(sub, value, path, root, out)
    if "if" in schema:
        probe = []
        check(schema["if"], value, path, root, probe)
        if not probe and "then" in schema:
            check(schema["then"], value, path, root, out)


def known_keys(schema):
    """Имена полей схемы (все ключи под properties) плюс известные запрещённые поля."""
    names = set(FORBIDDEN_KEYS)

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "properties" and isinstance(v, dict):
                    names.update(v)
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return names


def pointer(path, known):
    return "/" + "/".join(str(p) if str(p) in known else "<key>" for p in path)


def split_records(text):
    """Строки JSONL: разделители только LF и CRLF; завершающий перевод строки не даёт пустой записи."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [l[:-1] if l.endswith("\r") else l for l in lines]


def project_raw(obj):
    """Проекция внутреннего события на экспорт: удаляет только diagnostics, sessionId, codeHash; порядок остальных полей сохраняется."""
    if not isinstance(obj, dict):
        return obj
    return {k: v for k, v in obj.items() if k not in DROP_KEYS}


def attempt_key(obj):
    return (obj.get("testSessionId"), obj.get("testerSlot"), obj.get("attemptId"))


def validate_lines(lines, schema, raw=False):
    """Возвращает (events, errors). events - распарсенные объекты в исходном порядке (после проекции при raw)."""
    errors, events = [], []
    known = known_keys(schema)
    attempts, results, plays, pending = {}, set(), set(), []
    for no, line in enumerate(lines, 1):
        if line == "":
            continue

        def add(path, code, msg, no=no):
            errors.append({"line": no, "pointer": pointer(path, known), "code": code, "message": msg})

        try:
            obj = session_json.loads(line)
        except (ValueError, RecursionError, DecimalException):
            add((), "parse_error", "строка не является JSON")
            continue
        found = []
        if raw and isinstance(obj, dict):
            for key in DROP_KEYS:
                if key in obj:
                    internal = session_json.INTERNAL_FIELDS[key]
                    check(internal, obj[key], (key,), internal, found)
            obj = project_raw(obj)
        check(schema, obj, (), schema, found)
        for path, code, msg in found:
            add(path, code, msg)
        events.append(obj)
        if found or obj.get("event") not in CLIENT_EVENTS:
            continue
        key, ev = attempt_key(obj), obj["event"]
        if ev == "connect_attempt":
            if key not in attempts:
                attempts[key] = obj["tPressUtc"]
            elif attempts[key] != obj["tPressUtc"]:
                add(("attemptId",), "duplicate_attempt", "тот же attemptId с другим tPressUtc: новое нажатие требует нового attemptId")
            # тот же tPressUtc: повтор транспорта, новой попыткой не считается
        else:
            seen = results if ev == "connect_result" else plays
            if key in seen:
                add(("attemptId",), "duplicate_attempt", "повтор %s для той же попытки" % ev)
            seen.add(key)
            if obj["testerSlot"] != "host":
                pending.append((no, key))
    for no, key in pending:
        if key not in attempts:
            errors.append({"line": no, "pointer": "/attemptId", "code": "orphan_attempt",
                           "message": "у клиентского события нет connect_attempt с тем же ключом попытки"})
    errors.sort(key=lambda e: e["line"])
    return events, errors


def load_schema(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--schema", default=DEFAULT_SCHEMA)
    ap.add_argument("--raw", action="store_true", help="сначала удалить diagnostics, sessionId, codeHash")
    ap.add_argument("--out", help="дополнительно записать отчёт в файл")
    a = ap.parse_args(argv)
    try:
        schema = load_schema(a.schema)
        data = []
        for p in a.files:
            with open(p, encoding="utf-8", newline="") as f:
                data.append((p, split_records(f.read())))
    except (OSError, ValueError) as e:
        print(json.dumps({"tool": "validate_session_log", "error": str(e)}, ensure_ascii=False))
        return 2
    # ключ попытки уникален в пределах всех переданных файлов вместе (журналы хоста и клиентов одной сессии)
    report = {"tool": "validate_session_log", "files": [], "errors": 0}
    all_lines, spans = [], []
    for i, (p, lines) in enumerate(data):
        spans.append((i, len(all_lines), len(lines)))
        all_lines += lines
    try:
        _, errors = validate_lines(all_lines, schema, a.raw)
    except ValueError as e:
        print(json.dumps({"tool": "validate_session_log", "error": str(e)}, ensure_ascii=False))
        return 2
    for i, start, n in spans:
        own = []
        for e in errors:
            if start < e["line"] <= start + n:
                own.append(dict(e, line=e["line"] - start))
        report["files"].append({"name": os.path.basename(data[i][0]), "lines": n, "errors": own})
        report["errors"] += len(own)
    text = json.dumps(report, ensure_ascii=False, indent=1)
    print(text)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
