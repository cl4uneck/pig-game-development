using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// Cases S-0..S-3 and S-5 from testing/m4-farm-memory-finalization-cases.md (pig-game-base),
/// executed over FarmMemoryLedger.TryFinalizeRun. Case S-4 (failure during file write) and
/// file-level failures live outside Sim.Core and are intentionally not covered here.
/// </summary>
public class FarmMemoryFinalizationCasesTests
{
    private const string NarrowGap = "tag.passage.narrow_gap";
    private const string Vent = "tag.passage.vent";
    private const string WeldedGap = "countermeasure.welded_gap_v1";

    // Document example: the only approved measure is welded_gap_v1 (trigger narrow_gap); no measure for vent.
    private static readonly CountermeasureRule[] Catalog =
    {
        new CountermeasureRule(WeldedGap, NarrowGap),
    };

    private sealed class Snapshot
    {
        public int LastCompleted;
        public List<FarmObservation> Observations = new();
        public List<ActiveCountermeasure> Countermeasures = new();
        public List<CountermeasureApplication> LastApplied = new();

        public static Snapshot Of(FarmMemoryLedger l) => new Snapshot
        {
            LastCompleted = l.LastCompletedRunOrdinal,
            Observations = new List<FarmObservation>(l.Observations),
            Countermeasures = new List<ActiveCountermeasure>(l.Countermeasures),
            LastApplied = new List<CountermeasureApplication>(l.LastApplied),
        };

        public void AssertEquals(FarmMemoryLedger l)
        {
            Assert.Equal(LastCompleted, l.LastCompletedRunOrdinal);
            Assert.Equal(Observations, l.Observations);
            Assert.Equal(Countermeasures, l.Countermeasures);
            Assert.Equal(LastApplied, l.LastApplied);
        }
    }

    // S-0: HostMetaSave.farmMemory after finalizing run 2.
    private static FarmMemoryLedger BuildS0() => new FarmMemoryLedger(
        lastCompletedRunOrdinal: 2,
        observations: new[]
        {
            new FarmObservation(NarrowGap, 1),
            new FarmObservation(NarrowGap, 2),
        },
        countermeasures: new[] { new ActiveCountermeasure(WeldedGap, 3, 4) },
        lastApplied: Array.Empty<CountermeasureApplication>());

    private static FarmMemoryLedger BuildAfterS1()
    {
        var ledger = BuildS0();
        Assert.True(ledger.TryFinalizeRun(3, new[] { Vent }, new[] { WeldedGap }, Catalog));
        return ledger;
    }

    [Fact]
    public void S0_SourceSnapshotIsAssembledAsDocumented()
    {
        FarmMemoryLedger s0 = BuildS0();

        Assert.Equal(2, s0.LastCompletedRunOrdinal);
        Assert.Equal(3, s0.NextRunOrdinal);
        Assert.Equal(
            new[] { new FarmObservation(NarrowGap, 1), new FarmObservation(NarrowGap, 2) },
            s0.Observations);
        Assert.Equal(new ActiveCountermeasure(WeldedGap, 3, 4), Assert.Single(s0.Countermeasures));
        Assert.Empty(s0.LastApplied); // I-3: measure was not in run 2 descriptor
        Assert.Single(s0.GetActiveCountermeasuresForRun(3));
    }

    [Fact]
    public void S1_MeasureAppliedInDescriptor_AddsLastAppliedAndEmptiesCountermeasures()
    {
        FarmMemoryLedger ledger = BuildS0();

        bool finalized = ledger.TryFinalizeRun(
            runOrdinal: 3,
            observedEscapeTags: new[] { Vent },
            appliedCountermeasureIds: new[] { WeldedGap },
            catalog: Catalog,
            maxActiveCountermeasures: FarmMemoryLedger.M4MaxActiveCountermeasures);

        Assert.True(finalized);
        Assert.Equal(3, ledger.LastCompletedRunOrdinal);
        Assert.Equal(
            new[]
            {
                new FarmObservation(NarrowGap, 1),
                new FarmObservation(NarrowGap, 2),
                new FarmObservation(Vent, 3),
            },
            ledger.Observations);
        Assert.Empty(ledger.Countermeasures);
        Assert.Equal(new CountermeasureApplication(WeldedGap, 3), Assert.Single(ledger.LastApplied));
    }

    [Fact]
    public void S2_MeasureAbsentFromDescriptor_LastAppliedStaysEmptyAndMeasureIsReselected()
    {
        FarmMemoryLedger ledger = BuildS0();

        bool finalized = ledger.TryFinalizeRun(
            runOrdinal: 3,
            observedEscapeTags: new[] { NarrowGap },
            appliedCountermeasureIds: Array.Empty<string>(),
            catalog: Catalog,
            maxActiveCountermeasures: FarmMemoryLedger.M4MaxActiveCountermeasures);

        Assert.True(finalized);
        Assert.Equal(3, ledger.LastCompletedRunOrdinal);
        Assert.Equal(
            new[]
            {
                new FarmObservation(NarrowGap, 1),
                new FarmObservation(NarrowGap, 2),
                new FarmObservation(NarrowGap, 3),
            },
            ledger.Observations);
        Assert.Equal(new ActiveCountermeasure(WeldedGap, 4, 5), Assert.Single(ledger.Countermeasures));
        Assert.Empty(ledger.LastApplied);
    }

