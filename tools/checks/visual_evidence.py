#!/usr/bin/env python3
"""Local GPU visual evidence capture, verification, and sanitization (roadmap 1.11+.3, B6).

Authors capture frames locally on their own machine inside a graphical session with a real GPU
and attach the sanitized report and PNG frames to the PR. Personal machines are never registered
as self-hosted CI runners (CI-LOCAL, ADR-020).

Subcommands:
    capture   Open Unity with graphics (no -nographics), capture shots via Unity CLI, verify GPU
              initialization and PNG integrity/content, close the launched editor, write report.
    verify    Validate an existing visual-evidence.json report and its frame PNGs (no Unity/GPU
              required; usable in review and hosted checks).
    sanitize  Copy a report directory to a clean, shareable location outside the source, stripping
              local paths, usernames, hostnames, emails, Hub tokens, and secrets.

Exit codes (matches tools/checks/unity_gate.py):
    0  pass         all required shots captured/verified on a real GPU with a clean HEAD
    1  fail         bad/black/uniform/magenta/missing/corrupt frame, invalid report, privacy leak,
                    blocked/skipped status passed to verify, or capture error
    2  usage        bad arguments
    3  blocked      no GPU, no graphical session, CI runner, null/software renderer, missing CLI,
                    missing editor version, dirty tree, open editor, lock/slot contention
    4  needs-human  Unity modal dialog / login / licence error (exit 3, 4, 18, OPEN_BLOCKED_BY_DIALOG*)

Stdlib only. Works on macOS, Linux and Windows (Python 3.9+ and 3.12+).
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import dataclasses
import datetime as dt
import getpass
import hashlib
import json
import math
import os
import platform
import re
import shutil
import socket
import struct
import subprocess
import time
import zlib
from pathlib import Path
from typing import Callable

TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from checks import unity_gate  # noqa: E402
from checks import unity_proof_privacy as privacy  # noqa: E402
from checks.common import machine_label, sha256_bytes  # noqa: E402
from checks.no_secrets import PATTERNS  # noqa: E402

SCHEMA_VERSION = 1
GATE_NAME = "visual-evidence"
REPORT_NAME = "visual-evidence.json"
FRAMES_DIR = "frames"
EDITOR_LOG_NAME = "Editor.log"

EXIT = dict(unity_gate.EXIT)
CAPTURE_TIMEOUT = 120
EVAL_TIMEOUT = 120
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SHOT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
SAFE_ASSET_PATH_RE = re.compile(r"^Assets/[A-Za-z0-9_./ -]+\.unity$")
NON_PASS_STATUSES = {"blocked", "skipped", "needs-human", "fail", "usage"}
CI_ENV_VARS = ("CI", "GITHUB_ACTIONS", "TF_BUILD", "BUILDKITE", "GITLAB_CI", "CIRCLECI")
SOFTWARE_RENDERER_RE = re.compile(
    r"\b(?:null\s+device|llvmpipe|softpipe|swiftshader|software\s+renderer|"
    r"microsoft\s+basic\s+render\s+driver|warp|lavapipe)\b",
    re.I,
)
# Unity Editor.log graphics initialization lines across Metal / D3D / Vulkan / OpenGL.
GRAPHICS_DEVICE_RE = re.compile(
    r"(?:GfxDevice:\s*creating\s+device\s+client.*?\n)?Renderer:\s*([^\r\n]+)"
    r"|Direct3D:\s*Renderer:\s*([^\r\n]+)"
    r"|Initializing\s+Metal\s+device\s+caps:\s*([^\r\n]+)"
    r"|Vulkan\s+API\s+version[^\r\n]*?device(?:\s+name)?[:\s]+([^\r\n]+)"
    r"|Forcing\s+GfxDevice:\s*(Null)",
    re.I,
)
GRAPHICS_API_RE = re.compile(
    r"\b(Metal|Direct3D\s*1[12]|D3D1[12]|Vulkan|OpenGL(?:\s*Core|\s*ES)?)\b",
    re.I,
)
PRESERVE_REL_PATH_KEYS = {"path", "scene", "editor_log_path"}
# Keep factual fields immutable during sanitization.
VISUAL_FACTS = {
    "schema",
    "gate",
    "status",
    "exit_code",
    "head",
    "head_after",
    "dirty",
    "dirty_after",
    "bytes",
    "sha256",
    "width",
    "height",
    "ci",
    "headless",
    "gpu_detected",
    "has_display",
}
DEFAULT_MIN_WIDTH = 64
DEFAULT_MIN_HEIGHT = 64
DEFAULT_MIN_MEAN_LUMA = 1.0
DEFAULT_MIN_STDDEV_LUMA = 1.0
DEFAULT_MAX_BLACK_RATIO = 0.995
DEFAULT_MAX_MAGENTA_RATIO = 0.05
DEFAULT_BLACK_LUMA_CUTOFF = 8.0
MAX_PNG_BYTES = 100 * 1024 * 1024
MAX_PNG_PIXELS = 32 * 1024 * 1024


@dataclasses.dataclass
class ShotSpec:
    name: str
    camera: str | None = None
    scene: str | None = None
    width: int = 1280
    height: int = 720
    required: bool = True

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "camera": self.camera,
            "scene": self.scene,
            "width": self.width,
            "height": self.height,
            "required": self.required,
        }


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_ci_env(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return any(str(source.get(key, "")).strip().lower() not in ("", "0", "false", "no") for key in CI_ENV_VARS)


def parse_shot_spec(raw: str) -> ShotSpec:
    """Parse NAME[:CAMERA[:SCENE[:WxH]]] into a validated ShotSpec."""
    parts = raw.split(":")
    if len(parts) > 4:
        raise ValueError(f"invalid shot spec {raw!r}; expected name[:camera[:scene[:WxH]]]")
    name = parts[0].strip()
    if not SHOT_NAME_RE.fullmatch(name):
        raise ValueError(f"invalid shot name {name!r}; use [A-Za-z0-9][A-Za-z0-9_.-]{{0,63}}")
    camera = parts[1].strip() or None if len(parts) >= 2 else None
    scene = parts[2].strip() or None if len(parts) >= 3 else None
    width, height = 1280, 720
    if len(parts) >= 4 and parts[3].strip():
        dim = parts[3].strip().lower()
        if "x" not in dim:
            raise ValueError(f"invalid dimensions {parts[3]!r}; expected WxH")
        w_s, h_s = dim.split("x", 1)
        if not (w_s.isdigit() and h_s.isdigit()):
            raise ValueError(f"invalid dimensions {parts[3]!r}; expected positive integers WxH")
        width, height = int(w_s), int(h_s)
        if width <= 0 or height <= 0:
            raise ValueError(f"invalid dimensions {parts[3]!r}; must be > 0")
    if scene is not None and not SAFE_ASSET_PATH_RE.fullmatch(scene):
        raise ValueError(f"invalid scene path {scene!r}; expected Assets/.../*.unity")
    if camera is not None and not re.fullmatch(r"[A-Za-z0-9 _.-]{1,64}", camera):
        raise ValueError(f"invalid camera name {camera!r}")
    return ShotSpec(name=name, camera=camera, scene=scene, width=width, height=height, required=True)


def safe_rel_frame_path(rel_path: str) -> str | None:
    """Validate that a frame path is a safe relative POSIX path under report_dir."""
    if not isinstance(rel_path, str) or not rel_path:
        return None
    if rel_path.startswith("/") or rel_path.startswith("\\") or "\\" in rel_path:
        return None
    if re.match(r"^[A-Za-z]:", rel_path):
        return None
    parts = rel_path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    if not rel_path.lower().endswith(".png"):
        return None
    return rel_path


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter_scanlines(raw: bytes, width: int, height: int, bpp: int) -> list[bytes]:
    stride = width * bpp
    expected = height * (1 + stride)
    if len(raw) != expected:
        raise ValueError(f"unexpected decompressed PNG size: got {len(raw)}, expected {expected}")
    rows: list[bytes] = []
    prev = bytearray(stride)
    pos = 0
    for _ in range(height):
        ftype = raw[pos]
        pos += 1
        row = bytearray(raw[pos:pos + stride])
        pos += stride
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(left, up, up_left)) & 0xFF
        else:
            raise ValueError(f"unsupported PNG filter type: {ftype}")
        rows.append(bytes(row))
        prev = row
    return rows


def decode_png_info(data: bytes) -> dict:
    """Decode an 8-bit non-interlaced PNG (color types 0, 2, 4, 6) using stdlib only."""
    if len(data) > MAX_PNG_BYTES:
        raise ValueError(f"PNG exceeds max size {MAX_PNG_BYTES} bytes")
    if len(data) < 8 or data[:8] != PNG_SIGNATURE:
        raise ValueError("invalid PNG signature")
    pos = 8
    ihdr = None
    idat_parts: list[bytes] = []
    saw_iend = False
    while pos < len(data):
        if pos + 12 > len(data):
            raise ValueError("truncated PNG chunk header")
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk_start = pos + 8
        chunk_end = chunk_start + length
        if chunk_end + 4 > len(data):
            raise ValueError(f"truncated PNG chunk {ctype!r}")
        payload = data[chunk_start:chunk_end]
        stored_crc = struct.unpack(">I", data[chunk_end:chunk_end + 4])[0]
        computed_crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        if stored_crc != computed_crc:
            raise ValueError(f"CRC mismatch in PNG chunk {ctype!r}")
        pos = chunk_end + 4
        if ctype == b"IHDR":
            if ihdr is not None or length != 13:
                raise ValueError("invalid IHDR chunk")
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", payload)
            if width <= 0 or height <= 0:
                raise ValueError(f"invalid PNG dimensions: {width}x{height}")
            if width * height > MAX_PNG_PIXELS:
                raise ValueError(f"PNG pixel count exceeds limit: {width}x{height}")
            if comp != 0 or filt != 0:
                raise ValueError("unsupported PNG compression/filter method")
            if interlace != 0:
                raise ValueError("interlaced PNGs are not supported")
            if bit_depth != 8 or color_type not in (0, 2, 4, 6):
                raise ValueError(f"unsupported PNG format: bit_depth={bit_depth}, color_type={color_type}")
            ihdr = (width, height, bit_depth, color_type)
        elif ctype == b"IDAT":
            if ihdr is None:
                raise ValueError("IDAT before IHDR")
            idat_parts.append(payload)
        elif ctype == b"IEND":
            if length != 0:
                raise ValueError("invalid IEND chunk")
            saw_iend = True
            break
    if ihdr is None:
        raise ValueError("missing IHDR chunk")
    if not idat_parts:
        raise ValueError("missing IDAT chunk")
    if not saw_iend:
        raise ValueError("missing IEND chunk")
    if pos != len(data):
        raise ValueError("trailing bytes after IEND chunk")

    width, height, _, color_type = ihdr
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    decompressor = zlib.decompressobj()
    raw = decompressor.decompress(b"".join(idat_parts), height * (1 + width * bpp) + 1)
    if not decompressor.eof or decompressor.unconsumed_tail:
        raise ValueError("corrupt or oversized compressed PNG data")
    rows = _unfilter_scanlines(raw, width, height, bpp)
    return {"width": width, "height": height, "color_type": color_type, "bpp": bpp, "rows": rows}


def compute_image_stats(info: dict, *, sample_target: int = 16384) -> dict:
    """Compute luminance mean, stddev, near-black ratio, and Unity missing-shader magenta ratio."""
    width = info["width"]
    height = info["height"]
    color_type = info["color_type"]
    bpp = info["bpp"]
    rows = info["rows"]
    total_pixels = width * height
    step_y = max(1, int(math.sqrt(max(1.0, total_pixels / max(1, sample_target)))))
    step_x = step_y

    count = 0
    luma_sum = 0.0
    luma_sq_sum = 0.0
    black_count = 0
    magenta_count = 0
    min_luma = 255.0
    max_luma = 0.0

    for y in range(0, height, step_y):
        row = rows[y]
        for x in range(0, width, step_x):
            off = x * bpp
            if color_type in (2, 6):
                r, g, b = row[off], row[off + 1], row[off + 2]
            else:
                r = g = b = row[off]
            luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
            luma_sum += luma
            luma_sq_sum += luma * luma
            if luma < min_luma:
                min_luma = luma
            if luma > max_luma:
                max_luma = luma
            if luma <= DEFAULT_BLACK_LUMA_CUTOFF:
                black_count += 1
            if r >= 220 and g <= 40 and b >= 220:
                magenta_count += 1
            count += 1

    mean = luma_sum / count if count else 0.0
    var = max(0.0, (luma_sq_sum / count) - (mean * mean)) if count else 0.0
    return {
        "sampled_pixels": count,
        "mean_luma": round(mean, 3),
        "stddev_luma": round(math.sqrt(var), 3),
        "min_luma": round(min_luma, 3),
        "max_luma": round(max_luma, 3),
        "black_ratio": round(black_count / count if count else 1.0, 6),
        "magenta_ratio": round(magenta_count / count if count else 0.0, 6),
    }


def inspect_png_file(
    path: Path,
    *,
    expected_width: int | None = None,
    expected_height: int | None = None,
    min_width: int = DEFAULT_MIN_WIDTH,
    min_height: int = DEFAULT_MIN_HEIGHT,
    min_mean_luma: float = DEFAULT_MIN_MEAN_LUMA,
    min_stddev_luma: float = DEFAULT_MIN_STDDEV_LUMA,
    max_black_ratio: float = DEFAULT_MAX_BLACK_RATIO,
    max_magenta_ratio: float = DEFAULT_MAX_MAGENTA_RATIO,
) -> dict:
    """Validate a PNG frame on disk and return metadata, pixel stats, and errors."""
    errors: list[str] = []
    if path.is_symlink():
        return {"ok": False, "errors": ["frame path must not be a symlink"]}
    if not path.is_file():
        return {"ok": False, "errors": ["frame file is missing"]}
    data = path.read_bytes()
    if not data:
        return {"ok": False, "bytes": 0, "sha256": sha256_bytes(data), "errors": ["frame file is empty"]}
    digest = sha256_bytes(data)
    try:
        info = decode_png_info(data)
    except ValueError as exc:
        return {"ok": False, "bytes": len(data), "sha256": digest, "errors": [f"invalid PNG: {exc}"]}

    stats = compute_image_stats(info)
    width, height = info["width"], info["height"]
    if width < min_width or height < min_height:
        errors.append(f"frame too small: {width}x{height} < {min_width}x{min_height}")
    if expected_width is not None and width != expected_width:
        errors.append(f"unexpected width: {width} != {expected_width}")
    if expected_height is not None and height != expected_height:
        errors.append(f"unexpected height: {height} != {expected_height}")
    if stats["black_ratio"] >= max_black_ratio or stats["mean_luma"] <= min_mean_luma:
        errors.append(
            f"frame appears blank/black (mean_luma={stats['mean_luma']}, black_ratio={stats['black_ratio']})"
        )
    if stats["stddev_luma"] <= min_stddev_luma:
        errors.append(
            f"frame appears uniform/flat (stddev_luma={stats['stddev_luma']}, "
            f"min_luma={stats['min_luma']}, max_luma={stats['max_luma']})"
        )
    if stats["magenta_ratio"] > max_magenta_ratio:
        errors.append(
            f"frame contains excess magenta/missing-shader pixels (magenta_ratio={stats['magenta_ratio']})"
        )
    return {
        "ok": not errors,
        "width": width,
        "height": height,
        "bytes": len(data),
        "sha256": digest,
        "stats": stats,
        "errors": errors,
    }


def is_software_renderer(device: str | None) -> bool:
    if not device or not device.strip():
        return True
    return bool(SOFTWARE_RENDERER_RE.search(device))


def parse_editor_graphics(log_text: str) -> dict:
    """Extract graphics API and device from a Unity Editor.log."""
    device = None
    api = None
    for match in GRAPHICS_DEVICE_RE.finditer(log_text):
        found = next((g for g in match.groups() if g), None)
        if found:
            device = found.strip()
            break
    api_match = GRAPHICS_API_RE.search(log_text)
    if api_match:
        api = api_match.group(1).strip()
    if device is None and re.search(r"-nographics\b", log_text):
        device = "Null Device (-nographics)"
    software = is_software_renderer(device) if device else None
    return {"graphics_api": api, "graphics_device": device, "is_software": software}


def _run_probe(argv: list[str], timeout: float = 15) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            text=True,
            errors="replace",
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def detect_graphics_environment(
    *,
    env: dict[str, str] | None = None,
    platform_name: str | None = None,
    probe: Callable[[list[str]], tuple[int, str]] = _run_probe,
) -> dict:
    """Detect whether the current session is a local desktop with a real GPU (never CI)."""
    source = os.environ if env is None else env
    plat = sys.platform if platform_name is None else platform_name
    ci = is_ci_env(source)
    has_display = False
    gpu_detected = False
    gpu_names: list[str] = []
    reason = None

    if ci:
        return {
            "os": plat,
            "ci": True,
            "has_display": False,
            "gpu_detected": False,
            "gpu_names": [],
            "headless": True,
            "reason": "CI environment detected; visual GPU evidence must be captured locally on the author's GPU (ADR-020)",
        }

    if plat == "darwin":
        uid = os.getuid() if hasattr(os, "getuid") else None
        if uid is None:
            has_display = False
        else:
            rc_gui, out_gui = probe(["launchctl", "print", f"gui/{uid}"])
            has_display = rc_gui == 0 and "type = login" in out_gui
        rc_gpu, out_gpu = probe(["system_profiler", "SPDisplaysDataType", "-json"])
        if rc_gpu == 0 and out_gpu.strip():
            try:
                data = json.loads(out_gpu)
                for item in data.get("SPDisplaysDataType") or []:
                    if not isinstance(item, dict):
                        continue
                    name = item.get("spdisplays_model") or item.get("_name") or ""
                    if name and not is_software_renderer(str(name)):
                        gpu_names.append(str(name))
                    if item.get("spdisplays_ndrvs"):
                        has_display = has_display and any(
                            isinstance(d, dict) and d.get("spdisplays_online") == "spdisplays_yes"
                            for d in item["spdisplays_ndrvs"]
                        )
            except ValueError:
                pass
        gpu_detected = bool(gpu_names)
        if not has_display:
            reason = "no active macOS graphical login session detected"
        elif not gpu_detected:
            reason = "no hardware GPU detected via system_profiler"
    elif plat.startswith("linux"):
        has_display = bool(source.get("DISPLAY") or source.get("WAYLAND_DISPLAY"))
        if not has_display:
            reason = "no DISPLAY or WAYLAND_DISPLAY graphical session detected"
        else:
            rc_nv, out_nv = probe(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
            if rc_nv == 0 and out_nv.strip():
                gpu_names = [line.strip() for line in out_nv.splitlines() if line.strip() and not is_software_renderer(line)]
            else:
                render_nodes = sorted(Path("/dev/dri").glob("renderD*")) if Path("/dev/dri").is_dir() else []
                if render_nodes:
                    gpu_names = [str(p.name) for p in render_nodes]
            gpu_detected = bool(gpu_names)
            if not gpu_detected:
                reason = "no hardware GPU device detected (/dev/dri/renderD* or nvidia-smi)"
    elif plat.startswith("win") or os.name == "nt":
        session = str(source.get("SESSIONNAME", "")).strip()
        has_display = bool(session) and session.lower() != "services"
        rc_gpu, out_gpu = probe(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name"]
        )
        if rc_gpu == 0 and out_gpu.strip():
            gpu_names = [
                line.strip() for line in out_gpu.splitlines()
                if line.strip() and not is_software_renderer(line)
            ]
        gpu_detected = bool(gpu_names)
        if not has_display:
            reason = "no interactive Windows desktop session (SESSIONNAME is missing or Services)"
        elif not gpu_detected:
            reason = "no hardware GPU detected via Win32_VideoController"
    else:
        reason = f"unsupported platform for graphical GPU detection: {plat}"

    return {
        "os": plat,
        "ci": False,
        "has_display": has_display,
        "gpu_detected": gpu_detected,
        "gpu_names": gpu_names,
        "headless": not has_display,
        "reason": reason,
    }


def _privacy_identity(texts: list[str], extra: list[str] | None = None) -> re.Pattern:
    host = socket.gethostname()
    names = {getpass.getuser(), Path.home().name, host, host.split(".")[0], *(extra or [])}
    for text in texts:
        names.update(account.strip() for account in privacy.HOME.findall(text))
    names.discard("")
    if not names:
        return re.compile(r"(?!x)x")
    return re.compile(
        r"(?<![^\W_])(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + r")(?![^\W_])",
        re.I,
    )


def _clean_text(text: str, identity: re.Pattern, key: str = "") -> str:
    if privacy.FIELD.fullmatch(key):
        return privacy.MASK
    value = privacy.LICENSING.sub(lambda m: m[1] + privacy.MASK, text)
    value = privacy.mask_trailing_truncated(value)
    value = privacy.mask_next_line_licensing(value)
    value = privacy.LINE_SECRET.sub(lambda m: m[1] + privacy.MASK, value)
    value = privacy.mask_secrets(value)
    value = privacy.QUOTED_PATH.sub(privacy.MASK, value)
    value = privacy.PATH.sub(privacy.MASK, value)
    value = privacy.EMAIL.sub(privacy.MASK, value)
    value = identity.sub(privacy.MASK, value)
    value = privacy.LOCAL_IP.sub(privacy.MASK, value)
    if key in VISUAL_FACTS and text != value:
        raise privacy.Unsafe(f"privacy rule conflicts with factual field {key!r}")
    return value


def _sanitize_json_value(value, identity: re.Pattern, key: str = ""):
    if privacy.FIELD.fullmatch(key):
        return privacy.MASK
    if isinstance(value, dict):
        return {k: _sanitize_json_value(v, identity, k) for k, v in value.items()}
    if isinstance(value, list):
        if key == "argv":
            result = []
            for i, item in enumerate(value):
                s = str(item)
                if i and privacy.FLAG.fullmatch(str(value[i - 1])):
                    result.append(privacy.MASK)
                elif match := privacy.ASSIGNED.fullmatch(s):
                    result.append(match[1] + privacy.MASK)
                else:
                    opt, sep, arg = s.partition("=")
                    if sep and opt.startswith("-") and privacy.PATH.match(arg):
                        result.append(_clean_text(opt, identity) + "=" + privacy.MASK)
                    else:
                        result.append(_clean_text(s, identity))
            return result
        return [_sanitize_json_value(item, identity) for item in value]
    if isinstance(value, str):
        if key in PRESERVE_REL_PATH_KEYS and (safe_rel_frame_path(value) or SAFE_ASSET_PATH_RE.fullmatch(value) or value == EDITOR_LOG_NAME):
            return value
        if privacy.PATH.match(value.lstrip()):
            if key in VISUAL_FACTS:
                raise privacy.Unsafe(f"privacy rule conflicts with factual field {key!r}")
            return privacy.MASK
        return _clean_text(value, identity, key)
    return value


def _scan_text_privacy(label: str, text: str, identity: re.Pattern | None = None) -> list[str]:
    errors: list[str] = []
    if privacy.EMAIL.search(text):
        errors.append(f"privacy: email address found in {label}")
    if privacy.HOME.search(text):
        errors.append(f"privacy: local home path found in {label}")
    if privacy.LOCAL_IP.search(text):
        errors.append(f"privacy: local IP address found in {label}")
    if privacy.licensing_residual(text):
        errors.append(f"privacy: licensing token residual found in {label}")
    if re.search(r"-(?:accessToken|hubSessionId)\s+(?!<redacted by unity-gate>|\*\*\*)\S+", text, re.I):
        errors.append(f"privacy: unredacted Unity Hub credential found in {label}")
    # Also catch raw Unity licensing values printed as bare flags followed by a token on next line.
    if re.search(r"-(?:accessToken|hubSessionId)\s*\r?\n\s*(?!<redacted by unity-gate>|\*\*\*)\S+", text, re.I):
        errors.append(f"privacy: unredacted multiline Unity Hub credential found in {label}")
    for pat_label, pattern in PATTERNS:
        if pattern.search(text):
            errors.append(f"privacy: {pat_label} pattern found in {label}")
    if identity is not None and identity.search(text):
        errors.append(f"privacy: local identity found in {label}")
    return errors


_REDACTED_VALUES = {privacy.MASK.lower(), "<redacted by unity-gate>", "<redacted>"}


def _is_redacted_value(value) -> bool:
    return isinstance(value, str) and value.strip().lower() in _REDACTED_VALUES


def _scan_json_privacy(report: dict, identity: re.Pattern | None = None) -> list[str]:
    errors: list[str] = []
    stack = [("", report)]
    while stack:
        prefix, node = stack.pop()
        if isinstance(node, dict):
            for k, v in node.items():
                path = f"{prefix}.{k}" if prefix else str(k)
                if privacy.FIELD.fullmatch(str(k)) and v not in (None, "", privacy.MASK, [], {}):
                    errors.append(f"privacy: sensitive field {path!r} must be masked")
                stack.append((path, v))
        elif isinstance(node, list):
            for i, item in enumerate(node):
                if isinstance(item, str):
                    if privacy.FLAG.fullmatch(item) and i + 1 < len(node):
                        if not _is_redacted_value(node[i + 1]):
                            errors.append(
                                f"privacy: unredacted value for secret flag {item!r} at {prefix}[{i + 1}]"
                            )
                    elif match := privacy.ASSIGNED.fullmatch(item):
                        assigned_val = item[len(match[1]):]
                        if not _is_redacted_value(assigned_val):
                            errors.append(
                                f"privacy: unredacted assigned value for secret flag at {prefix}[{i}]"
                            )
                stack.append((f"{prefix}[{i}]", item))
        elif isinstance(node, str):
            if prefix.endswith(".argv") or ".argv[" in prefix:
                pass
            if privacy.EMAIL.search(node):
                errors.append(f"privacy: email found at {prefix}")
            if privacy.HOME.search(node):
                errors.append(f"privacy: local home path found at {prefix}")
            if privacy.LOCAL_IP.search(node):
                errors.append(f"privacy: local IP found at {prefix}")
            if re.search(r"-(?:accessToken|hubSessionId)\s+(?!<redacted by unity-gate>|\*\*\*)\S+", node, re.I):
                errors.append(f"privacy: unredacted Unity Hub credential at {prefix}")
            for pat_label, pattern in PATTERNS:
                if pattern.search(node):
                    errors.append(f"privacy: {pat_label} pattern at {prefix}")
            if identity is not None and identity.search(node) and not prefix.startswith("machine"):
                errors.append(f"privacy: local identity found at {prefix}")
    return errors


def _same_path(a: str, b: Path) -> bool:
    """Compare paths across case-insensitive macOS/Windows filesystems (APFS Work vs work)."""
    try:
        pa = Path(a)
        if pa.exists() and b.exists():
            return os.path.samefile(pa, b)
    except (OSError, ValueError):
        pass
    return unity_gate.same_path(a, b)


class VisualEvidenceCapture:
    def __init__(
        self,
        *,
        repo: Path,
        project: Path,
        shots: list[ShotSpec],
        report_dir: Path | None,
        cli: unity_gate.Cli,
        env_probe: Callable[[], dict],
        slot: unity_gate.Slot | None = None,
        lock_timeout: float = unity_gate.SLOT_TIMEOUT,
        lock_dir: Path | None = None,
        allow_dirty: bool = False,
        min_mean_luma: float = DEFAULT_MIN_MEAN_LUMA,
        min_stddev_luma: float = DEFAULT_MIN_STDDEV_LUMA,
        max_black_ratio: float = DEFAULT_MAX_BLACK_RATIO,
        max_magenta_ratio: float = DEFAULT_MAX_MAGENTA_RATIO,
        distinct: bool = False,
    ) -> None:
        self.repo = repo
        self.project = project
        self.shots = shots
        self.report_dir = report_dir
        self.cli = cli
        self.env_probe = env_probe
        self.slot = slot
        self.lock_timeout = lock_timeout
        self.lock_dir = lock_dir or unity_gate.default_lock_dir()
        self.allow_dirty = allow_dirty
        self.min_mean_luma = min_mean_luma
        self.min_stddev_luma = min_stddev_luma
        self.max_black_ratio = max_black_ratio
        self.max_magenta_ratio = max_magenta_ratio
        self.distinct = distinct
        self.editor_pid: int | None = None
        self.record: dict = {}

    def _call(self, args: list[str], timeout: float, *, retry_codes: frozenset[int] = frozenset(unity_gate.RETRY_CODES)) -> tuple[str, unity_gate.CliResult]:
        attempt = 0
        while True:
            result = self.cli(args, timeout + unity_gate.CLI_MARGIN)
            self.record["commands"].append(result.record())
            verdict = unity_gate.classify(result, retry_codes=retry_codes)
            if verdict != "retry" or attempt >= unity_gate.RETRY_MAX:
                return ("fail" if verdict == "retry" else verdict), result
            attempt += 1
            ready = self.cli(
                ["status", "--until-ready", "--project-path", str(self.project),
                 "--timeout", str(unity_gate.READY_TIMEOUT), "--format", "json"],
                unity_gate.READY_TIMEOUT + unity_gate.CLI_MARGIN,
            )
            self.record["commands"].append(ready.record())
            if unity_gate.classify(ready) == "needs-human":
                return "needs-human", ready

    def _needs_human(self, step: str, result: unity_gate.CliResult) -> None:
        self.record["status"] = "needs-human"
        self.record["needs_human"] = {
            "label": "needs-human",
            "step": step,
            "reason": unity_gate.needs_human_reason(result),
            "argv": result.argv,
            "exit_code": result.code,
            "error_code": result.error_code,
        }

    def _revision_problem(self, state: dict, when: str) -> str | None:
        if not state["head"]:
            return f"{when}: unknown HEAD"
        if state["head"] != self.record["head"]:
            return f"{when}: HEAD changed from {self.record['head']} to {state['head']}"
        if not self.allow_dirty and state["dirty"] is not False:
            return f"{when}: worktree is dirty" if state["dirty"] else f"{when}: unknown worktree status"
        return None

    def _close_editor(self) -> None:
        pid, self.editor_pid = self.editor_pid, None
        if pid is None:
            return
        attempt = 0
        while True:
            status = self.cli(["status", "--project-path", str(self.project), "--format", "json"], 60 + unity_gate.CLI_MARGIN)
            self.record["commands"].append(status.record())
            if unity_gate.classify(status) == "needs-human":
                self._needs_human("close", status)
                return
            instances = unity_gate.status_instances(status)
            if instances is None:
                self.record["errors"].append("invalid Unity status output; editor was not closed")
                return
            holders = [
                i["pid"] for i in instances
                if _same_path(i.get("projectPath") or i["project"], self.project)
            ]
            if len(holders) != 1 or type(pid) is not int or pid <= 0 or holders[0] != pid:
                if holders:
                    self.record["errors"].append(
                        f"project held by pid {', '.join(map(str, holders))}, not launched pid {pid}; not closed"
                    )
                return
            verdict, closed = self._call(
                ["close", str(self.project), "--if-saved",
                 "--timeout", str(unity_gate.CLOSE_TIMEOUT), "--format", "json"],
                unity_gate.CLOSE_TIMEOUT,
                retry_codes=frozenset(),
            )
            if closed.code in unity_gate.RETRY_CODES and attempt < unity_gate.RETRY_MAX:
                attempt += 1
                ready = self.cli(
                    ["status", "--until-ready", "--project-path", str(self.project),
                     "--timeout", str(unity_gate.READY_TIMEOUT), "--format", "json"],
                    unity_gate.READY_TIMEOUT + unity_gate.CLI_MARGIN,
                )
                self.record["commands"].append(ready.record())
                if unity_gate.classify(ready) == "needs-human":
                    self._needs_human("close", ready)
                    return
                continue
            if verdict == "needs-human":
                self._needs_human("close", closed)
            elif verdict != "ok":
                self.record["errors"].append(
                    f"unity close --if-saved failed (exit {closed.code}, {closed.error_code})"
                )
            return

    def _preflight(self, env_info: dict) -> tuple[str, str] | None:
        if env_info.get("ci"):
            return "blocked", env_info.get("reason") or "CI environment cannot capture local GPU evidence"
        if not env_info.get("has_display"):
            return "blocked", env_info.get("reason") or "no graphical session available"
        if not env_info.get("gpu_detected"):
            return "blocked", env_info.get("reason") or "no hardware GPU detected"
        if not (self.project / "ProjectSettings" / "ProjectVersion.txt").is_file():
            return "blocked", f"no Unity project at {self.project}"
        verdict, version = self._call(["version", "--format", "json"], 60, retry_codes=frozenset())
        if version.code != 0:
            return "blocked", f"Unity CLI unavailable (exit {version.code})"
        self.record["environment"]["unity_cli"] = ((version.payload or {}).get("data") or {}).get("version")
        wanted = unity_gate.project_editor_version(self.project)
        self.record["environment"]["editor_version"] = wanted
        verdict, editors = self._call(["editors", "--installed", "--format", "json"], 60, retry_codes=frozenset())
        if verdict == "needs-human":
            return "needs-human", unity_gate.needs_human_reason(editors)
        items = ((editors.payload or {}).get("data") or {}).get("items") or []
        if verdict != "ok" or wanted not in {i.get("version") for i in items if isinstance(i, dict)}:
            return "blocked", f"Unity editor {wanted} is not installed"
        verdict, status = self._call(["status", "--project-path", str(self.project), "--format", "json"], 60, retry_codes=frozenset())
        if verdict == "needs-human":
            return "needs-human", unity_gate.needs_human_reason(status)
        instances = unity_gate.status_instances(status)
        if instances is None:
            return "fail", "invalid Unity status output"
        open_here = [
            i for i in instances
            if _same_path(str(i.get("projectPath") or i.get("project") or ""), self.project)
        ]
        if open_here:
            pids = ", ".join(str(i.get("pid")) for i in open_here)
            return "blocked", f"project already open in another editor (pid {pids})"
        return None

    def run(self) -> dict:
        initial = unity_gate.repo_state(self.repo)
        if self.report_dir is None:
            self.report_dir = (self.repo / "Reports" / "runs" / (initial["head"] or "nogit") / "visual").resolve()
        started = time.monotonic()
        self.record = {
            "schema": SCHEMA_VERSION,
            "gate": GATE_NAME,
            "status": None,
            "exit_code": None,
            **initial,
            "head_after": None,
            "dirty_after": None,
            "machine": machine_label(),
            "report_dir": str(self.report_dir),
            "project": str(self.project),
            "started_utc": utc_now(),
            "finished_utc": None,
            "duration_s": None,
            "environment": {
                "os": sys.platform,
                "ci": is_ci_env(),
                "has_display": False,
                "gpu_detected": False,
                "gpu_names": [],
                "headless": True,
                "graphics_api": None,
                "graphics_device": None,
                "unity_cli": None,
                "editor_version": None,
            },
            "thresholds": {
                "min_mean_luma": self.min_mean_luma,
                "min_stddev_luma": self.min_stddev_luma,
                "max_black_ratio": self.max_black_ratio,
                "max_magenta_ratio": self.max_magenta_ratio,
                "distinct": self.distinct,
            },
            "required_shots": [s.to_dict() for s in self.shots],
            "shots": [],
            "skipped": False,
            "editor_log": {"path": None, "project_verified": False, "graphics_device": None},
            "changed_by_unity": [],
            "blocked": None,
            "needs_human": None,
            "errors": [],
            "commands": [],
            "privacy": {"sanitized": False},
        }
        locks = [
            unity_gate.PathLock(self.project, self.lock_dir),
            unity_gate.PathLock(self.report_dir, self.lock_dir),
        ]
        busy = unity_gate.acquire_locks(locks, self.lock_timeout)
        if busy is not None:
            self.record.update(
                status="blocked",
                blocked=busy,
                report_written=False,
                finished_utc=utc_now(),
                duration_s=round(time.monotonic() - started, 3),
                exit_code=EXIT["blocked"],
            )
            return self.record
        try:
            return self._run_locked(started)
        finally:
            for lock in reversed(locks):
                lock.release()

    def _run_locked(self, started: float) -> dict:
        assert self.report_dir is not None
        self.report_dir.mkdir(parents=True, exist_ok=True)
        frames_dir = self.report_dir / FRAMES_DIR
        frames_dir.mkdir(parents=True, exist_ok=True)
        changes_before = unity_gate.project_changes(self.repo, self.project)
        log = self.report_dir / EDITOR_LOG_NAME
        temp_capture_dir = self.project / "Temp" / f"visual-evidence-{os.getpid()}"
        try:
            rev_problem = self._revision_problem(self.record, "at start")
            if rev_problem:
                self.record.update(status="blocked", blocked=rev_problem)
                return self.record
            env_info = self.env_probe()
            self.record["environment"].update(
                {
                    "os": env_info.get("os", sys.platform),
                    "ci": bool(env_info.get("ci", False)),
                    "has_display": bool(env_info.get("has_display", False)),
                    "gpu_detected": bool(env_info.get("gpu_detected", False)),
                    "gpu_names": list(env_info.get("gpu_names") or []),
                    "headless": bool(env_info.get("headless", not env_info.get("has_display", False))),
                }
            )
            blocked = self._preflight(env_info)
            if blocked is None and self.slot is not None:
                ok, msg = self.slot.acquire()
                self.record["slot"] = msg
                if not ok:
                    blocked = ("blocked", msg)
            if blocked is not None:
                st, reason = blocked
                self.record["status"] = st
                if st == "needs-human":
                    self.record["needs_human"] = {"label": "needs-human", "step": "preflight", "reason": reason}
                else:
                    self.record["blocked"] = reason
                return self.record
            self._capture_shots(frames_dir, temp_capture_dir, log)
        finally:
            shutil.rmtree(temp_capture_dir, ignore_errors=True)
            if self.slot is not None:
                self.slot.release()
            self.record["changed_by_unity"] = sorted(unity_gate.project_changes(self.repo, self.project) - changes_before)
            final = unity_gate.repo_state(self.repo)
            self.record["head_after"] = final["head"]
            self.record["dirty_after"] = final["dirty"]
            if self.record["status"] == "pass":
                if final["head"] != self.record["head"]:
                    self.record.update(status="blocked", blocked=f"at completion: HEAD changed from {self.record['head']} to {final['head']}")
            self.record["finished_utc"] = utc_now()
            self.record["duration_s"] = round(time.monotonic() - started, 3)
            self.record["exit_code"] = EXIT[self.record["status"] or "fail"]
            self.record["report_written"] = True
            (self.report_dir / REPORT_NAME).write_text(
                json.dumps(self.record, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        return self.record

    def _capture_shots(self, frames_dir: Path, temp_capture_dir: Path, log: Path) -> None:
        project = str(self.project)
        log.unlink(missing_ok=True)
        # Never pass -nographics here: GPU visual evidence requires graphics rendering.
        verdict, opened = self._call(
            ["open", project, "--batchmode", "--until-ready",
             "--timeout", str(unity_gate.OPEN_TIMEOUT),
             "--args", f"-logFile {unity_gate.quote_arg(str(log))}",
             "--format", "json"],
            unity_gate.OPEN_TIMEOUT,
            retry_codes=frozenset(),
        )
        opened_data = (opened.payload or {}).get("data") or {}
        if opened_data.get("alreadyOpen"):
            self.record.update(status="blocked", blocked=f"project opened by another editor (pid {opened_data.get('pid')})")
            return
        if isinstance(opened_data.get("launchedPid"), int):
            self.editor_pid = opened_data["launchedPid"]
        if verdict == "needs-human":
            self._needs_human("open", opened)
            return
        try:
            if verdict != "ok":
                self.record["status"] = "fail"
                self.record["errors"].append(f"unity open failed (exit {opened.code}, {opened.error_code})")
                return
            temp_capture_dir.mkdir(parents=True, exist_ok=True)
            current_scene = None
            for shot in self.shots:
                shot_rec = {
                    "name": shot.name,
                    "path": f"{FRAMES_DIR}/{shot.name}.png",
                    "scene": shot.scene,
                    "camera": shot.camera,
                    "expected_width": shot.width,
                    "expected_height": shot.height,
                    "width": None,
                    "height": None,
                    "bytes": 0,
                    "sha256": None,
                    "stats": None,
                    "status": "fail",
                    "errors": [],
                }
                self.record["shots"].append(shot_rec)
                if shot.scene and shot.scene != current_scene:
                    code = (
                        f'UnityEditor.SceneManagement.EditorSceneManager.OpenScene("{shot.scene}", '
                        'UnityEditor.SceneManagement.OpenSceneMode.Single); return "opened";'
                    )
                    ev_verdict, ev_res = self._call(
                        ["command", "script", "eval", code, "--project-path", project, "--format", "json"],
                        EVAL_TIMEOUT,
                    )
                    if ev_verdict == "needs-human":
                        self._needs_human(f"scene:{shot.name}", ev_res)
                        return
                    if ev_verdict != "ok":
                        shot_rec["errors"].append(
                            f"failed to open scene {shot.scene} (exit {ev_res.code}, {ev_res.error_code})"
                        )
                        continue
                    current_scene = shot.scene

                rel_temp = f"Temp/{temp_capture_dir.name}/{shot.name}.png"
                abs_temp = self.project / rel_temp
                abs_temp.unlink(missing_ok=True)
                cap_args = [
                    "command", "capture", "game_view",
                    "--project-path", project,
                    "--format", "json",
                    "--",
                    "--source", "camera",
                    "--output-path", rel_temp,
                    "--width", str(shot.width),
                    "--height", str(shot.height),
                ]
                if shot.camera:
                    cap_args.extend(["--camera", shot.camera])
                cap_verdict, cap_res = self._call(cap_args, CAPTURE_TIMEOUT)
                if cap_verdict == "needs-human":
                    self._needs_human(f"capture:{shot.name}", cap_res)
                    return
                if cap_verdict != "ok":
                    shot_rec["errors"].append(
                        f"capture failed (exit {cap_res.code}, {cap_res.error_code}): "
                        + "; ".join(cap_res.error_messages)
                    )
                    continue
                cap_data = (cap_res.payload or {}).get("data") or {}
                if isinstance(cap_data.get("source"), str):
                    shot_rec["source"] = cap_data["source"]
                saved_path_raw = cap_data.get("savedPath")
                src_file = Path(saved_path_raw) if isinstance(saved_path_raw, str) and saved_path_raw else abs_temp
                if not src_file.is_file():
                    shot_rec["errors"].append("Unity capture reported success but PNG file was not written")
                    continue
                dest_file = frames_dir / f"{shot.name}.png"
                dest_file.unlink(missing_ok=True)
                shutil.move(str(src_file), str(dest_file))

                insp = inspect_png_file(
                    dest_file,
                    expected_width=shot.width,
                    expected_height=shot.height,
                    min_mean_luma=self.min_mean_luma,
                    min_stddev_luma=self.min_stddev_luma,
                    max_black_ratio=self.max_black_ratio,
                    max_magenta_ratio=self.max_magenta_ratio,
                )
                shot_rec.update(
                    width=insp.get("width"),
                    height=insp.get("height"),
                    bytes=insp.get("bytes", 0),
                    sha256=insp.get("sha256"),
                    stats=insp.get("stats"),
                    errors=insp.get("errors", []),
                    status="pass" if insp["ok"] else "fail",
                )
        finally:
            if self.record.get("status") != "needs-human":
                self._close_editor()
            self._check_editor_log(log)

        if self.record.get("status") == "needs-human":
            return
        gfx_device = self.record["editor_log"].get("graphics_device")
        if self.record["editor_log"].get("project_verified") and gfx_device and is_software_renderer(gfx_device):
            self.record["status"] = "blocked"
            self.record["blocked"] = f"Unity used non-GPU/software renderer: {gfx_device}"
            return
        if self.record["editor_log"].get("project_verified") is False:
            self.record["status"] = "fail"
            self.record["errors"].append("Editor.log is missing, unreadable, or does not confirm this project")
            return
        if not gfx_device:
            self.record["status"] = "blocked"
            self.record["blocked"] = "Editor.log did not confirm a hardware graphics device"
            return

        if self.distinct and len(self.record["shots"]) > 1:
            seen: dict[str, str] = {}
            for shot_rec in self.record["shots"]:
                digest = shot_rec.get("sha256")
                if not digest:
                    continue
                if digest in seen:
                    msg = f"frame identical to {seen[digest]} (sha256={digest})"
                    shot_rec["errors"].append(msg)
                    shot_rec["status"] = "fail"
                else:
                    seen[digest] = shot_rec["name"]

        if (
            self.record["errors"]
            or len(self.record["shots"]) != len(self.shots)
            or any(s["status"] != "pass" for s in self.record["shots"])
        ):
            self.record["status"] = "fail"
        else:
            self.record["status"] = "pass"

    def _check_editor_log(self, log: Path) -> None:
        if not log.is_file():
            self.record["editor_log"] = {"path": None, "project_verified": False, "graphics_device": None}
            return
        if not unity_gate.redact_log(log):
            log.unlink(missing_ok=True)
            self.record["editor_log"] = {"path": None, "project_verified": False, "graphics_device": None}
            return
        verified = unity_gate.log_mentions_project(log, self.project)
        gfx = parse_editor_graphics(log.read_text(encoding="utf-8", errors="replace"))
        self.record["environment"]["graphics_api"] = gfx["graphics_api"]
        self.record["environment"]["graphics_device"] = gfx["graphics_device"]
        self.record["editor_log"] = {
            "path": EDITOR_LOG_NAME,
            "project_verified": verified,
            "graphics_api": gfx["graphics_api"],
            "graphics_device": gfx["graphics_device"],
        }


def verify_report(
    report_dir: Path,
    *,
    expected_head: str | None = None,
    require_clean: bool = True,
    require_shots: list[str] | None = None,
    distinct: bool = False,
    require_sanitized: bool = False,
    extra_names: list[str] | None = None,
    min_mean_luma: float = DEFAULT_MIN_MEAN_LUMA,
    min_stddev_luma: float = DEFAULT_MIN_STDDEV_LUMA,
    max_black_ratio: float = DEFAULT_MAX_BLACK_RATIO,
    max_magenta_ratio: float = DEFAULT_MAX_MAGENTA_RATIO,
) -> dict:
    """Verify a visual-evidence.json report directory strictly; blocked/skipped never PASS."""
    errors: list[str] = []
    report_path = report_dir / REPORT_NAME
    if report_path.is_symlink() or not report_path.is_file():
        return {"ok": False, "status": "fail", "exit_code": EXIT["fail"], "errors": [f"missing report {REPORT_NAME}"]}
    try:
        raw_report = report_path.read_text(encoding="utf-8-sig")
        report = json.loads(raw_report)
    except (OSError, ValueError) as exc:
        return {"ok": False, "status": "fail", "exit_code": EXIT["fail"], "errors": [f"invalid report JSON: {exc}"]}
    if not isinstance(report, dict):
        return {"ok": False, "status": "fail", "exit_code": EXIT["fail"], "errors": ["report must be a JSON object"]}

    if report.get("schema") != SCHEMA_VERSION or report.get("gate") != GATE_NAME:
        errors.append("report schema/gate mismatch (expected schema=1, gate='visual-evidence')")
    status = report.get("status")
    exit_code = report.get("exit_code")
    if status != "pass":
        errors.append(f"report status is {status!r}; blocked/skipped/needs-human/fail are not PASS")
    if exit_code != 0:
        errors.append(f"report exit_code is {exit_code!r}; expected 0")
    if report.get("skipped") not in (False, None, []):
        errors.append("report indicates skipped checks/shots; skipped is not PASS")
    if report.get("blocked"):
        errors.append(f"report is blocked: {report.get('blocked')}")
    if report.get("needs_human"):
        errors.append("report requires human intervention (needs-human is not PASS)")
    report_errors = report.get("errors")
    if status == "pass" and (not isinstance(report_errors, list) or report_errors):
        errors.append(f"report errors must be an empty list for status 'pass' (got {report_errors!r})")

    head = report.get("head")
    head_after = report.get("head_after")
    if not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}", head):
        errors.append(f"invalid or missing head SHA: {head!r}")
    if head_after != head:
        errors.append(f"head_after ({head_after!r}) does not match head ({head!r})")
    if expected_head is not None and head != expected_head:
        errors.append(f"report head {head!r} does not match expected head {expected_head!r}")
    if require_clean:
        if report.get("dirty") is not False:
            errors.append(f"worktree was dirty at start (dirty={report.get('dirty')!r})")
        if report.get("dirty_after") is not False:
            errors.append(f"worktree was dirty at finish (dirty_after={report.get('dirty_after')!r})")

    env_info = report.get("environment")
    if not isinstance(env_info, dict):
        errors.append("missing environment object")
    else:
        if env_info.get("ci") is not False:
            errors.append("evidence must not come from a CI runner (environment.ci must be false)")
        if env_info.get("headless") is not False:
            errors.append("evidence must come from a graphical session (environment.headless must be false)")
        if env_info.get("has_display") is not True:
            errors.append("missing graphical session (environment.has_display must be true)")
        if env_info.get("gpu_detected") is not True:
            errors.append("no GPU detected (environment.gpu_detected must be true)")
        device = env_info.get("graphics_device")
        if is_software_renderer(device if isinstance(device, str) else None):
            errors.append(f"invalid or software graphics device: {device!r}")

    if require_sanitized and (report.get("privacy") or {}).get("sanitized") is not True:
        errors.append("report is not marked sanitized")

    shots = report.get("shots")
    required_specs = report.get("required_shots")
    if not isinstance(shots, list) or not shots:
        errors.append("report contains no captured shots")
        shots = []
    if not isinstance(required_specs, list) or not required_specs:
        errors.append("report contains no required_shots")
        required_specs = []

    required_names = {s.get("name") for s in required_specs if isinstance(s, dict) and s.get("required", True)}
    for name in require_shots or []:
        required_names.add(name)

    found_names: set[str] = set()
    digests: dict[str, str] = {}
    dir_resolved = report_dir.resolve()
    for shot in shots:
        if not isinstance(shot, dict):
            errors.append("malformed shot entry")
            continue
        name = shot.get("name")
        if not isinstance(name, str) or not SHOT_NAME_RE.fullmatch(name):
            errors.append(f"invalid shot name {name!r}")
            continue
        if name in found_names:
            errors.append(f"duplicate shot name {name!r}")
            continue
        found_names.add(name)
        if shot.get("status") != "pass":
            errors.append(f"shot {name!r} status is {shot.get('status')!r}; expected 'pass'")
        rel = safe_rel_frame_path(shot.get("path", ""))
        if rel is None:
            errors.append(f"shot {name!r} has unsafe frame path {shot.get('path')!r}")
            continue
        frame_path = report_dir / rel
        if frame_path.is_symlink():
            errors.append(f"shot {name!r} frame must not be a symlink")
            continue
        try:
            resolved_frame = frame_path.resolve(strict=True)
            resolved_frame.relative_to(dir_resolved)
        except (OSError, ValueError):
            errors.append(f"shot {name!r} frame is missing or escapes report directory: {rel}")
            continue
        insp = inspect_png_file(
            resolved_frame,
            expected_width=shot.get("expected_width"),
            expected_height=shot.get("expected_height"),
            min_mean_luma=min_mean_luma,
            min_stddev_luma=min_stddev_luma,
            max_black_ratio=max_black_ratio,
            max_magenta_ratio=max_magenta_ratio,
        )
        if not insp["ok"]:
            errors.extend(f"shot {name!r}: {err}" for err in insp["errors"])
            continue
        if shot.get("sha256") != insp["sha256"]:
            errors.append(f"shot {name!r} sha256 mismatch: report={shot.get('sha256')} actual={insp['sha256']}")
        if shot.get("bytes") != insp["bytes"]:
            errors.append(f"shot {name!r} bytes mismatch: report={shot.get('bytes')} actual={insp['bytes']}")
        if shot.get("width") != insp["width"] or shot.get("height") != insp["height"]:
            errors.append(f"shot {name!r} dimensions mismatch against PNG file")
        if distinct:
            if insp["sha256"] in digests:
                errors.append(f"shot {name!r} is identical to {digests[insp['sha256']]} (sha256={insp['sha256']})")
            else:
                digests[insp["sha256"]] = name

    missing_required = sorted(n for n in required_names if n not in found_names)
    if missing_required:
        errors.append(f"missing required shot(s): {', '.join(missing_required)}")

    editor_log = report.get("editor_log") if isinstance(report.get("editor_log"), dict) else {}
    if editor_log.get("project_verified") is not True:
        errors.append("editor_log.project_verified must be true")

    privacy_identity = _privacy_identity([raw_report], extra_names) if require_sanitized else None
    errors.extend(_scan_json_privacy(report, privacy_identity))

    log_rel_raw = editor_log.get("path")
    log_declared = editor_log.get("project_verified") is True or bool(log_rel_raw)
    if log_declared:
        if log_rel_raw is None:
            log_rel = EDITOR_LOG_NAME
        elif isinstance(log_rel_raw, str) and log_rel_raw == EDITOR_LOG_NAME:
            log_rel = log_rel_raw
        else:
            errors.append(f"editor_log.path is unsafe or unexpected: {log_rel_raw!r}")
            log_rel = None
        if log_rel is not None:
            log_path = report_dir / log_rel
            if log_path.is_symlink():
                errors.append(f"editor_log {log_rel} must not be a symlink")
            elif not log_path.is_file():
                errors.append(f"missing editor_log file: {log_rel}")
            else:
                try:
                    resolved_log = log_path.resolve(strict=True)
                    resolved_log.relative_to(dir_resolved)
                except (OSError, ValueError):
                    errors.append(f"editor_log escapes report directory: {log_rel}")
                else:
                    log_text = resolved_log.read_text(encoding="utf-8", errors="replace")
                    log_identity = _privacy_identity([raw_report, log_text], extra_names) if require_sanitized else None
                    errors.extend(_scan_text_privacy(EDITOR_LOG_NAME, log_text, log_identity))
    else:
        log_path = report_dir / EDITOR_LOG_NAME
        if log_path.is_file() and not log_path.is_symlink():
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
            log_identity = _privacy_identity([raw_report, log_text], extra_names) if require_sanitized else None
            errors.extend(_scan_text_privacy(EDITOR_LOG_NAME, log_text, log_identity))

    ok = not errors
    return {
        "ok": ok,
        "status": "pass" if ok else "fail",
        "exit_code": EXIT["pass"] if ok else EXIT["fail"],
        "shots_checked": len(found_names),
        "errors": errors,
    }


def sanitize_bundle(source: Path, dest: Path, *, extra_names: list[str] | None = None) -> int:
    """Create a sanitized, shareable copy of a visual evidence report outside source."""
    if not source.is_dir():
        raise privacy.Unsafe("source directory does not exist")
    target = dest.resolve()
    if dest.is_symlink() or dest.exists() or any(source.samefile(p) for p in (target, *target.parents) if p.exists()):
        raise privacy.Unsafe("destination must be a new directory outside source")
    report_path = source / REPORT_NAME
    if report_path.is_symlink() or not report_path.is_file():
        raise privacy.Unsafe(f"missing {REPORT_NAME}")
    raw_report = report_path.read_text(encoding="utf-8-sig")
    report = json.loads(raw_report)
    if not isinstance(report, dict) or report.get("schema") != SCHEMA_VERSION or report.get("gate") != GATE_NAME:
        raise privacy.Unsafe("invalid visual-evidence report")

    texts = [raw_report]
    log_path = source / EDITOR_LOG_NAME
    raw_log = None
    if log_path.exists():
        if log_path.is_symlink() or not log_path.is_file():
            raise privacy.Unsafe("unsafe Editor.log")
        raw_log = log_path.read_text(encoding="utf-8-sig", errors="replace")
        texts.append(raw_log)
    identity = _privacy_identity(texts, extra_names)

    clean_report = _sanitize_json_value(report, identity)
    clean_report["privacy"] = {"sanitized": True}
    clean_report_text = json.dumps(clean_report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if _scan_json_privacy(clean_report, identity):
        raise privacy.Unsafe("residual sensitive data in sanitized report")

    clean_log = None
    if raw_log is not None:
        clean_log = _clean_text(raw_log, identity)
        if _scan_text_privacy(EDITOR_LOG_NAME, clean_log, identity):
            raise privacy.Unsafe("residual sensitive data in sanitized Editor.log")

    frame_copies: list[tuple[str, bytes]] = []
    report_is_pass = clean_report.get("status") == "pass"
    for shot in clean_report.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        rel = safe_rel_frame_path(shot.get("path", ""))
        if rel is None:
            raise privacy.Unsafe("unsafe frame path in report")
        src_frame = source / rel
        if src_frame.is_symlink():
            raise privacy.Unsafe(f"missing or unsafe frame {rel}")
        require_frame = (
            report_is_pass
            or shot.get("status") == "pass"
            or (shot.get("bytes") or 0) > 0
            or shot.get("sha256") is not None
        )
        if not src_frame.exists():
            if require_frame:
                raise privacy.Unsafe(f"missing or unsafe frame {rel}")
            continue
        if not src_frame.is_file():
            raise privacy.Unsafe(f"missing or unsafe frame {rel}")
        frame_bytes = src_frame.read_bytes()
        frame_copies.append((rel, frame_bytes))

    dest.mkdir(mode=0o700, parents=True)
    with (dest / REPORT_NAME).open("x", encoding="utf-8") as fh:
        fh.write(clean_report_text)
    if clean_log is not None:
        with (dest / EDITOR_LOG_NAME).open("x", encoding="utf-8") as fh:
            fh.write(clean_log)
    for rel, frame_bytes in frame_copies:
        out_path = dest / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("xb") as fh:
            fh.write(frame_bytes)
    return 1 + (1 if clean_log is not None else 0) + len(frame_copies)


def _cmd_capture(args: argparse.Namespace) -> int:
    try:
        shots = [parse_shot_spec(s) for s in (args.shot or ["game_view"])]
    except ValueError as exc:
        print(f"visual_evidence.py: {exc}", file=sys.stderr)
        return EXIT["usage"]
    repo = args.repo.resolve()
    project = (args.project or repo / "game").resolve()
    report_dir = args.report_dir.resolve() if args.report_dir else None
    unity = args.unity or shutil.which("unity")
    cli = unity_gate.make_cli(unity) if unity else unity_gate.missing_cli("Unity CLI `unity` not found on PATH")
    slot = unity_gate.Slot(TOOLS / "unity_slot.py", project, args.slot_timeout) if not args.no_slot else None
    runner = VisualEvidenceCapture(
        repo=repo,
        project=project,
        shots=shots,
        report_dir=report_dir,
        cli=cli,
        env_probe=detect_graphics_environment,
        slot=slot,
        lock_timeout=args.lock_timeout,
        allow_dirty=args.allow_dirty,
        min_mean_luma=args.min_mean_luma,
        min_stddev_luma=args.min_stddev_luma,
        max_black_ratio=args.max_black_ratio,
        max_magenta_ratio=args.max_magenta_ratio,
        distinct=args.distinct,
    )
    record = runner.run()
    if args.json:
        print(json.dumps(record, indent=2, ensure_ascii=False))
    else:
        print(f"visual-evidence: {str(record['status']).upper()} (exit {record['exit_code']})")
        if record.get("blocked"):
            print(f"  blocked: {record['blocked']}")
        if record.get("needs_human"):
            print(f"  needs-human: {record['needs_human'].get('reason')}")
        for shot in record.get("shots", []):
            print(f"  [{shot['status'].upper():4}] {shot['name']} -> {shot['path']} sha256={shot.get('sha256')}")
            for err in shot.get("errors", []):
                print(f"      {err}")
        for err in record.get("errors", []):
            print(f"  error: {err}")
        print(f"  report: {record['report_dir']}/{REPORT_NAME}")
    return record["exit_code"]


def _cmd_verify(args: argparse.Namespace) -> int:
    result = verify_report(
        args.report_dir.resolve(),
        expected_head=args.expected_head,
        require_clean=not args.allow_dirty,
        require_shots=args.require_shot,
        distinct=args.distinct,
        require_sanitized=args.require_sanitized,
        extra_names=args.name,
        min_mean_luma=args.min_mean_luma,
        min_stddev_luma=args.min_stddev_luma,
        max_black_ratio=args.max_black_ratio,
        max_magenta_ratio=args.max_magenta_ratio,
    )
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"visual-evidence verify: {result['status'].upper()} (exit {result['exit_code']})")
        for err in result["errors"]:
            print(f"  error: {err}", file=sys.stderr)
    return result["exit_code"]


def _cmd_sanitize(args: argparse.Namespace) -> int:
    try:
        count = sanitize_bundle(args.source.resolve(), args.dest, extra_names=args.name)
    except (privacy.Unsafe, OSError, ValueError, TypeError) as exc:
        print(f"visual-evidence sanitize failed: {exc}", file=sys.stderr)
        return EXIT["fail"]
    print(f"visual-evidence sanitize OK ({count} files). Review manually before sharing.")
    return EXIT["pass"]


def _add_threshold_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--min-mean-luma", type=float, default=DEFAULT_MIN_MEAN_LUMA)
    parser.add_argument("--min-stddev-luma", type=float, default=DEFAULT_MIN_STDDEV_LUMA)
    parser.add_argument("--max-black-ratio", type=float, default=DEFAULT_MAX_BLACK_RATIO)
    parser.add_argument("--max-magenta-ratio", type=float, default=DEFAULT_MAX_MAGENTA_RATIO)
    parser.add_argument("--distinct", action="store_true", help="require distinct sha256 across shots")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="visual_evidence.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="capture local GPU screenshots and write visual-evidence.json")
    cap.add_argument("--repo", type=Path, default=TOOLS.parent)
    cap.add_argument("--project", type=Path)
    cap.add_argument("--report-dir", type=Path)
    cap.add_argument("--shot", action="append", help="name[:camera[:scene[:WxH]]] (repeatable)")
    cap.add_argument("--unity", help="Unity CLI binary (default: unity on PATH)")
    cap.add_argument("--slot-timeout", type=float, default=unity_gate.SLOT_TIMEOUT)
    cap.add_argument("--lock-timeout", type=float, default=unity_gate.SLOT_TIMEOUT)
    cap.add_argument("--no-slot", action="store_true")
    cap.add_argument("--allow-dirty", action="store_true", help="allow dirty worktree (for red-fixture tests only)")
    cap.add_argument("--json", action="store_true")
    _add_threshold_args(cap)

    ver = sub.add_parser("verify", help="validate visual-evidence.json and referenced PNG frames")
    ver.add_argument("report_dir", type=Path)
    ver.add_argument("--expected-head")
    ver.add_argument("--allow-dirty", action="store_true")
    ver.add_argument("--require-shot", action="append", default=[])
    ver.add_argument("--require-sanitized", action="store_true")
    ver.add_argument("--name", action="append", default=[], help="additional local name to forbid")
    ver.add_argument("--json", action="store_true")
    _add_threshold_args(ver)

    san = sub.add_parser("sanitize", help="create a sanitized shareable copy of a visual evidence directory")
    san.add_argument("source", type=Path)
    san.add_argument("dest", type=Path)
    san.add_argument("--name", action="append", default=[], help="additional local name to mask")

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return EXIT["usage"] if exc.code else 0

    if args.command == "capture":
        return _cmd_capture(args)
    if args.command == "verify":
        return _cmd_verify(args)
    if args.command == "sanitize":
        return _cmd_sanitize(args)
    return EXIT["usage"]


if __name__ == "__main__":
    sys.exit(main())
