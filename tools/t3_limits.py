#!/usr/bin/env python3
"""Show model usage limits from the T3 Code provider cache.

T3 Code periodically probes every enabled provider and writes the result to
~/.t3/caches/<instance>.json. The `usageLimits` block there holds the same
windows the T3 UI shows (Claude: five_hour, seven_day, seven_day_<model>):
used percentage and reset time. The agent itself does not see these numbers,
so this script is the way to check the limit from inside a session.

T3 refreshes the cache only while a T3 window is visible and focused and the
screen is unlocked (background policy "balanced"). During autonomous runs the
Claude cache therefore goes stale. Then the script asks Anthropic directly:
GET https://api.anthropic.com/api/oauth/usage with the Claude Code OAuth token
(macOS Keychain item "Claude Code-credentials" or ~/.claude/.credentials.json).
It is the same request T3 makes; it does not call a model and costs no usage.
The answer is cached in ~/.cache/pig-game/claude-usage.json (limits only, never
the token) and fetched at most once per --api-min-interval seconds
(in every --api mode, also across concurrent runs; the interval is at least 300).

  python3 tools/t3_limits.py                       # table for every provider
  python3 tools/t3_limits.py --provider claudeAgent --threshold 20
  python3 tools/t3_limits.py --provider claudeAgent --weekly-threshold 5 --model claude-sonnet --model claude-opus
  python3 tools/t3_limits.py --json
  python3 tools/t3_limits.py --api never           # T3 cache only

Cache directory priority: --cache-dir, PIG_T3_CACHE_DIR, T3_HOME/caches,
then cache_dir in the UTF-8 JSON object at PIG_T3_LIMITS_CONFIG (default:
~/.config/pig-game/t3-limits.json). Explicit paths are used even if missing.
Otherwise the first existing directory among ~/.t3/caches, APPDATA/t3/caches,
and LOCALAPPDATA/t3/caches is used (falling back to ~/.t3/caches).
The config is read locally; this tool never writes it or stores credentials in it.

Exit code: 0 ok, 10 an applicable window is at or below its threshold,
20 no fresh data (cache missing, stale or provider reports no limits).
Without a threshold the exit code is 0 or 20.
Windows from the Anthropic endpoint go through the same thresholds as T3 windows.
Only limit fields are read; account fields (email, workspace) and the token
are never printed or stored.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/ (tests/test_no_bytecode.py)
import argparse
import json
import http.client
import math
import os
import re
import stat
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

CLAUDE_INSTANCE = "claudeAgent"
USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
KEYCHAIN_SERVICE = "Claude Code-credentials"
DEFAULT_CLI_VERSION = "2.1.0"
MIN_API_INTERVAL = 300  # seconds; the endpoint is asked at most once per 5 minutes, in every mode
HTTP_TIMEOUT = 10.0
# Legacy origin/main holds its file through Keychain lookup (10 s) and HTTP (10 s).
LEGACY_LOCK_STALE_SECONDS = max(120, HTTP_TIMEOUT * 3)
CLAUDE_FAMILIES = {"fable", "haiku", "opus", "sonnet"}

# Unknown identifiers may name a shared pool. Only exclude windows with a known selector.
WEEKLY_MODEL_TOKENS = {
    "seven_day_fable": {"fable"},
    "seven_day_haiku": {"haiku"},
    "seven_day_opus": {"opus"},
    "seven_day_sonnet": {"sonnet"},
    "gemini-weekly": {"gemini"},
    "3p-weekly": {"3p", "claude", "anthropic"},
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(ts: str | None) -> datetime | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def valid_pct(value) -> bool:
    """A used-percent value: a real number (not bool), finite, within 0..100.

    The range is checked before any float conversion, so a huge integer (10**400) is rejected
    instead of raising OverflowError."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return 0 <= value <= 100 and math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def newer(a: str | None, b: str | None) -> bool:
    """True when timestamp a is later than b. A value that does not parse never counts as newer."""
    ta, tb = parse_iso(a), parse_iso(b)
    return ta is not None and tb is not None and ta > tb


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def normalize_windows(raw, now: datetime) -> list[dict]:
    """Valid windows in the output shape; a window with a broken usedPercent is dropped."""
    windows = []
    seen = set()
    for w in raw if isinstance(raw, list) else []:
        if not isinstance(w, dict) or not valid_pct(w.get("usedPercent")):
            continue
        used = w["usedPercent"]
        resets = parse_iso(w.get("resetsAt"))
        reset_passed = resets is not None and resets <= now
        wid = canonical_window_id(_text(w.get("id")), _text(w.get("label")))
        if wid is not None:
            if wid in seen:
                continue
            seen.add(wid)
        windows.append({
            "id": wid,
            "label": _text(w.get("label")) or wid or "?",
            "kind": w.get("kind") if isinstance(w.get("kind"), str) else None,
            "used_pct": used,
            # A window whose reset time already passed has been refilled;
            # the cached percentage is outdated until the next probe.
            "remaining_pct": 100.0 if reset_passed else round(100.0 - used, 6),  # exact for comparisons; shown with 1 decimal
            "resets_at": w.get("resetsAt") if resets else None,
            "resets_in_s": int((resets - now).total_seconds()) if resets and not reset_passed else None,
            "reset_passed": reset_passed,
        })
    return windows