    [Fact]
    public void S3_BeforeWrite_UnfinalizedStateIsS0AndSingleFinalizationYieldsS1ExactlyOnce()
    {
        FarmMemoryLedger ledger = BuildS0();
        Snapshot s0 = Snapshot.Of(ledger);

        // Crash before write: the host file is untouched, run 3 > counter 2, run is not completed.
        s0.AssertEquals(BuildS0());
        Assert.True(3 > ledger.LastCompletedRunOrdinal);
        Assert.DoesNotContain(ledger.Observations, o => o.ObservedRunOrdinal == 3);

        // Resume finalizes once; result equals S-1.
        Assert.True(ledger.TryFinalizeRun(3, new[] { Vent }, new[] { WeldedGap }, Catalog));
        Snapshot.Of(BuildAfterS1()).AssertEquals(ledger);

        int ventPairs = 0;
        foreach (FarmObservation o in ledger.Observations)
        {
            if (o.Equals(new FarmObservation(Vent, 3))) ventPairs++;
        }
        Assert.Equal(1, ventPairs);
    }

    [Fact]
    public void S3_RejectedInputLeavesS0Unchanged_NoIntermediateState()
    {
        FarmMemoryLedger ledger = BuildS0();
        Snapshot s0 = Snapshot.Of(ledger);

        Assert.Throws<ArgumentException>(() =>
            ledger.TryFinalizeRun(3, new[] { Vent, " " }, new[] { WeldedGap }, Catalog));

        s0.AssertEquals(ledger);
    }

    [Theory]
    [InlineData(3)]
    [InlineData(2)]
    [InlineData(1)]
    public void S5_ReFinalizeSlotNotAboveLastCompleted_ReturnsFalseAndKeepsStateBitForBit(int slotOrdinal)
    {
        FarmMemoryLedger ledger = BuildAfterS1();
        Snapshot afterS1 = Snapshot.Of(ledger);

        // The leftover slot even reports a different outcome: must still be ignored.
        bool accepted = ledger.TryFinalizeRun(
            runOrdinal: slotOrdinal,
            observedEscapeTags: new[] { Vent, NarrowGap },
            appliedCountermeasureIds: new[] { WeldedGap },
            catalog: Catalog,
            maxActiveCountermeasures: FarmMemoryLedger.M4MaxActiveCountermeasures);

        Assert.False(accepted);
        afterS1.AssertEquals(ledger);

        Assert.Equal(3, ledger.LastCompletedRunOrdinal);
        Assert.Single(ledger.Observations, new FarmObservation(Vent, 3));
        Assert.Empty(ledger.Countermeasures);
        Assert.Equal(new CountermeasureApplication(WeldedGap, 3), Assert.Single(ledger.LastApplied));
    }

    [Fact]
    public void S5_ReFinalizeViaCollectorOverload_AlsoReturnsFalseAndKeepsState()
    {
        FarmMemoryLedger ledger = BuildAfterS1();
        Snapshot afterS1 = Snapshot.Of(ledger);

        var collector = new RunObservationCollector(runOrdinal: 3);
        collector.TryRecordEscapeTag(Vent);

        Assert.False(ledger.TryFinalizeRun(collector, new[] { WeldedGap }, Catalog));
        afterS1.AssertEquals(ledger);
    }

    [Fact]
    public void I2_AtMostOneActiveMeasure_EvenWhenSeveralTagsMatch()
    {
        var catalog = new[]
        {
            new CountermeasureRule(WeldedGap, NarrowGap),
            new CountermeasureRule("countermeasure.vent_grate_v1", Vent),
        };
        var ledger = new FarmMemoryLedger();

        Assert.True(ledger.TryFinalizeRun(
            1, new[] { NarrowGap, Vent }, Array.Empty<string>(), catalog,
            FarmMemoryLedger.M4MaxActiveCountermeasures));

        Assert.Single(ledger.Countermeasures);
        Assert.Single(ledger.GetActiveCountermeasuresForRun(2));
    }

    [Fact]
    public void I2_CountermeasureWindowExcludesRightBoundary()
    {
        FarmMemoryLedger s0 = BuildS0(); // welded_gap_v1 on [3, 4)

        Assert.Empty(s0.GetActiveCountermeasuresForRun(2));
        Assert.Single(s0.GetActiveCountermeasuresForRun(3));
        Assert.Empty(s0.GetActiveCountermeasuresForRun(4));
    }

    [Fact]
    public void I4_ObservationOfRunOneIsDroppedAfterFinalizingRunFour()
    {
        FarmMemoryLedger ledger = BuildS0();

        Assert.True(ledger.TryFinalizeRun(3, new[] { Vent }, new[] { WeldedGap }, Catalog));
        Assert.Contains(new FarmObservation(NarrowGap, 1), ledger.Observations);

        Assert.True(ledger.TryFinalizeRun(4, new[] { Vent }, Array.Empty<string>(), Catalog));
        Assert.DoesNotContain(new FarmObservation(NarrowGap, 1), ledger.Observations);
        Assert.Contains(new FarmObservation(NarrowGap, 2), ledger.Observations);
    }
}
