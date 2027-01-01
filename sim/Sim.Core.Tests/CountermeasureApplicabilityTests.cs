using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Sim.Core.LevelGen;
using Sim.Core.Validator;
using Xunit;

namespace Sim.Core.Tests;

public class CountermeasureApplicabilityTests
{
    private const string Gap = "countermeasure.welded_gap_v1", Narrow = "tag.passage.narrow_gap";
    private const string Latch = "countermeasure.latch_splint_v1", Gate = "tag.passage.latch";
    private static readonly string Hash = new('a', 64);
    private static readonly SlotPlacement Plain = new("crossing", "module.fence_gap", "greybox", 0);
    private static readonly SlotPlacement Welded = new("crossing", Plain.ModuleId, "welded_gap", 0);
    private static readonly TraversalProfile Large = new("breed.large_white", "large", 600, 0, [Gate, "tag.passage.high_threshold"]);
    private static readonly TraversalProfile Small = new("breed.pot_bellied", "small", 300, 0, [Narrow, "tag.passage.high_threshold"]);
    private static readonly CountermeasureRule[] Rules = [new(Gap, Narrow), new(Latch, Gate)];

    private static FarmMemoryLedger Snapshot(params string[] tags)
    {
        var ledger = new FarmMemoryLedger();
        Assert.True(ledger.TryFinalizeRun(1, tags, [], Rules));
        return ledger;
    }

