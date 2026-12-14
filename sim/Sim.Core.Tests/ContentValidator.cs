using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using Json.Schema;

namespace Sim.Core.Tests;

/// <summary>
/// Validates content/ (ADR-003): every data file under data/ (any depth) against the schema named in its
/// "$schema" (a path relative to the data file) and schemas against draft 2020-12. Catalog items have unique
/// ids, nested "Id"/"Ids" references and "Key" references to loc/strings.csv. Level module and layout v1 data
/// have their own graph and catalog reference rules. Only lowercase .json files may live under data/;
/// loc keys must be unique.
/// Paths are relative to the content root with '/' separators: schemas "schemas/x.schema.json", data "data/x.json".
/// </summary>
public sealed class ContentValidator
{
    public static readonly Regex IdPattern = new("^[a-z]+(\\.[a-z0-9_]+)+$", RegexOptions.CultureInvariant);

    public sealed record DataFile(string Path, string Json);

    private readonly Dictionary<string, string> _schemas;
    private readonly IReadOnlyList<DataFile> _data;
    private readonly HashSet<string> _locKeys;
    private readonly List<string> _preErrors = new();

    public ContentValidator(Dictionary<string, string> schemas, IReadOnlyList<DataFile> data, IEnumerable<string> locKeys,
        IEnumerable<string>? strayFiles = null)
    {
        _schemas = schemas;
        _data = data;
        _locKeys = new HashSet<string>(StringComparer.Ordinal);
        foreach (var key in locKeys)
        {
            if (!_locKeys.Add(key)) _preErrors.Add($"loc/strings.csv: duplicate key '{key}'");
        }
        foreach (var stray in strayFiles ?? Enumerable.Empty<string>())
        {
            _preErrors.Add($"{stray}: only .json files belong under data/");
        }
    }

    public static ContentValidator FromDirectory(string contentRoot)
    {
        string Rel(string path) => Path.GetRelativePath(contentRoot, path).Replace('\\', '/');
        var schemas = Directory.EnumerateFiles(Path.Combine(contentRoot, "schemas"))
            .Where(p => p.EndsWith(".schema.json", StringComparison.Ordinal))
            .ToDictionary(Rel, File.ReadAllText, StringComparer.Ordinal);
        var all = Directory.EnumerateFiles(Path.Combine(contentRoot, "data"), "*", SearchOption.AllDirectories)
            .Where(p => !Path.GetFileName(p).StartsWith(".", StringComparison.Ordinal)) // .DS_Store and friends
            .OrderBy(Rel, StringComparer.Ordinal)
            .ToList();
        var data = all.Where(IsJson).Select(p => new DataFile(Rel(p), File.ReadAllText(p))).ToList();
        var stray = all.Where(p => !IsJson(p)).Select(Rel);
        return new ContentValidator(schemas, data, ReadLocKeys(Path.Combine(contentRoot, "loc", "strings.csv")), stray);
    }

    private static bool IsJson(string path) => path.EndsWith(".json", StringComparison.Ordinal);

    /// <summary>Resolves a "$schema" value relative to the data file: "data/a/b.json" + "../../schemas/x" = "schemas/x".</summary>
    public static string ResolveRelative(string fromFile, string reference)
    {
        var parts = fromFile.Split('/').SkipLast(1).ToList();
        foreach (var segment in reference.Split('/'))
        {
            if (segment == "..") { if (parts.Count > 0) parts.RemoveAt(parts.Count - 1); else return "<outside content>/" + reference; }
            else if (segment != "." && segment.Length > 0) parts.Add(segment);
        }
        return string.Join("/", parts);
    }

    /// <summary>
    /// Reads unquoted, comma-delimited fields with one record per line and the same column count as the header.
    /// The header starts with key, and blank lines after it are ignored. Quoted and multiline fields are invalid.
    /// </summary>
    public static IEnumerable<string> ReadLocKeys(string csvPath)
    {
        var lines = File.ReadAllLines(csvPath);
        if (lines.Length == 0 || !lines[0].StartsWith("key,", StringComparison.Ordinal))
        {
            throw new InvalidDataException(csvPath + ": first line must be the header starting with 'key,'");
        }
        int columnCount = lines[0].Split(',').Length;
        var keys = new List<string>();
        for (int i = 0; i < lines.Length; i++)
        {
            string line = lines[i];
            if (line.Length == 0) continue;
            if (line.Contains('"'))
            {
                throw new InvalidDataException(
                    $"{csvPath}:{i + 1}: quoted fields and multiline records are not supported");
            }

            if (i == 0) continue;
            var fields = line.Split(',');
            if (fields.Length != columnCount)
            {
                throw new InvalidDataException(
                    $"{csvPath}:{i + 1}: expected {columnCount} comma-delimited fields, found {fields.Length}");
            }
            keys.Add(fields[0]);
        }
        return keys;
    }

    public IReadOnlyList<DataFile> Data => _data;

