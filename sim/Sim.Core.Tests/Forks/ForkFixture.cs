using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Validator;

namespace Sim.Core.Tests.Forks;

/// <summary>One branch of the fork as the fixture declares it, with its tunable length and exposure multiplier.</summary>
internal sealed record ForkBranch(
    string Id,
    IReadOnlyList<string> EdgeIds,
    IReadOnlyList<string> RouteIds,
    IReadOnlyList<string> WaypointNodeIds,
    int TunableLengthMm,
    double GuardExposureMultiplier);

/// <summary>A placed, axis-aligned graph edge in stage millimetres.</summary>
internal sealed record PlacedEdge(string SlotId, string EdgeId, string From, string To, int FromX, int FromZ, int ToX, int ToZ,
    int ClearanceWidthMm, IReadOnlyList<string> RouteIds)
{
    public string Key => SlotId + "." + EdgeId;
    public int LengthMm => Math.Abs(ToX - FromX) + Math.Abs(ToZ - FromZ);
}

/// <summary>
/// Clean fork fixture of ZR-15.1 (<c>feed_yard.fixture.json</c>): skeleton and modules in the content shape, fork data
/// of the ZR-15 record, profile matrix and run parameters. Numbers come from content tunables, not from code.
/// The same JSON feeds Validator L1 (<see cref="ModuleDef"/>) and the T0 Test API (<see cref="ModuleGraph"/>).
/// </summary>
internal sealed class ForkFixture
{
    public const string RelativePath = "sim/Sim.Core.Tests/Forks/feed_yard.fixture.json";
    public const string VariationId = "greybox";
    private const string Crowd = "tag.passage.crowd", Fence = "tag.passage.electric_fence";

    private static readonly string[] TunableInputs =
    [
        "fork/m3_service_length_m.json", "fork/m3_yard_length_m.json",
        "fork/m3_service_guard_exposure_mult.json", "fork/m3_yard_guard_exposure_mult.json",
        "breed/large_white_capsule_width_m.json", "breed/pot_bellied_capsule_width_m.json",
        "body/move_speed_mps.json", "layout/min_routes_per_breed.json",
    ];

    public string FixtureId { get; }
    public ulong Seed { get; }
    public string ForkId { get; }
    /// <summary>Slot-qualified key point id of the safe area that opens the fork (trigger.nodeId).</summary>
    public string TriggerKeyPointId { get; }
    public IReadOnlyList<ForkBranch> Branches { get; }
    public IReadOnlyList<int> PlayerCounts { get; }
    public bool ExpectDistinctRouteIds { get; }
    public int ExpectedLengthDifferenceMm { get; }
    public IReadOnlyList<string> ReportFields { get; }
    public IReadOnlyList<TraversalProfile> Profiles { get; }
    public string GuardKeyPointId { get; }
    public int GuardSightRadiusMm { get; }
    public int StaggerTicks { get; }
    public int TimeLimitTicks { get; }
    public float MoveSpeedMps { get; }
    public int MinRoutesPerProfile { get; }
    public string StageId { get; }
    public string ContentVersion { get; }
    public string GameVersion { get; }
    public SkeletonDef Skeleton { get; }
    public IReadOnlyList<ModuleDef> Modules { get; }
    public IReadOnlyList<PlacedEdge> Edges { get; }

    private readonly Dictionary<string, (int X, int Z)> _origins = new(StringComparer.Ordinal);
    private readonly Dictionary<(string ModuleId, string VariationId), ModuleGraph> _graphs = new();
    private readonly Dictionary<string, (int X, int Z)> _nodes = new(StringComparer.Ordinal);
    private readonly List<SlotPlacement> _placements = new();

    public static JsonObject ReadJson() =>
        JsonNode.Parse(File.ReadAllBytes(Path.Combine(RepoPaths.Root, RelativePath)))!.AsObject();

    public static ForkFixture Load() => new(ReadJson());

