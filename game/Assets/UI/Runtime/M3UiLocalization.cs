using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using UnityEngine.UIElements;

namespace Pig.UI.M3
{
    public enum M3Locale { En, Ru, Pseudo }

    public enum M3InputDevice { Keyboard, Gamepad }

    /// <summary>
    /// Reads content/loc/*.csv (key,...,en,ru,...) and binds UXML text keys to localized strings.
    /// Supports en, ru and a deterministic pseudo-locale (+40% length, diacritics, brackets).
    /// Input tokens {input:action} resolve through IControlGlyphProvider (zero Steamworks dependency).
    /// </summary>
    public sealed class M3UiLocalization
    {
        sealed class BoundKey { public string Key; public IDictionary<string, string> Vars; }

        static readonly Regex KeyRegex = new Regex(@"^[a-z0-9_]+(\.[a-z0-9_]+)+$", RegexOptions.Compiled);
        static readonly Regex TokenRegex = new Regex(@"\{([a-z_]+(?::[a-z0-9_]+)?)\}", RegexOptions.Compiled);

        readonly Dictionary<string, string[]> _rows = new Dictionary<string, string[]>(); // key -> [en, ru]

        public M3Locale Locale { get; set; } = M3Locale.En;
        public ControlDeviceFamily ActiveDeviceFamily { get; set; } = ControlDeviceFamily.KeyboardMouse;
        public IControlGlyphProvider GlyphProvider { get; set; } = LocalControlGlyphProvider.Default;
        public M3InputDevice InputDevice
        {
            get => ActiveDeviceFamily == ControlDeviceFamily.KeyboardMouse ? M3InputDevice.Keyboard : M3InputDevice.Gamepad;
            set => ActiveDeviceFamily = value == M3InputDevice.Gamepad ? ControlDeviceFamily.Xbox : ControlDeviceFamily.KeyboardMouse;
        }
        public int KeyCount => _rows.Count;

        public static M3UiLocalization FromCsv(params string[] csvTexts)
        {
            var loc = new M3UiLocalization();
            foreach (var text in csvTexts) loc.AddCsv(text);
            return loc;
        }

        public static M3UiLocalization LoadFromDirectory(string locDirectory, params string[] fileNames)
        {
            var texts = new List<string>();
            foreach (var name in fileNames) texts.Add(File.ReadAllText(Path.Combine(locDirectory, name), Encoding.UTF8));
            return FromCsv(texts.ToArray());
        }

        /// <summary>Editor/test convenience: loads content/loc from the repository checkout next to game/.</summary>
        public static M3UiLocalization LoadFromRepository()
        {
            var dir = Path.GetFullPath(Path.Combine(UnityEngine.Application.dataPath, "..", "..", "content", "loc"));
            return LoadFromDirectory(dir, "ui_m3.csv", "a11y.csv", "strings.csv");
        }

        public void AddCsv(string csv)
        {
            var records = ParseCsv(csv);
            if (records.Count == 0) return;
            var header = records[0];
            int iKey = Array.IndexOf(header, "key"), iEn = Array.IndexOf(header, "en"), iRu = Array.IndexOf(header, "ru");
            if (iKey < 0 || iEn < 0 || iRu < 0) throw new FormatException("CSV needs key,en,ru columns");
            for (int r = 1; r < records.Count; r++)
            {
                var row = records[r];
                if (row.Length <= Math.Max(iKey, Math.Max(iEn, iRu)) || string.IsNullOrEmpty(row[iKey])) continue;
                _rows[row[iKey]] = new[] { row[iEn], row[iRu] };
            }
        }

        public bool Has(string key) => key != null && _rows.ContainsKey(key);
        public static bool LooksLikeKey(string text) => !string.IsNullOrEmpty(text) && KeyRegex.IsMatch(text);

        public string Raw(string key, M3Locale locale)
        {
            if (!_rows.TryGetValue(key, out var row)) return key;
            switch (locale)
            {
                case M3Locale.Ru: return string.IsNullOrEmpty(row[1]) ? row[0] : row[1];
                case M3Locale.Pseudo: return Pseudo(row[0]);
                default: return row[0];
            }
        }

        public string Get(string key, IDictionary<string, string> vars = null)
        {
            // Pseudo-localize the template first so substituted values stay readable.
            var text = Raw(key, Locale);
            return TokenRegex.Replace(text, m =>
            {
                var token = m.Groups[1].Value;
                if (token.StartsWith("input:", StringComparison.Ordinal)) return InputLabel(token.Substring(6));
                return vars != null && vars.TryGetValue(token, out var v) ? v : m.Value;
            });
        }

