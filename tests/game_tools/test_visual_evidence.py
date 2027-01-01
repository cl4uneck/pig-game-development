"""Unit tests for tools/checks/visual_evidence.py (roadmap 1.11+.3, B6)."""
from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[2] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from checks import unity_gate  # noqa: E402
from checks import unity_proof_privacy as privacy  # noqa: E402
from checks import visual_evidence as ve  # noqa: E402


def _png_chunk(ctype: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)


def make_png(
    width: int,
    height: int,
    pixel_fn,
    *,
    color_type: int = 2,
    filter_type: int = 0,
    interlace: int = 0,
) -> bytes:
    """Build a valid 8-bit PNG in pure stdlib for tests."""
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    rows = bytearray()
    prev = bytearray(width * bpp)
    for y in range(height):
        raw = bytearray()
        for x in range(width):
            px = pixel_fn(x, y)
            if color_type == 2:
                raw.extend(px[:3])
            elif color_type == 6:
                raw.extend((*px[:3], px[3] if len(px) > 3 else 255))
            elif color_type == 0:
                raw.append(px[0])
            elif color_type == 4:
                raw.extend((px[0], px[1] if len(px) > 1 else 255))
        if filter_type == 0:
            rows.append(0)
            rows.extend(raw)
        elif filter_type == 1:
            rows.append(1)
            for i in range(len(raw)):
                left = raw[i - bpp] if i >= bpp else 0
                rows.append((raw[i] - left) & 0xFF)
        elif filter_type == 2:
            rows.append(2)
            for i in range(len(raw)):
                rows.append((raw[i] - prev[i]) & 0xFF)
        elif filter_type == 3:
            rows.append(3)
            for i in range(len(raw)):
                left = raw[i - bpp] if i >= bpp else 0
                rows.append((raw[i] - ((left + prev[i]) >> 1)) & 0xFF)
        elif filter_type == 4:
            rows.append(4)
            for i in range(len(raw)):
                left = raw[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                rows.append((raw[i] - ve._paeth(left, up, up_left)) & 0xFF)
        prev = raw
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, interlace)
    return (
        ve.PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(rows)))
        + _png_chunk(b"IEND", b"")
    )


def good_png(width: int = 128, height: int = 96, shift: int = 0) -> bytes:
    return make_png(width, height, lambda x, y: ((x * 2 + shift) % 256, (y * 2) % 256, ((x + y) % 256)))


def black_png(width: int = 128, height: int = 96) -> bytes:
    return make_png(width, height, lambda x, y: (0, 0, 0))


def flat_png(width: int = 128, height: int = 96, color=(120, 130, 140)) -> bytes:
    return make_png(width, height, lambda x, y: color)


def magenta_png(width: int = 128, height: int = 96) -> bytes:
    return make_png(
        width,
        height,
        lambda x, y: (255, 0, 255) if (x + y) % 2 == 0 else (40, 80, 120),
    )


