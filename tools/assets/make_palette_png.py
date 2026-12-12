#!/usr/bin/env python3
"""Write the 16x16 palette texture (ADR-005: at most 16 colours, palette texture 16x16). Stdlib only.

Each of the 16 columns is one palette colour; rows darken from top to bottom for simple toon ramps.
The output is deterministic for a given zlib build: no timestamps or other ancillary chunks.
The committed file and its sha256 in assets/provenance.jsonl stay the source of truth.

    python3 tools/assets/make_palette_png.py assets/source/palette/palette-16.png
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

# Farm palette, hypothesis for the style probe (roadmap 2.5): pinks, mud, straw, grass, sky, barn, steel.
PALETTE = [
    (0xF4, 0xB6, 0xC2), (0xE0, 0x8A, 0x9C), (0xB8, 0x5C, 0x72), (0x6E, 0x4B, 0x3A),
    (0x9C, 0x72, 0x4E), (0xE8, 0xD0, 0x7A), (0xC9, 0xA2, 0x47), (0x7F, 0xB0, 0x4E),
    (0x4E, 0x7D, 0x3A), (0x8F, 0xC6, 0xE8), (0x4A, 0x7F, 0xB5), (0xB2, 0x3A, 0x2E),
    (0xE9, 0xE4, 0xD8), (0x8A, 0x8F, 0x96), (0x3B, 0x3F, 0x46), (0x1E, 0x1E, 0x24),
]
SIZE = 16


def shade(rgb: tuple[int, int, int], row: int) -> tuple[int, int, int]:
    factor = 1.0 - 0.5 * row / (SIZE - 1)  # top row full colour, bottom row half brightness
    return tuple(int(round(c * factor)) for c in rgb)


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def build() -> bytes:
    raw = bytearray()
    for row in range(SIZE):
        raw.append(0)  # filter type: none
        for colour in PALETTE:
            raw.extend(shade(colour, row))
    header = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)  # 8-bit RGB, no interlace
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(sys.argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(build())
    return 0


if __name__ == "__main__":
    sys.exit(main())
