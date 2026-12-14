import sys

sys.dont_write_bytecode = True

from decimal import Decimal
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m6_deck_budget as budget


def make_card(**overrides):
    card = {
        "codeSha": "4101ba2eee37f25233696995aea1d42b4dc20b93",
        "deckModel": "LCD",
        "runtime": "native-linux",
        "resolution": "1280x800",
        "frameLimitActive": False,
    }
    card.update(overrides)
    return card


def make_frames_payload(repeats, **card_overrides):
    return {
        "card": make_card(**card_overrides),
        "repeats": repeats,
    }


def make_fonts_payload(elements, resolution="1280x800"):
    return {
        "resolution": resolution,
        "elements": elements,
    }


class FrameBudgetTests(unittest.TestCase):
    def test_incomplete_series_is_unconfirmed_in_cli(self):
        script = Path(budget.__file__).resolve()
        for count in (1, 2):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "frames.json"
                path.write_text(json.dumps(make_frames_payload(
                    [{"frameTimesMs": [20]}] * count
                )), encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, "-B", str(script), "frames", str(path), "--json"],
                    capture_output=True, text=True,
                )
                self.assertEqual(proc.returncode, budget.EXIT_UNCONFIRMED)
                report = json.loads(proc.stdout)
                self.assertEqual(report["status"], budget.STATUS_UNCONFIRMED)
                self.assertIsNone(report["spreadPassed"])
                self.assertIsNone(report["p95Spread"])
                self.assertTrue(any("at least 3 repeats" in r for r in report["unconfirmedReasons"]))

    def test_three_repeats_pass_within_budget_and_spread(self):
        payload = make_frames_payload([
            {"repeatIndex": 1, "frameTimesMs": [Decimal("20.0")] * 100},
            {"repeatIndex": 2, "frameTimesMs": [Decimal("20.5")] * 100},
            {"repeatIndex": 3, "frameTimesMs": [Decimal("20.99")] * 100},
        ])
        report = budget.evaluate_frames(payload)
        self.assertEqual(report["status"], budget.STATUS_PASS)
        self.assertEqual(report["exitCode"], budget.EXIT_PASS)
        self.assertTrue(report["spreadPassed"])
        self.assertEqual(Decimal(report["p95Spread"]), Decimal("0.0495"))
        self.assertEqual(report["budgetFailures"], [])

    def test_catches_stutter_run_that_passes_avg_fps(self):
        # 90% at 15 ms + 10% at 90 ms -> avg = 22.5 ms (44.44 fps >= 30),
        # but p95 = 90 ms, 1% low = 11.11 fps, and 10% frames > 33.3 ms.
        trace = [Decimal("15")] * 90 + [Decimal("90")] * 10
        payload = make_frames_payload([{"frameTimesMs": trace}] * 3)
        report = budget.evaluate_frames(payload)
        self.assertEqual(report["status"], budget.STATUS_FAIL)
        self.assertEqual(report["exitCode"], budget.EXIT_FAIL)
        rep = report["repeats"][0]
        self.assertGreaterEqual(Decimal(rep["avgFps"]), Decimal("30"))
        self.assertEqual(Decimal(rep["p50Ms"]), Decimal("15"))
        self.assertEqual(Decimal(rep["p95Ms"]), Decimal("90"))
        self.assertEqual(Decimal(rep["p99Ms"]), Decimal("90"))
        self.assertEqual(rep["overBudgetCount"], 10)
        self.assertFalse(rep["passed"])

    def test_strict_33_34ms_threshold_without_rounding(self):
        pass_payload = make_frames_payload([{"frameTimesMs": [Decimal("33.3")] * 100}] * 3)
        pass_report = budget.evaluate_frames(pass_payload)
        self.assertEqual(pass_report["status"], budget.STATUS_PASS)
        self.assertEqual(pass_report["repeats"][0]["overBudgetCount"], 0)

        fail_payload = make_frames_payload([
            {"frameTimesMs": [Decimal("16.0")] * 99 + [Decimal("33.34")]}
        ] * 3)
        fail_report = budget.evaluate_frames(fail_payload)
        self.assertEqual(fail_report["status"], budget.STATUS_FAIL)
        self.assertEqual(fail_report["exitCode"], budget.EXIT_FAIL)
        self.assertEqual(fail_report["repeats"][0]["overBudgetCount"], 1)

    def test_p95_spread_at_or_above_5_percent_fails(self):
        payload = make_frames_payload([
            {"repeatIndex": 1, "frameTimesMs": [Decimal("20.0")] * 100},
            {"repeatIndex": 2, "frameTimesMs": [Decimal("20.0")] * 100},
            {"repeatIndex": 3, "frameTimesMs": [Decimal("21.0")] * 100},
        ])
        report = budget.evaluate_frames(payload)
        self.assertEqual(report["status"], budget.STATUS_FAIL)
        self.assertEqual(report["exitCode"], budget.EXIT_FAIL)
        self.assertFalse(report["spreadPassed"])
        self.assertEqual(Decimal(report["p95Spread"]), Decimal("0.05"))

    def test_unconfirmed_when_frame_limit_active(self):
        payload = make_frames_payload(
            [{"frameTimesMs": [Decimal("16.6")] * 30}],
            frameLimitActive=True,
        )
        report = budget.evaluate_frames(payload)
        self.assertEqual(report["status"], budget.STATUS_UNCONFIRMED)
        self.assertEqual(report["exitCode"], budget.EXIT_UNCONFIRMED)
        self.assertTrue(any("frameLimitActive=true" in r for r in report["unconfirmedReasons"]))

    def test_unconfirmed_when_not_800p(self):
        payload = make_frames_payload(
            [{"frameTimesMs": [Decimal("16.6")] * 30}],
            resolution="1920x1080",
        )
        report = budget.evaluate_frames(payload)
        self.assertEqual(report["status"], budget.STATUS_UNCONFIRMED)
        self.assertEqual(report["exitCode"], budget.EXIT_UNCONFIRMED)
        self.assertTrue(any("1920x1080" in r for r in report["unconfirmedReasons"]))

    def test_unconfirmed_when_runtimes_mixed_across_repeats(self):
        payload = make_frames_payload([
            {"repeatIndex": 1, "runtime": "native-linux", "frameTimesMs": [Decimal("16.6")] * 30},
            {"repeatIndex": 2, "runtime": "proton", "frameTimesMs": [Decimal("16.6")] * 30},
        ])
        report = budget.evaluate_frames(payload)
        self.assertEqual(report["status"], budget.STATUS_UNCONFIRMED)
        self.assertEqual(report["exitCode"], budget.EXIT_UNCONFIRMED)
        self.assertTrue(any("mixed runtimes" in r for r in report["unconfirmedReasons"]))


