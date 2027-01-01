using System;
using System.Buffers.Binary;
using System.Linq;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public sealed class EscapeRunSnapshotTests
{
    // Stage 1 seed 4: wariness 0 returns, wariness 1 escapes (same seed as EscapeAttemptCommitTests).
    private const ulong Seed = 4;
    private const string Layout = "{\"version\":1,\"modules\":[]}";
    private static readonly string ContentVersion = new('d', 64);
    private const string GameVersion = "0.3.0";
    private const string CreatedUtc = "2026-12-16T00:00:00Z";

    private readonly RunScoringCalculator _scoring = new RunScoringCalculator();

    [Theory]
    [InlineData(4UL, 0, EscapeAttemptOutcome.Returned)]
    [InlineData(4UL, 1, EscapeAttemptOutcome.Returned)]
    [InlineData(2UL, 0, EscapeAttemptOutcome.Escaped)]
    [InlineData(1UL, 0, EscapeAttemptOutcome.Died)]
    [InlineData(3UL, 1, EscapeAttemptOutcome.Died)]
    public void RejectsTooFewEscapeDrawsBeforeApplyingSave(ulong seed, int draws, EscapeAttemptOutcome outcome)
    {
        var source = NewWorld(seed);
        var commit = new EscapeAttemptCommit(source.Rng!, _scoring);
        var first = commit.Commit(StartDay(), attemptId: 101);
        Assert.Equal(outcome, first.Attempt?.Outcome);
        Assert.Equal(outcome == EscapeAttemptOutcome.Returned ? 1 : 0, first.Snapshot.Wariness);

        var mismatched = NewWorld(seed);
        for (int i = 0; i < draws; i++)
            mismatched.Rng!.Get(RunScoringCalculator.DefaultEscapeStreamName).NextFloat01();
        new EscapeRunSnapshot(first.Snapshot, commit.CommittedAttemptIds).StoreIn(mismatched);
        var live = NewWorld(seed);
        live.Rng!.Get("herd").NextUInt();
        AssertRejectedWithoutMutation(mismatched, live);
    }

    [Fact]
    public void TwoDrawDeathRejectsOneDrawRollbackAndRestoresExactNextAttempt()
    {
        const ulong seed = 3;
        var world = NewWorld(seed);
        var commit = new EscapeAttemptCommit(world.Rng!, _scoring);
        var first = commit.Commit(StartDay(), 101);
        Assert.Equal(EscapeAttemptOutcome.Died, first.Attempt?.Outcome);
        Assert.NotNull(first.Attempt?.FailRoll);
        Assert.Equal(0, first.Snapshot.Wariness);

        var probe = new RngStreams(seed);
        var escape = probe.Get(RunScoringCalculator.DefaultEscapeStreamName);
        escape.NextFloat01();
        byte[] afterOneDraw = probe.ExportState();
        escape.NextFloat01();
        Assert.Equal(probe.ExportState(), world.Rng!.ExportState());

        new EscapeRunSnapshot(first.Snapshot, commit.CommittedAttemptIds).StoreIn(world);
        var valid = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        var live = NewWorld(seed);
        var loaded = EscapeRunSnapshot.RestoreRunSave(valid, live);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        Assert.Equal(world.Capture().ComputeWorldHash(), live.Capture().ComputeWorldHash());
        Assert.Equal(first.Snapshot.Serialize(), loaded.Value.Run.Flow.Serialize());

        var rolledBack = NewWorld(seed);
        rolledBack.Apply(world.Capture());
        rolledBack.Rng!.RestoreState(afterOneDraw);
        AssertRejectedWithoutMutation(rolledBack, NewWorld(seed));
        Assert.Equal(EscapeAttemptOutcome.Escaped,
            _scoring.ResolveEscapeAttempt(1, 0, rolledBack.Rng).Outcome);

        var restored = EscapeAttemptCommit.Restore(live, loaded.Value.Run, _scoring);
        var next = commit.Commit(Apply(first.Snapshot, RunFlowInput.DeathResolved()), 102);
        var resumed = restored.Commit(Apply(loaded.Value.Run.Flow, RunFlowInput.DeathResolved()), 102);
        Assert.Equal(EscapeAttemptOutcome.Died, next.Attempt?.Outcome);
        Assert.Equal(next.Attempt, resumed.Attempt);
        Assert.Equal(next.Snapshot.Serialize(), resumed.Snapshot.Serialize());
        Assert.Equal(world.Rng.ExportState(), live.Rng!.ExportState());
    }

    [Fact]
    public void RollbackBeforeStoreCannotRewriteTheCommittedPosition()
    {
        var world = NewWorld(seed: 3);
        var escape = world.Rng!.Get(RunScoringCalculator.DefaultEscapeStreamName);
        escape.NextUInt();
        escape.NextUInt();
        var commit = new EscapeAttemptCommit(world.Rng);
        var first = commit.Commit(StartDay(), 101);
        Assert.Equal(EscapeAttemptOutcome.Died, first.Attempt?.Outcome);
        Assert.NotNull(first.Attempt?.FailRoll);

        var earlier = new RngStreams(3);
        for (int i = 0; i < 3; i++)
            earlier.Get(RunScoringCalculator.DefaultEscapeStreamName).NextUInt();
        world.Rng.RestoreState(earlier.ExportState());
        new EscapeRunSnapshot(first.Snapshot, commit.CommittedAttemptIds).StoreIn(world);
        AssertRejectedWithoutMutation(world, NewWorld(seed: 3));
        var raw = EscapeRunSnapshot.Restore(world.Capture());
        Assert.Throws<ArgumentException>(() => EscapeAttemptCommit.Restore(world, raw));
    }

    [Fact]
    public void RollbackBetweenAttemptsCannotOverwriteTheCommittedPosition()
    {
        var world = NewWorld(seed: 4);
        var commit = new EscapeAttemptCommit(world.Rng!);
        byte[] initial = world.Rng!.ExportState();
        var first = commit.Commit(StartDay(), 101);
        Assert.Equal(EscapeAttemptOutcome.Returned, first.Attempt?.Outcome);
        byte[] afterFirst = world.Rng.ExportState();

        world.Rng.RestoreState(initial);
        Assert.Throws<InvalidOperationException>(() => commit.Commit(first.Snapshot, 102));
        Assert.Equal(initial, world.Rng.ExportState());
        Assert.Equal(101L, Assert.Single(commit.CommittedAttemptIds));
        new EscapeRunSnapshot(first.Snapshot, commit.CommittedAttemptIds).StoreIn(world);
        AssertRejectedWithoutMutation(world, NewWorld());

        world.Rng.RestoreState(afterFirst);
        Assert.Equal(EscapeAttemptOutcome.Escaped, commit.Commit(first.Snapshot, 102).Attempt?.Outcome);
    }

    [Fact]
    public void CopiedIdsFailBeforeStoreChangesTheWorld()
    {
        var world = NewWorld();
        var commit = new EscapeAttemptCommit(world.Rng!);
        var first = commit.Commit(StartDay(), 101);
        new EscapeRunSnapshot(first.Snapshot, commit.CommittedAttemptIds).StoreIn(world);
        var copied = new EscapeRunSnapshot(first.Snapshot, commit.CommittedAttemptIds.ToArray());
        ulong before = world.Capture().ComputeWorldHash();
        var error = Assert.Throws<InvalidOperationException>(() => copied.StoreIn(world));
        Assert.Contains("CommittedAttemptIds", error.Message);
        Assert.Equal(before, world.Capture().ComputeWorldHash());
    }

    [Fact]
    public void EmptyHistoryRequiresTheExactSavedPosition()
    {
        var world = NewWorld();
        var stream = world.Rng!.Get(RunScoringCalculator.DefaultEscapeStreamName);
        stream.NextUInt();
        new EscapeRunSnapshot(StartDay()).StoreIn(world);
        stream.NextUInt();
        AssertRejectedWithoutMutation(world, NewWorld());
        Assert.True(world.RemovePrivateState("escape.rng.v1"));
        Assert.Throws<FormatException>(() => EscapeRunSnapshot.Restore(world.Capture()));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void ResolvedDeathCannotLoseItsIdEvenIfPositionIsDeleted(bool removePosition)
    {
        var world = NewWorld(seed: 3);
        var commit = new EscapeAttemptCommit(world.Rng!);
        var first = commit.Commit(StartDay(), 101);
        var day = Apply(first.Snapshot, RunFlowInput.DeathResolved());
        Assert.Equal(0, day.Wariness);
        new EscapeRunSnapshot(day, commit.CommittedAttemptIds).StoreIn(world);
        var section = world.Capture().PrivateState.Single(s => s.Key == EscapeRunSnapshot.SectionKey).Data.ToArray();
        int countOffset = section.Length - sizeof(long) - sizeof(int);
        BinaryPrimitives.WriteInt32LittleEndian(section.AsSpan(countOffset), 0);
        world.SetPrivateState(EscapeRunSnapshot.SectionKey, section.AsSpan(0, countOffset + sizeof(int)));
        if (removePosition) Assert.True(world.RemovePrivateState("escape.rng.v1"));
        AssertRejectedWithoutMutation(world, NewWorld(seed: 3));
    }

    [Fact]
    public void LegacyDeathFixtureMigratesToAnAnchoredHistoryWithoutRerolling()
    {
        // PKER v1, DeathTag, generation/stage/day 1, Feeding, wariness 0, attempt 101.
        byte[] legacy = Convert.FromHexString(
            "504B455201" + "080000000100000001000000010000000000000000000000FFFFFFFF000001" +
            "010000006500000000000000");
        var source = NewWorld(seed: 3);
        source.SetPrivateState("escape.run.v1", legacy);
        var stream = source.Rng!.Get(RunScoringCalculator.DefaultEscapeStreamName);
        stream.NextUInt();
        AssertRejectedWithoutMutation(source, NewWorld(seed: 3));
        stream.NextUInt();
        var envelope = RunSaveSnapshot.Create(source, Layout, ContentVersion, GameVersion, CreatedUtc);
        var live = NewWorld(seed: 3);
        var loaded = EscapeRunSnapshot.RestoreRunSave(envelope, live);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        Assert.Equal(RunFlowState.DeathTag, loaded.Value.Run.Flow.State);
        Assert.Equal(101L, Assert.Single(loaded.Value.Run.CommittedAttemptIds));
        Assert.Equal(source.Rng.ExportState(), live.Rng!.ExportState());
        Assert.DoesNotContain(live.Capture().PrivateState, s => s.Key == "escape.run.v1");
        Assert.Contains(live.Capture().PrivateState, s => s.Key == "escape.run.v2");

        var migrated = RunSaveSnapshot.Create(live, Layout, ContentVersion, GameVersion, CreatedUtc);
        var again = NewWorld(seed: 3);
        Assert.True(EscapeRunSnapshot.RestoreRunSave(migrated, again).IsSuccess);
        Assert.Equal(live.Capture().ComputeWorldHash(), again.Capture().ComputeWorldHash());
        var commit = EscapeAttemptCommit.Restore(live, loaded.Value.Run);
        var day = Apply(loaded.Value.Run.Flow, RunFlowInput.DeathResolved());
        Assert.True(commit.Commit(day, 101).IsDuplicate);
        new EscapeRunSnapshot(loaded.Value.Run.Flow, commit.CommittedAttemptIds).StoreIn(live);
        Assert.Equal(again.Capture().ComputeWorldHash(), live.Capture().ComputeWorldHash());
        Assert.Equal(EscapeAttemptOutcome.Died, commit.Commit(day, 102).Attempt?.Outcome);
    }

    [Fact]
    public void MissingOrTruncatedPositionCannotBypassValidation()
    {
        var world = NewWorld();
        var commit = new EscapeAttemptCommit(world.Rng!);
        var first = commit.Commit(StartDay(), 101);
        new EscapeRunSnapshot(first.Snapshot, commit.CommittedAttemptIds).StoreIn(world);
        Assert.True(world.RemovePrivateState("escape.rng.v1"));
        AssertRejectedWithoutMutation(world, NewWorld());
        world.SetPrivateState("escape.rng.v1", new byte[7]);
        AssertRejectedWithoutMutation(world, NewWorld());
    }

    [Fact]
    public void GuaranteedDeathUsesOneDrawAndRestoresWithTheRunsScoringConfig()
    {
        var config = new ScoringConfig(failDeathProbs: new[] { 1.0, 1.0, 1.0, 1.0 });
        var world = NewWorld(seed: 3);
        var commit = new EscapeAttemptCommit(world.Rng!, new RunScoringCalculator(config));
        var first = commit.Commit(StartDay(), 101);
        Assert.Equal(EscapeAttemptOutcome.Died, first.Attempt?.Outcome);
        Assert.Null(first.Attempt?.FailRoll);
        new EscapeRunSnapshot(first.Snapshot, commit.CommittedAttemptIds).StoreIn(world);

        var valid = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        var live = NewWorld(seed: 3);
        var loaded = EscapeRunSnapshot.RestoreRunSave(valid, live, config);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        Assert.Equal(world.Capture().ComputeWorldHash(), live.Capture().ComputeWorldHash());
    }

    [Fact]
    public void EscapePositionIncludesDrawsBeforeTheFirstAttempt()
    {
        var world = NewWorld();
        var stream = world.Rng!.Get(RunScoringCalculator.DefaultEscapeStreamName);
        for (int i = 0; i < 3; i++) stream.NextUInt();
        byte[] beforeAttempt = world.Rng.ExportState();
        var commit = new EscapeAttemptCommit(world.Rng);
        var first = commit.Commit(StartDay(), 101);
        new EscapeRunSnapshot(first.Snapshot, commit.CommittedAttemptIds).StoreIn(world);

        // Even three draws are above the minimum for one attempt.
        world.Rng.RestoreState(beforeAttempt);
        AssertRejectedWithoutMutation(world, NewWorld());
    }

    [Fact]
    public void EarlierStreamCannotCoverTwoReturnsAcrossStageTransition()
    {
        var world = NewWorld(seed: 329);
        var commit = new EscapeAttemptCommit(world.Rng!);
        var first = commit.Commit(StartDay(), 93);
        Assert.Equal(EscapeAttemptOutcome.Returned, first.Attempt?.Outcome);
        byte[] earlier = world.Rng!.ExportState();

        var second = commit.Commit(first.Snapshot, -7);
        Assert.Equal(EscapeAttemptOutcome.Returned, second.Attempt?.Outcome);
        var boundary = Apply(second.Snapshot, RunFlowInput.StageTransition(true));
        Assert.Equal((2, 2), (boundary.Stage, boundary.Wariness));
        new EscapeRunSnapshot(boundary, commit.CommittedAttemptIds).StoreIn(world);

        var live = NewWorld(seed: 329);
        var valid = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        var loaded = EscapeRunSnapshot.RestoreRunSave(valid, live);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        Assert.Equal(new long[] { -7, 93 }, loaded.Value.Run.CommittedAttemptIds);
        Assert.Equal(world.Rng.ExportState(), live.Rng!.ExportState());

        world.Rng.RestoreState(earlier);
        AssertRejectedWithoutMutation(world, live);
    }

    private static void AssertRejectedWithoutMutation(SimWorldState mismatched, SimWorldState live)
    {
        var envelope = RunSaveSnapshot.Create(mismatched, Layout, ContentVersion, GameVersion, CreatedUtc);
        Assert.Equal(envelope.ComputeChecksum(), envelope.Checksum);
        Assert.True(envelope.Validate().IsSuccess);

        live.BeginTick();
        var before = live.Capture();
        byte[] rng = live.Rng!.ExportState();

        var result = EscapeRunSnapshot.RestoreRunSave(envelope, live);

        Assert.False(result.IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, result.ErrorCode);
        Assert.Equal(before.Tick, live.Tick);
        Assert.Equal(before.ComputeWorldHash(), live.Capture().ComputeWorldHash());
        Assert.Equal(rng, live.Rng.ExportState());
    }

    [Theory]
    [InlineData(4UL, 0, false)]
    [InlineData(4UL, 1, false)]
    [InlineData(2UL, 0, true)]
    [InlineData(1UL, 0, true)]
    [InlineData(4UL, 3, true)]
    public void RestorePreservesLegalEscapeStreamPositions(ulong seed, int priorDraws, bool attempt)
    {
        var world = NewWorld(seed);
        var commit = new EscapeAttemptCommit(world.Rng!, _scoring);
        for (int i = 0; i < priorDraws; i++)
            world.Rng!.Get(RunScoringCalculator.DefaultEscapeStreamName).NextFloat01();
        var flow = attempt ? commit.Commit(StartDay(), 101).Snapshot : StartDay();
        new EscapeRunSnapshot(flow, commit.CommittedAttemptIds).StoreIn(world);
        var envelope = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);

        var live = NewWorld(seed);
        var result = EscapeRunSnapshot.RestoreRunSave(envelope, live);

        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(world.Rng!.ExportState(), live.Rng!.ExportState());
        Assert.Equal(world.Capture().ComputeWorldHash(), live.Capture().ComputeWorldHash());
    }

    [Fact]
    public void ReturnedAttemptCannotLoseItsIdWithARewrittenCount()
    {
        const long attemptId = 101;
        var world = NewWorld(seed: 4);
        var commit = new EscapeAttemptCommit(world.Rng!, _scoring);
        var returned = commit.Commit(StartDay(), attemptId);
        Assert.Equal(EscapeAttemptOutcome.Returned, returned.Attempt?.Outcome);
        Assert.Equal(1, returned.Snapshot.Wariness);
        new EscapeRunSnapshot(returned.Snapshot, commit.CommittedAttemptIds).StoreIn(world);

        var saved = world.Capture();
        var valid = EscapeRunSnapshot.Restore(saved);
        Assert.Equal(attemptId, Assert.Single(valid.CommittedAttemptIds));
        byte[] section = saved.PrivateState.Single(s => s.Key == EscapeRunSnapshot.SectionKey).Data.ToArray();
        // The history ends with an Int32 count followed by that many Int64 IDs.
        int countOffset = section.Length - sizeof(long) - sizeof(int);
        Assert.Equal(1, BinaryPrimitives.ReadInt32LittleEndian(section.AsSpan(countOffset)));
        Assert.Equal(attemptId, BinaryPrimitives.ReadInt64LittleEndian(section.AsSpan(countOffset + sizeof(int))));
        BinaryPrimitives.WriteInt32LittleEndian(section.AsSpan(countOffset), 0);
        world.SetPrivateState(EscapeRunSnapshot.SectionKey, section.AsSpan(0, countOffset + sizeof(int)));

        var corrupted = world.Capture();
        ulong hash = corrupted.ComputeWorldHash();
        byte[] rng = world.Rng!.ExportState();
        Assert.Throws<FormatException>(() => EscapeRunSnapshot.Restore(corrupted));
        Assert.Equal(hash, world.Capture().ComputeWorldHash());
        Assert.Equal(rng, world.Rng.ExportState());
        Assert.Throws<ArgumentException>(() => new EscapeRunSnapshot(returned.Snapshot));

        // A valid envelope checksum alone cannot establish cross-field consistency.
        var envelope = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        var live = NewWorld();
        live.BeginTick();
        ulong before = live.Capture().ComputeWorldHash();
        byte[] liveRng = live.Rng!.ExportState();
        var result = EscapeRunSnapshot.RestoreRunSave(envelope, live);
        Assert.False(result.IsSuccess);
        Assert.Equal(SaveErrorCode.InvariantViolation, result.ErrorCode);
        Assert.Equal(before, live.Capture().ComputeWorldHash());
        Assert.Equal(liveRng, live.Rng.ExportState());
    }

    [Fact]
    public void VotedTransitionStopsAtStageFourAndPreservesTheLastSave()
    {
        var flow = StartDay();
        for (int stage = 2; stage <= 4; stage++)
        {
            flow = Apply(flow, RunFlowInput.StageTransition(byVote: true));
            Assert.Equal(stage, flow.Stage);
            Assert.Equal(flow.Serialize(), RunFlowSnapshot.Deserialize(flow.Serialize()).Serialize());
        }

        byte[] lastSave = flow.Serialize();
        var step = RunFlow.Apply(flow, RunFlowInput.StageTransition(byVote: true));
        Assert.False(step.Accepted, $"Unexpected transition to stage {step.Snapshot.Stage}");
        Assert.Same(flow, step.Snapshot);
        Assert.Empty(step.Outputs);
        Assert.Equal(lastSave, RunFlowSnapshot.Deserialize(step.Snapshot.Serialize()).Serialize());
        BinaryPrimitives.WriteInt32LittleEndian(lastSave.AsSpan(8), 5);
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(lastSave));
    }

    [Fact]
    public void AttemptCountTracksReturnsAndResolvedCrossingsOnly()
    {
        Assert.Throws<ArgumentException>(() => new EscapeRunSnapshot(RunFlow.Start(), new long[] { 1 }));
        var day = StartDay();
        var group = Apply(day, RunFlowInput.GroupEndingAccepted());
        var world = NewWorld();
        new EscapeRunSnapshot(Apply(group, RunFlowInput.EndingCompleted())).StoreIn(world);
        Assert.Empty(EscapeRunSnapshot.Restore(world.Capture()).CommittedAttemptIds);

        var crossing = Apply(day, RunFlowInput.FarmBoundaryCrossed());
        var returned = Apply(crossing, RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Returned));
        var next = Apply(returned, RunFlowInput.FarmBoundaryCrossed());
        foreach (var outcome in new[] { EscapeAttemptOutcome.Returned, EscapeAttemptOutcome.Died,
                     EscapeAttemptOutcome.Escaped })
        {
            var resolved = Apply(next, RunFlowInput.EscapeResolved(outcome));
            Assert.Throws<ArgumentException>(() => new EscapeRunSnapshot(resolved, new long[] { 1 }));
            var snapshot = new EscapeRunSnapshot(resolved, new long[] { 1, 2 });
            Assert.Equal(2, snapshot.CommittedAttemptIds.Count);
        }
    }

    [Fact]
    public void LastMorningRoundTripsButCannotRequestAnOutOfRangeSave()
    {
        var previous = RunFlowSnapshot.Deserialize(FlowBytes(RunFlowState.StageDay,
            day: RunScoringCalculator.MaxFarmDays - 1, phase: DayPhase.FreeTime));
        var last = Apply(Apply(previous, RunFlowInput.SleepAccepted()), RunFlowInput.SaveWritten());
        Assert.Equal(RunScoringCalculator.MaxFarmDays, last.Day);
        last = Apply(AtFreedom(last), RunFlowInput.PhaseBoundary(DayPhase.Cleaning));
        last = Apply(last, RunFlowInput.PhaseBoundary(DayPhase.FreeTime));
        var rejected = RunFlow.Apply(last, RunFlowInput.SleepAccepted());
        Assert.False(rejected.Accepted);
        Assert.Empty(rejected.Outputs);
        Assert.Same(last, rejected.Snapshot);
        Assert.Equal(last.Serialize(), RunFlowSnapshot.Deserialize(last.Serialize()).Serialize());
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(FlowBytes(RunFlowState.NightWrite,
            day: RunScoringCalculator.MaxFarmDays, phase: DayPhase.FreeTime)));
    }

    [Fact]
    public void PrivateSectionRoundTripsRunFlowFieldsAndCanonicalAttemptIds()
    {
        var world = NewWorld();
        var flow = StartDay(generation: 2, killTestNotCounted: true);
        flow = AtFreedom(flow);
        var commit = new EscapeAttemptCommit(world.Rng!, _scoring);
        var returned = commit.Commit(flow, attemptId: 17);
        Assert.Equal(EscapeAttemptOutcome.Returned, returned.Attempt?.Outcome);
        flow = returned.Snapshot;

        flow = Apply(flow, RunFlowInput.PhaseBoundary(DayPhase.Cleaning));
        flow = Apply(flow, RunFlowInput.PhaseBoundary(DayPhase.FreeTime));
        flow = Apply(flow, RunFlowInput.SleepAccepted());
        flow = Apply(flow, RunFlowInput.SaveWritten());
        flow = Apply(flow, RunFlowInput.PhaseBoundary(DayPhase.Inspection));
        Assert.Equal((RunFlowState.StageDay, 2, 1, 2, DayPhase.Inspection, 1, true, false),
            (flow.State, flow.Generation, flow.Stage, flow.Day, flow.Phase, flow.Wariness,
                flow.KillTestNotCounted, flow.GroupEnding));

        new EscapeRunSnapshot(flow, commit.CommittedAttemptIds).StoreIn(world);
        var envelope = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        var target = NewWorld();
        var result = RunSaveSnapshot.Restore(envelope, target);

        Assert.True(result.IsSuccess, result.ErrorMessage);
        Assert.Equal(Layout, result.Value);
        Assert.Equal(world.Capture().ComputeWorldHash(), target.Capture().ComputeWorldHash());

        var restored = EscapeRunSnapshot.Restore(target.Capture());
        Assert.Equal((RunFlowState.StageDay, 2, 1, 2, DayPhase.Inspection, 1, true, false, (RunEndReason?)null),
            (restored.Flow.State, restored.Flow.Generation, restored.Flow.Stage, restored.Flow.Day,
                restored.Flow.Phase, restored.Flow.Wariness, restored.Flow.KillTestNotCounted,
                restored.Flow.GroupEnding, restored.Flow.EndReason));
        Assert.Equal(flow.Serialize(), restored.Flow.Serialize());
        Assert.Equal(flow.ComputeHash(), restored.Flow.ComputeHash());
        Assert.Equal(new long[] { 17 }, restored.CommittedAttemptIds);
    }

    [Fact]
    public void CommittedAttemptIdsAreStoredCanonically()
    {
        var world = NewWorld(seed: 329);
        var commit = new EscapeAttemptCommit(world.Rng!);
        var first = commit.Commit(StartDay(), 30);
        var flow = commit.Commit(first.Snapshot, -5).Snapshot;
        new EscapeRunSnapshot(flow, commit.CommittedAttemptIds).StoreIn(world);
        var restored = EscapeRunSnapshot.Restore(world.Capture());

        Assert.Equal(new long[] { -5, 30 }, restored.CommittedAttemptIds);
        Assert.Equal(flow.Serialize(), restored.Flow.Serialize());
    }

    [Fact]
    public void ResumedRunAfterReturnedMatchesContinuousPlayAndReplayIsIdempotent()
    {
        var day = StartDay();

        var continuousWorld = NewWorld();
        var continuousCommit = new EscapeAttemptCommit(continuousWorld.Rng!, _scoring);
        var continuousReturn = continuousCommit.Commit(day, attemptId: 101);
        Assert.Equal(EscapeAttemptOutcome.Returned, continuousReturn.Attempt?.Outcome);
        var continuousFlow = continuousReturn.Snapshot;
        Assert.Equal(1, continuousFlow.Wariness);
        new EscapeRunSnapshot(continuousFlow, continuousCommit.CommittedAttemptIds).StoreIn(continuousWorld);

        var savedWorld = NewWorld();
        var savedCommit = new EscapeAttemptCommit(savedWorld.Rng!, _scoring);
        var savedReturn = savedCommit.Commit(day, attemptId: 101);
        Assert.Equal(EscapeAttemptOutcome.Returned, savedReturn.Attempt?.Outcome);
        new EscapeRunSnapshot(savedReturn.Snapshot, savedCommit.CommittedAttemptIds).StoreIn(savedWorld);

        var envelope = RunSaveSnapshot.Create(savedWorld, Layout, ContentVersion, GameVersion, CreatedUtc);
        var restoredWorld = NewWorld();
        var loaded = EscapeRunSnapshot.RestoreRunSave(envelope, restoredWorld);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        Assert.Equal(Layout, loaded.Value.Layout);
        Assert.Equal(continuousWorld.Capture().ComputeWorldHash(), restoredWorld.Capture().ComputeWorldHash());
        var restoredState = loaded.Value.Run;
        var restoredFlow = restoredState.Flow;
        Assert.Equal(continuousFlow.Serialize(), restoredFlow.Serialize());
        Assert.Equal(continuousFlow.ComputeHash(), restoredFlow.ComputeHash());
        Assert.Equal(new long[] { 101 }, restoredState.CommittedAttemptIds);
        var restoredCommit = EscapeAttemptCommit.Restore(restoredWorld, restoredState, _scoring);

        ulong worldHashBefore = restoredWorld.Capture().ComputeWorldHash();
        ulong flowHashBefore = restoredFlow.ComputeHash();
        byte[] rngBefore = restoredWorld.Rng!.ExportState();

        var replay = restoredCommit.Commit(restoredFlow, attemptId: 101);

        Assert.True(replay.IsDuplicate);
        Assert.Same(restoredFlow, replay.Snapshot);
        Assert.Null(replay.BoundaryStep);
        Assert.Null(replay.ResolutionStep);
        Assert.Null(replay.Attempt);
        Assert.Equal(flowHashBefore, restoredFlow.ComputeHash());
        Assert.Equal(worldHashBefore, restoredWorld.Capture().ComputeWorldHash());
        Assert.Equal(rngBefore, restoredWorld.Rng!.ExportState());

        var continuousNext = continuousCommit.Commit(continuousFlow, attemptId: 102);
        var restoredNext = restoredCommit.Commit(restoredFlow, attemptId: 102);

        Assert.Equal(EscapeAttemptOutcome.Escaped, continuousNext.Attempt?.Outcome);
        Assert.Equal(continuousNext.Attempt, restoredNext.Attempt);
        Assert.Equal(1, restoredNext.Attempt?.PreviousAlertLevel);
        Assert.Equal(_scoring.ComputeEscapeSuccessProbability(1, 1), restoredNext.Attempt?.SuccessProbability);
        Assert.Equal(continuousNext.Attempt?.EscapeRoll, restoredNext.Attempt?.EscapeRoll);
        Assert.Equal(continuousNext.Attempt?.FailRoll, restoredNext.Attempt?.FailRoll);
        Assert.Equal(continuousNext.Snapshot.Serialize(), restoredNext.Snapshot.Serialize());
        Assert.Equal(continuousWorld.Rng!.ExportState(), restoredWorld.Rng!.ExportState());
        Assert.Equal(new long[] { 101, 102 }, restoredCommit.CommittedAttemptIds);

        new EscapeRunSnapshot(restoredNext.Snapshot, restoredCommit.CommittedAttemptIds).StoreIn(restoredWorld);
        new EscapeRunSnapshot(continuousNext.Snapshot, continuousCommit.CommittedAttemptIds).StoreIn(continuousWorld);
        Assert.Equal(continuousWorld.Capture().ComputeWorldHash(), restoredWorld.Capture().ComputeWorldHash());
        var afterSecondLoad = EscapeRunSnapshot.Restore(restoredWorld.Capture());
        Assert.Equal(new long[] { 101, 102 }, afterSecondLoad.CommittedAttemptIds);
        Assert.Equal(restoredNext.Snapshot.Serialize(), afterSecondLoad.Flow.Serialize());
        var reloadedCommit = EscapeAttemptCommit.Restore(restoredWorld, afterSecondLoad);
        var afterSecondHash = restoredWorld.Capture().ComputeWorldHash();
        var afterSecondRng = restoredWorld.Rng.ExportState();
        foreach (long id in new long[] { 101, 102 })
            Assert.True(reloadedCommit.Commit(afterSecondLoad.Flow, id).IsDuplicate);
        Assert.Equal(afterSecondHash, restoredWorld.Capture().ComputeWorldHash());
        Assert.Equal(afterSecondRng, restoredWorld.Rng.ExportState());
    }

    [Fact]
    public void ResumedAfterReturnedMatchesContinuousOutcomeAndRollsAcrossSeeds()
    {
        int resumed = 0;
        for (ulong seed = 1; seed <= 200; seed++)
        {
            var day = StartDay();

            var continuousWorld = NewWorld(seed);
            var continuousCommit = new EscapeAttemptCommit(continuousWorld.Rng!, _scoring);
            var first = continuousCommit.Commit(day, attemptId: 1);
            if (first.Attempt?.Outcome != EscapeAttemptOutcome.Returned) continue;
            resumed++;

            new EscapeRunSnapshot(first.Snapshot, continuousCommit.CommittedAttemptIds).StoreIn(continuousWorld);
            var envelope = RunSaveSnapshot.Create(continuousWorld, Layout, ContentVersion, GameVersion, CreatedUtc);
            var restoredWorld = NewWorld(seed);
            var loaded = EscapeRunSnapshot.RestoreRunSave(envelope, restoredWorld);
            Assert.True(loaded.IsSuccess, loaded.ErrorMessage);

            var restoredState = loaded.Value.Run;
            var restoredCommit = EscapeAttemptCommit.Restore(restoredWorld, restoredState, _scoring);
            Assert.Equal(first.Snapshot.Serialize(), restoredState.Flow.Serialize());
            Assert.Equal(1, restoredState.Flow.Wariness);

            var continuousNext = continuousCommit.Commit(first.Snapshot, attemptId: 2);
            var restoredNext = restoredCommit.Commit(restoredState.Flow, attemptId: 2);

            Assert.Equal(continuousNext.Attempt?.Outcome, restoredNext.Attempt?.Outcome);
            Assert.Equal(continuousNext.Attempt?.PreviousAlertLevel, restoredNext.Attempt?.PreviousAlertLevel);
            Assert.Equal(continuousNext.Attempt?.SuccessProbability, restoredNext.Attempt?.SuccessProbability);
            Assert.Equal(continuousNext.Attempt?.EscapeRoll, restoredNext.Attempt?.EscapeRoll);
            Assert.Equal(continuousNext.Attempt?.FailRoll, restoredNext.Attempt?.FailRoll);
            Assert.Equal(continuousNext.Snapshot.Serialize(), restoredNext.Snapshot.Serialize());
            Assert.Equal(continuousWorld.Rng!.ExportState(), restoredWorld.Rng!.ExportState());
        }

        Assert.True(resumed >= 5, $"Only {resumed} seeds returned at wariness 0.");
    }

    [Fact]
    public void RunFlowDeserializeRejectsTruncatedAndMalformedBytes()
    {
        var flow = StartDay();
        byte[] valid = flow.Serialize();

        Assert.Equal(valid, RunFlowSnapshot.Deserialize(valid).Serialize());
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(ReadOnlySpan<byte>.Empty));
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(valid.AsSpan(0, valid.Length - 1)));
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize([.. valid, 0]));

        void RejectField(int offset, int value)
        {
            byte[] bad = (byte[])valid.Clone();
            BinaryPrimitives.WriteInt32LittleEndian(bad.AsSpan(offset), value);
            Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(bad));
        }

        RejectField(0, 99);   // undefined state
        RejectField(4, 0);    // generation 0
        RejectField(8, -1);   // negative stage
        RejectField(12, -1);  // negative day
        RejectField(16, 9);   // undefined phase
        RejectField(20, -1);  // negative wariness
        RejectField(24, 3);   // undefined end reason

        byte[] badLayout = (byte[])valid.Clone();
        badLayout[30] = 2;
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(badLayout));

        byte[] badKillTestFlag = (byte[])valid.Clone();
        badKillTestFlag[28] = 2;
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(badKillTestFlag));

        byte[] badGroupEndingFlag = (byte[])valid.Clone();
        badGroupEndingFlag[29] = 2;
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(badGroupEndingFlag));
    }

    [Theory]
    [InlineData(true, RunEndReason.Abandoned)]
    [InlineData(true, RunEndReason.AllDead)]
    [InlineData(false, RunEndReason.Abandoned)]
    [InlineData(false, RunEndReason.AllDead)]
    public void InterruptedRunRoundTripsBeforeAndAfterClosure(bool groupEnding, RunEndReason reason)
    {
        RunFlowSnapshot origin = groupEnding
            ? Apply(StartDay(), RunFlowInput.GroupEndingAccepted())
            : Apply(RunFlow.Start(1), RunFlowInput.LayoutAccepted());
        RunFlowSnapshot ended = Apply(origin, reason == RunEndReason.Abandoned
            ? RunFlowInput.AbandonRunAccepted()
            : RunFlowInput.AllPigsDeadPoolEmpty());

        void Check(RunFlowSnapshot snapshot, RunFlowState state)
        {
            byte[] bytes = snapshot.Serialize();
            RunFlowSnapshot restored = RunFlowSnapshot.Deserialize(bytes);
            Assert.Equal(state, restored.State);
            Assert.Equal(reason, restored.EndReason);
            Assert.Equal(groupEnding, restored.GroupEnding);
            Assert.Equal(bytes, restored.Serialize());
        }

        Check(ended, RunFlowState.RunEnded);
        Check(Apply(ended, RunFlowInput.LegacyRecorded(false)), RunFlowState.SessionClosed);
        Check(Apply(ended, RunFlowInput.HostExited()), RunFlowState.SessionClosed);
    }

    [Fact]
    public void RunFlowDeserializeRejectsImpossibleStates()
    {
        void Reject(byte[] bytes) => Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(bytes));

        Reject(FlowBytes(RunFlowState.StageDay, stage: 0, day: 0));
        Reject(FlowBytes(RunFlowState.StageDay, stage: 0, day: 1));
        Reject(FlowBytes(RunFlowState.StageDay, stage: 1, day: 0));
        Reject(FlowBytes(RunFlowState.StageDay, stage: 5));
        Reject(FlowBytes(RunFlowState.StageDay, day: 181));
        Reject(FlowBytes(RunFlowState.StageDay, phase: DayPhase.Freedom, endReason: 0));
        Reject(FlowBytes(RunFlowState.StageDay, phase: DayPhase.Freedom, groupEnding: 1));
        Reject(FlowBytes(RunFlowState.NightWrite, phase: DayPhase.FreeTime, groupEnding: 1));
        foreach (var phase in new[] { DayPhase.Feeding, DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning })
            Reject(FlowBytes(RunFlowState.NightWrite, phase: phase));
        Reject(FlowBytes(RunFlowState.Generation, stage: 1));
        Reject(FlowBytes(RunFlowState.Generation, killTestNotCounted: 1));
        Reject(FlowBytes(RunFlowState.GenerationError, stage: 2));
        Reject(FlowBytes(RunFlowState.GenerationError, killTestNotCounted: 1));
        Reject(FlowBytes(RunFlowState.Prologue, phase: DayPhase.Freedom));
        Reject(FlowBytes(RunFlowState.Prologue, wariness: 1));
        Reject(FlowBytes(RunFlowState.RunEnded, endReason: -1));
        Reject(FlowBytes(RunFlowState.RunEnded, stage: 0, day: 0));
        Reject(FlowBytes(RunFlowState.Prologue, stage: 0, day: 0, endReason: (int)RunEndReason.Abandoned));
        foreach (var state in new[] { RunFlowState.RunEnded, RunFlowState.SessionClosed })
        {
            Reject(FlowBytes(state, stage: 0, day: 0, endReason: (int)RunEndReason.Escaped));
            Reject(FlowBytes(state, stage: 0, day: 0, endReason: (int)RunEndReason.AllDead, wariness: 1));
            Reject(FlowBytes(state, stage: 0, day: 0, endReason: (int)RunEndReason.Abandoned, groupEnding: 1));
        }
        Reject(FlowBytes(RunFlowState.SessionClosed, stage: 1, day: 0));

        Assert.Equal(RunFlowState.RunEnded,
            RunFlowSnapshot.Deserialize(FlowBytes(RunFlowState.RunEnded, endReason: 0)).State);
        Assert.True(RunFlowSnapshot.Deserialize(FlowBytes(RunFlowState.Ending, groupEnding: 1)).GroupEnding);
        Assert.Equal(RunFlowState.SessionClosed, RunFlowSnapshot.Deserialize(FlowBytes(RunFlowState.SessionClosed,
            stage: 0, day: 0, phase: DayPhase.Feeding)).State);
        Assert.True(RunFlowSnapshot.Deserialize(FlowBytes(RunFlowState.Prologue, stage: 0, day: 0,
            killTestNotCounted: 1)).KillTestNotCounted);
        Assert.Equal(RunFlowState.SessionClosed, RunFlowSnapshot.Deserialize(FlowBytes(RunFlowState.SessionClosed,
            stage: 1, day: 3, phase: DayPhase.Cleaning, wariness: 2, groupEnding: 1)).State);
        byte[] nightWrite = FlowBytes(RunFlowState.NightWrite, phase: DayPhase.FreeTime);
        var restoredNightWrite = RunFlowSnapshot.Deserialize(nightWrite);
        Assert.Equal(RunFlowState.NightWrite, restoredNightWrite.State);
        Assert.Equal(DayPhase.FreeTime, restoredNightWrite.Phase);
        Assert.Equal(nightWrite, restoredNightWrite.Serialize());
    }

    [Fact]
    public void EscapeRunSnapshotRejectsMissingTruncatedAndMalformedSections()
    {
        var world = NewWorld(seed: 329);
        Assert.Throws<FormatException>(() => EscapeRunSnapshot.Restore(world.Capture()));

        var commit = new EscapeAttemptCommit(world.Rng!);
        var first = commit.Commit(StartDay(), 12);
        var flow = commit.Commit(first.Snapshot, 34).Snapshot;
        new EscapeRunSnapshot(flow, commit.CommittedAttemptIds).StoreIn(world);
        byte[] valid = world.Capture().PrivateState
            .Single(section => section.Key == EscapeRunSnapshot.SectionKey).Data.ToArray();
        int idsOffset = 4 + 1 + RunFlowSnapshot.SerializedSize + 4;

        void Reject(byte[] invalid)
        {
            world.SetPrivateState(EscapeRunSnapshot.SectionKey, invalid);
            var snapshot = world.Capture();
            ulong before = snapshot.ComputeWorldHash();
            Assert.Throws<FormatException>(() => EscapeRunSnapshot.Restore(snapshot));
            Assert.Equal(before, snapshot.ComputeWorldHash());
        }

        Reject(valid[..^1]);
        Reject(valid[..(idsOffset - 2)]);
        Reject(valid[..5]);
        Reject([.. valid, 0]);

        byte[] badMagic = (byte[])valid.Clone();
        badMagic[0] = (byte)'X';
        Reject(badMagic);

        byte[] badVersion = (byte[])valid.Clone();
        badVersion[4] = 3;
        Reject(badVersion);

        byte[] unsorted = (byte[])valid.Clone();
        BinaryPrimitives.WriteInt64LittleEndian(unsorted.AsSpan(idsOffset), 34);
        BinaryPrimitives.WriteInt64LittleEndian(unsorted.AsSpan(idsOffset + 8), 12);
        Reject(unsorted);

        byte[] duplicate = (byte[])valid.Clone();
        BinaryPrimitives.WriteInt64LittleEndian(duplicate.AsSpan(idsOffset), 34);
        Reject(duplicate);

        byte[] negativeCount = (byte[])valid.Clone();
        BinaryPrimitives.WriteInt32LittleEndian(negativeCount.AsSpan(idsOffset - 4), -1);
        Reject(negativeCount);

        byte[] hugeCount = (byte[])valid.Clone();
        BinaryPrimitives.WriteInt32LittleEndian(hugeCount.AsSpan(idsOffset - 4), 1_000_000);
        Reject(hugeCount);

        byte[] badFlow = (byte[])valid.Clone();
        BinaryPrimitives.WriteInt32LittleEndian(badFlow.AsSpan(5), 99);
        Reject(badFlow);

        Assert.Throws<ArgumentException>(() =>
            EscapeAttemptCommit.Restore(new SimWorldState(), new EscapeRunSnapshot(flow), _scoring));
    }

    [Fact]
    public void LockedRunFlow_RoundTripsThroughEscapeRunSnapshotAndRunSave_AndRejectsMalformedV2()
    {
        var day = StartDay();
        var forkCommit = new ForkZoneFlowCommit(day);
        forkCommit.SetParticipant(0, ControllerKind.Local);
        forkCommit.SetInSafeZone(0, true);
        Assert.True(forkCommit.TryGatherZone().Opened);
        Assert.True(forkCommit.ChooseBranch(0, ForkZoneFlowCommit.ServiceBranchId));
        var committed = forkCommit.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(committed.Committed);

        RunFlowSnapshot lockedFlow = committed.Flow;
        byte[] lockedBytes = lockedFlow.Serialize();
        Assert.True(lockedBytes.Length > RunFlowSnapshot.SerializedSize);
        Assert.NotEqual(day.ComputeHash(), lockedFlow.ComputeHash());

        var world = NewWorld(seed: 4);
        var escapeCommit = new EscapeAttemptCommit(world.Rng!, _scoring);
        var returned = escapeCommit.Commit(lockedFlow, attemptId: 42);
        Assert.Equal(EscapeAttemptOutcome.Returned, returned.Attempt?.Outcome);
        new EscapeRunSnapshot(returned.Snapshot, escapeCommit.CommittedAttemptIds).StoreIn(world);

        var envelope = RunSaveSnapshot.Create(world, Layout, ContentVersion, GameVersion, CreatedUtc);
        var target = NewWorld(seed: 4);
        var loaded = EscapeRunSnapshot.RestoreRunSave(envelope, target);
        Assert.True(loaded.IsSuccess, loaded.ErrorMessage);
        Assert.Equal(new long[] { 42 }, loaded.Value.Run.CommittedAttemptIds);
        Assert.Equal(returned.Snapshot.Serialize(), loaded.Value.Run.Flow.Serialize());
        Assert.Equal(returned.Snapshot.ComputeHash(), loaded.Value.Run.Flow.ComputeHash());

        var restoredFork = new ForkZoneFlowCommit(loaded.Value.Run.Flow);
        Assert.True(restoredFork.IsLocked);
        Assert.Equal(ForkZoneFlowCommit.ServiceBranchId, restoredFork.LockedBranchId);
        Assert.True(restoredFork.IsBranchOpen(ForkZoneFlowCommit.ServiceBranchId));
        Assert.False(restoredFork.IsBranchOpen(ForkZoneFlowCommit.YardBranchId));

        // Malformed v2 RunFlowSnapshot cases.
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize([.. lockedBytes, 0]));
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(lockedBytes.AsSpan(0, RunFlowSnapshot.SerializedSize + 2)));
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(lockedBytes.AsSpan(0, lockedBytes.Length - 1)));

        byte[] zeroForkLen = (byte[])lockedBytes.Clone();
        BinaryPrimitives.WriteInt32LittleEndian(zeroForkLen.AsSpan(RunFlowSnapshot.SerializedSize), 0);
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(zeroForkLen));

        byte[] badUtf8 = (byte[])lockedBytes.Clone();
        badUtf8[RunFlowSnapshot.SerializedSize + 4] = 0xFF;
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(badUtf8));

        byte[] v2BeforeDayOne = FlowBytes(RunFlowState.Prologue, stage: 0, day: 0, layout: 2);
        byte[] v2BeforeDayOneWithStrings = [.. v2BeforeDayOne, .. lockedBytes.AsSpan(RunFlowSnapshot.SerializedSize)];
        Assert.Throws<FormatException>(() => RunFlowSnapshot.Deserialize(v2BeforeDayOneWithStrings));

        // Truncated v2 EscapeRunSnapshot section is rejected cleanly without mutating the snapshot.
        byte[] validSection = world.Capture().PrivateState
            .Single(section => section.Key == EscapeRunSnapshot.SectionKey).Data.ToArray();
        world.SetPrivateState(EscapeRunSnapshot.SectionKey, validSection.AsSpan(0, 5 + RunFlowSnapshot.SerializedSize + 6));
        Assert.Throws<FormatException>(() => EscapeRunSnapshot.Restore(world.Capture()));
    }

    private static RunFlowSnapshot StartDay(int generation = 1, bool killTestNotCounted = false)
    {
        RunFlowSnapshot flow = RunFlow.Start(generation);
        flow = Apply(flow, killTestNotCounted
            ? RunFlowInput.ReserveWithoutCountermeasure()
            : RunFlowInput.LayoutAccepted());
        return Apply(flow, RunFlowInput.PrologueCompleted());
    }

    private static RunFlowSnapshot AtFreedom(RunFlowSnapshot flow)
    {
        flow = Apply(flow, RunFlowInput.PhaseBoundary(DayPhase.Inspection));
        return Apply(flow, RunFlowInput.PhaseBoundary(DayPhase.Freedom));
    }

    private static RunFlowSnapshot Apply(RunFlowSnapshot flow, RunFlowInput input)
    {
        RunFlowStep step = RunFlow.Apply(flow, input);
        Assert.True(step.Accepted, $"{input.Kind} rejected: {step.Rejection}");
        return step.Snapshot;
    }

    private static SimWorldState NewWorld(ulong seed = Seed) =>
        new SimWorldState(tick: 7, rng: new RngStreams(seed));

    private static byte[] FlowBytes(RunFlowState state, int generation = 1, int stage = 1, int day = 1,
        DayPhase phase = DayPhase.Feeding, int wariness = 0, int endReason = -1, byte killTestNotCounted = 0,
        byte groupEnding = 0, byte layout = 1)
    {
        var bytes = new byte[RunFlowSnapshot.SerializedSize];
        var span = bytes.AsSpan();
        BinaryPrimitives.WriteInt32LittleEndian(span, (int)state);
        BinaryPrimitives.WriteInt32LittleEndian(span.Slice(4), generation);
        BinaryPrimitives.WriteInt32LittleEndian(span.Slice(8), stage);
        BinaryPrimitives.WriteInt32LittleEndian(span.Slice(12), day);
        BinaryPrimitives.WriteInt32LittleEndian(span.Slice(16), (int)phase);
        BinaryPrimitives.WriteInt32LittleEndian(span.Slice(20), wariness);
        BinaryPrimitives.WriteInt32LittleEndian(span.Slice(24), endReason);
        bytes[28] = killTestNotCounted;
        bytes[29] = groupEnding;
        bytes[30] = layout;
        return bytes;
    }
}
