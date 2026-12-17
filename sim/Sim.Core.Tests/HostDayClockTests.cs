using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class HostDayClockTests
{
    private static DayPhaseClock CanonicalClock() =>
        new DayPhaseClock(90 * SimTick.Hz, 90 * SimTick.Hz, 240 * SimTick.Hz, 90 * SimTick.Hz);

    private static RunFlowSnapshot DayOne()
    {
        var s = RunFlow.Start();
        s = RunFlow.Apply(s, RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(s, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    private static RunFlowSnapshot PrologueState()
    {
        var s = RunFlow.Start();
        return RunFlow.Apply(s, RunFlowInput.LayoutAccepted()).Snapshot;
    }

    [Fact]
    public void ElapsedDayTicks_TrackedSeparatelyFromTotalSimTicks_AcrossPrologueAndDays()
    {
        var simTick = new SimTick(start: 100);
        var vote = new CoopVoteSession(simTick.Current);
        var clock = new HostDayClock(CanonicalClock(), simTick, PrologueState(), vote);

        // During Prologue, total sim ticks advance while day ticks stay at 0.
        var preDay = clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 250);
        Assert.Equal(250, preDay.AdvancedTicks);
        Assert.Equal(350, clock.TotalTicks);
        Assert.Equal(0, clock.ElapsedDayTicks);
        Assert.Empty(preDay.Edges);
        Assert.Empty(preDay.FlowSteps);

        // Completing prologue enters StageDay day 1 at 0 day ticks while preserving TotalTicks.
        var startDay = clock.Apply(RunFlowInput.PrologueCompleted());
        Assert.True(startDay.Accepted);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Equal(1, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(2700L, clock.TicksUntilNextBoundary);
        Assert.False(clock.CanSleep);
        Assert.Equal(350, clock.TotalTicks);
        Assert.Equal(0, clock.ElapsedDayTicks);

        // Advance to 1 tick before FreeTime (15299 day ticks).
        var almost = clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 15299);
        Assert.Equal(350 + 15299, clock.TotalTicks);
        Assert.Equal(15299, clock.ElapsedDayTicks);
        Assert.Equal(DayPhase.Cleaning, almost.Phase);
        Assert.Equal(1L, almost.TicksUntilNextBoundary);
        Assert.False(almost.CanSleep);

        // Exact boundary at 15300 opens FreeTime and sleep.
        var boundary = clock.Step(PlayMode.Solo, overlayOpen: false);
        Assert.Equal(350 + 15300, clock.TotalTicks);
        Assert.Equal(15300, clock.ElapsedDayTicks);
        Assert.Equal(DayPhase.FreeTime, boundary.Phase);
        Assert.Null(boundary.TicksUntilNextBoundary);
        Assert.True(boundary.CanSleep);
        var edge = Assert.Single(boundary.Edges);
        Assert.Equal(new DayPhaseEdge(15300, DayPhase.Cleaning, DayPhase.FreeTime), edge);
    }

    [Fact]
    public void CustomDayPhaseClockDurations_AreUsedDirectly()
    {
        var custom = new DayPhaseClock(10, 20, 30, 40);
        var clock = new HostDayClock(custom, initialFlow: DayOne());

        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(10L, clock.TicksUntilNextBoundary);
        Assert.False(clock.CanSleep);

        var r1 = clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 10);
        Assert.Equal(DayPhase.Inspection, r1.Phase);
        Assert.Equal(20L, r1.TicksUntilNextBoundary);
        Assert.False(r1.CanSleep);

        var r2 = clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 25); // 35 total -> Freedom (30..60)
        Assert.Equal(DayPhase.Freedom, r2.Phase);
        Assert.Equal(25L, r2.TicksUntilNextBoundary);
        Assert.False(r2.CanSleep);

        var r3 = clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 65); // 100 total -> FreeTime
        Assert.Equal(DayPhase.FreeTime, r3.Phase);
        Assert.Null(r3.TicksUntilNextBoundary);
        Assert.True(r3.CanSleep);
    }

    [Fact]
    public void StageDayAndForkVote_PassCrossedBoundariesInOrderAndUpdatePhase()
    {
        var schedule = new DayPhaseClock(10, 15, 25, 30);
        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        var clock = new HostDayClock(schedule, initialFlow: DayOne(), voteSession: vote);

        // Advance into Inspection (at day tick 12, remaining 13 until Freedom at 25).
        clock.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 12);
        Assert.Equal(DayPhase.Inspection, clock.Flow.Phase);

        // Enter ForkVote and start an IrreversibleFork vote; step across Freedom (25) and Cleaning (50).
        Assert.True(clock.Apply(RunFlowInput.ForkZoneGathered()).Accepted);
        Assert.Equal(RunFlowState.ForkVote, clock.Flow.State);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, "fork.m3.feed_yard")));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        Assert.True(vote.CastVote(1, VoteChoice.Yes));

        var forkStep = clock.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 40); // day ticks 12 -> 52
        Assert.Equal(RunFlowState.ForkVote, clock.Flow.State);
        Assert.Equal(DayPhase.Cleaning, clock.Flow.Phase);
        Assert.Equal(DayPhase.Cleaning, forkStep.Phase);
        Assert.Equal(28L, forkStep.TicksUntilNextBoundary);
        Assert.False(forkStep.CanSleep);
        Assert.Equal(
            new[]
            {
                new DayPhaseEdge(25, DayPhase.Inspection, DayPhase.Freedom),
                new DayPhaseEdge(50, DayPhase.Freedom, DayPhase.Cleaning),
            },
            forkStep.Edges);
        Assert.All(forkStep.FlowSteps, st => Assert.True(st.Accepted));

        // Vote timers ran during ForkVote too (40 < 90 unanimous ticks, so still active with 50 remaining).
        Assert.NotNull(forkStep.VoteSnapshot);
        Assert.Equal(VoteStatus.Active, forkStep.VoteSnapshot!.Value.Status);
        Assert.Equal(50, forkStep.VoteSnapshot.Value.RemainingCountdownTicks);

        // Resolving the fork returns to StageDay at the updated phase (Cleaning).
        Assert.True(clock.Apply(RunFlowInput.VoteResolved(passed: true)).Accepted);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Equal(DayPhase.Cleaning, clock.Flow.Phase);
    }

    [Fact]
    public void DeathTag_KeepsDayClockAndVoteTimersRunning()
    {
        var schedule = new DayPhaseClock(10, 10, 10, 10);
        var clock = new HostDayClock(schedule, initialFlow: DayOne());

        clock.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 25); // Freedom
        Assert.True(clock.Apply(RunFlowInput.FarmBoundaryCrossed()).Accepted);
        Assert.True(clock.Apply(RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Died)).Accepted);
        Assert.Equal(RunFlowState.DeathTag, clock.Flow.State);

        var deathStep = clock.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 20); // 25 -> 45 (FreeTime)
        Assert.Equal(RunFlowState.DeathTag, clock.Flow.State);
        Assert.Equal(DayPhase.FreeTime, clock.Flow.Phase);
        Assert.True(deathStep.CanSleep);
        Assert.Equal(2, deathStep.Edges.Count);
    }

    [Fact]
    public void SoloPause_FreezesSimTickDayTicksAndVoteTimers_AndDoesNotCatchUpOnUnpause()
    {
        var schedule = new DayPhaseClock(100, 100, 100, 100);
        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        var clock = new HostDayClock(schedule, initialFlow: DayOne(), voteSession: vote);

        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.AbandonRun, "run.abort")));
        Assert.True(vote.CastVote(0, VoteChoice.Yes)); // Unanimous 90 ticks

        // Advance 10 unpaused ticks.
        var activeStep = clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 10);
        Assert.Equal(10, activeStep.TotalTicks);
        Assert.Equal(10, activeStep.ElapsedDayTicks);
        Assert.Equal(80, activeStep.VoteSnapshot!.Value.RemainingCountdownTicks);

        // Pause in solo for many steps (single and multi-tick): nothing moves.
        for (int i = 0; i < 50; i++)
        {
            var paused = clock.Step(PlayMode.Solo, overlayOpen: true);
            Assert.False(paused.PauseDecision.ShouldAdvanceTick);
            Assert.True(paused.PauseDecision.OverlayVisible);
            Assert.False(paused.PauseDecision.OverlayCountsAsVote);
            Assert.Equal(0, paused.AdvancedTicks);
            Assert.Equal(10, paused.TotalTicks);
            Assert.Equal(10, paused.ElapsedDayTicks);
            Assert.Empty(paused.Edges);
            Assert.Equal(80, paused.VoteSnapshot!.Value.RemainingCountdownTicks);
        }

        var batchPaused = clock.Step(PlayMode.Solo, overlayOpen: true, ticks: 500);
        Assert.Equal(0, batchPaused.AdvancedTicks);
        Assert.Equal(10, clock.TotalTicks);
        Assert.Equal(10, clock.ElapsedDayTicks);
        Assert.Equal(80, vote.GetSnapshot().RemainingCountdownTicks);

        // Unpause: advances strictly 1 tick per Step, never catching up the 550 skipped ticks.
        var resumed = clock.Step(PlayMode.Solo, overlayOpen: false);
        Assert.True(resumed.PauseDecision.ShouldAdvanceTick);
        Assert.Equal(1, resumed.AdvancedTicks);
        Assert.Equal(11, clock.TotalTicks);
        Assert.Equal(11, clock.ElapsedDayTicks);
        Assert.Equal(79, resumed.VoteSnapshot!.Value.RemainingCountdownTicks);
        Assert.Equal(VoteStatus.Active, resumed.VoteSnapshot.Value.Status);
    }

    [Theory]
    [InlineData(PlayMode.OnlineHost)]
    [InlineData(PlayMode.OnlineGuest)]
    public void OnlineWithOpenOverlay_KeepsAdvancingTimeAndVoteTimers_WithoutCastingVote(PlayMode mode)
    {
        var schedule = new DayPhaseClock(50, 50, 50, 50);
        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        var clock = new HostDayClock(schedule, initialFlow: DayOne(), voteSession: vote);

        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.StageTransition, "stage.2")));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));

        // Player 1 stays silent with pause overlay open -> overlay must NOT count as a vote.
        // After 899 ticks, vote is still waiting on player 1 (silence timeout is 900 ticks).
        var beforeSilence = clock.Step(mode, overlayOpen: true, ticks: CoopVoteSession.SilenceTimeoutTicks - 1);
        Assert.True(beforeSilence.PauseDecision.ShouldAdvanceTick);
        Assert.True(beforeSilence.PauseDecision.OverlayVisible);
        Assert.False(beforeSilence.PauseDecision.OverlayCountsAsVote);
        Assert.Equal(899, clock.TotalTicks);
        Assert.Equal(899, clock.ElapsedDayTicks);
        Assert.True(clock.CanSleep);
        Assert.Equal(VoteStatus.Active, beforeSilence.VoteSnapshot!.Value.Status);
        Assert.Equal(1, beforeSilence.VoteSnapshot.Value.YesCount);
        Assert.Equal(0, beforeSilence.VoteSnapshot.Value.NoCount);
        Assert.Equal(1, beforeSilence.VoteSnapshot.Value.SilentCount);
        Assert.Equal(0, beforeSilence.VoteSnapshot.Value.AbstainedCount);

        // At 900 ticks player 1 times out to Abstained -> 1/1 Yes -> Unanimous 90-tick countdown begins.
        var atSilence = clock.Step(mode, overlayOpen: true);
        Assert.Equal(VoteCountdownMode.Unanimous, atSilence.VoteSnapshot!.Value.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, atSilence.VoteSnapshot.Value.RemainingCountdownTicks);
        Assert.Equal(1, atSilence.VoteSnapshot.Value.AbstainedCount);

        // 90 more ticks with overlay still open -> vote passes naturally by timer, not by overlay.
        var passed = clock.Step(mode, overlayOpen: true, ticks: CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, passed.VoteSnapshot!.Value.Status);
        Assert.Equal(0, passed.VoteSnapshot.Value.RemainingCountdownTicks);
    }

    [Fact]
    public void SaveWritten_ResetsElapsedDayTicksToZero_WhileSaveFailed_KeepsSleepAvailable()
    {
        var schedule = CanonicalClock();
        var clock = new HostDayClock(schedule, initialFlow: DayOne());

        // Cannot sleep before cleaning ends.
        clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 15299);
        Assert.False(clock.CanSleep);
        var tooEarly = clock.Apply(RunFlowInput.SleepAccepted());
        Assert.False(tooEarly.Accepted);
        Assert.Equal(RunFlowRejection.SleepBeforeCleaningEnds, tooEarly.Rejection);

        // Reach FreeTime and sleep.
        clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 101); // 15400 day ticks
        Assert.True(clock.CanSleep);
        Assert.True(clock.Apply(RunFlowInput.SleepAccepted()).Accepted);
        Assert.Equal(RunFlowState.NightWrite, clock.Flow.State);

        // Ticking while in NightWrite advances TotalTicks but freezes ElapsedDayTicks.
        clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 45);
        Assert.Equal(15445, clock.TotalTicks);
        Assert.Equal(15400, clock.ElapsedDayTicks);

        // SaveFailed keeps sleep available in FreeTime on the same day.
        var failed = clock.Apply(RunFlowInput.SaveFailed());
        Assert.True(failed.Accepted);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Equal(1, clock.Flow.Day);
        Assert.Equal(DayPhase.FreeTime, clock.Phase);
        Assert.Null(clock.TicksUntilNextBoundary);
        Assert.True(clock.CanSleep);
        Assert.Equal(15400, clock.ElapsedDayTicks);

        // Retry sleep and succeed -> resets day ticks to 0, increments day, preserves TotalTicks.
        Assert.True(clock.Apply(RunFlowInput.SleepAccepted()).Accepted);
        var written = clock.Apply(RunFlowInput.SaveWritten());
        Assert.True(written.Accepted);
        Assert.Equal(RunFlowState.StageDay, clock.Flow.State);
        Assert.Equal(2, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Flow.Phase);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(90L * SimTick.Hz, clock.TicksUntilNextBoundary);
        Assert.False(clock.CanSleep);
        Assert.Equal(0, clock.ElapsedDayTicks);
        Assert.Equal(15445, clock.TotalTicks);
    }

    [Theory]
    [InlineData(100)]
    [InlineData(15300)]
    [InlineData(30000)]
    public void BatchRunAcrossBoundariesAndLongSleepRefusal_MatchesSequentialSingleTicks_EventsAndHashes(long totalBatchTicks)
    {
        var schedule = CanonicalClock();
        long fullDayWithLongRefusal = 30000L; // 15300 phases + 14700 ticks (~8+ min) refusal

        // Reference: strict 1-tick-at-a-time simulation.
        var seqVote = new CoopVoteSession();
        seqVote.SetParticipant(0, isNpc: false);
        seqVote.SetParticipant(1, isNpc: false);
        var seqClock = new HostDayClock(schedule, initialFlow: DayOne(), voteSession: seqVote);
        Assert.True(seqVote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, "gate.main")));
        Assert.True(seqVote.CastVote(0, VoteChoice.Yes));

        var seqEdges = new List<DayPhaseEdge>();
        var seqOutputs = new List<RunFlowOutput>();
        for (long t = 0; t < fullDayWithLongRefusal; t++)
        {
            var step = seqClock.Step(PlayMode.OnlineHost, overlayOpen: t % 5 == 0);
            seqEdges.AddRange(step.Edges);
            foreach (var fs in step.FlowSteps) seqOutputs.AddRange(fs.Outputs);
        }

        // Batch run: chunks across multiple boundaries + long sleep refusal.
        var batchVote = new CoopVoteSession();
        batchVote.SetParticipant(0, isNpc: false);
        batchVote.SetParticipant(1, isNpc: false);
        var batchClock = new HostDayClock(schedule, initialFlow: DayOne(), voteSession: batchVote);
        Assert.True(batchVote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, "gate.main")));
        Assert.True(batchVote.CastVote(0, VoteChoice.Yes));

        var batchEdges = new List<DayPhaseEdge>();
        var batchOutputs = new List<RunFlowOutput>();
        for (long elapsed = 0; elapsed < fullDayWithLongRefusal;)
        {
            long chunk = Math.Min(totalBatchTicks, fullDayWithLongRefusal - elapsed);
            var step = batchClock.Step(PlayMode.OnlineHost, overlayOpen: true, ticks: chunk);
            batchEdges.AddRange(step.Edges);
            foreach (var fs in step.FlowSteps) batchOutputs.AddRange(fs.Outputs);
            elapsed += chunk;
        }

        Assert.Equal(seqClock.TotalTicks, batchClock.TotalTicks);
        Assert.Equal(seqClock.ElapsedDayTicks, batchClock.ElapsedDayTicks);
        Assert.Equal(seqClock.Phase, batchClock.Phase);
        Assert.Equal(seqClock.TicksUntilNextBoundary, batchClock.TicksUntilNextBoundary);
        Assert.Equal(seqClock.CanSleep, batchClock.CanSleep);
        Assert.Equal(seqEdges, batchEdges);
        Assert.Equal(seqOutputs, batchOutputs);
        Assert.Equal(seqClock.Flow.ComputeHash(), batchClock.Flow.ComputeHash());
        Assert.Equal(seqClock.ComputeHash(), batchClock.ComputeHash());
        Assert.Equal(VoteStatus.Passed, batchVote.Status);
    }

    [Fact]
    public void ModeSwitchWhilePaused_AppliesOnNextTickWithoutAccumulatingSkippedTicks()
    {
        var schedule = new DayPhaseClock(100, 100, 100, 100);
        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        var clock = new HostDayClock(schedule, initialFlow: DayOne(), voteSession: vote);

        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, "fork.m3.feed_yard")));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));

        // Solo with overlay open: paused.
        Assert.Equal(0, clock.Step(PlayMode.Solo, overlayOpen: true, ticks: 20).AdvancedTicks);
        Assert.Equal(0, clock.TotalTicks);
        Assert.Equal(0, clock.ElapsedDayTicks);

        // Guest joins -> OnlineHost with overlay open: advances on next tick, overlay is not a vote.
        var online = clock.Step(PlayMode.OnlineHost, overlayOpen: true, ticks: 3);
        Assert.Equal(3, online.AdvancedTicks);
        Assert.Equal(3, clock.TotalTicks);
        Assert.Equal(3, clock.ElapsedDayTicks);
        Assert.Equal(1, online.VoteSnapshot!.Value.YesCount);
        Assert.Equal(1, online.VoteSnapshot.Value.SilentCount);

        // Guest leaves -> back to Solo with overlay open: stops again immediately.
        Assert.Equal(0, clock.Step(PlayMode.Solo, overlayOpen: true, ticks: 15).AdvancedTicks);
        Assert.Equal(3, clock.TotalTicks);
        Assert.Equal(3, clock.ElapsedDayTicks);
    }

    [Fact]
    public void NightSaveTransition_Integration_ResetsDayOnSuccessAndRetriesOnFailure()
    {
        var schedule = CanonicalClock();
        var clock = new HostDayClock(schedule, initialFlow: DayOne());
        var nightSave = new NightSaveTransition(clock.Flow.Day, isCoop: false, clock: schedule);
        var fatigue = new[] { 75.0 };

        // Before FreeTime: NightSaveTransition and RunFlow both refuse sleep.
        clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 15299);
        Assert.False(clock.CanSleep);
        Assert.False(nightSave.TrySleep(clock.ElapsedDayTicks, fatigue));

        // At 15300: sleep opens; stage write -> fail -> retry -> succeed.
        clock.Step(PlayMode.Solo, overlayOpen: false);
        Assert.True(clock.CanSleep);
        Assert.True(nightSave.TrySleep(clock.ElapsedDayTicks, fatigue));
        long attempt1 = nightSave.Pending!.Attempt;
        Assert.True(clock.Apply(RunFlowInput.SleepAccepted()).Accepted);

        Assert.True(nightSave.CompleteWrite(attempt1, success: false));
        Assert.True(clock.Apply(RunFlowInput.SaveFailed()).Accepted);
        Assert.True(clock.CanSleep);
        Assert.Equal(1, clock.Flow.Day);
        Assert.Equal(15300, clock.ElapsedDayTicks);

        Assert.True(nightSave.TrySleep(clock.ElapsedDayTicks, fatigue));
        long attempt2 = nightSave.Pending!.Attempt;
        Assert.True(clock.Apply(RunFlowInput.SleepAccepted()).Accepted);
        Assert.True(nightSave.CompleteWrite(attempt2, success: true));
        Assert.True(clock.Apply(RunFlowInput.SaveWritten()).Accepted);

        Assert.Equal(2, clock.Flow.Day);
        Assert.Equal(DayPhase.Feeding, clock.Phase);
        Assert.Equal(90L * SimTick.Hz, clock.TicksUntilNextBoundary);
        Assert.False(clock.CanSleep);
        Assert.Equal(0, clock.ElapsedDayTicks);
        Assert.Equal(15300, clock.TotalTicks);
    }

    [Fact]
    public void ZeroTicks_IsNoOp_AndInvalidArgumentsThrow()
    {
        var schedule = CanonicalClock();
        var clock = new HostDayClock(schedule, initialFlow: DayOne());

        var zero = clock.Step(PlayMode.Solo, overlayOpen: false, ticks: 0);
        Assert.Equal(0, zero.AdvancedTicks);
        Assert.Equal(0, clock.TotalTicks);
        Assert.Equal(0, clock.ElapsedDayTicks);
        Assert.Empty(zero.Edges);
        Assert.Empty(zero.FlowSteps);

        Assert.Throws<ArgumentNullException>(() => new HostDayClock(null!));
        Assert.Throws<ArgumentOutOfRangeException>(() => new HostDayClock(schedule, initialElapsedDayTicks: -1));
        Assert.Throws<ArgumentException>(() =>
            new HostDayClock(schedule, initialFlow: RunFlow.Apply(DayOne(), RunFlowInput.PhaseBoundary(DayPhase.Inspection)).Snapshot,
                initialElapsedDayTicks: 0));
        Assert.Throws<ArgumentOutOfRangeException>(() => clock.Step((PlayMode)99, false));
        Assert.Throws<ArgumentOutOfRangeException>(() => clock.Step(PlayMode.Solo, false, -1));
        Assert.Throws<ArgumentException>(() => clock.Apply(RunFlowInput.PhaseBoundary(DayPhase.Inspection)));

        var overflowClock = new HostDayClock(schedule, new SimTick(long.MaxValue - 5), initialFlow: DayOne());
        Assert.Throws<OverflowException>(() => overflowClock.Step(PlayMode.Solo, false, ticks: 10));
    }

    [Fact]
    public void ComputeHash_ChangesWhenStateOrVoteChanges()
    {
        var schedule = CanonicalClock();
        var v1 = new CoopVoteSession();
        var v2 = new CoopVoteSession();
        var c1 = new HostDayClock(schedule, initialFlow: DayOne(), voteSession: v1);
        var c2 = new HostDayClock(schedule, initialFlow: DayOne(), voteSession: v2);
        var cNoVote = new HostDayClock(schedule, initialFlow: DayOne());

        Assert.Equal(c1.ComputeHash(), c2.ComputeHash());
        Assert.NotEqual(c1.ComputeHash(), cNoVote.ComputeHash());

        c1.Step(PlayMode.Solo, overlayOpen: false, ticks: 5);
        Assert.NotEqual(c1.ComputeHash(), c2.ComputeHash());

        c2.Step(PlayMode.Solo, overlayOpen: false, ticks: 5);
        Assert.Equal(c1.ComputeHash(), c2.ComputeHash());
    }
}
