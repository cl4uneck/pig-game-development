#!/usr/bin/env python3
"""steam_assets_check.py - check a folder of Steam store and library images before O uploads them (tools venv: Pillow).

  python tools/store/steam_assets_check.py marketing/store/<release>/ [--spec steam_assets.json]
        [--safe-area-preview hero_safe_area.png] [--out report.json] [--strict]

Expected layout: <id>.png|.jpg for every asset id in the spec, screenshots/*.png|.jpg.
Sizes and rules come from steam_assets.json (verified 2026-12-09 on partner.steamgames.com, see the spec header).

Errors (exit 1):
  missing        a required asset has no file (library_header may fall back to store_header_capsule)
  duplicate      both .png and .jpg exist for one asset
  size           wrong pixel size (logo: width 1280 and/or height 720, the other side not larger)
  format         real file format not allowed (Pillow reads the bytes, not the extension)
  ext_mismatch   extension does not match the real format (JPEG data in a .png)
  alpha          logo has no alpha channel or no transparent pixel
  color_mode     CMYK or another non-RGB mode
  screenshots    fewer than min_count screenshots
  screenshot_size / screenshot_aspect   below 1920x1080 or not 16:9
  unreadable     file cannot be decoded
Warnings: unknown_file (a file that is not in the spec), fallback_used (library_header missing)
The report lists manual checks (text on capsules, gameplay-only screenshots, all-ages marks) for O and S:
OCR is not installed on the Macs yet, so text rules stay human checks.
--safe-area-preview draws the 860x380 hero safe area on a 1/4 size copy of library_hero for S.

Exit codes: 0 pass, 1 errors (or warnings with --strict), 2 usage error.
"""
import argparse
import json
import os
import sys
from collections import Counter

VERSION = "0.1.0"
try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    print(json.dumps({"tool": "steam_assets_check", "error": "Pillow not installed: use the tools venv"}))
    sys.exit(2)

EXT_FMT = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}


