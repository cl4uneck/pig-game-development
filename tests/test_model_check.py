import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

sys.dont_write_bytecode = True
from tools.model_check import canonical_model_id, check_model


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tools" / "model_check.py"
ULTRA_MODELS = ("gemini-4-neon", "claude-fable")


def catalog_roles():
    catalog = (ROOT / "subagents.md").read_text(encoding="utf-8")
    return set(re.findall(r"^\|\s*\*\*`([^`]+)`\*\*", catalog, flags=re.MULTILINE))


class ModelCheckTests(unittest.TestCase):
    def assert_decision(self, allowed, model, *, role="pr-reviewer", effort=None):
        decision = check_model(role, model, effort)
        self.assertEqual(decision.allowed, allowed, decision.reason)
        self.assertTrue(decision.reason)
        return decision

    def test_matrix_roles_and_tiers_match_catalog(self):
        matrix = json.loads((ROOT / "tools" / "model_matrix.json").read_text(encoding="utf-8"))
        self.assertEqual(set(matrix["role_tiers"]), catalog_roles() | {"orchestrator"})
        self.assertTrue(set(ULTRA_MODELS) <= set(matrix["ultra_models"]))
        for tier in ("orchestrator", "heavy"):
            self.assertEqual(matrix["tiers"][tier]["gpt-6.3-astra"], ["medium", "high"])
            self.assertNotIn("gpt-6.2-sol", matrix["tiers"][tier])
        for tiers in matrix["role_tiers"].values():
            self.assertTrue(set(tiers) <= matrix["tiers"].keys())
        for models in matrix["tiers"].values():
            for model in models:
                self.assertEqual(canonical_model_id(model), model)

    def test_ultra_models_are_denied_for_every_subagent_role(self):
        roles = sorted(catalog_roles() - {"orchestrator"})
        for model in ULTRA_MODELS:
            for role in roles:
                with self.subTest(role=role, model=model):
                    decision = self.assert_decision(False, model, role=role)
                    if role != "3d-artist":
                        self.assertIn("ultra model", decision.reason.lower())
                    self.assertEqual(decision.model_id, model)
            with self.subTest(role="orchestrator", model=model):
                self.assert_decision(True, model, role="orchestrator")

    def test_astra_is_allowed_in_all_general_roles(self):
        for role in sorted(catalog_roles() - {"3d-artist"}):
            for model, model_id in (
                ("codex/gpt-6.3-astra", "gpt-6.3-astra"),
                ("openai/gpt-6-2-astra", "gpt-6.2-astra"),
                ("codex/astra", "gpt-6.3-astra"),
            ):
                with self.subTest(role=role, model=model):
                    decision = self.assert_decision(True, model, role=role, effort="high")
                    self.assertEqual(decision.model_id, model_id)

    def test_3d_artist_requires_codex_astra_high(self):
        self.assert_decision(True, 'codex/gpt-6.3-astra', role='3d-artist', effort='high')
        for model, effort in (('codex/gpt-6.3-astra', 'medium'),
                              ('codex/gpt-6.2-astra', 'high'),
                              ('openai/gpt-6.3-astra', 'high'),
                              ('codex/gpt-6.1-terra', 'high')):
            self.assert_decision(False, model, role='3d-artist', effort=effort)

    def test_aliases_of_ultra_models_are_denied(self):
        for alias, model_id in (
            ("antigravity/neon", "gemini-4-neon"),
            ("anthropic/fable", "claude-fable"),
        ):
            with self.subTest(alias=alias):
                decision = self.assert_decision(False, alias)
                self.assertIn("ultra model", decision.reason.lower())
                self.assertEqual(decision.model_id, model_id)

    def test_pricing_ids_aliases_and_provider_prefixes(self):
        aliases = (
            "gpt-6-2-sol", "gpt-6.2-sol", "openai/gpt-6.2-sol",
            "GPT-6.2 Sol", "openrouter/openai/GPT-6.2 Sol", "codex/gpt-6.1-sol",
        )
        for alias in aliases:
            with self.subTest(alias=alias):
                self.assertEqual(canonical_model_id(alias), "gpt-6.2-sol")
                result = self.assert_decision(True, alias, effort="medium")
                self.assertEqual(result.model_id, "gpt-6.2-sol")
                self.assert_decision(True, alias, role="gameplay-programmer")

    def test_tier_recommendations_do_not_restrict_eligibility(self):
        for model in ("gpt-6-luna", "gpt-6.3-astra", "openrouter/meta/muse-ember-1.1:free"):
            with self.subTest(model=model):
                self.assert_decision(True, model, effort="low")
                self.assert_decision(True, model, role="build-runner", effort="high")

    def test_persistent_effort_is_only_available_to_orchestrator(self):
        for role in ("build-runner", "pr-reviewer", "gameplay-programmer"):
            with self.subTest(role=role):
                decision = self.assert_decision(False, "sol", role=role, effort=" Persistent ")
                self.assertIn("persistent", decision.reason.lower())
        self.assert_decision(True, "sol", role="orchestrator", effort="persistent")

    def test_unknown_values_are_denied_with_specific_reasons(self):
        for model in ("unlisted", "openai/gpt-6.2-sol-impostor", "sol:typo"):
            with self.subTest(model=model):
                decision = self.assert_decision(False, model)
                self.assertIsNone(decision.model_id)
                self.assertIn("unknown model", decision.reason.lower())
        self.assertIn("unknown role", self.assert_decision(False, "sol", role="typo").reason.lower())
        self.assertIn("unknown effort", self.assert_decision(False, "sol", effort="typo").reason.lower())

    def test_cli_json_reports_decision_and_returns_exact_exit_codes(self):
        for model, code, model_id in (
            ("openai/GPT-6.2 Sol", 0, "gpt-6.2-sol"),
            ("astra", 0, "gpt-6.3-astra"),
            ("unknown-model", 1, None),
        ):
            with self.subTest(model=model):
                result = subprocess.run(
                    [sys.executable, str(CLI), "--role", "pr-reviewer", "--model", model, "--json"],
                    capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=60,
                )
                self.assertEqual(result.returncode, code, result.stderr)
                result_json = json.loads(result.stdout)
                self.assertEqual(result_json["allowed"], code == 0)
                self.assertEqual(result_json["model_id"], model_id)
                self.assertTrue(result_json["reason"])

    def test_cli_plain_text_explains_persistent_effort(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "--role", "pr-reviewer", "--model", "astra", "--effort", "persistent"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("persistent", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
