"""tools/t3_limits.py: разбор ответа /api/oauth/usage и выбор источника (без сети и без Keychain)."""

import http.client
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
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

    def tearDown(self):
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

    def test_always_ignores_throttle(self):
        write_t3_cache(self.dir, NOW - timedelta(minutes=2))
        (self.dir / "api.json").write_text(json.dumps({"checkedAt": iso(NOW), "windows": []}))
        out, fetch, _ = self.run_fallback(mode="always")
        fetch.assert_called_once()
        self.assertEqual(out[0]["source"], "anthropic-api")

    def test_cache_file_has_no_secrets(self):
        self.run_fallback()
        text = (self.dir / "api.json").read_text()
        self.assertNotIn("tok", text)
        self.assertNotIn("example.com", text)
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


if __name__ == "__main__":
    unittest.main()
