#!/usr/bin/env python3
"""Check Unicode glyph coverage for localization CSVs.

Usage: python tools/loc/check_font.py FONT [CSV_OR_DIR ...] [--pseudo] [--json]
CSV inputs default to content/loc and include existing pseudo columns and
*.pseudo.csv exports. --pseudo also generates pseudo text from English.
Exit codes: 0 covered, 1 missing glyphs, 2 invalid font or CSV input.
"""

import sys

sys.dont_write_bytecode = True

import argparse
import csv
import json
import struct
import unicodedata
from collections import defaultdict
from pathlib import Path

if __package__:
    from .check_strings import LANG_COLS, PH_RE, pseudo
else:
    from check_strings import LANG_COLS, PH_RE, pseudo


DEFAULT_CSV_DIR = Path(__file__).resolve().parents[2] / "content" / "loc"


def format_4_codepoints(data):
    if len(data) < 16 or len(data) % 2:
        raise ValueError("invalid cmap format 4 length")
    segment_bytes = struct.unpack_from(">H", data, 6)[0]
    if not segment_bytes or segment_bytes % 2 or 16 + 4 * segment_bytes > len(data):
        raise ValueError("invalid cmap format 4 segment count")

    start_codes = 16 + segment_bytes
    deltas = start_codes + segment_bytes
    range_offsets = deltas + segment_bytes
    glyph_array = range_offsets + segment_bytes
    if struct.unpack_from(">H", data, start_codes - 2)[0] != 0:
        raise ValueError("invalid cmap format 4 reserved padding")

    previous_end = -1
    for index in range(0, segment_bytes, 2):
        end = struct.unpack_from(">H", data, 14 + index)[0]
        start = struct.unpack_from(">H", data, start_codes + index)[0]
        delta = struct.unpack_from(">h", data, deltas + index)[0]
        range_offset_pos = range_offsets + index
        range_offset = struct.unpack_from(">H", data, range_offset_pos)[0]
        if not previous_end < start <= end:
            raise ValueError("unsorted or overlapping cmap format 4 segments")
        previous_end = end
        if range_offset:
            # The offset is relative to this segment's idRangeOffset word.
            first = range_offset_pos + range_offset
            limit = first + 2 * (end - start + 1)
            if range_offset % 2 or first < glyph_array or limit > len(data):
                raise ValueError("cmap format 4 glyph array offset out of bounds")
            for codepoint, (glyph,) in enumerate(struct.iter_unpack(">H", data[first:limit]), start):
                if glyph and (glyph + delta) & 0xFFFF:
                    yield codepoint
        else:
            for codepoint in range(start, end + 1):
                if (codepoint + delta) & 0xFFFF:
                    yield codepoint

    if start != 0xFFFF or end != 0xFFFF:
        raise ValueError("missing cmap format 4 final segment")


def format_12_codepoints(data):
    if len(data) < 16:
        raise ValueError("truncated cmap format 12 header")
    reserved = struct.unpack_from(">H", data, 2)[0]
    group_count = struct.unpack_from(">I", data, 12)[0]
    if reserved or len(data) != 16 + 12 * group_count:
        raise ValueError("invalid cmap format 12 header or group count")
    previous_end = -1
    for start, end, first_glyph in struct.iter_unpack(">III", data[16:]):
        if not previous_end < start <= end <= 0x10FFFF:
            raise ValueError("invalid or overlapping cmap format 12 groups")
        if first_glyph + end - start > 0xFFFF:
            raise ValueError("cmap format 12 glyph ID out of range")
        previous_end = end
        # Glyph ID zero is .notdef. Only the first codepoint can map to it.
        yield from range(start + (first_glyph == 0), end + 1)


def cmap_table(data):
    if len(data) < 12 or data[:4] not in (b"\x00\x01\x00\x00", b"OTTO"):
        raise ValueError("invalid or truncated sfnt header")
    table_count = struct.unpack_from(">H", data, 4)[0]
    directory_end = 12 + 16 * table_count
    if directory_end > len(data):
        raise ValueError("truncated sfnt table directory")
    cmap = None
    for tag, _, offset, length in struct.iter_unpack(">4sIII", data[12:directory_end]):
        if offset < directory_end or offset + length > len(data):
            raise ValueError(f"sfnt table {tag!r} offset or length out of bounds")
        if tag == b"cmap":
            if cmap is not None:
                raise ValueError("multiple cmap tables")
            cmap = data[offset:offset + length]
    if cmap is None:
        raise ValueError("font has no cmap table")
    return cmap


