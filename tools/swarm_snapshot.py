#!/usr/bin/env python3
"""Fast, cached, read-only swarm queue snapshots."""
import sys
sys.dont_write_bytecode = True

import argparse
import copy
import json
import math
import os
import re
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarm_lib as lib
import swarm_queue as queue


class FetchError(Exception):
    pass


def default_cache_path():
    root = (os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_CACHE_HOME"))
    return Path(root or (Path.home() / ("AppData/Local" if os.name == "nt" else ".cache"))) / "pig-game" / "swarm-snapshot-cache.json"


def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lib._atomic_write(path, data)


class CachedGitHub(lib.GitHub):
    def __init__(self, cfg, previous, timeout, runner):
        self.calls = 0
        self.hits = 0
        self.previous = previous
        self.entries = {}
        self.heads = {}
        def counted(args, input_text):
            self.calls += 1
            try:
                rc, out, err = runner(args, input_text, timeout=timeout)
            except (OSError, subprocess.SubprocessError, lib.GitHubError) as exc:
                raise FetchError("gh timeout" if isinstance(exc, subprocess.TimeoutExpired) else "gh transport error") from exc
            if rc and not out.startswith("HTTP/"):
                raise FetchError("gh request failed")
            return rc, out, err
        super().__init__(cfg["queue_repo"], counted)

    def api(self, method, path, fields=None, paginate=False):
        match = re.fullmatch(r"repos/(.+)/pulls/(\d+)/files", path)
        key = (match.group(1), int(match.group(2))) if match else None
        if key and key in self.heads:
            head, base = self.heads[key]
            old = self.previous.get(f"{key[0]}#{key[1]}", {})
            if head and base and old.get("head") == head and old.get("base") == base and isinstance(old.get("files"), list):
                self.hits += 1
                self.entries[f"{key[0]}#{key[1]}"]["files"] = old["files"]
                return 200, copy.deepcopy(old["files"]), {}
        result = super().api(method, path, fields, paginate)
        if result[0] >= 500 or result[0] in (408, 429):
            raise FetchError("GitHub request failed")
        if method == "GET" and path.endswith("/pulls") and result[0] == 200 and isinstance(result[1], list):
            repo = path[6:-6]
            for pr in result[1]:
                key = (repo, pr["number"])
                head, base = (pr.get("head") or {}).get("sha"), (pr.get("base") or {}).get("sha")
                self.heads[key] = (head, base)
                self.entries[f"{repo}#{key[1]}"] = {"head": head, "base": base}
        if key and match and result[0] == 200 and isinstance(result[1], list):
            self.entries[f"{key[0]}#{key[1]}"]["files"] = result[1]
        return result

    def cli(self, *args, input_text=None):
        if len(args) == 7 and args[:2] == ("pr", "view") and args[3] == "-R" and args[5:] == ("--json", "headRefOid,commits,mergeable"):
            key = f"{args[4]}#{args[2]}"
            old = self.previous.get(key, {})
            current = self.entries.get(key, {})
            if (current.get("head") and current.get("base") and old.get("head") == current["head"]
                    and old.get("base") == current["base"] and isinstance(old.get("commits"), list)):
                raw = super().cli(*args[:6], "headRefOid,mergeable", input_text=input_text)
                try:
                    details = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise FetchError("invalid gh pr view json") from exc
                if not isinstance(details, dict) or not queue.valid_mergeable(details.get("mergeable")):
                    raise FetchError("invalid gh pr view response")
                details["commits"] = old["commits"]
                self.hits += 1
                current["commits"] = old["commits"]
                return json.dumps(details)
            raw = super().cli(*args, input_text=input_text)
            try:
                details = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise FetchError("invalid gh pr view json") from exc
            if not isinstance(details, dict) or not queue.valid_mergeable(details.get("mergeable")):
                raise FetchError("invalid gh pr view response")
            if details.get("headRefOid") == current.get("head") and isinstance(details.get("commits"), list):
                current["commits"] = details["commits"]
            return raw
        return super().cli(*args, input_text=input_text)


def run(argv, runner=None, cfg=None, clock=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("poll-fast")
    p.add_argument("--cache-path", default=str(default_cache_path()))
    p.add_argument("--ttl", type=float, default=30)
    p.add_argument("--timeout", type=float, default=10)
    p.add_argument("--out")
    p.add_argument("--config")
    args = parser.parse_args(argv)
    if not math.isfinite(args.ttl) or args.ttl < 0 or not math.isfinite(args.timeout) or args.timeout <= 0:
        return 2, {"ok": False, "error": "ttl must be nonnegative and timeout must be positive"}
    try:
        cfg = cfg if cfg is not None else lib.load_config(args.config)
        now = (clock or lib.utc_now)()
        path = Path(args.cache_path)
        try:
            cache = json.loads(path.read_text(encoding="utf-8"))
            if (cache.get("version") != 1 or cache.get("config") != cfg or
                    not isinstance(cache.get("snapshot"), dict) or not isinstance(cache.get("entries"), dict)):
                raise ValueError("incompatible cache")
            age = (now - lib.parse_iso(cache["cached_at"])).total_seconds()
            if age < 0 or not all(k in cache["snapshot"] for k in ("now", "issues", "prs", "claims", "repos", "queue_repo")):
                raise ValueError("invalid cache")
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            cache, age = None, None
        gh = CachedGitHub(cfg, cache["entries"] if cache else {}, args.timeout, runner or lib.run_gh)
        stale = False
        fresh = False
        reason = None
        if cache and age < args.ttl:
            snap = copy.deepcopy(cache["snapshot"])
            gh.hits += 1
            cached_at = cache["cached_at"]
        else:
            fresh = True
            try:
                snap = queue.collect_snapshot(gh, cfg)
                cached_at = lib.iso((clock or lib.utc_now)())
                age = 0.0
                atomic_write(path, {"version": 1, "config": cfg, "cached_at": cached_at, "snapshot": snap, "entries": gh.entries})
            except (FetchError, lib.GitHubError, queue.QueueError, subprocess.TimeoutExpired) as exc:
                if not cache:
                    return 2, {"ok": False, "error": "snapshot fetch failed; no usable cache"}
                fresh = False
                stale, reason = True, "timeout" if isinstance(exc, subprocess.TimeoutExpired) or str(exc) == "gh timeout" else "network or GitHub request failed"
                snap, cached_at = copy.deepcopy(cache["snapshot"]), cache["cached_at"]
        # `fresh` — снимок собран в этом вызове. Снимок из TTL-кэша или устаревший после сбоя
        # (`stale`) свежим полным не считается: после claim, merge и нарезки нужен
        # `swarm_queue.py snapshot` (или `--ttl 0`).
        snap.update(stale=stale, fresh=fresh, cached_at=cached_at, cache_age_seconds=max(0, age))
        if fresh:
            snap["api"] = lib.api_budget(gh.stats)
        else:
            snap.pop("api", None)
        if stale:
            snap["stale_reason"] = reason
        if args.out:
            atomic_write(args.out, snap)
            return 0, {"gh_calls": gh.calls, "cache_hits": gh.hits, "stale": stale, "fresh": fresh, "out": args.out}
        snap.update(gh_calls=gh.calls, cache_hits=gh.hits)
        return 0, snap
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return 2, {"ok": False, "error": "cannot read configuration or write snapshot"}


def main():
    code, result = run(sys.argv[1:])
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return code


if __name__ == "__main__":
    sys.exit(main())
