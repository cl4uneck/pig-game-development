using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json.Nodes;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// R33 second M3 countermeasure (<c>countermeasure.latch_splint_v1</c>): the farm answers
/// <c>tag.passage.latch</c> by bolting a splint over the latch instead of welding the gap. Unlike <c>welded_gap</c> the
/// measure is edge-preserving (dev#1101): <c>module.pen_gate</c>/<c>greybox</c> is replaced by <c>latch_splint</c>, which
/// keeps both sockets, the footprint and both directed latch edges and only makes the passage stricter. ЗР-12 / dev#1148:
/// the splinted edge asks for one more latch action (<c>params.latch_splint</c>) that the lever cannot skip.
/// Every number and id is read from content data, so the test fails when the data drifts.
/// </summary>
public class LatchSplintCountermeasureTests(ITestOutputHelper output)
{
    private const string Latch = "tag.passage.latch";
    private const string ModuleId = "module.pen_gate", BaseVariationId = "greybox", SplintVariationId = "latch_splint";
    private const string EntryId = "countermeasure.latch_splint_v1";
    private const string EntryPath = "data/countermeasures/countermeasure.latch_splint_v1.json";
    private const string ModulePath = "data/modules/module.pen_gate.module.json";
    private static readonly string[] LatchEdges = ["latch_to_east", "east_to_latch"];
    private static readonly CountermeasureVariant Measure = new(ModuleId, BaseVariationId, SplintVariationId);

    private static string Str(JsonNode node, string key) => node[key]!.GetValue<string>();
    private static IEnumerable<string> Strs(JsonNode node, string key) =>
        node[key]!.AsArray().Select(item => item!.GetValue<string>());
    private static JsonNode Read(string relative) => JsonNode.Parse(File.ReadAllBytes(Path.Combine(RepoPaths.Content, relative)))!;
    private static string Text(JsonNode node) => node.ToJsonString();
    private static string Text(ValidationReport report) => Encoding.UTF8.GetString(report.CanonicalBytes());

    private static JsonObject Variation(JsonNode module, string variationId) =>
        module["variations"]!.AsArray().Single(v => Str(v!, "variationId") == variationId)!.AsObject();

    private static JsonArray Edges(JsonNode module, string variationId) =>
        Variation(module, variationId)["graph"]!["edges"]!.AsArray();

    private static JsonObject Edge(JsonNode module, string variationId, string edgeId) =>
        Edges(module, variationId).Single(e => Str(e!, "id") == edgeId)!.AsObject();

    private static IEnumerable<string> Tags(JsonNode edge) =>
        edge["requirements"]!.AsArray().Select(r => Str(r!, "tagId"));

    // ---------------------------------------------------------------- catalog entry

    [Fact]
    public void CatalogEntryIsValidContentAndTargetsTheRealLatchEdges()
    {
        var entry = Read(EntryPath);
        Assert.Equal(1, entry["schemaVersion"]!.GetValue<int>());
        Assert.Equal(EntryId, Str(entry, "id"));
        Assert.Equal(Latch, Str(entry["trigger"]!, "escape_tag"));
        Assert.Equal(1, entry["durationRuns"]!.GetValue<int>());
        var target = entry["target"]!;
        Assert.Equal(T0Content.StageId, Str(target, "stageId"));
        Assert.Equal(ModuleId, Str(target, "moduleId"));
        Assert.Equal(BaseVariationId, Str(target, "variationId"));
        Assert.Equal(SplintVariationId, Str(entry["effect"]!, "replacementVariationId"));

        // The catalog as a whole stays valid: schema, ids, cross-file references and loc keys.
        Assert.Empty(ContentValidator.FromDirectory(RepoPaths.Content).Validate());

        // Edge-preserving (dev#1101): the declared passage edges are graph edges of the base variation, and they are
        // exactly the base edges that require the trigger tag, so the measure cannot drift away from its cause.
        var declared = Strs(target, "passageEdgeIds").Order(StringComparer.Ordinal).ToArray();
        Assert.Equal(LatchEdges.Order(StringComparer.Ordinal), declared);
        Assert.Equal(2, declared.Distinct().Count());
        var module = Read(ModulePath);
        Assert.Equal(declared, Edges(module, BaseVariationId)
            .Where(edge => Tags(edge!).Contains(Latch)).Select(edge => Str(edge!, "id"))
            .OrderBy(id => id, StringComparer.Ordinal).ToArray());
        // Nothing else in stage 1 carries the latch tag, so no other module can be blamed for the escape.
        foreach (string file in Directory.GetFiles(Path.Combine(RepoPaths.Content, "data", "modules"), "*.module.json"))
        {
            var other = JsonNode.Parse(File.ReadAllBytes(file))!;
            if (Str(other, "id") == ModuleId) continue;
            Assert.DoesNotContain(other["variations"]!.AsArray().SelectMany(v =>
                v!["graph"]!["edges"]!.AsArray().SelectMany(e => Tags(e!))), tag => tag == Latch);
        }
    }

