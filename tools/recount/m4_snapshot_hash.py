#!/usr/bin/env python3.12
# -*- coding: utf-8 -*-
"""Пересчёт всех SHA-256 из architecture/m4-snapshot-hash-oracles.md.

Синтетический вход, канонизация ksnap-canon/1, SHA-256. Unity и Sim.Core не запускаются.
Предложение QA-формы, не production-хэш (О-1 открыт).
CLI: без аргументов — синтетический набор; --spec — сверка таблиц;
--snapshot FILE [--expected-sha256 HEX] — проверка внешнего снимка.
Коды: 0 PASS, 1 FAIL (оракул не совпал), 2 ERROR (вход/CLI/IO).
Алгоритмы и синтетические случаи адаптированы из раздела 15 спецификации;
документ и его исполняемый блок во время пересчёта не требуются.
"""
import argparse
import copy
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys

sys.dont_write_bytecode = True

M64 = (1 << 64) - 1


# --- StableHash / Pcg32 / RngStreams: независимый пересчёт алгоритма из sim/Sim.Core ---
def fnv(data, h=14695981039346656037):
    for b in data:
        h = ((h ^ b) * 1099511628211) & M64
    return h


def mix64(z):
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M64
    return z ^ (z >> 31)


def stream_seed(run_seed, name):
    return mix64(fnv(name.encode(), fnv(int(run_seed).to_bytes(8, "little"))))


class Pcg32:
    def __init__(self, init_state, init_seq):
        self.state, self.inc = 0, ((init_seq << 1) | 1) & M64
        self.next(); self.state = (self.state + init_state) & M64; self.next()

    def next(self):
        old, self.state = self.state, (self.state * 6364136223846793005 + self.inc) & M64
        x, rot = (((old >> 18) ^ old) >> 27) & 0xFFFFFFFF, old >> 59
        return ((x >> rot) | (x << ((-rot) & 31))) & 0xFFFFFFFF


def stream(run_seed, name, draws):
    seed = stream_seed(run_seed, name)
    gen = Pcg32(seed, mix64(seed ^ 0x9E3779B97F4A7C15))
    for _ in range(draws):
        gen.next()
    return {"name": name, "state": "0x%016x" % gen.state, "inc": "0x%016x" % gen.inc, "draws": draws}


# --- канонизация ksnap-canon/1 ---
class CanonError(Exception):
    pass


H32, H64, NAME = re.compile(r"0x[0-9a-fA-F]{8}\Z"), re.compile(r"0x[0-9a-fA-F]{16}\Z"), re.compile(r"[a-z0-9._]+\Z")


