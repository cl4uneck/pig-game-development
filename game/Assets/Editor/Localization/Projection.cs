using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEditor.AddressableAssets;
using UnityEditor.Localization;
using UnityEngine.Localization;
using UnityEngine.Localization.Metadata;
using UnityEngine.Localization.Tables;

namespace Pig.Localization
{
    /// <summary>
    /// Вызов через unity command script eval из каталога проекта game.
    /// Pig.Localization.Projection.Import("../Reports/projection.json", "Assets/Loc/GameStrings.asset")
    /// Pig.Localization.Projection.Export("Assets/Loc/GameStrings.asset", "../Reports/readback.json")
    /// Коллекция выделена под один корпус. При создании Unity также настраивает Addressables.
    /// </summary>
    public static class Projection
    {
        static readonly string[] Fields = { "en", "ru", "smart_string", "status" };
        const string StatusPrefix = "pig:status=";

        public static int Import(string projectionPath, string collectionPath)
        {
            var records = ReadRecords(projectionPath);
            var collection = Load(collectionPath) ?? Create(collectionPath);
            var shared = collection.SharedData;
            var en = Table(collection, "en");
            var ru = Table(collection, "ru");

            foreach (JObject row in records)
            {
                var key = (string)row["key"];
                var entry = shared.GetEntry(key) ?? shared.AddKey(key);
                var status = StatusComment(entry);
                if (status == null)
                {
                    status = new Comment();
                    entry.Metadata.AddMetadata(status);
                }
                var text = StatusPrefix + (string)row["status"];
                if (status.CommentText != text)
                {
                    status.CommentText = text;
                    EditorUtility.SetDirty(shared);
                }

                // import_strings.py уже собрал {n:plural:…} в порядке форм каждой локали.
                var smart = (bool)row["smart_string"];
                Update(en, entry.Id, (string)row["en"], smart);
                Update(ru, entry.Id, (string)row["ru"], smart);
            }

            AssetDatabase.SaveAssetIfDirty(shared);
            AssetDatabase.SaveAssetIfDirty(en);
            AssetDatabase.SaveAssetIfDirty(ru);
            AssetDatabase.SaveAssetIfDirty(collection);
            return records.Count;
        }

        public static int Export(string collectionPath, string outputPath)
        {
            var collection = Load(collectionPath) ?? throw new FileNotFoundException(collectionPath);
            var en = Table(collection, "en");
            var ru = Table(collection, "ru");
            var entries = collection.SharedData.Entries;
            if (en.Count != entries.Count || ru.Count != entries.Count)
                throw new InvalidDataException($"Shared: {entries.Count}, en: {en.Count}, ru: {ru.Count}");

            var records = new JArray();
            foreach (var entry in entries.OrderBy(e => e.Key, StringComparer.Ordinal))
            {
                var english = en.GetEntry(entry.Id);
                var russian = ru.GetEntry(entry.Id);
                var status = StatusComment(entry);
                if (english == null || russian == null || english.IsSmart != russian.IsSmart || status == null)
                    throw new InvalidDataException($"Incomplete or inconsistent entry: {entry.Key}");

                records.Add(new JObject
                {
                    ["key"] = entry.Key,
                    ["en"] = english.Value,
                    ["ru"] = russian.Value,
                    ["smart_string"] = english.IsSmart,
                    ["status"] = status.CommentText.Substring(StatusPrefix.Length)
                });
            }

            var result = new JObject { ["fields"] = new JArray(Fields), ["records"] = records };
            File.WriteAllText(outputPath, result.ToString(Formatting.Indented) + "\n");
            return records.Count;
        }

        static JArray ReadRecords(string path)
        {
            using var reader = new JsonTextReader(File.OpenText(path)) { DateParseHandling = DateParseHandling.None };
            var data = JObject.Load(reader, new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
            if (reader.Read() || !JToken.DeepEquals(data["fields"], new JArray(Fields)) ||
                !(data["records"] is JArray rows) || rows.Count == 0)
                throw new InvalidDataException($"Expected a projection from tools/loc/import_strings.py: {path}");

            var keys = new HashSet<string>(StringComparer.Ordinal);
            foreach (var token in rows)
            {
                if (!(token is JObject row) || row["key"]?.Type != JTokenType.String ||
                    string.IsNullOrWhiteSpace((string)row["key"]) || !keys.Add((string)row["key"]) ||
                    row["en"]?.Type != JTokenType.String || row["ru"]?.Type != JTokenType.String ||
                    row["status"]?.Type != JTokenType.String || row["smart_string"]?.Type != JTokenType.Boolean)
                    throw new InvalidDataException($"Invalid or duplicate record at {token.Path}");
            }
            return rows;
        }

        static StringTableCollection Load(string path)
        {
            if (!path.StartsWith("Assets/", StringComparison.Ordinal) || !path.EndsWith(".asset", StringComparison.Ordinal) ||
                path.Contains('\\') || path.Split('/').Any(part => part == "" || part == "." || part == ".."))
                throw new ArgumentException("Expected Assets/.../Name.asset", nameof(path));
            var collection = AssetDatabase.LoadAssetAtPath<StringTableCollection>(path);
            if (collection == null && File.Exists(path))
                throw new InvalidDataException($"Not a StringTableCollection: {path}");
            return collection;
        }

        static StringTableCollection Create(string path)
        {
            // Localization вызывает StartAssetEditing. Внутри него Addressables не может
            // перечитать только что созданный settings asset на чистом проекте.
            AddressableAssetSettingsDefaultObject.GetSettings(true);
            var locales = new[] { Locale.CreateLocale("en"), Locale.CreateLocale("ru") };
            try
            {
                return LocalizationEditorSettings.CreateStringTableCollection(
                    Path.GetFileNameWithoutExtension(path), Path.GetDirectoryName(path), locales);
            }
            finally
            {
                foreach (var locale in locales)
                    UnityEngine.Object.DestroyImmediate(locale);
            }
        }

        static StringTable Table(StringTableCollection collection, string code) =>
            collection.GetTable(code) as StringTable ?? throw new InvalidDataException($"Missing table: {code}");

        // Метаданные Unity сохраняются и в Player. Не перезаписываем комментарии переводчиков.
        static Comment StatusComment(SharedTableData.SharedTableEntry entry) =>
            entry.Metadata.GetMetadatas<Comment>().SingleOrDefault(c =>
                c.CommentText?.StartsWith(StatusPrefix, StringComparison.Ordinal) == true);

        static void Update(StringTable table, long id, string value, bool smart)
        {
            var entry = table.GetEntry(id);
            if (entry != null && entry.Value == value && entry.IsSmart == smart)
                return;
            if (entry == null)
                entry = table.AddEntry(id, value);
            else
                entry.Value = value;
            entry.IsSmart = smart;
            EditorUtility.SetDirty(table);
        }
    }
}
