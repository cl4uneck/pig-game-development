#!/usr/bin/env python3
"""Собрать нормализованный отчёт первого входа M3 из очищенных журналов клиентов.

  python3 tools/recount/m3_join_export.py --sessions SESSIONS.json --labels LABELS.json \\
      --out REPORT.json LOG.jsonl [LOG.jsonl ...]

Входы:

* LOG.jsonl: очищенные экспорты журнала (К-журнал v0). Каждый файл проходит
  tools/telemetry/validate_session_log.py (все файлы вместе, ключ попытки общий).
  Нужны только клиентские события connect_attempt и net_play_started; события
  слота host и connect_result в отчёт не входят.
* SESSIONS.json: {"sessions": [{"testSessionId", "testerSlots": [...]}]} или
  такой же массив: назначенный состав. Он попадает в отчёт без изменений, сессии
  без журналов остаются в знаменателе.
* LABELS.json: разметка ведущего, отдельный источник:
  {"assistance": [{"testSessionId", "testerSlot", "attemptId", "assisted": bool}],
   "hostConfirmations": [{"testSessionId", "testerSlot", "attemptId"}]}.
  Ключ в обоих массивах — ключ КЛИЕНТСКОЙ попытки. Сопоставление с журналом
  хоста задаёт ведущий явно: attemptId хоста с клиентским не сравнивается,
  помощь и подтверждение из журналов не выводятся. Для каждой попытки из журналов
  нужна своя запись assistance; assisted=false по умолчанию не подставляется.

Правила:

* группа попыток — testSessionId + testerSlot + attemptId; повторные
  connect_attempt с тем же tPressUtc (автоповтор транспорта) — одна попытка;
* manualAttempt — порядковый номер ручного нажатия клиента в сессии (по
  возрастанию tPressUtc, первое = 1);
* netPlayStartedMs — разница между tUtc первого net_play_started и tPressUtc
  в миллисекундах (connectMs не используется); null, если старта нет;
* клиенты вне назначенного состава в отчёт не попадают.

Собранный отчёт проверяется m3_first_join.recount до записи. Сообщения об
ошибках не содержат значений полей журналов и разметки.

Коды выхода: 0 — отчёт записан, 2 — ошибка ввода или отчёт не принят.
"""
import sys

sys.dont_write_bytecode = True

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException
import json
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.recount import m3_first_join
from tools.telemetry import session_json, validate_session_log

KEY_FIELDS = ("testSessionId", "testerSlot", "attemptId")


class InputError(ValueError):
    """Ошибка ввода; текст не содержит значений из входных файлов."""


def utc(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def load_json(path, what):
    try:
        with open(path, encoding="utf-8") as file:
            return json.load(file, object_pairs_hook=m3_first_join.as_object,
                             parse_float=Decimal, parse_constant=m3_first_join.reject_constant)
    except (OSError, ValueError, DecimalException, RecursionError):
        raise InputError(f"{what}: unreadable or invalid JSON") from None


def key_of(row, where):
    if not isinstance(row, dict):
        raise InputError(f"{where}: expected an object")
    try:
        return tuple(m3_first_join.require_id(row.get(field), field) for field in KEY_FIELDS)
    except ValueError as error:
        raise InputError(f"{where}: {error}") from None


def read_sessions(path):
    data = load_json(path, "sessions")
    rows = data.get("sessions") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise InputError("sessions: expected an array or an object with a sessions array")
    sessions = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) != {"testSessionId", "testerSlots"}:
            raise InputError(f"sessions[{index}]: expected testSessionId and testerSlots only")
        sessions.append({"testSessionId": row["testSessionId"], "testerSlots": row["testerSlots"]})
    # Дубли, пустые составы и неверные типы проверяет сам валидатор отчёта.
    return sessions


def read_labels(path):
    data = load_json(path, "labels")
    if not isinstance(data, dict) or set(data) != {"assistance", "hostConfirmations"}:
        raise InputError("labels: expected exactly assistance and hostConfirmations arrays")
    if not isinstance(data["assistance"], list) or not isinstance(data["hostConfirmations"], list):
        raise InputError("labels: assistance and hostConfirmations must be arrays")
    assisted = {}
    for index, row in enumerate(data["assistance"]):
        key = key_of(row, f"assistance[{index}]")
        if set(row) != {*KEY_FIELDS, "assisted"} or type(row["assisted"]) is not bool:
            raise InputError(f"assistance[{index}]: expected the attempt key and a boolean assisted")
        if key in assisted:
            raise InputError(f"assistance[{index}]: duplicate label")
        assisted[key] = row["assisted"]
    confirmed = set()
    for index, row in enumerate(data["hostConfirmations"]):
        key = key_of(row, f"hostConfirmations[{index}]")
        if set(row) != set(KEY_FIELDS):
            raise InputError(f"hostConfirmations[{index}]: expected the attempt key only")
        if key in confirmed:
            raise InputError(f"hostConfirmations[{index}]: duplicate confirmation")
        confirmed.add(key)
    return assisted, confirmed


