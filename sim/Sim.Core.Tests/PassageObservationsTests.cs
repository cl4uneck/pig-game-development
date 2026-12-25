using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using Sim.Core.LevelGen;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public class PassageObservationsTests
{
    private const ulong RunSeed = 42;
    private const string CreatedUtc = "2026-12-16T00:00:00Z";
    private const string Stage = "stage.farm_1";
    private static readonly string ContentVersion = new('c', 64);
    private static readonly string ContextHash = new('a', 64);
    private static readonly SlotPlacement GapSlot = new("gap_slot", "module.fence_gap", "greybox", 0);
    private static readonly SlotPlacement GateSlot = new("gate_slot", "module.pen_gate", "greybox", 0);

    private static LayoutDescriptor BuildLayout(params SlotPlacement[] slots) => BuildLayout(Stage, slots);

    private static LayoutDescriptor BuildLayout(string stage, params SlotPlacement[] slots) =>
        LayoutDescriptor.FromPlacements(RunSeed, stage, ContentVersion, ContextHash,
            slots.OrderBy(slot => slot.SlotId, StringComparer.Ordinal).ToArray(), null);

    private static PassageMarkup[] RealMarkup()
    {
        var folder = Path.Combine(RepoPaths.Content, "data", "countermeasures");
        var markup = Directory.GetFiles(folder, "*.json")
            .OrderBy(path => path, StringComparer.Ordinal)
            .Select(path =>
            {
                var json = JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(path));
                var target = json.GetProperty("target");
                return new PassageMarkup(
                    json.GetProperty("id").GetString()!,
                    json.GetProperty("trigger").GetProperty("escape_tag").GetString()!,
                    target.GetProperty("stageId").GetString()!,
                    target.GetProperty("moduleId").GetString()!,
                    target.GetProperty("variationId").GetString()!,
                    target.GetProperty("passageEdgeIds").EnumerateArray().Select(edge => edge.GetString()!).ToArray());
            })
            .ToArray();
        Assert.Equal(2, markup.Length);
        return markup;
    }

    private static HashSet<string> ModuleEdges(string moduleFile, string variationId)
    {
        var module = JsonSerializer.Deserialize<JsonElement>(
            File.ReadAllBytes(Path.Combine(RepoPaths.Content, "data", "modules", moduleFile)));
        var variation = module.GetProperty("variations").EnumerateArray()
            .Single(item => item.GetProperty("variationId").GetString() == variationId);
        return variation.GetProperty("graph").GetProperty("edges").EnumerateArray()
            .Select(edge => edge.GetProperty("id").GetString()!)
            .ToHashSet(StringComparer.Ordinal);
    }

    private static PassageTransition Crossed(string slotId, string moduleId, string variationId, string edgeId) =>
        PassageTransition.Crossed(slotId, moduleId, variationId, edgeId);

    private static (PassageObservations Restored, SimSnapshot Snapshot) RoundTrip(
        PassageObservations source, LayoutDescriptor layout, PassageMarkup[] markup)
    {
        var sourceWorld = new SimWorldState(tick: 15, rng: new RngStreams(RunSeed));
        source.StoreIn(sourceWorld);
        var envelope = RunSaveSnapshot.Create(sourceWorld, Encoding.UTF8.GetString(layout.CanonicalBytes()),
            ContentVersion, "0.3.0", CreatedUtc);
        var saved = JsonSerializer.Deserialize<SaveEnvelope>(JsonSerializer.SerializeToUtf8Bytes(envelope))!;
        var target = new SimWorldState(rng: new RngStreams(RunSeed));
        var result = RunSaveSnapshot.Restore(saved, target);
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(Encoding.UTF8.GetString(layout.CanonicalBytes()), result.Value);
        var snapshot = target.Capture();
        return (PassageObservations.Restore(snapshot, layout, markup), snapshot);
    }

    private static byte[] RawSection(int runOrdinal, params string[] tags)
    {
        using var stream = new MemoryStream();
        using (var writer = new BinaryWriter(stream, new UTF8Encoding(false), leaveOpen: true))
        {
            writer.Write(runOrdinal);
            writer.Write(tags.Length);
            foreach (var tag in tags) writer.Write(tag);
        }
        return stream.ToArray();
    }

    [Fact]
    public void RealCountermeasureCatalogMatchesGapAndGateModuleGraphs()
    {
        var markup = RealMarkup();
        Assert.Equal(new[] { "countermeasure.latch_splint_v1", "countermeasure.welded_gap_v1" },
            markup.Select(entry => entry.CountermeasureId).OrderBy(id => id, StringComparer.Ordinal));

        var gap = markup.Single(entry => entry.CountermeasureId == "countermeasure.welded_gap_v1");
        Assert.Equal(PassageTags.NarrowGap, gap.EscapeTag);
        Assert.Equal(Stage, gap.StageId);
        Assert.Equal("module.fence_gap", gap.ModuleId);
        Assert.Equal("greybox", gap.VariationId);
        Assert.Equal(new[] { "east_to_gap", "gap_to_east", "gap_to_west", "west_to_gap" },
            gap.PassageEdgeIds.OrderBy(id => id, StringComparer.Ordinal));
        var gapEdges = ModuleEdges("module.fence_gap.module.json", "greybox");
        Assert.All(gap.PassageEdgeIds, edge => Assert.Contains(edge, gapEdges));
        Assert.DoesNotContain("west_to_east", gap.PassageEdgeIds);
        Assert.DoesNotContain("west_to_gap", ModuleEdges("module.fence_gap.module.json", "welded_gap"));

        var latch = markup.Single(entry => entry.CountermeasureId == "countermeasure.latch_splint_v1");
        Assert.Equal(PassageTags.Latch, latch.EscapeTag);
        Assert.Equal(Stage, latch.StageId);
        Assert.Equal("module.pen_gate", latch.ModuleId);
        Assert.Equal("greybox", latch.VariationId);
        Assert.Equal(new[] { "east_to_latch", "latch_to_east" },
            latch.PassageEdgeIds.OrderBy(id => id, StringComparer.Ordinal));
        var gateEdges = ModuleEdges("module.pen_gate.module.json", "greybox");
        Assert.All(latch.PassageEdgeIds, edge => Assert.Contains(edge, gateEdges));
        Assert.DoesNotContain("latch_to_west", latch.PassageEdgeIds);
        Assert.DoesNotContain("west_to_east", latch.PassageEdgeIds);
    }

    [Theory]
    [InlineData("gap_slot", "module.fence_gap", "greybox", "west_to_gap", PassageTags.NarrowGap)]
    [InlineData("gap_slot", "module.fence_gap", "greybox", "gap_to_west", PassageTags.NarrowGap)]
    [InlineData("gap_slot", "module.fence_gap", "greybox", "gap_to_east", PassageTags.NarrowGap)]
    [InlineData("gap_slot", "module.fence_gap", "greybox", "east_to_gap", PassageTags.NarrowGap)]
    [InlineData("gate_slot", "module.pen_gate", "greybox", "latch_to_east", PassageTags.Latch)]
    [InlineData("gate_slot", "module.pen_gate", "greybox", "east_to_latch", PassageTags.Latch)]
    public void EveryMarkedEdgeRecordsItsCatalogTag(
        string slotId, string moduleId, string variationId, string edgeId, string expectedTag)
    {
        var observations = new PassageObservations(BuildLayout(GapSlot, GateSlot), RealMarkup(), runOrdinal: 1);

        Assert.True(observations.TryRecord(Crossed(slotId, moduleId, variationId, edgeId)));
        Assert.Equal(new[] { expectedTag }, observations.Collector.GetSortedTags());
        Assert.Equal(1, observations.Collector.RunOrdinal);
    }

    [Fact]
    public void TwoPlayersAndReverseCrossingsGiveOneObservationPerTagPerRun()
    {
        var observations = new PassageObservations(BuildLayout(GapSlot, GateSlot), RealMarkup(), runOrdinal: 1);

        Assert.True(observations.TryRecord(
            Crossed("gap_slot", "module.fence_gap", "greybox", "west_to_gap")));
        Assert.False(observations.TryRecord(
            Crossed("gap_slot", "module.fence_gap", "greybox", "gap_to_west")));
        Assert.False(observations.TryRecord(
            Crossed("gap_slot", "module.fence_gap", "greybox", "east_to_gap")));
        Assert.Equal(new[] { PassageTags.NarrowGap }, observations.Collector.GetSortedTags());

        Assert.True(observations.TryRecord(
            Crossed("gate_slot", "module.pen_gate", "greybox", "latch_to_east")));
        Assert.False(observations.TryRecord(
            Crossed("gate_slot", "module.pen_gate", "greybox", "east_to_latch")));
        Assert.Equal(new[] { PassageTags.Latch, PassageTags.NarrowGap }, observations.Collector.GetSortedTags());
        Assert.Equal(2, observations.Collector.Count);
        Assert.Equal(1, observations.Collector.RunOrdinal);
    }

    [Theory]
    [InlineData("gap_slot", "module.fence_gap", "greybox", "west_to_gap")]
    [InlineData("gate_slot", "module.pen_gate", "greybox", "latch_to_east")]
    public void LatchOpeningWithoutCrossingRecordsNothing(
        string slotId, string moduleId, string variationId, string edgeId)
    {
        var observations = new PassageObservations(BuildLayout(GapSlot, GateSlot), RealMarkup(), runOrdinal: 1);

        Assert.False(observations.TryRecord(
            PassageTransition.LatchOpenedWithoutCrossing(slotId, moduleId, variationId, edgeId)));
        Assert.Empty(observations.Collector.GetSortedTags());
    }

    [Theory]
    [InlineData("gap_slot", "module.fence_gap", "greybox", "west_to_gap")]
    [InlineData("gate_slot", "module.pen_gate", "greybox", "latch_to_east")]
    public void DeniedPassageRecordsNothing(
        string slotId, string moduleId, string variationId, string edgeId)
    {
        var observations = new PassageObservations(BuildLayout(GapSlot, GateSlot), RealMarkup(), runOrdinal: 1);

        Assert.False(observations.TryRecord(
            PassageTransition.Denied(slotId, moduleId, variationId, edgeId)));
        Assert.Empty(observations.Collector.GetSortedTags());
    }

    [Theory]
    [InlineData("missing_slot", "module.fence_gap", "greybox", "west_to_gap")]
    [InlineData("gap_slot", "module.pen_gate", "greybox", "west_to_gap")]
    [InlineData("gap_slot", "module.fence_gap", "welded_gap", "west_to_gap")]
    [InlineData("gap_slot", "module.fence_gap", "greybox", "west_to_east")]
    [InlineData("gap_slot", "module.fence_gap", "greybox", "missing_edge")]
    [InlineData("missing_slot", "module.pen_gate", "greybox", "latch_to_east")]
    [InlineData("gate_slot", "module.fence_gap", "greybox", "latch_to_east")]
    [InlineData("gate_slot", "module.pen_gate", "latch_splint", "latch_to_east")]
    [InlineData("gate_slot", "module.pen_gate", "greybox", "latch_to_west")]
    [InlineData("gate_slot", "module.pen_gate", "greybox", "east_to_west")]
    [InlineData("gate_slot", "module.pen_gate", "greybox", "missing_edge")]
    public void WrongAddressModuleVariationOrUnmarkedEdgeRecordsNothing(
        string slotId, string moduleId, string variationId, string edgeId)
    {
        var observations = new PassageObservations(BuildLayout(GapSlot, GateSlot), RealMarkup(), runOrdinal: 1);

        Assert.False(observations.TryRecord(Crossed(slotId, moduleId, variationId, edgeId)));
        Assert.Empty(observations.Collector.GetSortedTags());
    }

    [Fact]
    public void ActiveVariationMustMatchCatalogTargetAndContainTheEdge()
    {
        var markup = RealMarkup();
        var weldedGap = new PassageObservations(
            BuildLayout(new SlotPlacement("gap_slot", "module.fence_gap", "welded_gap", 0)), markup, runOrdinal: 1);
        Assert.False(weldedGap.TryRecord(
            Crossed("gap_slot", "module.fence_gap", "welded_gap", "west_to_gap")));
        Assert.False(weldedGap.TryRecord(
            Crossed("gap_slot", "module.fence_gap", "greybox", "west_to_gap")));
        Assert.Empty(weldedGap.Collector.GetSortedTags());

        var latchSplint = new PassageObservations(
            BuildLayout(new SlotPlacement("gate_slot", "module.pen_gate", "latch_splint", 0)), markup, runOrdinal: 1);
        Assert.False(latchSplint.TryRecord(
            Crossed("gate_slot", "module.pen_gate", "latch_splint", "latch_to_east")));
        Assert.False(latchSplint.TryRecord(
            Crossed("gate_slot", "module.pen_gate", "greybox", "latch_to_east")));
        Assert.Empty(latchSplint.Collector.GetSortedTags());
    }

    [Fact]
    public void StageMustMatchCatalogMarkup()
    {
        var observations = new PassageObservations(BuildLayout("stage.farm_2", GapSlot, GateSlot), RealMarkup(), runOrdinal: 1);

        Assert.False(observations.TryRecord(
            Crossed("gap_slot", "module.fence_gap", "greybox", "west_to_gap")));
        Assert.False(observations.TryRecord(
            Crossed("gate_slot", "module.pen_gate", "greybox", "latch_to_east")));
        Assert.Empty(observations.Collector.GetSortedTags());
    }

    [Fact]
    public void RestoresPendingObservationsThroughRunSaveWithoutFinalizing()
    {
        var markup = RealMarkup();
        var layout = BuildLayout(GapSlot, GateSlot);
        var rules = markup.Select(entry => new CountermeasureRule(entry.CountermeasureId, entry.EscapeTag)).ToArray();
        var ledger = new FarmMemoryLedger();
        Assert.True(ledger.TryFinalizeRun(1, new[] { PassageTags.NarrowGap }, Array.Empty<string>(), rules));
        Assert.Equal(1, ledger.LastCompletedRunOrdinal);

        var pending = new PassageObservations(layout, markup, ledger.NextRunOrdinal);
        Assert.Equal(2, pending.RunOrdinal);
        Assert.True(pending.TryRecord(Crossed("gap_slot", "module.fence_gap", "greybox", "west_to_gap")));
        Assert.False(pending.TryRecord(Crossed("gap_slot", "module.fence_gap", "greybox", "gap_to_west")));
        Assert.Equal(new[] { PassageTags.NarrowGap }, pending.Collector.GetSortedTags());

        var (restored, snapshot) = RoundTrip(pending, layout, markup);

        Assert.Equal(2, restored.RunOrdinal);
        Assert.Equal(pending.Collector.RunOrdinal, restored.Collector.RunOrdinal);
        Assert.Equal(pending.Collector.GetSortedTags(), restored.Collector.GetSortedTags());
        Assert.Single(snapshot.PrivateState, section => section.Key == PassageObservations.SectionKey);
        Assert.Equal(1, ledger.LastCompletedRunOrdinal);
        Assert.DoesNotContain(ledger.Observations, observation => observation.ObservedRunOrdinal == 2);

        Assert.False(restored.TryRecord(Crossed("gap_slot", "module.fence_gap", "greybox", "west_to_gap")));
        Assert.False(restored.TryRecord(Crossed("gap_slot", "module.fence_gap", "greybox", "gap_to_west")));
        Assert.Equal(new[] { PassageTags.NarrowGap }, restored.Collector.GetSortedTags());

        Assert.True(restored.TryRecord(Crossed("gate_slot", "module.pen_gate", "greybox", "latch_to_east")));
        Assert.False(restored.TryRecord(Crossed("gate_slot", "module.pen_gate", "greybox", "east_to_latch")));
        Assert.Equal(new[] { PassageTags.Latch, PassageTags.NarrowGap }, restored.Collector.GetSortedTags());

        Assert.True(ledger.TryFinalizeRun(restored.Collector, Array.Empty<string>(), rules));
        Assert.Equal(restored.RunOrdinal, ledger.LastCompletedRunOrdinal);
        var finalized = ledger.Observations
            .Where(observation => observation.ObservedRunOrdinal == restored.RunOrdinal)
            .Select(observation => observation.EscapeTag)
            .OrderBy(tag => tag, StringComparer.Ordinal)
            .ToArray();
        Assert.Equal(restored.Collector.GetSortedTags(), finalized);
        Assert.Equal(new[] { PassageTags.NarrowGap }, ledger.Observations
            .Where(observation => observation.ObservedRunOrdinal == 1)
            .Select(observation => observation.EscapeTag)
            .ToArray());
    }

    [Fact]
    public void RestoreRejectsMissingTruncatedAndNonCanonicalSections()
    {
        var markup = RealMarkup();
        var layout = BuildLayout(GapSlot, GateSlot);
        var world = new SimWorldState(rng: new RngStreams(RunSeed));
        Assert.Throws<FormatException>(() => PassageObservations.Restore(world.Capture(), layout, markup));

        var observations = new PassageObservations(layout, markup, runOrdinal: 1);
        Assert.True(observations.TryRecord(Crossed("gap_slot", "module.fence_gap", "greybox", "west_to_gap")));
        observations.StoreIn(world);
        var section = world.Capture().PrivateState.Single(entry => entry.Key == PassageObservations.SectionKey);
        var bytes = section.Data.ToArray();
        Assert.NotEqual(RunCountermeasureSnapshot.SectionKey, PassageObservations.SectionKey);

        void Reject(byte[] invalid)
        {
            world.SetPrivateState(PassageObservations.SectionKey, invalid);
            Assert.Throws<FormatException>(() => PassageObservations.Restore(world.Capture(), layout, markup));
        }

        Reject(bytes[..^1]);
        Reject(new byte[] { 0 }.Concat(bytes).ToArray());
        Reject(RawSection(0, PassageTags.NarrowGap));
        Reject(RawSection(1, PassageTags.NarrowGap, PassageTags.NarrowGap));
        Reject(RawSection(1, ""));
        Reject(RawSection(1, PassageTags.NarrowGap, PassageTags.Latch));
        Reject(new byte[] { 1, 2, 3 });
    }
}
