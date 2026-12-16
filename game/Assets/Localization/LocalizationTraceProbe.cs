#if UNITY_EDITOR
using System;
using System.IO;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.Localization;
using UnityEngine.Localization.Tables;

namespace Pig.Localization
{
    /// <summary>Run from Unity CLI script eval. No assets or global locale settings are changed.</summary>
    public static class LocalizationTraceProbe
    {
        private const string Screen = "litter.breed_name";
        private const string State = "static";
        private const string Key = "breed.landrace.name";
        private const string Source = "data/breeds.json/items/0/nameKey";

        public static void Run(string buildSha, string directory)
        {
            Directory.CreateDirectory(directory);
            var keys = ScriptableObject.CreateInstance<SharedTableData>();
            var en = ScriptableObject.CreateInstance<StringTable>();
            var ru = ScriptableObject.CreateInstance<StringTable>();
            try
            {
                en.SharedData = ru.SharedData = keys;
                en.LocaleIdentifier = new LocaleIdentifier("en");
                ru.LocaleIdentifier = new LocaleIdentifier("ru");
                en.AddEntry(Key, "Landrace");

                Capture("missing-ru", "masked_fallback", "Landrace");
                ru.AddEntry(Key, "Ландрас");
                Capture("restored", "resolved", "Ландрас");

                ru.GetEntry(Key).Value = " ";
                string path = Path.Combine(directory, "strict.jsonl");
                using (var trace = new LocalizationTrace(path, buildSha, "probe-blank-ru"))
                {
                    Expect(trace.Resolve(ru, Key, Screen, State, Source), "");
                    Expect(trace.Resolve(ru, "unknown", Screen, State, Source, en), "");
                    Expect(trace.Resolve(ru, Key, Screen, State, "Проверка\n\"ru\"", en), "Landrace");
                }
                string[] rows = File.ReadAllLines(path);
                Check(rows[0], "empty_value", 0, 1);
                Check(rows[1], "missing_key", 0, 2);
                Check(rows[2], "masked_fallback", 8, 3);
                Expect((string)JObject.Parse(rows[2])["source"], "Проверка\n\"ru\"");
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(ru);
                UnityEngine.Object.DestroyImmediate(en);
                UnityEngine.Object.DestroyImmediate(keys);
            }

            void Capture(string version, string result, string expected)
            {
                var inventory = new
                {
                    build_sha = buildSha,
                    table_version = version,
                    screens = new[] { new { screen = Screen, state = State } }
                };
                File.WriteAllText(Path.Combine(directory, version + ".json"),
                    JsonConvert.SerializeObject(inventory), new UTF8Encoding(false));
                string path = Path.Combine(directory, version + ".jsonl");
                using (var trace = new LocalizationTrace(path, buildSha, version))
                {
                    Expect(trace.Resolve(en, Key, Screen, State, Source, ru), "Landrace");
                    Expect(trace.Resolve(ru, Key, Screen, State, Source, en), expected);
                }
                string[] rows = File.ReadAllLines(path);
                Check(rows[0], "resolved", 8, 1);
                Check(rows[1], result, expected.Length, 1);
            }
        }

        private static void Check(string line, string result, int length, int seq)
        {
            JObject row = JObject.Parse(line);
            Expect((string)row["result"], result);
            if ((int)row["value_len"] != length || (long)row["seq"] != seq)
                throw new InvalidDataException(line);
        }

        private static void Expect(string actual, string expected)
        {
            if (actual != expected)
                throw new InvalidDataException($"Expected '{expected}', got '{actual}'.");
        }
    }
}
#endif