def read_events(paths):
    """Проверить журналы валидатором и вернуть события (без значений в ошибках)."""
    schema = validate_session_log.load_schema(validate_session_log.DEFAULT_SCHEMA)
    lines = []
    try:
        for path in paths:
            with open(path, encoding="utf-8", newline="") as file:
                lines += validate_session_log.split_records(file.read())
        events, errors = validate_session_log.validate_lines(lines, schema)
    except (OSError, ValueError, DecimalException, RecursionError):
        raise InputError("logs: unreadable or invalid") from None
    if errors:
        classes = sorted({error["code"] for error in errors})
        raise InputError(f"logs: {len(errors)} validator errors ({', '.join(classes)})")
    return events


def build(sessions, events, assisted, confirmed):
    """Вернуть (отчёт, счётчики)."""
    assigned = {
        row["testSessionId"]: set(row["testerSlots"]) for row in sessions
        if isinstance(row["testSessionId"], str) and isinstance(row["testerSlots"], list)
        and all(isinstance(slot, str) for slot in row["testerSlots"])
    }
    presses, starts = {}, {}
    excluded = set()
    for event in events:
        name = event.get("event")
        slot = event.get("testerSlot")
        if name not in ("connect_attempt", "net_play_started") or slot == "host":
            continue
        key = (event["testSessionId"], slot, event["attemptId"])
        if slot not in assigned.get(key[0], ()):
            excluded.add(key)
            continue
        if name == "connect_attempt":
            presses.setdefault(key, event["tPressUtc"])
        else:
            starts.setdefault(key, event["tUtc"])

    by_client = {}
    for key, press in presses.items():
        by_client.setdefault(key[:2], []).append((utc(press), key))
    attempts = []
    for client in sorted(by_client):
        ordered = sorted(by_client[client])
        if len({press for press, _ in ordered}) != len(ordered):
            raise InputError("logs: two attempts of one client share a press time")
        for number, (press, key) in enumerate(ordered, 1):
            if key not in assisted:
                raise InputError("labels: an attempt from the logs has no assistance label")
            started = None
            if key in starts:
                elapsed = utc(starts[key]) - press
                if elapsed < timedelta(0):
                    raise InputError("logs: net_play_started precedes the manual press")
                started = elapsed // timedelta(milliseconds=1)
            attempts.append({
                "testSessionId": key[0], "testerSlot": key[1], "attemptId": key[2],
                "manualAttempt": number, "netPlayStartedMs": started, "assisted": assisted[key],
            })
    exported = {(row["testSessionId"], row["testerSlot"], row["attemptId"]) for row in attempts}
    report = {
        "sessions": sessions,
        "attempts": attempts,
        "hostConfirmations": [dict(zip(KEY_FIELDS, key)) for key in sorted(confirmed & exported)],
    }
    counts = {
        "attempts": len(attempts),
        "excludedAttempts": len(excluded),
        "unmatchedLabels": len(set(assisted) - exported),
        "unmatchedConfirmations": len(confirmed - exported),
    }
    return report, counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("logs", nargs="+", type=Path, help="очищенные JSONL клиентов")
    parser.add_argument("--sessions", required=True, type=Path, help="назначенный состав")
    parser.add_argument("--labels", required=True, type=Path, help="разметка ведущего")
    parser.add_argument("--out", required=True, type=Path, help="куда записать отчёт")
    args = parser.parse_args(argv)
    try:
        sessions = read_sessions(args.sessions)
        assisted, confirmed = read_labels(args.labels)
        events = read_events(args.logs)
        report, counts = build(sessions, events, assisted, confirmed)
        # Реальный валидатор принимает отчёт до записи (в том числе состав сессий).
        text = json.dumps(report, indent=1, sort_keys=True) + "\n"
        try:
            successes, assigned = m3_first_join.recount(json.loads(
                text, object_pairs_hook=m3_first_join.as_object, parse_float=Decimal))
        except (ValueError, ArithmeticError, RecursionError):
            raise InputError("report: rejected by m3_first_join") from None
        args.out.write_text(text, encoding="utf-8")
    except (InputError, OSError, ValueError, ArithmeticError, RecursionError) as error:
        message = str(error) if isinstance(error, InputError) else type(error).__name__
        print(f"ERROR: {message}", file=sys.stderr)
        return 2
    print(f"EXPORT: {counts['attempts']} attempts, {assigned} assigned sessions, "
          f"{successes} succeeded by recount, {counts['excludedAttempts']} unassigned attempts excluded, "
          f"{counts['unmatchedLabels']} unmatched labels, {counts['unmatchedConfirmations']} unmatched confirmations")
    return 0


if __name__ == "__main__":
    sys.exit(main())