    [Fact]
    public void SplintIsANewVariationWithNewGeometryAndTheSameSockets()
    {
        var module = Read(ModulePath);
        var greybox = Variation(module, BaseVariationId);
        var splint = Variation(module, SplintVariationId);

        // A visible splint is its own mesh and collision, not the plain gate dressed up.
        Assert.Equal("resource.pen_gate_latch_splint_mesh", Str(splint, "geometryRef"));
        Assert.Equal("resource.pen_gate_latch_splint_collision", Str(splint, "collisionRef"));
        Assert.NotEqual(Str(greybox, "geometryRef"), Str(splint, "geometryRef"));
        Assert.NotEqual(Str(greybox, "collisionRef"), Str(splint, "collisionRef"));
        // The pre-existing alternative from dev#711 is untouched and still distinct.
        Assert.Equal("resource.pen_gate_alt_mesh", Str(Variation(module, "alt"), "geometryRef"));

        // A variation of the same module: identical slot contract, so placement, rotation and guard logic are unchanged.
        Assert.Equal(Text(greybox["keyPoints"]!), Text(splint["keyPoints"]!));
        Assert.Equal(Text(greybox["guardVisibility"]!), Text(splint["guardVisibility"]!));
        Assert.Equal(Text(greybox["allowedRotations"]!), Text(splint["allowedRotations"]!));
        Assert.Equal(Text(greybox["graph"]!["nodes"]!), Text(splint["graph"]!["nodes"]!));

        // Same sockets: the splint keeps the gate's own mating, one graph node per socket at the socket position.
        var sockets = module["sockets"]!.AsArray();
        Assert.NotEmpty(sockets);
        foreach (var socket in sockets)
        {
            string id = Str(socket!, "id");
            var nodes = splint["graph"]!["nodes"]!.AsArray()
                .Where(n => n!["socketId"]?.GetValue<string>() == id).ToArray();
            var connected = splint["graph"]!["edges"]!.AsArray()
                .SelectMany(e => new[] { Str(e!, "from"), Str(e!, "to") }).ToArray();
            if (nodes.Length == 0) continue;
            Assert.Equal(Text(socket!["positionMm"]!), Text(nodes[0]!["positionMm"]!));
            Assert.Contains(id, connected);
        }
        Assert.Equal(Edges(module, BaseVariationId).Select(e => Str(e!, "from")).Concat(
            Edges(module, BaseVariationId).Select(e => Str(e!, "to"))).Distinct().Order(StringComparer.Ordinal),
            Edges(module, SplintVariationId).Select(e => Str(e!, "from")).Concat(
            Edges(module, SplintVariationId).Select(e => Str(e!, "to"))).Distinct().Order(StringComparer.Ordinal));
    }

    [Fact]
    public void SplintKeepsBothDirectedLatchEdgesAndNeverRelaxesThem()
    {
        var module = Read(ModulePath);
        var baseEdges = Edges(module, BaseVariationId);
        var splintEdges = Edges(module, SplintVariationId);

        // Edge-preserving: no edge is dropped, renamed or redirected, and no requirement disappears.
        Assert.Equal(baseEdges.Select(e => Str(e!, "id")).Order(StringComparer.Ordinal),
            splintEdges.Select(e => Str(e!, "id")).Order(StringComparer.Ordinal));
        foreach (var baseEdge in baseEdges)
        {
            string id = Str(baseEdge!, "id");
            var replaced = Edge(module, SplintVariationId, id);
            Assert.Equal(Str(baseEdge!, "from"), Str(replaced, "from"));
            Assert.Equal(Str(baseEdge!, "to"), Str(replaced, "to"));
            Assert.Equal(Strs(baseEdge!, "routeIds"), Strs(replaced, "routeIds"));
            Assert.All(Tags(baseEdge!), tag => Assert.Contains(tag, Tags(replaced)));
        }

        // Both directions of the latch still lead to the east side over route.latch, so the route never vanishes.
        Assert.Equal(LatchEdges.Order(StringComparer.Ordinal), splintEdges.Where(e => Strs(e!, "routeIds").Contains("route.latch"))
            .Select(e => Str(e!, "id")).OrderBy(id => id, StringComparer.Ordinal).ToArray());
        Assert.All(LatchEdges, id => Assert.Equal(Str(Edge(module, BaseVariationId, id), "to"), Str(Edge(module, SplintVariationId, id), "to")));

        // The replacement must not increase clearance on any edge.
        foreach (var baseEdge in baseEdges)
        {
            var replaced = Edge(module, SplintVariationId, Str(baseEdge!, "id"));
            Assert.True(replaced["clearanceMm"]!["width"]!.GetValue<int>() <= baseEdge!["clearanceMm"]!["width"]!.GetValue<int>(),
                Str(baseEdge, "id"));
            Assert.True(replaced["clearanceMm"]!["height"]!.GetValue<int>() <= baseEdge!["clearanceMm"]!["height"]!.GetValue<int>(),
                Str(baseEdge, "id"));
        }
    }

