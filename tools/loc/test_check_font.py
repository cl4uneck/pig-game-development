"""Synthetic sfnt fixtures for the localization font coverage gate."""

import csv
import io
import json
import struct
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

if __package__:
    from . import check_font
else:
    import check_font


def sfnt(table, tag=b"cmap", signature=b"\x00\x01\x00\x00"):
    return (struct.pack(">4s4H", signature, 1, 16, 0, 0)
            + struct.pack(">4sIII", tag, 0, 28, len(table)) + table)


def cmap(*subtables):
    offset = 4 + 8 * len(subtables)
    records = []
    for platform, encoding, table in subtables:
        records.append(struct.pack(">HHI", platform, encoding, offset))
        offset += len(table)
    return struct.pack(">HH", 0, len(subtables)) + b"".join(records + [table for _, _, table in subtables])


def format_4(segments, glyphs=()):
    segments = [*segments, (0xFFFF, 0xFFFF, 1, 0)]
    count = len(segments)
    search_range = 1 << (count.bit_length())
    start, end, delta, offset = zip(*segments)
    words = (*end, 0, *start, *delta, *offset, *glyphs)
    length = 14 + 2 * len(words)
    header = struct.pack(">7H", 4, length, 0, 2 * count, search_range,
                         count.bit_length() - 1, 2 * count - search_range)
    return header + struct.pack(f">{len(words)}H", *words)


def format_12(groups):
    return (struct.pack(">HHIII", 12, 0, 16 + 12 * len(groups), 0, len(groups))
            + b"".join(struct.pack(">III", *group) for group in groups))


def font_with(characters):
    groups = [(codepoint, codepoint, index)
              for index, codepoint in enumerate(sorted(set(map(ord, characters))), 1)]
    return sfnt(cmap((3, 10, format_12(groups))))


class CheckFontTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.csv_path = self.directory / "strings.csv"
        self.font_path = self.directory / "test.ttf"
        self.write_csv(self.csv_path, ("key", "en", "ru"), [("ui.test.label", "Ab", "Я")])

    def write_csv(self, path, fields, rows):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(fields)
            writer.writerows(rows)

    def run_check(self, data, *options, inputs=None):
        self.font_path.write_bytes(data)
        stdout, stderr = io.StringIO(), io.StringIO()
        paths = [self.csv_path] if inputs is None else inputs
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = check_font.main([str(self.font_path), *map(str, paths), *options])
        return result, stdout.getvalue(), stderr.getvalue()

    def test_full_coverage(self):
        result, output, errors = self.run_check(font_with("AbЯ"))
        self.assertEqual((result, output, errors), (0, "All 3 required code points are covered.\n", ""))

    def test_missing_cyrillic_and_one_latin_letter_report_all_keys(self):
        self.write_csv(self.csv_path, ("key", "en", "ru"),
                       [("ui.test.z", "Abb", "Я"), ("ui.test.a", "A", "Я")])
        result, output, errors = self.run_check(font_with("A"), "--json")
        self.assertEqual((result, errors), (1, ""))
        self.assertEqual(json.loads(output), {
            "tool": "check_font", "status": "fail", "required": 3,
            "missing": [{"codepoint": "U+0062", "keys": ["ui.test.z"]},
                        {"codepoint": "U+042F", "keys": ["ui.test.a", "ui.test.z"]}],
        })

    def test_format_4_deltas_and_glyph_array(self):
        self.write_csv(self.csv_path, ("key", "en"), [("ui.test.label", "ABCD")])
        # A uses a signed delta. In the glyph array, B maps to 2, C has a
        # raw zero, and D maps to zero after applying the same delta as B.
        data = sfnt(cmap((3, 1, format_4([(65, 65, (1 - 65) & 0xFFFF, 0),
                                        (66, 68, 0xFFFF, 4)], glyphs=(3, 0, 1)))))
        result, output, _ = self.run_check(data)
        self.assertEqual(result, 1, output)
        self.assertIn("U+0043: ui.test.label", output)
        self.assertIn("U+0044: ui.test.label", output)
        self.assertIn("Missing 2 of 4", output)

    def test_format_12_supplementary_range_and_notdef(self):
        self.font_path = self.directory / "test.otf"
        self.write_csv(self.csv_path, ("key", "en"), [("ui.test.label", "A🐕🐖🐗")])
        bmp = format_4([(65, 65, (1 - 65) & 0xFFFF, 0)])
        supplementary = format_12([(0x1F415, 0x1F417, 0)])
        data = sfnt(cmap((0, 3, bmp), (3, 10, supplementary)), signature=b"OTTO")
        result, output, _ = self.run_check(data)
        self.assertEqual(result, 1, output)
        self.assertIn("U+1F415: ui.test.label", output)
        self.assertIn("Missing 1 of 4", output)

    def test_invalid_font_inputs(self):
        valid = font_with("AbЯ")
        bad_glyph_pointer = format_4([(65, 65, 0, 2)])
        short_format_4 = bytearray(format_4([]))
        struct.pack_into(">H", short_format_4, 2, len(short_format_4) - 2)
        cases = {
            "empty": (b"", "sfnt header"),
            "signature": (b"fake" + valid[4:], "sfnt header"),
            "no cmap": (sfnt(b"data", tag=b"name"), "no cmap"),
            "truncated directory": (valid[:27], "table directory"),
            "truncated font": (valid[:-1], "offset or length out of bounds"),
            "truncated subtable": (sfnt(valid[28:-1]), "cmap format 12 length out of bounds"),
            "unsupported": (sfnt(cmap((0, 3, struct.pack(">3H", 0, 262, 0) + bytes(256)))),
                            "no supported Unicode cmap"),
            "symbol encoding": (sfnt(cmap((3, 0, format_4([])))), "no supported Unicode cmap"),
            "offset inside records": (sfnt(struct.pack(">HHHHI", 0, 1, 3, 1, 4)), "subtable offset"),
            "short format 4": (sfnt(cmap((3, 1, short_format_4))), "segment count"),
            "glyph pointer": (sfnt(cmap((3, 1, bad_glyph_pointer))), "glyph array offset"),
            "reversed groups": (sfnt(cmap((3, 10, format_12([(66, 66, 1), (65, 65, 2)])))),
                                "overlapping cmap format 12 groups"),
        }
        for case, (data, error) in cases.items():
            with self.subTest(case=case):
                result, output, _ = self.run_check(data, "--json")
                self.assertEqual(result, 2, output)
                self.assertIn(error, json.loads(output)["error"])

    def test_placeholders_controls_and_visible_spaces(self):
        self.write_csv(self.csv_path, ("key", "en", "ru"),
                       [("ui.test.label", "A {input:inspect}\n{n}\tB", "Я{имя}\u200d\u00a0")])
        result, output, _ = self.run_check(font_with("ABЯ \u00a0"))
        self.assertEqual(result, 0, output)
        self.assertEqual(output, "All 5 required code points are covered.\n")
        result, output, _ = self.run_check(font_with("ABЯ "))
        self.assertEqual(result, 1, output)
        self.assertIn("U+00A0: ui.test.label", output)

    def test_plural_forms_and_inline_pseudo(self):
        self.write_csv(self.csv_path, ("key", "en", "ru", "ru_few", "ru_many", "pseudo"),
                       [("ui.test.label", "", "", "Е{n}", "Ё{n}", "Å")])
        result, output, _ = self.run_check(font_with("A"), "--json")
        self.assertEqual(result, 1, output)
        self.assertEqual([item["codepoint"] for item in json.loads(output)["missing"]],
                         ["U+00C5", "U+0401", "U+0415"])

    def test_generated_pseudo(self):
        self.write_csv(self.csv_path, ("key", "en_other"), [("ui.test.label", "A{count}")])
        for characters, expected in (("A", 1), ("AÅ⟦⟧··", 0)):
            with self.subTest(characters=characters):
                result, output, _ = self.run_check(font_with(characters), "--pseudo")
                self.assertEqual(result, expected, output)

    def test_directory_includes_exported_pseudo_and_skips_glossary(self):
        self.write_csv(self.directory / "strings.pseudo.csv", ("key", "form", "pseudo"),
                       [("ui.test.label", "en", "Å")])
        self.write_csv(self.directory / "glossary.csv", ("term",), [("X",)])
        result, output, _ = self.run_check(font_with("AbЯ"), inputs=[self.directory])
        self.assertEqual(result, 1, output)
        self.assertIn("U+00C5: ui.test.label", output)

    def test_unusable_csv_never_passes(self):
        empty_directory = self.directory / "empty"
        empty_directory.mkdir()
        for path in (empty_directory, self.directory / "absent.csv"):
            with self.subTest(path=path):
                self.assertEqual(self.run_check(font_with("AbЯ"), inputs=[path])[0], 2)
        for contents in ("", "key,en\n", "key,en\nui.test.label,\n", "key,en\nui.test.label,{n}\n",
                         "key,en\nui.test.label\n", 'key,en\nui.test.label,"unclosed\n'):
            with self.subTest(contents=contents):
                self.csv_path.write_text(contents, encoding="utf-8")
                self.assertEqual(self.run_check(font_with("AbЯ"))[0], 2)

    def test_absent_font(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            self.assertEqual(check_font.main([str(self.font_path), str(self.csv_path)]), 2)
        self.assertIn("check_font:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
