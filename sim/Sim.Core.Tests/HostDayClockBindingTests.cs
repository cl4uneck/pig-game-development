using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using Xunit;

namespace Sim.Core.Tests;

public class HostDayClockBindingTests
{
    private static double Seconds(string phase)
    {
        var path = Path.Combine(RepoPaths.Content, "tunables", "day_cycle", $"phases_seconds_{phase}.json");
        using var doc = JsonDocument.Parse(File.ReadAllText(path));
        return doc.RootElement.GetProperty("value").GetDouble();
    }

    private static RunFlowSnapshot DayOne()
    {
        var layout = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted());
        return RunFlow.Apply(layout.Snapshot, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    [Fact]
    public void TunedDay_SoloPauseOnBothSidesOfEveryBoundary_EmitsEachTransitionOnce()
    {
        var durations = new[] { Seconds("feeding"), Seconds("inspection"), Seconds("freedom"), Seconds("cleaning") };
        var clock = HostDayClockBinding.FromPhaseSeconds(
            durations[0], durations[1], durations[2], durations[3], DayOne());
        var phases = new[] { DayPhase.Feeding, DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning, DayPhase.FreeTime };
        long boundary = 0;
        for (int i = 0; i < durations.Length; i++)
        {
            long length = (long)(durations[i] * SimTick.Hz);
            boundary += length;
            var before = clock.Step(new PauseInput(clock.TotalTicks, PlayMode.Solo, false), length - 1);
            Assert.Equal(phases[i], before.Phase);
            Assert.Empty(before.Edges);
            Assert.Equal(1L, before.TicksUntilNextBoundary);
            PauseAt(boundary - 1);

            var crossing = clock.Step(new PauseInput(boundary - 1, PlayMode.Solo, false));
            Assert.Equal(new DayPhaseEdge(boundary, phases[i], phases[i + 1]), Assert.Single(crossing.Edges));
            Assert.True(Assert.Single(crossing.FlowSteps).Accepted);
            Assert.Equal(phases[i + 1], crossing.Flow.Phase);
            PauseAt(boundary);
        }
        Assert.True(clock.CanSleep);
        Assert.Empty(clock.Step(new PauseInput(boundary, PlayMode.Solo, false), 100).Edges);

        void PauseAt(long tick)
        {
            ulong hash = clock.ComputeHash();
            var paused = clock.Step(new PauseInput(tick, PlayMode.Solo, true), 1000);
            Assert.False(paused.PauseDecision.ShouldAdvanceTick);
            Assert.Equal(tick, paused.TotalTicks);
            Assert.Equal(tick, paused.ElapsedDayTicks);
            Assert.Empty(paused.Edges);
            Assert.Empty(paused.FlowSteps);
            Assert.Equal(hash, clock.ComputeHash());
        }
    }

    [Theory]
    [InlineData(PlayMode.OnlineHost)]
    [InlineData(PlayMode.OnlineGuest)]
    public void OnlineOverlay_AdvancesPausedVoteAndDrivesMultipleBoundariesInOrder(PlayMode mode)
    {
        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, "fork")));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        Assert.True(vote.CastVote(1, VoteChoice.Yes));
        var clock = HostDayClockBinding.FromPhaseSeconds(.25, .5, 1, 2, DayOne(), vote);
        Assert.True(clock.Apply(RunFlowInput.ForkZoneGathered()).Accepted);

        int remaining = CoopVoteSession.UnanimousCountdownTicks;
        var paused = clock.Step(new PauseInput(0, PlayMode.Solo, true), remaining);
        Assert.Equal(remaining, paused.VoteSnapshot!.Value.RemainingCountdownTicks);
        var online = clock.Step(new PauseInput(0, mode, true), remaining - 1);
        Assert.True(online.PauseDecision.OverlayVisible);
        Assert.False(online.PauseDecision.OverlayCountsAsVote);
        Assert.Equal(1, online.VoteSnapshot!.Value.RemainingCountdownTicks);
        Assert.Equal(remaining - 1, online.TotalTicks);
        Assert.Equal(online.TotalTicks, online.ElapsedDayTicks);
        Assert.Equal(new long[] { 7, 22, 52 }, online.Edges.Select(e => e.Tick));
        Assert.Equal(new[] { DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning },
            online.FlowSteps.Select(step => step.Snapshot.Phase));
        Assert.All(online.FlowSteps, step => Assert.True(step.Accepted));
        var end = clock.Step(new PauseInput(online.TotalTicks, mode, true));
        Assert.Equal(VoteStatus.Passed, end.VoteSnapshot!.Value.Status);
        Assert.Empty(end.Edges);
    }

    [Fact]
    public void Replay_WithPrologueOffsetAndModeChanges_MatchesHashAndEdgesAfterEveryInput()
    {
        var first = HostDayClockBinding.FromPhaseSeconds(1, 2, 3, 4, RunFlow.Start());
        var second = HostDayClockBinding.FromPhaseSeconds(1, 2, 3, 4, RunFlow.Start());
        foreach (var clock in new[] { first, second })
        {
            Assert.True(clock.Apply(RunFlowInput.LayoutAccepted()).Accepted);
            clock.Step(new PauseInput(0, PlayMode.Solo, false), 23);
            Assert.True(clock.Apply(RunFlowInput.PrologueCompleted()).Accepted);
        }

        foreach (var (tick, mode, open, ticks) in new[]
        {
            (23, PlayMode.Solo, false, 30), (53, PlayMode.Solo, true, 200),
            (53, PlayMode.OnlineHost, true, 150), (203, PlayMode.Solo, false, 0),
            (203, PlayMode.Solo, false, 120)
        })
        {
            var input = new PauseInput(tick, mode, open);
            var a = first.Step(input, ticks);
            var b = second.Step(input, ticks);
            Assert.Equal(a.Edges, b.Edges);
            Assert.Equal(a.Phase, b.Phase);
            Assert.Equal(first.ComputeHash(), second.ComputeHash());
        }
        Assert.Equal(323, first.TotalTicks);
        Assert.Equal(300, first.ElapsedDayTicks);
        Assert.True(first.CanSleep);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(2)]
    public void StaleOrFutureInput_IsRejectedWithoutAdvancing(long tick)
    {
        var clock = HostDayClockBinding.FromPhaseSeconds(1, 2, 3, 4, DayOne());
        clock.Step(new PauseInput(0, PlayMode.Solo, false));
        ulong hash = clock.ComputeHash();
        Assert.Throws<ArgumentException>(() => clock.Step(new PauseInput(tick, PlayMode.Solo, false)));
        Assert.Equal(hash, clock.ComputeHash());
    }

    [Theory]
    [InlineData(double.NaN)]
    [InlineData(double.PositiveInfinity)]
    [InlineData(double.MaxValue)]
    [InlineData(-1)]
    [InlineData(0)]
    [InlineData(.001)]
    public void InvalidPhaseDuration_CannotBuildClock(double seconds)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            HostDayClockBinding.FromPhaseSeconds(1, seconds, 3, 4, DayOne()));
    }

    private static PhaseEventCommit Events() =>
        new PhaseEventCommit(new StageEventScheduler(new RngStreams(42)));

    [Fact]
    public void TwoVoteOwners_AreRejectedBeforeEitherAdvances()
    {
        var session = new CoopVoteSession();
        var clock = HostDayClockBinding.FromPhaseSeconds(1, 2, 3, 4, DayOne(), session);
        var events = Events();
        var input = new PauseInput(0, PlayMode.OnlineHost, true);
        Assert.Throws<InvalidOperationException>(() =>
            clock.StepAndCommit(input, events, "stage1", 2, advanceVoteOwner: tick => session.Step(tick)));
        Assert.Equal(0, clock.TotalTicks);
        Assert.Empty(events.DayLog);
        Assert.Equal(1, clock.StepAndCommit(input, events, "stage1", 2).TotalTicks);
    }

    [Theory]
    [InlineData(PlayMode.OnlineHost)]
    [InlineData(PlayMode.OnlineGuest)]
    public void ExternalOwner_ReceivesOnlyAdvancedTicks_AndOverlayAddsNoVote(PlayMode mode)
    {
        var session = new CoopVoteSession();
        session.SetParticipant(0, false);
        session.SetParticipant(1, false);
        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, "fork")));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        var clock = HostDayClockBinding.FromPhaseSeconds(90, 90, 240, 90, DayOne());
        var events = Events();
        int calls = 0;
        void Advance(long tick)
        {
            calls++;
            session.Step(tick);
        }

        clock.StepAndCommit(new PauseInput(0, PlayMode.Solo, true), events, "stage1", 2, 900, Advance);
        clock.StepAndCommit(new PauseInput(0, mode, true), events, "stage1", 2, 0, Advance);
        Assert.Equal(0, calls);
        Assert.Empty(events.DayLog);
        var first = clock.StepAndCommit(new PauseInput(0, mode, true), events, "stage1", 2, 1, Advance);
        Assert.Null(first.VoteSnapshot);
        Assert.Equal(1, session.GetSnapshot().YesCount);
        Assert.Equal(1, session.GetSnapshot().SilentCount);
        clock.StepAndCommit(new PauseInput(1, mode, true), events, "stage1", 2, 988, Advance);
        Assert.Equal(1, session.RemainingCountdownTicks);
        clock.StepAndCommit(new PauseInput(989, mode, true), events, "stage1", 2, 1, Advance);
        Assert.Equal(VoteStatus.Passed, session.Status);
        Assert.Equal(3, calls);
    }

    [Fact]
    public void ExternalOwnerFailure_PropagatesWithoutRetryingTheCommittedStep()
    {
        var clock = HostDayClockBinding.FromPhaseSeconds(1, 2, 3, 4, DayOne());
        var events = Events();
        var input = new PauseInput(0, PlayMode.OnlineHost, false);
        var failure = new InvalidOperationException("Vote owner failed.");
        Assert.Same(failure, Assert.Throws<InvalidOperationException>(() =>
            clock.StepAndCommit(input, events, "stage1", 2, 30, _ => throw failure)));
        Assert.Equal(30, clock.TotalTicks);
        Assert.True(events.IsCommitted(DayPhase.Inspection));
        Assert.Throws<ArgumentException>(() => clock.StepAndCommit(input, events, "stage1", 2));
        Assert.Throws<InvalidOperationException>(() =>
            clock.StepAndCommit(new PauseInput(30, PlayMode.OnlineHost, false), Events(), "stage1", 2));
        Assert.Equal(30, clock.TotalTicks);
    }

    [Fact]
    public void PhaseEvents_KeepAbsoluteTicksAcrossProloguePauseAndNewDay()
    {
        Assert.Equal(30, SimTick.Hz);
        var clock = HostDayClockBinding.FromPhaseSeconds(90, 90, 240, 90, RunFlow.Start());
        var scheduler = new StageEventScheduler(new RngStreams(42));
        scheduler.Register(new StageEventDefinition("stage1.clean", "stage1", new[] { "cleaning" },
            playModes: StageEventPlayMode.Coop, selectionMode: StageEventSelectionMode.Guaranteed));
        var events = new PhaseEventCommit(scheduler);
        Assert.True(clock.Apply(RunFlowInput.LayoutAccepted()).Accepted);
        clock.StepAndCommit(new PauseInput(0, PlayMode.Solo, false), events, "stage1", 1, 23);
        Assert.Empty(events.DayLog);
        Assert.True(clock.Apply(RunFlowInput.PrologueCompleted()).Accepted);
        var step = clock.StepAndCommit(new PauseInput(23, PlayMode.OnlineGuest, true), events, "stage1", 2, 15301);
        Assert.Equal(new long[] { 0, 2700, 5400, 12600, 15300 }, events.DayLog.Select(e => e.DayTick));
        Assert.Equal(new long[] { 23, 2723, 5423, 12623, 15323 }, events.DayLog.Select(e => e.Tick));
        Assert.Equal("stage1.clean", Assert.Single(events.DayLog, e => e.Started).Event!.Id);
        Assert.Empty(events.Commit(step, "stage1", 2, StageEventPlayMode.Coop));
        Assert.True(step.CanSleep);
        clock.StepAndCommit(new PauseInput(15324, PlayMode.Solo, true), events, "stage1", 1, 300);
        Assert.Equal(5, events.DayLog.Count);
        Assert.True(clock.Apply(RunFlowInput.SleepAccepted()).Accepted);
        clock.StepAndCommit(new PauseInput(15324, PlayMode.Solo, false), events, "stage1", 1, 10);
        Assert.True(clock.Apply(RunFlowInput.SaveWritten()).Accepted);
        clock.StepAndCommit(new PauseInput(15334, PlayMode.Solo, false), events, "stage1", 1);
        var feeding = Assert.Single(events.DayLog);
        Assert.Equal(2, feeding.Day);
        Assert.Equal(15334, feeding.Tick);
    }
}
