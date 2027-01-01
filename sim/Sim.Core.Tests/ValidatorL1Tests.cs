using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Sim.Core.LevelGen;
using Sim.Core.Bots;
using Sim.Core.Validator;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// Validator L1 (B4.3) on the real stage 1 catalog. Sensitivity: every broken level is caught, the intact one passes.
/// The profile matrix is a test fixture until the content matrix exists (ADR-004): breeds and widths of killtest R7,
/// widths read from tunables; permission tags are chosen so every authored route has a user.
/// </summary>
public class ValidatorL1Tests(ITestOutputHelper output)
{
    private const string Crowd = "tag.passage.crowd", Fence = "tag.passage.electric_fence";
    private static readonly string Version = new('a', 64);
    private static readonly string Context = Convert.ToHexStringLower(SHA256.HashData("{}"u8));
    private static string Modules => Path.Combine(RepoPaths.Content, "data", "modules");
    private static string Golden => Path.Combine(RepoPaths.Root, "sim", "Sim.Core.Tests", "ValidatorL1Tests.golden.json");

    private static JsonNode ReadNode(string path) => JsonNode.Parse(File.ReadAllBytes(path))!;
    private static double Tunable(string relative) =>
        ReadNode(Path.Combine(RepoPaths.Content, "tunables", relative)).AsObject()["value"]!.GetValue<double>();

    /// <summary>Mutable copy of the content inputs. Each sensitivity case edits it, then <see cref="Validate"/> runs L1.</summary>
    internal sealed class Fixture
    {
        public readonly SortedDictionary<string, JsonNode> Modules = new(StringComparer.Ordinal);
        public readonly JsonNode Skeleton;
        public readonly JsonNode Reserve;
        public readonly List<TraversalProfile> Profiles;
        public readonly List<string> Closed = new(), Blocked = new();
        public List<string> VerifiedMandatory = new();
        public int MinRoutes;

        public Fixture()
        {
            foreach (string file in Directory.GetFiles(ValidatorL1Tests.Modules, "*.module.json"))
            {
                var module = ReadNode(file);
                Modules.Add(module["id"]!.GetValue<string>(), module);
            }
            Skeleton = ReadNode(Path.Combine(ValidatorL1Tests.Modules, "stage1.skeleton.json"));
            Reserve = ReadNode(Path.Combine(ValidatorL1Tests.Modules, "stage1-skeleton-example.layout.json"));
            int Mm(string tunable) => (int)Math.Round(Tunable(tunable) * 1000);
            Profiles =
            [
                new("breed.large_white", "large", Mm("breed/large_white_capsule_width_m.json"), 0,
                    ["tag.passage.latch", "tag.passage.soft_ground", "tag.passage.high_threshold"]),
                new("breed.pot_bellied", "small", Mm("breed/pot_bellied_capsule_width_m.json"), 0,
                    ["tag.passage.narrow_gap", "tag.passage.soft_ground", "tag.passage.high_threshold"]),
            ];
            MinRoutes = (int)Tunable("layout/min_routes_per_breed.json");
        }

        public JsonObject Variation(string moduleId) => Modules[moduleId]["variations"]![0]!.AsObject();
        public JsonArray Edges(string moduleId) => Variation(moduleId)["graph"]!["edges"]!.AsArray();
        public JsonObject Edge(string moduleId, string edgeId) =>
            Edges(moduleId).Single(e => e!["id"]!.GetValue<string>() == edgeId)!.AsObject();

        public ValidatorRules Rules() => new(MinRoutes, [Crowd, Fence], VerifiedMandatory, ["spawn", "exit"], true);

        public LevelValidatorL1 Validator(bool shuffle = false) =>
            new(ToSkeleton(Skeleton, shuffle), (shuffle ? Modules.Values.Reverse() : Modules.Values).Select(ToModule), Rules());

        public LayoutDescriptor Layout(ulong seed = 0)
        {
            var slots = Reserve["slots"]!.AsArray().Select(s => new SlotPlacement(s!["slotId"]!.GetValue<string>(),
                s["moduleId"]!.GetValue<string>(), s["variationId"]!.GetValue<string>(), s["rotation"]!.GetValue<int>())).ToArray();
            var generator = new LayoutGenerator(Skeleton["stageId"]!.GetValue<string>(), Version, slots, slots);
            return generator.Generate(seed, Context, _ => null).Layout;
        }

        public ValidationContext Ctx(bool shuffle = false) =>
            new(shuffle ? Enumerable.Reverse(Profiles) : Profiles, Closed, Blocked);

        public ValidationReport Validate() => Validator().Validate(Layout(), Ctx());