    public ForkFixture(JsonObject root, ulong? seed = null)
    {
        FixtureId = Str(root, "fixtureId");
        Seed = seed ?? root["seed"]!.GetValue<ulong>();
        JsonObject fork = root["fork"]!.AsObject();
        ForkId = Str(fork, "id");
        TriggerKeyPointId = Str(fork["trigger"]!, "nodeId");
        Branches = fork["branches"]!.AsArray().Select(b => new ForkBranch(Str(b!, "id"),
            Strs(b!, "edgeIds").ToArray(), Strs(b!, "routeIds").ToArray(), Strs(b!, "waypointNodeIds").ToArray(),
            (int)Math.Round(Tunable(Str(b!, "lengthTunable")) * 1000), Tunable(Str(b!, "guardExposureTunable")))).ToArray();
        JsonObject acceptance = fork["botAcceptance"]!.AsObject();
        PlayerCounts = acceptance["players"]!.AsArray().Select(p => p!.GetValue<int>()).ToArray();
        ExpectDistinctRouteIds = acceptance["expectedDistinctRouteIds"]!.GetValue<bool>();
        ExpectedLengthDifferenceMm = (int)Math.Round(acceptance["expectedLengthDifferenceMeters"]!.GetValue<double>() * 1000);
        ReportFields = Strs(acceptance, "report").ToArray();

        Profiles = root["profiles"]!.AsArray().Select(p => new TraversalProfile(Str(p!, "id"), Str(p!, "sizeClass"),
            (int)Math.Round(Tunable(Str(p!, "widthTunable")) * 1000), 0, Array.Empty<string>())).ToArray();
        GuardKeyPointId = Str(root["guard"]!, "keyPointId");
        GuardSightRadiusMm = root["guard"]!["sightRadiusMm"]!.GetValue<int>();
        StaggerTicks = root["players"]!["staggerSeconds"]!.GetValue<int>() * SimTick.Hz;
        TimeLimitTicks = root["players"]!["timeLimitSeconds"]!.GetValue<int>() * SimTick.Hz;
        MoveSpeedMps = (float)Tunable("body/move_speed_mps.json");
        MinRoutesPerProfile = (int)Tunable("layout/min_routes_per_breed.json");

        JsonObject skeleton = root["skeleton"]!.AsObject();
        StageId = Str(skeleton, "stageId");
        var modulesJson = root["modules"]!.AsArray().Select(m => m!.AsObject()).ToArray();
        Modules = modulesJson.Select(ToModule).ToArray();
        Skeleton = ToSkeleton(skeleton);

        // contentVersion of this run: the ContentVersion manifest over the fixture as loaded and every tunable it reads.
        var inputs = new List<KeyValuePair<string, byte[]>>
        {
            new(RelativePath, Encoding.UTF8.GetBytes(root.ToJsonString())),
        };
        foreach (string tunable in TunableInputs)
            inputs.Add(new("tunables/" + tunable, File.ReadAllBytes(Path.Combine(RepoPaths.Content, "tunables", tunable))));
        ContentVersion = global::Sim.Core.ContentVersion.Compute(inputs);
        GameVersion = typeof(T0World).Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion
            ?? typeof(T0World).Assembly.GetName().Version?.ToString() ?? "unknown";

        var byId = modulesJson.ToDictionary(m => Str(m, "id"), StringComparer.Ordinal);
        var edges = new List<PlacedEdge>();
        foreach (JsonNode? slotNode in skeleton["slots"]!.AsArray())
        {
            string slotId = Str(slotNode!, "slotId");
            if (slotNode!["rotation"]!.GetValue<int>() != 0)
                throw new ArgumentException("The fork fixture places every slot unrotated: " + slotId);
            int[] origin = Ints(slotNode["originMm"]!);
            _origins.Add(slotId, (origin[0], origin[2]));
            string moduleId = Strs(slotNode, "allowedModuleIds").Single();
            JsonObject module = byId[moduleId];
            int[] min = Ints(module["footprint"]!["minMm"]!);
            JsonObject variation = module["variations"]!.AsArray().Single(v => Str(v!, "variationId") == VariationId)!.AsObject();
            _placements.Add(new SlotPlacement(slotId, moduleId, VariationId, 0));

            var local = new Dictionary<string, (int X, int Z)>(StringComparer.Ordinal);
            foreach (JsonNode? n in variation["graph"]!["nodes"]!.AsArray())
            {
                int[] p = Ints(n!["positionMm"]!);
                local.Add(Str(n, "id"), (p[0], p[2]));
                _nodes.Add(slotId + "." + Str(n, "id"), (origin[0] + p[0] - min[0], origin[2] + p[2] - min[2]));
            }
            foreach (JsonNode? e in variation["graph"]!["edges"]!.AsArray())
            {
                string from = Str(e!, "from"), to = Str(e!, "to");
                var a = _nodes[slotId + "." + from];
                var b = _nodes[slotId + "." + to];
                if (a.X != b.X && a.Z != b.Z)
                    throw new ArgumentException($"Fixture edge {slotId}.{Str(e!, "id")} is not axis-aligned");
                edges.Add(new PlacedEdge(slotId, Str(e!, "id"), from, to, a.X, a.Z, b.X, b.Z,
                    e!["clearanceMm"]!["width"]!.GetValue<int>(), Strs(e!, "routeIds").ToArray()));
            }
            _graphs[(moduleId, VariationId)] = new ModuleGraph(moduleId, VariationId,
                min[0], min[2], module["footprint"]!["maxMm"]![0]!.GetValue<int>(), module["footprint"]!["maxMm"]![2]!.GetValue<int>(),
                local.Select(kv => new ModuleGraphNode(kv.Key, kv.Value.X, kv.Value.Z)),
                variation["graph"]!["edges"]!.AsArray().Select(e => new ModuleGraphEdge(Str(e!, "from"), Str(e!, "to"),
                    e!["clearanceMm"]!["width"]!.GetValue<int>())),
                variation["keyPoints"]!.AsArray().Select(k => new ModuleKeyPoint(Str(k!, "id"), Str(k!, "nodeId"), Str(k!, "type"))));
        }
        Edges = edges;
    }

