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
using Sim.Core.Validator;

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
    internal required SkeletonDef Skeleton { get; init; }
    internal required ModuleDef[] Modules { get; init; }
    internal required JsonElement[] Measures { get; init; }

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
        double TunableValue(string group, string name) =>
            Read(Path.Combine(content, "tunables", group, name + ".json")).GetProperty("value").GetDouble();
        float Tunable(string group, string name) =>
            Read(Path.Combine(content, "tunables", group, name + ".json")).GetProperty("value").GetSingle();

        // Countermeasure catalog (R33, ADR-004 ZR-13): replacement variations never enter the base pool, so a replacement
        // in a layout means the measure was applied; the L1 context reads it from the layout itself.
        string measuresDir = Path.Combine(content, "data", "countermeasures");
        var measures = (Directory.Exists(measuresDir)
                ? Directory.GetFiles(measuresDir, "*.json").Order(StringComparer.Ordinal).Select(Read)
                : Enumerable.Empty<JsonElement>()).ToArray();
        var countermeasures = measures
            .Select(c => new CountermeasureVariant(c.GetProperty("target").GetProperty("moduleId").GetString()!,
                c.GetProperty("target").GetProperty("variationId").GetString()!,
                c.GetProperty("effect").GetProperty("replacementVariationId").GetString()!)).ToArray();

        var skeletonSlots = slots.Select(s => (s.SlotId, s.Rotation, s.Allowed)).ToArray();
        var generator = LayoutGenerator.FromSkeleton(stageId, version, skeletonSlots, modules, reserve,
            excludedFromBasePool: countermeasures.Select(m => (m.ModuleId, m.ReplacementVariationId)));
        var (contextJson, contextHash) = GenerationContext(players);

        // Validator L1 (ADR-004) on the same catalog. Profiles: the M3 presets of killtest R7 with widths from tunables,
        // the same matrix as the ValidatorL1Tests fixture until the profile matrix lives in content (ADR-004).
        int WidthMm(string breed) => (int)Math.Round(TunableValue("breed", breed + "_capsule_width_m") * 1000);
        var profiles = new[]
        {
            new TraversalProfile("breed.large_white", "large", WidthMm("large_white"), 0,
                ["tag.passage.latch", "tag.passage.soft_ground", "tag.passage.high_threshold"]),
            new TraversalProfile("breed.pot_bellied", "small", WidthMm("pot_bellied"), 0,
                ["tag.passage.narrow_gap", "tag.passage.soft_ground", "tag.passage.high_threshold"]),
        };
        var rules = new ValidatorRules((int)TunableValue("layout", "min_routes_per_breed"),
            ["tag.passage.crowd", "tag.passage.electric_fence"], [], ["spawn", "exit"], true);
        var definition = ToSkeletonDef(skeleton);
        var definitions = moduleFiles.Select(ToModuleDef).ToArray();
        var l1 = new LevelValidatorL1(definition, definitions, rules);
        var validator = new T0LevelValidator(l1, new ValidationContext(profiles), countermeasures);

        var stage = new T0Stage(stageId, version, contextHash, generator, validator,
            origins, graphs, skeleton.GetProperty("entrySlotId").GetString()!, skeleton.GetProperty("exitSlotId").GetString()!,
            contextHashForPlayers: count => count == players ? contextHash : GenerationContext(count).Hash);
        var config = new T0Config(players, siblings, model, Tunable("body", "move_speed_mps"),
            Tunable("body", "feed_weight_gain_kg"), Tunable("sibling", "offscreen_growth_factor"));

        return new StageCatalog
        {
            ContentDir = content,
            Skeleton = definition,
            Modules = definitions,
            Measures = measures,
            ContentVersion = version,
            SkeletonId = skeleton.GetProperty("skeletonId").GetString()!,
            Stage = stage,
            Config = config,
            ContextJson = contextJson,
        };
    }

    // Keep the batch report and per-load generation on the same canonical input.
    private static (string Json, string Hash) GenerationContext(int players)
    {
        string json = $"{{\"players\":{players}}}";
        return (json, Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(json))));
    }

    public (LayoutDescriptor Layout, string? AppliedId, FarmMemoryLedger Ledger) SecondRun(ulong seed, bool observeGap)
    {
        var entry = Measures.Single(item => Str(item, "id") == "countermeasure.welded_gap_v1");
        var target = entry.GetProperty("target");
        if (Str(target, "stageId") != Stage.StageId) throw new ArgumentException("B9 requires the gap stage");
        var rule = new CountermeasureRule(Str(entry, "id"), Str(entry.GetProperty("trigger"), "escape_tag"),
            entry.GetProperty("durationRuns").GetInt32());
        var ledger = new FarmMemoryLedger();
        if (!ledger.TryFinalizeRun(1, observeGap ? ["tag.passage.narrow_gap"] : [], [], [rule]))
            throw new InvalidOperationException("Cannot finalize B9 run 1");
        var baseline = Stage.Generate(seed).Layout;
        var context = ((T0LevelValidator)Stage.Validator).ContextFor(baseline);
        var litter = new ValidationContext([context.Profiles.Single(profile => profile.SizeClass == "small")]);
        var result = CountermeasureSlotBinder.ApplyForLitter(baseline, ledger,
            [(rule, Str(target, "moduleId"), Str(target, "variationId"), Strs(target, "passageEdgeIds").ToArray(),
                Str(entry.GetProperty("effect"), "replacementVariationId"))], Skeleton, Modules, litter, Stage.Validator.Validate);
        return (result.Layout, result.AppliedId, ledger);
    }

    private static JsonElement Read(string path) => JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(path));

    private static string Str(JsonElement e, string key) => e.GetProperty(key).GetString()!;
    private static IEnumerable<string> Strs(JsonElement e, string key) => e.GetProperty(key).EnumerateArray().Select(v => v.GetString()!);
    private static IEnumerable<JsonElement> Items(JsonElement e, string key) => e.GetProperty(key).EnumerateArray();

    private static MmPoint Point(JsonElement a) => new(a[0].GetInt32(), a[1].GetInt32(), a[2].GetInt32());

    private static SocketDirection Direction(string value) => value switch
    {
        "east" => SocketDirection.East, "south" => SocketDirection.South,
        "west" => SocketDirection.West, "north" => SocketDirection.North,
        _ => throw new ArgumentException("Unknown socket direction " + value),
    };

    /// <summary>Module file (module.schema.json) as the L1 model: sockets, variation graphs, key points, guard visibility.</summary>
    private static ModuleDef ToModuleDef(JsonElement m) => new(Str(m, "id"),
        Point(m.GetProperty("footprint").GetProperty("minMm")), Point(m.GetProperty("footprint").GetProperty("maxMm")),
        Items(m, "sockets").Select(s => new SocketDef(Str(s, "id"), Str(s, "type"), Point(s.GetProperty("positionMm")), Direction(Str(s, "direction")))),
        Items(m, "variations").Select(v => new VariationDef(Str(v, "variationId"),
            Items(v, "allowedRotations").Select(r => r.GetInt32()),
            Items(v.GetProperty("graph"), "nodes").Select(n => new NodeDef(Str(n, "id"),
                n.TryGetProperty("socketId", out JsonElement socket) && socket.ValueKind == JsonValueKind.String ? socket.GetString() : null)),
            Items(v.GetProperty("graph"), "edges").Select(e => new EdgeDef(Str(e, "id"), Str(e, "from"), Str(e, "to"),
                Items(e, "requirements").Select(ToRequirement),
                e.GetProperty("clearanceMm").GetProperty("width").GetInt32(), e.GetProperty("clearanceMm").GetProperty("height").GetInt32(),
                Strs(e, "routeIds"))),
            Items(v, "keyPoints").Select(k => new KeyPointDef(Str(k, "id"), Str(k, "nodeId"), Str(k, "type"))),
            Items(v, "guardVisibility").Select(g => new GuardVisibilityDef(Str(g, "guardId"), Strs(g, "visiblePointIds"))))));

    private static RequirementDef ToRequirement(JsonElement requirement)
    {
        string tag = Str(requirement, "tagId");
        if (!requirement.TryGetProperty("params", out var parameters)) return new RequirementDef(tag);
        return new RequirementDef(tag,
            verified: parameters.TryGetProperty("crowd_verified", out var verified) && verified.GetBoolean(),
            latchSplint: parameters.TryGetProperty("latch_splint", out var splint) && splint.GetBoolean());
    }

    private static SkeletonDef ToSkeletonDef(JsonElement s) => new(Str(s, "stageId"), Str(s, "entrySlotId"), Str(s, "exitSlotId"),
        Items(s, "slots").Select(x => new SkeletonSlotDef(Str(x, "slotId"), Strs(x, "allowedModuleIds"),
            Point(x.GetProperty("originMm")), x.GetProperty("rotation").GetInt32())),
        Items(s, "connections").Select(c => new SkeletonConnectionDef(Str(c, "id"),
            Str(c.GetProperty("from"), "slotId"), Str(c.GetProperty("from"), "socketId"),
            Str(c.GetProperty("to"), "slotId"), Str(c.GetProperty("to"), "socketId"), Str(c, "type"))));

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
