using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Text.Json;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public sealed class NightSaveStoreBridgeTests(ITestOutputHelper output)
{
    private const long SleepUnlockTick = 510L * SimTick.Hz;
    private const ulong Seed = 7919UL;
    private const string Layout = "{\"stage\":\"stage.barn\",\"slots\":[]}";
    private static readonly string ContentVersion = new('c', 64);
    private const string GameVersion = "0.3.0";
    private const string CreatedUtc = "2026-12-16T20:00:00Z";

    private static double ReadSleepRecoveryTunable()
    {
        string path = Path.Combine(RepoPaths.Content, "tunables", "day_cycle", "sleep_recovery.json");
        using var doc = JsonDocument.Parse(File.ReadAllText(path));
        return doc.RootElement.GetProperty("value").GetDouble();
    }

    private static RunSaveStoreContext CreateContext(string farmId = "farm-alpha", int runOrdinal = 1, bool isHost = true) =>
        new(farmId, runOrdinal, Layout, ContentVersion, GameVersion, CreatedUtc, isHost);

    private static SimWorldState CreateWorld(int pigCount = 1, ulong seed = Seed)
    {
        var world = new SimWorldState(tick: 15300, rng: new RngStreams(seed));
        for (int i = 1; i <= pigCount; i++)
        {
            world.AddPig(new PigSnapshot(i, new Vector3(i, 0, 0), Vector3.Zero, (ulong)i));
        }
        return world;
    }

    private static PigExertion CreatePig(double initialFatigue, long elapsedDayTicks = SleepUnlockTick)
    {
        var body = new BodyResources(initialWeightKg: 20.0, staminaRegenPerSecond: 10.0);

        return new PigExertion(
            body,
            referenceWeightKg: 20.0,
            initialSatiety: 60.0,
            initialFatigue: initialFatigue,
            elapsedDayTicks: elapsedDayTicks);
    }

    [Fact]
    public void SoloSleepRecoversFatigueAndWritesSingleRunSaveSlot()
    {
        double tunableRecovery = ReadSleepRecoveryTunable();
        Assert.Equal(PigFatigueModel.SleepRecovery, tunableRecovery);

        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var transition = new NightSaveTransition(day: 1, isCoop: false);
        var world = CreateWorld(pigCount: 3);
        ulong hashBefore = world.Capture().ComputeWorldHash();
        var bridge = new NightSaveStoreBridge(transition, slots, world);
        PigExertion[] pigs = [CreatePig(85.5), CreatePig(40.0), CreatePig(0.0)];

        NightSaveStoreResult tooEarly = bridge.TrySleepAndStore(SleepUnlockTick - 1, pigs, CreateContext());
        Assert.False(tooEarly.SleepAccepted);
        Assert.False(tooEarly.WriteSucceeded);
        Assert.False(tooEarly.NightConfirmed);
        Assert.False(tooEarly.FatigueRecovered);
        Assert.Empty(temp.Directory.GetFiles());
        Assert.Equal(hashBefore, world.Capture().ComputeWorldHash());
        Assert.Equal(85.5, pigs[0].Fatigue);

        NightSaveStoreResult saved = bridge.TrySleepAndStore(SleepUnlockTick, pigs, CreateContext());
        output.WriteLine($"Solo night saved: attempt={saved.Attempt} day={transition.Day} hash={saved.WorldHash:x16}");

        Assert.True(saved.SleepAccepted);
        Assert.Equal(1L, saved.Attempt);
        Assert.True(saved.WriteSucceeded);
        Assert.True(saved.NightConfirmed);
        Assert.True(saved.CompleteWriteAccepted);
        Assert.True(saved.FatigueRecovered);
        Assert.False(saved.DuplicateAttempt);
        Assert.NotNull(saved.SaveResult);
        Assert.True(saved.SaveResult!.IsSuccess, saved.SaveResult.ErrorMessage);
        Assert.Equal(2, transition.Day);
        Assert.Null(transition.Pending);
        Assert.NotNull(transition.Confirmed);

        Assert.Equal(25.5, pigs[0].Fatigue);
        Assert.Equal(0.0, pigs[1].Fatigue);
        Assert.Equal(0.0, pigs[2].Fatigue);
        Assert.All(pigs, pig => Assert.Equal(0L, pig.ElapsedDayTicks));

        FileInfo file = Assert.Single(temp.Directory.GetFiles());
        SaveOperationResult<SaveEnvelope> loaded = SaveFileStore.Read(file.FullName);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);

        var restoredWorld = new SimWorldState(rng: new RngStreams(Seed));
        SaveOperationResult<string> restored = RunSaveSnapshot.Restore(loaded.Value, restoredWorld);
        Assert.True(restored.IsSuccess, restored.ErrorMessage);
        Assert.Equal(Layout, restored.Value);
        Assert.Equal(world.Capture().ComputeWorldHash(), restoredWorld.Capture().ComputeWorldHash());

        NightSaveStateSnapshot nightState = NightSaveStateSnapshot.Restore(restoredWorld.Capture());
        Assert.Equal(2, nightState.Day);
        Assert.Equal(DayPhase.Feeding, nightState.Phase);
        Assert.Equal([25.5, 0.0, 0.0], nightState.Fatigue);
        Assert.Equal(transition.Confirmed!.ComputeHash(), nightState.ComputeHash());
    }

    [Fact]
    public void CoopPassedSleepVoteRecoversAllParticipantsIncludingAbstainersAndNpcs()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var transition = new NightSaveTransition(day: 1, isCoop: true);
        var world = CreateWorld(pigCount: 3);
        var bridge = new NightSaveStoreBridge(transition, slots, world);
        PigExertion[] pigs = [CreatePig(95.25), CreatePig(72.5), CreatePig(30.0)];

        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        vote.SetParticipant(2, isNpc: true);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, NightSaveTransition.SleepVoteTarget)));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));

        NightSaveStoreResult openVoteAttempt = bridge.TrySleepAndStore(SleepUnlockTick, pigs, CreateContext(), vote.GetSnapshot());
        Assert.False(openVoteAttempt.SleepAccepted);
        Assert.Empty(temp.Directory.GetFiles());
        Assert.Equal(72.5, pigs[1].Fatigue);

        VoteSnapshot passed = vote.Step(CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, passed.Status);
        Assert.Equal(1, passed.AbstainedCount);

        NightSaveStoreResult result = bridge.TrySleepAndStore(SleepUnlockTick, pigs, CreateContext(), passed);
        Assert.True(result.SleepAccepted);
        Assert.True(result.WriteSucceeded);
        Assert.True(result.NightConfirmed);
        Assert.True(result.FatigueRecovered);
        Assert.Equal(2, transition.Day);
        Assert.Equal(35.25, pigs[0].Fatigue);
        Assert.Equal(12.5, pigs[1].Fatigue); // abstainer recovered
        Assert.Equal(0.0, pigs[2].Fatigue);  // NPC clamped to >= 0

        SaveOperationResult<SaveEnvelope> slotRead = slots.Read("farm-alpha", 1);
        Assert.True(slotRead.IsSuccess, slotRead.ErrorMessage);
        var restoredWorld = new SimWorldState(rng: new RngStreams(Seed));
        Assert.True(RunSaveSnapshot.Restore(slotRead.Value, restoredWorld).IsSuccess);
        NightSaveStateSnapshot restoredNight = NightSaveStateSnapshot.Restore(restoredWorld.Capture());
        Assert.Equal([35.25, 12.5, 0.0], restoredNight.Fatigue);
    }

    [Fact]
    public void WriteFailureReportsFalseToCompleteWriteAndLeavesWorldFatigueAndSlotUnchanged()
    {
        using var temp = new TemporarySaveSlot();
        string missingDirectory = Path.Combine(temp.Directory.FullName, "missing-dir");
        var brokenSlots = new RunSaveFileSlots(missingDirectory);
        var transition = new NightSaveTransition(day: 1, isCoop: false);
        var world = CreateWorld(pigCount: 2);
        ulong hashBefore = world.Capture().ComputeWorldHash();
        var bridge = new NightSaveStoreBridge(transition, brokenSlots, world);
        PigExertion[] pigs = [CreatePig(80.0), CreatePig(50.0)];

        NightSaveStoreResult failed = bridge.TrySleepAndStore(SleepUnlockTick, pigs, CreateContext());
        output.WriteLine($"Missing dir failure: code={failed.SaveResult?.ErrorCode} msg={failed.SaveResult?.ErrorMessage}");

        Assert.True(failed.SleepAccepted);
        Assert.Equal(1L, failed.Attempt);
        Assert.False(failed.WriteSucceeded);
        Assert.False(failed.NightConfirmed);
        Assert.True(failed.CompleteWriteAccepted);
        Assert.False(failed.FatigueRecovered);
        Assert.NotNull(failed.SaveResult);
        Assert.False(failed.SaveResult!.IsSuccess);
        Assert.Equal(SaveErrorCode.FileError, failed.SaveResult.ErrorCode);

        Assert.Null(transition.Pending);
        Assert.Null(transition.Confirmed);
        Assert.Equal(1, transition.Day);
        Assert.Equal(hashBefore, world.Capture().ComputeWorldHash());
        Assert.Equal(80.0, pigs[0].Fatigue);
        Assert.Equal(50.0, pigs[1].Fatigue);
        Assert.Equal(SleepUnlockTick, pigs[0].ElapsedDayTicks);
        Assert.False(Directory.Exists(missingDirectory));

        // Guest write failure on valid directory also keeps everything unconfirmed.
        var validSlots = new RunSaveFileSlots(temp.Directory.FullName);
        var guestBridge = new NightSaveStoreBridge(transition, validSlots, world);
        NightSaveStoreResult guestFailed = guestBridge.TrySleepAndStore(
            SleepUnlockTick, pigs, CreateContext(isHost: false));

        Assert.True(guestFailed.SleepAccepted);
        Assert.Equal(2L, guestFailed.Attempt);
        Assert.False(guestFailed.WriteSucceeded);
        Assert.False(guestFailed.NightConfirmed);
        Assert.Equal(SaveErrorCode.InvariantViolation, guestFailed.SaveResult!.ErrorCode);
        Assert.Null(transition.Confirmed);
        Assert.Equal(1, transition.Day);
        Assert.Equal(80.0, pigs[0].Fatigue);
        Assert.Empty(temp.Directory.GetFiles());

        // Host retry succeeds and applies recovery exactly once.
        NightSaveStoreResult retrySucceeded = guestBridge.TrySleepAndStore(
            SleepUnlockTick, pigs, CreateContext(isHost: true));
        Assert.True(retrySucceeded.WriteSucceeded);
        Assert.True(retrySucceeded.NightConfirmed);
        Assert.Equal(3L, retrySucceeded.Attempt);
        Assert.Equal(2, transition.Day);
        Assert.Equal(20.0, pigs[0].Fatigue);
        Assert.Equal(0.0, pigs[1].Fatigue);
        Assert.Single(temp.Directory.GetFiles());
    }

    [Fact]
    public void SecondNightFailurePreservesConfirmedFirstNightAndExistingSlot()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var transition = new NightSaveTransition(day: 1, isCoop: false);
        var world = CreateWorld(pigCount: 1);
        var bridge = new NightSaveStoreBridge(transition, slots, world);
        double[] fatigue = [90.0];

        NightSaveStoreResult night1 = bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext());
        Assert.True(night1.NightConfirmed);
        Assert.Equal([30.0], fatigue);
        NightSave firstConfirmed = transition.Confirmed!;
        ulong hashAfterNight1 = world.Capture().ComputeWorldHash();
        string slotPath = Assert.Single(temp.Directory.GetFiles()).FullName;
        byte[] bytesAfterNight1 = File.ReadAllBytes(slotPath);

        fatigue[0] = 85.0;
        NightSaveStoreResult night2Failed = bridge.TrySleepAndStore(
            SleepUnlockTick, fatigue, CreateContext(isHost: false));
        Assert.True(night2Failed.SleepAccepted);
        Assert.False(night2Failed.WriteSucceeded);
        Assert.False(night2Failed.NightConfirmed);
        Assert.Same(firstConfirmed, transition.Confirmed);
        Assert.Equal(2, transition.Day);
        Assert.Equal([85.0], fatigue);
        Assert.Equal(hashAfterNight1, world.Capture().ComputeWorldHash());
        Assert.Equal(bytesAfterNight1, File.ReadAllBytes(slotPath));
    }

    [Fact]
    public void RepeatingSameAttemptDoesNotCreateSecondSlotOrDoubleRecoverFatigue()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var transition = new NightSaveTransition(day: 1, isCoop: false);
        var world = CreateWorld(pigCount: 2);
        var bridge = new NightSaveStoreBridge(transition, slots, world);
        double[] fatigue = [100.0, 65.0];

        Assert.True(transition.TrySleep(SleepUnlockTick, fatigue));
        long attempt = transition.Pending!.Attempt;

        NightSaveStoreResult first = bridge.CommitPendingWrite(attempt, fatigue, CreateContext());
        Assert.True(first.WriteSucceeded);
        Assert.True(first.NightConfirmed);
        Assert.True(first.CompleteWriteAccepted);
        Assert.True(first.FatigueRecovered);
        Assert.False(first.DuplicateAttempt);
        Assert.Equal([40.0, 5.0], fatigue);

        string slotPath = Assert.Single(temp.Directory.GetFiles()).FullName;
        byte[] slotBytes = File.ReadAllBytes(slotPath);
        ulong hashAfterFirst = world.Capture().ComputeWorldHash();

        NightSaveStoreResult repeat = bridge.CommitPendingWrite(attempt, fatigue, CreateContext());
        Assert.False(repeat.SleepAccepted);
        Assert.False(repeat.WriteSucceeded);
        Assert.False(repeat.NightConfirmed);
        Assert.False(repeat.CompleteWriteAccepted);
        Assert.False(repeat.FatigueRecovered);
        Assert.True(repeat.DuplicateAttempt);
        Assert.Null(repeat.SaveResult);

        Assert.Equal(slotPath, Assert.Single(temp.Directory.GetFiles()).FullName);
        Assert.Equal(slotBytes, File.ReadAllBytes(slotPath));
        Assert.Equal([40.0, 5.0], fatigue);
        Assert.Equal(hashAfterFirst, world.Capture().ComputeWorldHash());
        Assert.Equal(2, transition.Day);
    }

    [Fact]
    public void SecondNightOverwritesSameSlotAndProducesDeterministicStateAndHashAcrossRetries()
    {
        static (ulong WorldHash, ulong NightHash, string Checksum, ulong[] PigHashes) RunScenario(bool failFirstAttempt)
        {
            using var temp = new TemporarySaveSlot();
            var slots = new RunSaveFileSlots(temp.Directory.FullName);
            var transition = new NightSaveTransition(day: 1, isCoop: false);
            var world = CreateWorld(pigCount: 2);
            var bridge = new NightSaveStoreBridge(transition, slots, world);
            PigExertion[] pigs = [CreatePig(90.0), CreatePig(65.0)];

            if (failFirstAttempt)
            {
                NightSaveStoreResult fail = bridge.TrySleepAndStore(SleepUnlockTick, pigs, CreateContext(isHost: false));
                Assert.False(fail.NightConfirmed);
            }

            NightSaveStoreResult night1 = bridge.TrySleepAndStore(SleepUnlockTick, pigs, CreateContext());
            Assert.True(night1.NightConfirmed);
            string slotPath = Assert.Single(temp.Directory.GetFiles()).FullName;

            // Simulate next day exertion before Night 2.
            for (int i = 0; i < 600; i++)
            {
                pigs[0].Tick(isSprinting: true);
                pigs[1].Tick(isSprinting: false);
            }

            NightSaveStoreResult night2 = bridge.TrySleepAndStore(
                SleepUnlockTick, pigs, CreateContext().WithCreatedUtc("2026-12-17T20:00:00Z"));
            Assert.True(night2.NightConfirmed);
            Assert.Equal(3, transition.Day);
            Assert.Equal(slotPath, Assert.Single(temp.Directory.GetFiles()).FullName);

            SaveOperationResult<SaveEnvelope> read = slots.Read("farm-alpha", 1);
            Assert.True(read.IsSuccess, read.ErrorMessage);
            return (
                world.Capture().ComputeWorldHash(),
                transition.Confirmed!.ComputeHash(),
                read.Value.Checksum,
                [pigs[0].ComputeStateHash(), pigs[1].ComputeStateHash()]);
        }

        var clean = RunScenario(failFirstAttempt: false);
        var retried = RunScenario(failFirstAttempt: true);
        output.WriteLine($"Clean hash={clean.WorldHash:x16}, Retried hash={retried.WorldHash:x16}");

        Assert.Equal(clean.WorldHash, retried.WorldHash);
        Assert.Equal(clean.NightHash, retried.NightHash);
        Assert.Equal(clean.Checksum, retried.Checksum);
        Assert.Equal(clean.PigHashes, retried.PigHashes);
    }

    [Fact]
    public void RejectsMismatchedPendingAttemptAndInvalidCollectionsWithoutSideEffects()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var transition = new NightSaveTransition(day: 1, isCoop: false);
        var world = CreateWorld(pigCount: 1);
        var bridge = new NightSaveStoreBridge(transition, slots, world);
        double[] fatigue = [75.0];

        Assert.True(transition.TrySleep(SleepUnlockTick, fatigue));
        long actualAttempt = transition.Pending!.Attempt;

        NightSaveStoreResult wrongAttempt = bridge.CommitPendingWrite(actualAttempt + 1, fatigue, CreateContext());
        Assert.False(wrongAttempt.SleepAccepted);
        Assert.False(wrongAttempt.CompleteWriteAccepted);
        Assert.False(wrongAttempt.WriteSucceeded);
        Assert.NotNull(transition.Pending);
        Assert.Empty(temp.Directory.GetFiles());

        IList<double> readOnlyFatigue = Array.AsReadOnly(fatigue);
        Assert.Throws<ArgumentException>(() => bridge.CommitPendingWrite(actualAttempt, readOnlyFatigue, CreateContext()));
        Assert.NotNull(transition.Pending);
        Assert.Empty(temp.Directory.GetFiles());

        Assert.Throws<ArgumentException>(() => bridge.CommitPendingWrite(actualAttempt, [75.0, 10.0], CreateContext()));
        Assert.NotNull(transition.Pending);
        Assert.Empty(temp.Directory.GetFiles());

        NightSaveStoreResult valid = bridge.CommitPendingWrite(actualAttempt, fatigue, CreateContext());
        Assert.True(valid.NightConfirmed);
        Assert.Equal([15.0], fatigue);

        // Fresh bridge instance must also treat the already-confirmed attempt as duplicate.
        var freshBridge = new NightSaveStoreBridge(transition, slots, world);
        NightSaveStoreResult staleOnFreshBridge = freshBridge.CommitPendingWrite(actualAttempt, CreateContext());
        Assert.True(staleOnFreshBridge.DuplicateAttempt);
        Assert.False(staleOnFreshBridge.WriteSucceeded);
        Assert.False(staleOnFreshBridge.NightConfirmed);
    }

    [Fact]
    public void RepeatingFailedAttemptIsNoOpAndStageBoundarySlotIsOverwrittenInPlace()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = CreateWorld(pigCount: 1);
        SaveEnvelope stageSave = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        Assert.True(slots.Create("farm-alpha", 1, stageSave, isHost: true).IsSuccess);
        string slotPath = Assert.Single(temp.Directory.GetFiles()).FullName;

        var transition = new NightSaveTransition(day: 1, isCoop: false);
        var bridge = new NightSaveStoreBridge(transition, slots, world);
        double[] fatigue = [70.0];

        Assert.True(transition.TrySleep(SleepUnlockTick, fatigue));
        long failedAttempt = transition.Pending!.Attempt;
        NightSaveStoreResult failed = bridge.CommitPendingWrite(failedAttempt, fatigue, CreateContext(isHost: false));
        Assert.False(failed.WriteSucceeded);
        Assert.False(failed.NightConfirmed);
        Assert.Equal(stageSave.Checksum, slots.Read("farm-alpha", 1).Value.Checksum);

        // Repeating the failed attempt must not write or recover fatigue.
        NightSaveStoreResult repeatFailed = bridge.CommitPendingWrite(failedAttempt, fatigue, CreateContext(isHost: true));
        Assert.True(repeatFailed.DuplicateAttempt);
        Assert.False(repeatFailed.WriteSucceeded);
        Assert.Equal([70.0], fatigue);
        Assert.Equal(stageSave.Checksum, slots.Read("farm-alpha", 1).Value.Checksum);

        // A new attempt overwrites the existing stage-boundary slot in place.
        NightSaveStoreResult night = bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext(isHost: true));
        Assert.True(night.NightConfirmed);
        Assert.Equal([10.0], fatigue);
        Assert.Equal(slotPath, Assert.Single(temp.Directory.GetFiles()).FullName);
        Assert.NotEqual(stageSave.Checksum, slots.Read("farm-alpha", 1).Value.Checksum);
    }

    [Fact]
    public void NightSaveStateSnapshotRejectsMissingOrCorruptPrivateState()
    {
        var world = CreateWorld(pigCount: 1);
        Assert.False(NightSaveStateSnapshot.TryRestore(world.Capture(), out _));
        Assert.Throws<FormatException>(() => NightSaveStateSnapshot.Restore(world.Capture()));

        new NightSaveStateSnapshot(2, DayPhase.Feeding, [15.0]).StoreIn(world);
        byte[] valid = Array.Find(
            [.. world.Capture().PrivateState],
            s => s.Key == NightSaveStateSnapshot.SectionKey).Data.ToArray();

        foreach (byte[] bad in new[]
        {
            valid[..^1],
            [.. valid, 0],
            BitConverter.GetBytes(-1).Concat(valid[4..]).ToArray(),
        })
        {
            world.SetPrivateState(NightSaveStateSnapshot.SectionKey, bad);
            Assert.False(NightSaveStateSnapshot.TryRestore(world.Capture(), out _));
            Assert.Throws<FormatException>(() => NightSaveStateSnapshot.Restore(world.Capture()));
        }
    }

    [Fact]
    public void UnreadableExistingSlotIsPreservedByteForByteOnWriteAttempt()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = CreateWorld(pigCount: 1);
        SaveEnvelope seedSave = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        Assert.True(slots.Create("farm-alpha", 1, seedSave, isHost: true).IsSuccess);
        string slotPath = Assert.Single(temp.Directory.GetFiles()).FullName;

        byte[] corruptBytes = System.Text.Encoding.UTF8.GetBytes("{corrupt-json-do-not-overwrite");
        File.WriteAllBytes(slotPath, corruptBytes);

        var transition = new NightSaveTransition(day: 1, isCoop: false);
        var bridge = new NightSaveStoreBridge(transition, slots, world);
        PigExertion[] pigs = [CreatePig(80.0)];
        ulong hashBefore = world.Capture().ComputeWorldHash();

        NightSaveStoreResult result = bridge.TrySleepAndStore(SleepUnlockTick, pigs, CreateContext());

        Assert.True(result.SleepAccepted);
        Assert.False(result.WriteSucceeded);
        Assert.False(result.NightConfirmed);
        Assert.True(result.CompleteWriteAccepted);
        Assert.False(result.FatigueRecovered);
        Assert.NotNull(result.SaveResult);
        Assert.False(result.SaveResult!.IsSuccess);
        Assert.Equal(corruptBytes, File.ReadAllBytes(slotPath));
        Assert.Equal(1, transition.Day);
        Assert.Null(transition.Pending);
        Assert.Equal(80.0, pigs[0].Fatigue);
        Assert.Equal(hashBefore, world.Capture().ComputeWorldHash());
        Assert.Equal(hashBefore, result.WorldHash);
    }

    [Fact]
    public void IncompatibleExistingSaveSlotIsPreservedByteForByteOnWriteAttempt()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = CreateWorld(pigCount: 1);
        SaveEnvelope seedSave = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        Assert.True(slots.Create("farm-alpha", 1, seedSave, isHost: true).IsSuccess);
        string slotPath = Assert.Single(temp.Directory.GetFiles()).FullName;

        SaveEnvelope unsignedIncompatible = new(
            seedSave.Format,
            SaveKind.RunSave,
            RunSaveSnapshot.SchemaVersion + 1,
            seedSave.ContentVersion,
            seedSave.GameVersion,
            seedSave.CreatedUtc,
            seedSave.Payload);
        SaveEnvelope incompatible = new(
            unsignedIncompatible.Format,
            unsignedIncompatible.Kind,
            unsignedIncompatible.SchemaVersion,
            unsignedIncompatible.ContentVersion,
            unsignedIncompatible.GameVersion,
            unsignedIncompatible.CreatedUtc,
            unsignedIncompatible.Payload,
            unsignedIncompatible.ComputeChecksum());
        Assert.True(SaveFileStore.Write(slotPath, incompatible, (src, dst) => File.Replace(src, dst, null)).IsSuccess);
        byte[] originalBytes = File.ReadAllBytes(slotPath);

        var transition = new NightSaveTransition(day: 1, isCoop: false);
        var bridge = new NightSaveStoreBridge(transition, slots, world);
        PigExertion[] pigs = [CreatePig(75.0)];
        ulong hashBefore = world.Capture().ComputeWorldHash();

        NightSaveStoreResult result = bridge.TrySleepAndStore(SleepUnlockTick, pigs, CreateContext());

        Assert.True(result.SleepAccepted);
        Assert.False(result.WriteSucceeded);
        Assert.False(result.NightConfirmed);
        Assert.True(result.CompleteWriteAccepted);
        Assert.False(result.FatigueRecovered);
        Assert.NotNull(result.SaveResult);
        Assert.False(result.SaveResult!.IsSuccess);
        Assert.Equal(originalBytes, File.ReadAllBytes(slotPath));
        Assert.Equal(1, transition.Day);
        Assert.Null(transition.Pending);
        Assert.Equal(75.0, pigs[0].Fatigue);
        Assert.Equal(hashBefore, world.Capture().ComputeWorldHash());
    }

    [Fact]
    public void CommitPendingWriteRejectsParticipantBelowPendingTargetBeforeWriting()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var transition = new NightSaveTransition(day: 1, isCoop: false);
        var world = CreateWorld(pigCount: 1);
        var bridge = new NightSaveStoreBridge(transition, slots, world);
        ulong hashBefore = world.Capture().ComputeWorldHash();

        Assert.True(transition.TrySleep(SleepUnlockTick, [80.0]));
        long attempt = transition.Pending!.Attempt;
        PigExertion[] tooRested = [CreatePig(15.0)];

        Assert.Throws<ArgumentException>(() => bridge.CommitPendingWrite(attempt, tooRested, CreateContext()));
        Assert.NotNull(transition.Pending);
        Assert.Equal(1, transition.Day);
        Assert.Equal(15.0, tooRested[0].Fatigue);
        Assert.Equal(hashBefore, world.Capture().ComputeWorldHash());
        Assert.Empty(temp.Directory.GetFiles());
    }

    [Fact]
    public void PassedVoteCanRetryButCannotStartAnotherNightEvenWithANewBridge()
    {
        static VoteSnapshot Passed(long tick)
        {
            var session = new CoopVoteSession(tick);
            session.SetParticipant(0, false);
            Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, "sleep")));
            Assert.True(session.CastVote(0, VoteChoice.Yes));
            return session.Step(tick + CoopVoteSession.UnanimousCountdownTicks);
        }

        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = CreateWorld();
        var night = new NightSaveTransition(1, true);
        var bridge = new NightSaveStoreBridge(night, slots, world);
        double[] fatigue = [95];
        var first = Passed(SleepUnlockTick);
        Assert.False(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext(isHost: false), first).WriteSucceeded);
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext(), first).NightConfirmed);
        var path = Assert.Single(temp.Directory.GetFiles()).FullName;
        var bytes = File.ReadAllBytes(path);
        var confirmed = night.Confirmed;
        var hash = world.Capture().ComputeWorldHash();
        bridge = new NightSaveStoreBridge(night, slots, world);
        Assert.False(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext(), first).SleepAccepted);
        Assert.False(bridge.TrySleepAndStore(SleepUnlockTick + 1, new[] { CreatePig(35) }, CreateContext(), first).SleepAccepted);
        Assert.Null(night.Pending);
        Assert.Same(confirmed, night.Confirmed);
        Assert.Equal((2, 35d, hash), (night.Day, fatigue[0], world.Capture().ComputeWorldHash()));
        Assert.Equal(bytes, File.ReadAllBytes(path));

        var second = Passed(2 * SleepUnlockTick);
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext(), second).NightConfirmed);
        Assert.Equal(3, night.Day);
        Assert.False(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext(), first).SleepAccepted);
    }

    private static CoopVoteSession PassedSleepVote(long tick)
    {
        var vote = new CoopVoteSession(tick);
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, "sleep")));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        var result = vote.Step(tick + CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal((VoteStatus.Passed, 1), (result.Status, result.AbstainedCount));
        return vote;
    }

    [Theory]
    [InlineData("roster")]
    [InlineData("retry")]
    [InlineData("pending")]
    [InlineData("flow")]
    public void OneVoteCommitsOneMorningAcrossWritePaths(string path)
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = CreateWorld(2);
        var night = new NightSaveTransition(1, true);
        var bridge = new NightSaveStoreBridge(night, slots, world);
        double[] fatigue = [95, 82];
        var session = PassedSleepVote(SleepUnlockTick);
        var original = session.GetSnapshot();
        var context = CreateContext();
        if (path == "retry")
        {
            var missing = new RunSaveFileSlots(Path.Combine(temp.Directory.FullName, "missing"));
            var failed = new NightSaveStoreBridge(night, missing, world)
                .TrySleepAndStore(SleepUnlockTick, fatigue, context, original);
            Assert.Equal(SaveErrorCode.FileError, failed.SaveResult!.ErrorCode);
            Assert.Equal((1, 95d, 82d), (night.Day, fatigue[0], fatigue[1]));
            session.SetParticipant(1, isNpc: true);
        }

        NightSaveStoreResult saved;
        if (path is "pending" or "flow")
        {
            Assert.True(night.TrySleep(SleepUnlockTick, fatigue, original));
            long attempt = night.Pending!.Attempt;
            saved = path == "pending"
                ? bridge.CommitPendingWrite(attempt, fatigue, context)
                : bridge.CommitFlowWrite(attempt, fatigue, context,
                    RunFlow.Apply(FirstFreeTime(), RunFlowInput.SleepAccepted()).Snapshot,
                    (id, success) => Assert.True(night.CompleteWrite(id, success)));
        }
        else
        {
            saved = bridge.TrySleepAndStore(SleepUnlockTick, fatigue, context, session.GetSnapshot());
        }
        Assert.True(saved.NightConfirmed);
        var file = Assert.Single(temp.Directory.GetFiles()).FullName;
        var bytes = File.ReadAllBytes(file);
        if (path == "roster") session.SetParticipant(1, isNpc: true);
        var current = session.GetSnapshot();
        Assert.Equal(original.OpenedAtTick, current.OpenedAtTick);
        Assert.Equal(path is "retry" or "roster" ? 1 : 2, current.EligibleCount);

        bridge = new NightSaveStoreBridge(night, slots, world);
        var replay = path == "retry" ? original : current;
        Assert.False(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, context, replay).SleepAccepted);
        session.SetParticipant(2, isNpc: false);
        var joined = session.GetSnapshot();
        Assert.Equal(current.EligibleCount + 1, joined.EligibleCount);
        Assert.False(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, context, joined).SleepAccepted);
        Assert.False(night.TrySleep(SleepUnlockTick, fatigue, original));
        Assert.Null(night.Pending);
        Assert.Same(saved.ConfirmedSave, night.Confirmed);
        Assert.Equal((2, 35d, 22d), (night.Day, fatigue[0], fatigue[1]));
        Assert.Equal(saved.WorldHash, world.Capture().ComputeWorldHash());
        Assert.Equal(bytes, File.ReadAllBytes(file));
        var restored = CreateWorld(2);
        Assert.True(RunSaveSnapshot.Restore(slots.Read("farm-alpha", 1).Value, restored).IsSuccess);
        Assert.Equal(2, NightSaveStateSnapshot.Restore(restored.Capture()).Day);

        var next = PassedSleepVote(2 * SleepUnlockTick).GetSnapshot();
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, context, next).NightConfirmed);
        Assert.Equal(3, night.Day);
        Assert.False(night.TrySleep(SleepUnlockTick, fatigue, original));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void UnknownStagedNightVersionCannotCreateOrReplaceSlot(bool existing)
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = CreateWorld(2);
        var night = new NightSaveTransition(1, true);
        var bridge = new NightSaveStoreBridge(night, slots, world);
        double[] fatigue = [95, 82];
        var vote = PassedSleepVote(SleepUnlockTick).GetSnapshot();
        if (existing)
        {
            var initial = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
            Assert.True(slots.Create("farm-alpha", 1, initial, true).IsSuccess);
        }
        var file = temp.Directory.GetFiles().SingleOrDefault();
        var bytes = file == null ? null : File.ReadAllBytes(file.FullName);
        world.SetPrivateState("night.save.v2", [1]);
        var hash = world.Capture().ComputeWorldHash();
        var failed = bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext(), vote);
        Assert.Equal(SaveErrorCode.InvariantViolation, failed.SaveResult!.ErrorCode);
        Assert.False(failed.WriteSucceeded);
        Assert.Null(night.Pending);
        Assert.Null(night.Confirmed);
        Assert.Equal((1, 95d, 82d), (night.Day, fatigue[0], fatigue[1]));
        Assert.Equal(hash, world.Capture().ComputeWorldHash());
        if (file == null) Assert.Empty(temp.Directory.GetFiles());
        else Assert.Equal(bytes, File.ReadAllBytes(file.FullName));

        Assert.True(world.RemovePrivateState("night.save.v2"));
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext(), vote).NightConfirmed);
        var next = PassedSleepVote(2 * SleepUnlockTick).GetSnapshot();
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext(), next).NightConfirmed);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void LastMorningIsLegalButNoWriteCanCreateDay181(bool pending)
    {
        using var temp = new TemporarySaveSlot();
        var night = new NightSaveTransition(179, false);
        var world = CreateWorld();
        var bridge = new NightSaveStoreBridge(night, new RunSaveFileSlots(temp.Directory.FullName), world);
        double[] fatigue = [85];
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext()).NightConfirmed);
        var file = Assert.Single(temp.Directory.GetFiles()).FullName;
        var bytes = File.ReadAllBytes(file);
        var hash = world.Capture().ComputeWorldHash();
        var last = night.Confirmed;
        if (pending) Assert.True(night.TrySleep(SleepUnlockTick, fatigue));
        var result = pending
            ? bridge.CommitPendingWrite(night.Pending!.Attempt, fatigue, CreateContext())
            : bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext());
        Assert.False(result.WriteSucceeded);
        Assert.False(result.NightConfirmed);
        Assert.Equal(pending, result.CompleteWriteAccepted);
        Assert.Null(night.Pending);
        Assert.Same(last, night.Confirmed);
        Assert.Equal((180, 25d, hash), (night.Day, fatigue[0], world.Capture().ComputeWorldHash()));
        Assert.Equal(bytes, File.ReadAllBytes(file));
    }

    [Theory]
    [InlineData("payload", SaveErrorCode.InvalidFormat)]
    [InlineData("kind", SaveErrorCode.InvalidFormat)]
    [InlineData("content", SaveErrorCode.MissingContentCompatibility)]
    [InlineData("rng", SaveErrorCode.InvariantViolation)]
    [InlineData("night", SaveErrorCode.InvariantViolation)]
    [InlineData("night-version", SaveErrorCode.InvariantViolation)]
    [InlineData("escape", SaveErrorCode.InvariantViolation)]
    public void ChecksummedButIncompatibleSlotSurvives(string problem, SaveErrorCode error)
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var old = CreateWorld(seed: problem == "rng" ? Seed + 1 : Seed);
        if (problem == "night")
        {
            new NightSaveStateSnapshot(1, DayPhase.Feeding, [20]).StoreIn(old);
            byte[] data = old.Capture().PrivateState.Single(s => s.Key == NightSaveStateSnapshot.SectionKey).Data.ToArray();
            System.Buffers.Binary.BinaryPrimitives.WriteDoubleLittleEndian(data.AsSpan(data.Length - 8), double.NaN);
            old.SetPrivateState(NightSaveStateSnapshot.SectionKey, data);
        }
        if (problem == "night-version") old.SetPrivateState("night.save.v2", [1]);
        if (problem == "escape") old.SetPrivateState("escape.run.v1", [1]);
        var initial = RunSaveSnapshot.Create(old, Layout, ContentVersion, GameVersion, CreatedUtc);
        Assert.True(slots.Create("farm-alpha", 1, initial, true).IsSuccess);
        var file = Assert.Single(temp.Directory.GetFiles()).FullName;
        var bad = new SaveEnvelope(initial.Format, problem == "kind" ? SaveKind.GuestJournal : SaveKind.RunSave,
            initial.SchemaVersion, problem == "content" ? "other" : ContentVersion, GameVersion, CreatedUtc,
            problem == "payload" ? """{"layoutDescriptor":"{}","snapshot":"invalid-base64"}""" : initial.Payload)
            .WithComputedChecksum();
        Assert.True(SaveFileStore.Write(file, bad).IsSuccess);
        Assert.True(slots.Read("farm-alpha", 1).Value.Validate().IsSuccess);
        var before = File.ReadAllBytes(file);
        var world = CreateWorld();
        world.Rng!.Get("escape").NextUInt();
        var rng = world.Rng.ExportState();
        var hash = world.Capture().ComputeWorldHash();
        var night = new NightSaveTransition(1, false);
        double[] fatigue = [85];
        var result = new NightSaveStoreBridge(night, slots, world).TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext());
        Assert.Equal(error, result.SaveResult!.ErrorCode);
        Assert.True(result.CompleteWriteAccepted);
        Assert.Null(night.Pending);
        Assert.Null(night.Confirmed);
        Assert.Equal((1, 85d, hash), (night.Day, fatigue[0], world.Capture().ComputeWorldHash()));
        Assert.Equal(rng, world.Rng.ExportState());
        Assert.Equal(before, File.ReadAllBytes(file));
    }

    [Theory]
    [InlineData(1)]
    [InlineData(9)]
    public void OlderOrRepeatedMorningCannotReplaceDayTen(int staleDay)
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = CreateWorld();
        var current = new NightSaveTransition(9, false);
        var bridge = new NightSaveStoreBridge(current, slots, world);
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, new[] { 90d }, CreateContext()).NightConfirmed);
        var stale = new NightSaveTransition(staleDay, false);
        AssertRejectedMorning(temp, new NightSaveStoreBridge(stale, slots, CreateWorld()));

        var loaded = CreateWorld();
        Assert.True(RunSaveSnapshot.Restore(slots.Read("farm-alpha", 1).Value, loaded).IsSuccess);
        Assert.Equal(10, NightSaveStateSnapshot.Restore(loaded.Capture()).Day);
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, new[] { 95d }, CreateContext()).NightConfirmed);
        Assert.True(RunSaveSnapshot.Restore(slots.Read("farm-alpha", 1).Value, loaded).IsSuccess);
        Assert.Equal(11, NightSaveStateSnapshot.Restore(loaded.Capture()).Day);
    }

    private static void AssertRejectedMorning(TemporarySaveSlot temp, NightSaveStoreBridge bridge,
        RunFlowSnapshot? pendingFlow = null)
    {
        var file = temp.Directory.GetFiles().SingleOrDefault();
        var bytes = file == null ? null : File.ReadAllBytes(file.FullName);
        var night = bridge.Transition;
        var before = (night.Day, night.Confirmed, bridge.World.Capture().ComputeWorldHash());
        var rng = bridge.World.Rng?.ExportState();
        double[] fatigue = [95];
        NightSaveStoreResult result;
        if (pendingFlow == null)
            result = bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext());
        else
        {
            Assert.True(night.TrySleep(SleepUnlockTick, fatigue));
            result = bridge.CommitFlowWrite(night.Pending!.Attempt, fatigue, CreateContext(), pendingFlow,
                (id, success) => Assert.True(night.CompleteWrite(id, success)));
        }
        Assert.Equal(SaveErrorCode.InvariantViolation, result.SaveResult!.ErrorCode);
        Assert.True(result.CompleteWriteAccepted);
        Assert.False(result.NightConfirmed);
        Assert.False(result.WriteSucceeded);
        Assert.Null(night.Pending);
        Assert.Equal(95d, fatigue[0]);
        Assert.Equal(before, (night.Day, night.Confirmed, bridge.World.Capture().ComputeWorldHash()));
        Assert.Equal(rng, bridge.World.Rng?.ExportState());
        if (file == null) Assert.Empty(temp.Directory.GetFiles());
        else Assert.Equal(bytes, File.ReadAllBytes(Assert.Single(temp.Directory.GetFiles()).FullName));
    }

    private static RunFlowSnapshot MorningAfter(RunFlowSnapshot freeTime)
    {
        var writing = RunFlow.Apply(freeTime, RunFlowInput.SleepAccepted());
        Assert.True(writing.Accepted);
        var saved = RunFlow.Apply(writing.Snapshot, RunFlowInput.SaveWritten());
        Assert.True(saved.Accepted);
        return saved.Snapshot;
    }

    [Theory]
    [InlineData("truncated", false)]
    [InlineData("truncated", true)]
    [InlineData("no-validator", false)]
    [InlineData("no-validator", true)]
    [InlineData("permissive-validator", true)]
    [InlineData("old-day", false)]
    [InlineData("old-day", true)]
    [InlineData("wrong-day-only", true)]
    [InlineData("old-phase", true)]
    [InlineData("wrong-state", false)]
    [InlineData("wrong-flow", true)]
    [InlineData("unknown-version", true)]
    [InlineData("rng-behind", false)]
    [InlineData("rng-absent", false)]
    [InlineData("future-night", false)]
    public void InvalidMorningCannotCreateOrOverwriteEvenWithPermissiveOwner(string problem, bool existing)
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = problem == "rng-absent" ? new SimWorldState() : CreateWorld();
        if (existing)
            Assert.True(slots.Create("farm-alpha", 1,
                RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc), true).IsSuccess);
        var free = FirstFreeTime();
        var morning = MorningAfter(free);
        var flow = problem switch
        {
            "old-day" => free,
            "wrong-day-only" => MorningAfter(ToFreeTime(morning)),
            "old-phase" => RunFlow.Apply(morning, RunFlowInput.PhaseBoundary(DayPhase.Inspection)).Snapshot,
            "wrong-state" => RunFlow.Apply(morning, RunFlowInput.ForkZoneGathered()).Snapshot,
            "wrong-flow" => RunFlow.Apply(morning, RunFlowInput.StageTransition(true)).Snapshot,
            _ => morning
        };
        if (problem == "future-night")
            new NightSaveStateSnapshot(10, DayPhase.Feeding, [25]).StoreIn(world);
        else if (problem is "truncated" or "permissive-validator")
            world.SetPrivateState(EscapeRunSnapshot.SectionKey, [1]);
        else
            new EscapeRunSnapshot(flow, problem == "rng-behind" ? [101L] : null).StoreIn(world);
        if (problem == "unknown-version") world.SetPrivateState("escape.run.v2", [1]);
        var bridge = new NightSaveStoreBridge(new NightSaveTransition(1, false), slots, world,
            validateRunState: problem is "no-validator" or "truncated" ? null : _ => true);
        AssertRejectedMorning(temp, bridge, problem == "wrong-flow"
            ? RunFlow.Apply(free, RunFlowInput.SleepAccepted()).Snapshot : null);
    }

    [Theory]
    [InlineData("drop-section")]
    [InlineData("drop-attempt")]
    [InlineData("bad-rng")]
    [InlineData("corrupt")]
    [InlineData("later-day")]
    [InlineData("night-mismatch")]
    [InlineData("unknown-version")]
    [InlineData("earlier-stage")]
    [InlineData("other-generation")]
    [InlineData("no-validator")]
    public void ExistingEscapeProgressCannotBeDiscardedOrBypassed(string problem)
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var old = CreateWorld();
        var free = FirstFreeTime();
        var morning = MorningAfter(free);
        if (problem == "earlier-stage") free = RunFlow.Apply(free, RunFlowInput.StageTransition(true)).Snapshot;
        if (problem == "other-generation") morning = MorningAfter(FirstFreeTime(2));
        if (problem != "bad-rng") old.Rng!.Get("escape").NextUInt();
        new EscapeRunSnapshot(problem == "later-day" ? morning : free, [101]).StoreIn(old);
        if (problem == "corrupt") old.SetPrivateState(EscapeRunSnapshot.SectionKey, [1]);
        if (problem == "unknown-version") old.SetPrivateState("escape.run.v2", [1]);
        if (problem == "night-mismatch") new NightSaveStateSnapshot(1, DayPhase.Feeding, [10]).StoreIn(old);
        Assert.True(slots.Create("farm-alpha", 1,
            RunSaveSnapshot.Create(old, Layout, ContentVersion, GameVersion, CreatedUtc), true).IsSuccess);
        var world = CreateWorld();
        world.Rng!.Get("escape").NextUInt();
        if (problem != "drop-section")
            new EscapeRunSnapshot(morning, problem == "drop-attempt" ? [102L] : [101L]).StoreIn(world);
        AssertRejectedMorning(temp, new NightSaveStoreBridge(new NightSaveTransition(1, false), slots, world,
            validateRunState: problem == "no-validator" ? null : _ => true));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void ProjectedMorningRestoresRealEscapeHistoryAndRng(bool stageBoundary)
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = CreateWorld(seed: 4);
        var commit = new EscapeAttemptCommit(world.Rng!);
        var returned = commit.Commit(FirstFreeTime(), 101);
        Assert.Equal(EscapeAttemptOutcome.Returned, returned.Attempt?.Outcome);
        var free = returned.Snapshot;
        if (stageBoundary)
        {
            free = RunFlow.Apply(free, RunFlowInput.StageTransition(true)).Snapshot;
            new EscapeRunSnapshot(free, commit.CommittedAttemptIds).StoreIn(world);
            Assert.True(slots.Create("farm-alpha", 1,
                RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc), true).IsSuccess);
        }
        var night = new NightSaveTransition(1, false);
        var bridge = new NightSaveStoreBridge(night, slots, world,
            validateRunState: s => EscapeRunSnapshot.Restore(s).CommittedAttemptIds.Contains(101));
        new EscapeRunSnapshot(free, commit.CommittedAttemptIds).StoreIn(world);
        AssertRejectedMorning(temp, bridge);
        new EscapeRunSnapshot(MorningAfter(free), commit.CommittedAttemptIds).StoreIn(world);
        var rng = world.Rng!.ExportState();
        double[] fatigue = [95];
        Assert.True(night.TrySleep(SleepUnlockTick, fatigue));
        var writing = RunFlow.Apply(free, RunFlowInput.SleepAccepted()).Snapshot;
        var saved = bridge.CommitFlowWrite(night.Pending!.Attempt, fatigue, CreateContext(), writing,
            (id, success) => Assert.True(night.CompleteWrite(id, success)));
        Assert.True(saved.NightConfirmed);
        Assert.Equal((2, 35d), (night.Day, fatigue[0]));
        var restored = CreateWorld(seed: 4);
        var loaded = EscapeRunSnapshot.RestoreRunSave(slots.Read("farm-alpha", 1).Value, restored);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        var flow = loaded.Value.Run.Flow;
        Assert.Equal((RunFlowState.StageDay, 2, DayPhase.Feeding, free.Stage, 1),
            (flow.State, flow.Day, flow.Phase, flow.Stage, flow.Wariness));
        Assert.Equal(2, NightSaveStateSnapshot.Restore(restored.Capture()).Day);
        Assert.True(EscapeAttemptCommit.Restore(restored, loaded.Value.Run).Commit(flow, 101).IsDuplicate);
        Assert.Equal(rng, restored.Rng!.ExportState());
        Assert.Equal(rng, world.Rng.ExportState());

        // The first projected save itself must remain writable after a reload.
        new EscapeRunSnapshot(MorningAfter(ToFreeTime(flow)), loaded.Value.Run.CommittedAttemptIds).StoreIn(restored);
        var resumed = new NightSaveStoreBridge(new NightSaveTransition(2, false), slots, restored,
            validateRunState: s => EscapeRunSnapshot.Restore(s).CommittedAttemptIds.Contains(101));
        Assert.True(resumed.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext()).NightConfirmed);
        var again = EscapeRunSnapshot.RestoreRunSave(slots.Read("farm-alpha", 1).Value, CreateWorld(seed: 4));
        Assert.True(again.IsSuccess);
        Assert.Equal(3, again.Value.Run.Flow.Day);
        Assert.Equal([101L], again.Value.Run.CommittedAttemptIds);
    }

    [Fact]
    public void LegacyWorldWithoutEscapeOrRngStillSupportsConsecutiveNights()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var bridge = new NightSaveStoreBridge(new NightSaveTransition(1, false), slots, new SimWorldState());
        double[] fatigue = [95];
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext()).NightConfirmed);
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext()).NightConfirmed);
        var restored = new SimWorldState();
        Assert.True(RunSaveSnapshot.Restore(slots.Read("farm-alpha", 1).Value, restored).IsSuccess);
        Assert.Equal(3, NightSaveStateSnapshot.Restore(restored.Capture()).Day);
    }

    private static RunFlowSnapshot FirstFreeTime(int generation = 1)
    {
        var flow = RunFlow.Apply(RunFlow.Start(generation), RunFlowInput.LayoutAccepted()).Snapshot;
        return ToFreeTime(RunFlow.Apply(flow, RunFlowInput.PrologueCompleted()).Snapshot);
    }

    private static RunFlowSnapshot ToFreeTime(RunFlowSnapshot flow)
    {
        for (var phase = DayPhase.Inspection; phase <= DayPhase.FreeTime; phase++)
            flow = RunFlow.Apply(flow, RunFlowInput.PhaseBoundary(phase)).Snapshot;
        return flow;
    }

    [Fact]
    public void FlowOwnerAloneCompletesFailedWriteAndRetry()
    {
        using var temp = new TemporarySaveSlot();
        var night = new NightSaveTransition(1, false);
        var bridge = new NightSaveStoreBridge(night, new RunSaveFileSlots(temp.Directory.FullName), CreateWorld());
        var flow = FirstFreeTime();
        double[] fatigue = [85];
        var calls = new List<(long, bool)>();
        void Complete(long attempt, bool success)
        {
            calls.Add((attempt, success));
            Assert.True(night.CompleteWrite(attempt, success));
            var step = RunFlow.Apply(flow, success ? RunFlowInput.SaveWritten() : RunFlowInput.SaveFailed());
            Assert.True(step.Accepted);
            flow = step.Snapshot;
        }

        Assert.True(night.TrySleep(SleepUnlockTick, fatigue));
        Assert.Throws<ArgumentException>(() => bridge.CommitFlowWrite(1, fatigue, CreateContext(), flow, Complete));
        Assert.Empty(temp.Directory.GetFiles());
        flow = RunFlow.Apply(flow, RunFlowInput.SleepAccepted()).Snapshot;
        var failed = bridge.CommitFlowWrite(1, fatigue, CreateContext(isHost: false), flow, Complete);
        Assert.False(failed.WriteSucceeded);
        Assert.Equal((RunFlowState.StageDay, 1, 85d), (flow.State, flow.Day, fatigue[0]));
        Assert.True(night.TrySleep(SleepUnlockTick, fatigue));
        flow = RunFlow.Apply(flow, RunFlowInput.SleepAccepted()).Snapshot;
        Assert.False(bridge.CommitFlowWrite(1, fatigue, CreateContext(), flow, Complete).CompleteWriteAccepted);
        var saved = bridge.CommitFlowWrite(2, fatigue, CreateContext(), flow, Complete);
        Assert.True(saved.NightConfirmed);
        Assert.Equal((RunFlowState.StageDay, 2, DayPhase.Feeding, 25d), (flow.State, flow.Day, flow.Phase, fatigue[0]));
        Assert.True(bridge.CommitFlowWrite(2, fatigue, CreateContext(), flow, Complete).DuplicateAttempt);
        Assert.Equal([(1L, false), (2L, true)], calls);
    }

    [Fact]
    public void RunOwnerChecksBothSnapshotsBeforeReplacementAndCanRetry()
    {
        using var temp = new TemporarySaveSlot();
        var slots = new RunSaveFileSlots(temp.Directory.FullName);
        var world = CreateWorld();
        var night = new NightSaveTransition(1, false);
        double[] fatigue = [85];
        var original = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        Assert.True(slots.Create("farm-alpha", 1, original, true).IsSuccess);
        var checks = new List<int>();
        bool Validate(SimSnapshot snapshot)
        {
            int day = NightSaveStateSnapshot.TryRestore(snapshot, out var state) ? state!.Day : 0;
            checks.Add(day);
            if (checks.Count == 1) throw new FormatException();
            return day == 0 || checks.Count > 3;
        }

        var bridge = new NightSaveStoreBridge(night, slots, world, validateRunState: Validate);
        for (int i = 0; i < 2; i++)
        {
            var failed = bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext());
            Assert.Equal(SaveErrorCode.InvariantViolation, failed.SaveResult!.ErrorCode);
            Assert.Equal(original.Checksum, slots.Read("farm-alpha", 1).Value.Checksum);
            Assert.False(NightSaveStateSnapshot.TryRestore(world.Capture(), out _));
            Assert.Null(night.Pending);
            Assert.Equal((1, 85d), (night.Day, fatigue[0]));
        }
        Assert.True(bridge.TrySleepAndStore(SleepUnlockTick, fatigue, CreateContext()).NightConfirmed);
        Assert.Equal([0, 0, 2, 0, 2], checks);
        Assert.Equal((2, 25d), (night.Day, fatigue[0]));
    }
}