    public ForkBranch Branch(string id) => Branches.Single(b => b.Id == id);

    /// <summary>Stage position of a slot-qualified node ("slotId.nodeId").</summary>
    public (int X, int Z) Node(string key) => _nodes[key];

    /// <summary>Slot that owns the fork (the trigger key point's slot).</summary>
    public string ForkSlotId => TriggerKeyPointId.Substring(0, TriggerKeyPointId.IndexOf('.'));

    public static string ContextHash(string profileId, int players) => Convert.ToHexStringLower(SHA256.HashData(
        Encoding.UTF8.GetBytes(FormattableString.Invariant($"{{\"players\":{players},\"profile\":\"{profileId}\"}}"))));

    public LayoutDescriptor Layout(string profileId, int players) =>
        new LayoutGenerator(StageId, ContentVersion, _placements, _placements).Generate(Seed, ContextHash(profileId, players), _ => null).Layout;

    /// <summary>
    /// Test API stage over the fixture. Its validator is the catalog check, so a bot run on a broken fixture still
    /// happens and reports its own failure; Validator L1 runs separately (<see cref="ValidateL1"/>).
    /// </summary>
    public T0Stage Stage(string profileId, int players)
    {
        var skeletonSlots = Skeleton.Slots.Select(s => (s.SlotId, s.Rotation, s.AllowedModuleIds.ToArray())).ToArray();
        var modules = Modules.ToDictionary(m => m.Id,
            m => m.Variations.Select(v => (v.VariationId, v.AllowedRotations.ToArray())).ToArray(), StringComparer.Ordinal);
        return new T0Stage(StageId, ContentVersion, ContextHash(profileId, players),
            LayoutGenerator.FromSkeleton(StageId, ContentVersion, skeletonSlots, modules, _placements),
            new CatalogLayoutCheck(StageId, skeletonSlots, modules), _origins, _graphs, Skeleton.EntrySlotId, Skeleton.ExitSlotId);
    }

