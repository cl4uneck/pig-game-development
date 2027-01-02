"""tools/t3_limits.py: разбор ответа /api/oauth/usage и выбор источника (без сети и без Keychain)."""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("t3_limits", ROOT / "tools" / "t3_limits.py")
t3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(t3)

NOW = datetime(2026, 12, 10, 23, 30, tzinfo=timezone.utc)

API_ANSWER = {
    "five_hour": {"utilization": 17.0, "resets_at": "2026-12-11T03:40:00+00:00"},
    "seven_day": {"utilization": 18.0, "resets_at": "2026-12-17T10:00:00+00:00"},
    "limits": [
        {"kind": "session", "percent": 17, "percent_precise": 16.2, "resets_at": "2026-12-11T03:40:00+00:00", "scope": None},
        {"kind": "weekly_all", "percent": 18, "percent_precise": 17.7, "resets_at": "2026-12-17T10:00:00+00:00", "scope": None},
        {"kind": "weekly_scoped", "percent": 11, "resets_at": "2026-12-17T10:00:00+00:00",
         "scope": {"model": {"id": None, "display_name": "Fable"}, "surface": None}},
        {"kind": "something_new", "percent": 99},
    ],
}


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def write_t3_cache(directory, checked_at, used=50):
    (directory / "claudeAgent.json").write_text(json.dumps({
        "instanceId": "claudeAgent", "displayName": "Claude", "version": "2.1.341",
        "auth": {"label": "Claude Max Subscription", "email": "x@example.com"},
        "usageLimits": {"checkedAt": iso(checked_at), "windows": [
            {"id": "five_hour", "label": "Session", "kind": "session", "usedPercent": used,
             "resetsAt": "2026-12-11T03:40:00Z"}]},
    }), encoding="utf-8")


