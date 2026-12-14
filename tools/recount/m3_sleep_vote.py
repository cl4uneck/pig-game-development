"""Recount B13's first sleep transition for a single day.

Run with Python 3.12+ and a UTF-8 JSON report path. Supply these fields:

- participants: map of pig IDs to "player" or "npc". The roster is fixed for
  the report, with exactly 1, 2 or 4 active players. Include each pig expected
  to sleep, including any NPC participating in the transition.
- end_s: inclusive end of the observation, in elapsed game-time seconds.
- events: nonempty array of {"time_s": seconds, "actor": pig ID, "vote":
  "yes" | "no" | "withdraw"}. Supply attempted actions in nondecreasing order
  through end_s. Keep log order for events sharing a timestamp. NPC actions
  are ignored. Model a withdrawn ballot as silence from the vote opening.
- observed_sleep: null when no sleep was observed by end_s, or {"time_s":
  seconds, "fatigue": {pig ID: {"before": number, "after": number}}}. Sample
  fatigue immediately before and after the transition, on the 0–100 scale.

The first eligible "yes" opens the co-op vote. Explicit refusals after cleaning
remain in effect until changed. An expiring countdown is applied before input
at the same instant, and before a simultaneous silence timeout. The expected
sleep time in the result is a string (an exact number of seconds), or null.
Exit codes are 0 for PASS, 1 for disagreement, and 2 for invalid evidence.
"""

import argparse
from decimal import Decimal
from fractions import Fraction
import json
from math import isfinite
from pathlib import Path
import sys


CLEANING_END_S = 510
SILENCE_S = 30
MAJORITY_S = 10
UNANIMOUS_S = 3
SLEEP_RECOVERY = 60
FATIGUE_MAX = 100