    [Fact]
    public void SplintedLatchEdgesAskForThePreparationAndTheModuleStillValidates()
    {
        // ЗР-12 / dev#1148: only the splinted latch carries params.latch_splint, the schema allows it on tag.passage.latch
        // alone, and the plain greybox latch never asks for preparation.
        var module = Read(ModulePath);
        Assert.All(LatchEdges, id =>
        {
            var requirement = Assert.Single(Edge(module, SplintVariationId, id)["requirements"]!.AsArray())!;
            Assert.Equal(Latch, Str(requirement, "tagId"));
            Assert.True(requirement["params"]!["latch_splint"]!.GetValue<bool>());
        });
        Assert.All(Edges(module, BaseVariationId).Where(edge => Tags(edge!).Contains(Latch)),
            edge => Assert.Null(edge!["requirements"]!.AsArray()[0]!["params"]));

        Assert.Empty(LevelContentTests.Validate(ModulePath, module.ToJsonString()));
    }

    // ---------------------------------------------------------------- L1 on the real stage 1

    [Fact]
    public void AppliedMeasurePassesL1AndEachSizeClassKeepsItsOwnRoutes()
    {
        var (report, layout, baseline) = ValidateSubstituted(Read(ModulePath));
        output.WriteLine("base: " + Text(baseline));
        output.WriteLine("splint: " + Text(report));
        Assert.True(baseline.Passed, Text(baseline));
        Assert.True(report.Passed, Text(report));
        Assert.Equal(SplintVariationId, layout.Slots.Single(p => p.SlotId == PenGateSlot).VariationId);
        Assert.All(report.Profiles, profile =>
        {
            Assert.True(profile.ReachesExit, profile.ProfileId);
            Assert.True(profile.MandatoryRoutes.Count >= MinRoutes, profile.ProfileId);
            Assert.Contains("route.main", profile.MandatoryRoutes);
        });

        // R7: the measure must not take the only route exclusive to one size class. ProfileRoutes carries the profile
        // id only, so the two size classes are addressed by the ids of the real content profiles.
        var large = report.Profiles.Single(p => p.ProfileId == LargeBreed);
        var small = report.Profiles.Single(p => p.ProfileId == SmallBreed);
        Assert.Contains("route.latch", large.MandatoryRoutes);
        Assert.Contains("route.gap", small.MandatoryRoutes);
        Assert.DoesNotContain("route.latch", small.MandatoryRoutes);
        Assert.DoesNotContain("route.gap", large.MandatoryRoutes);
    }

    [Fact]
    public void SlightlyNarrowerSplintStillPassesL1()
    {
        var module = Read(ModulePath);
        foreach (var id in LatchEdges)
        {
            var clearance = Edge(module, SplintVariationId, id)["clearanceMm"]!;
            clearance["width"] = clearance["width"]!.GetValue<int>() - 1;
        }
        var report = ValidateSubstituted(module).Report;
        Assert.True(report.Passed, Text(report));
    }

    [Fact]
    public void WidenedSplintIsReportedAsWeaker()
    {
        // CheckPreservedEdges flags a replacement only when it widens the passage or relaxes a requirement;
        // narrowing is stricter and is allowed.
        var module = Read(ModulePath);
        var baseWidth = Edge(module, BaseVariationId, LatchEdges[0])["clearanceMm"]!["width"]!.GetValue<int>();
        Edge(module, SplintVariationId, LatchEdges[0])["clearanceMm"]!["width"] = baseWidth + 1;
        Assert.Contains(ValidateSubstituted(module).Report.Issues, issue => issue.Code == "countermeasure.requirement_weaker");
    }

    [Fact]
    public void DroppedLatchRequirementIsReportedAsWeaker()
    {
        var module = Read(ModulePath);
        Edge(module, SplintVariationId, LatchEdges[0])["requirements"] = new JsonArray();
        Assert.Contains(ValidateSubstituted(module).Report.Issues, issue => issue.Code == "countermeasure.requirement_weaker");
    }

