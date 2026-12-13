#!/usr/bin/env python3
"""Пересчёт самостоятельных стартов третьего забега по Р33 (задача M3-8).

Скрипт считает kill-критерий Р33 по размеченному протоколу раунда kill-теста:
«≥ 3 из 5 внешних тестеров сами начинают третий забег» при выполненных
технических критериях 1–7 и пригодном раунде.

Первоисточники (репозиторий ``cl4uneck/pig-game-base``):
- ``design/game-direction/README.md`` — Р33, kill-критерий;
- ``production/roadmap/README.md`` — «Критерии приёмки M3» (1–7 и 8) и
  «ЗР-17. Правила подсчёта kill-теста»;
- ``testing/m3-r33-scoring-fixtures.md`` — контрольные примеры раундов A/B/C.

Что делает скрипт, а что остаётся ведущему: скрипт пересчитывает **размеченные
признаки** из протокола (личная инициатива, завершение двух забегов, окно
90 минут, факт получения управления в третьем забеге, технический срыв, статус
критериев 1–7). Запись звонков, определение инициативы по видео и итоговый
вердикт плейтеста остаются за человеком.

Только стандартная библиотека Python 3.12+: в облачном CI (``checks / python``)
внешние пакеты не устанавливаются.
"""

import sys

sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)

import argparse
import hashlib
import json
import math
import re
from fractions import Fraction
from pathlib import Path

SCHEMA_VERSION = 1

# Знаменатель Р33 фиксирован: пять внешних тестеров, один человек — один результат.
ROUND_SIZE = 5
PASS_THRESHOLD = 3
# Окно наблюдения — одна сессия ≤ 90 мин от первого получения управления в первом забеге.
WINDOW_SECONDS = 90 * 60

REQUIRED_ZEROS = ("run1_completed", "run2_completed", "run3_control_granted", "run3_started")
CONFIRMATION_FIELDS = ("requested_by_tester", "lead_declined_to_solicit")
PERSONAL_FIELDS = (
    "personal_initiative",
    "run3_requested_by_tester",
    "run3_not_solicited",
    "run3_not_save_loaded",
    "run3_not_sibling",
    "ready_confirmed",
    "coop_independent",
)
IGNORED_FIELDS = (
    "run3_completed",
    "run3_exited_before_end",
    "sibling_transfer_within_run1",
    "run1_died_before_end",
)
TECHNICAL_FIELDS = ("client_crash", "client_hang", "network_loss", "progress_softlock", "recording_lost")

IGNORED_REASONS = {
    "run3_completed": "завершение третьего забега не требуется",
    "run3_exited_before_end": "выход из незавершённого третьего забега на зачёт не влияет",
    "sibling_transfer_within_run1": "переход к сиблингу внутри того же забега не является новым забегом",
    "run1_died_before_end": "гибель в первом забеге с продолжением за сиблинга на зачёт не влияет",
}

REASON_TEXT = {
    "round_unusable": "раунд непригоден: зафиксирован технический срыв — вердикта по Р33 нет",
    "technical_criteria": "технические критерии 1–7 не выполнены — успешный старт не закрывает Р33",
    "ineligible": "раунд не принят: не выполнены критерии приёмки (состав, фиксация, критерии 1–7, годность раунда)",
    "out_of_round": "не входит в раунд: раунд назначен на другого человека или назначен неверно",
    "out_of_scope": "не входит в знаменатель: участник команды или тестер вне зафиксированного набора",
    "not_confirmed": "неподтверждённая или подсказанная инициатива — зачёт не производится",
    "round_completed": "раунд завершён, имя слота не входит в его показатели",
}


class ProtocolError(ValueError):
    """Протокол не может быть пересчитан: входные данные противоречат правилам Р33."""


# --------------------------------------------------------------------------- JSON


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ProtocolError(f"non-finite JSON number {text}")
    return value