    public List<string> Validate()
    {
        var errors = new List<string>(_preErrors);
        var compiled = new Dictionary<string, JsonSchema>(StringComparer.Ordinal);
        foreach (var (name, text) in _schemas.OrderBy(kv => kv.Key, StringComparer.Ordinal))
        {
            using var doc = JsonDocument.Parse(text);
            var meta = MetaSchemas.Draft202012.Evaluate(doc.RootElement, ListOutput());
            if (!meta.IsValid) errors.AddRange(Describe(name, meta));
            compiled[name] = JsonSchema.FromText(text, new BuildOptions { SchemaRegistry = new SchemaRegistry() });
        }

        var ids = new Dictionary<string, string>(StringComparer.Ordinal);
        var references = new List<(string Location, string Kind, string Target)>();
        var levels = new LevelContentValidator();
        foreach (var file in _data)
        {
            JsonDocument doc;
            try { doc = JsonDocument.Parse(file.Json); }
            catch (JsonException e) { errors.Add($"{file.Path}: invalid JSON: {e.Message}"); continue; }
            using (doc)
            {
                var root = doc.RootElement;
                if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("$schema", out var schemaRef) ||
                    schemaRef.ValueKind != JsonValueKind.String)
                {
                    errors.Add($"{file.Path}: top-level \"$schema\" naming a file in content/schemas is required");
                    continue;
                }
                string schemaPath = ResolveRelative(file.Path, schemaRef.GetString()!);
                if (!compiled.TryGetValue(schemaPath, out var schema))
                {
                    errors.Add($"{file.Path}: unknown schema {schemaRef.GetString()} (resolved to {schemaPath})");
                    continue;
                }
                var result = schema.Evaluate(root, ListOutput());
                if (!result.IsValid) errors.AddRange(Describe(file.Path, result));
                else if (root.TryGetProperty("schemaVersion", out _) &&
                         schemaPath is ("schemas/module.schema.json" or "schemas/layout.schema.json"))
                    levels.Add(schemaPath, file.Path, root.Clone());

                if (root.TryGetProperty("items", out var items) && items.ValueKind == JsonValueKind.Array)
                {
                    int index = 0;
                    foreach (var item in items.EnumerateArray())
                    {
                        string location = $"{file.Path}#/items/{index++}";
                        CollectItem(item, location, ids, references, errors);
                    }
                }
            }
        }

        foreach (var (location, kind, target) in references)
        {
            if (kind == "id" && !ids.ContainsKey(target)) errors.Add($"{location}: reference to missing id '{target}'");
            if (kind == "loc" && !_locKeys.Contains(target)) errors.Add($"{location}: missing loc key '{target}' in loc/strings.csv");
        }
        levels.Validate(errors);
        return errors;
    }

    private static void CollectItem(JsonElement item, string location, Dictionary<string, string> ids,
        List<(string, string, string)> references, List<string> errors)
    {
        if (item.ValueKind != JsonValueKind.Object) return;
        if (!item.TryGetProperty("id", out var idElement) || idElement.ValueKind != JsonValueKind.String)
        {
            errors.Add($"{location}: item without string 'id'");
        }
        else
        {
            string id = idElement.GetString()!;
            if (!IdPattern.IsMatch(id)) errors.Add($"{location}: id '{id}' does not match {IdPattern}");
            if (ids.TryGetValue(id, out var first)) errors.Add($"{location}: duplicate id '{id}' (first at {first})");
            else ids[id] = location;
        }

        CollectReferences(item, location, references);
    }

    /// <summary>Walks nested objects and arrays: a reference three levels deep is still a reference.</summary>
    private static void CollectReferences(JsonElement element, string location, List<(string, string, string)> references)
    {
        if (element.ValueKind == JsonValueKind.Array)
        {
            int i = 0;
            foreach (var child in element.EnumerateArray()) CollectReferences(child, $"{location}/{i++}", references);
            return;
        }
        if (element.ValueKind != JsonValueKind.Object) return;
        foreach (var property in element.EnumerateObject())
        {
            string where = $"{location}/{property.Name}";
            string kind = property.Name.EndsWith("Id", StringComparison.Ordinal) || property.Name.EndsWith("Ids", StringComparison.Ordinal)
                ? "id"
                : property.Name.EndsWith("Key", StringComparison.Ordinal) ? "loc" : "";
            if (kind.Length > 0)
            {
                var values = property.Value.ValueKind == JsonValueKind.Array ? property.Value.EnumerateArray().ToList() : new List<JsonElement> { property.Value };
                foreach (var value in values.Where(v => v.ValueKind == JsonValueKind.String))
                {
                    references.Add((where, kind, value.GetString()!));
                }
            }
            CollectReferences(property.Value, where, references);
        }
    }

    private static EvaluationOptions ListOutput() => new() { OutputFormat = OutputFormat.List };

    private static IEnumerable<string> Describe(string path, EvaluationResults results)
    {
        var all = new List<EvaluationResults> { results };
        if (results.Details != null) all.AddRange(results.Details);
        foreach (var detail in all.Where(d => d.Errors != null))
        {
            foreach (var error in detail.Errors!)
            {
                yield return $"{path}: {detail.InstanceLocation}: {error.Key}: {error.Value}";
            }
        }
    }
}