class FontBudgetTests(unittest.TestCase):
    CASES_553 = [
        # (id, screen, locale, base_px, ui_scale, element_scale, expected_s, expected_pass, expected_warn)
        ("A", "menu", "ru", "8", "1", "1", Decimal("8"), False, True),
        ("B", "menu", "en", "9", "1", "1", Decimal("9"), True, True),
        ("C", "menu", "ru", "10", "1", "1", Decimal("10"), True, True),
        ("D", "HUD", "en", "10", "0.8", "1", Decimal("8.0"), False, True),
        ("E", "subtitles", "ru", "8", "1", "1.125", Decimal("9.000"), True, True),
        ("F", "HUD", "ru", "10", "1", "0.9", Decimal("9.0"), True, True),
        ("G", "subtitles", "en", "10", "1", "0.899", Decimal("8.990"), False, True),
        ("H", "subtitles", "en", "10", "1", "1.2", Decimal("12.0"), True, False),
    ]

    def test_cases_553_a_through_h(self):
        for case_id, screen, locale, base_px, ui_scale, elem_scale, exp_s, exp_pass, exp_warn in self.CASES_553:
            with self.subTest(case=case_id):
                payload = make_fonts_payload([{
                    "id": case_id,
                    "screen": screen,
                    "locale": locale,
                    "base_px": Decimal(base_px),
                    "ui_scale": Decimal(ui_scale),
                    "element_scale": Decimal(elem_scale),
                    "output_scale": Decimal("1"),
                }])
                report = budget.evaluate_fonts(payload)
                elem = report["elements"][0]
                self.assertEqual(Decimal(elem["sizePx"]), exp_s)
                self.assertEqual(elem["passed"], exp_pass)
                self.assertEqual(elem["belowValveRecommendation"], exp_warn)
                self.assertEqual(report["status"], budget.STATUS_PASS if exp_pass else budget.STATUS_FAIL)
                self.assertEqual(report["exitCode"], budget.EXIT_PASS if exp_pass else budget.EXIT_FAIL)
                if exp_warn:
                    self.assertIn("ниже рекомендации Valve", elem["warning"])
                else:
                    self.assertIsNone(elem["warning"])

    def test_passing_set_with_valve_warnings_returns_pass(self):
        elements = [
            {
                "id": case_id,
                "screen": screen,
                "locale": locale,
                "base_px": Decimal(base_px),
                "ui_scale": Decimal(ui_scale),
                "element_scale": Decimal(elem_scale),
                "output_scale": Decimal("1"),
            }
            for case_id, screen, locale, base_px, ui_scale, elem_scale, _, exp_pass, _ in self.CASES_553
            if exp_pass
        ]
        report = budget.evaluate_fonts(make_fonts_payload(elements))
        self.assertEqual(report["status"], budget.STATUS_PASS)
        self.assertEqual(report["exitCode"], budget.EXIT_PASS)
        self.assertEqual(len(report["warnings"]), 4)

    def test_fonts_unconfirmed_when_not_800p(self):
        payload = make_fonts_payload(
            [{
                "id": "B",
                "screen": "menu",
                "locale": "en",
                "base_px": Decimal("9"),
                "ui_scale": Decimal("1"),
                "element_scale": Decimal("1"),
                "output_scale": Decimal("1"),
            }],
            resolution="1920x1080",
        )
        report = budget.evaluate_fonts(payload)
        self.assertEqual(report["status"], budget.STATUS_UNCONFIRMED)
        self.assertEqual(report["exitCode"], budget.EXIT_UNCONFIRMED)