def strict_loads(text):
    def hook(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise CanonError("duplicate object key %r" % key)
            out[key] = value
        return out
    def reject(token):
        raise CanonError("invalid JSON constant " + token)
    try:
        return json.loads(text, object_pairs_hook=hook, parse_float=Decimal,
                          parse_constant=reject)
    except (ValueError, RecursionError) as error:
        raise CanonError(str(error)) from error


def keys(obj, allowed, path, optional=()):
    if not isinstance(obj, dict):
        raise CanonError(path + ": object required")
    extra = sorted(set(obj) - set(allowed) - set(optional))
    missing = sorted(set(allowed) - set(optional) - set(obj))
    if extra or missing:
        raise CanonError("%s: unexpected %r missing %r" % (path, extra, missing))


def num(obj, key, path):
    value = obj[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise CanonError(path + ": integer required")
    return value


def text(obj, key, path):
    value = obj[key]
    if not isinstance(value, str) or not value:
        raise CanonError(path + ": non-empty string required")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        raise CanonError(path + ": unpaired surrogate")
    return value


def f32(value, path):
    if isinstance(value, str):
        if not H32.match(value):
            raise CanonError(path + ": float must be number or 0xHHHHHHHH")
        return value.lower()
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise CanonError(path + ": float must be number or 0xHHHHHHHH")
    try:
        packed = struct.pack("<f", float(value))
    except (OverflowError, ValueError):
        raise CanonError(path + ": does not fit binary32")
    if not math.isfinite(float(value)) or Decimal.from_float(struct.unpack("<f", packed)[0]) != Decimal(value):
        raise CanonError("%s: %r is not exactly representable in binary32" % (path, value))
    return "0x%08x" % struct.unpack("<I", packed)[0]


def vec(value, path):
    keys(value, ["x", "y", "z"], path)
    return {a: f32(value[a], path + "/" + a) for a in "xyz"}


def pigs(value, path):
    if not isinstance(value, list) or not value:
        raise CanonError(path + ": non-empty array required")
    out, seen = [], set()
    for i, pig in enumerate(value):
        p = "%s/%d" % (path, i)
        keys(pig, ["id", "position", "velocity", "controllerPeerId"], p)
        pid = num(pig, "id", p + "/id")
        if pid in seen:
            raise CanonError(p + "/id: duplicate pig id")
        seen.add(pid)
        out.append({"id": pid, "position": vec(pig["position"], p + "/position"),
                    "velocity": vec(pig["velocity"], p + "/velocity"),
                    "controllerPeerId": num(pig, "controllerPeerId", p + "/controllerPeerId")})
    return sorted(out, key=lambda x: x["id"])


def events(value, path):
    if not isinstance(value, list):
        raise CanonError(path + ": array required")
    out = []
    for i, event in enumerate(value):
        p = "%s/%d" % (path, i)
        keys(event, ["kind", "subjectId", "detailId"], p)
        out.append({"kind": num(event, "kind", p + "/kind"),
                    "subjectId": num(event, "subjectId", p + "/subjectId"),
                    "detailId": text(event, "detailId", p + "/detailId")})
    return out


def states(value, path):
    if not isinstance(value, list):
        raise CanonError(path + ": array required")
    out, seen = [], set()
    for i, item in enumerate(value):
        p = "%s/%d" % (path, i)
        keys(item, ["id", "state"], p)
        sid = num(item, "id", p + "/id")
        if sid in seen:
            raise CanonError(p + "/id: duplicate id")
        seen.add(sid)
        out.append({"id": sid, "state": text(item, "state", p + "/state")})
    return sorted(out, key=lambda x: x["id"])


def vote(value, path):
    keys(value, ["voteId", "kind", "options", "ballots", "countdownEndTick"], path)
    options = value["options"]
    if (not isinstance(options, list) or not options
            or any(not isinstance(x, str) or not x for x in options)
            or len(set(options)) != len(options)):
        raise CanonError(path + "/options: unique non-empty array required")
    for option in options:
        text({"option": option}, "option", path + "/options")
    if not isinstance(value["ballots"], list):
        raise CanonError(path + "/ballots: array required")
    ballots, seen = [], set()
    for i, ballot in enumerate(value["ballots"]):
        p = "%s/ballots/%d" % (path, i)
        keys(ballot, ["peerId", "option"], p)
        peer = num(ballot, "peerId", p + "/peerId")
        if peer in seen or ballot["option"] not in options:
            raise CanonError(p + ": duplicate peer or option outside options")
        seen.add(peer)
        ballots.append({"peerId": peer, "option": text(ballot, "option", p + "/option")})
    return {"voteId": num(value, "voteId", path + "/voteId"), "kind": text(value, "kind", path + "/kind"),
            "options": list(options), "ballots": sorted(ballots, key=lambda x: x["peerId"]),
            "countdownEndTick": num(value, "countdownEndTick", path + "/countdownEndTick")}


def shared_rng(value, path):
    keys(value, ["runSeed", "streams"], path)
    if not isinstance(value["streams"], list):
        raise CanonError(path + "/streams: array required")
    out, seen = [], set()
    for i, item in enumerate(value["streams"]):
        p = "%s/streams/%d" % (path, i)
        keys(item, ["name", "state", "inc", "draws"], p)
        name = text(item, "name", p + "/name")
        if not NAME.match(name) or name in seen:
            raise CanonError(p + "/name: [a-z0-9._] and unique in v1")
        seen.add(name)
        if not isinstance(item["state"], str) or not isinstance(item["inc"], str) or not H64.match(item["state"]) or not H64.match(item["inc"]) or num(item, "draws", p + "/draws") < 0:
            raise CanonError(p + ": state/inc 0x+16 hex, draws >= 0")
        out.append({"name": name, "state": item["state"].lower(), "inc": item["inc"].lower(),
                    "draws": item["draws"]})
    return {"runSeed": num(value, "runSeed", path + "/runSeed"), "streams": sorted(out, key=lambda x: x["name"])}


DOMAIN = ["domain", "tick", "tickHz", "pigs", "events", "privateWorld", "sharedRng", "ephemeral"]


def canonicalize(doc):
    keys(doc, DOMAIN, "/", optional=("ephemeral",))
    if doc["domain"] != "sim.snapshot.full/1":
        raise CanonError("/domain: expected 'sim.snapshot.full/1'")
    world = doc["privateWorld"]
    keys(world, ["doorStates", "alarmStates", "vote"], "/privateWorld")
    return {"domain": doc["domain"], "tick": num(doc, "tick", "/tick"), "tickHz": num(doc, "tickHz", "/tickHz"),
            "pigs": pigs(doc["pigs"], "/pigs"), "events": events(doc["events"], "/events"),
            "privateWorld": {"doorStates": states(world["doorStates"], "/privateWorld/doorStates"),
                             "alarmStates": states(world["alarmStates"], "/privateWorld/alarmStates"),
                             "vote": vote(world["vote"], "/privateWorld/vote")},
            "sharedRng": shared_rng(doc["sharedRng"], "/sharedRng")}


def quote(s):
    out = ['"']
    for ch in s:
        code = ord(ch)
        out.append({'"': '\\"', "\\": "\\\\"}.get(ch, "\\u%04x" % code if code < 0x20 else ch))
    return "".join(out) + '"'


def encode(value):
    if isinstance(value, dict):
        return "{" + ",".join(quote(k) + ":" + encode(value[k]) for k in sorted(value)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(encode(x) for x in value) + "]"
    if isinstance(value, str):
        return quote(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    raise CanonError("canonical domain contains %r" % (value,))


def full_hash(doc):
    return hashlib.sha256(encode(canonicalize(doc)).encode("utf-8")).hexdigest()


def projection(doc, step=0.25):
    doc = canonicalize(doc)
    if not isinstance(step, (int, float)) or isinstance(step, bool) or not math.isfinite(step) or step <= 0:
        raise CanonError("projection step must be positive and finite")
    def q(v):
        if isinstance(v, str):
            v = struct.unpack("<f", struct.pack("<I", int(v, 16)))[0]
        return "0x%08x" % struct.unpack("<I", struct.pack("<f", round(float(v) / step) * step))[0]
    return {"domain": "sim.snapshot.public/1", "tick": doc["tick"], "quantizationStep": q(step),
            "pigs": sorted(({"id": p["id"], "position": {a: q(p["position"][a]) for a in "xyz"},
                             "velocity": {a: q(p["velocity"][a]) for a in "xyz"},
                             "controllerPeerId": p["controllerPeerId"]} for p in doc["pigs"]),
                           key=lambda x: x["id"])}


def public_hash(doc, step=0.25):
    return hashlib.sha256(encode(projection(doc, step)).encode("utf-8")).hexdigest()


# --- синтетический полный снимок S0 на тике 120 ---
def snapshot(run_seed=439, herd=3, humans=5, levelgen=2, tick=120, extra=None):
    streams = [stream(run_seed, "herd", herd), stream(run_seed, "ai.humans", humans),
               stream(run_seed, "levelgen", levelgen)]
    if extra:
        streams.append(stream(run_seed, extra, 0))
    return {
        "domain": "sim.snapshot.full/1", "tick": tick, "tickHz": 30,
        "pigs": [
            {"id": 11, "position": {"x": 1.25, "y": 0.5, "z": -2.75},
             "velocity": {"x": 0.125, "y": -0.25, "z": 0.5}, "controllerPeerId": 7},
            {"id": 22, "position": {"x": -4.5, "y": 1.75, "z": 8.25},
             "velocity": {"x": -0.5, "y": 0.25, "z": -0.125}, "controllerPeerId": 0}],
        "events": [{"kind": 2, "subjectId": 3, "detailId": "qa.door.open"},
                   {"kind": 3, "subjectId": 4, "detailId": "qa.alarm.active"}],
        "privateWorld": {
            "doorStates": [{"id": 3, "state": "open"}],
            "alarmStates": [{"id": 4, "state": "active"}],
            "vote": {"voteId": 5, "kind": "qa.route", "options": ["qa.left", "qa.right"],
                     "ballots": [{"peerId": 9, "option": "qa.right"}, {"peerId": 7, "option": "qa.left"}],
                     "countdownEndTick": 130}},
        "sharedRng": {"runSeed": run_seed, "streams": streams},
        "ephemeral": {
            "capturedAtUtc": "2026-12-13T10:00:00Z",
            "net": {"rttMs": 42, "lossPercent": 2, "quantizationStep": 0.25},
            "render": {"interpolationDelayMs": 100, "frameIndex": 987654},
            "guest": {"localPredictionOffsetCm": 0},
            "provenance": {"buildSha": "synthetic-build-a", "runtime": "synthetic"}}}


def poke(doc, pointer, value):
    tokens = pointer.strip("/").split("/")
    target = doc
    for token in tokens[:-1]:
        target = target[int(token)] if isinstance(target, list) else target[token]
    if isinstance(target, list):
        target.append(copy.deepcopy(value)) if tokens[-1] == "-" else target.__setitem__(int(tokens[-1]), copy.deepcopy(value))
    else:
        target[tokens[-1]] = copy.deepcopy(value)
    return doc


def variant(*pairs):
    doc = copy.deepcopy(S0)
    for pointer, value in pairs:
        poke(doc, pointer, value)
    return doc


def rev(value):
    if isinstance(value, dict):
        return {key: rev(value[key]) for key in reversed(list(value))}
    if isinstance(value, list):
        return [rev(item) for item in value]
    return value


S0 = snapshot()
H0 = "4d59d731894e149a816d9ff0843e7f37050f634343568795648610861cce949c"

EQUAL = [
    ("A01", "обратный порядок ключей во всех объектах", lambda: rev(S0)),
    ("A02", "отступ 4 пробела и CRLF в тексте входа", lambda: strict_loads(json.dumps(S0, indent=4).replace("\n", "\r\n"))),
    ("A03", "обратный порядок pigs во входе", lambda: poke(copy.deepcopy(S0), "/pigs", list(reversed(S0["pigs"])))),
    ("A04", "обратный порядок sharedRng.streams", lambda: poke(copy.deepcopy(S0), "/sharedRng/streams", list(reversed(S0["sharedRng"]["streams"])))),
    ("A05", "иная запись чисел: 1.2500, -27.5e-1, 12.5e-2", lambda: strict_loads(rewrite(S0, [
        ('"x": 1.25', '"x": 1.2500'), ('"z": -2.75', '"z": -27.5e-1'), ('"x": 0.125', '"x": 12.5e-2')]))),
    ("A06", "экранирование точек как \\u002e в detailId", lambda: strict_loads(rewrite(S0, [
        ('"qa.door.open"', '"qa\\u002edoor\\u002eopen"')]))),
    ("A07", "обратный порядок vote.ballots", lambda: poke(copy.deepcopy(S0), "/privateWorld/vote/ballots", list(reversed(S0["privateWorld"]["vote"]["ballots"])))),
    ("C01", "ephemeral.capturedAtUtc 10:00:00Z → 10:07:31Z", lambda: variant(("/ephemeral/capturedAtUtc", "2026-12-13T10:07:31Z"))),
    ("C02", "ephemeral.net.rttMs 42 → 5, lossPercent 2 → 9", lambda: variant(("/ephemeral/net/rttMs", 5), ("/ephemeral/net/lossPercent", 9))),
    ("C03", "ephemeral.net.quantizationStep 0.25 → 0.125", lambda: variant(("/ephemeral/net/quantizationStep", 0.125))),
    ("C04", "ephemeral.render.interpolationDelayMs 100 → 250, frameIndex → 1", lambda: variant(("/ephemeral/render/interpolationDelayMs", 250), ("/ephemeral/render/frameIndex", 1))),
    ("C05", "ephemeral.guest.localPredictionOffsetCm 0 → 37", lambda: variant(("/ephemeral/guest/localPredictionOffsetCm", 37))),
    ("C06", "ephemeral.provenance.buildSha synthetic-build-a → b", lambda: variant(("/ephemeral/provenance/buildSha", "synthetic-build-b"))),
    ("E01", "повторная канонизация уже канонического документа", lambda: canonicalize(S0)),
    ("E02", "сохранение в текст и загрузка со свежими ephemeral", lambda: strict_loads(json.dumps(variant(
        ("/ephemeral/capturedAtUtc", "2026-12-13T11:59:59Z"), ("/ephemeral/net/rttMs", 0),
        ("/ephemeral/net/lossPercent", 0), ("/ephemeral/render/frameIndex", 424242),
        ("/ephemeral/provenance/buildSha", "synthetic-build-c"))))),
]

SENSITIVE = [
    ("B01", "pig 11 position.x 1.25 → 1.5", lambda: variant(("/pigs/0/position/x", 1.5))),
    ("B02", "pig 22 velocity.z -0.125 → 0.125", lambda: variant(("/pigs/1/velocity/z", 0.125))),
    ("B03", "pig 11 controllerPeerId 7 → 8", lambda: variant(("/pigs/0/controllerPeerId", 8))),
    ("B04", "pig 22 id 22 → 23", lambda: variant(("/pigs/1/id", 23))),
    ("B05", "дверь 3 state open → closed", lambda: variant(("/privateWorld/doorStates/0/state", "closed"))),
    ("B06", "бюллетень peer 7 qa.left → qa.right", lambda: variant(("/privateWorld/vote/ballots/1/option", "qa.right"))),
    ("B07", "vote.countdownEndTick 130 → 131", lambda: variant(("/privateWorld/vote/countdownEndTick", 131))),
    ("B08", "sharedRng herd: 3 → 4 броска", lambda: snapshot(herd=4)),
    ("B09", "sharedRng.runSeed 439 → 440", lambda: snapshot(run_seed=440)),
    ("B10", "добавлено событие PigCaught/11", lambda: poke(copy.deepcopy(S0), "/events/-", {"kind": 1, "subjectId": 11, "detailId": "qa.caught"})),
    ("B11", "события переставлены местами", lambda: poke(copy.deepcopy(S0), "/events", list(reversed(S0["events"])))),
    ("B12", "tick 120 → 121", lambda: snapshot(tick=121)),
    ("B13", "добавлен поток ai.raiders без бросков", lambda: snapshot(extra="ai.raiders")),
    ("B14", "добавлена третья свинья id 33", lambda: poke(copy.deepcopy(S0), "/pigs/-", {
        "id": 33, "position": {"x": 0.0, "y": 0.0, "z": 0.0},
        "velocity": {"x": 0.0, "y": 0.0, "z": 0.0}, "controllerPeerId": 0})),
    ("B15", "добавлена дверь 6 с тем же state open", lambda: poke(copy.deepcopy(S0), "/privateWorld/doorStates/-", {"id": 6, "state": "open"})),
]


def rewrite(doc, pairs):
    text = json.dumps(doc)
    for old, new in pairs:
        assert old in text, old
        text = text.replace(old, new)
    return text



EXPECTED_SENSITIVE = {'B01': 'ae00914a629f560529cf240e49a833577cacaa5716bf14d53ecfd6179a2dbe7b',
 'B02': '05c6f64735620d462f1713d56f802595eb6d47a3aaefb84afd85ee5f87aa3731',
 'B03': '87c516e67a76dde1849625e09b1658e18749c16796ce679855d6f26433e4376c',
 'B04': '9a1008ff28bde6d197f6f9a756370c1c5523695f65d3f92673885a7e44aa9031',
 'B05': '20c0d10afcf9cd6c1363581b7bc95e616ef9449fd0ce07881470653ee088f635',
 'B06': 'be1b2a5c537f994a1ca2388d8cd612cbe44315d82f769b0c67a3c2915f4d74e3',
 'B07': '07fe1b741986ef9af2019ab84fe60f95ae2b28f075272794923f8c80cb9a1b40',
 'B08': '4193846d052271c3951a2950f1832944a2a1cfdacd907fee418fae30ce4bbae2',
 'B09': '9df3233cc9ea2d9fd0ebc1b29340c0ce5a5c9c366e6807888aebe1d8e0387201',
 'B10': 'e131b9d2ccb452015ff424f076241275a6ef5bcb5f616fc9b4f1344571a1077d',
 'B11': 'ebf55b48617457403b5dbb7b9e21c6a58a7ff6d5ebc5bcaf9b5b8a5927c3b5b9',
 'B12': '0d9961f30ab796ae3f620bb7c4dd648c7fd090e2c1624e0584f3a135c91e6e0b',
 'B13': '03525905926f75735147efe73cf64cd33b2a97805e27de63422ea587364aa00d',
 'B14': '2b31d1e9f41602e673d1e5f5033c2d2abd9c0811edad8d9c06ea2e2a048dc95c',
 'B15': '3afb5edeea81bdb5ebd6b408858cb1a1e1125494a8967caf02ef3b6f932d3411'}
EXPECTED_S0_BYTES = b'{"domain":"sim.snapshot.full/1","events":[{"detailId":"qa.door.open","kind":2,"subjectId":3},{"detailId":"qa.alarm.active","kind":3,"subjectId":4}],"pigs":[{"controllerPeerId":7,"id":11,"position":{"x":"0x3fa00000","y":"0x3f000000","z":"0xc0300000"},"velocity":{"x":"0x3e000000","y":"0xbe800000","z":"0x3f000000"}},{"controllerPeerId":0,"id":22,"position":{"x":"0xc0900000","y":"0x3fe00000","z":"0x41040000"},"velocity":{"x":"0xbf000000","y":"0x3e800000","z":"0xbe000000"}}],"privateWorld":{"alarmStates":[{"id":4,"state":"active"}],"doorStates":[{"id":3,"state":"open"}],"vote":{"ballots":[{"option":"qa.left","peerId":7},{"option":"qa.right","peerId":9}],"countdownEndTick":130,"kind":"qa.route","options":["qa.left","qa.right"],"voteId":5}},"sharedRng":{"runSeed":439,"streams":[{"draws":5,"inc":"0x0d7cdc8e6eee2fd7","name":"ai.humans","state":"0x0015557bec772888"},{"draws":3,"inc":"0xfcad1179e5099051","name":"herd","state":"0xd8d84ff5e1ab9982"},{"draws":2,"inc":"0x8bccf7f6890b172d","name":"levelgen","state":"0xd7e0c28559caf1f5"}]},"tick":120,"tickHz":30}'

# Frozen reference via closed-form LCG advance; 12 unique rows used by fixtures.
RNG_ORACLES = [(439, 'herd', 0, '0xec0e7cc354a7376f', '0xfcad1179e5099051'),
 (439, 'ai.humans', 0, '0xac81ea7e1d35ccf1', '0x0d7cdc8e6eee2fd7'),
 (439, 'levelgen', 0, '0xf9543a10f5076787', '0x8bccf7f6890b172d'),
 (439, 'herd', 3, '0xd8d84ff5e1ab9982', '0xfcad1179e5099051'),
 (439, 'ai.humans', 5, '0x0015557bec772888', '0x0d7cdc8e6eee2fd7'),
 (439, 'levelgen', 2, '0xd7e0c28559caf1f5', '0x8bccf7f6890b172d'),
 (439, 'herd', 4, '0x6f1548f3a2050a2b', '0xfcad1179e5099051'),
 (439, 'ai.humans', 6, '0xe8951ef11423c7bf', '0x0d7cdc8e6eee2fd7'),
 (439, 'ai.raiders', 0, '0xf144c4b3c3a0d46c', '0x6c14ecd6ee07fc41'),
 (440, 'herd', 3, '0x2c2c2e5fed0e2387', '0xab87ed04f0769c9b'),
 (440, 'ai.humans', 5, '0x86fb5863dfcf05e8', '0x19de11fe553e4211'),
 (440, 'levelgen', 2, '0x8009e65fd7b6dd5d', '0x3bb5d7deeea7a6e3')]

PUBLIC_SHA = '9c66ffb6471db18172f5cf8dbf4bfcf36a7102ce8eab6d966d47036400b4855a'
EXTRA_SHA = {
    'H01a': H0, 'H01b': 'ea0288188f5b6831adbb72a76dcb680ada48fae5690cad6152112a8097b969bf',
    'H02a': H0, 'H02b': '26fcfa2b16c07e2a386e357a445223456b0989b409aa280093905ded00f99ae3',
    'H03': PUBLIC_SHA, 'D01a': H0,
    'D01b': '04040a6fdde56824e10c9022c596bd0b34137e4b1bf02d2764b54365b58716fb',
    'D01p': PUBLIC_SHA,
}


def canonical_bytes(doc):
    return encode(canonicalize(doc)).encode('utf-8')


def check_spec(source, expected):
    """Read prose tables only; never import or execute the document's code block."""
    failures = []
    # Sections 6--9 contain one table each. Require every ID exactly once,
    # so both a removed row and a duplicate row are visible.
    for group, section in [('A', 6), ('C', 7), ('E', 8), ('B', 9)]:
        match = re.search(r'^## ' + str(section) + r'\..*?\n(.*?)(?=^## )', source, re.M | re.S)
        body = match.group(1) if match else ''
        rows = re.findall(r'^\| `(' + group + r'\d\d)`.*$', body, re.M)
        wanted = sorted(k for k in expected if re.fullmatch(group + r'\d\d', k))
        if sorted(rows) != wanted:
            failures.append('spec group ' + group + ': missing, extra or duplicate rows')
        for line in body.splitlines():
            case = re.match(r'^\| `(' + group + r'\d\d)`', line)
            if case and re.findall(r'`([a-f0-9]{64})`', line) != [expected.get(case[1])]:
                failures.append('spec hash mismatch: ' + case[1])
    for section, labels in [(5, ['S0']), (10, ['H01', 'H02', 'H03']), (11, ['D01'])]:
        match = re.search(r'^## ' + str(section) + r'\..*?\n(.*?)(?=^## )', source, re.M | re.S)
        body = match.group(1) if match else ''
        if section == 5:
            if H0 not in body:
                failures.append('spec S0 missing hash')
            continue
        for label in labels:
            lines = [line for line in body.splitlines() if line.startswith('| `' + label + '`')]
            wanted = ([H0, EXTRA_SHA['H01b']] if label == 'H01' else
                      [H0, EXTRA_SHA['H02b']] if label == 'H02' else
                      [PUBLIC_SHA] if label == 'H03' else
                      [H0, PUBLIC_SHA, EXTRA_SHA['D01b'], PUBLIC_SHA])
            actual = [h for line in lines for h in re.findall(r'`([a-f0-9]{64})`', line)]
            if actual != wanted:
                failures.append('spec hash/row mismatch: ' + label)
    return failures


def recount(spec=None):
    """Recount fixed synthetic fixtures against literal, independently frozen oracles."""
    hashes = {'S0': full_hash(snapshot())}
    expected = {'S0': H0, **{f'{group}{i:02}': H0 for group, count in [('A', 7), ('C', 6), ('E', 2)]
                             for i in range(1, count + 1)}, **EXPECTED_SENSITIVE, **EXTRA_SHA}
    for key, _, make in EQUAL + SENSITIVE:
        hashes[key] = full_hash(make())
    hidden_rng = snapshot(humans=6)
    hidden_world = variant(('/privateWorld/alarmStates/0/state', 'resolved'))
    rounded = variant(('/pigs/0/position/x', 1.28125))
    hashes.update(H01a=full_hash(S0), H01b=full_hash(hidden_rng),
                  H02a=full_hash(S0), H02b=full_hash(hidden_world),
                  H03=public_hash(S0), D01a=full_hash(S0),
                  D01b=full_hash(rounded), D01p=public_hash(rounded))
    failures = [key + ': SHA-256 mismatch' for key in expected if hashes.get(key) != expected[key]]
    if set(hashes) != set(expected):
        failures.append('fixture inventory mismatch')
    if canonical_bytes(snapshot()) != EXPECTED_S0_BYTES:
        failures.append('S0 canonical bytes mismatch')
    if any(public_hash(d) != PUBLIC_SHA for d in (hidden_rng, hidden_world)):
        failures.append('H03 projection must be blind')
    rejects = [
        ('R01', lambda: strict_loads('{"domain":"a","domain":"b"}')),
        ('R02', lambda: full_hash(variant(('/pigs/0/position/w', 0)))),
        ('R03', lambda: full_hash(variant(('/pigs/0/position/x', 1.1)))),
        ('R04', lambda: full_hash(variant(('/pigs/1/id', 11)))),
        ('R05', lambda: full_hash(snapshot(extra='Herd Stream'))),
    ]
    rejected = {}
    for key, make in rejects:
        try:
            make()
        except CanonError as error:
            rejected[key] = str(error)
        else:
            failures.append(key + ': invalid input accepted')
    rng = []
    for seed, name, draws, state, inc in RNG_ORACLES:
        actual = stream(seed, name, draws)
        rng.append({'seed': seed, **actual})
        if (actual['state'], actual['inc']) != (state, inc):
            failures.append('RNG mismatch: %s/%s/%s' % (seed, name, draws))
    if spec is not None:
        failures.extend(check_spec(spec, expected))
    return {'status': 'FAIL' if failures else 'PASS', 'exit_code': int(bool(failures)),
            'canonicalForm': 'ksnap-canon/1', 'scope': 'synthetic QA oracle; O-1 remains open',
            'hashes': hashes, 'canonical_bytes': len(canonical_bytes(snapshot())),
            'rng': rng, 'rejected': rejected, 'errors': failures}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spec', type=Path, help='Also verify prose tables in the source Markdown')
    parser.add_argument('--snapshot', type=Path, help='Hash a strict UTF-8 JSON snapshot instead of the suite')
    parser.add_argument('--expected-sha256', help='Compare snapshot to this SHA-256 (mismatch exits 1)')
    args = parser.parse_args(argv)
    try:
        if args.expected_sha256 and not re.fullmatch('[a-f0-9]{64}', args.expected_sha256):
            raise CanonError('expected SHA-256 must be 64 lowercase hex characters')
        if args.snapshot:
            if args.spec:
                raise CanonError('--spec and --snapshot are mutually exclusive')
            doc = strict_loads(args.snapshot.read_text(encoding='utf-8'))
            digest = full_hash(doc)
            failed = args.expected_sha256 is not None and digest != args.expected_sha256
            result = {'status': 'FAIL' if failed else 'PASS', 'exit_code': int(failed),
                      'sha256': digest, 'canonical_hex': canonical_bytes(doc).hex(),
                      'errors': ['SHA-256 mismatch'] if failed else []}
        else:
            if args.expected_sha256:
                raise CanonError('--expected-sha256 requires --snapshot')
            result = recount(args.spec.read_text(encoding='utf-8') if args.spec else None)
    except (OSError, UnicodeError, CanonError, RecursionError) as error:
        result = {'status': 'ERROR', 'exit_code': 2, 'errors': [str(error)]}
    # ASCII transport is intentional: diagnostic paths may contain Unicode even
    # when the console encoding is CP1251. Canonical bytes remain UTF-8.
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
