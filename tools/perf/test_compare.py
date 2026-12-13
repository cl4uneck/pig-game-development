import copy
import contextlib
import io
import json
import os
import tempfile
import unittest
from fractions import Fraction

import compare

TAIL = [10] * 18


def run(p95, sha="a" * 12):
    return {"build_sha": sha, "frames_ms": TAIL + [p95, 100]}


def doc(p95s, **kw):
    d = {"schema_version": 1, "scenario": "farm-60", "seed": 7, "device": "ref-pc",
         "resolution": {"width": 1920, "height": 1080},
         "percentile": {"method": "nearest_rank", "q_percent": 95},
         "window": {"start_s": 0, "end_s": None},
         "runs": [run(p) for p in p95s]}
    d.update(kw)
    return d


def F(s):
    return Fraction(s)


FIXTURES = [
    ("budget_boundary_pass", ["16.5", "16.6", "16.7"], "2/165", [True] * 3, True, True),
    ("one_run_over_budget", ["16.6", "16.7", "16.8"], "1/83", [True, True, False], True, False),
    ("spread_exactly_five_percent", ["15", "15.375", "15.75"], "1/20", [True] * 3, False, False),
]


def via_json(d):
    return json.loads(json.dumps(d, default=float), parse_float=Fraction)


def write_json(d, text=None):
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    f.write(text if text is not None else json.dumps(d, default=str).replace('"__', ""))
    f.close()
    return f.name


def raw(p95s_text):
    """JSON-текст с десятичными литералами как в фикстуре (без float)."""
    runs = ",".join('{"build_sha":"abcdef1","frames_ms":[%s]}' % ",".join(["10"] * 18 + [p, "100"])
                    for p in p95s_text)
    return ('{"schema_version":1,"scenario":"s","seed":1,"device":"d","resolution":{"width":1,"height":1},'
            '"percentile":{"method":"nearest_rank","q_percent":95},"window":{"start_s":0,"end_s":null},'
            '"runs":[%s]}' % runs)


def cli(path, *extra):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = compare.main([path, *extra])
    return code, out.getvalue(), err.getvalue()


class Fixtures(unittest.TestCase):
    def test_fixture_cases(self):
        for name, p95s, spread, budget_ok, rep_ok, passed in FIXTURES:
            with self.subTest(name):
                data = json.loads(raw(p95s), parse_float=Fraction)
                r = compare.analyze(data)
                self.assertEqual(r["p95"], [F(p) for p in p95s])
                self.assertEqual(r["spread"], F(spread))
                self.assertEqual(r["budget_ok"], budget_ok)
                self.assertEqual(r["repeatability_ok"], rep_ok)
                self.assertEqual(r["passed"], passed)

    def test_exit_codes_via_cli(self):
        for name, p95s, *_rest, passed in FIXTURES:
            path = write_json(None, raw(p95s))
            self.addCleanup(os.unlink, path)
            code, out, _ = cli(path)
            self.assertEqual(code, 0 if passed else 1, name)
            self.assertIn("PASS" if passed else "FAIL", out)

    def test_red_injected_delay(self):
        good = json.loads(raw(["15", "15.1", "15.2"]), parse_float=Fraction)
        self.assertTrue(compare.analyze(good)["passed"])
        bad = copy.deepcopy(good)
        bad["runs"][1]["frames_ms"] = [d + 10 for d in bad["runs"][1]["frames_ms"]]
        r = compare.analyze(bad)
        self.assertFalse(r["passed"])
        path = write_json(None, json.dumps(bad, default=lambda x: float(x)))
        self.addCleanup(os.unlink, path)
        self.assertEqual(cli(path)[0], 1)


class DataErrors(unittest.TestCase):
    def good(self):
        return json.loads(raw(["15", "15.1", "15.2"]), parse_float=Fraction)

    def assertData(self, d):
        with self.assertRaises(compare.DataError):
            compare.analyze(d)

    def test_missing_metadata(self):
        for key in ("scenario", "seed", "device", "resolution"):
            d = self.good()
            del d[key]
            self.assertData(d)
        d = self.good()
        del d["runs"][0]["build_sha"]
        self.assertData(d)

    def test_empty_and_bad_rows(self):
        for bad in ([], [0], [-1], [10, "x"], [True]):
            d = self.good()
            d["runs"][0]["frames_ms"] = bad
            self.assertData(d)

    def test_wrong_run_count(self):
        d = self.good()
        d["runs"].pop()
        self.assertData(d)

    def test_different_builds(self):
        d = self.good()
        d["runs"][2]["build_sha"] = "fedcba9"
        self.assertData(d)

    def test_cli_exit_2(self):
        d = json.loads(raw(["15", "15.1", "15.2"]))
        del d["seed"]
        path = write_json(None, json.dumps(d))
        self.addCleanup(os.unlink, path)
        self.assertEqual(cli(path)[0], 2)
        self.assertEqual(cli(path + ".missing")[0], 2)
        bad = write_json(None, "{nope")
        self.addCleanup(os.unlink, bad)
        self.assertEqual(cli(bad)[0], 2)
        nan = write_json(None, raw(["15", "15", "15"]).replace('"seed":1', '"seed":NaN'))
        self.addCleanup(os.unlink, nan)
        self.assertEqual(cli(nan)[0], 2)


