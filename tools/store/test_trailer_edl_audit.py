import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import trailer_edl_audit as audit  # noqa: E402


def make_edl(fps: str = "24/1", cuts: list[dict] | None = None, **extra) -> dict:
    data: dict = {
        "fps": fps,
        "cuts": cuts
        if cuts is not None
        else [
            {"source": "A", "in": 100, "out": 148},
            {"source": "B", "in": 200, "out": 248},
        ],
    }
    data.update(extra)
    return data


def make_ffprobe(
    frame_count: int = 96,
    *,
    time_base: str = "1/24",
    r_frame_rate: str = "24/1",
    avg_frame_rate: str = "24/1",
    width: int = 1920,
    height: int = 1080,
    start_time: str = "0",
    with_audio: bool = True,
    pts_step: int = 1,
    dur_val: int = 1,
    use_time_strings: bool = False,
) -> dict:
    streams: list[dict] = [
        {
            "codec_type": "video",
            "codec_name": "h264",
            "width": width,
            "height": height,
            "time_base": time_base,
            "start_time": start_time,
            "r_frame_rate": r_frame_rate,
            "avg_frame_rate": avg_frame_rate,
        }
    ]
    if with_audio:
        streams.append(
            {
                "codec_type": "audio",
                "codec_name": "aac",
                "sample_rate": "48000",
                "channels": 2,
            }
        )

    frames: list[dict] = []
    for i in range(frame_count):
        if use_time_strings:
            frames.append(
                {
                    "media_type": "video",
                    "pts_time": f"{i * pts_step}/24",
                    "duration_time": f"{dur_val}/24",
                }
            )
        else:
            frames.append(
                {
                    "media_type": "video",
                    "pts": i * pts_step,
                    "duration": dur_val,
                }
            )
    return {"streams": streams, "frames": frames}


