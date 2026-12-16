using System;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using UnityEngine;
using UnityEngine.Localization.Tables;

namespace Pig.Localization
{
    /// <summary>
    /// One opt-in capture per build/table snapshot. Resolve on the Unity thread.
    /// Returns the selected table value before any Smart String formatting.
    /// </summary>
    public sealed class LocalizationTrace : IDisposable
    {
        [Serializable]
        private sealed class Observation
        {
            public string build_sha;
            public string table_version;
            public string screen;
            public string state;
            public string source;
            public string key;
            public string locale;
            public long seq;
            public string result;
            public int value_len;
        }

        private readonly StreamWriter _writer;
        private readonly Observation _row;
        private long _enSeq;
        private long _ruSeq;

        public LocalizationTrace(string path, string buildSha, string tableVersion)
        {
            if (buildSha == null || !Regex.IsMatch(buildSha, @"\A[0-9a-f]{40}\z"))
                throw new ArgumentException("Expected a full lowercase Git SHA.", nameof(buildSha));
            RequireText(tableVersion, nameof(tableVersion));

            _row = new Observation { build_sha = buildSha, table_version = tableVersion };
            _writer = new StreamWriter(path, false, new UTF8Encoding(false, true)) { NewLine = "\n" };
        }

        /// <summary>
        /// Omit fallback for strict lookup. Both tables must belong to the same collection.
        /// A visible fallback is still a failure for the requested locale.
        /// </summary>
        public string Resolve(StringTable table, string key, string screen, string state, string source,
            StringTable fallback = null)
        {
            RequireText(key, nameof(key));
            RequireText(screen, nameof(screen));
            RequireText(state, nameof(state));
            RequireText(source, nameof(source));
            if (!table || !table.SharedData)
                throw new ArgumentException("Expected a table with shared keys.", nameof(table));
            string locale = table.LocaleIdentifier.Code;
            if (locale != "en" && locale != "ru")
                throw new ArgumentException("Expected en or ru.", nameof(table));
            if (fallback && (fallback.SharedData != table.SharedData ||
                             fallback.LocaleIdentifier.Code != (locale == "en" ? "ru" : "en")))
                throw new ArgumentException("Expected the other locale of this collection.", nameof(fallback));

            // The shared key can exist even when this locale has no entry at all.
            long id = table.SharedData.GetId(key);
            string value = table.GetEntry(id)?.Value;
            string result = "resolved";
            if (string.IsNullOrWhiteSpace(value))
            {
                value = fallback ? fallback.GetEntry(id)?.Value : null;
                if (string.IsNullOrWhiteSpace(value))
                {
                    value = string.Empty;
                    result = id == SharedTableData.EmptyId ? "missing_key" : "empty_value";
                }
                else
                {
                    result = "masked_fallback";
                }
            }

            _row.screen = screen;
            _row.state = state;
            _row.source = source;
            _row.key = key;
            _row.locale = locale;
            _row.seq = locale == "en" ? ++_enSeq : ++_ruSeq;
            _row.result = result;
            _row.value_len = value.Length;
            _writer.WriteLine(JsonUtility.ToJson(_row));
            return value;
        }

        public void Dispose() => _writer.Dispose();

        private static void RequireText(string value, string name)
        {
            if (string.IsNullOrWhiteSpace(value))
                throw new ArgumentException("Expected nonblank text.", name);
        }
    }
}
