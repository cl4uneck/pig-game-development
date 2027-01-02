"""Bind fresh Unity probe output to the clean full gate. Run from the repository root."""

from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def layout_hash(text):
    value = 14695981039346656037
    for byte in text.encode("utf-8"):
        value = ((value ^ byte) * 1099511628211) % (1 << 64)
    return f"{value:016x}"


def collect():
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    root = Path("Reports")
    gate = json.loads((root / "runs" / head / "unity/gate.json").read_text())
    require(gate["head"] == gate["head_after"] == head and gate["dirty"] is False
            and gate["status"] == "pass" and gate["exit_code"] == 0
            and gate["steps_selected"] == ["recompile", "editmode", "playmode", "build"], "gate")
    start, end = (datetime.fromisoformat(gate[k].replace("Z", "+00:00")).timestamp()
                  for k in ("started_utc", "finished_utc"))

    def load(name):
        path = root / f"m2-{name}.json"
        require(start <= path.stat().st_mtime < end + 1, f"stale {name}")
        return json.loads(path.read_text(encoding="utf-8-sig"))

    inputs = load("manifest")
    manifest = inputs["manifest"]
    pairs = load("pairs")["pairs"]
    raw = load("raw")
    require([row["runSeed"] for row in manifest] == list(range(200)), "seed manifest")
    require(len(raw) == 200 and len(pairs) == 400, "matrix")
    context_hash = sha(inputs["context"])
    for row, observed in zip(manifest, raw):
        seed = row["runSeed"]
        descriptor = json.loads(row["descriptor"])
        require(str(seed) == descriptor["runSeed"] and seed == observed["runSeed"]
                and layout_hash(row["descriptor"]) == row["layoutHash"]
                and descriptor["generationContextHash"] == context_hash, f"layout {seed}")
        require([c["sizeClass"] for c in row["contexts"]] == ["large", "small"]
                and all(c["generationContextHash"] == context_hash for c in row["contexts"]), f"context {seed}")
        for name in ("L1", "L2"):
            report = observed[name]
            require(report["runSeed"] == str(seed) and report["layoutHash"] == row["layoutHash"]
                    and len(report["profiles"]) == 2, f"{name} {seed}")
        for size in ("large", "small"):
            require(any(t.startswith(f"mesh {size} ") for t in observed["trace"]), f"mesh {seed}")
        require(any(t.startswith("ray ") for t in observed["trace"]), f"visibility {seed}")
    transfers = load("transfers")
    for transfer in transfers:
        for side in ("host", "guest"):
            require(sha(transfer[side]) == transfer[side + "LayoutHash"], f"{side} hash")
    return dict(inputs, head=head, dirty=False, startedUtc=gate["started_utc"], pairs=pairs,
                transfers=transfers, controls=load("controls"), raw=raw)


if __name__ == "__main__":
    try:
        result = collect()
    except (OSError, KeyError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        print(json.dumps({"status": "INCOMPLETE", "reason": str(error)}), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result, separators=(",", ":")))
