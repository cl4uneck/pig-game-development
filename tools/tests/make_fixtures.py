#!/usr/bin/env python3
"""make_fixtures.py - generate binary test fixtures (WAV, PNG/JPG) into a directory (tools venv).

  python tools/tests/make_fixtures.py <out_dir>

Binary fixtures are generated, not committed. Layout:
  audio/green/sfx/oink_clean.wav            1 s tone, -6 dBFS, short fades           -> pass (oneshot)
  audio/green/loops/barn_loop.wav           20 s, whole cycles, seamless             -> pass (loop)
  audio/green/music/theme_music.wav         30 s, normalised to -20 LUFS             -> pass (music)
  audio/red/sfx/oink_clipped.wav            tone driven to 1.6 and hard-clipped      -> clipping, true_peak
  audio/red/sfx/oink_late.wav               300 ms of silence before the sound       -> leading_silence
  audio/red/sfx/oink_long_silence.wav       1.5 s of silence after a 0.3 s sound     -> trailing_silence
  audio/red/loops/barn_click_loop.wav       20 s, cycle not whole -> click at loop    -> loop_seam
  audio/red/music/theme_loud_music.wav      30 s at -14 LUFS                         -> loudness
  audio/calib/sine997_0dbfs.wav             2 s 997 Hz full scale: BS.1770 reads -3.01 LUFS, 0 dBTP
  audio/calib/intersample_fs4.wav           12 kHz at 48 kHz, 45 deg phase: sample peak -3.01 dBFS, true peak ~0 dBTP
  steam/green/...                           every asset at the right size, 5 screenshots
  steam/red/...                             wrong header size, missing small capsule, logo without alpha,
                                            JPEG data in .png, CMYK vertical capsule, 4 screenshots (one 1280x720)
"""
import os
import sys

import numpy as np
import pyloudnorm
import soundfile as sf
from PIL import Image, ImageDraw

SR = 48000


def tone(sec, f=440.0, amp=0.5, sr=SR, phase=0.0):
    t = np.arange(int(round(sec * sr))) / sr
    x = amp * (0.8 * np.sin(2 * np.pi * f * t + phase) + 0.2 * np.sin(2 * np.pi * 2 * f * t + phase))
    return x


def fade(x, fin_ms=3, fout_ms=20, sr=SR):
    a, b = int(sr * fin_ms / 1000), int(sr * fout_ms / 1000)
    x = x.copy()
    if a:
        x[:a] *= np.linspace(0, 1, a)
    if b:
        x[-b:] *= np.linspace(1, 0, b)
    return x


def wav(path, x, sr=SR):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sf.write(path, x, sr, subtype="PCM_16")


def music(sec, lufs, seed=7):
    rng = np.random.default_rng(seed)
    t = np.arange(int(sec * SR)) / SR
    x = np.zeros_like(t)
    for f in (110, 165, 220, 330, 440):
        x += rng.uniform(0.3, 1.0) * np.sin(2 * np.pi * f * t + rng.uniform(0, 6.28)) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.25 * t))
    x = fade(x / np.max(np.abs(x)) * 0.5, 10, 500)
    y = pyloudnorm.normalize.loudness(x, pyloudnorm.Meter(SR).integrated_loudness(x), lufs)
    return y


def audio(out):
    g, r, c = os.path.join(out, "audio", "green"), os.path.join(out, "audio", "red"), os.path.join(out, "audio", "calib")
    wav(os.path.join(g, "sfx", "oink_clean.wav"), fade(tone(1.0)))
    wav(os.path.join(g, "loops", "barn_loop.wav"), tone(20.0, f=480.0, amp=0.3))  # 100 samples per cycle, whole cycles
    wav(os.path.join(g, "music", "theme_music.wav"), music(30, -20.0))
    wav(os.path.join(r, "sfx", "oink_clipped.wav"), fade(np.clip(tone(1.0, amp=1.6), -1.0, 1.0)))
    wav(os.path.join(r, "sfx", "oink_late.wav"), np.concatenate([np.zeros(int(0.3 * SR)), fade(tone(0.5))]))
    wav(os.path.join(r, "sfx", "oink_long_silence.wav"), np.concatenate([fade(tone(0.3)), np.zeros(int(1.5 * SR))]))
    wav(os.path.join(r, "loops", "barn_click_loop.wav"), tone(20.0, f=443.37, amp=0.3, phase=0.7))
    wav(os.path.join(r, "music", "theme_loud_music.wav"), music(30, -14.0))
    t = np.arange(2 * SR) / SR
    os.makedirs(c, exist_ok=True)
    sf.write(os.path.join(c, "sine997_0dbfs.wav"), np.sin(2 * np.pi * 997 * t), SR, subtype="FLOAT")
    sf.write(os.path.join(c, "intersample_fs4.wav"), np.sin(2 * np.pi * 12000 * t + np.pi / 4), SR, subtype="FLOAT")


def img(path, size, mode="RGB", fmt=None, alpha=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    im = Image.new("RGBA" if alpha else mode, size, (0, 0, 0, 0) if alpha else ((232, 168, 160) if mode == "RGB" else 0))
    d = ImageDraw.Draw(im)
    w, h = size
    d.ellipse([w * 0.3, h * 0.25, w * 0.7, h * 0.75], fill=(240, 150, 150, 255) if alpha or mode == "RGB" else 128)
    im.save(path, fmt or ("PNG" if path.endswith(".png") else "JPEG"))


def steam(out):
    g, r = os.path.join(out, "steam", "green"), os.path.join(out, "steam", "red")
    sizes = {"store_header_capsule": (920, 430), "store_small_capsule": (462, 174), "store_main_capsule": (1232, 706),
             "store_vertical_capsule": (748, 896), "library_capsule": (600, 900), "library_header": (920, 430),
             "library_hero": (3840, 1240)}
    for k, s in sizes.items():
        img(os.path.join(g, k + ".png"), s)
    img(os.path.join(g, "page_background.jpg"), (1438, 810))
    img(os.path.join(g, "library_logo.png"), (1280, 420), alpha=True)
    for i in range(5):
        img(os.path.join(g, "screenshots", "shot_%02d.jpg" % (i + 1)), (1920, 1080))
    # red: planted defects
    img(os.path.join(r, "store_header_capsule.png"), (920, 431))
    img(os.path.join(r, "store_main_capsule.png"), (1232, 706), fmt="JPEG")
    img(os.path.join(r, "store_vertical_capsule.jpg"), (748, 896), mode="CMYK")
    img(os.path.join(r, "library_capsule.png"), (600, 900))
    img(os.path.join(r, "library_hero.png"), (3840, 1240))
    img(os.path.join(r, "library_logo.png"), (1280, 420))
    img(os.path.join(r, "header_old.png"), (920, 430))
    for i in range(3):
        img(os.path.join(r, "screenshots", "shot_%02d.png" % (i + 1)), (1920, 1080))
    img(os.path.join(r, "screenshots", "shot_04.png"), (1280, 720))


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0 if len(sys.argv) == 2 else 2)
    audio(sys.argv[1])
    steam(sys.argv[1])
    print('{"tool": "make_fixtures", "out": "%s"}' % sys.argv[1])
