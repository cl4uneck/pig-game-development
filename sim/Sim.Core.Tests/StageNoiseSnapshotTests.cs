using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using System.Text;
using System.Text.Json;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// M3-SIM-STAGE-NOISE-RESUME (R16, R18, R36, ADR-006): stage noise, alertness, crossed thresholds
/// and noise receipts survive a RunSave snapshot; restore does not replay old crossings, keeps
/// duplicate/place-mismatch handling and rejects corrupted sections before changing live state.
/// </summary>
public class StageNoiseSnapshotTests
{
    private const ulong RunSeed = 4242UL;
    private const string Layout = "layout.test.v1";
    private static readonly string ContentVersion = new('a', 64);
    private const string GameVersion = "0.3.0";
    private const string CreatedUtc = "2026-12-16T00:00:00Z";

    private static SimWorldState CreateWorld(long tick = 0)
    {
        var world = new SimWorldState(tick, new RngStreams(RunSeed));
        world.AddPig(new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 0));
        return world;
    }

    private static byte[] Store(StageNoiseReceipt receipt, SimWorldState world)
    {
        StageNoiseSnapshot.Capture(receipt).StoreIn(world);
        return world.Capture().PrivateState.Single(s => s.Key == StageNoiseSnapshot.SectionKey).Data.ToArray();
    }

    private static StageNoiseReceipt RoundTrip(StageNoiseReceipt receipt)
    {
        var world = CreateWorld();
        Store(receipt, world);
        return StageNoiseSnapshot.Restore(world.Capture());
    }

    private static StageNoiseReceipt RestoreThroughRunSave(StageNoiseReceipt receipt, SimWorldState source, SimWorldState target)
    {
        Store(receipt, source);
        SaveEnvelope envelope = RunSaveSnapshot.Create(source, Layout, ContentVersion, GameVersion, CreatedUtc);
        SaveEnvelope saved = JsonSerializer.Deserialize<SaveEnvelope>(JsonSerializer.SerializeToUtf8Bytes(envelope))!;

        SaveOperationResult<string> result = RunSaveSnapshot.Restore(saved, target);
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(Layout, result.Value);
        return StageNoiseSnapshot.Restore(target.Capture());
    }

    [Fact]
    public void Capture_RestoresNoiseAlertnessThresholdsStimuliAndDiagnostics()
    {
        var counter = new StageNoiseCounter(10m, 20m, 30m);
        var receipt = new StageNoiseReceipt(counter);
        Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("p1-1", new NoiseSourceCell(1, 2), 7, 6m, 1.25m));
        Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("p2-1", new NoiseSourceCell(5, 6), 7, 5m));
        Assert.Equal(NoiseReceiptOutcome.PlaceMismatch, receipt.Confirm("p1-1", new NoiseSourceCell(9, 9), 8, 6m, 1.25m));
        counter.AddAlertness(0.05m);
        counter.AddAlertness(0.10m);

        var world = CreateWorld();
        byte[] bytes = Store(receipt, world);
        Assert.NotEmpty(bytes);

        StageNoiseReceipt restored = StageNoiseSnapshot.Restore(world.Capture());
        Assert.Equal(12.5m, restored.Counter.Noise);
        Assert.Equal(0.15m, restored.Counter.Alertness);
        Assert.Equal(1, restored.Counter.CrossedThresholdCount);
        Assert.Equal(new[] { 10m, 20m, 30m }, restored.Counter.Thresholds);
        Assert.Equal(counter.StateHash(), restored.Counter.StateHash());
        Assert.Equal(receipt.Stimuli, restored.Stimuli);
        Assert.Equal(receipt.Diagnostics, restored.Diagnostics);
        Assert.Equal(bytes, StageNoiseSnapshot.Capture(restored).Bytes.ToArray());
    }

    [Fact]
    public void AfterRestore_RepeatAndPlaceMismatchAreHandledAsBeforeLoad()
    {
        var counter = new StageNoiseCounter(10m, 20m, 30m);
        var receipt = new StageNoiseReceipt(counter);
        receipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 12m);
        Assert.Equal(NoiseReceiptOutcome.PlaceMismatch, receipt.Confirm("a", new NoiseSourceCell(3, 4), 8, 12m));

        StageNoiseReceipt restored = RoundTrip(receipt);
        Assert.Single(restored.Diagnostics);
        ulong before = restored.Counter.StateHash();

        Assert.Equal(NoiseReceiptOutcome.Duplicate, restored.Confirm("a", new NoiseSourceCell(1, 2), 9, 12m));
        Assert.Equal(12m, restored.Counter.Noise);
        Assert.Equal(before, restored.Counter.StateHash());
        Assert.Single(restored.Stimuli);
        Assert.Single(restored.Diagnostics);

        Assert.Equal(NoiseReceiptOutcome.PlaceMismatch, restored.Confirm("a", new NoiseSourceCell(9, 9), 10, 12m));
        Assert.Equal(12m, restored.Counter.Noise);
        Assert.Equal(before, restored.Counter.StateHash());
        Assert.Single(restored.Stimuli);
        Assert.Equal(2, restored.Diagnostics.Count);
        Assert.Contains("place mismatch for 'a'", restored.Diagnostics[1]);
    }

    [Fact]
    public void AfterRestore_NextNewSoundCrossesEachRemainingThresholdExactlyOnce()
    {
        var counter = new StageNoiseCounter(10m, 20m, 30m);
        var receipt = new StageNoiseReceipt(counter);
        Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("pre", new NoiseSourceCell(1, 2), 5, 12m));

        StageNoiseReceipt restored = RoundTrip(receipt);
        var crossed = new List<decimal>();
        restored.Counter.NoiseThresholdCrossed += crossed.Add;

        Assert.Equal(12m, restored.Counter.Noise);
        Assert.Equal(1, restored.Counter.CrossedThresholdCount);
        Assert.Empty(crossed); // restore does not replay the threshold crossed before saving

        Assert.Equal(NoiseReceiptOutcome.Applied, restored.Confirm("next", new NoiseSourceCell(4, 5), 10, 8m));
        Assert.Equal(new[] { 20m }, crossed);
        Assert.Equal(20m, restored.Counter.Noise);

        Assert.Equal(NoiseReceiptOutcome.Duplicate, restored.Confirm("next", new NoiseSourceCell(4, 5), 11, 100m));
        Assert.Equal(new[] { 20m }, crossed);
        Assert.Equal(20m, restored.Counter.Noise);

        Assert.Equal(NoiseReceiptOutcome.Applied, restored.Confirm("final", new NoiseSourceCell(6, 7), 12, 15m));
        Assert.Equal(new[] { 20m, 30m }, crossed);
        Assert.Equal(35m, restored.Counter.Noise);
        Assert.Equal(3, restored.Counter.CrossedThresholdCount);
    }

    [Fact]
    public void RunSaveSnapshotPath_MatchesContinuousTwoPlayerRun_HashAndSignals()
    {
        var continuousCounter = new StageNoiseCounter(20m, 40m, 60m);
        var continuousReceipt = new StageNoiseReceipt(continuousCounter);
        var continuousSignals = new List<decimal>();
        continuousCounter.NoiseThresholdCrossed += continuousSignals.Add;

        // Two players before the night save: one acts with its trait multiplier, the other without.
        Assert.Equal(NoiseReceiptOutcome.Applied, continuousReceipt.Confirm("p1-1", new NoiseSourceCell(1, 2), 10, 20m, 1.25m));
        Assert.Equal(NoiseReceiptOutcome.Applied, continuousReceipt.Confirm("p2-1", new NoiseSourceCell(5, 6), 10, 10m));
        continuousCounter.AddAlertness(0.25m);
        Assert.Equal(new[] { 20m }, continuousSignals);
        Assert.Equal(35m, continuousCounter.Noise);

        var sourceWorld = CreateWorld(tick: 15);
        Store(continuousReceipt, sourceWorld);
        SimSnapshot sourceSnapshot = sourceWorld.Capture();

        SaveEnvelope envelope = RunSaveSnapshot.Create(sourceWorld, Layout, ContentVersion, GameVersion, CreatedUtc);
        SaveEnvelope saved = JsonSerializer.Deserialize<SaveEnvelope>(JsonSerializer.SerializeToUtf8Bytes(envelope))!;
        var restoredWorld = CreateWorld(tick: 0);
        SaveOperationResult<string> result = RunSaveSnapshot.Restore(saved, restoredWorld);
        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(sourceSnapshot.ComputeWorldHash(), restoredWorld.Capture().ComputeWorldHash());

        StageNoiseReceipt restoredReceipt = StageNoiseSnapshot.Restore(restoredWorld.Capture());
        var restoredSignals = new List<decimal>();
        restoredReceipt.Counter.NoiseThresholdCrossed += restoredSignals.Add;

        Assert.Empty(restoredSignals); // old crossing is not replayed on load
        Assert.Equal(continuousCounter.StateHash(), restoredReceipt.Counter.StateHash());
        Assert.Equal(continuousReceipt.Stimuli, restoredReceipt.Stimuli);
        Assert.Equal(continuousReceipt.Diagnostics, restoredReceipt.Diagnostics);

        static void Continue(StageNoiseReceipt receipt, SimWorldState world)
        {
            long tick = world.BeginTick();
            Assert.Equal(16L, tick);
            Assert.Equal(NoiseReceiptOutcome.Duplicate, receipt.Confirm("p1-1", new NoiseSourceCell(1, 2), 11, 20m, 1.25m));
            Assert.Equal(NoiseReceiptOutcome.PlaceMismatch, receipt.Confirm("p1-1", new NoiseSourceCell(9, 9), 11, 20m, 1.25m));
            Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("p2-2", new NoiseSourceCell(5, 6), 16, 10m));
            Assert.Equal(NoiseReceiptOutcome.Applied, receipt.Confirm("p1-2", new NoiseSourceCell(1, 2), 17, 15m, 1.25m));
            Assert.Equal(NoiseReceiptOutcome.Duplicate, receipt.Confirm("p2-2", new NoiseSourceCell(5, 6), 18, 10m));
            StageNoiseSnapshot.Capture(receipt).StoreIn(world);
        }

        Continue(continuousReceipt, sourceWorld);
        Continue(restoredReceipt, restoredWorld);

        Assert.Equal(new[] { 20m, 40m, 60m }, continuousSignals);
        Assert.Equal(new[] { 40m, 60m }, restoredSignals);
        Assert.Equal(continuousSignals.Skip(1), restoredSignals);
        Assert.Equal(continuousCounter.Noise, restoredReceipt.Counter.Noise);
        Assert.Equal(63.75m, restoredReceipt.Counter.Noise);
        Assert.Equal(3, restoredReceipt.Counter.CrossedThresholdCount);
        Assert.Equal(continuousCounter.StateHash(), restoredReceipt.Counter.StateHash());
        Assert.Equal(continuousReceipt.Stimuli, restoredReceipt.Stimuli);
        Assert.Equal(continuousReceipt.Diagnostics, restoredReceipt.Diagnostics);
        Assert.Equal(
            StageNoiseSnapshot.Capture(continuousReceipt).Bytes.ToArray(),
            StageNoiseSnapshot.Capture(restoredReceipt).Bytes.ToArray());
        Assert.Equal(
            sourceWorld.Capture().ComputeWorldHash(),
            restoredWorld.Capture().ComputeWorldHash());
    }

    [Fact]
    public void NightSaveRestoreKeepsNoiseWhileStageChangeResetsCounterAndReceipts()
    {
        var counter = new StageNoiseCounter(10m, 20m);
        var receipt = new StageNoiseReceipt(counter);
        receipt.Confirm("a", new NoiseSourceCell(2, 3), 1, 6m);
        receipt.Confirm("b", new NoiseSourceCell(4, 5), 2, 6m, 1.5m);
        counter.AddAlertness(0.4m);

        // Night save is a RunSave snapshot round trip: sleep must not reset noise or receipts.
        var source = CreateWorld(tick: 100);
        var target = CreateWorld(tick: 0);
        StageNoiseReceipt restored = RestoreThroughRunSave(receipt, source, target);
        Assert.Equal(15m, restored.Counter.Noise);
        Assert.Equal(0.4m, restored.Counter.Alertness);
        Assert.Equal(1, restored.Counter.CrossedThresholdCount);
        Assert.Equal(2, restored.Stimuli.Count);

        // A duplicate after load (including after a death/reselect step outside this component) keeps noise.
        Assert.Equal(NoiseReceiptOutcome.Duplicate, restored.Confirm("a", new NoiseSourceCell(2, 3), 3, 6m));
        Assert.Equal(15m, restored.Counter.Noise);
        Assert.Equal(0.4m, restored.Counter.Alertness);

        // Only a stage change resets the counter and receipts; alertness is kept by the existing rule.
        restored.OnStageChanged();
        Assert.Equal(0m, restored.Counter.Noise);
        Assert.Equal(0, restored.Counter.CrossedThresholdCount);
        Assert.Equal(0.4m, restored.Counter.Alertness);
        Assert.Empty(restored.Stimuli);
        Assert.Empty(restored.Diagnostics);

        Assert.Equal(NoiseReceiptOutcome.Applied, restored.Confirm("a", new NoiseSourceCell(9, 9), 4, 20m));
        Assert.Equal(20m, restored.Counter.Noise);
        Assert.Equal(2, restored.Counter.CrossedThresholdCount);
        StageNoiseReceipt afterStageChange = RoundTrip(restored);
        Assert.Equal(20m, afterStageChange.Counter.Noise);
        Assert.Equal(2, afterStageChange.Counter.CrossedThresholdCount);
        Assert.Single(afterStageChange.Stimuli);
    }

    [Fact]
    public void Restore_RejectsMissingTruncatedAndMalformedSections()
    {
        var counter = new StageNoiseCounter(10m, 20m);
        var receipt = new StageNoiseReceipt(counter);
        receipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 12m);
        var world = CreateWorld();
        byte[] valid = Store(receipt, world);

        Assert.Throws<FormatException>(() => StageNoiseSnapshot.Restore(CreateWorld().Capture()));

        void Reject(byte[] invalid)
        {
            var badWorld = CreateWorld();
            badWorld.SetPrivateState(StageNoiseSnapshot.SectionKey, invalid);
            Assert.Throws<FormatException>(() => StageNoiseSnapshot.Restore(badWorld.Capture()));
        }

        Reject(Array.Empty<byte>());
        Reject(valid[..^1]);
        Reject([.. valid, 0]);
        Reject([2, .. valid[1..]]); // unknown format version

        // Threshold crossed but noise is below the crossed threshold.
        var badCounter = new StageNoiseCounter(10m, 20m);
        badCounter.Adopt(new[] { 10m, 20m }, 5m, 0m, 1);
        var badReceipt = new StageNoiseReceipt(badCounter);
        var badWorld = CreateWorld();
        StageNoiseSnapshot.Capture(badReceipt).StoreIn(badWorld);
        Assert.Throws<FormatException>(() => StageNoiseSnapshot.Restore(badWorld.Capture()));

        // Uncrossed threshold is already reached by the saved noise.
        badCounter.Adopt(new[] { 10m, 20m }, 25m, 0m, 1);
        var badWorld2 = CreateWorld();
        StageNoiseSnapshot.Capture(badReceipt).StoreIn(badWorld2);
        Assert.Throws<FormatException>(() => StageNoiseSnapshot.Restore(badWorld2.Capture()));

        // Duplicate receipt event ID.
        var dupCounter = new StageNoiseCounter();
        var dupReceipt = new StageNoiseReceipt(dupCounter);
        dupReceipt.Adopt(new[]
        {
            new NoiseStimulus("dup", new NoiseSourceCell(0, 0), 1, 5m),
            new NoiseStimulus("dup", new NoiseSourceCell(1, 1), 2, 5m),
        }, Array.Empty<string>());
        var dupWorld = CreateWorld();
        StageNoiseSnapshot.Capture(dupReceipt).StoreIn(dupWorld);
        Assert.Throws<FormatException>(() => StageNoiseSnapshot.Restore(dupWorld.Capture()));

        // Negative applied noise.
        var negReceipt = new StageNoiseReceipt(new StageNoiseCounter());
        negReceipt.Adopt(new[] { new NoiseStimulus("neg", new NoiseSourceCell(0, 0), 1, -1m) }, Array.Empty<string>());
        var negWorld = CreateWorld();
        StageNoiseSnapshot.Capture(negReceipt).StoreIn(negWorld);
        Assert.Throws<FormatException>(() => StageNoiseSnapshot.Restore(negWorld.Capture()));

        // Thresholds not in ascending order.
        var badThresholdCounter = new StageNoiseCounter(1m);
        badThresholdCounter.Adopt(new[] { 20m, 10m }, 0m, 0m, 0);
        var badThresholdReceipt = new StageNoiseReceipt(badThresholdCounter);
        var badThresholdWorld = CreateWorld();
        StageNoiseSnapshot.Capture(badThresholdReceipt).StoreIn(badThresholdWorld);
        Assert.Throws<FormatException>(() => StageNoiseSnapshot.Restore(badThresholdWorld.Capture()));

        // Invalid UTF-8 in the single-letter event ID.
        byte[] invalidUtf8 = valid.ToArray();
        int idIndex = Array.IndexOf(invalidUtf8, (byte)'a');
        Assert.True(idIndex > 0);
        invalidUtf8[idIndex] = 0xFF;
        Reject(invalidUtf8);
    }

    [Fact]
    public void RestoreInto_DoesNotRaiseOldCrossings_AndCorruptedSectionLeavesLiveStateIntact()
    {
        var sourceCounter = new StageNoiseCounter(10m, 20m);
        var sourceReceipt = new StageNoiseReceipt(sourceCounter);
        sourceReceipt.Confirm("a", new NoiseSourceCell(1, 2), 7, 12m);
        var sourceWorld = CreateWorld();
        byte[] valid = Store(sourceReceipt, sourceWorld);

        var liveCounter = new StageNoiseCounter(5m);
        var liveReceipt = new StageNoiseReceipt(liveCounter);
        liveReceipt.Confirm("live", new NoiseSourceCell(8, 8), 1, 7m);
        var events = new List<decimal>();
        liveCounter.NoiseThresholdCrossed += events.Add;
        ulong liveHash = liveCounter.StateHash();

        // Truncated section: counter and stimulus fields decode before the failure, nothing is applied.
        var badWorld = CreateWorld();
        badWorld.SetPrivateState(StageNoiseSnapshot.SectionKey, valid[..^1]);
        Assert.Throws<FormatException>(() => StageNoiseSnapshot.RestoreInto(badWorld.Capture(), liveReceipt));

        Assert.Empty(events);
        Assert.Equal(7m, liveCounter.Noise);
        Assert.Equal(new[] { 5m }, liveCounter.Thresholds);
        Assert.Single(liveReceipt.Stimuli);
        Assert.Equal("live", liveReceipt.Stimuli[0].EventId);
        Assert.Equal(liveHash, liveCounter.StateHash());

        // Valid restore adopts thresholds and state in place without replaying old crossings.
        var world = CreateWorld();
        world.SetPrivateState(StageNoiseSnapshot.SectionKey, valid);
        StageNoiseSnapshot.RestoreInto(world.Capture(), liveReceipt);

        Assert.Empty(events);
        Assert.Same(liveCounter, liveReceipt.Counter);
        Assert.Equal(12m, liveCounter.Noise);
        Assert.Equal(1, liveCounter.CrossedThresholdCount);
        Assert.Equal(new[] { 10m, 20m }, liveCounter.Thresholds);
        Assert.Equal(sourceCounter.StateHash(), liveCounter.StateHash());
        Assert.Equal(sourceReceipt.Stimuli, liveReceipt.Stimuli);
        Assert.Equal(sourceReceipt.Diagnostics, liveReceipt.Diagnostics);
    }
}