    private static JsonElement Read(string folder, string file) =>
        JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(Path.Combine(RepoPaths.Content, "data", folder, file)));

    // Isolate the real fence crossing between entry and exit. Add the Q4 latch only in this fixture.
    private static ModuleDef Crossing(bool deadEnd = false)
    {
        var module = Read("modules", "module.fence_gap.module.json");
        var graph = module.GetProperty("variations").EnumerateArray()
            .Single(v => v.GetProperty("variationId").GetString() == Plain.VariationId).GetProperty("graph");
        var edges = graph.GetProperty("edges").EnumerateArray().Select(e => new EdgeDef(
            e.GetProperty("id").GetString()!, e.GetProperty("from").GetString()!, e.GetProperty("to").GetString()!,
            e.GetProperty("requirements").EnumerateArray().Select(r => new RequirementDef(r.GetProperty("tagId").GetString()!)),
            e.GetProperty("clearanceMm").GetProperty("width").GetInt32(),
            e.GetProperty("clearanceMm").GetProperty("height").GetInt32(),
            e.GetProperty("routeIds").EnumerateArray().Select(r => r.GetString()!))).ToList();
        edges.Add(new("latch_in", "west", "east", [new(Gate)], 800, 1000, ["route.latch"]));
        // A wide, reachable dead end shares a route name with the main path, but cannot reach the exit.
        if (deadEnd) edges.Add(new("blind", "west", "dead_end", [], 800, 1000, ["route.main"]));
        VariationDef Variation(string id, IEnumerable<EdgeDef> passages) => new(id, [0],
            [new("west", "w"), new("east", "e"), new("gap"), new("dead_end")], passages,
            [new("in", "west", "entry"), new("out", "east", "exit")], []);
        return new ModuleDef(Plain.ModuleId, default, default,
            [new("w", "lane", default, SocketDirection.West), new("e", "lane", default, SocketDirection.East)],
            [Variation(Plain.VariationId, edges), Variation("latch_splint", edges),
                Variation(Welded.VariationId, edges.Where(e => e.From != "gap" && e.To != "gap"))]);
    }

    private static (LayoutDescriptor Layout, string? AppliedId, IReadOnlyList<string> MissingTargetIds, RunFlowInput Input,
        RunCountermeasureSnapshot Snapshot)
        Bind(FarmMemoryLedger? ledger, TraversalProfile litter, SlotPlacement? slot = null,
            string[]? gapEdges = null, string[]? closed = null, bool reverse = false,
            Func<LayoutDescriptor, LayoutRejection?>? validate = null, RunCountermeasureSnapshot? saved = null,
            ulong seed = 42, string? baseHash = null)
    {
        slot ??= Plain;
        var gap = Read("countermeasures", Gap + ".json");
        var target = gap.GetProperty("target");
        var stage = target.GetProperty("stageId").GetString()!;
        gapEdges ??= target.GetProperty("passageEdgeIds").EnumerateArray().Select(e => e.GetString()!).ToArray();
        (CountermeasureRule, string, string, IReadOnlyList<string>, string)[] catalog =
        [
            (new(gap.GetProperty("id").GetString()!, gap.GetProperty("trigger").GetProperty("escape_tag").GetString()!),
                target.GetProperty("moduleId").GetString()!, target.GetProperty("variationId").GetString()!,
                gapEdges, gap.GetProperty("effect").GetProperty("replacementVariationId").GetString()!),
            (Rules[1], Plain.ModuleId, Plain.VariationId, ["latch_in"], "latch_splint")
        ];
        var layout = new LayoutGenerator(stage, Hash, [slot], [slot]).Generate(seed, baseHash ?? Hash, _ => null, 2).Layout;
        var skeleton = new SkeletonDef(stage, slot.SlotId, slot.SlotId, [new(slot.SlotId, [slot.ModuleId], default, 0)], []);
        if (reverse) Array.Reverse(catalog);
        var context = new ValidationContext([litter], closed);
        ModuleDef[] modules = [Crossing(gapEdges.Contains("blind"))];
        validate ??= _ => null;
        return saved == null
            ? CountermeasureSlotBinder.ApplyForLitter(layout, ledger!, catalog, skeleton, modules, context, validate)
            : CountermeasureSlotBinder.ReplayForLitter(layout, saved, catalog, skeleton, modules, context, validate);
    }

    internal static (LayoutDescriptor Layout, RunCountermeasureSnapshot Snapshot) StartSmallRun(bool observeGap)
    {
        var ledger = observeGap ? Snapshot(Gate, Narrow) : Snapshot(Gate);
        Assert.Equal(Latch, Assert.Single(ledger.Countermeasures).Id);
        var result = Bind(ledger, Small);
        return (result.Layout, result.Snapshot);
    }

    internal static LayoutDescriptor ReplaySmallRun(RunCountermeasureSnapshot saved, ulong seed) =>
        Bind(null, Small, saved: saved, seed: seed, reverse: true).Layout;

    [Fact]
    public void LargeLitterCannotUseTheGapObservedInRunOne()
    {
        var snapshot = Snapshot(Narrow);
        var result = Bind(snapshot, Large);
        Assert.Equal("greybox", Assert.Single(result.Layout.Slots).VariationId);
        Assert.Null(result.AppliedId);
        Assert.Equal(RunFlowInputKind.ReserveWithoutCountermeasure, result.Input.Kind);
        Assert.Empty(result.MissingTargetIds);
        Assert.Null(Bind(snapshot, new(Large.Id, Large.SizeClass, 600, 0, [Narrow])).AppliedId);
        Assert.Equal(Gap, Bind(snapshot, Small).AppliedId);
        Assert.Empty(snapshot.LastApplied);
    }

    [Fact]
    public void MissingTargetKeepsTheBaseLayout()
    {
        foreach (var other in new[] { new SlotPlacement("crossing", Plain.ModuleId, "other", 0),
                     new SlotPlacement("crossing", "module.other", Plain.VariationId, 0) })
        {
            var result = Bind(Snapshot(Narrow), Small, other);
            Assert.Same(other, Assert.Single(result.Layout.Slots));
            Assert.Null(result.AppliedId);
            Assert.Equal(Gap, Assert.Single(result.MissingTargetIds));
            Assert.Equal(RunFlowInputKind.ReserveWithoutCountermeasure, result.Input.Kind);
        }
    }

    [Fact]
    public void MissingTargetInPlacementPoolAlsoSkipsRatherThanThrowing()
    {
        var other = new SlotPlacement("crossing", Plain.ModuleId, "other", 0);
        var binder = new CountermeasureSlotBinder("stage.farm_1", Hash, [other, Welded], [other],
            Snapshot(Narrow).Countermeasures, [(Gap, Plain.ModuleId, Plain.VariationId, Welded.VariationId)]);
        Assert.Equal(Gap, binder.MissingTargetId);
        Assert.Same(other, Assert.Single(binder.Generate(42, Hash, _ => null).Layout.Slots));
    }

    [Theory]
    [InlineData(true, Gap, "welded_gap")]
    [InlineData(false, Latch, "latch_splint")]
    public void FilterPrecedesBudgetAndReplayIsByteIdentical(bool small, string id, string replacement)
    {
        var ledger = Snapshot(Narrow, Gate);
        var profile = small ? Small : Large;
        Assert.Equal(Latch, Assert.Single(ledger.Countermeasures).Id);
        var result = Bind(ledger, profile);
        Assert.Equal(id, result.AppliedId);
        Assert.Equal(replacement, Assert.Single(result.Layout.Slots).VariationId);
        Assert.Equal(RunFlowInputKind.LayoutAccepted, result.Input.Kind);
        Assert.Equal(2, result.Layout.RainIntensity);
        Assert.Equal(2, result.Snapshot.RunOrdinal);
        Assert.Equal(new ActiveCountermeasure(id, 2, 3), result.Snapshot.Active);
        var replay = Bind(null, profile, reverse: true, saved: result.Snapshot);
        Assert.Equal(result.Layout.CanonicalBytes(), replay.Layout.CanonicalBytes());
        Assert.Equal(Latch, Assert.Single(ledger.Countermeasures).Id);
    }

    [Fact]
    public void SameScheduleButDifferentEligibleObservationsChangeTheContext()
    {
        var latchOnly = Snapshot(Gate);
        var withGap = Snapshot(Gate, Narrow);
        Assert.Equal(latchOnly.Countermeasures, withGap.Countermeasures);
        var skipped = Bind(latchOnly, Small);
        var welded = Bind(withGap, Small);
        Assert.Null(skipped.AppliedId);
        Assert.Equal(Gap, welded.AppliedId);
        Assert.Null(skipped.Snapshot.Active);
        Assert.Equal(Gap, welded.Snapshot.Active?.Id);
        Assert.NotEqual(skipped.Layout.GenerationContextHash, welded.Layout.GenerationContextHash);
        Assert.Equal(welded.Layout.CanonicalBytes(), Bind(Snapshot(Narrow, Gate), Small, reverse: true).Layout.CanonicalBytes());
        Assert.Equal(welded.Layout.CanonicalBytes(), Bind(Snapshot(Narrow), Small).Layout.CanonicalBytes());
    }

    [Fact]
    public void SameIdAndSlotsKeepTheScheduledIntervalInTheHash()
    {
        var scheduled = new ActiveCountermeasure(Gap, 1, 4);
        var ledger = new FarmMemoryLedger(1, [new(Narrow, 1)], [scheduled], []);
        var carried = Bind(ledger, Small);
        var fresh = Bind(Snapshot(Narrow), Small);
        Assert.Equal(scheduled, carried.Snapshot.Active);
        Assert.Equal(fresh.AppliedId, carried.AppliedId);
        Assert.Equal(fresh.Layout.Slots[0].VariationId, carried.Layout.Slots[0].VariationId);
        Assert.NotEqual(fresh.Layout.GenerationContextHash, carried.Layout.GenerationContextHash);
        Assert.Equal(carried.Layout.CanonicalBytes(), Bind(null, Small, saved: carried.Snapshot).Layout.CanonicalBytes());
    }

    [Fact]
    public void ReplayCannotReselectFromTheCatalogAndPreservesTheBaseContext()
    {
        var result = Bind(Snapshot(Gate, Narrow), Small);
        var other = Bind(null, Large, saved: result.Snapshot);
        Assert.Null(other.AppliedId);
        Assert.Equal(Gap, other.Snapshot.Active?.Id);
        var changed = Bind(null, Small, saved: result.Snapshot, baseHash: new string('b', 64));
        Assert.Equal(Gap, changed.AppliedId);
        Assert.NotEqual(result.Layout.GenerationContextHash, changed.Layout.GenerationContextHash);
        var missing = Bind(null, Small, new SlotPlacement("crossing", "module.other", "plain", 0), saved: result.Snapshot);
        Assert.Null(missing.AppliedId);
        Assert.Equal(Gap, Assert.Single(missing.MissingTargetIds));
        Assert.Equal(Gap, missing.Snapshot.Active?.Id);
    }

    [Fact]
    public void OnlyLastRunsObservedAndNotJustAppliedTagsCanSpendTheBudget()
    {
        Assert.Null(Bind(Snapshot(), Small).AppliedId);
        Assert.Null(Bind(Snapshot(Gate), Small).AppliedId);
        Assert.Equal(Latch, Bind(Snapshot(Gate), Large).AppliedId);
        var both = new TraversalProfile("both", "small", 300, 0, [Gate, Narrow]);
        var ledger = Snapshot(Narrow, Gate);
        Assert.Equal(Latch, Bind(ledger, both).AppliedId);
        Assert.True(ledger.TryFinalizeRun(2, [Narrow, Gate], [Latch], Rules));
        Assert.Equal(Gap, Bind(ledger, both).AppliedId);
        Assert.True(ledger.TryFinalizeRun(3, [Gate], [], Rules));
        Assert.Null(Bind(ledger, Small).AppliedId);
        Assert.True(ledger.TryFinalizeRun(4, [Narrow], [], Rules, maxActiveCountermeasures: 0));
        Assert.Null(Bind(ledger, Small).AppliedId);
    }

    [Fact]
    public void TargetEdgeMustBeOnAnOpenEntryToExitPathForThisProfile()
    {
        var ledger = Snapshot(Narrow);
        Assert.Null(Bind(ledger, Small, gapEdges: ["blind"]).AppliedId);
        Assert.Null(Bind(ledger, Small, gapEdges: ["absent"]).AppliedId);
        Assert.Null(Bind(ledger, Small, gapEdges: ["west_to_gap"], closed: ["crossing/west_to_gap"]).AppliedId);
        Assert.Equal(Gap, Bind(ledger, Small, gapEdges: ["west_to_gap"]).AppliedId);
    }

    [Theory]
    [InlineData(false, null)]
    [InlineData(true, Gap)]
    public void RealL1RequiresAnotherSmallRouteAndOnlyTheReachableSlotCanBeWelded(bool secondGap, string? expected)
    {
        const string stage = "stage.farm_1";
        var second = new SlotPlacement("second", Plain.ModuleId, Plain.VariationId, 0);
        SlotPlacement[] slots = secondGap ? [Plain, second] : [Plain];
        var layout = new LayoutGenerator(stage, Hash, slots, slots).Generate(42, Hash, _ => null).Layout;
        var skeleton = new SkeletonDef(stage, Plain.SlotId, slots.Last().SlotId,
            slots.Select(s => new SkeletonSlotDef(s.SlotId, [s.ModuleId], default, 0)),
            secondGap ? [new("joint", Plain.SlotId, "e", second.SlotId, "w", "lane")] : []);
        var module = Crossing();
        var validator = new LevelValidatorL1(skeleton, [module], new ValidatorRules(2, [], [], [], true));
        var matrix = new ValidationContext([Small, Large]);
        Assert.True(validator.Validate(layout, matrix).Passed);
        var result = CountermeasureSlotBinder.ApplyForLitter(layout, Snapshot(Narrow),
            [(Rules[0], Plain.ModuleId, Plain.VariationId, new[] { "west_to_gap" }, Welded.VariationId)],
            skeleton, [module], new ValidationContext([Small], secondGap ? ["crossing/west_to_gap"] : []),
            candidate => validator.Validate(candidate, matrix).ToRejection());
        Assert.Equal(expected, result.AppliedId);
        Assert.Same(Plain, result.Layout.Slots[0]);
        if (secondGap) Assert.Equal("welded_gap", result.Layout.Slots[1].VariationId);
        Assert.True(validator.Validate(result.Layout, matrix).Passed);
    }

    [Fact]
    public void RejectedMeasureValidatesFallbackAndNeverCountsAsApplied()
    {
        var attempts = new List<string>();
        var result = Bind(Snapshot(Narrow), Small, validate: layout =>
        {
            var variation = Assert.Single(layout.Slots).VariationId;
            attempts.Add(variation);
            return variation == "welded_gap" ? new LayoutRejection("R3") : null;
        });
        Assert.Equal(new[] { "welded_gap", "greybox" }, attempts);
        Assert.Null(result.AppliedId);
        Assert.Null(result.Snapshot.Active);
        Assert.Equal(result.Layout.CanonicalBytes(), Bind(null, Small, saved: result.Snapshot).Layout.CanonicalBytes());
        Assert.Equal(RunFlowInputKind.ReserveWithoutCountermeasure, result.Input.Kind);
        Assert.Throws<LayoutGenerationException>(() => Bind(Snapshot(Narrow), Small, validate: _ => new LayoutRejection("R3")));
    }
}