class ShotSpecAndPathTests(unittest.TestCase):
    def test_parse_shot_spec(self):
        s = ve.parse_shot_spec("hero:Main Camera:Assets/Probes/hello/Hello.unity:1280x720")
        self.assertEqual(s.name, "hero")
        self.assertEqual(s.camera, "Main Camera")
        self.assertEqual(s.scene, "Assets/Probes/hello/Hello.unity")
        self.assertEqual((s.width, s.height), (1280, 720))
        simple = ve.parse_shot_spec("overview")
        self.assertEqual((simple.name, simple.camera, simple.scene), ("overview", None, None))

    def test_parse_shot_spec_rejects_bad_inputs(self):
        for bad in ("../evil", "a:b:../bad.unity", "a:b:Assets/x.prefab", "a:b::0x10", "a:b::abc"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ve.parse_shot_spec(bad)

    def test_safe_rel_frame_path(self):
        self.assertEqual(ve.safe_rel_frame_path("frames/hero.png"), "frames/hero.png")
        for bad in ("/abs.png", "../escape.png", "frames/../escape.png", "frames\\a.png", "C:/a.png", "frames/a.jpg"):
            with self.subTest(bad=bad):
                self.assertIsNone(ve.safe_rel_frame_path(bad))

    def test_same_path_uses_samefile_for_case_variants(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "real"
            p.mkdir()
            other = Path(td) / "other"
            other.mkdir()
            self.assertFalse(ve._same_path(str(other), p))

            alias = Path(td) / "alias"
            try:
                alias.symlink_to(p)
            except OSError:
                alias = p / "."
            with mock.patch("os.path.samefile", wraps=os.path.samefile) as spy:
                self.assertTrue(ve._same_path(str(alias), p))
                spy.assert_called_once()

            variant = str(p).replace("real", "REAL")
            if os.path.exists(variant):
                with mock.patch("os.path.samefile", return_value=True) as spy:
                    self.assertTrue(ve._same_path(variant, p))
                    spy.assert_called_once()
            else:
                with mock.patch("os.path.samefile", return_value=True) as spy:
                    self.assertFalse(ve._same_path(variant, p))
                    spy.assert_not_called()


class PngInspectorTests(unittest.TestCase):
    def test_all_color_types_and_filters_decode(self):
        for ct in (0, 2, 4, 6):
            for ft in (0, 1, 2, 3, 4):
                with self.subTest(color_type=ct, filter_type=ft):
                    data = make_png(64, 64, lambda x, y: (x * 4, y * 4, (x + y) * 2, 255), color_type=ct, filter_type=ft)
                    info = ve.decode_png_info(data)
                    self.assertEqual((info["width"], info["height"]), (64, 64))
                    stats = ve.compute_image_stats(info)
                    self.assertGreater(stats["stddev_luma"], 10.0)

    def test_inspect_accepts_good_png_and_rejects_defects(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ok = root / "ok.png"
            ok.write_bytes(good_png(128, 96))
            res = ve.inspect_png_file(ok, expected_width=128, expected_height=96)
            self.assertTrue(res["ok"])
            self.assertEqual(res["bytes"], ok.stat().st_size)
            self.assertEqual(len(res["sha256"]), 64)

            wrong_dim = ve.inspect_png_file(ok, expected_width=256, expected_height=96)
            self.assertFalse(wrong_dim["ok"])

            black = root / "black.png"
            black.write_bytes(black_png())
            self.assertFalse(ve.inspect_png_file(black)["ok"])
            self.assertIn("blank/black", " ".join(ve.inspect_png_file(black)["errors"]))

            flat = root / "flat.png"
            flat.write_bytes(flat_png())
            self.assertFalse(ve.inspect_png_file(flat)["ok"])
            self.assertIn("uniform/flat", " ".join(ve.inspect_png_file(flat)["errors"]))

            mag = root / "magenta.png"
            mag.write_bytes(magenta_png())
            self.assertFalse(ve.inspect_png_file(mag)["ok"])
            self.assertIn("magenta", " ".join(ve.inspect_png_file(mag)["errors"]))

            corrupt = root / "corrupt.png"
            raw = bytearray(good_png())
            raw[20] ^= 0xFF
            corrupt.write_bytes(bytes(raw))
            self.assertFalse(ve.inspect_png_file(corrupt)["ok"])

            interlaced = root / "interlaced.png"
            interlaced.write_bytes(make_png(64, 64, lambda x, y: (x * 4, y * 4, 128), interlace=1))
            self.assertFalse(ve.inspect_png_file(interlaced)["ok"])

            empty = root / "empty.png"
            empty.write_bytes(b"")
            self.assertFalse(ve.inspect_png_file(empty)["ok"])

            link = root / "link.png"
            link.symlink_to(ok)
            self.assertFalse(ve.inspect_png_file(link)["ok"])


class EnvironmentDetectionTests(unittest.TestCase):
    def test_ci_is_blocked(self):
        info = ve.detect_graphics_environment(env={"GITHUB_ACTIONS": "true"}, platform_name="darwin")
        self.assertTrue(info["ci"])
        self.assertFalse(info["has_display"])
        self.assertFalse(info["gpu_detected"])

    def test_macos_gui_and_metal_gpu(self):
        def probe(argv):
            if argv[0] == "launchctl":
                return 0, "gui/501 = {\n\ttype = login\n}"
            return 0, json.dumps({
                "SPDisplaysDataType": [{
                    "spdisplays_model": "Apple M4 Pro",
                    "spdisplays_ndrvs": [{"spdisplays_online": "spdisplays_yes"}],
                }]
            })

        with mock.patch("os.getuid", create=True, return_value=501):
            info = ve.detect_graphics_environment(env={}, platform_name="darwin", probe=probe)
        self.assertTrue(info["has_display"])
        self.assertTrue(info["gpu_detected"])
        self.assertEqual(info["gpu_names"], ["Apple M4 Pro"])
        self.assertFalse(info["headless"])

    def test_macos_without_login_session_blocked(self):
        seen: list[list[str]] = []

        def probe(argv):
            seen.append(list(argv))
            if argv[0] == "launchctl":
                return 1, ""
            return 0, json.dumps({"SPDisplaysDataType": [{"spdisplays_model": "Apple M4 Pro"}]})

        with mock.patch("os.getuid", create=True, return_value=501):
            info = ve.detect_graphics_environment(env={}, platform_name="darwin", probe=probe)
        self.assertIn(["launchctl", "print", "gui/501"], seen)
        self.assertFalse(info["has_display"])
        self.assertTrue(info["headless"])

    def test_linux_requires_display_and_gpu(self):
        no_disp = ve.detect_graphics_environment(env={}, platform_name="linux")
        self.assertFalse(no_disp["has_display"])
        with mock.patch("pathlib.Path.is_dir", return_value=False):
            no_gpu = ve.detect_graphics_environment(
                env={"DISPLAY": ":0"},
                platform_name="linux",
                probe=lambda argv: (1, ""),
            )
            self.assertTrue(no_gpu["has_display"])
            self.assertFalse(no_gpu["gpu_detected"])

    def test_windows_session0_blocked(self):
        info = ve.detect_graphics_environment(
            env={"SESSIONNAME": "Services"},
            platform_name="win32",
            probe=lambda argv: (0, "NVIDIA RTX 3060"),
        )
        self.assertFalse(info["has_display"])

    def test_software_renderer_and_editor_log_parsing(self):
        for dev in (None, "", "Null Device", "llvmpipe (LLVM 15)", "SwiftShader", "Microsoft Basic Render Driver"):
            self.assertTrue(ve.is_software_renderer(dev), dev)
        for dev in ("Apple M4 Pro", "NVIDIA GeForce RTX 3060", "AMD Radeon RX 6600"):
            self.assertFalse(ve.is_software_renderer(dev), dev)
        parsed = ve.parse_editor_graphics("GfxDevice: creating device client\nInitializing Metal device caps: Apple M4 Pro\n")
        self.assertEqual(parsed["graphics_api"], "Metal")
        self.assertEqual(parsed["graphics_device"], "Apple M4 Pro")
        self.assertFalse(parsed["is_software"])


class CaptureVerifySanitizeTests(unittest.TestCase):
    HEAD = "a" * 40

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.project = self.repo / "game"
        (self.project / "ProjectSettings").mkdir(parents=True)
        (self.project / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.3.30f1\n", encoding="utf-8")
        self.report_dir = self.root / "report"
        self.lock_dir = self.root / "locks"
        self.state = {"head": self.HEAD, "dirty": False}
        self.state_patch = mock.patch.object(unity_gate, "repo_state", side_effect=lambda _: dict(self.state))
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.changes_patch = mock.patch.object(unity_gate, "project_changes", return_value=set())
        self.changes_patch.start()
        self.addCleanup(self.changes_patch.stop)

    def _good_env(self):
        return {
            "os": "darwin",
            "ci": False,
            "has_display": True,
            "gpu_detected": True,
            "gpu_names": ["Apple M4 Pro"],
            "headless": False,
            "reason": None,
        }

    def _fake_cli(
        self,
        *,
        frame_bytes: bytes | None = None,
        frame_fn=None,
        log_text: str | None = None,
        open_code: int = 0,
        open_error: str | None = None,
        capture_code: int = 0,
        already_open: bool = False,
        cli_version_code: int = 0,
    ):
        calls = []
        state = {"open_pid": None}

        def run(args: list[str], timeout: float) -> unity_gate.CliResult:
            calls.append(list(args))
            cmd = args[0]
            if cmd == "version":
                return unity_gate.CliResult(["unity", *args], cli_version_code, {"success": cli_version_code == 0, "data": {"version": "1.3.0"}})
            if cmd == "editors":
                return unity_gate.CliResult(["unity", *args], 0, {"success": True, "data": {"items": [{"version": "6000.3.30f1"}]}})
            if cmd == "status":
                if already_open and state["open_pid"] is None:
                    return unity_gate.CliResult(["unity", *args], 0, {"success": True, "data": {"instances": [{"projectPath": str(self.project), "pid": 999}]}})
                if state["open_pid"] is not None:
                    return unity_gate.CliResult(["unity", *args], 0, {"success": True, "data": {"instances": [{"projectPath": str(self.project), "pid": state["open_pid"]}]}})
                return unity_gate.CliResult(["unity", *args], 1, {"success": False, "data": {"instances": []}, "errors": [{"code": "STATUS_NO_INSTANCES"}]})
            if cmd == "open":
                # Capture the log file written by Unity.
                log_arg = args[args.index("--args") + 1]
                log_path = Path(log_arg.split(" ", 1)[1].strip("'\""))
                text = log_text if log_text is not None else (
                    f"Project path: {self.project}\n"
                    f"-accessToken SECRET_TOKEN_12345\n"
                    f"Initializing Metal device caps: Apple M4 Pro\n"
                )
                log_path.write_text(text, encoding="utf-8")
                if open_code != 0:
                    payload = {"success": False, "errors": [{"code": open_error or "OPEN_FAILED", "message": "boom"}]}
                    return unity_gate.CliResult(["unity", *args], open_code, payload)
                state["open_pid"] = 1234
                return unity_gate.CliResult(["unity", *args], 0, {"success": True, "data": {"launchedPid": 1234}})
            if cmd == "command" and args[1:3] == ["script", "eval"]:
                return unity_gate.CliResult(["unity", *args], 0, {"success": True, "data": {"result": "opened"}})
            if cmd == "command" and args[1:3] == ["capture", "game_view"]:
                if capture_code != 0:
                    return unity_gate.CliResult(["unity", *args], capture_code, {"success": False, "errors": [{"code": "CAP_ERR", "message": "failed"}]})
                out_rel = args[args.index("--output-path") + 1]
                out_path = self.project / out_rel
                out_path.parent.mkdir(parents=True, exist_ok=True)
                data = frame_fn(out_rel) if frame_fn else (frame_bytes if frame_bytes is not None else good_png(128, 96))
                out_path.write_bytes(data)
                return unity_gate.CliResult(
                    ["unity", *args],
                    0,
                    {"success": True, "data": {"width": 128, "height": 96, "encoding": "png", "bytes": len(data), "source": "camera:Main Camera", "savedPath": str(out_path)}},
                )
            if cmd == "close":
                state["open_pid"] = None
                return unity_gate.CliResult(["unity", *args], 0, {"success": True, "data": {"closed": True}})
            raise AssertionError(f"unexpected CLI call: {args}")

        return run, calls

    def _runner(self, cli, *, env_info=None, shots=None, **kwargs):
        return ve.VisualEvidenceCapture(
            repo=self.repo,
            project=self.project,
            shots=shots or [ve.ShotSpec("hero", camera="Main Camera", scene="Assets/Probes/hello/Hello.unity", width=128, height=96)],
            report_dir=self.report_dir,
            cli=cli,
            env_probe=lambda: env_info if env_info is not None else self._good_env(),
            slot=None,
            lock_dir=self.lock_dir,
            **kwargs,
        )

    def test_capture_green_verify_and_sanitize(self):
        cli, calls = self._fake_cli()
        rec = self._runner(cli).run()
        self.assertEqual(rec["status"], "pass")
        self.assertEqual(rec["exit_code"], 0)
        self.assertEqual(rec["head"], self.HEAD)
        self.assertEqual(rec["dirty"], False)
        self.assertEqual(rec["environment"]["graphics_device"], "Apple M4 Pro")
        # Ensure the launched editor was explicitly closed via `unity close --if-saved`.
        close_calls = [c for c in calls if c[0] == "close"]
        self.assertEqual(len(close_calls), 1)
        self.assertIn("--if-saved", close_calls[0])
        # Never pass -nographics for visual GPU capture.
        open_call = next(c for c in calls if c[0] == "open")
        self.assertNotIn("-nographics", " ".join(open_call))
        # Hub token must be redacted from Editor.log immediately.
        log_text = (self.report_dir / ve.EDITOR_LOG_NAME).read_text(encoding="utf-8")
        self.assertNotIn("SECRET_TOKEN_12345", log_text)
        self.assertIn("<redacted by unity-gate>", log_text)
        # Sanitize strips local paths and usernames, and passes strict --require-sanitized verification
        # even when TemporaryDirectory lives inside a user's home directory (e.g. Windows %LOCALAPPDATA%\Temp).
        san_dir = self.root / "sanitized"
        count = ve.sanitize_bundle(self.report_dir, san_dir, extra_names=["alice_dev"])
        self.assertEqual(count, 3)
        san_ver = ve.verify_report(
            san_dir,
            expected_head=self.HEAD,
            require_shots=["hero"],
            require_sanitized=True,
            extra_names=["alice_dev"],
        )
        self.assertTrue(san_ver["ok"], san_ver["errors"])
        san_report = json.loads((san_dir / ve.REPORT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(san_report["shots"][0]["path"], "frames/hero.png")
        self.assertEqual(san_report["shots"][0]["scene"], "Assets/Probes/hello/Hello.unity")
        self.assertEqual(san_report["shots"][0]["sha256"], rec["shots"][0]["sha256"])

    def test_verify_and_sanitize_under_home_temp_dir(self):
        # Simulate Windows %LOCALAPPDATA%\Temp where TemporaryDirectory is under a user home path.
        home_temp = self.root / "Users" / "alice_win" / "AppData" / "Local" / "Temp"
        repo = home_temp / "repo"
        project = repo / "game"
        (project / "ProjectSettings").mkdir(parents=True)
        (project / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.3.30f1\n", encoding="utf-8")
        report_dir = home_temp / "report"
        saved_project = self.project
        self.project = project
        try:
            cli, _ = self._fake_cli()
            rec = ve.VisualEvidenceCapture(
                repo=repo,
                project=project,
                shots=[ve.ShotSpec("hero", camera="Main Camera", scene="Assets/Probes/hello/Hello.unity", width=128, height=96)],
                report_dir=report_dir,
                cli=cli,
                env_probe=self._good_env,
                slot=None,
                lock_dir=self.lock_dir,
            ).run()
        finally:
            self.project = saved_project
        self.assertEqual(rec["status"], "pass")
        # Raw report must still be rejected by the privacy guard when paths contain a home directory.
        raw_ver = ve.verify_report(report_dir, expected_head=self.HEAD, require_shots=["hero"])
        self.assertFalse(raw_ver["ok"])
        self.assertTrue(any("local home path" in e for e in raw_ver["errors"]), raw_ver["errors"])
        # After sanitizing, strict verification and CLI exit code must succeed.
        san_dir = home_temp / "sanitized"
        count = ve.sanitize_bundle(report_dir, san_dir, extra_names=["alice_win"])
        self.assertEqual(count, 3)
        san_ver = ve.verify_report(
            san_dir,
            expected_head=self.HEAD,
            require_shots=["hero"],
            require_sanitized=True,
            extra_names=["alice_win"],
        )
        self.assertTrue(san_ver["ok"], san_ver["errors"])
        self.assertEqual(
            ve.main(["verify", str(san_dir), "--expected-head", self.HEAD, "--require-sanitized"]),
            0,
        )

    def test_sanitize_refuses_dest_inside_source(self):
        cli, _ = self._fake_cli()
        self._runner(cli).run()
        with self.assertRaises(privacy.Unsafe):
            ve.sanitize_bundle(self.report_dir, self.report_dir / "inside")

    def test_capture_blocked_without_gpu_or_display_or_in_ci(self):
        cli, calls = self._fake_cli()
        for bad_env in (
            {**self._good_env(), "ci": True},
            {**self._good_env(), "has_display": False, "headless": True},
            {**self._good_env(), "gpu_detected": False},
        ):
            rec = self._runner(cli, env_info=bad_env).run()
            self.assertEqual(rec["status"], "blocked")
            self.assertEqual(rec["exit_code"], 3)
            self.assertFalse(any(c[0] == "open" for c in calls))
            ver = ve.verify_report(self.report_dir)
            self.assertFalse(ver["ok"])

    def test_capture_blocked_on_software_renderer(self):
        cli, _ = self._fake_cli(log_text=f"Project path: {self.project}\nRenderer: llvmpipe (LLVM 15)\n")
        rec = self._runner(cli).run()
        self.assertEqual(rec["status"], "blocked")
        self.assertEqual(rec["exit_code"], 3)
        self.assertFalse(ve.verify_report(self.report_dir)["ok"])

    def test_capture_blocked_on_dirty_tree_or_open_editor_or_missing_cli(self):
        self.state["dirty"] = True
        cli, _ = self._fake_cli()
        rec = self._runner(cli).run()
        self.assertEqual(rec["status"], "blocked")
        self.state["dirty"] = False

        cli_open, _ = self._fake_cli(already_open=True)
        self.assertEqual(self._runner(cli_open).run()["status"], "blocked")

        cli_missing, _ = self._fake_cli(cli_version_code=127)
        self.assertEqual(self._runner(cli_missing).run()["status"], "blocked")

    def test_capture_needs_human_on_modal_dialog(self):
        cli, _ = self._fake_cli(open_code=18, open_error="OPEN_BLOCKED_BY_DIALOG")
        rec = self._runner(cli).run()
        self.assertEqual(rec["status"], "needs-human")
        self.assertEqual(rec["exit_code"], 4)
        self.assertFalse(ve.verify_report(self.report_dir)["ok"])

    def test_capture_fails_on_black_uniform_or_magenta_frame(self):
        for name, data in (("black", black_png()), ("flat", flat_png()), ("magenta", magenta_png())):
            with self.subTest(defect=name):
                cli, _ = self._fake_cli(frame_bytes=data)
                rec = self._runner(cli).run()
                self.assertEqual(rec["status"], "fail")
                self.assertEqual(rec["exit_code"], 1)
                self.assertFalse(ve.verify_report(self.report_dir)["ok"])

    def test_capture_distinct_fails_on_identical_frames(self):
        same = good_png(128, 96)
        cli, _ = self._fake_cli(frame_bytes=same)
        shots = [ve.ShotSpec("before", width=128, height=96), ve.ShotSpec("after", width=128, height=96)]
        rec = self._runner(cli, shots=shots, distinct=True).run()
        self.assertEqual(rec["status"], "fail")
        self.assertFalse(ve.verify_report(self.report_dir, distinct=True)["ok"])

    def test_verify_rejects_skipped_tampered_wrong_head_traversal_and_secrets(self):
        cli, _ = self._fake_cli()
        self._runner(cli).run()
        report_path = self.report_dir / ve.REPORT_NAME
        base = json.loads(report_path.read_text(encoding="utf-8"))

        # skipped status
        for mutate in (
            lambda r: r.update(status="skipped"),
            lambda r: r.update(status="blocked"),
            lambda r: r.update(skipped=True),
            lambda r: r.update(exit_code=3),
            lambda r: r.update(head="b" * 40),
            lambda r: r.update(dirty=True),
            lambda r: r["environment"].update(ci=True),
            lambda r: r["environment"].update(headless=True),
            lambda r: r["environment"].update(gpu_detected=False),
            lambda r: r["environment"].update(graphics_device="Null Device"),
            lambda r: r["shots"][0].update(path="../escape.png"),
            lambda r: r["shots"][0].update(sha256="0" * 64),
            lambda r: r["shots"][0].update(bytes=1),
            lambda r: r["shots"][0].update(status="skipped"),
            lambda r: r.update(note="contact test@example.com"),
        ):
            copy = json.loads(json.dumps(base))
            mutate(copy)
            report_path.write_text(json.dumps(copy), encoding="utf-8")
            self.assertFalse(ve.verify_report(self.report_dir, expected_head=self.HEAD)["ok"])

        # Restore valid report, verify missing required shot fails.
        report_path.write_text(json.dumps(base), encoding="utf-8")
        self.assertFalse(ve.verify_report(self.report_dir, require_shots=["missing"])["ok"])

        # Tamper PNG bytes on disk.
        frame = self.report_dir / "frames" / "hero.png"
        frame.write_bytes(good_png(128, 96, shift=7))
        self.assertFalse(ve.verify_report(self.report_dir)["ok"])

    def test_workflows_never_use_self_hosted_runners(self):
        wf_dir = Path(__file__).resolve().parents[2] / ".github" / "workflows"
        for wf in wf_dir.glob("*.yml"):
            self.assertNotIn("self-hosted", wf.read_text(encoding="utf-8"), wf.name)

    def test_lock_contention_returns_blocked_without_clobbering_report(self):
        self.report_dir.mkdir(parents=True, exist_ok=True)
        existing = self.report_dir / ve.REPORT_NAME
        existing.write_text('{"keep": true}\n', encoding="utf-8")
        lock = unity_gate.PathLock(self.project, self.lock_dir)
        self.assertTrue(lock.try_lock())
        try:
            cli, calls = self._fake_cli()
            rec = self._runner(cli, lock_timeout=0.05).run()
            self.assertEqual(rec["status"], "blocked")
            self.assertEqual(rec["exit_code"], 3)
            self.assertEqual(rec["report_written"], False)
            self.assertEqual(existing.read_text(encoding="utf-8"), '{"keep": true}\n')
            self.assertEqual(calls, [])
        finally:
            lock.release()

    def test_verify_rejects_symlink_frame_and_unredacted_editor_log(self):
        cli, _ = self._fake_cli()
        self._runner(cli).run()
        # Replace real frame with symlink to an external copy.
        frame = self.report_dir / "frames" / "hero.png"
        outside = self.root / "outside.png"
        outside.write_bytes(frame.read_bytes())
        frame.unlink()
        frame.symlink_to(outside)
        self.assertFalse(ve.verify_report(self.report_dir)["ok"])

        # Restore real frame and leak an unredacted Hub token into Editor.log.
        frame.unlink()
        frame.write_bytes(outside.read_bytes())
        log_path = self.report_dir / ve.EDITOR_LOG_NAME
        log_path.write_text(log_path.read_text(encoding="utf-8") + "\n-accessToken LEAKED_TOKEN_999\n", encoding="utf-8")
        res = ve.verify_report(self.report_dir)
        self.assertFalse(res["ok"])
        self.assertTrue(any("Hub credential" in e for e in res["errors"]))

    def test_cli_verify_and_sanitize_exit_codes(self):
        cli, _ = self._fake_cli()
        self._runner(cli).run()
        # Sanitize before verify so tests pass even when TemporaryDirectory is inside a user home path.
        san_dir = self.root / "cli_sanitized"
        self.assertEqual(ve.main(["sanitize", str(self.report_dir), str(san_dir)]), 0)
        self.assertEqual(ve.main(["verify", str(san_dir), "--expected-head", self.HEAD, "--require-sanitized"]), 0)
        # Missing directory must fail with exit 1.
        self.assertEqual(ve.main(["verify", str(self.root / "nope")]), 1)
        # Duplicate sanitize destination must fail with exit 1.
        self.assertEqual(ve.main(["sanitize", str(self.report_dir), str(san_dir)]), 1)
        # Bad shot spec returns usage code 2.
        self.assertEqual(ve.main(["capture", "--shot", "../bad"]), 2)

    def test_sanitize_allows_red_reports_without_png_and_rejects_unsafe_or_pass_missing(self):
        # 1. missing-scene (fail, shot failed, bytes=0, sha256=None, no PNG on disk)
        for case, status, exit_code, shots in (
            (
                "missing-scene",
                "fail",
                1,
                [{
                    "name": "missing",
                    "path": "frames/missing.png",
                    "scene": "Assets/Nope.unity",
                    "status": "fail",
                    "bytes": 0,
                    "sha256": None,
                    "errors": ["scene not found in /Users/alice/work/project"],
                }],
            ),
            ("ci-blocked", "blocked", 3, []),
            ("needs-human", "needs-human", 4, []),
        ):
            with self.subTest(case=case):
                src = self.root / f"red_{case}"
                src.mkdir(parents=True, exist_ok=True)
                report = {
                    "schema": ve.SCHEMA_VERSION,
                    "gate": ve.GATE_NAME,
                    "status": status,
                    "exit_code": exit_code,
                    "head": self.HEAD,
                    "head_after": self.HEAD,
                    "dirty": False,
                    "dirty_after": False,
                    "repo": "/Users/alice/work/project",
                    "shots": shots,
                    "required_shots": [{"name": "missing", "required": True}] if shots else [],
                    "errors": ["err in /Users/alice/work/project"] if status == "fail" else [],
                    "editor_log": {"path": None, "project_verified": False},
                }
                (src / ve.REPORT_NAME).write_text(json.dumps(report), encoding="utf-8")
                dst = self.root / f"san_{case}"
                count = ve.sanitize_bundle(src, dst, extra_names=["alice"])
                self.assertEqual(count, 1)
                clean = json.loads((dst / ve.REPORT_NAME).read_text(encoding="utf-8"))
                self.assertEqual(clean["privacy"], {"sanitized": True})
                self.assertNotIn("/Users/alice", json.dumps(clean))
                self.assertNotIn("alice", json.dumps(clean).lower())

        # 2. Must still refuse missing PNG when report or shot claims pass/bytes/sha256.
        for label, mutate in (
            ("report_pass", lambda r: r.update(status="pass", exit_code=0)),
            ("shot_pass", lambda r: r["shots"][0].update(status="pass")),
            ("shot_bytes", lambda r: r["shots"][0].update(bytes=123)),
            ("shot_sha256", lambda r: r["shots"][0].update(sha256="a" * 64)),
            ("unsafe_traversal", lambda r: r["shots"][0].update(path="../escape.png")),
        ):
            with self.subTest(reject=label):
                src = self.root / f"bad_{label}"
                src.mkdir(parents=True, exist_ok=True)
                report = {
                    "schema": ve.SCHEMA_VERSION,
                    "gate": ve.GATE_NAME,
                    "status": "fail",
                    "exit_code": 1,
                    "head": self.HEAD,
                    "head_after": self.HEAD,
                    "shots": [{
                        "name": "missing",
                        "path": "frames/missing.png",
                        "status": "fail",
                        "bytes": 0,
                        "sha256": None,
                        "errors": ["failed"],
                    }],
                    "errors": [],
                }
                mutate(report)
                (src / ve.REPORT_NAME).write_text(json.dumps(report), encoding="utf-8")
                with self.assertRaises(privacy.Unsafe):
                    ve.sanitize_bundle(src, self.root / f"bad_out_{label}")

        # 3. Symlink at missing failed frame path must be rejected.
        src_sym = self.root / "bad_symlink"
        (src_sym / "frames").mkdir(parents=True, exist_ok=True)
        outside = self.root / "outside_red.png"
        outside.write_bytes(good_png(64, 64))
        (src_sym / "frames" / "missing.png").symlink_to(outside)
        (src_sym / ve.REPORT_NAME).write_text(json.dumps({
            "schema": ve.SCHEMA_VERSION,
            "gate": ve.GATE_NAME,
            "status": "fail",
            "exit_code": 1,
            "head": self.HEAD,
            "head_after": self.HEAD,
            "shots": [{"name": "missing", "path": "frames/missing.png", "status": "fail", "bytes": 0, "sha256": None}],
            "errors": [],
        }), encoding="utf-8")
        with self.assertRaises(privacy.Unsafe):
            ve.sanitize_bundle(src_sym, self.root / "bad_out_symlink")

    def test_detect_graphics_environment_darwin_without_getuid(self):
        orig_getuid = getattr(ve.os, "getuid", None)
        if orig_getuid is None:
            info = ve.detect_graphics_environment(
                env={},
                platform_name="darwin",
                probe=lambda argv: (0, json.dumps({"SPDisplaysDataType": [{"spdisplays_model": "Apple M4 Pro"}]})),
            )
            self.assertFalse(info["has_display"])
            self.assertTrue(info["headless"])
            return
        delattr(ve.os, "getuid")
        try:
            info = ve.detect_graphics_environment(
                env={},
                platform_name="darwin",
                probe=lambda argv: (0, json.dumps({"SPDisplaysDataType": [{"spdisplays_model": "Apple M4 Pro"}]})),
            )
        finally:
            ve.os.getuid = orig_getuid
        self.assertFalse(info["has_display"])
        self.assertTrue(info["headless"])

    def test_verify_rejects_non_empty_errors_on_pass(self):
        cli, _ = self._fake_cli()
        self._runner(cli).run()
        report_path = self.report_dir / ve.REPORT_NAME
        base = json.loads(report_path.read_text(encoding="utf-8"))
        for bad_errors in (["capture warning"], None, "boom"):
            with self.subTest(errors=bad_errors):
                copy = json.loads(json.dumps(base))
                copy["errors"] = bad_errors
                report_path.write_text(json.dumps(copy), encoding="utf-8")
                res = ve.verify_report(self.report_dir, expected_head=self.HEAD)
                self.assertFalse(res["ok"])
                self.assertTrue(any("errors" in e for e in res["errors"]), res["errors"])

    def test_verify_requires_editor_log_file_on_disk_and_checks_traversal_and_symlink(self):
        cli, _ = self._fake_cli()
        self._runner(cli).run()
        report_path = self.report_dir / ve.REPORT_NAME
        log_path = self.report_dir / ve.EDITOR_LOG_NAME
        base = json.loads(report_path.read_text(encoding="utf-8"))
        saved_log = log_path.read_bytes()

        # Deleted Editor.log must fail verify.
        log_path.unlink()
        res_missing = ve.verify_report(self.report_dir, expected_head=self.HEAD)
        self.assertFalse(res_missing["ok"])
        self.assertTrue(any("Editor.log" in e for e in res_missing["errors"]), res_missing["errors"])

        # Symlink Editor.log must fail verify.
        outside_log = self.root / "outside_Editor.log"
        outside_log.write_bytes(saved_log)
        log_path.symlink_to(outside_log)
        res_sym = ve.verify_report(self.report_dir, expected_head=self.HEAD)
        self.assertFalse(res_sym["ok"])
        self.assertTrue(any("symlink" in e for e in res_sym["errors"]), res_sym["errors"])

        # Traversal in editor_log.path must fail verify.
        log_path.unlink()
        log_path.write_bytes(saved_log)
        copy = json.loads(json.dumps(base))
        copy["editor_log"]["path"] = "../outside_Editor.log"
        report_path.write_text(json.dumps(copy), encoding="utf-8")
        res_trav = ve.verify_report(self.report_dir, expected_head=self.HEAD)
        self.assertFalse(res_trav["ok"])
        self.assertTrue(any("editor_log.path" in e for e in res_trav["errors"]), res_trav["errors"])

    def test_scan_json_privacy_catches_argv_secret_pairs_and_assigned_values(self):
        # Flag + next value pair leaks must be rejected.
        for bad_argv in (
            ["unity", "-accessToken", "SECRET_VALUE"],
            ["unity", "-hubSessionId", "HUB_SESSION_XYZ"],
            ["unity", "--password", "hunter2"],
            ["unity", "-accessToken=SECRET_VALUE"],
        ):
            with self.subTest(argv=bad_argv):
                errs = ve._scan_json_privacy({"commands": [{"argv": bad_argv}]})
                self.assertTrue(errs, f"expected privacy error for {bad_argv}")

        # Masked values must be allowed.
        for ok_argv in (
            ["unity", "-accessToken", "***"],
            ["unity", "-accessToken", "<REDACTED>"],
            ["unity", "-hubSessionId", "<redacted by unity-gate>"],
            ["unity", "-accessToken=***"],
        ):
            with self.subTest(ok_argv=ok_argv):
                errs = ve._scan_json_privacy({"commands": [{"argv": ok_argv}]})
                self.assertEqual(errs, [], f"unexpected privacy error for {ok_argv}: {errs}")

        # Generic list of strings with secret flag pair must also be caught.
        errs_generic = ve._scan_json_privacy({"args": ["-accessToken", "TOP_SECRET"]})
        self.assertTrue(errs_generic)


if __name__ == "__main__":
    unittest.main()
