using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Sim.Core;
using Sim.Core.Bots;
using Sim.Core.LevelGen;

namespace Sim.Runner;

/// <summary>Reads the stage catalog (skeleton, module graphs, tunables) from the content folder for T0 modes.</summary>
internal sealed class StageCatalog
{
    public required string ContentDir { get; init; }
    public required string ContentVersion { get; init; }
    public required string SkeletonId { get; init; }
    public required T0Stage Stage { get; init; }
    public required T0Config Config { get; init; }
    public required string ContextJson { get; init; }

    /// <summary>The stage folder holds a single skeleton for now: content/data/modules/stage1.skeleton.json.</summary>
    public static StageCatalog Load(string? contentDir, string stageId, int players, int siblings, SiblingModel model)
    {
        string content = contentDir ?? FindContent();
        string modulesDir = Path.Combine(content, "data", "modules");
        JsonElement skeleton = Read(Path.Combine(modulesDir, "stage1.skeleton.json"));
        if (skeleton.GetProperty("stageId").GetString() != stageId)
            throw new ArgumentException($"Unknown stage {stageId}; the catalog has {skeleton.GetProperty("stageId").GetString()}");

        var slots = skeleton.GetProperty("slots").EnumerateArray().Select(s =>
            (SlotId: s.GetProperty("slotId").GetString()!, Rotation: s.GetProperty("rotation").GetInt32(),
                Allowed: s.GetProperty("allowedModuleIds").Deserialize<string[]>()!,
                Origin: s.GetProperty("originMm").Deserialize<int[]>()!)).ToArray();
        var origins = slots.ToDictionary(s => s.SlotId, s => (s.Origin[0], s.Origin[2]), StringComparer.Ordinal);

        var moduleFiles = Directory.GetFiles(modulesDir, "*.module.json").Order(StringComparer.Ordinal).Select(Read).ToArray();
        var modules = new Dictionary<string, (string VariationId, int[] AllowedRotations)[]>(StringComparer.Ordinal);
        var graphs = new Dictionary<(string ModuleId, string VariationId), ModuleGraph>();
        foreach (JsonElement module in moduleFiles)
        {
            string id = module.GetProperty("id").GetString()!;
            int[] min = module.GetProperty("footprint").GetProperty("minMm").Deserialize<int[]>()!;
            int[] max = module.GetProperty("footprint").GetProperty("maxMm").Deserialize<int[]>()!;
            var variations = new List<(string, int[])>();
            foreach (JsonElement v in module.GetProperty("variations").EnumerateArray())
            {
                string variation = v.GetProperty("variationId").GetString()!;
                variations.Add((variation, v.GetProperty("allowedRotations").Deserialize<int[]>()!));
                JsonElement graph = v.GetProperty("graph");
                var nodes = graph.GetProperty("nodes").EnumerateArray().Select(n =>
                {
                    int[] p = n.GetProperty("positionMm").Deserialize<int[]>()!;
                    return new ModuleGraphNode(n.GetProperty("id").GetString()!, p[0], p[2]);
                });
                var edges = graph.GetProperty("edges").EnumerateArray().Select(e => new ModuleGraphEdge(
                    e.GetProperty("from").GetString()!, e.GetProperty("to").GetString()!,
                    e.GetProperty("clearanceMm").GetProperty("width").GetInt32()));
                var keyPoints = v.GetProperty("keyPoints").EnumerateArray().Select(k => new ModuleKeyPoint(
                    k.GetProperty("id").GetString()!, k.GetProperty("nodeId").GetString()!, k.GetProperty("type").GetString()!));
                graphs.Add((id, variation), new ModuleGraph(id, variation, min[0], min[2], max[0], max[2], nodes, edges, keyPoints));
            }
            modules.Add(id, variations.ToArray());
        }

        JsonElement reserveLayout = Read(Path.Combine(modulesDir, "stage1-skeleton-example.layout.json"));
        var reserve = reserveLayout.GetProperty("slots").EnumerateArray().Select(s => new SlotPlacement(
            s.GetProperty("slotId").GetString()!, s.GetProperty("moduleId").GetString()!,
            s.GetProperty("variationId").GetString()!, s.GetProperty("rotation").GetInt32())).ToArray();

        string version = Sim.Core.ContentVersion.Compute(Directory.EnumerateFiles(content, "*", SearchOption.AllDirectories)
            .Select(p => KeyValuePair.Create(Path.GetRelativePath(content, p), File.ReadAllBytes(p))));
        var skeletonSlots = slots.Select(s => (s.SlotId, s.Rotation, s.Allowed)).ToArray();
        var generator = LayoutGenerator.FromSkeleton(stageId, version, skeletonSlots, modules, reserve);
        // Generation context: the inputs besides the catalog that may change the layout. Canonical JSON, sorted keys.
        string contextJson = $"{{\"players\":{players}}}";
        string contextHash = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(contextJson)));
        var stage = new T0Stage(stageId, version, contextHash, generator, new CatalogLayoutCheck(stageId, skeletonSlots, modules),
            origins, graphs, skeleton.GetProperty("entrySlotId").GetString()!, skeleton.GetProperty("exitSlotId").GetString()!);

        float Tunable(string group, string name) =>
            Read(Path.Combine(content, "tunables", group, name + ".json")).GetProperty("value").GetSingle();
        var config = new T0Config(players, siblings, model, Tunable("body", "move_speed_mps"),
            Tunable("body", "feed_weight_gain_kg"), Tunable("sibling", "offscreen_growth_factor"));

        return new StageCatalog
        {
            ContentDir = content,
            ContentVersion = version,
            SkeletonId = skeleton.GetProperty("skeletonId").GetString()!,
            Stage = stage,
            Config = config,
            ContextJson = contextJson,
        };
    }

    private static JsonElement Read(string path) => JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(path));

    /// <summary>content/ next to sim/Sim.sln above the binaries or the working directory.</summary>
    private static string FindContent()
    {
        foreach (string start in new[] { AppContext.BaseDirectory, Directory.GetCurrentDirectory() })
        {
            for (var dir = new DirectoryInfo(start); dir != null; dir = dir.Parent)
            {
                if (File.Exists(Path.Combine(dir.FullName, "sim", "Sim.sln")))
                    return Path.Combine(dir.FullName, "content");
            }
        }
        throw new IOException("content/ not found: pass --content DIR");
    }

    /// <summary>
    /// Rebuild a descriptor from its JSON form (the API load and validate commands). Only the current descriptor
    /// format and generator are accepted; the catalog version is checked by the session (ADR-004).
    /// </summary>
    public static LayoutDescriptor ParseLayout(JsonElement json)
    {
        if (!json.TryGetProperty("schemaVersion", out JsonElement schema) || schema.ValueKind != JsonValueKind.Number ||
            !schema.TryGetInt32(out int schemaVersion) || schemaVersion != 1)
            throw new ArgumentException("Unsupported layout schemaVersion; expected 1");
        if (!json.TryGetProperty("generatorVersion", out JsonElement generator) || generator.ValueKind != JsonValueKind.String ||
            generator.GetString() != LayoutDescriptor.GeneratorVersion)
            throw new ArgumentException("Unsupported layout generatorVersion; expected " + LayoutDescriptor.GeneratorVersion);
        var slots = json.GetProperty("slots").EnumerateArray().Select(s => new SlotPlacement(
            s.GetProperty("slotId").GetString()!, s.GetProperty("moduleId").GetString()!,
            s.GetProperty("variationId").GetString()!, s.GetProperty("rotation").GetInt32())).ToArray();
        int? rain = null;
        if (json.TryGetProperty("conditions", out JsonElement conditions))
        {
            foreach (JsonElement c in conditions.EnumerateArray())
            {
                if (c.GetProperty("id").GetString() != "weather.rain")
                    throw new ArgumentException("Unknown layout condition " + c.GetProperty("id").GetString());
                rain = c.GetProperty("params").GetProperty("intensity").GetInt32();
            }
        }
        string seedText = json.GetProperty("runSeed").GetString()!;
        if (!ulong.TryParse(seedText, System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out ulong seed))
            throw new ArgumentException("runSeed must be an unsigned 64-bit integer string");
        // Each slot has exactly one candidate, so the generator returns this very descriptor in canonical order.
        var single = new LayoutGenerator(json.GetProperty("stageId").GetString()!, json.GetProperty("contentVersion").GetString()!, slots, slots);
        return single.Generate(seed, json.GetProperty("generationContextHash").GetString()!, _ => null, rain).Layout;
    }
}