class CacheDirectoryAndUnavailable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        # Subprocesses cannot inherit the Path.home() mock on Windows.
        self.env = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.home / ".cache")}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        home = mock.patch.object(t3.Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def config(self, value):
        path = self.home / ".config" / "pig-game" / "t3-limits.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def test_explicit_priority(self):
        self.config({"cache_dir": "config"})
        os.environ.update(PIG_T3_CACHE_DIR="env cache", T3_HOME="t3 home")
        self.assertEqual(t3.cache_dir("cli cache"), Path("cli cache"))
        self.assertEqual(t3.cache_dir(None), Path("env cache"))
        del os.environ["PIG_T3_CACHE_DIR"]
        self.assertEqual(t3.cache_dir(None), Path("t3 home/caches"))
        del os.environ["T3_HOME"]
        self.assertEqual(t3.cache_dir(None), Path("config"))

    def test_custom_utf8_config(self):
        path = self.root / "настройки с пробелами.json"
        path.write_text(json.dumps({"cache_dir": str(self.root / "т3коде/caches")},
                                  ensure_ascii=False), encoding="utf-8")
        os.environ["PIG_T3_LIMITS_CONFIG"] = str(path)
        self.assertEqual(t3.cache_dir(None), self.root / "т3коде/caches")

    def test_windows_drive_and_unc_overrides_preserve_unicode(self):
        for value in (r"D:\т3коде\caches", r"\\сервер\общая папка\caches"):
            with self.subTest(value=value):
                os.environ["PIG_T3_CACHE_DIR"] = value
                self.assertEqual(str(t3.cache_dir(None)), str(Path(value)))
                self.assertTrue(PureWindowsPath(str(t3.cache_dir(None))).is_absolute())
                self.assertEqual(t3.cache_dir(value), Path(value))

    def test_env_and_config_cli_directory(self):
        directory = self.root / "т3коде с пробелами" / "caches"
        directory.mkdir(parents=True)
        write_t3_cache(directory, datetime.now(timezone.utc), used=25)
        cache_path = directory / "claudeAgent.json"
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
        cache["usageLimits"]["windows"][0]["resetsAt"] = iso(datetime.now(timezone.utc) + timedelta(hours=5))
        cache_path.write_text(json.dumps(cache), encoding="utf-8")
        for source in ("env", "config"):
            with self.subTest(source=source):
                if source == "env":
                    os.environ["PIG_T3_CACHE_DIR"] = str(directory)
                else:
                    del os.environ["PIG_T3_CACHE_DIR"]
                    os.environ["PIG_T3_LIMITS_CONFIG"] = str(self.config({"cache_dir": str(directory)}))
                result = subprocess.run(
                    [sys.executable, "-B", "-X", "utf8", str(ROOT / "tools/t3_limits.py"),
                     "--json", "--api", "never"], capture_output=True, text=True, encoding="utf-8", timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                data = json.loads(result.stdout)
                self.assertEqual(data["cache_dir"], str(directory))
                self.assertEqual(data["lowest_remaining_pct"], 75)

    def test_config_ignores_unrelated_fields(self):
        self.config({"other": "unused"})
        self.assertEqual(t3.cache_dir(None), self.home / ".t3/caches")

    def test_bad_config_reports_clear_error(self):
        path = self.config({})
        for raw in (b"{", b"\xff", b"[]", b'{"cache_dir": 42}', b'{"cache_dir": ""}'):
            with self.subTest(raw=raw):
                path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "T3 limits config"):
                    t3.cache_dir(None)
                # A higher-priority explicit path bypasses the broken config.
                self.assertEqual(t3.cache_dir("explicit"), Path("explicit"))

    def test_windows_standard_directories(self):
        for variable in ("APPDATA", "LOCALAPPDATA"):
            with self.subTest(variable=variable):
                base = self.root / variable / "с пробелами"
                target = base / "t3/caches"
                target.mkdir(parents=True)
                with mock.patch.dict(os.environ, {variable: str(base)}, clear=True):
                    self.assertEqual(t3.cache_dir(None), target)

    def test_home_standard_precedes_windows_directories(self):
        target = self.home / ".t3/caches"
        target.mkdir(parents=True)
        os.environ["APPDATA"] = str(self.root)
        (self.root / "t3/caches").mkdir(parents=True)
        self.assertEqual(t3.cache_dir(None), target)

    def run_cli(self, cache, *options):
        directory = self.root / "т3коде с пробелами" / "caches"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "antigravity.json").write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(ROOT / "tools/t3_limits.py"),
                                 "--cache-dir", str(directory), "--api", "never", *options],
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.stderr, "")
        return result

    def test_cyrillic_cli_directory(self):
        result = self.run_cli({"usageLimits": {"checkedAt": iso(datetime.now(timezone.utc)),
                                               "windows": [{"id": "session", "usedPercent": 25}]}}, "--json")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["decision"], "continue")

    def test_missing_and_unsupported_limits(self):
        for cache, reason in (({}, "no_usage_limits"), ({"usageLimits": None}, "no_usage_limits"),
                              ({"usageLimits": {"unavailable": {"reason": "unsupported"}}}, "unsupported"),
                              ({"usageLimits": {"unavailable": "unsupported"}}, "unsupported"),
                              ({"usageLimits": {}}, "no_usage_limits")):
            with self.subTest(cache=cache):
                result = self.run_cli(cache, "--provider", "antigravity", "--json")
                self.assertEqual(result.returncode, 20)
                data = json.loads(result.stdout)
                self.assertEqual(data["decision"], "unknown")
                self.assertEqual(data["providers"][0]["reason"], reason)
                result = self.run_cli(cache, "--provider", "antigravity")
                self.assertEqual(result.returncode, 20)
                self.assertIn("limits unavailable: " + reason, result.stdout)
                self.assertIn("decision: unknown", result.stdout)

    def test_api_snapshot_is_not_a_provider(self):
        path = self.root / "api.json"
        path.write_text('{"windows": []}', encoding="utf-8")
        with mock.patch.dict(os.environ, {"PIG_CLAUDE_USAGE_CACHE": str(path)}):
            self.assertEqual(t3.read_providers(self.root, None, 900, NOW), [])

    def test_api_fallback_clears_missing_limits_reason(self):
        entry = t3.build_entry({"checkedAt": iso(NOW), "windows": [{"usedPercent": 10}]},
                               NOW, 900, {"reason": "no_usage_limits", "unavailable": "no_usage_limits"})
        self.assertNotIn("reason", entry)
        self.assertNotIn("unavailable", entry)

    def test_missing_custom_config_is_an_error(self):
        os.environ["PIG_T3_LIMITS_CONFIG"] = str(self.root / "missing.json")
        with self.assertRaisesRegex(ValueError, "T3 limits config not found"):
            t3.cache_dir(None)

    def test_invalid_config_cli_has_no_traceback(self):
        path = self.config([])
        result = subprocess.run([sys.executable, "-B", str(ROOT / "tools/t3_limits.py")],
                                env={**os.environ, "PIG_T3_LIMITS_CONFIG": str(path)},
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 2)
        self.assertIn("T3 limits config must be a JSON object", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_disabled_provider_selection(self):
        result = self.run_cli({"enabled": False}, "--json")
        self.assertEqual(json.loads(result.stdout)["providers"], [])
        result = self.run_cli({"enabled": False}, "--provider", "antigravity", "--json")
        self.assertEqual(json.loads(result.stdout)["providers"][0]["reason"], "no_usage_limits")


class ParseUsage(unittest.TestCase):
    def test_limits_list(self):
        w = {x["id"]: x for x in t3.parse_usage(API_ANSWER)}
        self.assertEqual(set(w), {"five_hour", "seven_day", "seven_day_fable"})
        self.assertEqual(w["five_hour"]["usedPercent"], 16.2)  # percent_precise wins
        self.assertEqual(w["seven_day_fable"]["usedPercent"], 11)
        self.assertEqual(w["seven_day_fable"]["label"], "Weekly · Fable")

    def test_old_shape_fallback(self):
        data = {k: v for k, v in API_ANSWER.items() if k != "limits"}
        w = {x["id"]: x["usedPercent"] for x in t3.parse_usage(data)}
        self.assertEqual(w, {"five_hour": 17.0, "seven_day": 18.0})

    def test_garbage(self):
        self.assertEqual(t3.parse_usage({"limits": "nope", "five_hour": None}), [])
        self.assertEqual(t3.parse_usage({"limits": 5}), [])
        self.assertEqual(t3.parse_usage([1, 2]), [])
        bad_scope = {"limits": [{"kind": "weekly_scoped", "percent": 3, "scope": "s"}]}
        self.assertEqual(t3.parse_usage(bad_scope), [])

    def test_invalid_percent_dropped(self):
        for bad in (float("nan"), float("inf"), "5", None, True, -1, 100.5, 1e9):
            data = {"limits": [{"kind": "session", "percent": bad}, None, 7,
                               {"kind": "weekly_all", "percent": 20}]}
            self.assertEqual([w["id"] for w in t3.parse_usage(data)], ["seven_day"], bad)
            old = {"five_hour": {"utilization": bad}, "seven_day": {"utilization": 3}}
            self.assertEqual([w["id"] for w in t3.parse_usage(old)], ["seven_day"], bad)
        self.assertEqual(t3.parse_usage({"limits": [{"kind": "session", "percent": float("nan")}]}), [])

    def test_t3_cache_invalid_windows(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "claudeAgent.json").write_text(json.dumps({"usageLimits": {
                "checkedAt": iso(NOW), "windows": [None, {"usedPercent": "x"}, {"usedPercent": 500},
                                                   {"id": "ok", "usedPercent": 10}]}}))
            (Path(d) / "other.json").write_text('{"usageLimits": {"checkedAt": "%s", "windows": [{"id": "n", "usedPercent": NaN}]}}' % iso(NOW))
            got = {p["provider"]: [w["id"] for w in p["windows"]] for p in t3.read_providers(Path(d), None, 900, NOW)}
        self.assertEqual(got, {"claudeAgent": ["ok"], "other": []})

    def test_bad_reset_values_are_dropped(self):
        data = {"limits": [{"kind": "session", "percent": 5, "resets_at": 5},
                           {"kind": "weekly_all", "percent": 6, "resets_at": "2026-12-17T10:00:00"}]}
        w = {x["id"]: x for x in t3.parse_usage(data)}
        self.assertIsNone(w["five_hour"]["resetsAt"])
        entry = t3.build_entry({"checkedAt": iso(NOW), "windows": list(w.values())}, NOW, 900, {})
        self.assertEqual(len(entry["windows"]), 2)  # naive time is read as UTC, no TypeError

    def test_model_id_matches_t3(self):
        data = {"limits": [{"kind": "weekly_scoped", "percent": 1,
                            "scope": {"model": {"display_name": "Sonnet 4.5"}}}]}
        self.assertEqual(t3.parse_usage(data)[0]["id"], "seven_day_sonnet")

    def test_fetch_never_raises(self):
        for exc in (http.client.IncompleteRead(b""), http.client.BadStatusLine("x"), RecursionError(), OSError()):
            opener = mock.Mock()
            opener.open.side_effect = exc
            with mock.patch.object(t3.urllib.request, "build_opener", return_value=opener):
                self.assertIsNone(t3.fetch_usage("tok", "1"))


class Fallback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"PIG_CLAUDE_USAGE_CACHE": str(self.dir / "api.json")})
        self.env.start()
        self.clock = mock.patch.object(t3, "utcnow", return_value=NOW)
        self.clock.start()

    def tearDown(self):
        self.clock.stop()
        self.env.stop()
        self.tmp.cleanup()

    def run_fallback(self, mode="auto", answer=API_ANSWER, token="tok", min_interval=300):
        providers = t3.read_providers(self.dir, None, 900, NOW)
        with mock.patch.object(t3, "read_oauth_token", return_value=token) as tok, \
                mock.patch.object(t3, "fetch_usage", return_value=answer) as fetch:
            out = t3.with_api_fallback(providers, None, mode, self.dir, NOW, 900, min_interval)
        return out, fetch, tok

    def test_fresh_t3_cache_skips_api(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=2))
        out, fetch, _ = self.run_fallback()
        fetch.assert_not_called()
        self.assertEqual(out[0]["source"], "t3-cache")

    def test_stale_t3_cache_uses_api(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        out, fetch, _ = self.run_fallback()
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[1], "2.1.341")  # User-Agent version from the T3 cache
        claude = out[0]
        self.assertEqual(claude["source"], "anthropic-api")
        self.assertFalse(claude["stale"])
        self.assertEqual(claude["plan"], "Claude Max Subscription")
        self.assertEqual({w["id"] for w in claude["windows"]}, {"five_hour", "seven_day", "seven_day_fable"})

    def test_no_t3_cache_at_all(self):
        out, _, _ = self.run_fallback()
        self.assertEqual(out[0]["provider"], "claudeAgent")
        self.assertEqual(out[0]["source"], "anthropic-api")

    def test_throttle_uses_local_cache(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        (self.dir / "api.json").write_text(json.dumps({
            "checkedAt": iso(NOW - timedelta(minutes=2)),
            "windows": [{"id": "five_hour", "usedPercent": 30, "resetsAt": "2026-12-11T03:40:00Z"}]}))
        out, fetch, tok = self.run_fallback()
        fetch.assert_not_called()
        tok.assert_not_called()
        self.assertEqual(out[0]["windows"][0]["used_pct"], 30)

    def test_failed_request_keeps_old_behaviour(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        out, _, _ = self.run_fallback(answer=None)
        self.assertEqual(out[0]["source"], "t3-cache")
        self.assertTrue(out[0]["stale"])

    def test_no_token_no_request(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        out, fetch, _ = self.run_fallback(token=None)
        fetch.assert_not_called()
        self.assertTrue(out[0]["stale"])

    def test_never(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        out, fetch, _ = self.run_fallback(mode="never")
        fetch.assert_not_called()
        self.assertTrue(out[0]["stale"])

    def test_failed_attempt_is_throttled(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        self.run_fallback(answer=None)
        _, fetch, tok = self.run_fallback(answer=None)  # second run within min_interval
        fetch.assert_not_called()
        tok.assert_not_called()

    def test_always_uses_api_with_fresh_t3(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=2))
        out, fetch, _ = self.run_fallback(mode="always")
        fetch.assert_called_once()
        self.assertEqual(out[0]["source"], "anthropic-api")

    def test_always_does_not_bypass_interval(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=2))
        self.run_fallback(mode="always")
        _, fetch, tok = self.run_fallback(mode="always")  # right after: within min_interval
        fetch.assert_not_called()
        tok.assert_not_called()

    def test_attempt_recorded_before_request(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        seen = {}

        def fake_fetch(token, version, timeout=10.0):
            seen["cache"] = json.loads((self.dir / "api.json").read_text())
            return None
        with mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                mock.patch.object(t3, "fetch_usage", side_effect=fake_fetch):
            t3.api_usage_limits(self.dir, 300)
        self.assertIn("lastAttemptAt", seen["cache"])
        handle = t3._try_lock(self.dir / "api.json.lock.os")
        self.assertIsNotNone(handle)  # persistent lock file, ownership released
        t3._unlock(handle)

    def test_concurrent_runs_make_one_request(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        calls, barrier = [], threading.Barrier(2)
        lock, release = threading.Lock(), threading.Event()

        def fake_fetch(token, version, timeout=10.0):
            with lock:
                calls.append(1)
                if len(calls) >= 2:
                    release.set()
            release.wait(timeout=5)  # hold the lock until the other thread arrives and finishes
            return API_ANSWER

        def worker():
            try:
                barrier.wait(timeout=5)
                t3.api_usage_limits(self.dir, 300)
            finally:
                release.set()
        with mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                mock.patch.object(t3, "fetch_usage", side_effect=fake_fetch):
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(timeout=10)
                self.assertFalse(th.is_alive(), "worker thread did not exit in time")
        self.assertEqual(len(calls), 1)

    def test_lock_held_means_no_request(self):
        handle = t3._try_lock(self.dir / "api.json.lock.os")
        self.assertIsNotNone(handle)
        try:
            with mock.patch.object(t3, "fetch_usage") as fetch:
                self.assertIsNone(t3.api_usage_limits(self.dir, 300))
            fetch.assert_not_called()
        finally:
            t3._unlock(handle)

    def test_fresh_legacy_lock_blocks_api_fallback(self):
        lock = self.dir / "api.json.lock"
        lock.write_text("")
        now = int(time.time())
        # Cover an in-flight legacy request and the extra grace period.
        for age in (5, 90, 120):
            with self.subTest(age=age):
                os.utime(lock, (now - age, now - age))
                before = lock.stat()
                with mock.patch.object(t3.time, "time", return_value=now):
                    out, fetch, token = self.run_fallback()
                self.assertEqual(out, [])
                fetch.assert_not_called()
                token.assert_not_called()
                after = lock.stat()
                self.assertTrue(os.path.samestat(before, after))
                self.assertEqual(after.st_mtime_ns, before.st_mtime_ns)

    def test_orphaned_legacy_lock_allows_api_fallback(self):
        lock = self.dir / "api.json.lock"
        lock.write_text("")
        old = time.time() - 86400
        os.utime(lock, (old, old))

        def fake_fetch(token, version):
            self.assertTrue(lock.is_dir())
            return API_ANSWER

        with mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                mock.patch.object(t3, "fetch_usage", side_effect=fake_fetch) as fetch:
            providers = t3.with_api_fallback([], None, "auto", self.dir, NOW, 900, 300)
            self.assertEqual([provider["source"] for provider in providers], ["anthropic-api"])
            self.assertFalse(lock.exists())
            self.assertEqual(t3.with_api_fallback([], None, "auto", self.dir, NOW, 900, 300), providers)
        fetch.assert_called_once()
        self.assertFalse(lock.exists())

    def test_nan_in_api_answer_gives_unknown(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        bad = {"limits": [{"kind": "session", "percent": float("nan")}]}
        out, _, _ = self.run_fallback(answer=bad)
        self.assertEqual(out[0]["source"], "t3-cache")
        self.assertTrue(out[0]["stale"])

    def test_bad_cache_values_are_dropped(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        (self.dir / "api.json").write_text(json.dumps({
            "checkedAt": iso(NOW - timedelta(minutes=1)),
            "windows": [None, "x", {"id": "a", "usedPercent": "5"}, {"id": "b", "usedPercent": None},
                        {"id": "c", "usedPercent": 150}, {"id": "d", "usedPercent": -1},
                        {"id": "e", "usedPercent": True}, {"id": "f", "usedPercent": 40}]}))
        out, fetch, _ = self.run_fallback()
        fetch.assert_not_called()
        self.assertEqual([w["id"] for w in out[0]["windows"]], ["f"])

    def test_cache_with_nan_literal(self):
        (self.dir / "api.json").write_text('{"checkedAt": "%s", "windows": [{"id": "a", "usedPercent": NaN},'
                                           ' {"id": "b", "usedPercent": Infinity}]}' % iso(NOW))
        cached = t3.load_api_cache(self.dir / "api.json")
        self.assertEqual(cached["windows"], [])
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        out, _, _ = self.run_fallback()
        self.assertEqual(out[0]["windows"], [])
        self.assertEqual(self.decision(out), "unknown")

    @staticmethod
    def decision(providers):
        return "continue" if any(not p["stale"] and p["windows"] for p in providers) else "unknown"

    def test_cache_file_has_no_secrets(self):
        self.run_fallback()
        text = (self.dir / "api.json").read_text()
        self.assertNotIn("tok", text)
        self.assertNotIn("example.com", text)

    @unittest.skipUnless(os.name == "posix", "POSIX permission bits")
    def test_cache_file_mode_0600(self):
        self.run_fallback()
        self.assertEqual(oct((self.dir / "api.json").stat().st_mode & 0o777), "0o600")


class HeavyResearchLimits(unittest.TestCase):
    """heavy-research/scripts/limits.py takes the API source second, after a stale T3 cache."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "hr_limits", ROOT / ".agents" / "skills" / "heavy-research" / "scripts" / "limits.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)

    def test_api_windows(self):
        now = int(NOW.timestamp())
        snapshot = {"checkedAt": iso(NOW - timedelta(minutes=1)), "windows": [
            {"id": "five_hour", "usedPercent": 40, "resetsAt": "2026-12-11T03:40:00Z"},
            {"id": "seven_day", "usedPercent": 10, "resetsAt": "2026-12-01T00:00:00Z"}]}  # already reset
        with mock.patch.object(t3, "api_usage_limits", return_value=snapshot), \
                mock.patch.dict(sys.modules, {"t3_limits": t3}):
            windows, age = self.mod.api_windows("claudeAgent", now, 900)
        self.assertEqual(windows, {"five_hour": {"remaining_pct": 60, "resets_at": windows["five_hour"]["resets_at"]}})
        self.assertEqual(age, 60)

    def test_other_provider_and_failure(self):
        now = int(NOW.timestamp())
        self.assertEqual(self.mod.api_windows("codex", now, 900), ({}, None))
        with mock.patch.object(t3, "api_usage_limits", side_effect=RuntimeError), \
                mock.patch.dict(sys.modules, {"t3_limits": t3}):
            self.assertEqual(self.mod.api_windows("claudeAgent", now, 900), ({}, None))

    def test_kind_of_window_beats_its_id(self):
        windows = [{"id": "shared", "kind": "weekly", "usedPercent": 85, "resetsAt": "2099-01-01T00:00:00Z"}]
        self.assertEqual(self.decide(windows), "continue")  # weekly 15% >= 10%, not the 5h threshold 20
        windows[0].update(kind="session")
        self.assertEqual(self.decide(windows), "stop")  # session 15% <= 20
        del windows[0]["kind"]
        self.assertEqual(self.decide(windows), "stop")  # no kind, id "shared": threshold 20

    def test_exact_remaining_at_thresholds(self):
        cases = (("five_hour", 20, "stop"), ("five_hour", 20.04, "continue"), ("five_hour", 19.96, "stop"),
                 ("seven_day", 10, "continue"), ("seven_day", 9.96, "stop"), ("seven_day", 9.99, "stop"))
        for wid, remaining, expected in cases:
            with self.subTest(wid=wid, remaining=remaining):
                self.assertEqual(self.decide([{"id": wid, "usedPercent": 100 - remaining,
                                               "resetsAt": "2099-01-01T00:00:00Z"}]), expected)

    def decide(self, windows):
        now = int(NOW.timestamp())
        cache = {"usageLimits": {"checkedAt": iso(NOW), "windows": windows}}
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "claudeAgent.json").write_text(json.dumps(cache), encoding="utf-8")
            self.mod.T3_CACHE = str(Path(directory) / "{}.json")
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["limits.py", "--run", directory, "--no-api"]), \
                    mock.patch.object(self.mod.time, "time", return_value=now), \
                    mock.patch.object(self.mod, "SNAP", str(Path(directory) / "none.json")), \
                    contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                self.mod.main()
        return json.loads(out.getvalue())["decision"]


SCRIPT = ROOT / "tools" / "t3_limits.py"
SPLIT = ("--weekly-threshold", "5")


def window(window_id, kind, remaining):
    return {"id": window_id, "kind": kind, "usedPercent": 100 - remaining}


class TestT3Limits(unittest.TestCase):
    def check_limits(self, windows, args=SPLIT, *, stale=False):
        now = datetime.now(timezone.utc)
        checked_at = now - timedelta(hours=1) if stale else now
        cache = {"usageLimits": {"checkedAt": checked_at.isoformat(), "windows": windows}}
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "provider.json").write_text(json.dumps(cache), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(SCRIPT), "--cache-dir", directory, "--json",
                 "--api", "never", *args],  # T3 cache only: no Keychain, no network
                capture_output=True, text=True, encoding="utf-8",
                env={**os.environ, "PIG_CLAUDE_USAGE_CACHE": str(Path(directory) / "api.json")},
                timeout=60,
            )
        self.assertEqual(result.stderr, "")
        return result.returncode, json.loads(result.stdout)

    def test_split_threshold_boundaries(self):
        for session, weekly, code, stop_id in (
            (21, 6, 0, None), (60, 9.9, 0, None), (60, 10, 0, None), (60, 19, 0, None), (60, 100, 0, None),
            (21, 5, 10, "seven_day"), (10, 100, 10, "five_hour"), (11, 100, 0, None),
            (10, 19, 10, "five_hour"), (20, 100, 0, None), (21, 100, 0, None), (60, 30, 0, None),
        ):
            with self.subTest(session=session, weekly=weekly):
                exit_code, result = self.check_limits([
                    window("five_hour", "session", session), window("seven_day", "weekly", weekly),
                ])
                self.assertEqual(exit_code, code)
                self.assertEqual(result["decision"], "stop" if code else "continue")
                finish_only = code == 0 and 5 < weekly < 10
                self.assertEqual(result["finish_only"], finish_only)
                self.assertEqual(result["economy"], code == 0 and not finish_only and session <= 20)
                self.assertEqual(result["lowest_remaining_pct"], min(session, weekly))
                self.assertEqual(result["lowest_session_remaining_pct"], session)
                self.assertEqual(result["lowest_weekly_remaining_pct"], weekly)
                self.assertEqual(result["session_threshold_remaining_pct"], 10)
                self.assertEqual(result["weekly_threshold_remaining_pct"], 5)
                self.assertEqual([reason["id"] for reason in result["stop_reasons"]], [stop_id] if stop_id else [])

    def test_model_and_shared_weekly_windows(self):
        windows = [
            window("five_hour", "session", 70), window("seven_day", "weekly", 70),
            window("seven_day_sonnet", "weekly", 5), window("seven_day_opus", "weekly", 3),
        ]
        code, result = self.check_limits(windows, (*SPLIT, "--model", "anthropic/claude-sonnet-5-5"))
        self.assertEqual(code, 10)
        self.assertEqual(result["lowest_weekly_remaining_pct"], 5)
        self.assertEqual([r["id"] for r in result["stop_reasons"]], ["seven_day_sonnet"])
        code, result = self.check_limits(windows[:2] + windows[3:], (*SPLIT, "--model", "claude-sonnet"))
        self.assertEqual(code, 0)
        self.assertEqual(result["lowest_remaining_pct"], 70)
        self.assertFalse(result["economy"])
        code, result = self.check_limits(windows[:1] + [window("seven_day", "weekly", 5)],
                                         (*SPLIT, "--model", "claude-sonnet"))
        self.assertEqual(code, 10)
        self.assertEqual(result["stop_reasons"][0]["id"], "seven_day")

    def test_unknown_model_window_remains_applicable(self):
        windows = [
            window("five_hour", "session", 70), window("seven_day", "weekly", 70),
            window("seven_day_unmapped_shared", "weekly", 3),
        ]
        code, result = self.check_limits(windows, (*SPLIT, "--model", "claude-sonnet"))
        self.assertEqual(code, 10)
        self.assertEqual(result["lowest_weekly_remaining_pct"], 3)
        self.assertEqual([r["id"] for r in result["stop_reasons"]], ["seven_day_unmapped_shared"])

    def test_all_planned_models_are_applicable(self):
        windows = [
            window("five_hour", "session", 70), window("seven_day", "weekly", 70),
            window("seven_day_fable", "weekly", 5), window("seven_day_sonnet", "weekly", 9),
            window("seven_day_opus", "weekly", 2),
        ]
        code, result = self.check_limits(windows, (*SPLIT, "--model", "claude-sonnet"))
        self.assertEqual(code, 0)
        self.assertTrue(result["finish_only"])
        code, result = self.check_limits(windows, (
            *SPLIT, "--model", "claude-sonnet", "--model", "anthropic/claude-fable",
        ))
        self.assertEqual(code, 10)
        self.assertEqual(result["lowest_weekly_remaining_pct"], 5)
        self.assertEqual([r["id"] for r in result["stop_reasons"]], ["seven_day_fable"])

    def test_provider_weekly_pools(self):
        windows = [window("gemini-weekly", "weekly", 3), window("3p-weekly", "weekly", 6)]
        for model, code, remaining in (("gemini-4-hydrogen", 10, 3), ("claude-sonnet-5-5", 0, 6)):
            with self.subTest(model=model):
                exit_code, result = self.check_limits(windows, (*SPLIT, "--model", model))
                self.assertEqual(exit_code, code)
                self.assertEqual(result["lowest_weekly_remaining_pct"], remaining)

    def test_single_fresh_window_is_enough(self):
        for window_id, kind, remaining, code in (
            ("seven_day", "weekly", 6, 0), ("seven_day", "weekly", 5, 10),
            ("five_hour", "session", 11, 0), ("five_hour", "session", 10, 10),
        ):
            with self.subTest(kind=kind, remaining=remaining):
                exit_code, result = self.check_limits([window(window_id, kind, remaining)])
                self.assertEqual(exit_code, code)
                other = "session" if kind == "weekly" else "weekly"
                self.assertIsNone(result[f"lowest_{other}_remaining_pct"])

    def test_no_fresh_applicable_windows(self):
        for windows, stale in (
            ([], False), ([window("five_hour", "session", 5)], True),
            ([window("seven_day_opus", "weekly", 3)], False),
        ):
            with self.subTest(windows=windows, stale=stale):
                code, result = self.check_limits(windows, (*SPLIT, "--model", "claude-sonnet"), stale=stale)
                self.assertEqual(code, 20)
                self.assertEqual(result["decision"], "unknown")
                self.assertIsNone(result["lowest_remaining_pct"])
                self.assertEqual(result["stop_reasons"], [])
                self.assertFalse(result["economy"])

    def test_missing_or_unrecognized_kind_keeps_session_threshold(self):
        for kind in (None, "", "unsupported"):
            with self.subTest(kind=kind):
                code, result = self.check_limits([window("seven_day", kind, 6)])
                self.assertEqual(code, 10)
                self.assertEqual(result["lowest_session_remaining_pct"], 6)
                self.assertIsNone(result["lowest_weekly_remaining_pct"])
                self.assertEqual(result["stop_reasons"][0]["kind"], "unknown")
                self.assertEqual(result["stop_reasons"][0]["threshold_remaining_pct"], 10)

    def test_exact_remaining_not_rounded_before_comparison(self):
        # (session, weekly, code, finish_only, economy)
        for session, weekly, code, finish, economy in (
            (10.04, 100, 0, False, True), (9.96, 100, 10, False, False), (10, 100, 10, False, False),
            (20, 100, 0, False, True), (20.04, 100, 0, False, False), (21, 100, 0, False, False),
            (60, 10, 0, False, False), (60, 10.04, 0, False, False), (60, 9.96, 0, True, False),
            (60, 5.04, 0, True, False), (60, 5, 10, False, False), (60, 4.96, 10, False, False),
        ):
            with self.subTest(session=session, weekly=weekly):
                exit_code, result = self.check_limits([
                    window("five_hour", "session", session), window("seven_day", "weekly", weekly)],
                    ("--session-threshold", "10", "--weekly-threshold", "5"))
                self.assertEqual((exit_code, result["finish_only"], result["economy"]), (code, finish, economy))

    def test_finish_only_threshold_can_only_be_raised(self):
        for threshold, remaining, expected in ((5, 9, True), (5, 10, False), (25, 24, True), (25, 25, False)):
            with self.subTest(threshold=threshold, remaining=remaining):
                code, result = self.check_limits(
                    [window("seven_day", "weekly", remaining)],
                    (*SPLIT, "--weekly-finish-only-threshold", str(threshold)),
                )
                self.assertEqual(code, 0)
                self.assertEqual(result["finish_only"], expected)

    def test_unknown_kind_uses_custom_session_threshold(self):
        code, result = self.check_limits([window("other", "other", 25)], ("--session-threshold", "25"))
        self.assertEqual(code, 10)
        self.assertEqual(result["stop_reasons"][0]["kind"], "unknown")
        self.assertEqual(result["stop_reasons"][0]["threshold_remaining_pct"], 25)

    def test_legacy_threshold_uses_all_windows(self):
        windows = [window("five_hour", "session", 21), window("seven_day_opus", "weekly", 6)]
        for args, code in ((("--threshold", "6"), 10), (("--threshold", "5"), 0), ((), 0)):
            with self.subTest(args=args):
                exit_code, result = self.check_limits(windows, args)
                self.assertEqual(exit_code, code)
                self.assertEqual(result["lowest_remaining_pct"], 6)
                self.assertEqual(result["threshold_remaining_pct"], float(args[1]) if args else None)
                self.assertNotIn("stop_reasons", result)


BAD_PERCENTS = (10**400, float("nan"), float("inf"), True, -1, 101, "5", None)


class ReviewTwo(unittest.TestCase):
    """Регрессии по второму ревью PR #187: интервал API, данные кэша, heavy-research."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.api = self.dir / "api.json"
        patches = (mock.patch.dict(os.environ, {"PIG_CLAUDE_USAGE_CACHE": str(self.api)}),
                   mock.patch.object(t3, "utcnow", return_value=NOW))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_main(self, *args, answer=API_ANSWER):
        out = io.StringIO()
        argv = ["t3_limits.py", "--cache-dir", str(self.dir), "--json", *args]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), \
                mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                mock.patch.object(t3, "fetch_usage", return_value=answer) as fetch:
            code = t3.main()
        return code, json.loads(out.getvalue()), fetch

    def test_delayed_keychain_preserves_full_request_interval(self):
        for answer in (API_ANSWER, None):
            with self.subTest(success=answer is not None):
                self.api.unlink(missing_ok=True)
                clock = [NOW + timedelta(microseconds=750000)]
                starts = []

                def token():
                    clock[0] += timedelta(seconds=8)
                    return "tok"

                def fetch(*args):
                    starts.append(clock[0])
                    return answer

                with mock.patch.object(t3, "utcnow", side_effect=lambda: clock[0]), \
                        mock.patch.object(t3, "read_oauth_token", side_effect=token), \
                        mock.patch.object(t3, "fetch_usage", side_effect=fetch):
                    t3.api_usage_limits(self.dir)
                    clock[0] = NOW + timedelta(seconds=300)
                    t3.api_usage_limits(self.dir)
                    self.assertEqual(starts, [NOW + timedelta(seconds=8, microseconds=750000)])
                    clock[0] = NOW + timedelta(seconds=308, microseconds=749999)
                    t3.api_usage_limits(self.dir)
                    self.assertEqual(len(starts), 1)
                    clock[0] = NOW + timedelta(seconds=308, microseconds=750000)
                    t3.api_usage_limits(self.dir)
                    self.assertEqual(len(starts), 2)
                    self.assertGreaterEqual((starts[1] - starts[0]).total_seconds(), 300)

    def test_failed_dispatch_stamp_write_prevents_http(self):
        save = t3.save_api_cache
        calls = []

        def fail_second_write(path, snapshot):
            calls.append(snapshot)
            return save(path, snapshot) if len(calls) == 1 else False

        with mock.patch.object(t3, "save_api_cache", side_effect=fail_second_write), \
                mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                mock.patch.object(t3, "fetch_usage") as fetch:
            self.assertIsNone(t3.api_usage_limits(self.dir))
        self.assertEqual(len(calls), 2)
        fetch.assert_not_called()

    def test_invalid_newer_t3_preserves_cached_stop(self):
        for wid, kind, used in (("five_hour", "session", 92), ("seven_day", "weekly", 95),
                                ("seven_day", "weekly", 99)):
            with self.subTest(window=wid):
                write_t3_cache(self.dir, NOW, used=float("nan"))
                self.api.write_text(json.dumps({"checkedAt": iso(NOW - timedelta(minutes=1)),
                                               "windows": [window(wid, kind, 100 - used)]}))
                code, result, fetch = self.run_main("--weekly-threshold", "5")
                fetch.assert_not_called()
                self.assertEqual((code, result["decision"]), (10, "stop"))
                self.assertEqual(result["providers"][0]["source"], "anthropic-api")

    def test_partial_t3_preserves_weekly_stop_from_api_in_both_modes(self):
        windows = [window("five_hour", "session", 50), window("seven_day_fable", "weekly", float("nan"))]
        (self.dir / "claudeAgent.json").write_text(json.dumps({
            "usageLimits": {"checkedAt": iso(NOW), "windows": windows},
        }))
        self.api.write_text(json.dumps({"checkedAt": iso(NOW - timedelta(seconds=60)), "windows": [
            window("five_hour", "session", 1), window("seven_day_claude-fable-5", "weekly", 1),
        ]}))
        for mode in ("auto", "always"):
            with self.subTest(mode=mode):
                code, result, fetch = self.run_main("--api", mode, "--weekly-threshold", "5", "--model", "fable")
                fetch.assert_not_called()
                self.assertEqual((code, result["decision"]), (10, "stop"))
                self.assertEqual(result["lowest_session_remaining_pct"], 50)
                self.assertEqual(result["lowest_weekly_remaining_pct"], 1)
                self.assertEqual([r["id"] for r in result["stop_reasons"]], ["seven_day_fable"])

    def test_mixed_model_id_without_display_name_does_not_apply_to_sonnet(self):
        answer = {
            "five_hour": {"utilization": 50},
            "seven_day_fable": {"utilization": 40},
            "limits": [{"kind": "weekly_scoped", "percent": 96,
                        "scope": {"model": {"id": "claude-fable-5"}}}],
        }
        code, result, _ = self.run_main("--weekly-threshold", "5", "--model", "sonnet", answer=answer)
        self.assertEqual((code, result["decision"]), (0, "continue"))
        windows = result["providers"][0]["windows"]
        self.assertEqual({w["id"]: w["remaining_pct"] for w in windows}, {"five_hour": 50, "seven_day_fable": 4})
        code, result, fetch = self.run_main("--weekly-threshold", "5", "--model", "fable")
        fetch.assert_not_called()
        self.assertEqual((code, result["decision"]), (10, "stop"))

    def test_slow_reservation_and_failed_http_use_completion_for_throttle(self):
        save = t3.save_api_cache
        clock, starts, saves = [NOW], [], []

        def delayed_save(path, snapshot):
            saves.append(snapshot)
            if len(saves) == 2:
                clock[0] += timedelta(seconds=8)
            return save(path, snapshot)

        def fetch(*args):
            starts.append(clock[0])
            clock[0] += timedelta(seconds=3)
            return None

        with mock.patch.object(t3, "utcnow", side_effect=lambda: clock[0]), \
                mock.patch.object(t3, "save_api_cache", side_effect=delayed_save), \
                mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                mock.patch.object(t3, "fetch_usage", side_effect=fetch):
            t3.api_usage_limits(self.dir)
            for elapsed in (300, 308, 310.999999, 311):
                clock[0] = NOW + timedelta(seconds=elapsed)
                t3.api_usage_limits(self.dir)
                expected = [NOW + timedelta(seconds=8)]
                if elapsed == 311:
                    expected.append(clock[0] - timedelta(seconds=3))
                self.assertEqual(starts, expected)

    def test_failed_publication_preserves_stop_for_later_calls(self):
        self.api.write_text(json.dumps({"checkedAt": iso(NOW - timedelta(minutes=10)), "windows": [
            window("seven_day_fable", "weekly", 50),
        ]}))
        replace = os.replace
        calls = []

        def fail_final_replace(src, dest):
            if dest == self.api:
                calls.append(dest)
                if len(calls) >= 3:
                    raise PermissionError("cache is open without delete sharing")
            return replace(src, dest)

        with mock.patch.object(t3.os, "replace", side_effect=fail_final_replace):
            options = ("--weekly-threshold", "5", "--model", "fable")
            first, data, fetch = self.run_main(*options, answer={"seven_day_fable": {"utilization": 99}})
            fetch.assert_called_once()
            self.assertEqual((first, data["decision"]), (10, "stop"))
            second, data, fetch = self.run_main(*options)
            fetch.assert_not_called()
            self.assertEqual((second, data["decision"], data["lowest_weekly_remaining_pct"]), (10, "stop", 1))

    def test_publication_retries_while_a_concurrent_reader_has_the_cache_open(self):
        replace = os.replace
        reader_open, allow_close, reader_closed = threading.Event(), threading.Event(), threading.Event()
        conflicts, reads = [], []

        def read_cache():
            try:
                with self.api.open(encoding="utf-8") as reader:
                    reads.append(json.load(reader))
                    reader_open.set()
                    allow_close.wait(timeout=5)
            finally:
                reader_closed.set()

        reader = threading.Thread(target=read_cache)

        def replace_with_reader(src, dest):
            candidate = json.loads(Path(src).read_text(encoding="utf-8"))
            if dest == self.api and candidate.get("checkedAt"):
                if reader.ident is None:
                    reader.start()
                    self.assertTrue(reader_open.wait(timeout=5))
                if not reader_closed.is_set():
                    conflicts.append(dest)
                    if os.name != "nt":
                        raise PermissionError("simulate Windows reader without delete sharing")
            return replace(src, dest)

        def release_reader(_delay):
            allow_close.set()
            self.assertTrue(reader_closed.wait(timeout=5))

        try:
            with mock.patch.object(t3.os, "replace", side_effect=replace_with_reader), \
                    mock.patch.object(time, "sleep", side_effect=release_reader):
                code, result, fetch = self.run_main("--weekly-threshold", "5", "--model", "fable",
                                                    answer={"seven_day_fable": {"utilization": 99}})
            fetch.assert_called_once()
            self.assertEqual((code, result["decision"]), (10, "stop"))
            self.assertEqual(conflicts, [self.api])
            self.assertIn("lastAttemptAt", reads[0])
            self.assertEqual(t3.load_api_cache(self.api)["windows"][0]["usedPercent"], 99)
        finally:
            allow_close.set()
            if reader.ident is not None:
                reader.join(timeout=5)

    def test_unwritable_cache_after_http_fences_old_result_until_safe_retry(self):
        write_t3_cache(self.dir, NOW, used=50)
        self.api.write_text(json.dumps({"checkedAt": iso(NOW - timedelta(minutes=10)), "windows": [
            window("seven_day_fable", "weekly", 50),
        ]}))
        replace = os.replace
        replacements = []

        def fail_completion_and_recovery(src, dest):
            replacements.append(dest)
            if len(replacements) > 2:
                raise OSError("no space left")
            return replace(src, dest)

        options = ("--weekly-threshold", "5", "--model", "fable")
        answer = {"seven_day_fable": {"utilization": 99}}
        with mock.patch.object(t3.os, "replace", side_effect=fail_completion_and_recovery):
            code, result, fetch = self.run_main("--api", "always", *options, answer=answer)
            self.assertEqual((code, result["decision"]), (10, "stop"))
            fetch.assert_called_once()
            code, result, fetch = self.run_main(*options)
            self.assertEqual((code, result["decision"]), (20, "unknown"))
            fetch.assert_not_called()

        # A late observer cannot know when the interrupted request was sent.
        with mock.patch.object(t3, "utcnow", return_value=NOW + timedelta(seconds=350)):
            code, result, fetch = self.run_main("--api", "always", *options, answer=answer)
            self.assertEqual((code, result["decision"]), (20, "unknown"))
            fetch.assert_not_called()
        with mock.patch.object(t3, "utcnow", return_value=NOW + timedelta(seconds=650)):
            code, result, fetch = self.run_main("--api", "always", *options, answer=answer)
            self.assertEqual((code, result["decision"]), (10, "stop"))
            fetch.assert_called_once()

    def test_cache_write_closes_raw_fd_when_fdopen_fails(self):
        captured = []

        def fail_fdopen(fd, *args, **kwargs):
            captured.append(fd)
            raise OSError("fdopen failed")

        with mock.patch.object(t3.os, "fdopen", side_effect=fail_fdopen):
            self.assertFalse(t3.save_api_cache(self.api, {"windows": []}))
        self.assertEqual(len(captured), 1)
        with self.assertRaises(OSError):
            os.fstat(captured[0])
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_windows_unlock_seeks_before_unlock_and_closes_even_on_failure(self):
        windows = mock.Mock(LK_UNLCK=1)
        calls = mock.Mock()
        calls.attach_mock(windows.locking, "locking")
        for error in (None, OSError("unlock failed")):
            with self.subTest(error=error):
                calls.reset_mock()
                windows.locking.side_effect = error
                with mock.patch.object(t3.os, "name", "nt"), mock.patch.dict(sys.modules, {"msvcrt": windows}), \
                        mock.patch.object(t3.os, "lseek", calls.lseek), mock.patch.object(t3.os, "close", calls.close):
                    if error:
                        with self.assertRaises(OSError):
                            t3._unlock(42)
                    else:
                        t3._unlock(42)
                self.assertEqual(calls.mock_calls, [
                    mock.call.lseek(42, 0, os.SEEK_SET), mock.call.locking(42, windows.LK_UNLCK, 1),
                    mock.call.close(42),
                ])

    def test_old_and_mixed_model_windows_stop_without_duplicates(self):
        for mixed in (False, True):
            with self.subTest(mixed=mixed):
                self.api.unlink(missing_ok=True)
                answer = {"five_hour": {"utilization": 50}, "seven_day_fable": {"utilization": 96}}
                if mixed:
                    answer["limits"] = [{"kind": "session", "percent": 50}]
                code, result, _ = self.run_main("--weekly-threshold", "5", "--model", "fable", answer=answer)
                self.assertEqual((code, result["decision"]), (10, "stop"))
                self.assertEqual([w["id"] for w in result["providers"][0]["windows"]],
                                 ["five_hour", "seven_day_fable"])

    def test_process_lock_survives_old_mtime_and_holder_exit(self):
        lock = self.api.with_name("api.json.lock")
        ready = self.dir / "ready"
        worker = """
import importlib.util, sys
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
spec = importlib.util.spec_from_file_location('limits', sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
def now():
    Path(sys.argv[2]).touch()
    sys.stdin.readline()
    return datetime.now(timezone.utc)
m.utcnow = now
m.read_oauth_token = lambda: None
m.api_usage_limits(Path(sys.argv[2]).parent)
"""
        # Freeze the origin/main lock protocol (2ffcabeb) so shallow checkouts
        # can exercise the old stale-lock reaper in an independent process.
        legacy = """
import os, sys, time
from pathlib import Path, PureWindowsPath
lock = Path(sys.argv[1])
for _ in range(2):
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        print('would send HTTP', flush=True)
        lock.unlink()
        break
    except FileExistsError:
        try:
            if time.time() - lock.stat().st_mtime <= 60:
                break
            lock.unlink()
        except OSError:
            break
    except OSError:
        break
"""
        proc = subprocess.Popen([sys.executable, "-B", "-c", worker, str(SCRIPT), str(ready)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            if not ready.exists():
                proc.kill()
                stdout, stderr = proc.communicate(timeout=10)
                self.fail(f"Holder did not acquire the lock. stdout={stdout!r}; stderr={stderr!r}")
            old = time.time() - 3600
            os.utime(lock, (old, old))
            result = subprocess.run([sys.executable, "-B", "-c", legacy, str(lock)],
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "", result.stderr)
            self.assertTrue(lock.exists())
            with mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                    mock.patch.object(t3, "fetch_usage", return_value=API_ANSWER) as fetch:
                self.assertIsNone(t3.api_usage_limits(self.dir))
                fetch.assert_not_called()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            try:
                proc.communicate(timeout=10)
            except (subprocess.TimeoutExpired, ValueError):
                proc.wait(timeout=10)
        with mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                mock.patch.object(t3, "fetch_usage", return_value=API_ANSWER) as fetch:
            self.assertIsNotNone(t3.api_usage_limits(self.dir))
            fetch.assert_called_once()

    # P1-1: интервал запросов к API

    def test_failed_attempt_write_means_no_request(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        with mock.patch.object(t3.os, "replace", side_effect=OSError("read-only")), \
                mock.patch.object(t3, "read_oauth_token", return_value="tok") as tok, \
                mock.patch.object(t3, "fetch_usage", return_value=API_ANSWER) as fetch:
            self.assertIsNone(t3.api_usage_limits(self.dir, 300))
        fetch.assert_not_called()
        tok.assert_not_called()
        self.assertFalse(self.api.exists())
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith(".claude-usage-")], [])

    def test_failed_attempt_write_cli_gives_unknown(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        with mock.patch.object(t3.os, "replace", side_effect=OSError("read-only")):
            code, result, fetch = self.run_main("--provider", "claudeAgent", "--session-threshold", "20")
        fetch.assert_not_called()
        self.assertEqual((code, result["decision"]), (20, "unknown"))

    def test_attempt_stamp_from_the_future_is_fresh(self):
        self.api.write_text(json.dumps({"windows": [], "lastAttemptAt": iso(NOW + timedelta(seconds=5))}))
        with mock.patch.object(t3, "read_oauth_token", return_value="tok") as tok, \
                mock.patch.object(t3, "fetch_usage", return_value=API_ANSWER) as fetch:
            self.assertIsNone(t3.api_usage_limits(self.dir, 300))
        fetch.assert_not_called()
        tok.assert_not_called()

    def test_two_processes_with_skewed_clocks_make_one_request(self):
        # The second process read its clock earlier than the first one wrote lastAttemptAt.
        with mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                mock.patch.object(t3, "fetch_usage", return_value=API_ANSWER) as fetch:
            t3.api_usage_limits(self.dir, 300)
            with mock.patch.object(t3, "utcnow", return_value=NOW - timedelta(seconds=3)):
                t3.api_usage_limits(self.dir, 300)
        self.assertEqual(fetch.call_count, 1)

    def test_clock_is_read_under_the_lock(self):
        events = []
        real_lock = t3._try_lock

        def lock(path):
            events.append("lock")
            return real_lock(path)

        def clock():
            events.append("now")
            return NOW
        with mock.patch.object(t3, "_try_lock", side_effect=lock), mock.patch.object(t3, "utcnow", side_effect=clock), \
                mock.patch.object(t3, "read_oauth_token", return_value=None):
            t3.api_usage_limits(self.dir, 300)
        self.assertEqual(events, ["lock", "now"])

    def test_min_interval_below_300_is_rejected(self):
        for value in ("0", "299", "-1", "x"):
            with self.subTest(value=value):
                err = io.StringIO()
                with mock.patch.object(sys, "argv", ["t3_limits.py", "--api-min-interval", value]), \
                        contextlib.redirect_stderr(err), mock.patch.object(t3, "fetch_usage") as fetch:
                    with self.assertRaises(SystemExit) as stop:
                        t3.main()
                self.assertEqual(stop.exception.code, 2)
                self.assertIn("--api-min-interval", err.getvalue())
                fetch.assert_not_called()
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--api-min-interval", "0", "--api", "never"],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(result.returncode, 2)

    def test_library_call_cannot_lower_the_interval(self):
        with mock.patch.object(t3, "read_oauth_token", return_value="tok"), \
                mock.patch.object(t3, "fetch_usage", return_value=API_ANSWER) as fetch:
            t3.api_usage_limits(self.dir, 0)
            with mock.patch.object(t3, "utcnow", return_value=NOW + timedelta(seconds=60)):
                t3.api_usage_limits(self.dir, 0)
        self.assertEqual(fetch.call_count, 1)

    def test_always_mode_keeps_interval_in_cli(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=1))
        _, _, fetch = self.run_main("--api", "always")
        self.assertEqual(fetch.call_count, 1)
        _, result, fetch = self.run_main("--api", "always")
        fetch.assert_not_called()
        self.assertEqual(result["providers"][0]["source"], "anthropic-api")  # served from the local cache

    # P1-2: невалидные данные кэша не роняют CLI

    def test_garbage_checked_at_with_valid_api(self):
        write_t3_cache(self.dir, NOW)
        cache = json.loads((self.dir / "claudeAgent.json").read_text())
        for value in ("garbage", 5, ["x"], {"a": 1}):
            with self.subTest(checked_at=value):
                cache["usageLimits"]["checkedAt"] = value
                (self.dir / "claudeAgent.json").write_text(json.dumps(cache))
                self.api.unlink(missing_ok=True)
                code, result, fetch = self.run_main("--provider", "claudeAgent")
                fetch.assert_called_once()
                self.assertEqual(code, 0)
                self.assertEqual(result["providers"][0]["source"], "anthropic-api")

    def test_newer_never_raises(self):
        for a, b in (("garbage", iso(NOW)), (iso(NOW), "garbage"), (None, None), (5, iso(NOW))):
            self.assertFalse(t3.newer(a, b))
        self.assertTrue(t3.newer(iso(NOW), iso(NOW - timedelta(seconds=1))))

    def test_invalid_used_percent_is_dropped_everywhere(self):
        for bad in BAD_PERCENTS:
            with self.subTest(bad=repr(bad)[:20]):
                self.assertFalse(t3.valid_pct(bad))
                raw = [{"id": "five_hour", "kind": "session", "usedPercent": bad},
                       {"id": "seven_day", "kind": "weekly", "usedPercent": 40}]
                self.assertEqual([w["id"] for w in t3.normalize_windows(raw, NOW)], ["seven_day"])
                self.api.write_text(json.dumps({"checkedAt": iso(NOW), "windows": raw}))
                self.assertEqual([w["id"] for w in t3.load_api_cache(self.api)["windows"]], ["seven_day"])
                data = {"limits": [{"kind": "session", "percent": bad}, {"kind": "weekly_all", "percent": 40}]}
                self.assertEqual([w["id"] for w in t3.parse_usage(data)], ["seven_day"])

    def test_huge_or_nan_percent_in_t3_cache_cli(self):
        for bad in (10**400, float("nan"), True, -1, 101, "5"):
            with self.subTest(bad=repr(bad)[:20]):
                (self.dir / "claudeAgent.json").write_text(json.dumps({"usageLimits": {
                    "checkedAt": iso(datetime.now(timezone.utc)),
                    "windows": [{"id": "five_hour", "kind": "session", "usedPercent": bad}]}}))
                result = subprocess.run(
                    [sys.executable, "-B", "-X", "utf8", str(SCRIPT), "--cache-dir", str(self.dir), "--json",
                     "--api", "never", "--session-threshold", "20"],
                    capture_output=True, text=True, encoding="utf-8", timeout=60)
                self.assertEqual(result.stderr, "")
                self.assertEqual(result.returncode, 20)
                self.assertEqual(json.loads(result.stdout)["providers"][0]["windows"], [])

    def test_broken_cache_fields_do_not_crash_table(self):
        (self.dir / "claudeAgent.json").write_text(json.dumps({
            "instanceId": ["x"], "displayName": 5, "auth": "plan", "usageLimits": {
                "checkedAt": iso(datetime.now(timezone.utc)), "unavailable": "down",
                "windows": [{"id": {"a": 1}, "label": ["l"], "kind": 3, "usedPercent": 10, "resetsAt": 7}]}}))
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPT), "--cache-dir", str(self.dir),
                                 "--api", "never", "--threshold", "5"],
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, 0)

    def test_api_windows_use_split_thresholds(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=45))
        answer = {"limits": [{"kind": "session", "percent": 50},
                             {"kind": "weekly_all", "percent": 96},
                             {"kind": "weekly_scoped", "percent": 99, "scope": {"model": {"display_name": "Opus"}}}]}
        code, result, _ = self.run_main("--provider", "claudeAgent", "--session-threshold", "20",
                                        "--weekly-threshold", "5", "--model", "claude-sonnet", answer=answer)
        self.assertEqual(code, 10)
        self.assertEqual(result["decision"], "stop")
        self.assertEqual([r["id"] for r in result["stop_reasons"]], ["seven_day"])  # opus window not applicable
        self.assertEqual(result["lowest_session_remaining_pct"], 50)
        self.assertEqual(result["lowest_weekly_remaining_pct"], 4)
        self.assertEqual(result["providers"][0]["source"], "anthropic-api")


class HeavyResearchInvalidT3(unittest.TestCase):
    """P1-3: невалидное окно T3 не даёт heavy-research пройти порог."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "hr_limits_p13", ROOT / ".agents" / "skills" / "heavy-research" / "scripts" / "limits.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.mod.T3_CACHE = str(self.dir / "{}.json")
        self.mod.SNAP = str(self.dir / "no-statusline.json")

    def write(self, used):
        (self.dir / "claudeAgent.json").write_text(json.dumps({"usageLimits": {
            "checkedAt": iso(datetime.now(timezone.utc)),
            "windows": [{"id": "five_hour", "usedPercent": used}]}}))

    def run_main(self, api=({}, None)):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["limits.py", "--run", str(self.dir)]), \
                mock.patch.object(self.mod, "api_windows", return_value=api) as api_call, \
                contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as stop:
                self.mod.main()
        return stop.exception.code, json.loads(out.getvalue()), api_call

    def test_nan_window_is_not_continue(self):
        for bad in (float("nan"), 10**400, True, -1, 101, "5", None):
            with self.subTest(bad=repr(bad)[:20]):
                self.write(bad)
                code, result, api_call = self.run_main()
                api_call.assert_called_once()  # no valid T3 window: the API is asked next
                self.assertEqual(code, 20)
                self.assertEqual(result["decision"], "unknown")

    def test_nan_window_falls_back_to_api(self):
        self.write(float("nan"))
        code, result, _ = self.run_main(api=({"five_hour": {"remaining_pct": 15, "resets_at": None}}, 30))
        self.assertEqual((code, result["decision"], result["source"]), (10, "stop", "anthropic-api"))

    def test_valid_window_still_used(self):
        self.write(70)
        code, result, api_call = self.run_main()
        api_call.assert_not_called()
        self.assertEqual((code, result["decision"], result["source"]), (0, "continue", "t3-cache"))

    def test_invalid_statusline_and_manual_values_are_ignored(self):
        now = int(time.time())
        Path(self.mod.SNAP).write_text(json.dumps({"captured_at": now, "rate_limits": {
            "five_hour": {"used_percentage": float("nan")}}}))
        (self.dir / "limits-manual.json").write_text(json.dumps({"remaining_pct": float("nan"), "at": now}))
        code, result, _ = self.run_main()
        self.assertEqual((code, result["decision"]), (20, "unknown"))


class T3LimitsIssue1589Tests(unittest.TestCase):
    def test_provider_driver_match_and_skips_acp_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "antigravity.json").write_text(json.dumps({
                "instanceId": "antigravity", "driver": "antigravity", "enabled": False,
            }), encoding="utf-8")
            (directory / "antigravity_v_2.json").write_text(json.dumps({
                "instanceId": "antigravity_v_2", "driver": "antigravity", "enabled": True, "status": "ready",
                "usageLimits": {"checkedAt": iso(NOW), "windows": [
                    {"id": "five_hour", "label": "Session", "kind": "session", "usedPercent": 20,
                     "resetsAt": iso(NOW + timedelta(hours=2))}]},
            }), encoding="utf-8")
            (directory / "acp-auth-foo.json").write_text(json.dumps({"foo": "bar"}), encoding="utf-8")
            (directory / "acp-model-options-foo.json").write_text(json.dumps({"models": []}), encoding="utf-8")

            selected = t3.read_providers(directory, ["antigravity"], 900, NOW)
            self.assertEqual([p["provider"] for p in selected], ["antigravity_v_2"])
            self.assertEqual(len(selected[0]["windows"]), 1)

            all_enabled = t3.read_providers(directory, None, 900, NOW)
            self.assertEqual([p["provider"] for p in all_enabled], ["antigravity_v_2"])

    def test_cache_dir_userdata_sibling_and_t3code_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with mock.patch.object(t3.Path, "home", return_value=home):
                with mock.patch.dict(os.environ, {"PIG_T3_DATA_DIR": str(home / ".t3" / "userdata")}, clear=True):
                    self.assertEqual(t3.cache_dir(None), home / ".t3" / "caches")
                with mock.patch.dict(os.environ, {"T3_USERDATA": str(home / ".t3" / "userdata")}, clear=True):
                    self.assertEqual(t3.cache_dir(None), home / ".t3" / "caches")
                with mock.patch.dict(os.environ, {"T3CODE_HOME": str(home / "custom-t3")}, clear=True):
                    self.assertEqual(t3.cache_dir(None), home / "custom-t3" / "caches")


if __name__ == "__main__":
    unittest.main()