        public void MakeDryRouteShared()
        {
            foreach (var variation in Modules["module.mud_crossing"]["variations"]!.AsArray())
            foreach (var edge in variation!["graph"]!["edges"]!.AsArray().Where(edge => Strs(edge!, "routeIds").Contains("route.dry")))
            {
                edge!["clearanceMm"]!["width"] = 1200;
                edge["requirements"] = new JsonArray();
            }
        }
    }

    /// <summary>Countermeasure catalog of content/data/countermeasures: base and replacement variation per module.</summary>
    internal static CountermeasureVariant[] Countermeasures() =>
        Directory.GetFiles(Path.Combine(RepoPaths.Content, "data", "countermeasures"), "*.json").Order(StringComparer.Ordinal)
            .Select(ReadNode).Select(c => new CountermeasureVariant(Str(c["target"]!, "moduleId"), Str(c["target"]!, "variationId"),
                Str(c["effect"]!, "replacementVariationId"))).ToArray();

    /// <summary>Working-path validator of the T0 stage: the L1 context plus the countermeasure catalog.</summary>
    internal static T0LevelValidator StageOneValidator()
    {
        var fixture = new Fixture();
        return new T0LevelValidator(fixture.Validator(), fixture.Ctx(), Countermeasures());
    }

    [Fact]
    public void ClosedExitsRejectSavedAndGeneratedLayoutsWithoutReplacingTheWorld()
    {
        var stage = T0Content.Build();
        var session = new T0Session([stage]);
        var world = session.Load(stage.StageId);
        var saved = session.Layout!;
        var fixture = new Fixture();
        Break(fixture, "farm_memory_closes_last_exit");
        stage.UseValidator(new T0LevelValidator(fixture.Validator(), fixture.Ctx()));

        var rejection = session.Validate(saved).Rejection;
        Assert.NotNull(rejection);
        Assert.Equal(fixture.Validator().Validate(saved, fixture.Ctx()).ToRejection()!.Reason, rejection.Reason);
        Assert.Null(rejection.SlotId);
        Assert.Throws<ArgumentException>(() => session.Load(saved));
        Assert.Throws<LayoutGenerationException>(() => session.Load(stage.StageId));
        Assert.Same(world, session.World);
        Assert.Same(saved, session.Layout);
    }

    private static MmPoint Point(JsonNode node)
    {
        var a = node.AsArray();
        return new MmPoint(a[0]!.GetValue<int>(), a[1]!.GetValue<int>(), a[2]!.GetValue<int>());
    }

    private static string Str(JsonNode node, string key) => node[key]!.GetValue<string>();
    private static IEnumerable<string> Strs(JsonNode node, string key) => node[key]!.AsArray().Select(v => v!.GetValue<string>());

    private static SocketDirection Direction(string value) => value switch
    {
        "east" => SocketDirection.East, "south" => SocketDirection.South,
        "west" => SocketDirection.West, "north" => SocketDirection.North,
        _ => throw new ArgumentException(value),
    };