class InvalidInputAndCliTests(unittest.TestCase):
    def test_rejects_invalid_inputs(self):
        bad_frames = [
            {},
            make_frames_payload([{"frameTimesMs": [Decimal("16")]}], codeSha=""),
            make_frames_payload([{"frameTimesMs": [Decimal("16")]}], deckModel="Switch"),
            make_frames_payload([{"frameTimesMs": [Decimal("16")]}], runtime="wine"),
            make_frames_payload([{"frameTimesMs": []}]),
            make_frames_payload([{"frameTimesMs": [Decimal("0")]}]),
            make_frames_payload([{"frameTimesMs": [True]}]),
        ]
        for payload in bad_frames:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    budget.evaluate_frames(payload)

        bad_fonts = [
            {},
            make_fonts_payload([]),
            make_fonts_payload([{"id": "X", "locale": "fr", "base_px": 10, "ui_scale": 1, "element_scale": 1}]),
            make_fonts_payload([{"id": "X", "locale": "en", "base_px": -1, "ui_scale": 1, "element_scale": 1}]),
            make_fonts_payload([{"id": "X", "locale": "en", "base_px": 10, "ui_scale": True, "element_scale": 1}]),
        ]
        for payload in bad_fonts:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    budget.evaluate_fonts(payload)

    def test_cli_end_to_end_exit_codes_and_exact_json_parsing(self):
        script = Path(__file__).resolve().parent / "m6_deck_budget.py"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            fonts_fail = tmp / "fonts_fail.json"
            fonts_fail.write_text(json.dumps({
                "resolution": "1280x800",
                "elements": [{
                    "id": "G",
                    "screen": "subtitles",
                    "locale": "en",
                    "base_px": 10,
                    "ui_scale": 1,
                    "element_scale": 0.899,
                    "output_scale": 1,
                }],
            }), encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, "-B", str(script), "fonts", str(fonts_fail)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, budget.EXIT_FAIL)
            self.assertIn("STATUS: FAIL", proc.stdout)
            self.assertIn("8.990 px", proc.stdout)

            bad_json = tmp / "bad.json"
            bad_json.write_text("{not valid json", encoding="utf-8")
            proc_err = subprocess.run(
                [sys.executable, "-B", str(script), "frames", str(bad_json)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc_err.returncode, budget.EXIT_ERROR)
            self.assertIn("ERROR:", proc_err.stderr)


if __name__ == "__main__":
    unittest.main()
