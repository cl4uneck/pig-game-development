using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;
using static Sim.Core.RunFlowState;

namespace Sim.Core.Tests;

/// <summary>
/// Table test of "Забег (хост)" (killtest-spec section 4): one row per allowed transition, both forbidden rows,
/// and a state x event matrix proving that anything outside the table leaves the snapshot hash unchanged.
/// Rows already covered one by one in RunFlowTests are exercised here only through the table shape.
/// </summary>
public class RunFlowStateTableTests
{
    private const long SleepAllowedTick = 15300; // End of Cleaning in the default DayPhaseClock.

    private static readonly RunFlowState[] GameStates =
        { Prologue, StageDay, NightWrite, ForkVote, EscapeAttempt, Ending, DeathTag };

    // --- Fixtures ---

    private static RunFlowSnapshot Apply(RunFlowSnapshot state, RunFlowInput input)
    {
        var step = RunFlow.Apply(state, input);
        Assert.True(step.Accepted, $"{input.Kind} rejected in {state.State}: {step.Rejection}");
        return step.Snapshot;
    }

    private static RunFlowSnapshot Day(DayPhase phase)
    {
        var s = Apply(Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()), RunFlowInput.PrologueCompleted());
        for (var p = DayPhase.Inspection; p <= phase; p++) s = Apply(s, RunFlowInput.PhaseBoundary(p));
        return s;
    }

    private static RunFlowSnapshot Reach(RunFlowState target) => target switch
    {
        Generation => RunFlow.Start(),
        GenerationError => Apply(RunFlow.Start(), RunFlowInput.LayoutRejectedAll()),
        Prologue => Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()),
        StageDay => Day(DayPhase.Feeding),
        NightWrite => Apply(Day(DayPhase.FreeTime), RunFlowInput.SleepAccepted()),
        ForkVote => Apply(Day(DayPhase.Freedom), RunFlowInput.ForkZoneGathered()),
        EscapeAttempt => Apply(Day(DayPhase.Freedom), RunFlowInput.FarmBoundaryCrossed()),
        Ending => Apply(Reach(EscapeAttempt), RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Escaped)),
        DeathTag => Apply(Reach(EscapeAttempt), RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Died)),
        RunEnded => Apply(Reach(StageDay), RunFlowInput.AbandonRunAccepted()),
        SessionClosed => Apply(Reach(StageDay), RunFlowInput.HostExited()),
        _ => throw new ArgumentOutOfRangeException(nameof(target)),
    };

    private static void AssertStep(RunFlowSnapshot from, RunFlowInput input, RunFlowState to,
        params RunFlowOutput[] outputs)
    {
        var step = RunFlow.Apply(from, input);
        Assert.True(step.Accepted, $"{input.Kind} rejected in {from.State}: {step.Rejection}");
        Assert.Equal(to, step.Snapshot.State);
        Assert.Equal(outputs, step.Outputs);
    }

    private static void AssertNoChange(RunFlowSnapshot from, RunFlowInput input, RunFlowRejection? reason = null)
    {
        ulong hash = from.ComputeHash();
        var step = RunFlow.Apply(from, input);
        Assert.False(step.Accepted, $"{input.Kind} accepted in {from.State}");
        if (reason.HasValue) Assert.Equal(reason.Value, step.Rejection);
        Assert.Same(from, step.Snapshot);
        Assert.Equal(hash, step.Snapshot.ComputeHash());
        Assert.Empty(step.Outputs);
    }

    // --- Allowed rows ---

    [Fact]
    public void Row_GenerationPassedL1_GoesToPrologue() =>
        AssertStep(Reach(Generation), RunFlowInput.LayoutAccepted(), Prologue, RunFlowOutput.PrologueStarted);

    [Fact]
    public void Row_GenerationRejectedAllCandidates_GoesToGenerationError() =>
        AssertStep(Reach(Generation), RunFlowInput.LayoutRejectedAll(), GenerationError,
            RunFlowOutput.GenerationFailed);

    [Fact]
    public void Row_GenerationReserveG2_GoesToPrologueMarkedNotCounted()
    {
        var step = RunFlow.Apply(Reach(Generation), RunFlowInput.ReserveWithoutCountermeasure());
        Assert.True(step.Accepted);
        Assert.Equal(Prologue, step.Snapshot.State);
        Assert.True(step.Snapshot.KillTestNotCounted);
        Assert.Equal(new[] { RunFlowOutput.KillTestNotCounted, RunFlowOutput.PrologueStarted }, step.Outputs);

        // The mark survives into the first day.
        var day = Apply(step.Snapshot, RunFlowInput.PrologueCompleted());
        Assert.True(day.KillTestNotCounted);
    }

    [Fact]
    public void Row_PrologueCompleted_StartsStageOneDayOne()
    {
        var step = RunFlow.Apply(Reach(Prologue), RunFlowInput.PrologueCompleted());
        Assert.True(step.Accepted);
        Assert.Equal(StageDay, step.Snapshot.State);
        Assert.Equal((1, 1, DayPhase.Feeding), (step.Snapshot.Stage, step.Snapshot.Day, step.Snapshot.Phase));
        Assert.Equal(new[] { RunFlowOutput.DayStarted }, step.Outputs);
    }

    [Theory]
    [InlineData(DayPhase.Feeding, DayPhase.Inspection)]
    [InlineData(DayPhase.Inspection, DayPhase.Freedom)]
    [InlineData(DayPhase.Freedom, DayPhase.Cleaning)]
    [InlineData(DayPhase.Cleaning, DayPhase.FreeTime)]
    public void Row_PhaseBoundary_GoesToNextPhase(DayPhase from, DayPhase next)
    {
        var step = RunFlow.Apply(Day(from), RunFlowInput.PhaseBoundary(next));
        Assert.True(step.Accepted);
        Assert.Equal(StageDay, step.Snapshot.State);
        Assert.Equal(next, step.Snapshot.Phase);
        Assert.Equal(new[] { RunFlowOutput.PhaseChanged }, step.Outputs);
    }

    [Fact]
    public void Row_SleepAfterCleaning_SoloGoesToNightWriteAndSaveWrittenStartsNextDay()
    {
        var night = new NightSaveTransition(1, isCoop: false);
        Assert.True(night.TrySleep(SleepAllowedTick, new[] { 50.0 }));

        var free = Day(DayPhase.FreeTime);
        var writing = RunFlow.Apply(free, RunFlowInput.SleepAccepted());
        Assert.True(writing.Accepted);
        Assert.Equal(NightWrite, writing.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.NightSaveRequested }, writing.Outputs);

        Assert.True(night.CompleteWrite(night.Pending!.Attempt, true));
        var morning = RunFlow.Apply(writing.Snapshot, RunFlowInput.SaveWritten());
        Assert.True(morning.Accepted);
        Assert.Equal(StageDay, morning.Snapshot.State);
        Assert.Equal(free.Day + 1, morning.Snapshot.Day);
        Assert.Equal(night.Day, morning.Snapshot.Day);
        Assert.Equal(DayPhase.Feeding, morning.Snapshot.Phase);
        Assert.Equal(new[] { RunFlowOutput.NightSaveConfirmed, RunFlowOutput.DayStarted }, morning.Outputs);
    }

    [Fact]
    public void Row_SleepAfterCleaning_CoopNeedsPassedSleepVote()
    {
        // Coop "лечь" is gated by the sleep vote inside NightSaveTransition before RunFlow sees SleepAccepted.
        var night = new NightSaveTransition(1, isCoop: true);
        Assert.False(night.TrySleep(SleepAllowedTick, new[] { 50.0 }));
        Assert.Null(night.Pending);
    }

    [Fact]
    public void Row_NightWriteFailure_ReturnsToDayWithoutConfirmingAndAllowsRetry()
    {
        var night = new NightSaveTransition(1, isCoop: false);
        Assert.True(night.TrySleep(SleepAllowedTick, new[] { 50.0 }));
        var free = Day(DayPhase.FreeTime);
        var writing = Apply(free, RunFlowInput.SleepAccepted());

        Assert.True(night.CompleteWrite(night.Pending!.Attempt, false));
        var failed = RunFlow.Apply(writing, RunFlowInput.SaveFailed());
        Assert.True(failed.Accepted);
        Assert.Equal(StageDay, failed.Snapshot.State);
        Assert.Equal(free.Day, failed.Snapshot.Day);
        Assert.Equal(free.Phase, failed.Snapshot.Phase);
        Assert.Equal(night.Day, failed.Snapshot.Day);
        Assert.Null(night.Confirmed);
        Assert.Equal(new[] { RunFlowOutput.NightSaveRetryAllowed }, failed.Outputs);

        // Retry: sleeping again is possible and a successful write then confirms the transition.
        Assert.True(night.TrySleep(SleepAllowedTick, new[] { 50.0 }));
        var retry = Apply(failed.Snapshot, RunFlowInput.SleepAccepted());
        Assert.Equal(NightWrite, retry.State);
        Assert.True(night.CompleteWrite(night.Pending!.Attempt, true));
        var morning = Apply(retry, RunFlowInput.SaveWritten());
        Assert.Equal(free.Day + 1, morning.Day);
    }

    [Fact]
    public void Row_AllActivePlayersInForkZone_StartsVote()
    {
        var day = Day(DayPhase.Freedom);
        AssertStep(day, RunFlowInput.ForkZoneGathered(), ForkVote, RunFlowOutput.ForkVoteStarted);
    }

    [Theory]
    [InlineData(true, RunFlowOutput.ForkActionApplied)]
    [InlineData(false, RunFlowOutput.ForkVoteCancelled)]
    public void Row_VoteCountdownEnds_AppliesActionOrKeepsPreviousState(bool passed, RunFlowOutput output)
    {
        var day = Day(DayPhase.Freedom);
        var vote = Reach(ForkVote);
        var step = RunFlow.Apply(vote, RunFlowInput.VoteResolved(passed));
        Assert.True(step.Accepted);
        Assert.Equal(StageDay, step.Snapshot.State);
        Assert.Equal(new[] { output }, step.Outputs);
        // Same day, phase and stage as before the vote: a tie, "no" votes or a lost condition change nothing.
        Assert.Equal((day.Stage, day.Day, day.Phase), (step.Snapshot.Stage, step.Snapshot.Day, step.Snapshot.Phase));
        Assert.Equal(day.Wariness, step.Snapshot.Wariness);
    }

    [Theory]
    [InlineData(1UL, EscapeAttemptOutcome.Died, DeathTag, RunFlowOutput.PigDeathTagged, 0)]
    [InlineData(2UL, EscapeAttemptOutcome.Escaped, Ending, RunFlowOutput.EndingStarted, 0)]
    [InlineData(4UL, EscapeAttemptOutcome.Returned, StageDay, RunFlowOutput.WarinessRaised, 1)]
    public void Row_FarmBoundaryCrossed_EscapeAttemptHasThreeOutcomes(ulong seed, EscapeAttemptOutcome outcome,
        RunFlowState to, RunFlowOutput output, int wariness)
    {
        var day = Day(DayPhase.Freedom);
        var result = new EscapeAttemptCommit(new RngStreams(seed)).Commit(day, attemptId: 1);

        Assert.Equal(outcome, result.Attempt?.Outcome);
        var boundary = Assert.IsType<RunFlowStep>(result.BoundaryStep);
        Assert.Equal(EscapeAttempt, boundary.Snapshot.State);
        var resolution = Assert.IsType<RunFlowStep>(result.ResolutionStep);
        Assert.Equal(new[] { output }, resolution.Outputs);
        Assert.Equal(to, result.Snapshot.State);
        Assert.Equal(wariness, result.Snapshot.Wariness);
    }

    [Fact]
    public void Row_EndingFromEscape_EndsRunWithTag()
    {
        var step = RunFlow.Apply(Reach(Ending), RunFlowInput.EndingCompleted());
        Assert.True(step.Accepted);
        Assert.Equal(RunEnded, step.Snapshot.State);
        Assert.Equal(RunEndReason.Escaped, step.Snapshot.EndReason);
        Assert.False(step.Snapshot.GroupEnding);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
    }

    [Fact]
    public void Row_AcceptedGroupEnding_GoesToEndingThenEndsRun()
    {
        var ending = RunFlow.Apply(Day(DayPhase.Freedom), RunFlowInput.GroupEndingAccepted());
        Assert.True(ending.Accepted);
        Assert.Equal(Ending, ending.Snapshot.State);
        Assert.True(ending.Snapshot.GroupEnding);
        Assert.Equal(new[] { RunFlowOutput.EndingStarted }, ending.Outputs);
        AssertStep(ending.Snapshot, RunFlowInput.EndingCompleted(), RunEnded,
            RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested);
    }

    [Theory]
    [MemberData(nameof(GameStateNames))]
    public void Row_AbandonRun_EndsRunFromEveryGameState(RunFlowState state)
    {
        var step = RunFlow.Apply(Reach(state), RunFlowInput.AbandonRunAccepted());
        Assert.True(step.Accepted);
        Assert.Equal(RunEnded, step.Snapshot.State);
        Assert.Equal(RunEndReason.Abandoned, step.Snapshot.EndReason);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
    }

    [Theory]
    [MemberData(nameof(GameStateNames))]
    public void Row_EmptyPoolAllPigsDead_EndsRunFromEveryGameState(RunFlowState state)
    {
        var step = RunFlow.Apply(Reach(state), RunFlowInput.AllPigsDeadPoolEmpty());
        Assert.True(step.Accepted);
        Assert.Equal(RunEnded, step.Snapshot.State);
        Assert.Equal(RunEndReason.AllDead, step.Snapshot.EndReason);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
    }

    [Fact]
    public void Row_LegacyRecorded_StartsNextLitterOrLeaves()
    {
        var ended = Reach(RunEnded);
        var litter = RunFlow.Apply(ended, RunFlowInput.LegacyRecorded(true));
        Assert.True(litter.Accepted);
        Assert.Equal(Generation, litter.Snapshot.State);
        Assert.Equal(ended.Generation + 1, litter.Snapshot.Generation);
        Assert.Equal(new[] { RunFlowOutput.NewLitterStarted }, litter.Outputs);

        AssertStep(ended, RunFlowInput.LegacyRecorded(false), SessionClosed, RunFlowOutput.SessionClosed);
    }

    [Theory]
    [MemberData(nameof(OpenStateNames))]
    public void Row_HostExit_ClosesSessionFromAnyOpenState(RunFlowState state) =>
        AssertStep(Reach(state), RunFlowInput.HostExited(), SessionClosed, RunFlowOutput.SessionClosed);

    // --- Forbidden rows ---

    [Theory]
    [InlineData(DayPhase.Feeding)]
    [InlineData(DayPhase.Inspection)]
    [InlineData(DayPhase.Freedom)]
    [InlineData(DayPhase.Cleaning)]
    public void Forbidden_SleepBeforeCleaningEnds_IsRejectedWithoutChange(DayPhase phase)
    {
        AssertNoChange(Day(phase), RunFlowInput.SleepAccepted(), RunFlowRejection.SleepBeforeCleaningEnds);

        // The producer side agrees: no write is requested before the end of cleaning.
        var night = new NightSaveTransition(1, isCoop: false);
        Assert.False(night.TrySleep(SleepAllowedTick - 1, new[] { 50.0 }));
        Assert.Null(night.Pending);
    }

    [Fact]
    public void Forbidden_StageTransitionWithoutVote_IsRejectedWithoutChangeInEveryOpenState()
    {
        foreach (var state in Enum.GetValues<RunFlowState>().Where(s => s != SessionClosed))
            AssertNoChange(Reach(state), RunFlowInput.StageTransition(false),
                RunFlowRejection.StageTransitionWithoutVote);
    }

    [Fact]
    public void StageTransitionByVote_AdvancesStageOnlyInStageDay()
    {
        var day = Reach(StageDay);
        var step = RunFlow.Apply(day, RunFlowInput.StageTransition(true));
        Assert.True(step.Accepted);
        Assert.Equal(day.Stage + 1, step.Snapshot.Stage);
        Assert.Equal(new[] { RunFlowOutput.StageAdvanced }, step.Outputs);

        foreach (var state in Enum.GetValues<RunFlowState>().Where(s => s != StageDay))
            AssertNoChange(Reach(state), RunFlowInput.StageTransition(true));
    }

    // --- Everything outside the table ---

    private static readonly RunFlowInputKind[] AllKinds = Enum.GetValues<RunFlowInputKind>();

    private static IEnumerable<RunFlowInput> Variants(RunFlowSnapshot s, RunFlowInputKind kind)
    {
        switch (kind)
        {
            case RunFlowInputKind.PhaseBoundary:
                // The valid next phase; free time has no boundary, so any phase is out of order there.
                yield return RunFlowInput.PhaseBoundary(s.Phase == DayPhase.FreeTime ? DayPhase.Feeding : s.Phase + 1);
                break;
            case RunFlowInputKind.VoteResolved:
                yield return RunFlowInput.VoteResolved(true);
                yield return RunFlowInput.VoteResolved(false);
                break;
            case RunFlowInputKind.StageTransition:
                yield return RunFlowInput.StageTransition(true);
                break;
            case RunFlowInputKind.EscapeResolved:
                foreach (var o in Enum.GetValues<EscapeAttemptOutcome>()) yield return RunFlowInput.EscapeResolved(o);
                break;
            case RunFlowInputKind.LegacyRecorded:
                yield return RunFlowInput.LegacyRecorded(true);
                yield return RunFlowInput.LegacyRecorded(false);
                break;
            default:
                yield return Make(kind);
                break;
        }
    }

    private static RunFlowInput Make(RunFlowInputKind kind) => kind switch
    {
        RunFlowInputKind.LayoutAccepted => RunFlowInput.LayoutAccepted(),
        RunFlowInputKind.LayoutRejectedAll => RunFlowInput.LayoutRejectedAll(),
        RunFlowInputKind.ReserveWithoutCountermeasure => RunFlowInput.ReserveWithoutCountermeasure(),
        RunFlowInputKind.PrologueCompleted => RunFlowInput.PrologueCompleted(),
        RunFlowInputKind.SleepAccepted => RunFlowInput.SleepAccepted(),
        RunFlowInputKind.SaveWritten => RunFlowInput.SaveWritten(),
        RunFlowInputKind.SaveFailed => RunFlowInput.SaveFailed(),
        RunFlowInputKind.ForkZoneGathered => RunFlowInput.ForkZoneGathered(),
        RunFlowInputKind.FarmBoundaryCrossed => RunFlowInput.FarmBoundaryCrossed(),
        RunFlowInputKind.DeathResolved => RunFlowInput.DeathResolved(),
        RunFlowInputKind.GroupEndingAccepted => RunFlowInput.GroupEndingAccepted(),
        RunFlowInputKind.EndingCompleted => RunFlowInput.EndingCompleted(),
        RunFlowInputKind.AbandonRunAccepted => RunFlowInput.AbandonRunAccepted(),
        RunFlowInputKind.AllPigsDeadPoolEmpty => RunFlowInput.AllPigsDeadPoolEmpty(),
        RunFlowInputKind.HostExited => RunFlowInput.HostExited(),
        _ => throw new ArgumentOutOfRangeException(nameof(kind)),
    };

    private static readonly RunFlowInputKind[] GlobalEnd =
        { RunFlowInputKind.AbandonRunAccepted, RunFlowInputKind.AllPigsDeadPoolEmpty, RunFlowInputKind.HostExited };

    private static RunFlowInputKind[] With(params RunFlowInputKind[] own) => own.Concat(GlobalEnd).ToArray();

    /// <summary>Fixture name, fixture, and the event kinds the table allows from it (written from the spec).</summary>
    public static IEnumerable<object[]> Matrix()
    {
        var host = new[] { RunFlowInputKind.HostExited };
        var day = With(RunFlowInputKind.PhaseBoundary, RunFlowInputKind.ForkZoneGathered,
            RunFlowInputKind.FarmBoundaryCrossed, RunFlowInputKind.GroupEndingAccepted,
            RunFlowInputKind.StageTransition);
        yield return Row("Generation", Reach(Generation), host.Concat(new[]
        {
            RunFlowInputKind.LayoutAccepted, RunFlowInputKind.LayoutRejectedAll,
            RunFlowInputKind.ReserveWithoutCountermeasure
        }));
        yield return Row("GenerationError", Reach(GenerationError), host);
        yield return Row("Prologue", Reach(Prologue), With(RunFlowInputKind.PrologueCompleted));
        yield return Row("StageDay/Feeding", Day(DayPhase.Feeding), day);
        // Free time: no time boundary, and lying down is now allowed.
        yield return Row("StageDay/FreeTime", Day(DayPhase.FreeTime),
            day.Where(k => k != RunFlowInputKind.PhaseBoundary).Concat(new[] { RunFlowInputKind.SleepAccepted }));
        yield return Row("NightWrite", Reach(NightWrite), With(RunFlowInputKind.SaveWritten, RunFlowInputKind.SaveFailed));
        yield return Row("ForkVote", Reach(ForkVote), With(RunFlowInputKind.VoteResolved, RunFlowInputKind.PhaseBoundary));
        yield return Row("EscapeAttempt", Reach(EscapeAttempt), With(RunFlowInputKind.EscapeResolved));
        yield return Row("Ending", Reach(Ending), With(RunFlowInputKind.EndingCompleted));
        yield return Row("DeathTag", Reach(DeathTag), With(RunFlowInputKind.DeathResolved, RunFlowInputKind.PhaseBoundary));
        yield return Row("RunEnded", Reach(RunEnded), host.Concat(new[] { RunFlowInputKind.LegacyRecorded }));
        yield return Row("SessionClosed", Reach(SessionClosed), Array.Empty<RunFlowInputKind>());
    }

    private static object[] Row(string name, RunFlowSnapshot s, IEnumerable<RunFlowInputKind> allowed) =>
        new object[] { name, s, allowed.ToArray() };

    [Theory]
    [MemberData(nameof(Matrix))]
    public void StateEventMatrix_OnlyTableRowsChangeState(string name, RunFlowSnapshot state,
        RunFlowInputKind[] allowed)
    {
        foreach (var kind in AllKinds)
        {
            foreach (var input in Variants(state, kind))
            {
                if (allowed.Contains(kind))
                {
                    var step = RunFlow.Apply(state, input);
                    Assert.True(step.Accepted, $"{name}: {kind} must be accepted but got {step.Rejection}");
                }
                else
                {
                    AssertNoChange(state, input);
                }
            }
        }
    }

    public static IEnumerable<object[]> GameStateNames() => GameStates.Select(s => new object[] { s });

    public static IEnumerable<object[]> OpenStateNames() =>
        Enum.GetValues<RunFlowState>().Where(s => s != SessionClosed).Select(s => new object[] { s });
}