        /// <summary>
        /// Resolves locale, pseudo-locale and non-input {var} placeholders while keeping {input:...} tokens intact
        /// so ControlGlyphPromptView can render inline device-specific badges.
        /// </summary>
        public string GetPromptTemplate(string key, IDictionary<string, string> vars = null)
        {
            var text = Raw(key, Locale);
            return TokenRegex.Replace(text, m =>
            {
                var token = m.Groups[1].Value;
                if (token.StartsWith("input:", StringComparison.Ordinal)) return m.Value;
                return vars != null && vars.TryGetValue(token, out var v) ? v : m.Value;
            });
        }

        public string InputLabel(string action)
        {
            var provider = GlyphProvider ?? LocalControlGlyphProvider.Default;
            return provider.Resolve(action, ActiveDeviceFamily).Label;
        }

        public ControlGlyphDescriptor InputGlyph(string action)
        {
            var provider = GlyphProvider ?? LocalControlGlyphProvider.Default;
            return provider.Resolve(action, ActiveDeviceFamily);
        }

        /// <summary>Replaces localization keys in every TextElement below root. Safe to call again after a locale change.</summary>
        public void Bind(VisualElement root, IDictionary<string, string> vars = null)
        {
            root.Query<TextElement>().ForEach(e =>
            {
                string key = (e.userData as BoundKey)?.Key;
                if (key == null)
                {
                    if (!LooksLikeKey(e.text) || !Has(e.text)) return;
                    key = e.text;
                    e.userData = new BoundKey { Key = key };
                }
                var bound = (BoundKey)e.userData;
                e.text = Get(key, vars ?? bound.Vars);
            });
        }

        public void Set(TextElement element, string key, IDictionary<string, string> vars = null)
        {
            element.userData = new BoundKey { Key = key, Vars = vars };
            element.text = Get(key, vars);
        }

        static readonly Dictionary<char, char> PseudoMap = new Dictionary<char, char>
        {
            { 'a', 'á' }, { 'e', 'é' }, { 'i', 'í' }, { 'o', 'ö' }, { 'u', 'ü' }, { 'c', 'ç' }, { 'n', 'ñ' }, { 'y', 'ý' },
            { 'A', 'Å' }, { 'E', 'É' }, { 'I', 'Ï' }, { 'O', 'Ö' }, { 'U', 'Ü' }, { 'C', 'Ç' }, { 'N', 'Ñ' }, { 'S', 'Š' },
        };

        /// <summary>Deterministic pseudo-locale: accents, ~40% padding words, [brackets]. Placeholders stay intact.</summary>
        public static string Pseudo(string source)
        {
            var sb = new StringBuilder("[");
            int i = 0;
            while (i < source.Length)
            {
                if (source[i] == '{')
                {
                    int end = source.IndexOf('}', i);
                    if (end > i) { sb.Append(source, i, end - i + 1); i = end + 1; continue; }
                }
                sb.Append(PseudoMap.TryGetValue(source[i], out var c) ? c : source[i]);
                i++;
            }
            int pad = (int)Math.Ceiling(source.Length * 0.4);
            if (pad > 0)
            {
                sb.Append(' ');
                for (int n = 0; n < pad; n++) sb.Append(n % 5 == 4 ? ' ' : 'ž');
            }
            return sb.Append(']').ToString();
        }

        public static List<string[]> ParseCsv(string text)
        {
            var records = new List<string[]>();
            var row = new List<string>();
            var field = new StringBuilder();
            bool quoted = false;
            for (int i = 0; i < text.Length; i++)
            {
                char c = text[i];
                if (quoted)
                {
                    if (c == '"')
                    {
                        if (i + 1 < text.Length && text[i + 1] == '"') { field.Append('"'); i++; }
                        else quoted = false;
                    }
                    else field.Append(c);
                }
                else if (c == '"') quoted = true;
                else if (c == ',') { row.Add(field.ToString()); field.Clear(); }
                else if (c == '\n' || c == '\r')
                {
                    if (c == '\r' && i + 1 < text.Length && text[i + 1] == '\n') i++;
                    row.Add(field.ToString()); field.Clear();
                    if (row.Count > 1 || row[0].Length > 0) records.Add(row.ToArray());
                    row = new List<string>();
                }
                else field.Append(c);
            }
            if (field.Length > 0 || row.Count > 0) { row.Add(field.ToString()); records.Add(row.ToArray()); }
            return records;
        }
    }
}