def font_codepoints(path):
    cmap = cmap_table(memoryview(path.read_bytes()))
    if len(cmap) < 4:
        raise ValueError("truncated cmap header")
    version, count = struct.unpack_from(">HH", cmap)
    records_end = 4 + 8 * count
    if version != 0 or records_end > len(cmap):
        raise ValueError("invalid or truncated cmap encoding records")
    covered = set()
    parsed_offsets = set()
    for platform, encoding, offset in struct.iter_unpack(">HHI", cmap[4:records_end]):
        if not records_end <= offset <= len(cmap) - 2:
            raise ValueError("cmap subtable offset out of bounds")
        if offset in parsed_offsets or not (platform == 0 or (platform, encoding) in ((3, 1), (3, 10))):
            continue
        format_number = struct.unpack_from(">H", cmap, offset)[0]
        if format_number == 4:
            parser, length_field, length_offset = format_4_codepoints, ">H", 2
        elif format_number == 12:
            parser, length_field, length_offset = format_12_codepoints, ">I", 4
        else:
            continue
        if offset + length_offset + struct.calcsize(length_field) > len(cmap):
            raise ValueError(f"truncated cmap format {format_number} length field")
        length = struct.unpack_from(length_field, cmap, offset + length_offset)[0]
        if offset + length > len(cmap):
            raise ValueError(f"cmap format {format_number} length out of bounds")
        covered.update(parser(cmap[offset:offset + length]))
        parsed_offsets.add(offset)
    if not parsed_offsets:
        raise ValueError("no supported Unicode cmap subtable (format 4 or 12)")
    return covered


def required_codepoints(inputs, generate_pseudo):
    files = []
    for path in inputs:
        if path.is_dir():
            matches = sorted(p for p in path.glob("*.csv") if p.is_file() and p.name != "glossary.csv")
            if not matches:
                raise ValueError(f"{path}: no localization CSV files")
            files.extend(matches)
        else:
            files.append(path)

    required = defaultdict(set)
    for path in files:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            header = reader.fieldnames or []
            columns = [column for column in (*LANG_COLS, "pseudo") if column in header]
            if "key" not in header or not columns or len(set(header)) != len(header):
                raise ValueError(f"{path}: expected a key and localization columns")
            row_count = 0
            for row in reader:
                row_count += 1
                key = row["key"]
                if None in row or None in row.values() or not key.strip():
                    raise ValueError(f"{path}:{reader.line_num}: invalid localization row")
                for column in columns:
                    value = row[column]
                    texts = [value]
                    if generate_pseudo and column.startswith("en") and value.strip():
                        texts.append(pseudo(value))
                    for text in texts:
                        for char in PH_RE.sub("", text):
                            if unicodedata.category(char) not in {"Cc", "Cf", "Zl", "Zp"}:
                                required[ord(char)].add(key)
            if not row_count:
                raise ValueError(f"{path}: no localization rows")
    if not required:
        raise ValueError("no displayable characters in localization input")
    return required


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("font", type=Path, help="OpenType .ttf or .otf font")
    parser.add_argument("csv", nargs="*", type=Path, help="localization CSV files or directories (default: content/loc)")
    parser.add_argument("--pseudo", action="store_true", help="also generate the pseudo-locale from English")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_intermixed_args(argv)

    try:
        covered = font_codepoints(args.font)
        required = required_codepoints(args.csv or [DEFAULT_CSV_DIR], args.pseudo)
    except (OSError, ValueError, csv.Error) as error:
        if args.json:
            print(json.dumps({"tool": "check_font", "status": "error", "error": str(error)}))
        else:
            print(f"check_font: {error}", file=sys.stderr)
        return 2

    missing = [
        {"codepoint": f"U+{codepoint:04X}", "keys": sorted(required[codepoint])}
        for codepoint in sorted(required.keys() - covered)
    ]
    if args.json:
        print(json.dumps({"tool": "check_font", "status": "fail" if missing else "pass",
                          "required": len(required), "missing": missing}))
    elif missing:
        for item in missing:
            print(f"{item['codepoint']}: {', '.join(item['keys'])}")
        print(f"Missing {len(missing)} of {len(required)} required code points.")
    else:
        print(f"All {len(required)} required code points are covered.")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
