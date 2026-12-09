"""Thin wrapper around the `gh` CLI so tools can be tested without GitHub.

Every call names a `key`. With GH_FAKE_DIR set, no process is started:
- the call is appended to $GH_FAKE_DIR/calls.jsonl as {"key", "args"};
- the response is the text of $GH_FAKE_DIR/<key>.json. If the key was already
  used N times and <key>.<N+1>.json exists, that file wins, so tests can return
  a different answer on a second call (e.g. a head sha that moved);
- <key>.error (or <key>.<N+1>.error) makes the call fail with GhError carrying
  its text (tests: e.g. HTTP 422 on a taken lock);
- a missing file is an error, except for write calls (write=True), which
  return an empty string.
"""
import json
import os
import subprocess
from pathlib import Path


class GhError(RuntimeError):
    pass


def _fake(key, args, write):
    root = Path(os.environ["GH_FAKE_DIR"])
    log = root / "calls.jsonl"
    seen = 0
    if log.exists():
        seen = sum(1 for line in log.read_text(encoding="utf-8").splitlines()
                   if json.loads(line)["key"] == key)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"key": key, "args": args}) + "\n")
    for name in (f"{key}.{seen + 1}.error", f"{key}.error"):
        if (root / name).exists():
            raise GhError((root / name).read_text(encoding="utf-8").strip() or "fake error")
    for name in (f"{key}.{seen + 1}.json", f"{key}.json"):
        path = root / name
        if path.exists():
            return path.read_text(encoding="utf-8")
    if write:
        return ""
    raise GhError(f"GH_FAKE_DIR: no canned response {key}.json for gh {' '.join(args)}")


TIMEOUT = 300


def gh(key, args, write=False):
    """Run `gh <args>` and return stdout as text. Raises GhError on failure or timeout."""
    args = [str(a) for a in args]
    if os.environ.get("GH_FAKE_DIR"):
        return _fake(key, args, write)
    try:
        out = subprocess.run(["gh", *args], capture_output=True, text=True,
                             encoding="utf-8", timeout=TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise GhError(f"gh {' '.join(args)}: нет ответа за {TIMEOUT} с") from exc
    except OSError as exc:
        raise GhError(f"gh не запустился: {exc}") from exc
    if out.returncode != 0:
        raise GhError(f"gh {' '.join(args)} -> {out.returncode}: {out.stderr.strip()}")
    return out.stdout


def gh_json(key, args):
    text = gh(key, args)
    return json.loads(text) if text.strip() else None


def gh_paginated(key, endpoint):
    """GET a list endpoint across all pages and return one flat list."""
    pages = gh_json(key, ["api", endpoint, "--paginate", "--slurp"]) or []
    return [item for page in pages for item in (page if isinstance(page, list) else [page])]
