#!/usr/bin/env python3
"""M2 synthetic placeholders (no recorded voices or animal distress).

Run with --write to rebuild PCM WAVs, or --check for byte reproduction and
coverage Red-then-Green (missing binding, missing translation, missing file).
Three shared timbres deliberately fit the stub budget: signal = alarm/shout/
votes; presence = worker proximity/passage/occluded conversation; office =
all three death clips. These are placeholders, not final death sequences.
Runtime hookup, spatialization, worker-near looping/stop and occlusion remain
in #125/C6; AudioCueRouter consumes cue IDs, critical flags and subtitle keys.
The presence clip has silent endpoints for looping; no intelligible speech.
Only the ten accepted M2 rows count; full banks wait for the M3 kill test.
Source: pig-game-base/art-audio/m2-audio-stub-coverage.md (2026-12-13).
"""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import wave

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RATE = 22050
EVENTS = (
    "worker.alarm", "worker.near", "vote.open", "vote.result",
    "worker.passage", "worker.shout", "worker.conversation_occluded",
    "death_clip.electric_fence", "death_clip.stampede", "death_clip.fight",
)
# (onset seconds, duration seconds, frequency Hz, peak amplitude).
# Signal starts immediately, at a conservative peak below -12 dBFS.
RECIPES = {
    "signal.wav": (0.32, [(0, .12, 880, .22), (.16, .12, 660, .18)]),
    "presence.wav": (0.80, [(0, .16, 110, .12), (.40, .16, 90, .10)]),
    "office.wav": (0.48, [(0, .035, 1400, .16), (.07, .10, 160, .20),
                          (.25, .055, 420, .18)]),
}


def render(duration, pulses):
    pcm = bytearray()
    for frame in range(round(duration * RATE)):
        t = frame / RATE
        sample = 0.0
        for onset, length, frequency, amplitude in pulses:
            u = t - onset
            if 0 < u < length:
                envelope = math.sin(math.pi * u / length) ** 2
                sample += amplitude * envelope * math.sin(2 * math.pi * frequency * u)
        pcm.extend(struct.pack("<h", round(32767 * sample)))
    output = io.BytesIO()
    with wave.open(output, "wb") as clip:
        clip.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        clip.writeframes(pcm)
    return output.getvalue()


def check():
    registry = {r["path"]: r for line in (ROOT / "assets/provenance.jsonl").read_text().splitlines()
                if line.strip() for r in [json.loads(line)]}
    for name, recipe in RECIPES.items():
        actual = (HERE / name).read_bytes()
        assert actual == render(*recipe), f"non-reproducible clip: {name}"
        record = registry[f"game/Assets/Audio/{name}"]
        assert record["sha256"] == hashlib.sha256(actual).hexdigest(), name
        assert record["license"] == "CC0-1.0", name
    print("WAV byte reproduction and provenance hashes: PASS", flush=True)
    with tempfile.TemporaryDirectory(prefix="pig-audio-stub-") as temp:
        directory = Path(temp)
        required = directory / "required.json"
        required.write_text(json.dumps(EVENTS))
        bank = json.loads((HERE / "stub-m2.json").read_text())
        assert set(bank["event-map"]) == set(EVENTS)
        command = [sys.executable, str(ROOT / "tools/audio/coverage.py"),
                   "--required", str(required), "--clips-dir", str(HERE),
                   "--provenance", str(ROOT / "assets/provenance.jsonl")]

        def run(label, mapping, loc, expected):
            path = directory / "bank.json"
            path.write_text(json.dumps(mapping))
            print(label, flush=True)
            result = subprocess.run(command + ["--bank", str(path), "--loc", str(loc)],
                                    capture_output=True, text=True)
            print(result.stdout, end="", flush=True)
            assert result.returncode == expected, result.stderr

        missing = json.loads(json.dumps(bank))
        del missing["event-map"]["worker.alarm"]
        run("RED: deleted alarm binding", missing, HERE / "a11y.csv", 1)
        with (HERE / "a11y.csv").open(newline="") as source:
            reader = csv.DictReader(source)
            columns, rows = reader.fieldnames, list(reader)
        rows[0]["ru"] = ""
        broken_loc = directory / "a11y.csv"
        with broken_loc.open("w", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
        run("RED: deleted Russian caption", bank, broken_loc, 1)
        missing_file = json.loads(json.dumps(bank))
        missing_file["event-map"]["worker.alarm"]["clip"] = "absent.wav"
        run("RED: missing real clip", missing_file, HERE / "a11y.csv", 1)
        run("GREEN: committed bank with real clip checks", bank, HERE / "a11y.csv", 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", action="store_true")
    action.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.write:
        for filename, recipe in RECIPES.items():
            (HERE / filename).write_bytes(render(*recipe))
    else:
        check()