class TrailerEdlAuditUnitTests(unittest.TestCase):
    def test_pass_m5_doc_scenario_96_frames(self):
        edl = make_edl()
        probe = make_ffprobe(96)
        frame_map = {"47": "A147", "48": "B200", "49": "B201"}
        report = audit.audit_trailer(
            edl,
            probe,
            frame_map,
            expected_width=1920,
            expected_height=1080,
            require_audio=True,
        )
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["edl"]["expected_frames"], 96)
        self.assertEqual(report["edl"]["expected_duration"], "4")
        self.assertEqual(report["actual"]["frame_count"], 96)
        self.assertEqual(report["actual"]["total_duration"], "4")
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["boundaries"][0]["status"], "pass")

    def test_fail_on_splice_shift_by_one_frame_with_clean_cfr_grid(self):
        edl = make_edl()
        probe = make_ffprobe(96)
        # Clean CFR grid (96 frames, 4s total), but frame 48 is A148 instead of B200.
        frame_map = {"47": "A147", "48": "A148", "49": "B200"}
        report = audit.audit_trailer(edl, probe, frame_map)
        self.assertEqual(report["verdict"], "FAIL")
        codes = [f["code"] for f in report["findings"]]
        self.assertIn("cut_content_mismatch", codes)
        self.assertIn("frame_content_mismatch", codes)
        self.assertNotIn("pts_continuity_error", codes)
        self.assertNotIn("vfr_duration_mismatch", codes)

    def test_fail_on_pts_gap_and_overlap(self):
        edl = make_edl()
        probe_gap = make_ffprobe(96)
        # Shift frames 48..95 forward by +1 tick -> gap of 1/24 s after frame 47.
        for i in range(48, 96):
            probe_gap["frames"][i]["pts"] += 1
        report_gap = audit.audit_trailer(edl, probe_gap, {"47": "A147", "48": "B200"})
        self.assertEqual(report_gap["verdict"], "FAIL")
        gap_findings = [f for f in report_gap["findings"] if f["code"] == "pts_continuity_error"]
        self.assertEqual(len(gap_findings), 1)
        err = gap_findings[0]["details"]["errors"][0]
        self.assertEqual(err["kind"], "gap")
        self.assertEqual(err["frame"], 47)
        self.assertEqual(err["delta"], "1/24")

        # Overlap: frame 48 starts 1 tick too early.
        probe_ovl = make_ffprobe(96)
        for i in range(48, 96):
            probe_ovl["frames"][i]["pts"] -= 1
        report_ovl = audit.audit_trailer(edl, probe_ovl, {"47": "A147", "48": "B200"})
        self.assertEqual(report_ovl["verdict"], "FAIL")
        ovl_err = [f for f in report_ovl["findings"] if f["code"] == "pts_continuity_error"][0]["details"]["errors"][0]
        self.assertEqual(ovl_err["kind"], "overlap")
        self.assertEqual(ovl_err["delta"], "-1/24")

    def test_fail_on_vfr_frame_duration(self):
        edl = make_edl()
        probe = make_ffprobe(96)
        probe["frames"][47]["duration"] = 2
        for i in range(48, 96):
            probe["frames"][i]["pts"] += 1
        report = audit.audit_trailer(edl, probe, {"47": "A147", "48": "B200"})
        self.assertEqual(report["verdict"], "FAIL")
        codes = [f["code"] for f in report["findings"]]
        self.assertIn("vfr_duration_mismatch", codes)
        self.assertIn("total_duration_mismatch", codes)

    def test_inconclusive_on_missing_duration_does_not_substitute_zero(self):
        edl = make_edl()
        probe = make_ffprobe(96)
        del probe["frames"][10]["duration"]
        report = audit.audit_trailer(edl, probe, {"47": "A147", "48": "B200"})
        self.assertEqual(report["verdict"], "INCONCLUSIVE")
        self.assertEqual(report["status"], "inconclusive")
        codes = [f["code"] for f in report["findings"]]
        self.assertIn("missing_duration", codes)
        self.assertIsNone(report["actual"]["total_duration"])

    def test_inconclusive_on_missing_pts(self):
        edl = make_edl()
        probe = make_ffprobe(96)
        del probe["frames"][0]["pts"]
        report = audit.audit_trailer(edl, probe, {"47": "A147", "48": "B200"})
        self.assertEqual(report["verdict"], "INCONCLUSIVE")
        self.assertIn("missing_pts", [f["code"] for f in report["findings"]])

    def test_inconclusive_without_frame_map_unless_timing_only(self):
        edl = make_edl()
        probe = make_ffprobe(96)
        rep_inc = audit.audit_trailer(edl, probe, None)
        self.assertEqual(rep_inc["verdict"], "INCONCLUSIVE")
        self.assertIn("missing_frame_map", [f["code"] for f in rep_inc["findings"]])

        rep_pass = audit.audit_trailer(edl, probe, None, timing_only=True)
        self.assertEqual(rep_pass["verdict"], "PASS")

    def test_fallback_timing_fields_and_start_time_normalization(self):
        edl = make_edl()
        probe = make_ffprobe(96, start_time="10", time_base="1/24", use_time_strings=False)
        for i, fr in enumerate(probe["frames"]):
            del fr["pts"]
            del fr["duration"]
            fr["best_effort_timestamp_time"] = f"{240 + i}/24"
            fr["pkt_duration_time"] = "1/24"
        report = audit.audit_trailer(edl, probe, {"47": "A147", "48": "B200"})
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["actual"]["pts_sources"], ["best_effort_timestamp_time"])
        self.assertEqual(report["actual"]["duration_sources"], ["pkt_duration_time"])

    def test_exact_ntsc_fraction_arithmetic(self):
        edl = make_edl(fps="30000/1001", cuts=[{"source": "A", "in": 0, "out": 10}])
        probe = make_ffprobe(
            10,
            time_base="1001/30000",
            r_frame_rate="30000/1001",
            avg_frame_rate="30000/1001",
        )
        report = audit.audit_trailer(edl, probe, timing_only=True)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["edl"]["frame_duration"], "1001/30000")
        self.assertEqual(report["actual"]["total_duration"], "1001/3000")

    def test_stream_resolution_fps_and_audio_checks(self):
        edl = make_edl(width=1920, height=1080, require_audio=True)
        probe = make_ffprobe(96, width=1280, height=720, r_frame_rate="30/1", with_audio=False)
        report = audit.audit_trailer(edl, probe, {"47": "A147", "48": "B200"})
        self.assertEqual(report["verdict"], "FAIL")
        codes = {f["code"] for f in report["findings"]}
        self.assertIn("resolution_mismatch", codes)
        self.assertIn("stream_fps_mismatch", codes)
        self.assertIn("missing_audio_stream", codes)

    def test_rejects_bool_as_int_and_duplicate_json_keys(self):
        with self.assertRaisesRegex(ValueError, "integer"):
            audit.parse_edl({"fps": "24/1", "cuts": [{"source": "A", "in": True, "out": 10}]})
        with self.assertRaisesRegex(ValueError, "rational"):
            audit.parse_edl({"fps": True, "cuts": [{"source": "A", "in": 0, "out": 10}]})
        with self.assertRaisesRegex(ValueError, "integer"):
            audit.audit_trailer(make_edl(), make_ffprobe(96), expected_width=True, timing_only=True)
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            audit.loads_json_strict('{"fps": "24/1", "fps": "30/1"}')