class Window(unittest.TestCase):
    def test_warmup_excluded(self):
        # прогрев: 1 с по 500 мс (2 кадра по 500) с огромными кадрами, затем нормальные
        frames = [500, 500] + TAIL + [15, 100]
        d = json.loads(raw(["15", "15", "15"]), parse_float=Fraction)
        for r in d["runs"]:
            r["frames_ms"] = list(frames)
        d["window"] = {"start_s": 1, "end_s": None}
        self.assertEqual(compare.analyze(d)["p95"], [15, 15, 15])
        d["window"] = {"start_s": 0, "end_s": None}
        self.assertEqual(compare.analyze(d)["p95"], [500, 500, 500])

    def test_frame_crossing_boundary_excluded(self):
        # кадр 1500..2500 мс пересекает start_s=2 -> исключён; end_s тоже по концу кадра
        self.assertEqual(compare.window_frames([1500, 1000, 1000, 1000], 2, 4), [1000])
        self.assertEqual(compare.window_frames([1000, 1000, 1000], 1, 2), [1000])

    def test_window_errors(self):
        d = json.loads(raw(["15", "15", "15"]), parse_float=Fraction)
        d["window"] = {"start_s": 1000, "end_s": None}
        with self.assertRaises(compare.DataError):
            compare.analyze(d)
        d["window"] = {"start_s": 5, "end_s": 5}
        with self.assertRaises(compare.DataError):
            compare.analyze(d)

    def test_summary_mismatch_caught(self):
        d = json.loads(raw(["15", "15", "15"]), parse_float=Fraction)
        d["runs"][0]["summary"] = {"p95_ms": F("15")}
        self.assertTrue(compare.analyze(d)["passed"])
        d["runs"][0]["summary"] = {"p95_ms": F("14.9")}
        with self.assertRaises(compare.DataError):
            compare.analyze(d)

    def test_percentile_rank(self):
        self.assertEqual(compare.p95_nearest_rank(list(range(1, 21))), 19)
        self.assertEqual(compare.p95_nearest_rank(list(range(1, 101))), 95)
        self.assertEqual(compare.p95_nearest_rank([5]), 5)


class Baseline(unittest.TestCase):
    def test_comparable_and_mismatch(self):
        a = tempfile.mkdtemp()
        p1 = os.path.join(a, "a.json")
        p2 = os.path.join(a, "b.json")
        p3 = os.path.join(a, "c.json")
        open(p1, "w").write(raw(["15", "15.1", "15.2"]))
        open(p2, "w").write(raw(["15", "15", "15"]).replace("abcdef1", "1234567"))
        open(p3, "w").write(raw(["15", "15", "15"]).replace('"seed":1', '"seed":2'))
        code, out, _ = cli(p1, "--baseline", p2)
        self.assertEqual(code, 0)
        self.assertIn("delta", out)
        self.assertEqual(cli(p1, "--baseline", p3)[0], 2)


if __name__ == "__main__":
    unittest.main()


class ReviewFixes(unittest.TestCase):
    def good(self):
        return json.loads(raw(["15", "15.1", "15.2"]), parse_float=Fraction)

    def test_integer_spread_boundary(self):
        d = self.good()
        for r, p in zip(d["runs"], (10, 11, 13)):
            r["frames_ms"] = [1] * 18 + [p, 100]
        a = compare.analyze(d, Fraction(20), Fraction("0.3"))
        self.assertEqual(a["spread"], Fraction(3, 10))
        self.assertFalse(a["repeatability_ok"])
        path = write_json(None, json.dumps(d))
        self.addCleanup(os.unlink, path)
        self.assertEqual(cli(path, "--budget-ms", "20", "--max-spread", "0.3")[0], 1)

    def test_bad_sha_rejected(self):
        d = self.good()
        for r in d["runs"]:
            r["build_sha"] = "unknown"
        with self.assertRaises(compare.DataError):
            compare.analyze(d)
        path = write_json(None, raw(["15", "15", "15"]).replace("abcdef1", "unknown"))
        self.addCleanup(os.unlink, path)
        self.assertEqual(cli(path)[0], 2)

    def test_summary_null_rejected(self):
        d = self.good()
        d["runs"][0]["summary"] = None
        with self.assertRaises(compare.DataError):
            compare.analyze(d)

    def test_truncated_capture_rejected(self):
        d = self.good()
        for r in d["runs"]:
            r["frames_ms"] = [10]
        d["window"] = {"start_s": 0, "end_s": 900}
        with self.assertRaises(compare.DataError):
            compare.analyze(d)
        d["window"] = {"start_s": 0, "end_s": Fraction(1, 100)}
        self.assertTrue(compare.analyze(d)["passed"])

    def test_baseline_window_mismatch(self):
        a = tempfile.mkdtemp()
        p1, p2 = os.path.join(a, "a.json"), os.path.join(a, "b.json")
        d1, d2 = json.loads(raw(["15", "15", "15"])), json.loads(raw(["15", "15", "15"]))
        d1["window"] = {"start_s": 0, "end_s": 0.01}
        d2["window"] = {"start_s": 0.01, "end_s": 0.02}
        for d in (d1, d2):
            for r in d["runs"]:
                r["frames_ms"] = [10] * 3
        json.dump(d1, open(p1, "w"))
        json.dump(d2, open(p2, "w"))
        self.assertEqual(cli(p1, "--baseline", p1)[0], 0)
        self.assertEqual(cli(p1, "--baseline", p2)[0], 2)
