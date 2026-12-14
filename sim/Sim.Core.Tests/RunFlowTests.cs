using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;
using static Sim.Core.RunFlowState;

namespace Sim.Core.Tests;

public class RunFlowTests
{
    private static readonly RunFlowState[] GameStates =
        { Prologue, StageDay, NightWrite, ForkVote, EscapeAttempt, Ending, DeathTag };

    private static RunFlowSnapshot Run(params RunFlowInput[] inputs)
    {
        var state = RunFlow.Start();
        foreach (var input in inputs)
        {
            var step = RunFlow.Apply(state, input);
            Assert.True(step.Accepted, $"{input.Kind} rejected in {state.State}: {step.Rejection}");
            state = step.Snapshot;
        }
        return state;
    }

    private static RunFlowSnapshot DayAt(DayPhase phase)
    {
        var inputs = new List<RunFlowInput> { RunFlowInput.LayoutAccepted(), RunFlowInput.PrologueCompleted() };
        for (var p = DayPhase.Inspection; p <= phase; p++) inputs.Add(RunFlowInput.PhaseBoundary(p));
        return Run(inputs.ToArray());
    }

    private static RunFlowSnapshot Reach(RunFlowState target) => target switch
    {
        Generation => RunFlow.Start(),
        GenerationError => Run(RunFlowInput.LayoutRejectedAll()),
        Prologue => Run(RunFlowInput.LayoutAccepted()),
        StageDay => DayAt(DayPhase.Feeding),
        NightWrite => Apply(DayAt(DayPhase.FreeTime), RunFlowInput.SleepAccepted()),
        ForkVote => Apply(DayAt(DayPhase.Freedom), RunFlowInput.ForkZoneGathered()),
        EscapeAttempt => Apply(DayAt(DayPhase.Freedom), RunFlowInput.FarmBoundaryCrossed()),
        Ending => Apply(Reach(EscapeAttempt), RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Escaped)),
        DeathTag => Apply(Reach(EscapeAttempt), RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Died)),
        RunEnded => Apply(Reach(StageDay), RunFlowInput.AbandonRunAccepted()),
        SessionClosed => Apply(Reach(StageDay), RunFlowInput.HostExited()),
        _ => throw new ArgumentOutOfRangeException(nameof(target)),
    };

    private static RunFlowSnapshot Apply(RunFlowSnapshot state, RunFlowInput input)
    {
        var step = RunFlow.Apply(state, input);
        Assert.True(step.Accepted, $"{input.Kind} rejected in {state.State}: {step.Rejection}");
        return step.Snapshot;
    }

    private static void AssertRejected(RunFlowSnapshot state, RunFlowInput input, RunFlowRejection reason)
    {
        var step = RunFlow.Apply(state, input);
        Assert.False(step.Accepted);
        Assert.Equal(reason, step.Rejection);
        Assert.Same(state, step.Snapshot);
        Assert.Empty(step.Outputs);
    }

    // --- Генерация (R1–R3, R33) ---

    [Fact]
    public void Generation_LayoutPassedL1_GoesToPrologue()
    {
        var step = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted());
        Assert.True(step.Accepted);
        Assert.Equal(Prologue, step.Snapshot.State);
        Assert.False(step.Snapshot.KillTestNotCounted);
        Assert.Equal(new[] { RunFlowOutput.PrologueStarted }, step.Outputs);
    }

    [Fact]
    public void Generation_L1RejectedAllCandidates_GoesToGenerationError()
    {
        var step = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutRejectedAll());
        Assert.True(step.Accepted);
        Assert.Equal(GenerationError, step.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.GenerationFailed }, step.Outputs);
        AssertRejected(step.Snapshot, RunFlowInput.LayoutAccepted(), RunFlowRejection.NotAllowedInState);
        AssertRejected(step.Snapshot, RunFlowInput.AbandonRunAccepted(), RunFlowRejection.NotAllowedInState);
    }

    [Fact]
    public void Generation_ReserveWithoutCountermeasure_GoesToPrologueWithKillTestNotCounted()
    {
        var step = RunFlow.Apply(RunFlow.Start(generation: 2), RunFlowInput.ReserveWithoutCountermeasure());
        Assert.True(step.Accepted);
        Assert.Equal(Prologue, step.Snapshot.State);
        Assert.True(step.Snapshot.KillTestNotCounted);
        Assert.Equal(new[] { RunFlowOutput.KillTestNotCounted, RunFlowOutput.PrologueStarted }, step.Outputs);
        // The flag survives the rest of the run.
        var later = Apply(Apply(step.Snapshot, RunFlowInput.PrologueCompleted()), RunFlowInput.FarmBoundaryCrossed());
        Assert.True(later.KillTestNotCounted);
    }

    [Fact]
    public void Prologue_Completed_GoesToStageOneDayOneFeeding()
    {
        var step = RunFlow.Apply(Reach(Prologue), RunFlowInput.PrologueCompleted());
        Assert.True(step.Accepted);
        var s = step.Snapshot;
        Assert.Equal((StageDay, 1, 1, DayPhase.Feeding), (s.State, s.Stage, s.Day, s.Phase));
        Assert.Equal(new[] { RunFlowOutput.DayStarted }, step.Outputs);
    }

    // --- Фаза дня (R13) ---

    [Theory]
    [InlineData(DayPhase.Feeding, DayPhase.Inspection)]
    [InlineData(DayPhase.Inspection, DayPhase.Freedom)]
    [InlineData(DayPhase.Freedom, DayPhase.Cleaning)]
    [InlineData(DayPhase.Cleaning, DayPhase.FreeTime)]
    public void StageDay_PhaseBoundary_GoesToNextPhase(DayPhase from, DayPhase to)
    {
        var state = DayAt(from);
        var step = RunFlow.Apply(state, RunFlowInput.PhaseBoundary(to));
        Assert.True(step.Accepted);
        Assert.Equal((StageDay, to, state.Day, state.Stage),
            (step.Snapshot.State, step.Snapshot.Phase, step.Snapshot.Day, step.Snapshot.Stage));
        Assert.Equal(new[] { RunFlowOutput.PhaseChanged }, step.Outputs);
    }

    [Fact]
    public void StageDay_PhaseBoundaryOutOfOrder_IsRejected()
    {
        AssertRejected(DayAt(DayPhase.Feeding), RunFlowInput.PhaseBoundary(DayPhase.Freedom), RunFlowRejection.PhaseOutOfOrder);
        AssertRejected(DayAt(DayPhase.Feeding), RunFlowInput.PhaseBoundary(DayPhase.Feeding), RunFlowRejection.PhaseOutOfOrder);
        // Free time has no time boundary: the day ends only through sleep.
        AssertRejected(DayAt(DayPhase.FreeTime), RunFlowInput.PhaseBoundary(DayPhase.Feeding), RunFlowRejection.PhaseOutOfOrder);
    }

    // --- Сон и ночная запись (R14–R16) ---

    [Fact]
    public void StageDay_SleepAfterCleaning_GoesToNightWrite()
    {
        var step = RunFlow.Apply(DayAt(DayPhase.FreeTime), RunFlowInput.SleepAccepted());
        Assert.True(step.Accepted);
        Assert.Equal(NightWrite, step.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.NightSaveRequested }, step.Outputs);
    }

    [Theory]
    [InlineData(DayPhase.Feeding)]
    [InlineData(DayPhase.Inspection)]
    [InlineData(DayPhase.Freedom)]
    [InlineData(DayPhase.Cleaning)]
    public void StageDay_SleepBeforeCleaningEnds_IsRejected(DayPhase phase)
    {
        AssertRejected(DayAt(phase), RunFlowInput.SleepAccepted(), RunFlowRejection.SleepBeforeCleaningEnds);
    }

    [Fact]
    public void NightWrite_SaveWritten_StartsNextDayWithFeeding()
    {
        var night = Reach(NightWrite);
        var step = RunFlow.Apply(night, RunFlowInput.SaveWritten());
        Assert.True(step.Accepted);
        var s = step.Snapshot;
        Assert.Equal((StageDay, night.Day + 1, DayPhase.Feeding, night.Stage), (s.State, s.Day, s.Phase, s.Stage));
        Assert.Equal(new[] { RunFlowOutput.NightSaveConfirmed, RunFlowOutput.DayStarted }, step.Outputs);
    }

    [Fact]
    public void NightWrite_SaveFailed_KeepsDayUnconfirmedAndAllowsRetry()
    {
        var night = Reach(NightWrite);
        var step = RunFlow.Apply(night, RunFlowInput.SaveFailed());
        Assert.True(step.Accepted);
        var s = step.Snapshot;
        Assert.Equal((StageDay, night.Day, DayPhase.FreeTime), (s.State, s.Day, s.Phase));
        Assert.Equal(new[] { RunFlowOutput.NightSaveRetryAllowed }, step.Outputs);

        var retry = Apply(s, RunFlowInput.SleepAccepted());
        Assert.Equal(NightWrite, retry.State);
        var next = Apply(retry, RunFlowInput.SaveWritten());
        Assert.Equal((night.Day + 1, DayPhase.Feeding), (next.Day, next.Phase));
    }

    [Fact]
    public void SaveResults_OutsideNightWrite_AreRejected()
    {
        AssertRejected(DayAt(DayPhase.FreeTime), RunFlowInput.SaveWritten(), RunFlowRejection.NotAllowedInState);
        AssertRejected(DayAt(DayPhase.FreeTime), RunFlowInput.SaveFailed(), RunFlowRejection.NotAllowedInState);
        AssertRejected(Reach(NightWrite), RunFlowInput.SleepAccepted(), RunFlowRejection.NotAllowedInState);
    }

    // --- Голосование: развилка (R26, R28) ---

    [Fact]
    public void StageDay_AllPlayersInForkZone_StartsForkVote()
    {
        var step = RunFlow.Apply(DayAt(DayPhase.Freedom), RunFlowInput.ForkZoneGathered());
        Assert.True(step.Accepted);
        Assert.Equal(ForkVote, step.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.ForkVoteStarted }, step.Outputs);
    }

    [Fact]
    public void ForkVote_CountdownCompleted_AppliesActionAndReturnsToDay()
    {
        var vote = Reach(ForkVote);
        var step = RunFlow.Apply(vote, RunFlowInput.VoteResolved(passed: true));
        Assert.True(step.Accepted);
        Assert.Equal((StageDay, vote.Phase, vote.Day), (step.Snapshot.State, step.Snapshot.Phase, step.Snapshot.Day));
        Assert.Equal(new[] { RunFlowOutput.ForkActionApplied }, step.Outputs);
    }

    [Fact]
    public void ForkVote_TieOrAllAgainstOrLostCondition_RestoresPreviousState()
    {
        var vote = Reach(ForkVote);
        var step = RunFlow.Apply(vote, RunFlowInput.VoteResolved(passed: false));
        Assert.True(step.Accepted);
        Assert.Equal((StageDay, vote.Phase, vote.Day), (step.Snapshot.State, step.Snapshot.Phase, step.Snapshot.Day));
        Assert.Equal(new[] { RunFlowOutput.ForkVoteCancelled }, step.Outputs);
    }

    [Fact]
    public void ForkVote_PhaseBoundaryKeepsVoteOpen()
    {
        var step = RunFlow.Apply(Reach(ForkVote), RunFlowInput.PhaseBoundary(DayPhase.Cleaning));
        Assert.True(step.Accepted);
        Assert.Equal((ForkVote, DayPhase.Cleaning), (step.Snapshot.State, step.Snapshot.Phase));
    }

    // --- Переход стадии (R25) ---

    [Fact]
    public void StageTransition_ByVote_AdvancesStage()
    {
        var day = DayAt(DayPhase.Freedom);
        var step = RunFlow.Apply(day, RunFlowInput.StageTransition(byVote: true));
        Assert.True(step.Accepted);
        Assert.Equal((StageDay, day.Stage + 1, day.Day, day.Phase),
            (step.Snapshot.State, step.Snapshot.Stage, step.Snapshot.Day, step.Snapshot.Phase));
        Assert.Equal(new[] { RunFlowOutput.StageAdvanced }, step.Outputs);
    }

    [Fact]
    public void StageTransition_WithoutVoteOrByTime_IsForbiddenEverywhere()
    {
        foreach (RunFlowState state in Enum.GetValues(typeof(RunFlowState)))
        {
            if (state == SessionClosed) continue;
            var snapshot = Reach(state);
            var step = RunFlow.Apply(snapshot, RunFlowInput.StageTransition(byVote: false));
            Assert.False(step.Accepted);
            Assert.Same(snapshot, step.Snapshot);
        }
        AssertRejected(DayAt(DayPhase.Feeding), RunFlowInput.StageTransition(byVote: false),
            RunFlowRejection.StageTransitionWithoutVote);

        // A full day of time boundaries and a confirmed night never change the stage.
        var after = Apply(Apply(DayAt(DayPhase.FreeTime), RunFlowInput.SleepAccepted()), RunFlowInput.SaveWritten());
        Assert.Equal(1, after.Stage);
    }

    // --- Побег (R30) ---

    [Fact]
    public void StageDay_PigCrossedFarmBoundary_StartsEscapeAttempt()
    {
        var step = RunFlow.Apply(DayAt(DayPhase.Freedom), RunFlowInput.FarmBoundaryCrossed());
        Assert.True(step.Accepted);
        Assert.Equal(EscapeAttempt, step.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.EscapeAttemptStarted }, step.Outputs);
    }

    [Theory]
    [InlineData(EscapeAttemptOutcome.Escaped, Ending, RunFlowOutput.EndingStarted)]
    [InlineData(EscapeAttemptOutcome.Died, DeathTag, RunFlowOutput.PigDeathTagged)]
    [InlineData(EscapeAttemptOutcome.Returned, StageDay, RunFlowOutput.WarinessRaised)]
    public void EscapeAttempt_Outcome_GoesToExpectedState(EscapeAttemptOutcome outcome, RunFlowState expected,
        RunFlowOutput output)
    {
        var attempt = Reach(EscapeAttempt);
        var step = RunFlow.Apply(attempt, RunFlowInput.EscapeResolved(outcome));
        Assert.True(step.Accepted);
        Assert.Equal(expected, step.Snapshot.State);
        Assert.Equal(new[] { output }, step.Outputs);
        Assert.Equal(attempt.Day, step.Snapshot.Day);
        Assert.Equal(outcome == EscapeAttemptOutcome.Returned ? attempt.Wariness + 1 : attempt.Wariness,
            step.Snapshot.Wariness);
        if (outcome == EscapeAttemptOutcome.Returned) Assert.Equal(attempt.Phase, step.Snapshot.Phase);
    }

    [Fact]
    public void EscapeAttempt_UndefinedOutcome_Throws()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            RunFlow.Apply(Reach(EscapeAttempt), RunFlowInput.EscapeResolved((EscapeAttemptOutcome)99)));
    }

    [Fact]
    public void DeathTag_PhaseBoundariesKeepDayClockRunning()
    {
        var s = Reach(DeathTag);
        Assert.Equal(DayPhase.Freedom, s.Phase);
        var step = RunFlow.Apply(s, RunFlowInput.PhaseBoundary(DayPhase.Cleaning));
        Assert.True(step.Accepted);
        Assert.Equal((DeathTag, DayPhase.Cleaning), (step.Snapshot.State, step.Snapshot.Phase));
        step = RunFlow.Apply(step.Snapshot, RunFlowInput.DeathResolved());
        Assert.Equal((StageDay, DayPhase.Cleaning), (step.Snapshot.State, step.Snapshot.Phase));
        step = RunFlow.Apply(step.Snapshot, RunFlowInput.PhaseBoundary(DayPhase.FreeTime));
        Assert.True(step.Accepted);
        Assert.Equal((StageDay, DayPhase.FreeTime), (step.Snapshot.State, step.Snapshot.Phase));
        Assert.True(RunFlow.Apply(step.Snapshot, RunFlowInput.SleepAccepted()).Accepted);
    }

    [Fact]
    public void DeathTag_Resolved_ReturnsToStageDay()
    {
        var step = RunFlow.Apply(Reach(DeathTag), RunFlowInput.DeathResolved());
        Assert.True(step.Accepted);
        Assert.Equal(StageDay, step.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.DayResumed }, step.Outputs);
    }

    // --- Концовка и конец забега (R24, R29) ---

    [Fact]
    public void StageDay_GroupEndingAccepted_GoesToEnding()
    {
        var step = RunFlow.Apply(DayAt(DayPhase.Freedom), RunFlowInput.GroupEndingAccepted());
        Assert.True(step.Accepted);
        Assert.Equal(Ending, step.Snapshot.State);
        Assert.True(step.Snapshot.GroupEnding);
        Assert.Equal(new[] { RunFlowOutput.EndingStarted }, step.Outputs);
    }

    [Fact]
    public void Ending_Completed_GoesToRunEndedWithEscapeReason()
    {
        var step = RunFlow.Apply(Reach(Ending), RunFlowInput.EndingCompleted());
        Assert.True(step.Accepted);
        Assert.Equal(RunEnded, step.Snapshot.State);
        Assert.Equal(RunEndReason.Escaped, step.Snapshot.EndReason);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
    }

    public static IEnumerable<object[]> GameStateData() => GameStates.Select(s => new object[] { s });

    [Theory]
    [MemberData(nameof(GameStateData))]
    public void AnyGameState_AbandonRunAccepted_GoesToRunEnded(RunFlowState from)
    {
        var step = RunFlow.Apply(Reach(from), RunFlowInput.AbandonRunAccepted());
        Assert.True(step.Accepted);
        Assert.Equal(RunEnded, step.Snapshot.State);
        Assert.Equal(RunEndReason.Abandoned, step.Snapshot.EndReason);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
    }

    [Theory]
    [MemberData(nameof(GameStateData))]
    public void AnyGameState_AllPigsDeadAndPoolEmpty_GoesToRunEnded(RunFlowState from)
    {
        var step = RunFlow.Apply(Reach(from), RunFlowInput.AllPigsDeadPoolEmpty());
        Assert.True(step.Accepted);
        Assert.Equal(RunEnded, step.Snapshot.State);
        Assert.Equal(RunEndReason.AllDead, step.Snapshot.EndReason);
    }

    [Theory]
    [InlineData(Generation)]
    [InlineData(GenerationError)]
    [InlineData(RunEnded)]
    public void NonGameStates_IgnoreRunEndFacts(RunFlowState from)
    {
        AssertRejected(Reach(from), RunFlowInput.AbandonRunAccepted(), RunFlowRejection.NotAllowedInState);
        AssertRejected(Reach(from), RunFlowInput.AllPigsDeadPoolEmpty(), RunFlowRejection.NotAllowedInState);
    }

    [Fact]
    public void RunEnded_LegacyRecorded_StartsNextGenerationOrExits()
    {
        var ended = Reach(RunEnded);
        var next = RunFlow.Apply(ended, RunFlowInput.LegacyRecorded(continueLineage: true));
        Assert.True(next.Accepted);
        var s = next.Snapshot;
        Assert.Equal((Generation, ended.Generation + 1, 0, 0, false, (RunEndReason?)null),
            (s.State, s.Generation, s.Stage, s.Day, s.KillTestNotCounted, s.EndReason));
        Assert.Equal(new[] { RunFlowOutput.NewLitterStarted }, next.Outputs);

        var exit = RunFlow.Apply(ended, RunFlowInput.LegacyRecorded(continueLineage: false));
        Assert.True(exit.Accepted);
        Assert.Equal(SessionClosed, exit.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.SessionClosed }, exit.Outputs);
    }

    // --- Сессия (R22) ---

    public static IEnumerable<object[]> OpenStateData() =>
        Enum.GetValues(typeof(RunFlowState)).Cast<RunFlowState>().Where(s => s != SessionClosed)
            .Select(s => new object[] { s });

    [Theory]
    [MemberData(nameof(OpenStateData))]
    public void AnyState_HostExit_GoesToSessionClosed(RunFlowState from)
    {
        var step = RunFlow.Apply(Reach(from), RunFlowInput.HostExited());
        Assert.True(step.Accepted);
        Assert.Equal(SessionClosed, step.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.SessionClosed }, step.Outputs);
    }

    [Fact]
    public void SessionClosed_IsTerminal()
    {
        var closed = Reach(SessionClosed);
        foreach (var input in AllInputs())
            AssertRejected(closed, input, RunFlowRejection.Terminal);
    }

    // --- Отклонения и чистота ---

    [Fact]
    public void RejectedInput_LeavesStateUntouched()
    {
        AssertRejected(RunFlow.Start(), RunFlowInput.PrologueCompleted(), RunFlowRejection.NotAllowedInState);
        AssertRejected(Reach(Prologue), RunFlowInput.FarmBoundaryCrossed(), RunFlowRejection.NotAllowedInState);
        AssertRejected(Reach(NightWrite), RunFlowInput.FarmBoundaryCrossed(), RunFlowRejection.NotAllowedInState);
        AssertRejected(Reach(EscapeAttempt), RunFlowInput.FarmBoundaryCrossed(), RunFlowRejection.NotAllowedInState);
        AssertRejected(Reach(StageDay), RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Escaped),
            RunFlowRejection.NotAllowedInState);
    }

    [Fact]
    public void Apply_DoesNotMutateInputSnapshot()
    {
        var day = DayAt(DayPhase.FreeTime);
        byte[] before = day.Serialize();
        RunFlow.Apply(day, RunFlowInput.SleepAccepted());
        Assert.Equal(before, day.Serialize());
        Assert.Equal(StageDay, day.State);
        Assert.Throws<ArgumentNullException>(() => RunFlow.Apply(null!, RunFlowInput.HostExited()));
    }

    // --- Детерминизм ---

    private static IEnumerable<RunFlowInput> AllInputs()
    {
        yield return RunFlowInput.LayoutAccepted();
        yield return RunFlowInput.LayoutRejectedAll();
        yield return RunFlowInput.ReserveWithoutCountermeasure();
        yield return RunFlowInput.PrologueCompleted();
        foreach (DayPhase phase in Enum.GetValues(typeof(DayPhase))) yield return RunFlowInput.PhaseBoundary(phase);
        yield return RunFlowInput.SleepAccepted();
        yield return RunFlowInput.SaveWritten();
        yield return RunFlowInput.SaveFailed();
        yield return RunFlowInput.ForkZoneGathered();
        yield return RunFlowInput.VoteResolved(true);
        yield return RunFlowInput.VoteResolved(false);
        yield return RunFlowInput.StageTransition(true);
        yield return RunFlowInput.StageTransition(false);
        yield return RunFlowInput.FarmBoundaryCrossed();
        yield return RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Escaped);
        yield return RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Returned);
        yield return RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Died);
        yield return RunFlowInput.DeathResolved();
        yield return RunFlowInput.GroupEndingAccepted();
        yield return RunFlowInput.EndingCompleted();
        yield return RunFlowInput.AbandonRunAccepted();
        yield return RunFlowInput.AllPigsDeadPoolEmpty();
        yield return RunFlowInput.LegacyRecorded(true);
        yield return RunFlowInput.LegacyRecorded(false);
    }

    private static (List<RunFlowState> States, List<ulong> Hashes) Play(IReadOnlyList<RunFlowInput> inputs)
    {
        var state = RunFlow.Start();
        var states = new List<RunFlowState> { state.State };
        var hashes = new List<ulong> { state.ComputeHash() };
        foreach (var input in inputs)
        {
            state = RunFlow.Apply(state, input).Snapshot;
            states.Add(state.State);
            hashes.Add(state.ComputeHash());
        }
        return (states, hashes);
    }

    [Fact]
    public void SameInputSequence_GivesSameStatesAndStableHash_TenTimes()
    {
        var pool = AllInputs().ToArray();
        var rng = new Pcg32(20261213UL, 707UL);
        var inputs = new List<RunFlowInput>
        {
            RunFlowInput.ReserveWithoutCountermeasure(), RunFlowInput.PrologueCompleted(),
            RunFlowInput.PhaseBoundary(DayPhase.Inspection), RunFlowInput.PhaseBoundary(DayPhase.Freedom),
            RunFlowInput.FarmBoundaryCrossed(), RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Returned),
            RunFlowInput.PhaseBoundary(DayPhase.Cleaning), RunFlowInput.PhaseBoundary(DayPhase.FreeTime),
            RunFlowInput.SleepAccepted(), RunFlowInput.SaveFailed(), RunFlowInput.SleepAccepted(),
            RunFlowInput.SaveWritten(),
        };
        for (int i = 0; i < 400; i++) inputs.Add(pool[rng.NextInt(pool.Length)]);

        var reference = Play(inputs);
        Assert.Contains(NightWrite, reference.States);
        for (int run = 0; run < 10; run++)
        {
            var again = Play(inputs);
            Assert.Equal(reference.States, again.States);
            Assert.Equal(reference.Hashes, again.Hashes);
        }
    }

    [Fact]
    public void Hash_DependsOnSerializedStateOnly()
    {
        var a = DayAt(DayPhase.Freedom);
        var b = DayAt(DayPhase.Freedom);
        Assert.NotSame(a, b);
        Assert.Equal(a.Serialize(), b.Serialize());
        Assert.Equal(a.ComputeHash(), b.ComputeHash());
        Assert.Equal(StableHash.Fnv1a64(a.Serialize()), a.ComputeHash());
        Assert.NotEqual(a.ComputeHash(), DayAt(DayPhase.Cleaning).ComputeHash());
        Assert.NotEqual(Reach(Prologue).ComputeHash(),
            Run(RunFlowInput.ReserveWithoutCountermeasure()).ComputeHash());
    }
}