    internal static ModuleDef ToModule(JsonNode m) => new(Str(m, "id"), Point(m["footprint"]!["minMm"]!), Point(m["footprint"]!["maxMm"]!),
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

    internal static SkeletonDef ToSkeleton(JsonNode s, bool shuffle)
    {
        var slots = s["slots"]!.AsArray().Select(x => new SkeletonSlotDef(Str(x!, "slotId"), Strs(x!, "allowedModuleIds"),
            Point(x!["originMm"]!), x["rotation"]!.GetValue<int>()));
        var connections = s["connections"]!.AsArray().Select(c => new SkeletonConnectionDef(Str(c!, "id"),
            Str(c!["from"]!, "slotId"), Str(c["from"]!, "socketId"), Str(c["to"]!, "slotId"), Str(c["to"]!, "socketId"), Str(c, "type")));
        return new SkeletonDef(Str(s, "stageId"), Str(s, "entrySlotId"), Str(s, "exitSlotId"),
            shuffle ? slots.Reverse() : slots, shuffle ? connections.Reverse() : connections);
    }

    private static string Text(ValidationReport report) => Encoding.UTF8.GetString(report.CanonicalBytes());

    [Fact]
    public void IntactStageOnePassesWithRoutesPerBreed()
    {
        var report = new Fixture().Validate();
        output.WriteLine(Text(report));
        Assert.True(report.Passed, Text(report));
        Assert.Null(report.ToRejection());
        var large = report.Profiles.Single(p => p.ProfileId == "breed.large_white");
        var small = report.Profiles.Single(p => p.ProfileId == "breed.pot_bellied");
        Assert.Contains("route.latch", large.MandatoryRoutes);
        Assert.DoesNotContain("route.gap", large.MandatoryRoutes);
        Assert.Contains("route.gap", small.MandatoryRoutes);
        Assert.DoesNotContain("route.latch", small.MandatoryRoutes);
    }

    [Fact]
    public void WeldedGapKeepsMainRouteButRejectsLossOfLastSmallRoute()
    {
        // Countermeasure countermeasure.welded_gap_v1: the gap variation replaces the base one in the fence_gap slot (R33).
        var fixture = new Fixture();
        fixture.MakeDryRouteShared();
        Assert.True(fixture.Validate().Passed);
        WeldFenceGap(fixture);
        var withMeasure = fixture.Ctx().WithCountermeasures([new CountermeasureSlot("fence_gap", "greybox")]);
        var report = fixture.Validator().Validate(fixture.Layout(), withMeasure);
        output.WriteLine(Text(report));
        Assert.Equal(2, report.Profiles.Count);
        Assert.All(report.Profiles, p => Assert.True(p.ReachesExit));
        Assert.All(report.Profiles, p => Assert.Contains("route.main", p.MandatoryRoutes));
        Assert.All(report.Profiles, p => Assert.DoesNotContain("route.gap", p.MandatoryRoutes.Concat(p.OptionalRoutes)));
        // Decision (FU-L1-COUNTERMEASURE-SIZECLASS, ADR-004 ZR-13): L1 checks the substituted layout with every guarantee.
        // Welding removes the only route exclusive to the small class, so the measure on this stage is a content error;
        // the base layout passes, so the cause is attributed to the countermeasure slot.
        var issue = Assert.Single(report.Issues);
        Assert.Equal("countermeasure.removes_exclusive_route", issue.Code);
        Assert.Equal("fence_gap", issue.SlotId);
        Assert.Equal("small", issue.Subject);
        Assert.Equal("countermeasure.removes_exclusive_route: small", report.ToRejection()!.Reason);
        Assert.Equal("fence_gap", report.ToRejection()!.SlotId);
        // Without the countermeasure context the same layout is rejected by the plain size-class rule.
        var plain = Assert.Single(fixture.Validate().Issues);
        Assert.Equal("sizeclass.no_exclusive_route", plain.Code);
        Assert.Equal("small", plain.Subject);
    }

    [Fact]
    public void CountermeasureContextOnCleanLayoutPasses()
    {
        // The countermeasure context alone adds no issue: with the base variation still in the slot (no route closed) the
        // substituted layout and its base are both clean, so the exclusive-route rule has no false positive.
        var fixture = new Fixture();
        var report = fixture.Validator().Validate(fixture.Layout(),
            fixture.Ctx().WithCountermeasures([new CountermeasureSlot("fence_gap", "greybox")]));
        Assert.True(report.Passed, Text(report));
    }

    [Fact]
    public void CountermeasureDoesNotHideBaseLayoutWithoutExclusiveRoute()
    {
        // Base content already broken: the greybox gap is wide and untagged, so the large class shares route.gap and the
        // small class has no exclusive route before any measure. The measure is not the cause, so both the base issue and
        // the plain size-class issue of the substituted layout are reported.
        var fixture = new Fixture();
        Break(fixture, "gap_widened_without_tag");
        var broken = Assert.Single(fixture.Validate().Issues);
        Assert.Equal("sizeclass.no_exclusive_route", broken.Code);
        WeldFenceGap(fixture);
        var report = fixture.Validator().Validate(fixture.Layout(),
            fixture.Ctx().WithCountermeasures([new CountermeasureSlot("fence_gap", "greybox")]));
        output.WriteLine(Text(report));
        Assert.Equal(2, report.Issues.Count);
        Assert.All(report.Issues, i => Assert.Equal(("sizeclass.no_exclusive_route", "small"), (i.Code, i.Subject)));
        Assert.Single(report.Issues, i => i.Detail.StartsWith("base layout without countermeasure", StringComparison.Ordinal));
        Assert.DoesNotContain(report.Issues, i => i.Code == "countermeasure.removes_exclusive_route");
        // A measure on a slot the layout does not have is an error, not a silent pass.
        var unknown = fixture.Validator().Validate(fixture.Layout(),
            fixture.Ctx().WithCountermeasures([new CountermeasureSlot("no_such_slot", "greybox")]));
        Assert.Contains(unknown.Issues, i => i.Code == "countermeasure.slot_unknown");
    }

    [Fact]
    public void WorkingPathRejectsWeldedGapWhenDryRouteIsShared()
    {
        // T0 stage with the countermeasure catalog (generation, descriptor load, Test API validate). The host substitutes
        // the replacement variation on a generated layout (ADR-004 ZR-13); the validator reads the applied measure from
        // the descriptor itself and checks the substituted layout with every guarantee.
        var fixture = new Fixture();
        fixture.MakeDryRouteShared();
        var stage = T0Content.Build(new T0LevelValidator(fixture.Validator(), fixture.Ctx(), Countermeasures()));
        var session = new T0Session([stage]);
        Assert.Contains(Countermeasures(), m => m.ModuleId == "module.fence_gap" && m.ReplacementVariationId == "welded_gap");
        for (ulong seed = 1; seed <= 20; seed++)
        {
            session.SetSeed(seed);
            var world = session.Load(stage.StageId);
            var baseLayout = session.Layout!;
            Assert.Null(session.Validate().Rejection);
            var welded = Weld(baseLayout, stage);
            var applied = Assert.Single(((T0LevelValidator)stage.Validator).ContextFor(welded).CountermeasureSlots);
            Assert.Equal(("fence_gap", "greybox"), (applied.SlotId, applied.BaseVariationId));
            Assert.Empty(((T0LevelValidator)stage.Validator).ContextFor(baseLayout).CountermeasureSlots);

            var rejection = session.Validate(welded).Rejection;
            Assert.NotNull(rejection);
            Assert.Equal("countermeasure.removes_exclusive_route: small", rejection.Reason);
            Assert.Equal("fence_gap", rejection.SlotId);
            Assert.Throws<ArgumentException>(() => session.Load(welded));
            Assert.Same(baseLayout, session.Layout);
            Assert.Same(world, session.World);
        }

        // Without the catalog the same descriptor is rejected by the plain exclusive-route rule.
        var plain = T0Content.Build(new T0LevelValidator(fixture.Validator(), fixture.Ctx()));
        var plainSession = new T0Session([plain]);
        plainSession.SetSeed(1);
        plainSession.Load(plain.StageId);
        var rejectionPlain = plainSession.Validate(Weld(plainSession.Layout!, plain)).Rejection;
        Assert.NotNull(rejectionPlain);
        Assert.Equal("sizeclass.no_exclusive_route: small", rejectionPlain.Reason);
    }

    /// <summary>The host's substitution of countermeasure.welded_gap_v1 on a generated layout.</summary>
    internal static LayoutDescriptor Weld(LayoutDescriptor layout, T0Stage stage)
    {
        Assert.Contains(layout.Slots, p => p.ModuleId == "module.fence_gap" && p.VariationId == "greybox");
        var active = layout.Slots.Select(p => p.ModuleId == "module.fence_gap" && p.VariationId == "greybox"
            ? new SlotPlacement(p.SlotId, p.ModuleId, "welded_gap", p.Rotation) : p).ToArray();
        return new LayoutGenerator(stage.StageId, stage.ContentVersion, active, active)
            .Generate(layout.RunSeed, stage.ContextHash, _ => null).Layout;
    }

    [Fact]
    public void RunnerHostValidatesWithL1AndCountermeasureCatalog()
    {
        var (validation, load) = RunnerWeldedGap(RepoPaths.Content);
        Assert.True(validation.GetProperty("valid").GetBoolean(), validation.ToString());
        Assert.True(load.GetProperty("ok").GetBoolean(), load.ToString());

        var (code, stdout, stderr) = RunRunner(["--mode", "levelgen", "--seeds", "1..20"], null);
        Assert.True(code == 0, stdout + stderr);
        Assert.Contains("validator=" + ValidationReport.ValidatorVersion, stdout);
        Assert.Contains("failed=0", stdout);
    }

    [Fact]
    public void RunnerHostRejectsWeldedGapWhenDryRouteIsShared()
    {
        var copy = Directory.CreateTempSubdirectory("farm1-broken-");
        try
        {
            foreach (string file in Directory.EnumerateFiles(RepoPaths.Content, "*", SearchOption.AllDirectories))
            {
                string destination = Path.Combine(copy.FullName, Path.GetRelativePath(RepoPaths.Content, file));
                Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
                File.Copy(file, destination);
            }
            var fixture = new Fixture();
            fixture.MakeDryRouteShared();
            File.WriteAllText(Path.Combine(copy.FullName, "data", "modules", "module.mud_crossing.module.json"),
                fixture.Modules["module.mud_crossing"].ToJsonString());
            var (validation, load) = RunnerWeldedGap(copy.FullName);
            Assert.False(validation.GetProperty("valid").GetBoolean());
            Assert.Equal("countermeasure.removes_exclusive_route: small", validation.GetProperty("reason").GetString());
            Assert.Equal("fence_gap", validation.GetProperty("slot").GetString());
            Assert.False(load.GetProperty("ok").GetBoolean());
        }
        finally
        {
            copy.Delete(recursive: true);
        }
    }

    private (JsonElement Validation, JsonElement Load) RunnerWeldedGap(string content)
    {
        string[] args = ["--mode", "api", "--seeds", "1", "--content", content];
        var replies = RunnerApi(args,
            """{"cmd":"load"}""", """{"cmd":"validate"}""");
        Assert.True(replies[0].GetProperty("ok").GetBoolean(), replies[0].ToString());
        JsonNode layout = JsonNode.Parse(replies[0].GetProperty("layout").GetRawText())!;
        Assert.DoesNotContain(layout["slots"]!.AsArray(), s => Str(s!, "variationId") == "welded_gap");
        Assert.Equal(ValidationReport.ValidatorVersion, replies[1].GetProperty("validator").GetString());
        Assert.True(replies[1].GetProperty("valid").GetBoolean(), replies[1].ToString());

        var slot = layout["slots"]!.AsArray().Single(s => Str(s!, "moduleId") == "module.fence_gap" && Str(s!, "variationId") == "greybox")!;
        slot["variationId"] = "welded_gap";
        layout["conditions"] = new JsonArray(new JsonObject
        {
            ["id"] = "countermeasure.welded_gap_v1",
            ["params"] = new JsonObject { ["slotId"] = Str(slot, "slotId") },
        });
        string welded = layout.ToJsonString();
        var after = RunnerApi(args,
            """{"cmd":"validate","layout":""" + welded + "}", """{"cmd":"load","layout":""" + welded + "}");
        output.WriteLine(after[0].ToString());
        return (after[0], after[1]);
    }

    private static JsonElement[] RunnerApi(string[] args, params string[] requests)
    {
        var (code, stdout, stderr) = RunRunner(args, requests);
        Assert.True(code == 0, stderr);
        var lines = stdout.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        Assert.Equal(requests.Length, lines.Length);
        return lines.Select(l => JsonSerializer.Deserialize<JsonElement>(l)).ToArray();
    }

    private static readonly TimeSpan ProcessTimeout = TimeSpan.FromSeconds(30);

    private static (int Code, string Stdout, string Stderr) RunRunner(string[] args, string[]? stdin)
    {
        var start = new ProcessStartInfo(RunnerLobbyKeyTests.DotnetHost())
            { RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true };
        start.ArgumentList.Add(RunnerLobbyKeyTests.RunnerDll.Value);
        foreach (string arg in args) start.ArgumentList.Add(arg);
        using var process = Process.Start(start)!;
        // Drain both redirected streams concurrently before writing stdin so full pipe buffers cannot deadlock.
        System.Threading.Tasks.Task<string> stdoutTask = process.StandardOutput.ReadToEndAsync();
        System.Threading.Tasks.Task<string> stderrTask = process.StandardError.ReadToEndAsync();
        foreach (string line in stdin ?? []) process.StandardInput.WriteLine(line);
        process.StandardInput.Close();
        if (!System.Threading.Tasks.Task.WhenAll(stdoutTask, stderrTask).Wait(ProcessTimeout))
        {
            process.Kill(entireProcessTree: true);
            process.WaitForExit(ProcessTimeout);
            throw new TimeoutException($"Sim.Runner timed out after {ProcessTimeout.TotalSeconds:0}s while draining pipes.");
        }
        if (!process.WaitForExit(ProcessTimeout))
        {
            process.Kill(entireProcessTree: true);
            process.WaitForExit(ProcessTimeout);
            throw new TimeoutException($"Sim.Runner did not exit within {ProcessTimeout.TotalSeconds:0}s.");
        }
        return (process.ExitCode, stdoutTask.Result, stderrTask.Result);
    }

    private static void WeldFenceGap(Fixture fixture)
    {
        var slot = fixture.Reserve["slots"]!.AsArray().Single(s => Str(s!, "slotId") == "fence_gap")!;
        Assert.Equal("module.fence_gap", Str(slot, "moduleId"));
        slot["variationId"] = "welded_gap";
    }

    [Fact]
    public void ReportIsCanonicalOrderIndependentAndMatchesGolden()
    {
        var fixture = new Fixture();
        byte[] bytes = fixture.Validate().CanonicalBytes();
        byte[] shuffled = fixture.Validator(shuffle: true).Validate(fixture.Layout(), fixture.Ctx(shuffle: true)).CanonicalBytes();
        Assert.Equal(bytes, shuffled);
        Assert.Equal(bytes, new Fixture().Validate().CanonicalBytes());
        if (Environment.GetEnvironmentVariable("UPDATE_GOLDEN") == "1") File.WriteAllText(Golden, Encoding.UTF8.GetString(bytes) + "\n");
        Assert.Equal(File.ReadAllText(Golden).TrimEnd('\n'), Encoding.UTF8.GetString(bytes));
        Assert.Equal(Text(JsonSerializer.Deserialize<JsonElement>(bytes)), Encoding.UTF8.GetString(bytes));

        static string Text(JsonElement e) => JsonSerializer.Serialize(e);
    }

    public static TheoryData<string, string> BrokenLevels() => new()
    {
        { "rotation_differs_from_skeleton", "slot.rotation" },
        { "unknown_variation", "slot.variation_unknown" },
        { "socket_position_off_by_one_mm", "socket.mismatch" },
        { "socket_type_mismatch", "socket.mismatch" },
        { "feeder_disconnected", "slot.orphan" },
        { "farm_memory_closes_last_exit", "profile.no_exit" },
        { "routes_removed", "profile.routes_below_min" },
        { "one_way_pit", "profile.trap" },
        { "objective_cut_off", "objective.unreachable" },
        { "exit_unguarded", "keypoint.unguarded" },
        { "gap_widened_without_tag", "sizeclass.no_exclusive_route" },
        { "loft_needs_unknown_permission", "route.unreachable" },
        { "only_exits_need_unverified_crowd", "profile.no_exit" },
        { "only_exits_need_verified_crowd_before_zr08", "profile.no_exit" },
        { "only_exits_behind_electric_fence", "profile.no_exit" },
        { "shared_edge_hides_closed_branch", "profile.routes_below_min" },
        { "pocket_enter_fence_leave_crowd", "profile.trap" },
        { "second_exit_cut_off", "exit.unreachable" },
    };

    private static void GrantTags(Fixture f, params string[] tags)
    {
        for (int i = 0; i < f.Profiles.Count; i++)
        {
            var p = f.Profiles[i];
            f.Profiles[i] = new TraversalProfile(p.Id, p.SizeClass, p.WidthMm, p.HeightMm, p.PermissionTags.Union(tags));
        }
    }

    private static void Break(Fixture f, string mutation)
    {
        void ExitsRequire(string tag, bool verified)
        {
            foreach (string edge in new[] { "west_to_ditch", "west_to_ramp" })
            {
                var requirement = new JsonObject { ["tagId"] = tag };
                if (verified) requirement["params"] = new JsonObject { ["crowd_verified"] = true };
                f.Edge("module.yard", edge)["requirements"] = new JsonArray(requirement);
            }
            foreach (var p in f.Profiles.ToArray())
                f.Profiles[f.Profiles.IndexOf(p)] = new TraversalProfile(p.Id, p.SizeClass, p.WidthMm, p.HeightMm, p.PermissionTags.Append(tag));
        }

        switch (mutation)
        {
            case "rotation_differs_from_skeleton":
                f.Modules["module.guard_yard"]["variations"]![0]!["allowedRotations"] = new JsonArray(0, 1, 2);
                f.Reserve["slots"]!.AsArray().Single(s => Str(s!, "slotId") == "guard")!["rotation"] = 2;
                break;
            case "unknown_variation":
                f.Reserve["slots"]!.AsArray().Single(s => Str(s!, "slotId") == "lane_a")!["variationId"] = "missing";
                break;
            case "socket_position_off_by_one_mm":
                f.Modules["module.lane"]["sockets"]!.AsArray().Single(s => Str(s!, "id") == "east")!["positionMm"] = new JsonArray(3999, 0, 0);
                break;
            case "socket_type_mismatch":
                f.Modules["module.feeder_room"]["sockets"]![0]!["type"] = "door";
                break;
            case "feeder_disconnected":
                var connections = f.Skeleton["connections"]!.AsArray();
                connections.Remove(connections.Single(c => Str(c!, "id") == "junction.south--feeder.west"));
                break;
            case "farm_memory_closes_last_exit":
                f.Closed.AddRange(["yard/west_to_ditch", "yard/west_to_ramp"]);
                break;
            case "routes_removed":
                foreach (var module in f.Modules.Keys)
                foreach (var edge in f.Edges(module))
                    if (!(module == "module.yard" && Str(edge!, "id") == "west_to_ditch")) edge!["routeIds"] = new JsonArray();
                break;
            case "one_way_pit":
                f.Variation("module.junction")["graph"]!["nodes"]!.AsArray().Add(new JsonObject
                    { ["id"] = "pit", ["positionMm"] = new JsonArray(2000, -500, 500) });
                f.Edges("module.junction").Add(new JsonObject
                {
                    ["id"] = "center_to_pit", ["from"] = "center", ["to"] = "pit", ["requirements"] = new JsonArray(),
                    ["clearanceMm"] = new JsonObject { ["width"] = 1200, ["height"] = 1000 }, ["routeIds"] = new JsonArray(),
                });
                break;
            case "objective_cut_off":
                f.Edge("module.feeder_room", "west_to_feeder")["requirements"] = new JsonArray(new JsonObject { ["tagId"] = "tag.passage.latch" });
                break;
            case "exit_unguarded":
                f.Variation("module.yard")["guardVisibility"] = new JsonArray();
                break;
            case "gap_widened_without_tag":
                f.MakeDryRouteShared();
                foreach (var edge in f.Edges("module.fence_gap").Where(e => Strs(e!, "routeIds").Contains("route.gap")))
                {
                    edge!["clearanceMm"]!["width"] = 700;
                    edge["requirements"] = new JsonArray();
                }
                break;
            case "loft_needs_unknown_permission":
                f.Edge("module.barn", "hay_to_loft")["requirements"] = new JsonArray(new JsonObject { ["tagId"] = "tag.passage.latch" },
                    new JsonObject { ["tagId"] = "tag.passage.narrow_gap" });
                break;
            case "only_exits_need_unverified_crowd":
                ExitsRequire(Crowd, verified: false);
                f.VerifiedMandatory = [Crowd];
                break;
            case "only_exits_need_verified_crowd_before_zr08":
                ExitsRequire(Crowd, verified: true);
                break;
            case "only_exits_behind_electric_fence":
                ExitsRequire(Fence, verified: false);
                break;
            case "shared_edge_hides_closed_branch":
                // route.ditch and route.ramp share the ditch edge; the ramp branch needs the (conditional) fence.
                // Intact mandatory count is the minimum, so losing route.ramp must fail the guarantee.
                f.MinRoutes = f.Validate().Profiles.Min(p => p.MandatoryRoutes.Count);
                f.Edge("module.yard", "west_to_ditch")["routeIds"] = new JsonArray("route.ditch", "route.ramp");
                f.Edge("module.yard", "west_to_ramp")["requirements"] = new JsonArray(new JsonObject { ["tagId"] = Fence });
                GrantTags(f, Fence);
                break;
            case "pocket_enter_fence_leave_crowd":
                // Two ordinary routes exist; the pocket is entered with the fence state open and left only under the crowd.
                f.Variation("module.junction")["graph"]!["nodes"]!.AsArray().Add(new JsonObject
                    { ["id"] = "pocket", ["positionMm"] = new JsonArray(2000, 0, 500) });
                foreach (var (id, from, to, tag) in new[] { ("center_to_pocket", "center", "pocket", Fence), ("pocket_to_center", "pocket", "center", Crowd) })
                    f.Edges("module.junction").Add(new JsonObject
                    {
                        ["id"] = id, ["from"] = from, ["to"] = to, ["requirements"] = new JsonArray(new JsonObject { ["tagId"] = tag }),
                        ["clearanceMm"] = new JsonObject { ["width"] = 1200, ["height"] = 1000 }, ["routeIds"] = new JsonArray(),
                    });
                GrantTags(f, Fence, Crowd);
                break;
            case "second_exit_cut_off":
                // The ramp exit is closed by farm memory for everyone; the ditch exit stays reachable.
                f.Closed.Add("yard/west_to_ramp");
                break;
            default:
                throw new ArgumentException(mutation);
        }
    }

    [Theory]
    [MemberData(nameof(BrokenLevels))]
    public void SensitivityBrokenLevelIsCaught(string mutation, string expectedCode)
    {
        var fixture = new Fixture();
        Break(fixture, mutation);
        var report = fixture.Validate();
        output.WriteLine(Text(report));
        Assert.False(report.Passed);
        Assert.Contains(report.Issues, i => i.Code == expectedCode);
        Assert.NotNull(report.ToRejection());
        Assert.Equal(report.CanonicalBytes(), fixture.Validate().CanonicalBytes());
    }

    [Fact]
    public void ConditionalEdgesFollowRulesAndContext()
    {
        // Verified crowd counts once the rules accept it (data switch for ZR-08); the R4 default above rejects it.
        var crowd = new Fixture();
        Break(crowd, "only_exits_need_verified_crowd_before_zr08");
        crowd.VerifiedMandatory = [Crowd];
        Assert.True(crowd.Validate().Passed, Text(crowd.Validate()));

        // An electric fence on one exit leaves it optional only; a powered fence closes it even as an option (R9).
        var fence = new Fixture();
        fence.Edge("module.yard", "west_to_ramp")["requirements"] = new JsonArray(new JsonObject { ["tagId"] = Fence });
        for (int i = 0; i < fence.Profiles.Count; i++)
        {
            var p = fence.Profiles[i];
            fence.Profiles[i] = new TraversalProfile(p.Id, p.SizeClass, p.WidthMm, p.HeightMm, p.PermissionTags.Append(Fence));
        }
        var report = fence.Validate();
        Assert.True(report.Passed, Text(report));
        Assert.All(report.Profiles, p => Assert.DoesNotContain("route.ramp", p.MandatoryRoutes));
        Assert.All(report.Profiles, p => Assert.Contains("route.ramp", p.OptionalRoutes));
        fence.Blocked.Add(Fence);
        var powered = fence.Validate();
        Assert.Contains(powered.Issues, i => i.Code == "route.unreachable" && i.Subject == "route.ramp");
    }

    [Fact]
    public void SlotIssueRedrawsSlotThroughGenerator()
    {
        var fixture = new Fixture();
        Break(fixture, "unknown_variation");
        var rejection = fixture.Validate().ToRejection()!;
        Assert.Equal("lane_a", rejection.SlotId);
        var stage = new Fixture();
        stage.Closed.Add("yard/west_to_ditch");
        stage.Closed.Add("yard/west_to_ramp");
        Assert.Null(stage.Validate().ToRejection()!.SlotId);
    }

    [Fact]
    public void GeneratorWithValidatorThousandSeeds()
    {
        var fixture = new Fixture();
        var skeleton = fixture.Skeleton;
        var modules = fixture.Modules.Values.ToDictionary(m => Str(m, "id"), m => m["variations"]!.AsArray()
            .Select(v => (Str(v!, "variationId"), v!["allowedRotations"]!.AsArray().Select(r => r!.GetValue<int>()).ToArray())).ToArray());
        var slots = skeleton["slots"]!.AsArray().Select(s => (Str(s!, "slotId"), s!["rotation"]!.GetValue<int>(), Strs(s!, "allowedModuleIds").ToArray()));
        var reserve = fixture.Reserve["slots"]!.AsArray().Select(s => new SlotPlacement(Str(s!, "slotId"), Str(s!, "moduleId"),
            Str(s!, "variationId"), s!["rotation"]!.GetValue<int>()));
        // Countermeasure replacements enter the layout only when farm memory activates them.
        var excluded = Directory.GetFiles(Path.Combine(RepoPaths.Content, "data", "countermeasures"), "*.json")
            .Select(ReadNode)
            .Select(c => (Str(c["target"]!, "moduleId"), Str(c["effect"]!, "replacementVariationId"))).ToHashSet();
        var generator = LayoutGenerator.FromSkeleton(Str(skeleton, "stageId"), Version, slots, modules, reserve,
            excludedFromBasePool: excluded);
        var validator = fixture.Validator();
        var context = fixture.Ctx();
        int candidates = 0, rejected = 0, reserveUsed = 0;
        var digest = new List<byte>();
        var watch = Stopwatch.StartNew();
        for (ulong seed = 1; seed <= 1000; seed++)
        {
            ValidationReport? last = null;
            var result = generator.Generate(seed, Context, layout =>
            {
                Assert.DoesNotContain(layout.Slots, p => excluded.Contains((p.ModuleId, p.VariationId)));
                candidates++;
                last = validator.Validate(layout, context);
                if (!last.Passed) rejected++;
                return last.ToRejection();
            });
            if (result.UsedReserve) reserveUsed++;
            Assert.True(last!.Passed);
            digest.AddRange(SHA256.HashData(last.CanonicalBytes()));
        }
        watch.Stop();
        output.WriteLine($"seeds=1000 candidates={candidates} rejected={rejected} reserve={reserveUsed} ms={watch.ElapsedMilliseconds} " +
            $"reportsSha256={Convert.ToHexStringLower(SHA256.HashData(digest.ToArray()))}");
        Assert.Equal(0, reserveUsed);
        Assert.True(rejected * 5 <= candidates, "L1 rejection share above 20% (ADR-004)");
        Assert.True(watch.Elapsed <= TimeSpan.FromSeconds(60));
    }
}
