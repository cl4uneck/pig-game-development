import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[2] / "tools/assets/build_models.py"
spec = importlib.util.spec_from_file_location("build_models", SCRIPT)
build_models = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_models)


class ModelRebuildTests(unittest.TestCase):
    def run_build(self, *, gen_exit=0, lint_exit=0, report=True, first_report=True,
                  hash2="a" * 64, second_bytes=b"different"):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jobs = root / "jobs.json"
            jobs.write_text(json.dumps({"palette": "palette.json", "budgets": "budgets.json",
                "green": [{"id": "model", "class": "test", "gen": "generator.py", "args": []}],
                "red": [], "lineups": []}), encoding="utf-8")
            out = root / "out"
            (out / "reports").mkdir(parents=True)
            # Stale reports must never turn a missing report into a pass.
            for name in ("model.lint.json", "model.rebuild.lint.json"):
                (out / "reports" / name).write_text(json.dumps({"geo_hash": "a" * 64}), encoding="utf-8")

            def fake_run(cmd, log_path, env=None):
                name = Path(log_path).name
                if name.endswith(".gen.log"):
                    Path(cmd[cmd.index("--out") + 1]).write_bytes(second_bytes if ".rebuild." in name else b"first")
                    return (gen_exit if ".rebuild." in name else 0), "", 0
                if name.endswith(".validator.log"):
                    return 0, json.dumps({"errors": 0, "warnings": 0}), 0
                if name.endswith(".lint.log"):
                    rebuild = ".rebuild." in name
                    if report if rebuild else first_report:
                        Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps({
                            "geo_hash": hash2 if rebuild else "a" * 64, "palette": {}}), encoding="utf-8")
                    return (lint_exit if rebuild else 0), json.dumps({"failed": []}), 0
                Path(cmd[cmd.index("--out") + 1]).write_bytes(b"sheet")
                return 0, "", 0

            argv = [str(SCRIPT), "--jobs", str(jobs), "--out", str(out), "--validator", str(root),
                    "--skip-red", "--skip-lineups", "--no-contact-sheet"]
            with mock.patch.object(build_models, "run", side_effect=fake_run), mock.patch("sys.argv", argv), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as result:
                    build_models.main()
            rep = json.loads((out / "reports/model.report.json").read_text(encoding="utf-8"))
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            return result.exception.code, rep, summary

    def test_equal_geometry_allows_different_glb_bytes(self):
        code, rep, summary = self.run_build()
        self.assertEqual(code, 0)
        self.assertTrue(summary["all_ok"])
        self.assertTrue(rep["determinism"]["geo_hash_equal"])
        self.assertFalse(rep["determinism"]["bytes_equal"])

    def test_second_generator_failure_with_glb_fails(self):
        code, rep, _ = self.run_build(gen_exit=3)
        self.assertEqual(code, 1)
        self.assertEqual(rep["determinism"]["gen_exit"], 3)
        self.assertIsNone(rep["determinism"]["lint_exit"])

    def test_second_lint_failure_fails(self):
        code, rep, _ = self.run_build(lint_exit=1)
        self.assertEqual(code, 1)
        self.assertEqual(rep["determinism"]["lint_exit"], 1)

    def test_missing_fresh_report_fails_on_either_lint(self):
        for kwargs in ({"report": False}, {"first_report": False}):
            with self.subTest(**kwargs):
                code, rep, _ = self.run_build(**kwargs)
                self.assertEqual(code, 1)
                self.assertFalse(rep["pass"])
                if "report" in kwargs:
                    self.assertFalse(rep["determinism"]["lint_report_fresh"])
                    self.assertEqual(rep["determinism"]["lint_exit"], 97)
                else:
                    self.assertEqual(rep["lint"]["exit"], 97)

    def test_difference_after_prefix_fails(self):
        code, rep, _ = self.run_build(hash2="a" * 16 + "b" * 48)
        self.assertEqual(code, 1)
        self.assertFalse(rep["determinism"]["geo_hash_equal"])


if __name__ == "__main__":
    unittest.main()
