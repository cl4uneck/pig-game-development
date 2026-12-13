#!/usr/bin/env python3
"""Unit tests for tools/legal/release_asset_audit.py covering S1, R1-R6, M5 rules, and exit codes."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_asset_audit as audit_mod  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
ALLOWLIST_PATH = REPO / "assets" / "licenses" / "allowlist.json"


def _hex(ch: str) -> str:
    return ch * 64


def _base_record(
    path: str,
    sha: str,
    *,
    license_id: str = "project-owned",
    attribution: str | None = None,
    ai_generated: bool = False,
    terms_snapshot_sha256: str | None = None,
) -> dict:
    return {
        "path": path,
        "sha256": sha,
        "tool": "test-tool",
        "tool_version": "1.0",
        "model_hash": None,
        "prompt": None,
        "seed": None,
        "script": "tools/gen.py" if license_id == "project-owned" else None,
        "source_url": None if license_id == "project-owned" else "https://example.invalid/asset",
        "license": license_id,
        "attribution": attribution,
        "ai_generated": ai_generated,
        "terms_snapshot_sha256": terms_snapshot_sha256,
        "created_utc": "2026-12-13T10:00:00Z",
        "author_agent": "codex",
    }


class ReleaseAssetAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_json(self, name: str, payload: object) -> Path:
        path = self.tmp / name
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def _write_jsonl(self, name: str, records: list[dict]) -> Path:
        path = self.tmp / name
        lines = [json.dumps(r) for r in records]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def _write_text(self, name: str, text: str) -> Path:
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return path

    def _run_main(self, argv: list[str]) -> tuple[int, dict]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = audit_mod.main(argv)
        return code, json.loads(buf.getvalue())

    def _green_bundle(self) -> tuple[Path, Path, Path, Path]:
        manifest = self._write_json(
            "manifest.json",
            {
                "build": "m5-test",
                "shipped": [
                    {"path": "assets/models/pig.glb", "sha256": _hex("a")},
                    {"path": "assets/audio/oink.wav", "sha256": _hex("b")},
                    {"path": "assets/textures/snout.png", "sha256": _hex("c")},
                ],
            },
        )
        provenance = self._write_jsonl(
            "provenance.jsonl",
            [
                _base_record(
                    "assets/models/pig.glb",
                    _hex("a"),
                    license_id="project-owned",
                    ai_generated=True,
                ),
                _base_record(
                    "assets/audio/oink.wav",
                    _hex("b"),
                    license_id="CC-BY-4.0",
                    attribution="Freesound Author (https://freesound.org/s/1) CC BY 4.0",
                    ai_generated=False,
                    terms_snapshot_sha256=_hex("1"),
                ),
                _base_record(
                    "assets/textures/snout.png",
                    _hex("c"),
                    license_id="Stability-AI-Community",
                    attribution="Stability AI",
                    ai_generated=True,
                    terms_snapshot_sha256=_hex("2"),
                ),
                _base_record(
                    "assets/source/unused_draft.blend",
                    _hex("d"),
                    license_id="project-owned",
                    ai_generated=False,
                ),
            ],
        )
        notices = self._write_text(
            "THIRD_PARTY_NOTICES.md",
            f"# Third-party notices\n\n{audit_mod.STABILITY_NOTICE}\n\nPowered by Stability AI\n",
        )
        trace = self._write_json(
            "disclosure_trace.json",
            {
                "entries": [
                    {"path": "assets/models/pig.glb", "phrase": "Procedural pig mesh from agent-written script."},
                    {"record": "R-03", "phrase": "Snout texture generated with Stability AI model."},
                ]
            },
        )
        return manifest, provenance, notices, trace

    def test_s1_green_full_package(self) -> None:
        manifest, provenance, notices, trace = self._green_bundle()
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(notices),
            "--disclosure-trace", str(trace),
        ])
        self.assertEqual(code, 0)
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["shipped_total"], 3)
        self.assertEqual(report["summary"]["covered_total"], 3)
        self.assertEqual(report["summary"]["coverage_percent"], 100.0)
        self.assertEqual(report["summary"]["ai_shipped_total"], 2)
        self.assertEqual(report["summary"]["ai_traced_total"], 2)
        self.assertEqual(report["summary"]["error_count"], 0)
        self.assertEqual(report["extra_registry_records"], ["assets/source/unused_draft.blend"])

    def test_s1_green_markdown_trace_table(self) -> None:
        manifest, provenance, notices, _ = self._green_bundle()
        md_trace = self._write_text(
            "disclosure.md",
            "\n".join([
                "| № | Фраза | Запись | Поля |",
                "|---|---|---|---|",
                "| 1 | Модели из скрипта | R-01 | `script`, `ai_generated=true` |",
                "| 2 | Текстура Stability AI | R-03 | `license`, `ai_generated=true` |",
            ]),
        )
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(notices),
            "--disclosure-trace", str(md_trace),
        ])
        self.assertEqual(code, 0)
        self.assertTrue(report["ok"])

    def test_r1_uncovered_shipped_file(self) -> None:
        manifest, _, notices, _ = self._green_bundle()
        provenance = self._write_jsonl(
            "provenance.jsonl",
            [
                _base_record("assets/models/pig.glb", _hex("a"), ai_generated=True),
                _base_record(
                    "assets/textures/snout.png",
                    _hex("c"),
                    license_id="Stability-AI-Community",
                    attribution="Stability AI",
                    ai_generated=True,
                    terms_snapshot_sha256=_hex("2"),
                ),
            ],
        )
        trace = self._write_json(
            "trace_r1.json",
            [
                {"path": "assets/models/pig.glb", "phrase": "Procedural pig mesh."},
                {"path": "assets/textures/snout.png", "phrase": "Snout texture."},
            ],
        )
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(notices),
            "--disclosure-trace", str(trace),
        ])
        self.assertEqual(code, 1)
        self.assertEqual(report["summary"]["errors_by_class"], {"uncovered_file": 1})
        self.assertEqual(report["errors"]["uncovered_file"][0]["path"], "assets/audio/oink.wav")

    def test_r2_disallowed_license(self) -> None:
        manifest, _, notices, trace = self._green_bundle()
        provenance = self._write_jsonl(
            "provenance.jsonl",
            [
                _base_record("assets/models/pig.glb", _hex("a"), ai_generated=True),
                _base_record(
                    "assets/audio/oink.wav",
                    _hex("b"),
                    license_id="CC-BY-NC-4.0",
                    attribution="Author",
                    terms_snapshot_sha256=_hex("1"),
                ),
                _base_record(
                    "assets/textures/snout.png",
                    _hex("c"),
                    license_id="Stability-AI-Community",
                    attribution="Stability AI",
                    ai_generated=True,
                    terms_snapshot_sha256=_hex("2"),
                ),
            ],
        )
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(notices),
            "--disclosure-trace", str(trace),
        ])
        self.assertEqual(code, 1)
        self.assertEqual(report["summary"]["errors_by_class"], {"disallowed_license": 1})
        self.assertEqual(report["errors"]["disallowed_license"][0]["license"], "CC-BY-NC-4.0")

    def test_r3_sha256_mismatch(self) -> None:
        manifest, _, notices, trace = self._green_bundle()
        provenance = self._write_jsonl(
            "provenance.jsonl",
            [
                _base_record("assets/models/pig.glb", _hex("f"), ai_generated=True),
                _base_record(
                    "assets/audio/oink.wav",
                    _hex("b"),
                    license_id="CC-BY-4.0",
                    attribution="Author",
                    terms_snapshot_sha256=_hex("1"),
                ),
                _base_record(
                    "assets/textures/snout.png",
                    _hex("c"),
                    license_id="Stability-AI-Community",
                    attribution="Stability AI",
                    ai_generated=True,
                    terms_snapshot_sha256=_hex("2"),
                ),
            ],
        )
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(notices),
            "--disclosure-trace", str(trace),
        ])
        self.assertEqual(code, 1)
        self.assertEqual(report["summary"]["errors_by_class"], {"sha256_mismatch": 1})
        self.assertEqual(report["summary"]["covered_total"], 2)

    def test_r4_duplicate_record(self) -> None:
        manifest, _, notices, _ = self._green_bundle()
        provenance = self._write_jsonl(
            "provenance.jsonl",
            [
                _base_record("assets/models/pig.glb", _hex("a"), ai_generated=True),
                _base_record("assets/models/pig.glb", _hex("a"), ai_generated=True),
                _base_record(
                    "assets/audio/oink.wav",
                    _hex("b"),
                    license_id="CC-BY-4.0",
                    attribution="Author",
                    terms_snapshot_sha256=_hex("1"),
                ),
                _base_record(
                    "assets/textures/snout.png",
                    _hex("c"),
                    license_id="Stability-AI-Community",
                    attribution="Stability AI",
                    ai_generated=True,
                    terms_snapshot_sha256=_hex("2"),
                ),
            ],
        )
        trace = self._write_json(
            "trace.json",
            [{"path": "assets/textures/snout.png", "phrase": "Snout texture generated with Stability AI."}],
        )
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(notices),
            "--disclosure-trace", str(trace),
        ])
        self.assertEqual(code, 1)
        self.assertIn("duplicate_record", report["summary"]["errors_by_class"])
        self.assertEqual(report["errors"]["duplicate_record"][0]["count"], 2)

    def test_r5_incomplete_ai_disclosure(self) -> None:
        manifest, provenance, notices, _ = self._green_bundle()
        incomplete_trace = self._write_json(
            "trace.json",
            [
                {"path": "assets/models/pig.glb", "phrase": "Procedural pig mesh."},
                {"path": "assets/audio/oink.wav", "phrase": "Not an AI asset."},
            ],
        )
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(notices),
            "--disclosure-trace", str(incomplete_trace),
        ])
        self.assertEqual(code, 1)
        self.assertEqual(report["summary"]["errors_by_class"], {"incomplete_ai_disclosure": 2})

    def test_m5_empty_cc_by_attribution(self) -> None:
        manifest, _, notices, trace = self._green_bundle()
        provenance = self._write_jsonl(
            "provenance.jsonl",
            [
                _base_record("assets/models/pig.glb", _hex("a"), ai_generated=True),
                _base_record(
                    "assets/audio/oink.wav",
                    _hex("b"),
                    license_id="CC-BY-4.0",
                    attribution="   ",
                    terms_snapshot_sha256=_hex("1"),
                ),
                _base_record(
                    "assets/textures/snout.png",
                    _hex("c"),
                    license_id="Stability-AI-Community",
                    attribution="Stability AI",
                    ai_generated=True,
                    terms_snapshot_sha256=_hex("2"),
                ),
            ],
        )
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(notices),
            "--disclosure-trace", str(trace),
        ])
        self.assertEqual(code, 1)
        self.assertEqual(report["summary"]["errors_by_class"], {"missing_attribution": 1})

    def test_allowlist_required_attribution(self) -> None:
        for license_id in ("OFL-1.1", "Stability-AI-Community"):
            for attribution in (None, "", "   "):
                with self.subTest(license=license_id, attribution=attribution):
                    manifest, provenance, notices, trace = self._green_bundle()
                    records = [json.loads(line) for line in provenance.read_text(encoding="utf-8").splitlines()]
                    records[2]["license"] = license_id
                    records[2]["attribution"] = attribution
                    self._write_jsonl("provenance.jsonl", records)
                    code, report = self._run_main([
                        "--manifest", str(manifest), "--provenance", str(provenance),
                        "--allowlist", str(ALLOWLIST_PATH), "--notices", str(notices),
                        "--disclosure-trace", str(trace),
                    ])
                    self.assertEqual(code, 1)
                    self.assertEqual(report["summary"]["errors_by_class"], {"missing_attribution": 1})

    def test_r6_missing_and_invalid_terms_snapshot_sha256(self) -> None:
        manifest, _, notices, trace = self._green_bundle()
        provenance = self._write_jsonl(
            "provenance.jsonl",
            [
                _base_record("assets/models/pig.glb", _hex("a"), ai_generated=True),
                _base_record(
                    "assets/audio/oink.wav",
                    _hex("b"),
                    license_id="CC-BY-4.0",
                    attribution="Author",
                    terms_snapshot_sha256=None,
                ),
                _base_record(
                    "assets/textures/snout.png",
                    _hex("c"),
                    license_id="Stability-AI-Community",
                    attribution="Stability AI",
                    ai_generated=True,
                    terms_snapshot_sha256="not-a-valid-sha256",
                ),
            ],
        )
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(notices),
            "--disclosure-trace", str(trace),
        ])
        self.assertEqual(code, 1)
        self.assertEqual(report["summary"]["errors_by_class"], {"invalid_terms_snapshot_sha256": 2})

    def test_m5_missing_stability_notice(self) -> None:
        manifest, provenance, _, trace = self._green_bundle()
        bad_notices = self._write_text("THIRD_PARTY_NOTICES.md", "# Third-party notices\n\nMissing Stability text.\n")
        code, report = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--allowlist", str(ALLOWLIST_PATH),
            "--notices", str(bad_notices),
            "--disclosure-trace", str(trace),
        ])
        self.assertEqual(code, 1)
        self.assertEqual(report["summary"]["errors_by_class"], {"missing_stability_notice": 1})

    def test_exit_code_2_on_corrupt_or_empty_inputs(self) -> None:
        manifest, provenance, notices, trace = self._green_bundle()

        bad_manifest = self._write_text("bad_manifest.json", "{broken")
        code, report = self._run_main(["--manifest", str(bad_manifest), "--provenance", str(provenance)])
        self.assertEqual(code, 2)
        self.assertIn("input_errors", report)

        empty_manifest = self._write_json("empty_manifest.json", {"shipped": []})
        code, _ = self._run_main(["--manifest", str(empty_manifest), "--provenance", str(provenance)])
        self.assertEqual(code, 2)

        bad_provenance = self._write_text("bad_prov.jsonl", "{broken jsonl\n")
        code, _ = self._run_main(["--manifest", str(manifest), "--provenance", str(bad_provenance)])
        self.assertEqual(code, 2)

        empty_provenance = self._write_text("empty_prov.jsonl", "\n\n")
        code, _ = self._run_main(["--manifest", str(manifest), "--provenance", str(empty_provenance)])
        self.assertEqual(code, 2)

        missing_trace = self.tmp / "does_not_exist.json"
        code, _ = self._run_main([
            "--manifest", str(manifest),
            "--provenance", str(provenance),
            "--notices", str(notices),
            "--disclosure-trace", str(missing_trace),
        ])
        self.assertEqual(code, 2)

    def test_cli_subprocess_green_and_red(self) -> None:
        manifest, provenance, notices, trace = self._green_bundle()
        script = str(REPO / "tools" / "legal" / "release_asset_audit.py")

        green = subprocess.run(
            [
                sys.executable, "-B", script,
                "--manifest", str(manifest),
                "--provenance", str(provenance),
                "--allowlist", str(ALLOWLIST_PATH),
                "--notices", str(notices),
                "--disclosure-trace", str(trace),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(green.returncode, 0, green.stderr)
        self.assertTrue(json.loads(green.stdout)["ok"])

        red = subprocess.run(
            [
                sys.executable, "-B", script,
                "--manifest", str(manifest),
                "--provenance", str(provenance),
                "--allowlist", str(ALLOWLIST_PATH),
                "--notices", str(notices),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(red.returncode, 1, red.stderr)
        red_json = json.loads(red.stdout)
        self.assertFalse(red_json["ok"])
        self.assertEqual(red_json["summary"]["errors_by_class"], {"incomplete_ai_disclosure": 2})


if __name__ == "__main__":
    unittest.main()
