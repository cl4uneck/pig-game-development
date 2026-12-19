#!/usr/bin/env python3
"""trailer_edl_audit.py - verify trailer ffprobe JSON against an M5 EDL scenario.

Pure Python stdlib CLI and library using exact fractions.Fraction arithmetic.

Usage:
  py -3 tools/store/trailer_edl_audit.py edl.json frames.json
        [--frame-map frame_map.json] [--timing-only]
        [--width 1920 --height 1080] [--require-audio] [--out report.json]

Exit codes:
  0  PASS         all stream, timing, CFR continuity, and boundary content checks pass
  1  FAIL         concrete mismatch (frame count, VFR, PTS gap/overlap, stream, cut shift)
  2  INCONCLUSIVE incomplete timing/content data (e.g. missing pts/duration) or usage/input error
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

VERSION = "0.1.0"
TOOL_NAME = "trailer_edl_audit"


def _no_dup_pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key!r}")
        obj[key] = value
    return obj


def loads_json_strict(text: str) -> Any:
    """Parse JSON text, rejecting duplicate object keys."""
    return json.loads(text, object_pairs_hook=_no_dup_pairs_hook)


def load_json_strict(path: str | Path) -> Any:
    """Load a JSON file, rejecting duplicate object keys."""
    with open(path, encoding="utf-8") as f:
        return json.load(f, object_pairs_hook=_no_dup_pairs_hook)


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return value


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _parse_fraction(value: Any, name: str) -> Fraction:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be a rational number or string, got {type(value).__name__}")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")
        return Fraction(str(value))
    if isinstance(value, str):
        s = value.strip()
        if not s:
            raise ValueError(f"{name} must not be empty")
        try:
            return Fraction(s)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"{name} is not a valid rational value: {value!r}") from exc
    raise ValueError(f"{name} has unsupported type {type(value).__name__}")


def _fmt_frac(value: Fraction) -> str:
    return f"{value.numerator}/{value.denominator}" if value.denominator != 1 else str(value.numerator)


@dataclass(frozen=True)
class EdlCut:
    source: str
    frame_in: int
    frame_out: int

    @property
    def frame_count(self) -> int:
        return self.frame_out - self.frame_in


@dataclass(frozen=True)
class EdlScenario:
    fps: Fraction
    cuts: tuple[EdlCut, ...]
    start_time: Fraction
    width: int | None
    height: int | None
    require_audio: bool
    source_fingerprints: dict[str, dict[int, str]]

    @property
    def total_frames(self) -> int:
        return sum(c.frame_count for c in self.cuts)

    @property
    def frame_duration(self) -> Fraction:
        return Fraction(1) / self.fps

    @property
    def total_duration(self) -> Fraction:
        return Fraction(self.total_frames) / self.fps

    def expected_frame_ref(self, output_index: int) -> tuple[str, int, str]:
        """Return (source, source_frame_index, expected_id) for an output frame index."""
        offset = 0
        for cut in self.cuts:
            if output_index < offset + cut.frame_count:
                src_idx = cut.frame_in + (output_index - offset)
                fps_map = self.source_fingerprints.get(cut.source)
                if fps_map is not None and src_idx in fps_map:
                    expected_id = fps_map[src_idx]
                else:
                    expected_id = f"{cut.source}{src_idx}"
                return cut.source, src_idx, expected_id
            offset += cut.frame_count
        raise IndexError(f"output frame index {output_index} out of range [0, {self.total_frames})")

    def boundaries(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        offset = 0
        for idx, cut in enumerate(self.cuts):
            if idx > 0:
                prev_src, prev_src_idx, prev_id = self.expected_frame_ref(offset - 1)
                curr_src, curr_src_idx, curr_id = self.expected_frame_ref(offset)
                result.append(
                    {
                        "cut_index": idx,
                        "output_frame_before": offset - 1,
                        "output_frame_at": offset,
                        "expected_pts": _fmt_frac(self.start_time + offset * self.frame_duration),
                        "expected_before_id": prev_id,
                        "expected_before_source": prev_src,
                        "expected_before_source_frame": prev_src_idx,
                        "expected_at_id": curr_id,
                        "expected_at_source": curr_src,
                        "expected_at_source_frame": curr_src_idx,
                    }
                )
            offset += cut.frame_count
        return result


def parse_edl(data: Any) -> EdlScenario:
    if not isinstance(data, dict):
        raise ValueError("EDL root must be a JSON object")
    if "fps" not in data:
        raise ValueError("EDL missing required field 'fps'")
    fps = _parse_fraction(data["fps"], "edl.fps")
    if fps <= 0:
        raise ValueError("edl.fps must be > 0")

    raw_cuts = data.get("cuts")
    if not isinstance(raw_cuts, list) or not raw_cuts:
        raise ValueError("edl.cuts must be a non-empty list")

    cuts: list[EdlCut] = []
    for idx, item in enumerate(raw_cuts):
        if not isinstance(item, dict):
            raise ValueError(f"edl.cuts[{idx}] must be an object")
        source = _require_non_empty_str(item.get("source"), f"edl.cuts[{idx}].source")
        if "in" not in item or "out" not in item:
            raise ValueError(f"edl.cuts[{idx}] must contain 'in' and 'out'")
        frame_in = _require_int(item["in"], f"edl.cuts[{idx}].in")
        frame_out = _require_int(item["out"], f"edl.cuts[{idx}].out")
        if frame_in < 0:
            raise ValueError(f"edl.cuts[{idx}].in must be >= 0")
        if frame_out <= frame_in:
            raise ValueError(f"edl.cuts[{idx}].out ({frame_out}) must be > in ({frame_in})")
        cuts.append(EdlCut(source=source, frame_in=frame_in, frame_out=frame_out))

    start_time = Fraction(0)
    if "start_time" in data and data["start_time"] is not None:
        start_time = _parse_fraction(data["start_time"], "edl.start_time")

    width: int | None = None
    height: int | None = None
    if "resolution" in data and data["resolution"] is not None:
        res = data["resolution"]
        if isinstance(res, list) and len(res) == 2:
            width = _require_int(res[0], "edl.resolution[0]")
            height = _require_int(res[1], "edl.resolution[1]")
        elif isinstance(res, dict):
            width = _require_int(res.get("width"), "edl.resolution.width")
            height = _require_int(res.get("height"), "edl.resolution.height")
        else:
            raise ValueError("edl.resolution must be [width, height] or {width, height}")
    if "width" in data and data["width"] is not None:
        width = _require_int(data["width"], "edl.width")
    if "height" in data and data["height"] is not None:
        height = _require_int(data["height"], "edl.height")
    if (width is not None and width <= 0) or (height is not None and height <= 0):
        raise ValueError("edl width and height must be > 0")

    require_audio = False
    if "require_audio" in data and data["require_audio"] is not None:
        if not isinstance(data["require_audio"], bool):
            raise ValueError("edl.require_audio must be a boolean")
        require_audio = data["require_audio"]

    source_fingerprints: dict[str, dict[int, str]] = {}
    if "source_fingerprints" in data and data["source_fingerprints"] is not None:
        raw_fp = data["source_fingerprints"]
        if not isinstance(raw_fp, dict):
            raise ValueError("edl.source_fingerprints must be an object")
        for src, mapping in raw_fp.items():
            if not isinstance(mapping, dict):
                raise ValueError(f"edl.source_fingerprints[{src!r}] must be an object")
            parsed_map: dict[int, str] = {}
            for k, v in mapping.items():
                if isinstance(k, bool):
                    raise ValueError("fingerprint frame key must not be bool")
                try:
                    frame_num = int(k)
                except ValueError as exc:
                    raise ValueError(f"fingerprint frame key {k!r} must be an integer") from exc
                parsed_map[frame_num] = _require_non_empty_str(v, f"source_fingerprints[{src!r}][{k!r}]")
            source_fingerprints[src] = parsed_map

    return EdlScenario(
        fps=fps,
        cuts=tuple(cuts),
        start_time=start_time,
        width=width,
        height=height,
        require_audio=require_audio,
        source_fingerprints=source_fingerprints,
    )


def parse_frame_map(data: Any) -> dict[int, str]:
    if isinstance(data, dict) and "frames" in data and len(data) == 1:
        data = data["frames"]
    result: dict[int, str] = {}
    if isinstance(data, list):
        for idx, item in enumerate(data):
            if item is not None:
                result[idx] = _extract_frame_id(item, f"frame_map[{idx}]")
        return result
    if isinstance(data, dict):
        for key, item in data.items():
            try:
                idx = int(key)
            except ValueError as exc:
                raise ValueError(f"frame_map key {key!r} must be an integer") from exc
            if idx < 0:
                raise ValueError(f"frame_map key {key!r} must be >= 0")
            if item is not None:
                result[idx] = _extract_frame_id(item, f"frame_map[{key!r}]")
        return result
    raise ValueError("frame_map must be a JSON object or array")


def _extract_frame_id(item: Any, name: str) -> str:
    if isinstance(item, str):
        return _require_non_empty_str(item, name)
    if isinstance(item, dict):
        if "id" in item:
            return _require_non_empty_str(item["id"], f"{name}.id")
        if "fingerprint" in item:
            return _require_non_empty_str(item["fingerprint"], f"{name}.fingerprint")
        if "source" in item and "frame" in item:
            src = _require_non_empty_str(item["source"], f"{name}.source")
            frm = _require_int(item["frame"], f"{name}.frame")
            return f"{src}{frm}"
    raise ValueError(f"{name} must be a non-empty string or {{id|fingerprint|source+frame}} object")


def _extract_frame_pts(frame: dict[str, Any], idx: int, stream_tb: Fraction | None) -> tuple[Fraction, str] | None:
    if frame.get("pts") is not None and stream_tb is not None:
        pts_int = _require_int(frame["pts"], f"frames[{idx}].pts")
        return Fraction(pts_int) * stream_tb, "pts*time_base"
    for field in ("pts_time", "best_effort_timestamp_time", "pkt_pts_time"):
        if frame.get(field) is not None:
            return _parse_fraction(frame[field], f"frames[{idx}].{field}"), field
    return None


def _extract_frame_duration(
    frame: dict[str, Any], idx: int, stream_tb: Fraction | None
) -> tuple[Fraction, str] | None:
    if frame.get("duration") is not None and stream_tb is not None:
        dur_int = _require_int(frame["duration"], f"frames[{idx}].duration")
        return Fraction(dur_int) * stream_tb, "duration*time_base"
    if frame.get("pkt_duration") is not None and stream_tb is not None:
        dur_int = _require_int(frame["pkt_duration"], f"frames[{idx}].pkt_duration")
        return Fraction(dur_int) * stream_tb, "pkt_duration*time_base"
    for field in ("duration_time", "pkt_duration_time"):
        if frame.get(field) is not None:
            return _parse_fraction(frame[field], f"frames[{idx}].{field}"), field
    return None


def audit_trailer(
    edl_data: Any,
    ffprobe_data: Any,
    frame_map_data: Any | None = None,
    *,
    expected_width: int | None = None,
    expected_height: int | None = None,
    require_audio: bool = False,
    timing_only: bool = False,
) -> dict[str, Any]:
    """Audit ffprobe JSON against an EDL scenario and optional decoded frame map.

    Returns a deterministic report dict with verdict in {"PASS", "FAIL", "INCONCLUSIVE"}.
    """
    edl = parse_edl(edl_data)
    if not isinstance(ffprobe_data, dict):
        raise ValueError("ffprobe root must be a JSON object")

    req_width = expected_width if expected_width is not None else edl.width
    req_height = expected_height if expected_height is not None else edl.height
    need_audio = require_audio or edl.require_audio
    if req_width is not None:
        _require_int(req_width, "expected_width")
        if req_width <= 0:
            raise ValueError("expected_width must be > 0")
    if req_height is not None:
        _require_int(req_height, "expected_height")
        if req_height <= 0:
            raise ValueError("expected_height must be > 0")

    frame_map = parse_frame_map(frame_map_data) if frame_map_data is not None else None

    findings: list[dict[str, Any]] = []

    def add_finding(severity: str, code: str, message: str, **details: Any) -> None:
        entry: dict[str, Any] = {"severity": severity, "code": code, "message": message}
        if details:
            entry["details"] = details
        findings.append(entry)

    # --- Streams inspection ---
    raw_streams = ffprobe_data.get("streams")
    if raw_streams is not None and not isinstance(raw_streams, list):
        raise ValueError("ffprobe.streams must be a list")

    video_streams: list[dict[str, Any]] = []
    audio_streams: list[dict[str, Any]] = []
    if raw_streams is not None:
        for s_idx, s in enumerate(raw_streams):
            if not isinstance(s, dict):
                raise ValueError(f"ffprobe.streams[{s_idx}] must be an object")
            ctype = s.get("codec_type")
            if ctype == "video" or (ctype is None and len(raw_streams) == 1):
                video_streams.append(s)
            elif ctype == "audio":
                audio_streams.append(s)

    stream_tb: Fraction | None = None
    stream_start = Fraction(0)
    stream_summary: dict[str, Any] = {
        "video_stream_count": len(video_streams),
        "audio_stream_count": len(audio_streams),
        "audio_present": len(audio_streams) > 0,
    }

    if raw_streams is None:
        add_finding("inconclusive", "missing_streams", "ffprobe output has no 'streams' list")
    elif not video_streams:
        add_finding("fail", "missing_video_stream", "no video stream found in ffprobe output")
    else:
        vs = video_streams[0]
        if vs.get("time_base") is not None:
            stream_tb = _parse_fraction(vs["time_base"], "video_stream.time_base")
            if stream_tb <= 0:
                raise ValueError("video_stream.time_base must be > 0")
            stream_summary["time_base"] = _fmt_frac(stream_tb)
        if vs.get("start_time") is not None:
            stream_start = _parse_fraction(vs["start_time"], "video_stream.start_time")
        stream_summary["start_time"] = _fmt_frac(stream_start)

        # Resolution check
        s_width = vs.get("width")
        s_height = vs.get("height")
        if s_width is not None:
            s_width = _require_int(s_width, "video_stream.width")
        if s_height is not None:
            s_height = _require_int(s_height, "video_stream.height")
        stream_summary["width"] = s_width
        stream_summary["height"] = s_height

        if (s_width is not None and s_width <= 0) or (s_height is not None and s_height <= 0):
            add_finding(
                "fail",
                "invalid_resolution",
                f"invalid video stream resolution: {s_width}x{s_height}",
                width=s_width,
                height=s_height,
            )
        if req_width is not None or req_height is not None:
            if s_width is None or s_height is None:
                add_finding(
                    "inconclusive",
                    "missing_resolution",
                    "video stream lacks width/height for resolution check",
                )
            elif (req_width is not None and s_width != req_width) or (
                req_height is not None and s_height != req_height
            ):
                add_finding(
                    "fail",
                    "resolution_mismatch",
                    f"stream resolution {s_width}x{s_height} != expected {req_width}x{req_height}",
                    actual={"width": s_width, "height": s_height},
                    expected={"width": req_width, "height": req_height},
                )

        # Stream FPS headers
        for rate_field in ("r_frame_rate", "avg_frame_rate"):
            if vs.get(rate_field) is not None:
                raw_rate = vs[rate_field]
                if raw_rate == "0/0":
                    add_finding("fail", "invalid_stream_fps", f"{rate_field} is 0/0")
                    stream_summary[rate_field] = "0/0"
                else:
                    rate = _parse_fraction(raw_rate, f"video_stream.{rate_field}")
                    stream_summary[rate_field] = _fmt_frac(rate)
                    if rate != edl.fps:
                        add_finding(
                            "fail",
                            "stream_fps_mismatch",
                            f"video stream {rate_field}={_fmt_frac(rate)} != EDL fps={_fmt_frac(edl.fps)}",
                            field=rate_field,
                            actual=_fmt_frac(rate),
                            expected=_fmt_frac(edl.fps),
                        )

    if audio_streams:
        a0 = audio_streams[0]
        stream_summary["audio"] = {
            "codec_name": a0.get("codec_name"),
            "sample_rate": a0.get("sample_rate"),
            "channels": a0.get("channels"),
        }
    if need_audio and not audio_streams:
        add_finding("fail", "missing_audio_stream", "required audio stream is missing")

    # --- Frames inspection ---
    raw_frames = ffprobe_data.get("frames")
    if raw_frames is None:
        add_finding("inconclusive", "missing_frames", "ffprobe output has no 'frames' list")
        video_frames: list[dict[str, Any]] = []
    elif not isinstance(raw_frames, list):
        raise ValueError("ffprobe.frames must be a list")
    else:
        video_frames = []
        for f_idx, fr in enumerate(raw_frames):
            if not isinstance(fr, dict):
                raise ValueError(f"ffprobe.frames[{f_idx}] must be an object")
            mtype = fr.get("media_type")
            if mtype is None or mtype == "video":
                video_frames.append(fr)

    actual_frame_count = len(video_frames)
    if raw_frames is not None and actual_frame_count != edl.total_frames:
        add_finding(
            "fail",
            "frame_count_mismatch",
            f"decoded frame count {actual_frame_count} != EDL expected {edl.total_frames}",
            actual=actual_frame_count,
            expected=edl.total_frames,
        )

    pts_list: list[Fraction] = []
    dur_list: list[Fraction] = []
    pts_sources: set[str] = set()
    dur_sources: set[str] = set()
    missing_timing = False

    for idx, fr in enumerate(video_frames):
        pts_res = _extract_frame_pts(fr, idx, stream_tb)
        dur_res = _extract_frame_duration(fr, idx, stream_tb)
        if pts_res is None:
            missing_timing = True
            add_finding(
                "inconclusive",
                "missing_pts",
                f"frame {idx} is missing pts/pts_time/best_effort_timestamp_time/pkt_pts_time",
                frame=idx,
            )
        else:
            pts_val, pts_src = pts_res
            pts_list.append(pts_val - stream_start)
            pts_sources.add(pts_src)

        if dur_res is None:
            missing_timing = True
            add_finding(
                "inconclusive",
                "missing_duration",
                f"frame {idx} is missing duration/pkt_duration/duration_time/pkt_duration_time",
                frame=idx,
            )
        else:
            dur_val, dur_src = dur_res
            dur_list.append(dur_val)
            dur_sources.add(dur_src)

    vfr_deviations: list[dict[str, Any]] = []
    continuity_errors: list[dict[str, Any]] = []
    actual_total_duration: Fraction | None = None

    if not missing_timing and video_frames:
        for idx, (pts_val, dur_val) in enumerate(zip(pts_list, dur_list)):
            if dur_val != edl.frame_duration:
                vfr_deviations.append(
                    {
                        "frame": idx,
                        "pts": _fmt_frac(pts_val),
                        "expected_duration": _fmt_frac(edl.frame_duration),
                        "actual_duration": _fmt_frac(dur_val),
                    }
                )
        if vfr_deviations:
            add_finding(
                "fail",
                "vfr_duration_mismatch",
                f"{len(vfr_deviations)} frame(s) deviate from CFR duration {_fmt_frac(edl.frame_duration)}",
                deviations=vfr_deviations,
            )

        if pts_list[0] != edl.start_time:
            add_finding(
                "fail",
                "start_pts_mismatch",
                f"first frame normalized PTS {_fmt_frac(pts_list[0])} != EDL start {_fmt_frac(edl.start_time)}",
                actual=_fmt_frac(pts_list[0]),
                expected=_fmt_frac(edl.start_time),
            )

        for idx in range(len(video_frames) - 1):
            expected_next = pts_list[idx] + dur_list[idx]
            delta = pts_list[idx + 1] - expected_next
            if delta != 0:
                kind = "gap" if delta > 0 else "overlap"
                continuity_errors.append(
                    {
                        "frame": idx,
                        "next_frame": idx + 1,
                        "kind": kind,
                        "delta": _fmt_frac(delta),
                        "expected_next_pts": _fmt_frac(expected_next),
                        "actual_next_pts": _fmt_frac(pts_list[idx + 1]),
                    }
                )
        if continuity_errors:
            add_finding(
                "fail",
                "pts_continuity_error",
                f"{len(continuity_errors)} PTS gap/overlap(s) detected",
                errors=continuity_errors,
            )

        actual_total_duration = (pts_list[-1] + dur_list[-1]) - pts_list[0]
        if actual_total_duration != edl.total_duration:
            add_finding(
                "fail",
                "total_duration_mismatch",
                f"actual duration {_fmt_frac(actual_total_duration)} != EDL expected {_fmt_frac(edl.total_duration)}",
                actual=_fmt_frac(actual_total_duration),
                expected=_fmt_frac(edl.total_duration),
            )

    # --- Cut boundaries & content verification ---
    boundaries = edl.boundaries()
    boundary_results: list[dict[str, Any]] = []
    if frame_map is None:
        if boundaries and not timing_only:
            add_finding(
                "inconclusive",
                "missing_frame_map",
                "no decoded frame_map provided to verify EDL cut boundaries",
            )
    else:
        for b in boundaries:
            b_res = dict(b)
            checks = [
                ("before", b["output_frame_before"], b["expected_before_id"]),
                ("at", b["output_frame_at"], b["expected_at_id"]),
            ]
            b_status = "pass"
            for side, f_idx, exp_id in checks:
                if f_idx not in frame_map:
                    b_status = "inconclusive"
                    b_res[f"actual_{side}_id"] = None
                    add_finding(
                        "inconclusive",
                        "missing_boundary_frame_id",
                        f"frame {f_idx} missing from frame_map for cut boundary {b['cut_index']}",
                        frame=f_idx,
                        cut_index=b["cut_index"],
                    )
                else:
                    act_id = frame_map[f_idx]
                    b_res[f"actual_{side}_id"] = act_id
                    if act_id != exp_id:
                        b_status = "fail"
                        add_finding(
                            "fail",
                            "cut_content_mismatch",
                            f"boundary {b['cut_index']} frame {f_idx}: got {act_id!r}, expected {exp_id!r}",
                            frame=f_idx,
                            cut_index=b["cut_index"],
                            expected=exp_id,
                            actual=act_id,
                        )
            b_res["status"] = b_status
            boundary_results.append(b_res)

        # Also check any other mapped frames within EDL range for content accuracy
        checked_boundary_indices = {
            idx for b in boundaries for idx in (b["output_frame_before"], b["output_frame_at"])
        }
        for f_idx in sorted(frame_map):
            if f_idx in checked_boundary_indices:
                continue
            if 0 <= f_idx < edl.total_frames:
                _, _, exp_id = edl.expected_frame_ref(f_idx)
                act_id = frame_map[f_idx]
                if act_id != exp_id:
                    add_finding(
                        "fail",
                        "frame_content_mismatch",
                        f"frame {f_idx}: got {act_id!r}, expected {exp_id!r}",
                        frame=f_idx,
                        expected=exp_id,
                        actual=act_id,
                    )

    has_fail = any(f["severity"] == "fail" for f in findings)
    has_inconclusive = any(f["severity"] == "inconclusive" for f in findings)
    if has_fail:
        verdict = "FAIL"
        status = "fail"
    elif has_inconclusive:
        verdict = "INCONCLUSIVE"
        status = "inconclusive"
    else:
        verdict = "PASS"
        status = "pass"

    return {
        "tool": TOOL_NAME,
        "version": VERSION,
        "verdict": verdict,
        "status": status,
        "edl": {
            "fps": _fmt_frac(edl.fps),
            "frame_duration": _fmt_frac(edl.frame_duration),
            "expected_frames": edl.total_frames,
            "expected_duration": _fmt_frac(edl.total_duration),
            "start_time": _fmt_frac(edl.start_time),
            "cut_count": len(edl.cuts),
        },
        "actual": {
            "frame_count": actual_frame_count,
            "total_duration": _fmt_frac(actual_total_duration) if actual_total_duration is not None else None,
            "pts_sources": sorted(pts_sources),
            "duration_sources": sorted(dur_sources),
            "stream": stream_summary,
        },
        "boundaries": boundary_results if boundary_results else boundaries,
        "findings": findings,
    }


def _exit_code_for_status(status: str) -> int:
    if status == "pass":
        return 0
    if status == "fail":
        return 1
    return 2


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("edl", help="path to edl.json")
    ap.add_argument("ffprobe", help="path to ffprobe JSON output")
    ap.add_argument("--frame-map", help="path to JSON map of decoded output frame IDs/fingerprints")
    ap.add_argument("--timing-only", action="store_true", help="do not require --frame-map for PASS")
    ap.add_argument("--width", type=int, help="expected video width")
    ap.add_argument("--height", type=int, help="expected video height")
    ap.add_argument("--require-audio", action="store_true", help="fail if no audio stream is present")
    ap.add_argument("--out", help="write deterministic JSON report to this path")
    ap.add_argument("--version", action="version", version=VERSION)
    args = ap.parse_args(argv)

    try:
        edl_data = load_json_strict(args.edl)
        ffprobe_data = load_json_strict(args.ffprobe)
        frame_map_data = load_json_strict(args.frame_map) if args.frame_map else None
        report = audit_trailer(
            edl_data,
            ffprobe_data,
            frame_map_data,
            expected_width=args.width,
            expected_height=args.height,
            require_audio=args.require_audio,
            timing_only=args.timing_only,
        )
    except (OSError, ValueError) as exc:
        err_report = {
            "tool": TOOL_NAME,
            "version": VERSION,
            "verdict": "ERROR",
            "status": "error",
            "error": str(exc),
        }
        print(json.dumps(err_report, ensure_ascii=False, indent=2, sort_keys=True))
        return 2

    js = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        out_dir = os.path.dirname(os.path.abspath(args.out))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(js + "\n")
    print(js)
    return _exit_code_for_status(report["status"])


if __name__ == "__main__":
    sys.exit(main())