def load_protocol(path: Path, *, allow_comments: bool = False):
    """Прочитать протокол, отклонив дубли ключей и нечисловые числа."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ProtocolError(f"{path}: {error.strerror or error}") from error
    return parse_protocol_text(text, source=str(path), allow_comments=allow_comments)


def parse_protocol_text(text: str, *, source: str = "protocol", allow_comments: bool = False):
    """Разобрать протокол из строки; ``source`` попадает в текст ошибки."""
    if allow_comments:
        text = "\n".join(
            "" if line.lstrip().startswith(("//", "#")) else line for line in text.splitlines()
        )
    try:
        return json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_float=_finite_float,
            parse_constant=_finite_float,
        )
    except json.JSONDecodeError as error:
        raise ProtocolError(
            f"{source}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}"
        ) from error


def load_protocol_text(text: str, *, allow_comments: bool = False):
    """Разобрать протокол из строки без файла (для сверок и тестов)."""
    return parse_protocol_text(text, allow_comments=allow_comments)


# ------------------------------------------------------------------- primitives


def _is_int(value) -> bool:
    # bool — подкласс int: `true` не должно проходить как 1.
    return isinstance(value, int) and not isinstance(value, bool)


def _object(value, where) -> dict:
    if not isinstance(value, dict):
        raise ProtocolError(f"{where}: expected a JSON object")
    return value


def _array(value, where) -> list:
    if not isinstance(value, list):
        raise ProtocolError(f"{where}: expected a JSON array")
    return value


def _text(value, where, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ProtocolError(f"{where}: expected a JSON string")
    stripped = value.strip()
    if not stripped and not allow_empty:
        raise ProtocolError(f"{where}: must not be blank")
    return stripped


def _flag(container: dict, key: str, where: str) -> bool:
    value = container.get(key, False)
    if not isinstance(value, bool):
        raise ProtocolError(f"{where}/{key}: expected true or false, got {value!r}")
    return value


def _counter(container: dict, key: str, where: str, *, minimum: int = 0) -> int:
    value = container.get(key, 0)
    if not _is_int(value) or value < minimum:
        raise ProtocolError(f"{where}/{key}: expected an integer >= {minimum}, got {value!r}")
    return value


_MMSS = re.compile(r"^(?:(?P<hours>\d+):)?(?P<minutes>\d{1,3}):(?P<seconds>[0-5]\d)$")


def parse_time(value, where: str) -> int:
    """Время протокола → целые секунды от начала окна.

    Принимаются целые неотрицательные секунды и строки ``MM:SS`` / ``HH:MM:SS``,
    как в контрольных примерах (``41:10`` — 41 мин 10 с, ``90:00`` — граница окна).
    """
    if _is_int(value):
        if value < 0:
            raise ProtocolError(f"{where}: time must not be negative, got {value}")
        return value
    if isinstance(value, str):
        match = _MMSS.match(value.strip())
        if match is None:
            raise ProtocolError(f"{where}: expected seconds or MM:SS / HH:MM:SS, got {value!r}")
        hours = int(match["hours"] or 0)
        seconds = hours * 3600 + int(match["minutes"]) * 60 + int(match["seconds"])
        return seconds
    raise ProtocolError(f"{where}: expected seconds or MM:SS / HH:MM:SS, got {value!r}")


def _time(container: dict, key: str, where: str, *, required: bool = True):
    if key not in container or container[key] is None:
        if required:
            raise ProtocolError(f"{where}/{key}: required time is missing")
        return None
    return parse_time(container[key], f"{where}/{key}")


def _optional_text(container: dict, key: str, where: str) -> str | None:
    if key not in container or container[key] is None:
        return None
    text = _text(container[key], f"{where}/{key}", allow_empty=True)
    return text or None


# ------------------------------------------------------------------- the round


def _check_technical(technical) -> bool:
    """Пригодность раунда: критерий срыва зафиксирован или его нет.

    Первоисточник перечисляет пять критериев технического срыва (падение клиента
    или хоста, зависание > 60 с, разрыв сети без восстановления > 60 с, софтлок
    из-за бага, сорванная запись или потеря протокола). Падение и потеря записи
    задаются флагами: они срыв сразу. Зависание и разрыв задаются длительностью:
    «краткий разрыв с переподключением без потери забега срывом не считается»,
    поэтому их флаги не нужны — важно только «> 60 с», и оно строгое.
    """
    where = "round/technical"
    technical = _object(technical, where)
    incident = None
    for key in ("client_crash", "host_crash", "progress_softlock", "recording_lost"):
        if _flag(technical, key, where):
            incident = incident or key

    for key in ("hang_seconds", "network_loss_seconds"):
        seconds = technical.get(key, 0)
        if seconds is None:
            seconds = 0
        if not _is_int(seconds) or seconds < 0:
            raise ProtocolError(f"{where}/{key}: expected an integer >= 0, got {seconds!r}")
        # «Более 60 с» строго: ровно 60 с срывом не считается.
        if seconds > 60:
            incident = incident or key

    # Разрыв, обозначенный флагом, непременно требует длительности: без неё нельзя
    # отличить краткий разрыв с переподключением от сорванного раунда.
    if _flag(technical, "network_loss", where) and not technical.get("network_loss_seconds"):
        raise ProtocolError(
            f"{where}/network_loss_seconds: required when the network was lost "
            "(only a loss without recovery for more than 60 s is a failure)"
        )

    if "recorded_before_count" not in technical:
        raise ProtocolError(f"{where}/recorded_before_count: required flag is missing")
    recorded = _flag(technical, "recorded_before_count", where)
    if incident is not None and not recorded:
        # ЗР-17: ведущий фиксирует факт и критерий срыва сразу, до итогового подсчёта.
        raise ProtocolError(
            f"{where}: technical incident {incident!r} must be recorded in the protocol "
            "before the final count (ЗР-17)"
        )
    return incident is None


def _check_criteria5_b5(criteria5, where: str) -> bool:
    designations = _counter(criteria5, "designated_sessions", where, minimum=1)
    successful = _counter(criteria5, "successful_sessions", where)
    if successful > designations:
        raise ProtocolError(f"{where}: successful_sessions exceeds designated_sessions")
    # ЗР-17 п. 5: при N < 10 порог 90% требует N/N, округлять процент нельзя.
    if designations < 10:
        return successful == designations
    return Fraction(successful * 100, designations) >= Fraction(90)


def check_criteria(criteria) -> bool:
    """Технические критерии 1–7 (критерий 8 — Р33, здесь не оценивается)."""
    where = "round/criteria"
    criteria = _object(criteria, where)
    for key in ("c1_valid_layouts", "c2_bot_routes", "c3_headless_speed", "c4_save_roundtrip"):
        if key not in criteria:
            raise ProtocolError(f"{where}/{key}: required flag is missing")
        _flag(criteria, key, where)

    if "c5_b5" not in criteria:
        raise ProtocolError(f"{where}/c5_b5: required object is missing")
    c5_ok = _check_criteria5_b5(_object(criteria["c5_b5"], f"{where}/c5_b5"), f"{where}/c5_b5")

    if "c6_host_frame_ms" not in criteria:
        raise ProtocolError(f"{where}/c6_host_frame_ms: required value is missing")
    frame = criteria["c6_host_frame_ms"]
    if isinstance(frame, Fraction):
        host_frame = frame
    elif _is_int(frame):
        host_frame = Fraction(frame)
    elif isinstance(frame, float) and math.isfinite(frame):
        # Запасной путь для вызовов из памяти: JSON-протокол даёт Fraction через
        # parse_float=_finite_float, но десятичная запись из float восстанавливается
        # точно через repr, а не через двоичное приближение.
        host_frame = Fraction(repr(frame))
    else:
        raise ProtocolError(f"{where}/c6_host_frame_ms: expected an exact decimal number, got {frame!r}")
    if host_frame < 0:
        raise ProtocolError(f"{where}/c6_host_frame_ms: must not be negative")

    for key in ("c7_no_hardcoded_strings", "c7_locale_en_ru_complete"):
        if key not in criteria:
            raise ProtocolError(f"{where}/{key}: required flag is missing")
        _flag(criteria, key, where)

    return (
        _flag(criteria, "c1_valid_layouts", where)
        and _flag(criteria, "c2_bot_routes", where)
        and _flag(criteria, "c3_headless_speed", where)
        and _flag(criteria, "c4_save_roundtrip", where)
        and c5_ok
        # Порог 16,7 мс при 60 кадрах/с. 16,7 записано десятичной дробью, поэтому
        # границей служит точное 167/10, а не float 16.7 (см. test_boundaries_are_exact).
        and host_frame <= Fraction(167, 10)
        and _flag(criteria, "c7_no_hardcoded_strings", where)
        and _flag(criteria, "c7_locale_en_ru_complete", where)
    )


def validate_round(round_data) -> dict:
    """Проверить строение протокола; вернуть нормализованный раунд."""
    where = "round"
    round_data = _object(round_data, where)

    roster = _array(round_data.get("roster"), f"{where}/roster")
    if len(roster) != ROUND_SIZE:
        raise ProtocolError(
            f"{where}/roster: Р33 counts exactly {ROUND_SIZE} external testers "
            f"(a sixth tester is never added), got {len(roster)}"
        )
    slots = []
    for index, item in enumerate(roster):
        slots.append(_text(item, f"{where}/roster/{index}"))
    duplicates = sorted({slot for slot in slots if slots.count(slot) > 1})
    if duplicates:
        raise ProtocolError(f"{where}/roster: duplicate testers {duplicates}")

    build_sha = round_data.get("build_sha")
    if not isinstance(build_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", build_sha.strip()):
        raise ProtocolError(f"{where}/build_sha: expected a full 40-hex commit SHA")

    if not _flag(round_data, "frozen_before_start", where):
        raise ProtocolError(f"{where}/frozen_before_start: roster, build SHA and scenario must be fixed before the start")
    if not _flag(round_data, "neutral_lead_script", where):
        raise ProtocolError(f"{where}/neutral_lead_script: the lead's scenario must be neutral")
    if not _flag(round_data, "criteria_frozen_before_start", where):
        raise ProtocolError(f"{where}/criteria_frozen_before_start: technical failure criteria must be fixed before the start")
    if not _flag(round_data, "decisions_recorded_before_count", where):
        raise ProtocolError(f"{where}/decisions_recorded_before_count: slot decisions must be recorded before the count")

    unusable = not _check_technical(round_data.get("technical"))
    criteria_ok = check_criteria(round_data.get("criteria"))

    records = _array(round_data.get("slots"), f"{where}/slots")
    seen = {}
    normalized = []
    for index, raw in enumerate(records):
        record_where = f"{where}/slots/{index}"
        raw = _object(raw, record_where)
        name = _text(raw.get("slot"), f"{record_where}/slot")
        if name in seen:
            raise ProtocolError(f"{record_where}: duplicate slot record for {name!r}")
        if name not in slots and raw.get("in_round", True) is not False:
            # Строка помощника или участника команды допустима только вне знаменателя.
            raise ProtocolError(f"{record_where}: {name!r} is not in the fixed roster of {ROUND_SIZE} testers")
        seen[name] = record_where
        normalized.append(_normalize_record(raw, record_where, slots, name))

    missing = [slot for slot in slots if slot not in seen]
    if missing:
        raise ProtocolError(f"{where}/slots: every tester stays in the denominator, missing records for {missing}")

    window_closes = None
    for record in normalized:
        close = record["started_at"] + WINDOW_SECONDS if record["started_at"] is not None else None
        record["window_closes_at"] = close
        if close is not None:
            window_closes = close if window_closes is None else max(window_closes, close)

    outcome = evaluate({**round_data, "technical_ok": not unusable, "criteria_ok": criteria_ok}, normalized)
    return {
        **round_data,
        "technical_ok": not unusable,
        "criteria_ok": criteria_ok,
        "window_closes_at": window_closes,
        "slots": normalized,
        "result": outcome,
    }


def _normalize_record(raw: dict, where: str, roster: list, name: str) -> dict:
    role = _text(raw.get("role", "external"), f"{where}/role")
    if role not in ("external", "team"):
        raise ProtocolError(f"{where}/role: expected 'external' or 'team', got {role!r}")

    assigned = raw.get("assigned_slot", name)
    if assigned is not None and not isinstance(assigned, str):
        raise ProtocolError(f"{where}/assigned_slot: expected a string or null")

    in_round = raw.get("in_round", True)
    if not isinstance(in_round, bool):
        raise ProtocolError(f"{where}/in_round: expected true or false, got {in_round!r}")

    previous = raw.get("previous_unusable_round", False)
    if not isinstance(previous, bool):
        raise ProtocolError(f"{where}/previous_unusable_round: expected true or false, got {previous!r}")

    technical = {}
    for key in TECHNICAL_FIELDS:
        technical[key] = _flag(raw, key, where)

    record = {
        "slot": name,
        "role": role,
        "assigned_slot": assigned,
        "in_round": in_round,
        "previous_unusable_round": previous,
        "started_at": _time(raw, "started_at", where, required=False),
        "initiative_at": _time(raw, "initiative_at", where, required=False),
        "run3_control_at": _time(raw, "run3_control_at", where, required=False),
        "reason": _optional_text(raw, "reason", where),
        "technical": technical,
        "personal": {key: _flag(raw, key, where) for key in PERSONAL_FIELDS},
        "confirmation": {key: _flag(raw, key, where) for key in CONFIRMATION_FIELDS},
        "ignored": {key: _flag(raw, key, where) for key in IGNORED_FIELDS},
    }

    if "personal_initiative" not in raw and any(raw.get(key) for key in PERSONAL_FIELDS[1:]):
        raise ProtocolError(f"{where}/personal_initiative: required flag is missing")

    flags = {key: _flag(raw, key, where) for key in REQUIRED_ZEROS}
    # Завершение двух забегов — предпосылка личной инициативы в третьем забеге.
    if record["personal"]["personal_initiative"] and not (flags["run1_completed"] and flags["run2_completed"]):
        raise ProtocolError(
            f"{where}: personal initiative is impossible before both first runs are completed"
        )
    if flags["run3_started"] and record["run3_control_at"] is None:
        raise ProtocolError(f"{where}/run3_control_at: required when the third run started")
    if flags["run3_started"] and record["initiative_at"] is None:
        raise ProtocolError(f"{where}/initiative_at: required when the third run started")
    if record["initiative_at"] is not None and record["started_at"] is not None:
        if record["initiative_at"] < record["started_at"]:
            raise ProtocolError(f"{where}/initiative_at: initiative precedes the first run start")
    if record["run3_control_at"] is not None and record["initiative_at"] is not None:
        if record["run3_control_at"] < record["initiative_at"]:
            raise ProtocolError(f"{where}/run3_control_at: third-run control precedes the initiative")
    record.update(flags)
    return record


def _personal_check(round_data: dict, record: dict) -> tuple[bool, str | None]:
    """Доказана ли личная инициатива и получено ли управление в третьем забеге."""
    personal = record["personal"]
    confirmation = record["confirmation"]
    if not personal["personal_initiative"]:
        return False, "initiative.not_personal"
    # Проверки идут в порядке определения «сам начал третий забег»: сначала
    # исключённые способы старта (подсказка, автопереход/сейв, сиблинг, кооп),
    # только потом штампик «запросил сам», чтобы причина не подменялась.
    if not personal["run3_not_solicited"]:
        return False, "initiative.solicited_by_lead"
    if not confirmation["lead_declined_to_solicit"]:
        return False, "initiative.lead_did_solicit"
    if not personal["run3_not_save_loaded"]:
        return False, "initiative.save_loaded"
    if not personal["run3_not_sibling"]:
        return False, "initiative.sibling_transfer"
    if not personal["coop_independent"]:
        return False, "initiative.coop_shared_start"
    if not personal["run3_requested_by_tester"]:
        return False, "initiative.not_requested_by_tester"
    if not personal["ready_confirmed"]:
        return False, "initiative.not_ready_in_coop"
    if not confirmation["requested_by_tester"]:
        return False, "initiative.not_confirmed_by_record"
    if not record["run3_started"] or not record["run3_control_granted"]:
        return False, "run3.no_control"
    if record["run3_control_at"] is None:
        return False, "run3.no_control_time"

    if record["started_at"] is None:
        return False, "window.no_start"
    if record["run3_control_at"] - record["started_at"] > WINDOW_SECONDS:
        return False, "window.exceeded"
    return True, None


def evaluate(round_data: dict, records: list) -> dict:
    """Пересчитать раунд: вердикт Р33 и строка на каждый слот."""
    roster = list(round_data["roster"])
    unusable = not round_data["technical_ok"]
    rows = []
    credited = 0
    denied = 0

    for record in records:
        name = record["slot"]
        credited_here, code = _personal_check(round_data, record)
        evidence = record["initiative_at"]
        row = {
            "slot": name,
            "credited": False,
            "code": None,
            "reason": None,
            "initiative_at": evidence,
            "run3_started_at": record["run3_control_at"],
            "window_seconds": (
                record["run3_control_at"] - record["started_at"]
                if record["started_at"] is not None and record["run3_control_at"] is not None
                else None
            ),
        }

        if record["role"] == "team":
            row.update(code="out_of_scope", reason=REASON_TEXT["out_of_scope"])
        elif not record["in_round"]:
            row.update(code="out_of_round", reason=REASON_TEXT["out_of_round"])
        elif record["previous_unusable_round"]:
            row.update(code="out_of_scope", reason="не входит в повторный раунд: тестер непригодного раунда")
        elif record["assigned_slot"] != name:
            row.update(code="out_of_round", reason=REASON_TEXT["out_of_round"])
        elif unusable:
            row.update(code="round_unusable", reason=REASON_TEXT["round_unusable"])
        elif not credited_here:
            row.update(code=code, reason=_slot_reason(code, record))
        else:
            row.update(credited=True, reason="зачтено: подтверждённая личная инициатива и получение управления в забеге 3")

        if row["credited"]:
            credited += 1
        elif row["code"] == "round_unusable":
            # В непригодном раунде ни один слот не получает ни зачёт, ни 0.
            pass
        elif row["code"] not in ("out_of_scope", "out_of_round"):
            denied += 1
        rows.append(row)

    accounted = [record["slot"] for record in records
                 if record["role"] == "external" and record["in_round"]
                 and record["assigned_slot"] == record["slot"]
                 and not record["previous_unusable_round"]]
    # Повторный раунд набирает новых 5 тестеров, поэтому в знаменателе ровно 5
    # внешних тестеров: ни шестой, ни лишний слот раунд не расширяют.
    if len(accounted) > ROUND_SIZE:
        raise ProtocolError(
            f"round/slots: the round must account for exactly {ROUND_SIZE} external testers, "
            f"got {len(accounted)}: {sorted(accounted)}"
        )
    if not unusable and len(accounted) < ROUND_SIZE:
        raise ProtocolError(
            f"round/slots: the denominator is {ROUND_SIZE} testers, only {len(accounted)} are accountable; "
            "an unfinished or withdrawn tester stays in the denominator with result 0"
        )

    if not round_data["criteria_ok"]:
        eligible, verdict = False, "ineligible"
    elif unusable:
        eligible, verdict = False, "unusable"
    else:
        eligible = True
        verdict = "pass" if credited >= PASS_THRESHOLD else "fail"

    return {
        "eligible": eligible,
        "verdict": verdict,
        "reason": REASON_TEXT.get("technical_criteria" if verdict == "ineligible"
                                  else "round_unusable" if verdict == "unusable"
                                  else "round_completed"),
        "credited": credited,
        "denied": denied,
        "denominator": ROUND_SIZE,
        "threshold": PASS_THRESHOLD,
        "summary": f"{credited}/{ROUND_SIZE}" if not unusable else "непригоден",
        "rows": rows,
    }


def _slot_reason(code: str, record: dict) -> str:
    text = {
        "initiative.not_personal": "нет подтверждённой личной инициативы",
        "initiative.not_requested_by_tester": "третий забег не выбран и не запрошен тестером",
        "initiative.solicited_by_lead": "третий забег предложен ведущим — не считается",
        "initiative.lead_did_solicit": "ведущий звал начать третий забег — не считается",
        "initiative.save_loaded": "третий забег загружен из сейва — не считается",
        "initiative.sibling_transfer": "переход к сиблингу не является новым забегом",
        "initiative.not_ready_in_coop": "готовность в коопе не подтверждена",
        "initiative.coop_shared_start": "общий старт в коопе не доказывает личного желания",
        "initiative.not_confirmed_by_record": "инициатива не подтверждена записью и журналом",
        "run3.no_control": "управление в третьем забеге фактически не получено",
        "run3.no_control_time": "не зафиксирован момент получения управления в третьем забеге",
        "window.no_start": "не зафиксировано первое получение управления в первом забеге",
        "window.exceeded": "окно 90 мин от первого получения управления истекло — результат 0",
    }[code]
    reason = record["reason"]
    return f"{text}{': ' + reason if reason else ''}"


def recount_protocol(data) -> dict:
    """Пересчитать протокол: метаданные + все раунды по порядку.

    Принимается либо полный протокол ``{"schema_version": 1, "rounds": [...]}``,
    либо одиночный объект раунда с ``roster`` — так проще считать один раунд.
    """
    data = _object(data, "protocol")
    if "rounds" not in data and "roster" in data:
        rounds = [data]
    else:
        version = data.get("schema_version")
        if not _is_int(version) or version != SCHEMA_VERSION:
            raise ProtocolError(f"protocol/schema_version: expected {SCHEMA_VERSION}, got {version!r}")
        rounds = _array(data.get("rounds"), "protocol/rounds")
    if not rounds:
        raise ProtocolError("protocol/rounds: at least one round is required")

    results = []
    for index, round_data in enumerate(rounds):
        try:
            results.append(validate_round(round_data))
        except ProtocolError as error:
            raise ProtocolError(f"rounds/{index}: {error}") from error
    return {"schema_version": SCHEMA_VERSION, "rounds": results}


def build_report(data) -> dict:
    """Детерминированный отчёт: те же входные данные дают тот же вывод."""
    recounted = recount_protocol(data)
    rounds = []
    for index, item in enumerate(recounted["rounds"]):
        result = item["result"]
        rounds.append({
            "index": index,
            "build_sha": item["build_sha"],
            "verdict": result["verdict"],
            "eligible": result["eligible"],
            "summary": result["summary"],
            "credited": result["credited"],
            "denied": result["denied"],
            "denominator": result["denominator"],
            "threshold": result["threshold"],
            "reason": result["reason"],
            "technical_ok": item["technical_ok"],
            "criteria_ok": item["criteria_ok"],
            "window_closes_at": item["window_closes_at"],
            "rows": result["rows"],
            "ignored_fields": _ignored_summary(item),
            "excluded": _excluded_summary(item),
        })
    return {"schema_version": SCHEMA_VERSION, "rounds": rounds}


def _ignored_summary(round_data: dict) -> dict:
    """Поля, которые на зачёт не влияют, но отмечены в протоколе."""
    noted = {}
    for record in round_data["slots"]:
        for key, value in record["ignored"].items():
            if value:
                noted.setdefault(key, []).append(record["slot"])
    return {key: {"reason": IGNORED_REASONS[key], "slots": sorted(noted[key])}
            for key in IGNORED_REASONS if key in noted}


def _excluded_summary(round_data: dict) -> list:
    """Слоты, которые не попали в знаменатель, с причиной."""
    rows = {row["slot"]: row for row in round_data["result"]["rows"]}
    return [
        {"slot": record["slot"], "code": rows[record["slot"]]["code"],
         "reason": rows[record["slot"]]["reason"]}
        for record in round_data["slots"]
        if rows[record["slot"]]["code"] in ("out_of_scope", "out_of_round")
    ]


def render_report(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False, allow_nan=False) + "\n"


def digest(report: dict) -> str:
    """SHA-256 детерминированного отчёта — для сверки двух независимых подсчётов."""
    payload = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# --------------------------------------------------------------------------- CLI


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Пересчитать самостоятельные старты третьего забега по Р33 из протокола kill-теста.",
    )
    parser.add_argument("protocol", type=Path, help="JSON-протокол раунда (см. tools/recount/README.md)")
    parser.add_argument("--json", action="store_true", help="вывести отчёт JSON вместо сводки")
    parser.add_argument("--allow-comments", action="store_true",
                        help="пропускать строки, начинающиеся с // или #")
    args = parser.parse_args(argv)

    try:
        data = load_protocol(args.protocol, allow_comments=args.allow_comments)
        report = build_report(data)
    except ProtocolError as error:
        print(f"FAIL: {_one_line(error)}", file=sys.stderr)
        return 1
    except (ValueError, ArithmeticError, RecursionError) as error:
        print(f"FAIL: {_one_line(error)}", file=sys.stderr)
        return 1

    if args.json:
        sys.stdout.write(render_report(report))
    else:
        for item in report["rounds"]:
            print(f"round {item['index']}: verdict={item['verdict']} result={item['summary']} "
                  f"credited={item['credited']}/{item['denominator']} — {item['reason']}")
        print(f"sha256={digest(report)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