def inspect(path):
    with Image.open(path) as im:
        im.load()
        info = {"format": im.format, "size": list(im.size), "mode": im.mode}
        has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
        info["has_alpha"] = has_alpha
        if has_alpha:
            a = im.convert("RGBA").getchannel("A")
            info["transparent_pixels"] = a.histogram()[0] > 0 or min(a.getdata()) < 255
        return info


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir", help="release folder, e.g. marketing/store/current")
    ap.add_argument("--spec", default=os.path.join(here, "steam_assets.json"))
    ap.add_argument("--safe-area-preview", help="write a PNG with the hero safe area drawn")
    ap.add_argument("--out", help="write the JSON report here as well")
    ap.add_argument("--strict", action="store_true", help="warnings fail too")
    ap.add_argument("--version", action="version", version=VERSION)
    a = ap.parse_args()
    if not os.path.isdir(a.dir):
        print(json.dumps({"tool": "steam_assets_check", "error": "not a directory: %s" % a.dir}))
        return 2
    try:
        with open(a.spec, encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, ValueError) as e:
        print(json.dumps({"tool": "steam_assets_check", "error": "bad spec: %s" % e}))
        return 2

    findings, assets_out, manual = [], [], []

    def add(sev, code, file, msg):
        findings.append({"severity": sev, "code": code, "file": file, "message": msg})

    known = set()
    present = {}
    for asset in spec["assets"]:
        aid = asset["id"]
        cands = [aid + e for e in EXT_FMT if os.path.isfile(os.path.join(a.dir, aid + e))]
        known.update(aid + e for e in EXT_FMT)
        rec = {"id": aid, "required": asset["required"], "files": cands}
        manual += ["%s: %s" % (aid, m) for m in asset.get("manual", [])]
        if len(cands) > 1:
            add("error", "duplicate", aid, "several files for one asset: %s" % cands)
        if not cands:
            if asset.get("fallback") and asset["fallback"] in present:
                add("warning", "fallback_used", aid, "missing, Steam will use %s" % asset["fallback"])
            elif asset["required"]:
                add("error", "missing", aid, "required asset %s.png|.jpg not found" % aid)
            rec["status"] = "missing"
            assets_out.append(rec)
            continue
        fn = cands[0]
        path = os.path.join(a.dir, fn)
        try:
            info = inspect(path)
        except Exception as e:
            add("error", "unreadable", fn, "%s: %s" % (type(e).__name__, e))
            rec["status"] = "unreadable"
            assets_out.append(rec)
            continue
        present[aid] = fn
        rec.update(info)
        ext_fmt = EXT_FMT[os.path.splitext(fn)[1].lower()]
        if info["format"] != ext_fmt:
            add("error", "ext_mismatch", fn, "extension says %s, data is %s" % (ext_fmt, info["format"]))
        if info["format"] not in asset["formats"]:
            add("error", "format", fn, "%s not allowed (%s)" % (info["format"], "/".join(asset["formats"])))
        if info["mode"] not in ("RGB", "RGBA", "P", "L", "LA"):
            add("error", "color_mode", fn, "colour mode %s; export sRGB RGB/RGBA" % info["mode"])
        w, h = info["size"]
        if asset.get("size_rule") == "width_1280_or_height_720":
            if not ((w == 1280 and h <= 720) or (h == 720 and w <= 1280)):
                add("error", "size", fn, "logo is %dx%d; must be 1280 wide and/or 720 tall" % (w, h))
        elif [w, h] != asset["size"]:
            add("error", "size", fn, "%dx%d, expected %dx%d" % (w, h, *asset["size"]))
        if asset.get("alpha") == "required" and not (info["has_alpha"] and info.get("transparent_pixels")):
            add("error", "alpha", fn, "needs a transparent background (PNG with alpha)")
        if aid == "library_hero" and a.safe_area_preview and [w, h] == asset["size"]:
            with Image.open(path) as im:
                prev = im.convert("RGB").resize((w // 4, h // 4))
            sw, sh = asset["safe_area"]
            x0, y0 = (w - sw) // 8, (h - sh) // 8
            ImageDraw.Draw(prev).rectangle([x0, y0, x0 + sw // 4, y0 + sh // 4], outline=(255, 0, 64), width=3)
            os.makedirs(os.path.dirname(os.path.abspath(a.safe_area_preview)), exist_ok=True)
            prev.save(a.safe_area_preview)
            rec["safe_area_preview"] = a.safe_area_preview
        rec["status"] = "checked"
        assets_out.append(rec)

    ss = spec["screenshots"]
    sdir = os.path.join(a.dir, ss["dir"])
    shots = sorted(n for n in os.listdir(sdir) if os.path.splitext(n)[1].lower() in EXT_FMT) if os.path.isdir(sdir) else []
    manual += ["screenshots: %s" % m for m in ss.get("manual", [])]
    shots_out = []
    for n in shots:
        p = os.path.join(sdir, n)
        rel = ss["dir"] + "/" + n
        try:
            info = inspect(p)
        except Exception as e:
            add("error", "unreadable", rel, str(e))
            continue
        w, h = info["size"]
        if w < ss["min_size"][0] or h < ss["min_size"][1]:
            add("error", "screenshot_size", rel, "%dx%d < %dx%d" % (w, h, *ss["min_size"]))
        if abs(w / h - ss["aspect"][0] / ss["aspect"][1]) > ss["aspect_tolerance"]:
            add("error", "screenshot_aspect", rel, "%dx%d is not 16:9" % (w, h))
        if info["format"] not in ss["formats"] or EXT_FMT[os.path.splitext(n)[1].lower()] != info["format"]:
            add("error", "format", rel, "format %s with extension %s" % (info["format"], os.path.splitext(n)[1]))
        shots_out.append({"file": rel, **info})
    if len(shots) < ss["min_count"]:
        add("error", "screenshots", ss["dir"], "%d screenshots, need at least %d" % (len(shots), ss["min_count"]))
    for n in sorted(os.listdir(a.dir)):
        if os.path.isfile(os.path.join(a.dir, n)) and n not in known and not n.startswith("."):
            add("warning", "unknown_file", n, "not a Steam asset name from the spec")

    errors = [x for x in findings if x["severity"] == "error"]
    warnings = [x for x in findings if x["severity"] == "warning"]
    status = "fail" if errors or (a.strict and warnings) else "pass"
    rep = {"tool": "steam_assets_check", "version": VERSION, "status": status, "spec": a.spec,
           "spec_verified": spec.get("_verified"),
           "summary": {"assets_checked": sum(1 for r in assets_out if r["status"] == "checked"), "screenshots": len(shots),
                       "errors": len(errors), "warnings": len(warnings), "codes": dict(Counter(x["code"] for x in findings))},
           "assets": assets_out, "screenshots": shots_out, "findings": findings, "manual_checks": manual}
    js = json.dumps(rep, ensure_ascii=False, indent=2)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(js + "\n")
    print(js)
    return 1 if status == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())