    [Fact]
    public void DroppedLatchEdgeIsReportedAsMissing()
    {
        var module = Read(ModulePath);
        var rest = Edges(module, SplintVariationId).Where(e => Str(e!, "id") != LatchEdges[1])
            .Select(e => e!.DeepClone()).ToArray();
        Variation(module, SplintVariationId)["graph"]!["edges"] = new JsonArray(rest);
        Assert.Contains(ValidateSubstituted(module).Report.Issues, issue => issue.Code == "countermeasure.edge_missing");
    }

    [Fact]
    public void GeneratorAppliesSplintOnlyThroughTheMeasureNeverAsABaseCandidate()
    {
        // The replacement is excluded from the base pool, exactly like the welded gap.
        Assert.Contains((ModuleId, SplintVariationId), LayoutGeneratorTests.CountermeasureReplacements());
        Assert.Contains(("module.fence_gap", "welded_gap"), LayoutGeneratorTests.CountermeasureReplacements());
        var stage = T0Content.Build();
        for (ulong seed = 0; seed < 40; seed++)
        {
            var layout = stage.Generate(seed).Layout;
            Assert.DoesNotContain(layout.Slots, p => p.VariationId == SplintVariationId);
            Assert.Contains(layout.Slots.Single(p => p.SlotId == PenGateSlot).VariationId, new[] { BaseVariationId, "alt" });
        }
    }

    [Fact]
    public void BinderSubstitutesOnlyTheTargetedPenGateSlotAndReroutesNothingElse()
    {
        var fixture = new ValidatorL1Tests.Fixture();
        var baseline = fixture.Layout(41);
        var entry = Read(EntryPath);
        var rule = new CountermeasureRule(Str(entry, "id"), Str(entry["trigger"]!, "escape_tag"),
            entry["durationRuns"]!.GetValue<int>());
        var ledger = new FarmMemoryLedger();
        Assert.True(ledger.TryFinalizeRun(1, [Latch], [], [rule]));
        var litter = new ValidationContext([fixture.Profiles.Single(profile => profile.Id == LargeBreed)]);
        var host = new T0LevelValidator(new LevelValidatorL1(ValidatorL1Tests.ToSkeleton(fixture.Skeleton, false),
            fixture.Modules.Values.Select(ValidatorL1Tests.ToModule), fixture.Rules(),
            LatchEdges.Select(edge => (Measure, edge))), fixture.Ctx(), [Measure]);

        var result = CountermeasureSlotBinder.ApplyForLitter(baseline, ledger,
            [(rule, ModuleId, BaseVariationId, LatchEdges, SplintVariationId)],
            ValidatorL1Tests.ToSkeleton(fixture.Skeleton, false), fixture.Modules.Values.Select(ValidatorL1Tests.ToModule),
            litter, host.Validate);

        Assert.Equal(EntryId, result.AppliedId);
        Assert.Equal(RunFlowInputKind.LayoutAccepted, result.Input.Kind);
        Assert.Equal(SplintVariationId, result.Layout.Slots.Single(p => p.SlotId == PenGateSlot).VariationId);
        Assert.All(result.Layout.Slots.Where(p => p.SlotId != PenGateSlot),
            p => Assert.Equal(baseline.Slots.Single(b => b.SlotId == p.SlotId), p));
        Assert.NotNull(result.Snapshot.Active);
    }

    private const string PenGateSlot = "pen_gate", LargeBreed = "breed.large_white", SmallBreed = "breed.pot_bellied";
    private static int MinRoutes = 2;

    private static (ValidationReport Report, LayoutDescriptor Layout, ValidationReport Base) ValidateSubstituted(JsonNode module)
    {
        var fixture = new ValidatorL1Tests.Fixture();
        MinRoutes = fixture.MinRoutes;
        var modules = fixture.Modules.Values
            .Select(m => ValidatorL1Tests.ToModule(Str(m, "id") == ModuleId ? module : m)).ToArray();
        var validator = new LevelValidatorL1(ValidatorL1Tests.ToSkeleton(fixture.Skeleton, false), modules,
            fixture.Rules(), LatchEdges.Select(edge => (Measure, edge)));
        var host = new T0LevelValidator(validator, fixture.Ctx(), [Measure]);

        var penGate = fixture.Reserve["slots"]!.AsArray().Single(s => Str(s!, "moduleId") == ModuleId)!;
        penGate["variationId"] = BaseVariationId;
        var baseline = fixture.Layout();
        var baseReport = validator.Validate(baseline, host.ContextFor(baseline));

        penGate["variationId"] = SplintVariationId;
        var splint = fixture.Layout();
        return (validator.Validate(splint, host.ContextFor(splint)), splint, baseReport);
    }
}
