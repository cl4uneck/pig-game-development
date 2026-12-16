#!/usr/bin/env python3
"""Unit tests for tools/legal/ai_disclosure_draft.py."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_disclosure_draft as mod  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SCRIPT = Path(mod.__file__)
VERDICTS = {"project-owned": "allowed", "Apache-2.0": "allowed", "Stability-AI-Community": "conditional",
            "FLUX-dev-NC": "denied"}


def rec(path, tool="Blender bpy", lic="project-owned", ai=True, **kw):
    r = {"path": path, "tool": tool, "license": lic, "ai_generated": ai}
    r.update(kw)
    return r


def rows(*recs):
    return list(enumerate(recs, 1))


class BuildTests(unittest.TestCase):
    def test_only_ai_records_grouped_by_category(self):
        d, errs = mod.build_draft(rows(
            rec("assets/a.glb"), rec("assets/b.png", tool="FLUX.1 [schnell]", lic="Apache-2.0"),
            rec("assets/c.wav", ai=False), rec("assets/d.wav")), VERDICTS)
        self.assertEqual(errs, [])
        self.assertEqual(d["total_ai_assets"], 3)
        self.assertEqual([c["category"] for c in d["categories"]], ["model_3d", "image_texture", "audio"])
        self.assertEqual(d["required_credits"], [])

    def test_no_invented_entries_when_no_ai(self):
        d, errs = mod.build_draft(rows(rec("assets/a.png", ai=False)), VERDICTS)
        self.assertEqual((d["total_ai_assets"], d["categories"], d["tools"], errs), (0, [], [], []))

    def test_stability_credit(self):
        d, _ = mod.build_draft(rows(rec("assets/a.glb", tool="Stable Fast 3D", lic="Stability-AI-Community")), VERDICTS)
        self.assertEqual(d["required_credits"], ["Powered by Stability AI"])

    def test_deterministic(self):
        r = rows(rec("assets/z.png"), rec("assets/a.png"))
        self.assertEqual(mod.build_draft(r, VERDICTS), mod.build_draft(list(r), VERDICTS))
        self.assertEqual(mod.build_draft(r, VERDICTS)[0]["categories"][0]["assets"][0]["path"], "assets/a.png")

    def test_missing_license_and_tool(self):
        _, errs = mod.build_draft(rows(rec("assets/a.png", lic=""), rec("assets/b.png", tool=None)), VERDICTS)
        self.assertEqual({e["error"] for e in errs}, {"missing_license", "missing_tool"})

    def test_denied_unknown_and_forbidden(self):
        _, errs = mod.build_draft(rows(
            rec("assets/a.png", lic="FLUX-dev-NC"), rec("assets/b.png", lic="nope"),
            rec("assets/c.png", tool="FLUX.1 [dev]", lic="Apache-2.0")), VERDICTS)
        self.assertEqual({e["error"] for e in errs}, {"denied_license", "unknown_license", "forbidden_tool"})

    def test_schnell_not_forbidden(self):
        _, errs = mod.build_draft(rows(rec("assets/a.png", tool="FLUX.1 [schnell]", lic="Apache-2.0")), VERDICTS)
        self.assertEqual(errs, [])

    def test_markdown_render(self):
        d, _ = mod.build_draft(rows(rec("assets/a.glb")), VERDICTS)
        md = mod.render_markdown(d)
        self.assertIn("Pre-Generated", md)
        self.assertIn("`assets/a.glb`", md)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.allow = self.dir / "allow.json"
        self.allow.write_text(json.dumps({"licenses": [{"id": k, "verdict": v} for k, v in VERDICTS.items()]}))

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, recs, *extra):
        prov = self.dir / "prov.jsonl"
        prov.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = mod.main(["--provenance", str(prov), "--allowlist", str(self.allow), *extra])
        return code, out.getvalue(), err.getvalue()

    def test_red_then_green(self):
        bad = rec("assets/a.png", tool="FLUX.1 [dev]")
        code, out, err = self.run_main([bad])
        self.assertEqual(code, 1)
        self.assertIn("forbidden_tool", err)
        self.assertEqual(out, "")
        code, out, _ = self.run_main([rec("assets/a.png", tool="FLUX.1 [schnell]", lic="Apache-2.0")], "--format", "json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["total_ai_assets"], 1)

    def test_missing_license_exit_nonzero(self):
        code, _, _ = self.run_main([rec("assets/a.png", lic=None)])
        self.assertEqual(code, 1)

    def test_bad_input_exit_2(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = mod.main(["--provenance", str(self.dir / "missing.jsonl")])
        self.assertEqual(code, 2)

    def test_output_file(self):
        target = self.dir / "draft.md"
        code, _, _ = self.run_main([rec("assets/a.png")], "--output", str(target))
        self.assertEqual(code, 0)
        self.assertIn("Pre-Generated", target.read_text())

    def test_help_and_bytecode_flag(self):
        p = subprocess.run([sys.executable, "-B", str(SCRIPT), "--help"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0)
        self.assertIn("--provenance", p.stdout)
        self.assertIn("sys.dont_write_bytecode = True", SCRIPT.read_text())

    def test_real_registry_builds(self):
        p = subprocess.run([sys.executable, "-B", str(SCRIPT), "--format", "json"], capture_output=True, text=True, cwd=REPO)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertGreater(json.loads(p.stdout)["total_ai_assets"], 0)


if __name__ == "__main__":
    unittest.main()