class TrailerEdlAuditCliTests(unittest.TestCase):
    def _run_cli(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", str(HERE / "trailer_edl_audit.py"), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_cli_exit_codes_and_deterministic_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            edl_p = td / "edl.json"
            probe_p = td / "frames.json"
            map_pass_p = td / "map_pass.json"
            map_fail_p = td / "map_fail.json"
            probe_inc_p = td / "frames_inc.json"
            dup_p = td / "dup.json"
            out_p = td / "report.json"

            edl_p.write_text(json.dumps(make_edl()), encoding="utf-8")
            probe_p.write_text(json.dumps(make_ffprobe(96)), encoding="utf-8")
            map_pass_p.write_text(json.dumps({"47": "A147", "48": "B200"}), encoding="utf-8")
            map_fail_p.write_text(json.dumps({"47": "A147", "48": "A148"}), encoding="utf-8")

            inc_probe = make_ffprobe(96)
            del inc_probe["frames"][48]["duration"]
            probe_inc_p.write_text(json.dumps(inc_probe), encoding="utf-8")
            dup_p.write_text('{"fps": "24/1", "fps": "24/1", "cuts": []}', encoding="utf-8")

            # PASS -> 0 and deterministic output
            r1 = self._run_cli([str(edl_p), str(probe_p), "--frame-map", str(map_pass_p), "--out", str(out_p)])
            r2 = self._run_cli([str(edl_p), str(probe_p), "--frame-map", str(map_pass_p)])
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r1.stdout, r2.stdout)
            self.assertEqual(out_p.read_text(encoding="utf-8").strip(), r1.stdout.strip())
            self.assertEqual(json.loads(r1.stdout)["verdict"], "PASS")

            # FAIL (splice shift) -> 1
            r_fail = self._run_cli([str(edl_p), str(probe_p), "--frame-map", str(map_fail_p)])
            self.assertEqual(r_fail.returncode, 1)
            self.assertEqual(json.loads(r_fail.stdout)["verdict"], "FAIL")

            # INCONCLUSIVE (missing duration) -> 2
            r_inc = self._run_cli([str(edl_p), str(probe_inc_p), "--frame-map", str(map_pass_p)])
            self.assertEqual(r_inc.returncode, 2)
            self.assertEqual(json.loads(r_inc.stdout)["verdict"], "INCONCLUSIVE")

            # Duplicate JSON key -> 2
            r_dup = self._run_cli([str(dup_p), str(probe_p)])
            self.assertEqual(r_dup.returncode, 2)
            self.assertEqual(json.loads(r_dup.stdout)["verdict"], "ERROR")


if __name__ == "__main__":
    unittest.main()