def object_fields(value, where, *fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError(f"{where}: expected object with fields {', '.join(fields)}")


def number(value, where):
    if type(value) not in (int, float, Decimal):
        raise ValueError(f"{where}: expected a finite nonnegative number")
    if type(value) is not int:
        approximate = float(value)
        if not isfinite(approximate) or (approximate == 0 and value != 0):
            raise ValueError(f"{where}: expected a finite representable number")
    if value < 0:
        raise ValueError(f"{where}: expected a nonnegative number")
    # JSON decimals stay exact across the cleaning, silence and countdown boundaries.
    return Fraction(str(value) if type(value) is float else value)


def read_events(raw_events, participants, end_s):
    if not isinstance(raw_events, list) or not raw_events:
        raise ValueError("events: expected a nonempty array")
    events = []
    previous_s = 0
    for index, event in enumerate(raw_events):
        where = f"events[{index}]"
        object_fields(event, where, "time_s", "actor", "vote")
        time_s = number(event["time_s"], f"{where}.time_s")
        if not previous_s <= time_s <= end_s:
            raise ValueError(f"{where}.time_s: times must be ordered and within end_s")
        actor = event["actor"]
        if not isinstance(actor, str) or actor not in participants:
            raise ValueError(f"{where}.actor: expected a participant ID")
        vote = event["vote"]
        if vote not in ("yes", "no", "withdraw"):
            raise ValueError(f"{where}.vote: expected yes, no or withdraw")
        events.append((time_s, actor, vote))
        previous_s = time_s
    return events


def read_sleep(observed, end_s):
    if observed is None:
        return None, {}
    object_fields(observed, "observed_sleep", "time_s", "fatigue")
    time_s = number(observed["time_s"], "observed_sleep.time_s")
    if time_s > end_s:
        raise ValueError("observed_sleep.time_s: must be within end_s")
    fatigue = observed["fatigue"]
    if not isinstance(fatigue, dict):
        raise ValueError("observed_sleep.fatigue: expected a map of participant IDs")
    values = {}
    for actor, sample in fatigue.items():
        where = f"observed_sleep.fatigue[{actor!r}]"
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError(f"{where}: expected a nonempty participant ID")
        object_fields(sample, where, "before", "after")
        before = number(sample["before"], f"{where}.before")
        after = number(sample["after"], f"{where}.after")
        if max(before, after) > FATIGUE_MAX:
            raise ValueError(f"{where}: fatigue must be within 0–{FATIGUE_MAX}")
        values[actor] = (before, after)
    return time_s, values


class CoopVote:
    def __init__(self, player_count):
        self.player_count = player_count
        self.ballots = {}
        self.opened_at = None
        self.silence_elapsed = False
        self.duration = None
        self.deadline = None

    def cast(self, time_s, actor, vote):
        if vote == "withdraw":
            self.ballots.pop(actor, None)
        else:
            self.ballots[actor] = vote
        if self.opened_at is None and vote == "yes":
            self.opened_at = time_s
        self.update_countdown(time_s)

    def update_countdown(self, time_s):
        yes = sum(vote == "yes" for vote in self.ballots.values())
        voters = len(self.ballots) if self.silence_elapsed else self.player_count
        duration = None
        if yes and yes == voters:
            duration = UNANIMOUS_S
        elif yes * 2 > voters:
            duration = MAJORITY_S
        if duration != self.duration:
            self.duration = duration
            self.deadline = time_s + duration if duration is not None else None

    def advance(self, time_s):
        if self.opened_at is not None and not self.silence_elapsed:
            silence_at = self.opened_at + SILENCE_S
            if silence_at <= time_s and (self.deadline is None or silence_at < self.deadline):
                self.silence_elapsed = True
                self.update_countdown(silence_at)
        if self.deadline is not None and self.deadline <= time_s:
            return self.deadline
        return None


def expected_sleep(events, players, end_s):
    eligible = ((time_s, actor, vote) for time_s, actor, vote in events
                if time_s >= CLEANING_END_S and actor in players)
    if len(players) == 1:
        return next((time_s for time_s, _, vote in eligible if vote == "yes"), None)

    model = CoopVote(len(players))
    for time_s, actor, vote in eligible:
        if (deadline := model.advance(time_s)) is not None:
            return deadline
        model.cast(time_s, actor, vote)
    return model.advance(end_s)


def differences(expected_s, observed_s, participants, fatigue):
    if observed_s is None:
        return [] if expected_s is None else [f"missing sleep: expected sleep at {expected_s} s"]
    if expected_s is None:
        return [f"unexpected sleep at {observed_s} s"]
    reasons = []
    if expected_s != observed_s:
        reasons.append(f"expected sleep at {expected_s} s, observed {observed_s} s")
    if missing := participants - fatigue.keys():
        reasons.append(f"missing participants: {', '.join(sorted(missing))}")
    if extra := fatigue.keys() - participants:
        reasons.append(f"unexpected participants: {', '.join(sorted(extra))}")
    for actor, (before, after) in fatigue.items():
        expected = max(0, before - SLEEP_RECOVERY)
        if after != expected:
            reasons.append(f"{actor}: expected fatigue after sleep {expected}, observed {after}")
    return reasons


def recount(data):
    object_fields(data, "input", "participants", "end_s", "events", "observed_sleep")
    participants = data["participants"]
    if not isinstance(participants, dict) or not participants:
        raise ValueError("participants: expected a nonempty map of pig IDs")
    for actor, kind in participants.items():
        if not isinstance(actor, str) or not actor.strip() or kind not in ("player", "npc"):
            raise ValueError("participants: expected nonempty pig IDs with kind player or npc")
    players = {actor for actor, kind in participants.items() if kind == "player"}
    if len(players) not in (1, 2, 4):
        raise ValueError("participants: expected 1, 2 or 4 players")
    end_s = number(data["end_s"], "end_s")
    events = read_events(data["events"], participants, end_s)
    observed_s, fatigue = read_sleep(data["observed_sleep"], end_s)
    expected_s = expected_sleep(events, players, end_s)
    reasons = differences(expected_s, observed_s, participants.keys(), fatigue)
    return {
        "status": "FAIL" if reasons else "PASS",
        "expected_sleep_s": None if expected_s is None else str(expected_s),
        "reasons": reasons,
    }


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"invalid number {value}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        with args.report.open(encoding="utf-8") as file:
            data = json.load(file, object_pairs_hook=unique_object, parse_float=Decimal,
                             parse_constant=invalid_constant)
        result = recount(data)
    except (OSError, ValueError, ArithmeticError, RecursionError) as error:
        print(json.dumps({"status": "ERROR", "reasons": [str(error)]}))
        return 2
    print(json.dumps(result))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
