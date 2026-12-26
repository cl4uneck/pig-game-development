import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import t3_usage as usage


class T3UsageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ws = self.root / "pig"
        self.db = sqlite3.connect(self.root / "statev2.sqlite")
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE projection_projects(project_id,workspace_root);
        CREATE TABLE orchestration_v2_projection_threads(thread_id,project_id);
        CREATE TABLE orchestration_v2_projection_provider_threads(provider_thread_id,driver,payload_json);
        CREATE TABLE orchestration_v2_projection_provider_turns(
          provider_turn_id,thread_id,provider_thread_id,run_attempt_id,status,started_at,payload_json);
        CREATE TABLE orchestration_v2_projection_run_attempts(attempt_id,run_id);
        CREATE TABLE orchestration_v2_projection_runs(run_id,payload_json);
        INSERT INTO orchestration_v2_projection_threads VALUES ('main',1),('child',1),('other',2);
        """)
        self.db.executemany("INSERT INTO projection_projects VALUES (?,?)", [(1, str(self.ws)), (2, str(self.ws)+"-other")])
        self.session = "12345678-1234-1234-1234-123456789012"
        self.provider("codex", self.session)
        self.counters = dict(usageScope="main_agent", usageStatus="complete", inputTokens=100,
                             cachedInputTokens=60, outputTokens=10, reasoningTokens=4, models=["gpt-6.3-astra"])

    def provider(self, driver, session):
        self.db.execute("INSERT INTO orchestration_v2_projection_provider_threads VALUES (?,?,?)",
                        (driver, driver, json.dumps(dict(nativeThreadRef=dict(nativeId=session)))))

    def turn(self, ref, thread="main", driver="codex", status="completed", **updates):
        payload = dict(nativeTurnRef=dict(nativeId=ref), turnTokenUsage={**self.counters, **updates},
                       tokenUsage=dict(inputTokens=999999999), prompt="private-text")
        self.db.execute("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,?,1,?,?,?)",
                        (ref + thread, thread, driver, status, "2026-12-10T23:59:00Z", json.dumps(payload)))

    def collect(self):
        self.db.commit()
        return usage.collect(self.root, self.ws, "test", homes=[self.root])

    def test_project_filter_native_dedup_subagent_and_cost(self):
        self.turn("first-turn")
        self.turn("first-turn", "child")  # duplicate fork reference
        self.turn("second-turn", "child")
        self.turn("unrelated", "other")
        self.turn("unfinished", status="running")
        self.turn("missing", usageStatus="unavailable")
        self.turn("wrong-scope", usageScope="agent_and_children")
        self.turn("invalid", cachedInputTokens=101)
        doc = self.collect()
        stats = usage.summarize(doc)
        self.assertEqual((stats["turns"], stats["complete"]), (5, 2))
        self.assertEqual((stats["input"], stats["cached"], stats["output"]), (200, 120, 20))
        self.assertEqual(stats["micro_usd"], 2 * (40 * 8 + 60 * .4 + 10 * 40))
        self.assertEqual(doc["daily"][0]["day"], "2026-12-10")
        for value in ("first-turn", "private-text", self.session, str(self.root), "prompt", "thread_id"):
            self.assertNotIn(value, json.dumps(doc))
        with self.assertRaises(ValueError):
            usage.summarize(dict(doc, prompt="private-text"))
        with self.assertRaises(ValueError):
            usage.summarize(dict(doc, daily=doc["daily"] * 2))

    def test_project_root_alias_and_unusable_paths(self):
        self.ws.mkdir()
        alias = self.root / "alias"
        self.turn("mine")
        self.turn("foreign", "other")
        self.db.execute("UPDATE projection_projects SET workspace_root=? WHERE project_id=1", (str(alias),))
        self.db.executemany("INSERT INTO projection_projects VALUES (3,?)",
                            [(None,), ("",), (".",), (str(self.root / "broken"),)])
        resolve = Path.resolve

        # Simulate a symlink or junction without requiring Windows symlink privileges.
        def canonical(path):
            if path == self.root / "broken":
                raise OSError("Unavailable directory")
            return resolve(self.ws if path == alias else path)

        with patch.object(Path, "resolve", canonical):
            self.assertEqual(usage.summarize(self.collect())["turns"], 1)

    def test_exact_rate_only_and_unknown_price(self):
        self.turn("one")
        self.turn("two", models=["gpt-6.3-astra-special"])
        self.turn("three", models=["gpt-6-luna", "gpt-6.3-astra"])
        self.turn("four", models=["openrouter/meta/muse-ember-1.1:free"])
        rate = dict(input_cost_per_token=1e-6, cache_read_input_token_cost=0, output_cost_per_token=2e-6)
        (self.root / "usage-model-rates.json").write_text(json.dumps(
            dict(fetchedAtMs=1797376307031, document={"gpt-6.3-astra": rate})))
        doc = self.collect()
        stats = usage.summarize(doc)
        self.assertEqual((stats["complete"], stats["priced"]), (4, 2))
        self.assertEqual(doc["fallback_models"], ["muse-ember-1.1"])
        self.assertEqual(stats["micro_usd"], 60 + 17)

    def test_rate_unit_change_uses_project_estimate_or_leaves_unknown(self):
        self.turn("one")
        self.turn("two", models=["gpt-6.3-astra-special"])
        card = dict(input_cost_per_token=0.20, cache_read_input_token_cost=0.05, output_cost_per_token=0.60)
        (self.root / "usage-model-rates.json").write_text(json.dumps({
            "fetchedAtMs": 1797376307031,
            "document": {"gpt-6.3-astra": card, "gpt-6.3-astra-special": card}}))
        doc = self.collect()
        stats = usage.summarize(doc)
        self.assertEqual(doc["fallback_models"], ["gpt-6.3-astra"])
        self.assertEqual((stats["priced"], stats["micro_usd"]), (1, 744))

    def test_timestamp_units_zone_and_rejection(self):
        for stamp in (1797376307031, "1797376307031", 1797376307031.0, "2026-12-16T01:00:00+02:00"):
            self.assertEqual(usage.utc_day(stamp).isoformat(), "2026-12-15")
        for stamp in (None, "not-a-date", "2026-12-16T01:00:00", 1797376307, 1e18):
            with self.assertRaises(ValueError):
                usage.utc_day(stamp)

    def test_worktree_common_dir_uses_parent_of_owning_repo(self):
        common = self.ws / "pig-game-development/.git"
        with patch.object(usage.subprocess, "check_output", return_value=str(common) + "\n"):
            self.assertEqual(usage.find_workspace(), self.ws)

    def test_recover_archived_codex_by_pair_never_add_context_or_cumulative(self):
        self.turn("exact", usageStatus="partial")
        self.turn("different", usageStatus="unavailable")
        folder = self.root / "archived_sessions"
        folder.mkdir()
        def count(total):
            info = dict(total_token_usage=dict(total_tokens=total),
                        last_token_usage=dict(input_tokens=120, cached_input_tokens=75, output_tokens=8))
            return dict(payload=dict(type="token_count", info=info))

        entries = [dict(type="turn_context", payload=dict(turn_id="first")), count(50000),
                   dict(payload=dict(type="task_started", turn_id="exact")), count(50128), count(50128), count(50256)]
        (folder / f"rollout-{self.session}.jsonl").write_text("\n".join(map(json.dumps, entries)))
        stats = usage.summarize(self.collect())
        self.assertEqual((stats["input"], stats["cached"], stats["output"]), (240, 150, 16))
        self.assertEqual((stats["codex_log"], stats["partial"], stats["turns"]), (1, 1, 2))

    def test_pi_recovery_only_under_trusted_directory_and_single_turn(self):
        folder = self.root / "providers/pi-packet/agent/sessions/project"
        folder.mkdir(parents=True)
        path = folder / "session.jsonl"
        msg = dict(role="assistant", usage=dict(input=20, output=4, cacheRead=5, cacheWrite=0, totalTokens=29))
        path.write_text(json.dumps(dict(id="message-1", message=msg)) + "\n")
        self.provider("pi", str(path))
        self.turn("pi-turn", driver="pi", usageStatus="unavailable")
        stats = usage.summarize(self.collect())
        self.assertEqual((stats["input"], stats["cached"], stats["output"], stats["pi_log"]), (25, 5, 4, 1))
        self.turn("second", driver="pi", usageStatus="unavailable")
        with self.assertRaises(ValueError):
            usage.summarize(self.collect())

    def test_single_source_per_author_and_preserve_existing_file_on_failure(self):
        self.turn("turn")
        doc = self.collect()
        for sub in ("usage", "contributors"):
            (self.root / "logs" / sub).mkdir(parents=True)
        path = self.root / "logs/usage/test.json"
        (self.root / "logs/contributors/test.json").write_text("{}")
        path.write_text(json.dumps(doc))
        old = path.read_bytes()
        rows = [("`test`", "duplicate"), ("`user`", "manual"), ("**Итого**", "all")]
        included = set()
        def total(handles):
            included.update(handles)
            return ("**Итого**", "manual total")
        md = "\n".join(usage.render_usage(self.root, rows, total))
        self.assertEqual(included, {"user"})
        self.assertNotIn("duplicate", md)
        self.assertIn("2026-12-10", md)
        self.assertIn("1/1", usage.api_summary(self.root))
        with patch.object(usage, "ROOT", self.root), patch.object(sys, "argv", [
                "t3_usage", "--include-project-history", "--contributor", "test", "--workspace", str(self.ws),
                "--data-dir", str(self.root / "missing")]):
            self.assertEqual(usage.main(), 2)
            sys.argv[-1] = str(self.root)
            self.db.execute("UPDATE orchestration_v2_projection_provider_turns SET started_at = NULL")
            self.db.commit()
            with patch.object(usage, "prices", return_value=({}, None, "2026-12-12", set())):
                self.assertEqual(usage.main(), 2)
        self.assertEqual(path.read_bytes(), old)

    def test_active_disabled_historical_empty_and_unknown_provider_details(self):
        settings = {"providerInstances": {
            "codex": dict(driver="codex", enabled=False, displayName="employee-name"),
            "opencode_openrouter_opaque": dict(driver="opencode", enabled=True, environment={"key": "hidden"}),
            "unused-account": dict(driver="custom", enabled=False)}}
        (self.root / "settings.json").write_text(json.dumps(settings))
        self.turn("a")
        for key in ("opencode_openrouter_opaque", "retired-provider"):
            self.provider(key, "secret" + key)
            self.turn("ref-" + key, driver=key)
        doc = self.collect()
        self.assertEqual(doc["providers"]["Codex 1"], "disabled")
        self.assertEqual(doc["providers"]["OpenRouter 1"], "enabled")
        self.assertEqual(doc["providers"]["Claude 1"], "unknown")
        self.assertIn("historical", doc["providers"].values())
        self.assertEqual(len(doc["daily"]), 3)
        self.assertEqual(usage.summarize(doc)["input"], 300)
        for value in ("opaque", "employee-name", "hidden", "secret", "retired-provider", "unused-account"):
            self.assertNotIn(value, json.dumps(doc))
        md = "\n".join(usage.render_usage(self.root, [], None, {("test", doc["machine"]): doc}))
        for expected in ("выключен", "только история", "статус неизвестен", "нет ходов", "OpenRouter 1"):
            self.assertIn(expected, md)
        for key, bad in (("machine", "private-pc"), ("providers", {"My User": "enabled"}),
                         ("providers", {"Codex 1": "bad"}), ("rates_date", "ok")):
            with self.assertRaises(ValueError):
                usage.summarize(dict(doc, **{key: bad}))

    def test_daily_range_requires_valid_inclusive_end(self):
        self.turn("range")
        self.db.commit()
        doc = self.collect()
        row = doc["daily"][0]
        row.update(day="2026-01-02", through="2026-01-31")
        usage.summarize(doc, allow_empty=True)
        self.assertEqual(usage.report_end(doc), "2026-01-31")
        for end in ("2026-01-01", "2026-02-30", "20260131", None):
            row["through"] = end
            with self.subTest(end=end), self.assertRaises(ValueError):
                usage.summarize(doc, allow_empty=True)

    def test_activation_boundary_uses_instant_and_preserves_provider_inventory(self):
        self.turn("early")
        self.db.commit()
        (self.root / "settings.json").write_text('{"providerInstances":{"codex":{"enabled":false}}}')
        doc = usage.collect(self.root, self.ws, "test", since="2026-12-11T01:59:00.000001+02:00")
        self.assertEqual(doc["daily"], [])
        self.assertEqual(doc["providers"]["Codex 1"], "disabled")
        self.assertFalse(usage.summarize(doc, allow_empty=True))
        doc = usage.collect(self.root, self.ws, "test", since="2026-12-10T23:59:00Z")
        self.assertEqual(usage.summarize(doc)["turns"], 1)

    def test_cli_never_silently_exports_history(self):
        (self.root / "logs/contributors").mkdir(parents=True)
        (self.root / "logs/contributors/test.json").write_text("{}")
        with patch.object(usage, "ROOT", self.root), patch.object(usage, "collect") as collect, \
                patch.object(sys, "argv", ["t3_usage", "--contributor", "test"]):
            self.assertEqual(usage.main(), 2)
            collect.assert_not_called()

    def test_provider_instance_column_for_two_accounts_sharing_driver_and_model(self):
        self.turn("one")
        self.provider("other-slot", "different-session")
        self.turn("two", driver="other-slot")
        self.db.execute("ALTER TABLE orchestration_v2_projection_provider_threads ADD COLUMN provider_instance_id")
        self.db.execute("UPDATE orchestration_v2_projection_provider_threads SET provider_instance_id=driver, driver='codex'")
        self.assertEqual({r["provider"] for r in self.collect()["daily"]}, {"Codex 1", "Codex 2"})

    def test_v1_report_and_v2_per_machine_never_double_counts_manual(self):
        self.turn("a")
        doc = self.collect()
        old = {k: v for k, v in doc.items() if k not in ("machine", "providers")}
        old.update(version=1, daily=[{k: v for k, v in r.items() if k != "provider"} for r in doc["daily"]])
        self.assertEqual(usage.summarize(old), usage.summarize(doc))
        snapshots = {("test", machine): dict(doc, machine=machine) for machine in ("m-" + "1"*12, "m-" + "2"*12)}
        self.assertEqual(usage.reports(self.root, snapshots)["test"][0]["input"], 200)
        rows = [("`test`", "duplicate"), ("**Итого**", "duplicate")]
        md = "\n".join(usage.render_usage(self.root, rows, None, snapshots))
        self.assertNotIn("duplicate", md)
        self.assertIn("2/2", md)
        self.assertNotIn("~$0.00", md)
        path = self.root / "logs/usage/test.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(doc))
        self.assertEqual(usage.output_path(self.root, "test", doc["machine"]), path)
        self.assertNotEqual(usage.output_path(self.root, "test", "m-123456789012"), path)

    def test_opencode_fallback_boundaries_and_full_t3_priority(self):
        folder = self.root / "providers/local/data/opencode"
        folder.mkdir(parents=True)
        db = sqlite3.connect(folder / "opencode.db")
        db.execute("create table session_message(id,session_id,type,seq,data)")
        self.provider("opencode", "ses")
        tokens = dict(input=60, cache=dict(read=70, write=0), output=7, reasoning=5)
        msg = json.dumps(dict(model=dict(id="gpt-6.3-astra"), tokens=tokens, content="never export"))
        for i, (ref, kind) in enumerate([("missing", "user"), ("reply", "assistant"), ("idle", "idle"),
                                          ("extra", "assistant"), ("full", "user"), ("more", "assistant")]):
            db.execute("insert into session_message values (?, 'ses', ?, ?, ?)", (ref, kind, i, msg))
        db.execute("""insert into session_message values ('error', 'ses', 'assistant', 1.5, '{}')""")
        db.commit()
        db.close()
        self.turn("missing", driver="opencode", status="cancelled", usageStatus="unavailable")
        self.turn("full", driver="opencode")
        doc = self.collect()
        stats = usage.summarize(doc)
        self.assertEqual((stats["complete"], stats["partial"], stats["opencode_log"]), (1, 1, 1))
        self.assertEqual((stats["input"], stats["cached"], stats["output"]), (230, 130, 22))
        self.assertNotIn("never export", json.dumps(doc))


if __name__ == "__main__":
    unittest.main()
