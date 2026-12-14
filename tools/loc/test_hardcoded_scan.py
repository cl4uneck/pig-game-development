"""Headless localization scan contract, using isolated C#/UXML fixtures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / 'tools/loc/hardcoded_scan.py'


class HardcodedScanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write('loc/ui.csv', 'key,en,ru\nui.menu.play,Play,Играть\n')

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def scan(self, code, expected=1, name='UI.cs'):
        return self.run_cli(self.write(name, code), expected)

    def run_cli(self, path, expected, *args):
        run = subprocess.run([sys.executable, '-B', str(CLI), str(path),
                              '--loc', str(self.root / 'loc'), '--json', *args],
                             capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(run.returncode, expected, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def test_assignment_location_and_sink(self):
        report = self.scan('// heading\nlabel.text = "Play";')
        self.assertEqual(len(report['findings']), 1)
        finding = report['findings'][0]
        self.assertEqual((finding['line'], finding['sink'], finding['value']), (2, 'text', 'Play'))
        self.assertTrue(finding['file'].endswith('UI.cs'))

    def test_output_points(self):
        for code in ('tmp.SetText("Play");', 'new Label("Play");',
                     'new GUIContent("Play");', 'GUI.Label(rect, "Play");',
                     'GUILayout.Button("Play");', 'hud.tooltip = "Play";',
                     'field.label = "Play";', 'field.placeholder = "Play";',
                     'new Label { text = "Play" };'):
            with self.subTest(code=code):
                self.assertEqual(len(self.scan(code)['findings']), 1)

    def test_non_output_strings_and_comments(self):
        self.scan('''// label.text = "Ignore";
/* tmp.SetText("Ignore"); */
Debug.Log("Failure"); var id = "service-id";
var path = "label.text = \\"Ignore\\";";
var c = '"'; obj.name = "technical";
label.text = Loc.Get("ui.menu.play");
tmp.SetText("ui.menu.play"); label.text = "";
label.text = String.Empty;
''', 0)

    def test_multiline_comments_and_expressions(self):
        report = self.scan('''label /* gap */ . text =
    ready ? "Play" : "Wait";
other.text = Loc.Get("ui.menu.play") + "!";
''')
        self.assertEqual([x['value'] for x in report['findings']], ['Play', 'Wait', '!'])
        self.assertEqual([x['line'] for x in report['findings']], [2, 2, 3])

    def test_literal_forms(self):
        for value in ('"Hello\\nworld"', '@"Hello ""pig"""', '$"Day {day}"',
                      '$@"Day {day}"', '@$"Day {day}"', '"""Hello pig"""',
                      '$"""Day {day}"""'):
            with self.subTest(value=value):
                self.assertEqual(len(self.scan('label.text = ' + value + ';')['findings']), 1)

    def test_argument_boundaries(self):
        report = self.scan('tmp.SetText("Day {0}", Get("technical")); Debug.Log("Diagnostic");')
        self.assertEqual([x['value'] for x in report['findings']], ['Day {0}'])

    def test_operator_like_literals_and_compound_assignment(self):
        for code, values in (
            ('label.text = "=" + "Play";', ['=', 'Play']),
            ('label.text = ">" + "Play";', ['>', 'Play']),
            ('label.text += "Play";', ['Play']),
            ('new Label("=" + ">" + "Play");', ['=', '>', 'Play']),
        ):
            with self.subTest(code=code):
                self.assertEqual([x['value'] for x in self.scan(code)['findings']], values)

    def test_imgui_named_arguments_and_content_overloads(self):
        for code, values in (
            ('new UnityEngine.GUIContent("ui.menu.play", "Click to play");', ['Click to play']),
            ('new GUIContent(Icons.Play, "Click to play");', ['Click to play']),
            ('new GUIContent("ui.menu.play", (ready ? "Play" : "Wait"));', ['Play', 'Wait']),
            ('new GUIContent("ui.menu.play", Icons.Play, "Click to play");', ['Click to play']),
            ('new GUIContent(tooltip: "Click to play", text: "ui.menu.play");', ['Click to play']),
            ('GUI.Label(text: "Play", position: rect);', ['Play']),
            ('GUI.Label(content: new GUIContent("Play"), position: rect);', ['Play']),
            ('GUI.Toggle(text: "Play", position: rect, value: false);', ['Play']),
            ('GUILayout.Toggle(text: "Play", value: false);', ['Play']),
        ):
            with self.subTest(code=code):
                self.assertEqual([x['value'] for x in self.scan(code)['findings']], values)
        self.scan('GUI.Label(position: GetRect("layout-id"), text: "ui.menu.play");', 0)
        self.scan('new GUIContent(image: GetIcon("asset-id"), text: "ui.menu.play");', 0)
        self.scan('new GUIContent("ui.menu.play", Resources.Load<Texture>("asset-id"));', 0)
        self.scan('new GUIContent("ui.menu.play", icons["asset-id"]);', 0)

    def test_interpolation_expressions_keep_quoted_text_opaque(self):
        for literal in (
            '$"{Get("/*")}"',
            '$@"{{escaped}} {Get(@"/*")}"',
            '$"{Get($"nested {Get("/*")}")}"',
            '$"{Get(/* } */ new { Pattern = "/*" })}"',
            '$$"""{{Get("""/*""")}}"""',
            '$"{hours:hh\'h\'mm}"',
        ):
            with self.subTest(literal=literal):
                report = self.scan(f'Debug.Log({literal});\nlabel.text = "Play";')
                self.assertEqual([(x['line'], x['value']) for x in report['findings']], [(2, 'Play')])

    def test_interpolated_ui_literal_is_reported_as_one_value(self):
        report = self.scan('label.text = $"Play {Get("/*")}";')
        self.assertEqual([x['value'] for x in report['findings']], ['Play {Get("/*")}'])

    def test_uxml_uses_existing_linter(self):
        report = self.scan('<UXML>\n<Label text="Play" tooltip="Wait" />\n</UXML>', name='UI.uxml')
        self.assertEqual(len(report['findings']), 2)
        self.assertEqual({x['sink'] for x in report['findings']}, {'text', 'tooltip'})
        self.assertEqual({x['line'] for x in report['findings']}, {2})

    def test_uxml_keys_bindings_comments_and_ids(self):
        self.scan('''<UXML><!-- <Label text="Ignore" /> -->
<Label name="technical-id" text="ui.menu.play" />
<Label text="{Binding player.Name}" tooltip="{input:interact}" />
</UXML>''', 0, 'UI.uxml')

    def test_uxml_input_tokens_cannot_hide_visible_text(self):
        code = ('<UXML>\n<Label text="Press {input:interact} to open" '
                'tooltip="{input:interact} / {input:interact}" />\n</UXML>')
        findings = self.scan(code, name='UI.uxml')['findings']
        self.assertEqual([(x['line'], x['sink']) for x in findings],
                         [(2, 'text'), (2, 'tooltip')])
        self.scan('<UXML><Label text="{input:interact} {input:interact}" /></UXML>',
                  0, 'UI.uxml')
        invalid = self.scan('<UXML><Label text="{input:invalid-action}" /></UXML>', name='UI.uxml')
        self.assertEqual([x['code'] for x in invalid['findings']], ['hardcoded_text'])

    def test_unknown_uxml_key_and_malformed_xml(self):
        self.assertEqual(self.scan('<UXML><Label text="ui.menu.absent" /></UXML>',
                                   name='UI.uxml')['findings'][0]['code'], 'unknown_loc_key')
        self.assertEqual(self.scan('<UXML>\n<Label></UXML>', name='UI.uxml')['findings'][0]['code'],
                         'invalid_uxml')

    def test_directory_deduplicates_and_is_deterministic(self):
        self.write('src/b.cs', 'tmp.SetText("B");')
        self.write('src/a.cs', 'tmp.text = "A";')
        self.write('src/ignored.txt', 'tmp.text = "Ignore";')
        report = self.run_cli(self.root / 'src', 1, str(self.root / 'src/a.cs'))
        self.assertEqual([x['value'] for x in report['findings']], ['A', 'B'])
        self.assertEqual(len(report['checked_files']), 2)

    def test_input_errors(self):
        for path in (self.root / 'missing.cs', self.root / 'loc'):
            with self.subTest(path=path):
                report = self.run_cli(path, 2)
                self.assertEqual(report['findings'][0]['code'], 'input_error')
        self.run_cli(self.write('invalid.cs', 'x').with_suffix('.bad'), 2)
        path = self.root / 'bad.cs'
        path.write_bytes(b'\xff')
        self.run_cli(path, 2)

    def test_missing_localization_is_input_error_for_uxml(self):
        path = self.write('UI.uxml', '<UXML><Label text="Play" /></UXML>')
        self.run_cli(path, 2, '--loc', str(self.root / 'absent'))

    def test_comparison_and_technical_method_names_are_not_sinks(self):
        self.scan('if (obj.text == "Compare") {} var x = new Thing(); x.Label("ID");', 0)

    def test_qualified_constructor_and_imgui_argument_positions(self):
        report = self.scan('new UnityEngine.UIElements.Label("Play"); '
                           'GUI.Toggle(new Rect(0, 0, 1, 1), false, "Toggle"); '
                           'GUILayout.Toggle(false, "Toggle layout");')
        self.assertEqual([x['value'] for x in report['findings']],
                         ['Play', 'Toggle', 'Toggle layout'])

    def test_uxml_binding_does_not_hide_literal_on_same_line(self):
        report = self.scan('<UXML><Label text="{Binding Name}" /><Label text="Play" /></UXML>',
                           name='UI.uxml')
        self.assertEqual(len(report['findings']), 1)
        self.assertIn("Play", report['findings'][0]['message'])

    def test_button_callback_diagnostics_are_not_player_text(self):
        self.scan('new Button(() => Debug.Log("Clicked"));', 0)
        report = self.scan('new Button(() => { Debug.Log("Clicked"); label.text = "Play"; });')
        self.assertEqual([x['value'] for x in report['findings']], ['Play'])

    def test_unterminated_cs_input(self):
        self.scan('label.text = "Unclosed', 2)
        self.scan('/* Unclosed', 2)

    def test_text_report_and_usage(self):
        path = self.write('UI.cs', 'tmp.text = "Play";')
        run = subprocess.run([sys.executable, '-B', str(CLI), str(path)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertIn('UI.cs:1:', run.stdout)
        self.assertIn('text', run.stdout)
        run = subprocess.run([sys.executable, '-B', str(CLI), '--invalid'], capture_output=True)
        self.assertEqual(run.returncode, 2)

    def test_reports_under_cp1251(self):
        path = self.write('UI.cs', 'label.text = "Играть □";')
        for args in (['--json'], []):
            with self.subTest(args=args):
                run = subprocess.run([sys.executable, '-B', str(CLI), str(path), *args],
                                     capture_output=True, encoding='cp1251',
                                     env={**os.environ, 'PYTHONIOENCODING': 'cp1251'})
                self.assertEqual(run.returncode, 1)
                self.assertEqual(run.stderr, '')
                if args:
                    finding, = json.loads(run.stdout)['findings']
                    self.assertTrue(finding['file'].endswith('UI.cs'))
                    self.assertEqual((finding['line'], finding['sink'], finding['value']),
                                     (1, 'text', 'Играть □'))
                else:
                    self.assertIn('UI.cs:1: hardcoded_text: text:', run.stdout)
                    self.assertIn('Играть \\u25a1', run.stdout)


if __name__ == '__main__':
    unittest.main()