    /// <summary>
    /// Validator L1 on the fixture layout. Before the choice both branches are open and every profile needs
    /// <see cref="MinRoutesPerProfile"/> routes (ADR-004); after locking <paramref name="lockedBranchId"/> the other
    /// branch's edges are closed for the rest of the stage and every profile still needs a path to the exit.
    /// </summary>
    public ValidationReport ValidateL1(string? lockedBranchId)
    {
        var closed = new List<string>();
        if (lockedBranchId != null)
        {
            var otherRoutes = Branches.Where(b => b.Id != lockedBranchId).SelectMany(b => b.RouteIds)
                .Except(Branch(lockedBranchId).RouteIds, StringComparer.Ordinal).ToHashSet(StringComparer.Ordinal);
            closed.AddRange(Edges.Where(e => e.RouteIds.Any(otherRoutes.Contains)).Select(e => e.SlotId + "/" + e.EdgeId));
        }
        var rules = new ValidatorRules(lockedBranchId == null ? MinRoutesPerProfile : 1, [Crowd, Fence], [], ["objective"], false);
        return new LevelValidatorL1(Skeleton, Modules, rules).Validate(Layout("l1", 1), new ValidationContext(Profiles, closed));
    }

    private static double Tunable(string relative) =>
        JsonNode.Parse(File.ReadAllBytes(Path.Combine(RepoPaths.Content, "tunables", relative)))!["value"]!.GetValue<double>();

    private static string Str(JsonNode node, string key) => node[key]!.GetValue<string>();

    private static int[] Ints(JsonNode node) => node.AsArray().Select(v => v!.GetValue<int>()).ToArray();

    private static IEnumerable<string> Strs(JsonNode node, string key) => node[key]!.AsArray().Select(v => v!.GetValue<string>());

    private static MmPoint Point(JsonNode node)
    {
        var a = node.AsArray();
        return new MmPoint(a[0]!.GetValue<int>(), a[1]!.GetValue<int>(), a[2]!.GetValue<int>());
    }

    private static SocketDirection Direction(string value) => value switch
    {
        "east" => SocketDirection.East, "south" => SocketDirection.South,
        "west" => SocketDirection.West, "north" => SocketDirection.North,
        _ => throw new ArgumentException(value),
    };

    private static ModuleDef ToModule(JsonObject m) => new(Str(m, "id"), Point(m["footprint"]!["minMm"]!), Point(m["footprint"]!["maxMm"]!),
        m["sockets"]!.AsArray().Select(s => new SocketDef(Str(s!, "id"), Str(s!, "type"), Point(s!["positionMm"]!), Direction(Str(s!, "direction")))),
        m["variations"]!.AsArray().Select(v => new VariationDef(Str(v!, "variationId"),
            v!["allowedRotations"]!.AsArray().Select(r => r!.GetValue<int>()),
            v["graph"]!["nodes"]!.AsArray().Select(n => new NodeDef(Str(n!, "id"), n!["socketId"]?.GetValue<string>())),
            v["graph"]!["edges"]!.AsArray().Select(e => new EdgeDef(Str(e!, "id"), Str(e!, "from"), Str(e!, "to"),
                e!["requirements"]!.AsArray().Select(r => new RequirementDef(Str(r!, "tagId"),
                    r!["params"]?["crowd_verified"]?.GetValue<bool>() ?? false)),
                e["clearanceMm"]!["width"]!.GetValue<int>(), e["clearanceMm"]!["height"]!.GetValue<int>(), Strs(e, "routeIds"))),
            v["keyPoints"]!.AsArray().Select(k => new KeyPointDef(Str(k!, "id"), Str(k!, "nodeId"), Str(k!, "type"))),
            v["guardVisibility"]!.AsArray().Select(g => new GuardVisibilityDef(Str(g!, "guardId"), Strs(g!, "visiblePointIds"))))));

    private static SkeletonDef ToSkeleton(JsonObject s) => new(Str(s, "stageId"), Str(s, "entrySlotId"), Str(s, "exitSlotId"),
        s["slots"]!.AsArray().Select(x => new SkeletonSlotDef(Str(x!, "slotId"), Strs(x!, "allowedModuleIds"),
            Point(x!["originMm"]!), x["rotation"]!.GetValue<int>())),
        s["connections"]!.AsArray().Select(c => new SkeletonConnectionDef(Str(c!, "id"),
            Str(c!["from"]!, "slotId"), Str(c["from"]!, "socketId"), Str(c["to"]!, "slotId"), Str(c["to"]!, "socketId"), Str(c, "type"))));
}
