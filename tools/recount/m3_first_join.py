"""Пересчитать долю назначенных сессий M3 с успешным первым входом.

Один JSON-объект содержит три массива:

* sessions: {testSessionId, testerSlots} с назначенными клиентами;
* attempts: {testSessionId, testerSlot, attemptId, manualAttempt,
  netPlayStartedMs, assisted} из клиентских журналов и протокола ведущего;
* hostConfirmations: {testSessionId, testerSlot, attemptId} для входов,
  подтверждённых журналом хоста. testerSlot и attemptId относятся к клиенту.

manualAttempt — номер ручного нажатия (первое = 1). Автоповтор транспорта
остаётся в той же записи. netPlayStartedMs — время от ручного нажатия до
net_play_started клиента, включая автоповторы, либо null при отсутствии
начала игры. Время установки транспорта или входа в лобби сюда не входит.
При отсутствии журнала соответствующие попытки или подтверждения отсутствуют.

Коды выхода: 0 — порог пройден, 1 — порог не пройден, 2 — ошибка ввода.
"""

import argparse
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys


MAX_START_MS = 30_000
THRESHOLD = Fraction(9, 10)
ATTEMPT_KEY = ("testSessionId", "testerSlot", "attemptId")


def as_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def reject_constant(value):
    raise ValueError(f"invalid JSON number {value}")


def require_id(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: expected a non-empty string")
    return value


def records(report, name):
    rows = report.get(name)
    if not isinstance(rows, list):
        raise ValueError(f"{name}: expected an array")
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"{name}[{index}]: expected an object")
        yield row


def attempt_key(row):
    return tuple(require_id(row.get(field), field) for field in ATTEMPT_KEY)


def recount(report):
    """Вернуть (успешные сессии, все назначенные сессии)."""
    if not isinstance(report, dict):
        raise ValueError("expected a JSON object")
    assignments = {}
    for row in records(report, "sessions"):
        session = require_id(row.get("testSessionId"), "testSessionId")
        if session in assignments:
            raise ValueError(f"duplicate session assignment {session!r}")
        slots = row.get("testerSlots")
        if not isinstance(slots, list) or not slots:
            raise ValueError(f"{session!r}: testerSlots must be a non-empty array")
        clients = {require_id(slot, "testerSlot") for slot in slots}
        if len(clients) != len(slots):
            raise ValueError(f"{session!r}: duplicate tester slot assignment")
        assignments[session] = clients
    if not assignments:
        raise ValueError("sessions: no assigned sessions")

    confirmed = {attempt_key(row) for row in records(report, "hostConfirmations")}
    attempt_ids = set()
    manual_presses = set()
    successful_clients = set()
    for row in records(report, "attempts"):
        key = attempt_key(row)
        if key in attempt_ids:
            raise ValueError(f"duplicate client attempt {key!r}")
        attempt_ids.add(key)
        number = row.get("manualAttempt")
        if type(number) is not int or number < 1:
            raise ValueError(f"{key!r}: manualAttempt must be a positive integer")
        client = key[:2]
        press = (*client, number)
        if press in manual_presses:
            raise ValueError(f"duplicate manual attempt number {press!r}")
        manual_presses.add(press)
        assisted = row.get("assisted")
        if type(assisted) is not bool:
            raise ValueError(f"{key!r}: assisted must be a boolean")
        elapsed = row.get("netPlayStartedMs")
        valid_time = type(elapsed) in (int, Decimal) and 0 <= elapsed < Decimal("Infinity")
        if "netPlayStartedMs" not in row or (elapsed is not None and not valid_time):
            raise ValueError(f"{key!r}: netPlayStartedMs must be a finite non-negative number or null")
        if (
            number == 1 and not assisted and key in confirmed
            and elapsed is not None and elapsed <= MAX_START_MS
        ):
            successful_clients.add(client)

    successes = sum(
        all((session, slot) in successful_clients for slot in slots)
        for session, slots in assignments.items()
    )
    return successes, len(assignments)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("report", type=Path, help="нормализованный JSON-отчёт")
    args = parser.parse_args(argv)
    try:
        with args.report.open(encoding="utf-8") as file:
            report = json.load(file, object_pairs_hook=as_object,
                               parse_float=Decimal, parse_constant=reject_constant)
        successes, assigned = recount(report)
    except (OSError, ValueError, ArithmeticError, RecursionError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    passed = Fraction(successes, assigned) >= THRESHOLD
    verdict = "PASS" if passed else "FAIL"
    print(f"{verdict}: {successes}/{assigned} assigned sessions succeeded (threshold: 90%)")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