def human_delta(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d}d{h:02d}h"
    if h:
        return f"{h}h{m:02d}m"
    return f"{m}m"


def cache_dir(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser()
    override = os.environ.get("PIG_T3_CACHE_DIR")
    if override:
        return Path(override).expanduser()
    data_dir = os.environ.get("PIG_T3_DATA_DIR") or os.environ.get("T3_USERDATA")
    if data_dir:
        base = Path(data_dir).expanduser()
        return base.parent / "caches" if base.name == "userdata" else base / "caches"
    home = os.environ.get("T3CODE_HOME") or os.environ.get("T3_HOME")
    if home:
        return Path(home).expanduser() / "caches"
    config_override = os.environ.get("PIG_T3_LIMITS_CONFIG")
    config_path = (Path(config_override).expanduser() if config_override else
                   Path.home() / ".config" / "pig-game" / "t3-limits.json")
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if config_override:
            raise ValueError(f"T3 limits config not found: {config_path}") from None
        config = {}
    except (OSError, ValueError):
        raise ValueError(f"T3 limits config must be readable UTF-8 JSON: {config_path}") from None
    if not isinstance(config, dict):
        raise ValueError(f"T3 limits config must be a JSON object: {config_path}")
    if "cache_dir" in config:
        value = config["cache_dir"]
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            raise ValueError(f"T3 limits config cache_dir must be a nonempty path string: {config_path}")
        return Path(value).expanduser()
    candidates = [Path.home() / ".t3" / "caches"]
    for variable in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            candidates.append(Path(base).expanduser() / "t3" / "caches")
    return next((path for path in candidates if path.is_dir()), candidates[0])


def read_providers(directory: Path, only: list[str] | None, max_age: int, now: datetime) -> list[dict]:
    providers = []
    for path in sorted(directory.glob("*.json")):
        # The local Anthropic snapshot may share this directory, but is not a provider.
        if path.resolve() == api_cache_path().resolve():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if path.stem.startswith(("acp-auth-", "acp-model-options-")):
            continue
        if not only and not any(k in data for k in ("status", "models", "usageLimits")):
            continue
        instance = _text(data.get("instanceId")) or path.stem
        driver = _text(data.get("driver"))
        if only:
            if instance not in only and not (driver in only and data.get("enabled") is True):
                continue
        elif not data.get("enabled", True):
            continue
        limits = data.get("usageLimits")
        limits = limits if isinstance(limits, dict) else {}
        checked = parse_iso(limits.get("checkedAt"))
        age = (now - checked).total_seconds() if checked else None
        auth = data.get("auth")
        entry = {
            "provider": instance,
            "name": _text(data.get("displayName")) or instance,
            "plan": _text(auth.get("label")) if isinstance(auth, dict) else None,
            "checked_at": limits.get("checkedAt"),
            "age_s": int(age) if age is not None else None,
            "stale": age is None or age > max_age,
            "windows": normalize_windows(limits.get("windows"), now),
        }
        unavailable = limits.get("unavailable")
        if unavailable:
            detail = unavailable if isinstance(unavailable, dict) else {}
            entry["reason"] = _text(detail.get("reason")) or _text(unavailable) or "unavailable"
            entry["unavailable"] = _text(detail.get("message")) or entry["reason"]
        elif not entry["windows"]:
            entry["reason"] = "no_usage_limits"
            entry["unavailable"] = "no_usage_limits"
        entry["source"] = "t3-cache"
        providers.append((entry, data.get("enabled") is True, driver))
    if only:
        enabled_drivers = {driver for _, enabled, driver in providers if enabled and driver in only}
        providers = [
            item for item in providers
            if item[1] or item[0]["provider"] not in enabled_drivers
        ]
    return [item[0] for item in providers]


# --- Anthropic usage endpoint (fallback when the T3 cache is stale) ---------

def api_cache_path() -> Path:
    override = os.environ.get("PIG_CLAUDE_USAGE_CACHE")
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CACHE_HOME") or "~/.cache"
    return Path(base).expanduser() / "pig-game" / "claude-usage.json"


def _token_from(raw: str | None) -> str | None:
    try:
        token = (json.loads(raw).get("claudeAiOauth") or {}).get("accessToken")
    except (TypeError, ValueError, AttributeError):
        return None
    return token.strip() if isinstance(token, str) and token.strip() else None


def read_oauth_token() -> str | None:
    """Claude Code OAuth access token, or None. Never printed or written anywhere."""
    if sys.platform == "darwin":
        try:
            r = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
                               capture_output=True, text=True, timeout=10)
            token = _token_from(r.stdout.strip()) if r.returncode == 0 else None
            if token:
                return token
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()
    try:
        return _token_from((config / ".credentials.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def cli_version(directory: Path) -> str:
    """Claude Code version for the User-Agent, taken from the T3 cache when present."""
    try:
        version = json.loads((directory / f"{CLAUDE_INSTANCE}.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        version = None
    return version if isinstance(version, str) and re.fullmatch(r"[\w.+-]{1,32}", version) else DEFAULT_CLI_VERSION


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # the bearer token must not follow a redirect
        return None


def fetch_usage(token: str, version: str, timeout: float = HTTP_TIMEOUT) -> dict | None:
    req = urllib.request.Request(USAGE_URL, headers={
        "Authorization": f"Bearer {token}",
        "anthropic-beta": "oauth-2025-04-20",
        "Accept": "application/json",
        "User-Agent": f"claude-cli/{version} (external, cli)",
    })
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as resp:
            data = json.loads(resp.read(1_048_576).decode("utf-8"))
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _model_family(text: str) -> str | None:
    families = CLAUDE_FAMILIES.intersection(re.findall(r"[a-z0-9]+", text.lower()))
    return next(iter(families)) if len(families) == 1 else None


def canonical_window_id(wid: str | None, label: str | None = None) -> str | None:
    prefix = "seven_day_"
    if wid and wid.startswith(prefix):
        suffix = wid[len(prefix):].lower()
        if suffix in CLAUDE_FAMILIES:
            return prefix + suffix
        # Older API caches used "claude" as the ID and kept the model in the label.
        if suffix == "claude" and label:
            family = _model_family(label)
        elif suffix.startswith(("claude-", "claude_")):
            family = _model_family(suffix)
        else:
            family = None
        if family:
            return prefix + family
    return wid


def _reset(value) -> str | None:
    return value if parse_iso(value) else None


def parse_usage(data) -> list[dict]:
    """Windows in the T3 cache shape (id, label, kind, usedPercent, resetsAt) from /api/oauth/usage.

    Any unexpected shape gives an empty list, never an exception."""
    try:
        return _parse_usage(data)
    except Exception:
        return []


def _parse_usage(data: dict) -> list[dict]:
    windows: dict[str, dict] = {}
    items = data.get("limits")
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        used = item.get("percent_precise")
        if not valid_pct(used):
            used = item.get("percent")
        if not valid_pct(used):
            continue
        kind = item.get("kind")
        if kind == "session":
            wid, label, wkind = "five_hour", "Session", "session"
        elif kind == "weekly_all":
            wid, label, wkind = "seven_day", "Weekly", "weekly"
        elif kind == "weekly_scoped":
            scope = item.get("scope")
            model = scope.get("model") if isinstance(scope, dict) else None
            model = model if isinstance(model, dict) else {}
            model_id = _text(model.get("id")) or ""
            name = _text(model.get("display_name")) or model_id
            words = re.findall(r"[a-z0-9]+", name.lower())
            family = _model_family(model_id) or _model_family(name)
            if not family and not words:
                continue
            wid, label, wkind = f"seven_day_{family or words[0]}", f"Weekly · {name}", "weekly"
        else:
            continue
        windows.setdefault(wid, {"id": wid, "label": label, "kind": wkind, "usedPercent": used,
                                 "resetsAt": _reset(item.get("resets_at"))})
    # Mixed answers can contain additional old-style scoped windows. Prefer the
    # precise list value for duplicate IDs, but never drop a top-level-only pool.
    for key, block in data.items():
        wid = canonical_window_id(key)
        if wid in windows:
            continue
        if wid == "five_hour":
            label, wkind = "Session", "session"
        elif wid == "seven_day":
            label, wkind = "Weekly", "weekly"
        elif wid.startswith("seven_day_") and wid[len("seven_day_"):]:
            label, wkind = f"Weekly · {wid[len('seven_day_'):].title()}", "weekly"
        else:
            continue
        if isinstance(block, dict) and valid_pct(block.get("utilization")):
            windows[wid] = {"id": wid, "label": label, "kind": wkind,
                            "usedPercent": block["utilization"], "resetsAt": _reset(block.get("resets_at"))}
    return list(windows.values())


def load_api_cache(path: Path, *, strict: bool = False) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    except OSError:
        if strict:
            raise
        return None
    if not isinstance(data, dict) or not isinstance(data.get("windows"), list):
        return None
    if not parse_iso(data.get("checkedAt")) and not parse_iso(data.get("lastAttemptAt")):
        return None
    # Drop broken windows (NaN, strings, null, out of range); an empty list means "no data".
    data["windows"] = [w for w in data["windows"] if isinstance(w, dict) and valid_pct(w.get("usedPercent"))]
    return data


def save_api_cache(path: Path, snapshot: dict) -> bool:
    """Write the snapshot atomically; False when it could not be written."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".claude-usage-", suffix=".tmp")  # mode 0600
        try:
            try:
                stream = os.fdopen(fd, "w", encoding="utf-8")
            except BaseException:
                os.close(fd)
                raise
            with stream as f:
                json.dump(snapshot, f, ensure_ascii=False)
            # Windows readers may briefly prevent replacement without FILE_SHARE_DELETE.
            for delay in (0.025, 0.05, 0.1, 0.2):
                try:
                    os.replace(tmp, path)
                    return True
                except PermissionError:
                    time.sleep(delay)
            os.replace(tmp, path)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except OSError:
        return False
    return True


def _try_lock(lock: Path) -> int | None:
    """Take a nonblocking OS lock on a persistent file and return its descriptor."""
    fd = None
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
        if os.name == "nt":
            import msvcrt
            # Windows byte-range locks can cover a byte beyond EOF.
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        if fd is not None:
            os.close(fd)
        return None  # never hit the API unguarded


def _unlock(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def _try_legacy_gate(lock: Path) -> bool:
    """Exclude legacy clients at their O_EXCL path while holding the OS lock."""
    try:
        try:
            lock.mkdir(mode=0o700)
        except FileExistsError:
            try:
                previous = lock.lstat()
                if stat.S_ISDIR(previous.st_mode):
                    return True  # adopt the directory left by a previous OS-lock holder
                if not stat.S_ISREG(previous.st_mode) or time.time() - previous.st_mtime <= LEGACY_LOCK_STALE_SECONDS:
                    return False
                # Legacy clients can also reap this file. Check for replacement before unlinking.
                current = lock.lstat()
                if not os.path.samestat(previous, current) or current.st_mtime_ns != previous.st_mtime_ns:
                    return False
                lock.unlink()
            except FileNotFoundError:
                pass  # the file disappeared before we could reap it
            lock.mkdir(mode=0o700)  # a directory also survives the legacy client's unlink()
        return True
    except OSError:
        return False


def _recovery_path(path: Path) -> Path:
    return path.with_name(path.name + ".recovery")


def _api_state(path: Path) -> tuple[dict, dict]:
    primary = load_api_cache(path, strict=True) or {}
    attempt = primary.get("pendingAttempt")
    if attempt:
        recovery = load_api_cache(_recovery_path(path), strict=True)
        if recovery and recovery.get("completedAttempt") == attempt:
            return primary, recovery
    return primary, primary


def _api_result(state: dict) -> dict | None:
    if parse_iso(state.get("checkedAt")) or state.get("pendingAttempt") or state.get("uncertain"):
        return state
    return None


def _read_api_result(path: Path) -> dict | None:
    try:
        return _api_result(_api_state(path)[1])
    except OSError:
        return {"windows": [], "uncertain": True}


def api_usage_limits(directory: Path, min_interval: int = MIN_API_INTERVAL) -> dict | None:
    """A `usageLimits` block from the Anthropic endpoint, using the local cache to throttle requests.

    Reserve before Keychain and again before dispatch; publish the completion
    time under the same lock, even on failure. An interrupted attempt starts
    the cooldown when the next holder discovers it, which bounds its send time.
    """
    min_interval = max(int(min_interval), MIN_API_INTERVAL)
    path = api_cache_path()
    lock = path.with_name(path.name + ".lock")
    fd = _try_lock(lock.with_name(lock.name + ".os"))
    if fd is None:
        return _read_api_result(path)
    release_gate = False
    try:
        if not _try_legacy_gate(lock):
            return _read_api_result(path)

        now = utcnow()
        try:
            primary, state = _api_state(path)
        except OSError:
            return {"windows": [], "uncertain": True}
        if primary.get("pendingAttempt"):
            if state is primary:
                recovered_at = max(now, parse_iso(primary.get("lastAttemptAt")) or now)
                state = {"lastAttemptAt": recovered_at.isoformat(), "windows": [], "uncertain": True}
            else:
                state.pop("completedAttempt")
            if not save_api_cache(path, state):
                return _api_result(state)
            try:
                _recovery_path(path).unlink(missing_ok=True)
            except OSError:
                pass  # any later reservation has a different attempt ID
        release_gate = True
        stamps = (parse_iso(state.get("checkedAt")), parse_iso(state.get("lastAttemptAt")))
        last = max((stamp for stamp in stamps if stamp), default=None)
        if last and (now - last).total_seconds() < min_interval:
            return _api_result(state)

        reserved = {**state, "lastAttemptAt": now.isoformat()}
        reserved.setdefault("windows", [])
        if not save_api_cache(path, reserved):
            return _api_result(state)
        token = read_oauth_token()
        if not token:
            return _api_result(state)
        version = cli_version(directory)

        attempt = uuid.uuid4().hex
        dispatched_at = utcnow()
        pending = {"pendingAttempt": attempt, "lastAttemptAt": dispatched_at.isoformat(), "windows": []}
        # Fence off the previous reading for both versions before any HTTP.
        release_gate = False
        if not save_api_cache(path, pending):
            release_gate = True
            return _api_result(state)
        data = fetch_usage(token, version)
        completed_at = max(dispatched_at, utcnow()).isoformat()
        windows = parse_usage(data) if data else []
        snapshot = {"checkedAt": completed_at, "windows": windows} if windows else reserved
        snapshot["lastAttemptAt"] = completed_at
        release_gate = save_api_cache(path, snapshot)
        if not release_gate:
            # Retain the legacy gate and use a separate path if the primary
            # cannot be replaced. If both writes fail, readers see the fence.
            recovery = {**snapshot, "completedAttempt": attempt}
            save_api_cache(_recovery_path(path), recovery)
        return _api_result(snapshot)
    finally:
        try:
            if release_gate:
                lock.rmdir()
        except OSError:
            pass  # the next holder can adopt the surviving directory
        finally:
            _unlock(fd)


def build_entry(limits: dict, now: datetime, max_age: int, base: dict) -> dict:
    """Provider entry in the same shape read_providers() returns."""
    checked = parse_iso(limits.get("checkedAt"))
    age = (now - checked).total_seconds() if checked else None
    entry = dict(base)
    entry.update({"checked_at": limits.get("checkedAt"), "age_s": int(age) if age is not None else None,
                  "stale": age is None or age > max_age, "windows": normalize_windows(limits.get("windows"), now)})
    entry.pop("unavailable", None)
    entry.pop("reason", None)
    return entry


def with_api_fallback(providers: list[dict], only: list[str] | None, mode: str, directory: Path,
                      now: datetime, max_age: int, min_interval: int) -> list[dict]:
    """Combine valid Claude windows from T3 and the Anthropic API cache."""
    if mode == "never" or (only and CLAUDE_INSTANCE not in only):
        return providers
    current = next((p for p in providers if p["provider"] == CLAUDE_INSTANCE), None)
    current_fresh = current is not None and not current["stale"] and bool(current["windows"])
    cache_only = mode == "auto" and current_fresh
    limits = _read_api_result(api_cache_path()) if cache_only else api_usage_limits(directory, min_interval)
    if not limits:
        return providers
    base = current or {"provider": CLAUDE_INSTANCE, "name": "Claude", "plan": None}
    api = build_entry(limits, now, max_age, base)
    api["source"] = "anthropic-api"
    if limits.get("pendingAttempt") or limits.get("uncertain"):
        entry = {**(current if current_fresh else api), "api_uncertain": True}
    elif current_fresh and (api["stale"] or not api["windows"]):
        return providers
    elif current_fresh and not api["stale"]:
        prefer_t3 = cache_only or newer(current["checked_at"], api["checked_at"])
        preferred, alternate = (current, api) if prefer_t3 else (api, current)
        known_ids = {window["id"] for window in preferred["windows"] if window["id"] is not None}
        extra = [window for window in alternate["windows"] if window["id"] not in known_ids]
        entry = {**preferred, "windows": preferred["windows"] + extra} if extra else preferred
    elif (current is not None and current["windows"] and api["stale"]
          and newer(current.get("checked_at"), api.get("checked_at"))):
        return providers
    else:
        entry = api
    if current is None:
        return [entry] + providers
    return [entry if p is current else p for p in providers]


def window_kind(window: dict) -> str:
    kind = window.get("kind")
    return kind if kind in ("session", "weekly") else "unknown"


def applies_to_models(window: dict, model_tokens: set[str]) -> bool:
    if not model_tokens or window_kind(window) != "weekly":
        return True
    selector = WEEKLY_MODEL_TOKENS.get(window["id"])
    return selector is None or bool(selector & model_tokens)


def split_limits(fresh: list[tuple[dict, dict]], session: float, weekly: float, weekly_finish_only: float) -> dict:
    lowest = {"session": None, "weekly": None}
    reasons = []
    for provider, window in fresh:
        kind = window_kind(window)
        remaining = window["remaining_pct"]
        threshold_kind = "weekly" if kind == "weekly" else "session"
        threshold = weekly if threshold_kind == "weekly" else session
        if lowest[threshold_kind] is None or remaining < lowest[threshold_kind]:
            lowest[threshold_kind] = remaining
        if remaining <= threshold:
            reasons.append({"provider": provider["provider"], "id": window["id"], "kind": kind,
                            "remaining_pct": remaining, "threshold_remaining_pct": threshold})
    weekly_left = lowest["weekly"]
    finish_only = not reasons and weekly_left is not None and weekly_left < weekly_finish_only
    return {
        "session_threshold_remaining_pct": session,
        "weekly_threshold_remaining_pct": weekly,
        "lowest_session_remaining_pct": lowest["session"],
        "lowest_weekly_remaining_pct": lowest["weekly"],
        "stop_reasons": reasons,
        "finish_only": finish_only,
        "economy": not reasons and not finish_only and lowest["session"] is not None and lowest["session"] <= 20,
    }


def api_interval(value: str) -> int:
    try:
        seconds = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {value!r}") from None
    if seconds < MIN_API_INTERVAL:
        raise argparse.ArgumentTypeError(f"must be at least {MIN_API_INTERVAL} seconds")
    return seconds


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", action="append", help="T3 instance id (claudeAgent, opencode, ...); repeatable. Default: all enabled")
    ap.add_argument("--threshold", type=float, help="exit 10 when any fresh window has remaining %% <= this")
    ap.add_argument("--session-threshold", type=float, help="session and unknown window threshold (split default: 10)")
    ap.add_argument("--weekly-threshold", type=float, help="weekly window threshold (split default: 5)")
    ap.add_argument("--weekly-finish-only-threshold", type=float,
                    help="weekly remainder below which new claims are blocked (minimum and default: 10)")
    ap.add_argument("--model", action="append", default=[],
                    help="model used by the orchestrator or a planned subagent; repeatable")
    ap.add_argument("--max-age", type=int, default=900, help="seconds after which cached data counts as stale (default 900)")
    ap.add_argument("--cache-dir", help="cache directory; overrides environment, local config and autodetection")
    ap.add_argument("--api", choices=("auto", "always", "never"), default="auto",
                    help="Anthropic usage endpoint for Claude: auto = only when the T3 cache is stale (default); "
                         "always = also when T3 data is fresh (the request interval still applies)")
    ap.add_argument("--api-min-interval", type=api_interval, default=MIN_API_INTERVAL,
                    help=f"seconds between requests to the usage endpoint (default and minimum {MIN_API_INTERVAL})")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args()
    split = any(value is not None for value in
                (a.session_threshold, a.weekly_threshold, a.weekly_finish_only_threshold))
    if split and a.threshold is not None:
        ap.error("--threshold cannot be combined with split thresholds")

    now = utcnow()
    try:
        directory = cache_dir(a.cache_dir)
    except ValueError as exc:
        ap.error(str(exc))
    providers = read_providers(directory, a.provider, a.max_age, now) if directory.is_dir() else []
    providers = with_api_fallback(providers, a.provider, a.api, directory, now, a.max_age, a.api_min_interval)

    model_tokens = {token for model in a.model for token in re.findall(r"[a-z0-9]+", model.lower())}
    fresh = [(p, w) for p in providers if not p["stale"] for w in p["windows"]
             if applies_to_models(w, model_tokens)]
    lowest = min((w["remaining_pct"] for _, w in fresh), default=None)
    details = split_limits(
        fresh,
        10 if a.session_threshold is None else a.session_threshold,
        5 if a.weekly_threshold is None else a.weekly_threshold,
        max(10, a.weekly_finish_only_threshold or 0),
    ) if split else {}
    if details.get("stop_reasons") or (a.threshold is not None and lowest is not None and lowest <= a.threshold):
        decision = "stop"
    elif not fresh or any(p.get("api_uncertain") for p in providers):
        decision = "unknown"
    else:
        decision = "continue"

    if a.json:
        print(json.dumps({
            "checked_at": now.isoformat(timespec="seconds"),
            "cache_dir": str(directory),
            "threshold_remaining_pct": a.threshold,
            "lowest_remaining_pct": lowest,
            "decision": decision,
            "providers": providers,
            **details,
        }, ensure_ascii=False, indent=2))
    else:
        if not providers:
            print(f"no T3 provider caches in {directory}")
        for p in providers:
            age = "age ?" if p["age_s"] is None else f"age {human_delta(p['age_s'])}"
            flag = " STALE" if p["stale"] else ""
            plan = f" ({p['plan']})" if p["plan"] else ""
            source = " via Anthropic API" if p.get("source") == "anthropic-api" else ""
            print(f"{p['name']} [{p['provider']}]{plan}: {age}{flag}{source}")
            if p.get("unavailable") and not p["windows"]:
                reason = p.get("reason", p["unavailable"])
                message = f" ({p['unavailable']})" if p["unavailable"] != reason else ""
                print(f"  limits unavailable: {reason}{message}")
            for w in p["windows"]:
                if w["reset_passed"]:
                    tail = "reset already passed, refreshed on next probe"
                else:
                    tail = f"resets in {human_delta(w['resets_in_s'])}" if w["resets_in_s"] is not None else "reset time unknown"
                print(f"  {w['label']:<18} used {w['used_pct']:>5.1f}%  left {w['remaining_pct']:>5.1f}%  {tail}")
        if split:
            mode = ""
            if details["finish_only"]:
                mode = " (finish only)"
            elif details["economy"]:
                mode = " (economy)"
            print(f"decision: {decision}{mode}")
        elif a.threshold is not None or decision == "unknown":
            print(f"decision: {decision}" + (f" (lowest left {lowest}%, threshold {a.threshold}%)" if lowest is not None and a.threshold is not None else ""))

    if decision == "unknown":
        return 20
    return 10 if decision == "stop" else 0


if __name__ == "__main__":
    sys.exit(main())
