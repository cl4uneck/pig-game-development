#!/usr/bin/env python3
"""audio_analyze.py - measure sound files and check them against category thresholds (tools venv: numpy, scipy, soundfile, pyloudnorm).

  python tools/audio/audio_analyze.py assets/audio/ [--profile auto|oneshot|ui|loop|music] [--profiles audio_profiles.json]
        [--out report.json] [--strict]

Per file (WAV, FLAC, OGG via libsndfile):
  duration_s, sample_rate, channels
  peak_dbfs          sample peak
  true_peak_dbtp     4x oversampled peak (scipy resample_poly, Kaiser FIR), per ITU-R BS.1770-4 Annex 2 method
  integrated_lufs    ITU-R BS.1770-4 gated loudness (pyloudnorm); null for files shorter than 0.4 s
  clipped_runs       runs of >= clip_run_min consecutive samples at |x| >= clip_level
  leading_silence_ms / trailing_silence_ms   below silence_dbfs (default -60 dBFS)
  dc_offset          mean value (warning above 0.005)
  loop seam (loop profiles): seam_jump_dbfs = |first - last| step; seam_ratio = second difference across the
                     loop point / 99.9th percentile of the file's own second differences (a click breaks the curve);
                     edge_rms_diff_db = RMS of first 50 ms vs last 50 ms
Profiles and thresholds: audio_profiles.json (proposal; auto picks a profile by path substrings).

Error codes (exit 1): unreadable, no_profile, all_silent, duration, true_peak, clipping, leading_silence,
  trailing_silence, loudness, loop_seam, loop_edge_rms
Warnings: sample_rate (not 44100/48000), dc_offset, loudness_unmeasured (shorter than 0.4 s with a LUFS target)
Exit codes: 0 all files pass, 1 a file failed (or warned with --strict), 2 usage error.
"""
import argparse
import json
import math
import os
import sys
from collections import Counter

VERSION = "0.1.0"
EXTS = (".wav", ".flac", ".ogg", ".aiff", ".aif")
try:
    import numpy as np
    import pyloudnorm
    import soundfile as sf
    from scipy.signal import resample_poly
except ImportError as e:  # pragma: no cover
    print(json.dumps({"tool": "audio_analyze", "error": "missing package %s: use the tools venv (tools/requirements.txt)" % e.name}))
    sys.exit(2)


def db(x):
    return -math.inf if x <= 0 else 20.0 * math.log10(x)


def rnd(x, n=2):
    if x is None:
        return None
    if isinstance(x, float) and math.isinf(x):
        return -999.0
    return round(float(x), n)


def runs_above(mask, min_len):
    if not mask.any():
        return 0
    m = np.concatenate(([0], mask.astype(np.int8), [0]))
    d = np.diff(m)
    starts, ends = np.where(d == 1)[0], np.where(d == -1)[0]
    return int(np.sum((ends - starts) >= min_len))


def measure(path, defaults, want_loop):
    data, rate = sf.read(path, always_2d=True, dtype="float64")
    if not np.isfinite(data).all():
        raise ValueError("audio contains non-finite samples (NaN or Inf)")
    n, ch = data.shape
    mono_abs = np.max(np.abs(data), axis=1) if n else np.zeros(0)
    thr = 10 ** (defaults["silence_dbfs"] / 20.0)
    loud = np.where(mono_abs > thr)[0]
    m = {"sample_rate": int(rate), "channels": int(ch), "samples": int(n), "duration_s": rnd(n / rate, 4)}
    m["peak_dbfs"] = rnd(db(float(mono_abs.max())) if n else -math.inf)
    tp = 0.0
    for c in range(ch):
        tp = max(tp, float(np.max(np.abs(resample_poly(data[:, c], 4, 1)))) if n else 0.0)
    m["true_peak_dbtp"] = rnd(db(tp))
    m["clipped_runs"] = runs_above(mono_abs >= defaults["clip_level"], defaults["clip_run_min"])
    m["all_silent"] = loud.size == 0
    m["leading_silence_ms"] = rnd((loud[0] if loud.size else n) / rate * 1000.0, 1)
    m["trailing_silence_ms"] = rnd(((n - 1 - loud[-1]) if loud.size else n) / rate * 1000.0, 1)
    m["dc_offset"] = rnd(float(np.max(np.abs(np.mean(data, axis=0)))) if n else 0.0, 5)
    if n / rate >= 0.4:
        lufs = pyloudnorm.Meter(rate).integrated_loudness(data if ch > 1 else data[:, 0])
        m["integrated_lufs"] = rnd(lufs)
    else:
        m["integrated_lufs"] = None
    if want_loop and n > 2:
        # second difference: smooth audio continues the curve, a click at the loop point breaks it
        d2 = np.abs(data[2:] - 2 * data[1:-1] + data[:-2]).max(axis=1)
        typical = float(np.percentile(d2, 99.9)) or 1e-12
        seam_d2 = float(np.max(np.abs(data[0] - 2 * data[-1] + data[-2])))
        m["seam_jump_dbfs"] = rnd(db(float(np.max(np.abs(data[0] - data[-1])))))
        m["seam_d2_dbfs"] = rnd(db(seam_d2))
        m["seam_ratio"] = rnd(seam_d2 / typical, 3)
        w = max(1, int(0.05 * rate))
        r1 = math.sqrt(float(np.mean(data[:w] ** 2))) or 1e-12
        r2 = math.sqrt(float(np.mean(data[-w:] ** 2))) or 1e-12
        m["edge_rms_diff_db"] = rnd(abs(db(r1) - db(r2)))
    return m


