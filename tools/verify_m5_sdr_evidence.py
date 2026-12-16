#!/usr/bin/env python3
"""CLI-валидатор карточки свидетельств межрегиональных SDR-сессий M5.

Протокол: pig-game-base/testing/m5-sdr-session-evidence.md (задача #493),
валидатор — задача #1214, M5-TOOLS-SDR-EVIDENCE-CHECK.

Проверяет: schemaVersion, testSessionId, разные макрорегионы хоста и гостя,
selectedTransport == 'sdr' для зачёта SDR (CONFIRMED_SDR), UTC-метки с
миллисекундами и отсутствие секретов/токенов/ключей активации/IP.

Usage: python3 tools/verify_m5_sdr_evidence.py [--quiet] card.json
Коды возврата: 0 — карточка валидна, 1 — нарушения, 2 — ошибка использования.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import json
import re
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = 1
TRANSPORTS = ("sdr", "direct", "unknown")
JOIN_OUTCOMES = ("ok", "fail", "timeout", "cancel")
VERDICTS = (
    "CONFIRMED_SDR",
    "UNCONFIRMED",
    "FAILED_JOIN",
    "FAIL_TRANSPORT",
    "FAIL_SESSION",
    "REJECTED_PRIVACY",
    "BLOCKED",
    "NOT_RUN",
)
PASS_VERDICT = "CONFIRMED_SDR"

UTC_MS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
STEAMID64_RE = re.compile(r"\b7656119\d{10}\b")
ACTIVATION_KEY_RE = re.compile(r"\b[A-Z0-9]{5}(?:-[A-Z0-9]{5}){2,}\b")
URL_CREDENTIALS_RE = re.compile(r"[?&](?:token|key|code|secret|password)=", re.IGNORECASE)
# Имена полей, значение которых не должно попадать в карточку (сравнение по
# буквенно-цифровому остатку имени, чтобы не ловить «author»/«authority»).
SECRET_FIELD_NAMES = {
    "token",
    "accesstoken",
    "authtoken",
    "auth",
    "secret",
    "password",
    "passwd",
    "joincode",
    "activationkey",
    "apikey",
    "lobbycode",
}


def _check_utc(errors, path, value, required=True):
    if value is None:
        if required:
            errors.append(f"{path}: отсутствует обязательная UTC-метка")
        return None
    if not isinstance(value, str) or not UTC_MS_RE.match(value):
        errors.append(
            f"{path}: UTC-метка должна быть ISO-8601 с миллисекундами и Z, "
            f"получено {value!r}"
        )
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        errors.append(f"{path}: недопустимая календарная дата/время: {value!r}")
        return None


def _field_is_secret(key):
    return re.sub(r"[^a-z0-9]", "", str(key).lower()) in SECRET_FIELD_NAMES


def _privacy_violations(card):
    errors = []
    serialized = json.dumps(card, ensure_ascii=False, default=str)
    for match in IPV4_RE.finditer(serialized):
        errors.append(f"privacy: найден IP-адрес {match.group(0)!r}")
    for match in STEAMID64_RE.finditer(serialized):
        errors.append(f"privacy: найден SteamID64 {match.group(0)!r}")
    for match in ACTIVATION_KEY_RE.finditer(serialized):
        errors.append(f"privacy: похоже на ключ активации {match.group(0)!r}")
    for match in URL_CREDENTIALS_RE.finditer(serialized):
        errors.append("privacy: URL содержит credential-параметр (token/key/code/secret/password)")
    stack = [("", card)]
    while stack:
        prefix, node = stack.pop()
        if isinstance(node, dict):
            for key, value in node.items():
                path = f"{prefix}.{key}" if prefix else str(key)
                if _field_is_secret(key) and value not in (None, "", [], {}):
                    errors.append(f"privacy: поле {path!r} не должно попадать в карточку")
                stack.append((path, value))
        elif isinstance(node, list):
            for index, item in enumerate(node):
                stack.append((f"{prefix}[{index}]", item))
    return errors


def _verify_top_level(card, errors):
    if not isinstance(card, dict):
        errors.append("карточка: ожидается JSON-объект")
        return False
    version = card.get("schemaVersion")
    if version != SCHEMA_VERSION or isinstance(version, bool):
        errors.append(
            f"schemaVersion: ожидается {SCHEMA_VERSION}, получено {version!r}"
        )
    if not isinstance(card.get("synthetic"), bool):
        errors.append("synthetic: обязательное булево поле")
    if not card.get("planVersion"):
        errors.append("planVersion: обязательное непустое поле")
    participants = card.get("participants")
    if not isinstance(participants, list) or not participants:
        errors.append("participants: обязательный непустой список")
        participants = []
    observations = card.get("observations")
    if not isinstance(observations, list) or not observations:
        errors.append("observations: обязательный непустой список")
        observations = []
    return True


def _verify_participants(card, errors):
    slots = {}
    seen = set()
    has_host = False
    for index, participant in enumerate(card.get("participants") or []):
        path = f"participants[{index}]"
        if not isinstance(participant, dict):
            errors.append(f"{path}: ожидается объект")
            continue
        slot = participant.get("slot")
        role = participant.get("role")
        region = participant.get("region")
        if not isinstance(slot, str) or not slot:
            errors.append(f"{path}.slot: обязательная непустая строка")
        elif slot in seen:
            errors.append(f"{path}.slot: дубликат слота {slot!r}")
        else:
            seen.add(slot)
            slots[slot] = participant
        if role == "host":
            has_host = True
        elif role != "guest":
            errors.append(f"{path}.role: ожидается 'host' или 'guest', получено {role!r}")
        if not isinstance(region, str) or not region:
            errors.append(f"{path}.region: обязательный непустой макрорегион")
    if not has_host:
        errors.append("participants: нет участника с ролью 'host'")
    return slots


def _verify_observation(obs, index, slots, errors, session_ids):
    path = f"observations[{index}]"
    if not isinstance(obs, dict):
        errors.append(f"{path}: ожидается объект")
        return
    session_id = obs.get("testSessionId")
    if not isinstance(session_id, str) or not session_id:
        errors.append(f"{path}.testSessionId: обязательная непустая строка")
    elif session_id in session_ids:
        errors.append(f"{path}.testSessionId: дубликат {session_id!r}")
    else:
        session_ids.add(session_id)
    if not isinstance(obs.get("attemptId"), str) or not obs["attemptId"]:
        errors.append(f"{path}.attemptId: обязательная непустая строка")

    join = obs.get("join")
    if not isinstance(join, dict):
        errors.append(f"{path}.join: обязательный объект")
        join = {}
    pressed = _check_utc(errors, f"{path}.join.pressedUtc", join.get("pressedUtc"))
    result = _check_utc(errors, f"{path}.join.resultUtc", join.get("resultUtc"))
    if pressed is not None and result is not None and result < pressed:
        errors.append(f"{path}.join: resultUtc должен быть не раньше pressedUtc")
    outcome = join.get("outcome")
    if outcome not in JOIN_OUTCOMES:
        errors.append(
            f"{path}.join.outcome: ожидается один из {JOIN_OUTCOMES}, получено {outcome!r}"
        )

    play_started = _check_utc(errors, f"{path}.playStartedUtc", obs.get("playStartedUtc"), required=False)
    ended = _check_utc(errors, f"{path}.endedUtc", obs.get("endedUtc"), required=False)
    if play_started is not None and ended is not None and play_started > ended:
        errors.append(f"{path}: endedUtc должен быть не раньше playStartedUtc")
    if play_started is not None and result is not None and play_started < result:
        errors.append(f"{path}.playStartedUtc: начало игры не может быть раньше результата входа")

    edge = obs.get("edge")
    if not isinstance(edge, dict):
        errors.append(f"{path}.edge: обязательный объект")
        edge = {}
    edge_slots = edge.get("slots")
    if not isinstance(edge_slots, list) or len(edge_slots) != 2:
        errors.append(f"{path}.edge.slots: ожидается пара слотов ребра H–G")
        edge_slots = []
    resolved = []
    for slot in edge_slots:
        if slot not in slots:
            errors.append(f"{path}.edge.slots: неизвестный слот {slot!r}")
        else:
            resolved.append(slots[slot])
    if len(resolved) == 2:
        if not any(p.get("role") == "host" for p in resolved):
            errors.append(f"{path}.edge.slots: ребро должно содержать слот хоста (role='host')")
        regions = [p.get("region") for p in resolved]
        if all(isinstance(r, str) and r for r in regions) and regions[0] == regions[1]:
            errors.append(
                f"{path}.edge.region: хост и гость в одном макрорегионе {regions[0]!r}; "
                "межрегиональная сессия требует разные регионы"
            )

    transport = edge.get("selectedTransport")
    if transport not in TRANSPORTS:
        errors.append(
            f"{path}.edge.selectedTransport: ожидается один из {TRANSPORTS}, получено {transport!r}"
        )
    verdict = obs.get("verdict")
    if verdict not in VERDICTS:
        errors.append(f"{path}.verdict: недопустимое значение {verdict!r}")

    if verdict == PASS_VERDICT:
        if transport != "sdr":
            errors.append(
                f"{path}: вердикт {PASS_VERDICT} требует selectedTransport='sdr', "
                f"получено {transport!r}"
            )
        evidence = edge.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            errors.append(
                f"{path}.edge.evidence: {PASS_VERDICT} требует транспортное свидетельство"
            )
        if not isinstance(edge.get("relayPop"), str) or not edge["relayPop"]:
            errors.append(f"{path}.edge.relayPop: {PASS_VERDICT} требует relay-PoP")
        if play_started is None:
            errors.append(f"{path}.playStartedUtc: {PASS_VERDICT} требует начало игры")

    for d_index, disconnect in enumerate(obs.get("disconnects") or []):
        if isinstance(disconnect, dict):
            _check_utc(errors, f"{path}.disconnects[{d_index}].tUtc", disconnect.get("tUtc"))


def verify_card(card):
    """Возвращает список нарушений; пустой список — карточка валидна."""
    errors = []
    if not _verify_top_level(card, errors):
        return errors
    slots = _verify_participants(card, errors)
    session_ids = set()
    for index, obs in enumerate(card.get("observations") or []):
        _verify_observation(obs, index, slots, errors, session_ids)
    errors.extend(_privacy_violations(card))
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Валидатор карточки свидетельств межрегиональных SDR-сессий M5"
    )
    parser.add_argument("card", help="путь к JSON-карточке свидетельств")
    parser.add_argument(
        "--quiet", action="store_true", help="не печатать список нарушений"
    )
    args = parser.parse_args(argv)
    try:
        card = json.loads(Path(args.card).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"ERROR: не удалось прочитать карточку: {exc}", file=sys.stderr)
        return 2
    errors = verify_card(card)
    if not errors:
        print("OK: карточка свидетельств M5 SDR валидна")
        return 0
    if not args.quiet:
        for error in errors:
            print(f"VIOLATION: {error}")
        print(f"FAIL: нарушений: {len(errors)}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
