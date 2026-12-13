using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class FarmMemoryLedgerTests
{
    private static readonly CountermeasureRule[] DefaultCatalog =
    {
        new CountermeasureRule("countermeasure.welded_gap_v1", "tag.passage.narrow_gap"),
        new CountermeasureRule("countermeasure.vent_grate_v1", "tag.passage.vent"),
        new CountermeasureRule("countermeasure.ground_deck_v1", "tag.passage.soft_ground"),
        new CountermeasureRule("countermeasure.reinforced_latch_v1", "tag.passage.latch"),
        new CountermeasureRule("countermeasure.camera_v1", "tag.passage.service_corridor"),
        new CountermeasureRule("countermeasure.door_sensor_v1", "tag.passage.loading_door"),
    };

    [Fact]
    public void RunObservationCollector_DeduplicatesRepeatedEscapeTagsWithinRun()
    {
        var collector = new RunObservationCollector(runOrdinal: 1);

        Assert.True(collector.TryRecordEscapeTag("tag.passage.vent"));
        Assert.False(collector.TryRecordEscapeTag("tag.passage.vent"));
        Assert.True(collector.TryRecordEscapeTag("tag.passage.narrow_gap"));
        Assert.False(collector.TryRecordEscapeTag("tag.passage.narrow_gap"));

        Assert.Equal(2, collector.Count);
        Assert.Equal(new[] { "tag.passage.narrow_gap", "tag.passage.vent" }, collector.GetSortedTags());
    }

    [Fact]
    public void FinalizeRun_DeduplicatesTagsAndSchedulesHalfOpenIntervalForNextRun()
    {
        var ledger = new FarmMemoryLedger();
        Assert.Equal(0, ledger.LastCompletedRunOrdinal);
        Assert.Equal(1, ledger.NextRunOrdinal);

        bool finalized = ledger.TryFinalizeRun(
            runOrdinal: 1,
            observedEscapeTags: new[] { "tag.passage.narrow_gap", "tag.passage.narrow_gap", "tag.passage.narrow_gap" },
            appliedCountermeasureIds: Array.Empty<string>(),
            catalog: DefaultCatalog,
            maxActiveCountermeasures: FarmMemoryLedger.M3MaxActiveCountermeasures);

        Assert.True(finalized);
        Assert.Equal(1, ledger.LastCompletedRunOrdinal);
        Assert.Equal(2, ledger.NextRunOrdinal);

        FarmObservation obs = Assert.Single(ledger.Observations);
        Assert.Equal(new FarmObservation("tag.passage.narrow_gap", 1), obs);

        ActiveCountermeasure cm = Assert.Single(ledger.Countermeasures);
        Assert.Equal("countermeasure.welded_gap_v1", cm.Id);
        Assert.Equal(2, cm.ActiveFromRunOrdinal);
        Assert.Equal(3, cm.ExpiresBeforeRunOrdinal);

        Assert.False(cm.IsActiveAt(1));
        Assert.True(cm.IsActiveAt(2));
        Assert.False(cm.IsActiveAt(3));
        Assert.Empty(ledger.GetActiveCountermeasuresForRun(1));
        Assert.Single(ledger.GetActiveCountermeasuresForRun(2));
        Assert.Empty(ledger.GetActiveCountermeasuresForRun(3));
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(2)]
    public void FinalizeRun_RejectsReplayWhenRunOrdinalNotGreaterThanLastCompleted(int replayOrdinal)
    {
        var ledger = new FarmMemoryLedger();
        Assert.True(ledger.TryFinalizeRun(1, new[] { "tag.passage.narrow_gap" }, Array.Empty<string>(), DefaultCatalog));
        Assert.True(ledger.TryFinalizeRun(2, new[] { "tag.passage.vent" }, new[] { "countermeasure.welded_gap_v1" }, DefaultCatalog));

        var observationsBefore = new List<FarmObservation>(ledger.Observations);
        var countermeasuresBefore = new List<ActiveCountermeasure>(ledger.Countermeasures);
        var lastAppliedBefore = new List<CountermeasureApplication>(ledger.LastApplied);

        bool accepted = ledger.TryFinalizeRun(
            runOrdinal: replayOrdinal,
            observedEscapeTags: new[] { "tag.passage.latch" },
            appliedCountermeasureIds: new[] { "countermeasure.vent_grate_v1" },
            catalog: DefaultCatalog);

        Assert.False(accepted);
        Assert.Equal(2, ledger.LastCompletedRunOrdinal);
        Assert.Equal(observationsBefore, ledger.Observations);
        Assert.Equal(countermeasuresBefore, ledger.Countermeasures);
        Assert.Equal(lastAppliedBefore, ledger.LastApplied);
    }

    [Fact]
    public void FinalizeRun_RemainsAtomicWhenValidationFails()
    {
        var ledger = new FarmMemoryLedger();
        Assert.True(ledger.TryFinalizeRun(1, new[] { "tag.passage.narrow_gap" }, Array.Empty<string>(), DefaultCatalog));

        var duplicateCatalog = new[]
        {
            new CountermeasureRule("countermeasure.dup", "tag.passage.vent"),
            new CountermeasureRule("countermeasure.dup", "tag.passage.latch"),
        };

        Assert.Throws<ArgumentException>(() =>
            ledger.TryFinalizeRun(2, new[] { "tag.passage.vent" }, new[] { "countermeasure.welded_gap_v1" }, duplicateCatalog));

        Assert.Equal(1, ledger.LastCompletedRunOrdinal);
        Assert.Single(ledger.Observations);
        Assert.Empty(ledger.LastApplied);
        Assert.Equal("countermeasure.welded_gap_v1", Assert.Single(ledger.Countermeasures).Id);
    }

    [Fact]
    public void FinalizeRun_PrunesObservationsOlderThanThreeCompletedRuns()
    {
        var ledger = new FarmMemoryLedger();

        Assert.True(ledger.TryFinalizeRun(1, new[] { "tag.passage.narrow_gap" }, Array.Empty<string>(), DefaultCatalog));
        Assert.True(ledger.TryFinalizeRun(2, new[] { "tag.passage.vent" }, Array.Empty<string>(), DefaultCatalog));
        Assert.True(ledger.TryFinalizeRun(3, new[] { "tag.passage.soft_ground" }, Array.Empty<string>(), DefaultCatalog));

        Assert.Equal(3, ledger.Observations.Count);
        Assert.Contains(new FarmObservation("tag.passage.narrow_gap", 1), ledger.Observations);

        Assert.True(ledger.TryFinalizeRun(4, new[] { "tag.passage.latch" }, Array.Empty<string>(), DefaultCatalog));

        Assert.Equal(3, ledger.Observations.Count);
        Assert.DoesNotContain(new FarmObservation("tag.passage.narrow_gap", 1), ledger.Observations);
        Assert.Contains(new FarmObservation("tag.passage.vent", 2), ledger.Observations);
        Assert.Contains(new FarmObservation("tag.passage.soft_ground", 3), ledger.Observations);
        Assert.Contains(new FarmObservation("tag.passage.latch", 4), ledger.Observations);
    }

    [Fact]
    public void FinalizeRun_SkipsCountermeasureAppliedInPreviousRun()
    {
        var ledger = new FarmMemoryLedger();

        // Run 1: narrow_gap observed -> welded_gap scheduled for run 2.
        Assert.True(ledger.TryFinalizeRun(1, new[] { "tag.passage.narrow_gap" }, Array.Empty<string>(), DefaultCatalog));
        Assert.Equal("countermeasure.welded_gap_v1", Assert.Single(ledger.Countermeasures).Id);

        // Run 2: welded_gap was actually applied AND narrow_gap was still observed; no other tag -> nothing scheduled for run 3.
        Assert.True(ledger.TryFinalizeRun(2, new[] { "tag.passage.narrow_gap" }, new[] { "countermeasure.welded_gap_v1" }, DefaultCatalog));
        Assert.Empty(ledger.Countermeasures);
        Assert.Equal(new CountermeasureApplication("countermeasure.welded_gap_v1", 2), Assert.Single(ledger.LastApplied));

        // Run 3: welded_gap was NOT applied in run 3 (only in run 2), so narrow_gap can schedule welded_gap again for run 4.
        Assert.True(ledger.TryFinalizeRun(3, new[] { "tag.passage.narrow_gap" }, Array.Empty<string>(), DefaultCatalog));
        ActiveCountermeasure next = Assert.Single(ledger.Countermeasures);
        Assert.Equal("countermeasure.welded_gap_v1", next.Id);
        Assert.Equal(4, next.ActiveFromRunOrdinal);
        Assert.Equal(5, next.ExpiresBeforeRunOrdinal);
    }

    [Fact]
    public void FinalizeRun_RotatesByNeverAppliedThenOldestAppliedThenOrdinalId()
    {
        var ledger = new FarmMemoryLedger();

        // Seed history:
        // - countermeasure.camera_v1 applied in run 1
        // - countermeasure.door_sensor_v1 applied in run 2
        // - countermeasure.vent_grate_v1 never applied
        // - countermeasure.ground_deck_v1 never applied (alphabetically before vent_grate_v1)
        var initial = new FarmMemoryLedger(
            lastCompletedRunOrdinal: 2,
            observations: Array.Empty<FarmObservation>(),
            countermeasures: Array.Empty<ActiveCountermeasure>(),
            lastApplied: new[]
            {
                new CountermeasureApplication("countermeasure.camera_v1", 1),
                new CountermeasureApplication("countermeasure.door_sensor_v1", 2),
            });

        // Run 3 observes all 4 tags; door_sensor_v1 was NOT applied in run 3.
        // Expected priority:
        // 1. never applied: ground_deck_v1 vs vent_grate_v1 -> ground_deck_v1 wins by Ordinal id.
        Assert.True(initial.TryFinalizeRun(
            3,
            new[]
            {
                "tag.passage.vent",
                "tag.passage.door_sensor", // ignored if not in catalog, use loading_door:
                "tag.passage.loading_door",
                "tag.passage.service_corridor",
                "tag.passage.soft_ground",
            },
            Array.Empty<string>(),
            DefaultCatalog,
            FarmMemoryLedger.M3MaxActiveCountermeasures));

        Assert.Equal("countermeasure.ground_deck_v1", Assert.Single(initial.Countermeasures).Id);

        // Now test M4 limit = 2 when only previously-applied measures are eligible:
        // - camera_v1 (last applied 1)
        // - door_sensor_v1 (last applied 2)
        // - ground_deck_v1 (last applied 4, skipped for run 5)
        Assert.True(initial.TryFinalizeRun(
            4,
            new[] { "tag.passage.soft_ground", "tag.passage.loading_door", "tag.passage.service_corridor" },
            new[] { "countermeasure.ground_deck_v1" },
            DefaultCatalog,
            FarmMemoryLedger.M4MaxActiveCountermeasures));

        Assert.Equal(2, initial.Countermeasures.Count);
        Assert.Equal("countermeasure.camera_v1", initial.Countermeasures[0].Id);
        Assert.Equal("countermeasure.door_sensor_v1", initial.Countermeasures[1].Id);
        Assert.All(initial.Countermeasures, cm =>
        {
            Assert.Equal(5, cm.ActiveFromRunOrdinal);
            Assert.Equal(6, cm.ExpiresBeforeRunOrdinal);
        });

        // Keep unused variable warning-free while confirming fresh ledger starts clean.
        Assert.Equal(0, ledger.LastCompletedRunOrdinal);
    }

    [Fact]
    public void FinalizeRun_IsDeterministicRegardlessOfInputOrder()
    {
        var tagsA = new[] { "tag.passage.vent", "tag.passage.narrow_gap", "tag.passage.latch", "tag.passage.vent" };
        var tagsB = new[] { "tag.passage.latch", "tag.passage.narrow_gap", "tag.passage.vent" };

        var catalogReversed = new CountermeasureRule[DefaultCatalog.Length];
        for (int i = 0; i < DefaultCatalog.Length; i++)
        {
            catalogReversed[i] = DefaultCatalog[DefaultCatalog.Length - 1 - i];
        }

        var ledgerA = new FarmMemoryLedger();
        var ledgerB = new FarmMemoryLedger();

        Assert.True(ledgerA.TryFinalizeRun(1, tagsA, Array.Empty<string>(), DefaultCatalog, FarmMemoryLedger.M4MaxActiveCountermeasures));
        Assert.True(ledgerB.TryFinalizeRun(1, tagsB, Array.Empty<string>(), catalogReversed, FarmMemoryLedger.M4MaxActiveCountermeasures));

        Assert.Equal(ledgerA.Observations, ledgerB.Observations);
        Assert.Equal(ledgerA.Countermeasures, ledgerB.Countermeasures);
        Assert.Equal(ledgerA.LastApplied, ledgerB.LastApplied);
    }
}