def pick_profile(path, profiles, forced):
    if forced and forced != "auto":
        return forced
    p = "/" + path.replace(os.sep, "/").lower()
    stem = os.path.splitext(p)[0]
    for name, prof in profiles.items():
        for s in prof.get("match", []):
            if s in p or stem.endswith(s):
                return name
    return None


def check(m, prof):
    out = []

    def f(sev, code, msg):
        out.append({"severity": sev, "code": code, "message": msg})

    if m["all_silent"]:
        f("error", "all_silent", "file is silent below the silence threshold")
        return out
    lo, hi = prof["duration_s"]
    if not lo <= m["duration_s"] <= hi:
        f("error", "duration", "duration %.3f s outside [%s, %s]" % (m["duration_s"], lo, hi))
    if m["true_peak_dbtp"] > prof["true_peak_dbtp_max"]:
        f("error", "true_peak", "true peak %.2f dBTP > %.1f" % (m["true_peak_dbtp"], prof["true_peak_dbtp_max"]))
    if m["clipped_runs"] > prof["clipped_runs_max"]:
        f("error", "clipping", "%d clipped runs" % m["clipped_runs"])
    if m["leading_silence_ms"] > prof["leading_silence_ms_max"]:
        f("error", "leading_silence", "leading silence %.1f ms > %s" % (m["leading_silence_ms"], prof["leading_silence_ms_max"]))
    if m["trailing_silence_ms"] > prof["trailing_silence_ms_max"]:
        f("error", "trailing_silence", "trailing silence %.1f ms > %s" % (m["trailing_silence_ms"], prof["trailing_silence_ms_max"]))
    if prof.get("integrated_lufs"):
        target, tol = prof["integrated_lufs"]
        if m["integrated_lufs"] is None:
            f("warning", "loudness_unmeasured", "too short for BS.1770 integrated loudness")
        elif abs(m["integrated_lufs"] - target) > tol:
            f("error", "loudness", "integrated %.2f LUFS, target %s ± %s" % (m["integrated_lufs"], target, tol))
    if prof.get("loop"):
        if m["seam_ratio"] > prof["seam_ratio_max"] and m["seam_d2_dbfs"] > prof["seam_abs_dbfs_max"]:
            f("error", "loop_seam", "loop point breaks the waveform: %.1fx the normal curvature, %.1f dBFS (click)" % (m["seam_ratio"], m["seam_d2_dbfs"]))
        if m["edge_rms_diff_db"] > prof["edge_rms_diff_db_max"]:
            f("error", "loop_edge_rms", "first/last 50 ms differ by %.1f dB" % m["edge_rms_diff_db"])
    if m["sample_rate"] not in (44100, 48000):
        f("warning", "sample_rate", "sample rate %d (expected 44100 or 48000)" % m["sample_rate"])
    if m["dc_offset"] > 0.005:
        f("warning", "dc_offset", "DC offset %.4f" % m["dc_offset"])
    return out


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="sound files or directories")
    ap.add_argument("--profile", default="auto", help="auto (by path) or a profile name from the profiles file")
    ap.add_argument("--profiles", default=os.path.join(here, "audio_profiles.json"))
    ap.add_argument("--out", help="write the JSON report here as well")
    ap.add_argument("--strict", action="store_true", help="warnings fail too")
    ap.add_argument("--version", action="version", version=VERSION)
    a = ap.parse_args()
    try:
        with open(a.profiles, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        print(json.dumps({"tool": "audio_analyze", "error": "bad profiles file: %s" % e}))
        return 2
    profiles, defaults = cfg["profiles"], cfg["defaults"]
    if a.profile != "auto" and a.profile not in profiles:
        print(json.dumps({"tool": "audio_analyze", "error": "unknown profile %s" % a.profile}))
        return 2
    files = []
    for p in a.paths:
        if os.path.isdir(p):
            for root, _d, names in os.walk(p):
                files += [os.path.join(root, n) for n in sorted(names) if n.lower().endswith(EXTS)]
        elif os.path.isfile(p):
            files.append(p)
        else:
            print(json.dumps({"tool": "audio_analyze", "error": "not found: %s" % p}))
            return 2
    results, codes = [], Counter()
    for path in sorted(files):
        r = {"file": path}
        name = pick_profile(path, profiles, a.profile)
        if not name:
            r.update(profile=None, findings=[{"severity": "error", "code": "no_profile",
                                              "message": "no profile matches the path; use a category folder or --profile"}])
        else:
            r["profile"] = name
            try:
                r["metrics"] = measure(path, defaults, profiles[name].get("loop", False))
                r["findings"] = check(r["metrics"], profiles[name])
            except Exception as e:  # unreadable or corrupt file
                r["findings"] = [{"severity": "error", "code": "unreadable", "message": "%s: %s" % (type(e).__name__, e)}]
        errs = [x for x in r["findings"] if x["severity"] == "error"]
        warns = [x for x in r["findings"] if x["severity"] == "warning"]
        r["status"] = "fail" if errs or (a.strict and warns) else "pass"
        codes.update(x["code"] for x in r["findings"])
        results.append(r)
    failed = [r for r in results if r["status"] == "fail"]
    rep = {"tool": "audio_analyze", "version": VERSION, "status": "fail" if failed else "pass",
           "summary": {"files": len(results), "failed": len(failed), "codes": dict(codes)},
           "profiles_file": a.profiles, "files": results}
    js = json.dumps(rep, ensure_ascii=False, indent=2, allow_nan=False)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(js + "\n")
    print(js)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
