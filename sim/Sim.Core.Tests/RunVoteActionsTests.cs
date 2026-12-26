using Xunit;

namespace Sim.Core.Tests;

public class RunVoteActionsTests
{
    private static readonly VoteProposal Abandon = new(VoteCategory.AbandonRun, "abandon_run");
    private static readonly VoteProposal Ending = new(VoteCategory.GroupEnding, "group_ending");
    private const int Timeout = CoopVoteSession.UnanimousCountdownTicks;

    private static RunFlowSnapshot Day(int generation = 1)
    {
        var prologue = RunFlow.Apply(RunFlow.Start(generation), RunFlowInput.LayoutAccepted());
        return RunFlow.Apply(prologue.Snapshot, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    private static CoopVoteSession Voters(int count = 1)
    {
        var session = new CoopVoteSession();
        for (int i = 0; i < count; i++) session.SetParticipant(i, isNpc: false);
        return session;
    }

    private static void Reject(RunVoteActions action, RunFlowSnapshot current)
    {
        var step = action.Apply(current);
        Assert.False(step.Accepted);
        Assert.Same(current, step.Snapshot);
        Assert.Empty(step.Outputs);
    }

    private static HostDayClock Host(CoopVoteSession voters) =>
        new(new DayPhaseClock(90 * SimTick.Hz, 90 * SimTick.Hz, 240 * SimTick.Hz, 90 * SimTick.Hz),
            initialFlow: Day(), voteSession: voters);

    [Theory]
    [InlineData(VoteCategory.AbandonRun, false)]
    [InlineData(VoteCategory.GroupEnding, false)]
    [InlineData(VoteCategory.AbandonRun, true)]
    [InlineData(VoteCategory.GroupEnding, true)]
    public void HostCountdown_CrossesBoundaryAndCommitsOnce(VoteCategory category, bool waitForLaterPhases)
    {
        var session = Voters(2);
        var host = Host(session);
        host.Step(PlayMode.OnlineHost, false, 90 * SimTick.Hz - 1);
        var start = host.Flow;
        var proposal = category == VoteCategory.AbandonRun ? Abandon : Ending;
        Assert.True(RunVoteActions.TryStart(start, session, proposal, out var action));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        Assert.True(session.CastVote(1, waitForLaterPhases ? VoteChoice.No : VoteChoice.Yes));

        if (waitForLaterPhases)
        {
            // A tie lasts through Inspection and Freedom. Poll just before Cleaning ends.
            var batch = host.Step(PlayMode.OnlineHost, false, (90 + 240 + 90) * SimTick.Hz);
            Assert.Equal(3, batch.FlowSteps.Count);
            Assert.Equal(DayPhase.Cleaning, batch.Flow.Phase);
            Reject(action, batch.Flow);
            Assert.True(session.CastVote(1, VoteChoice.Yes));
        }

        var boundary = host.Step(PlayMode.OnlineHost, false);
        Assert.Single(boundary.FlowSteps);
        Assert.Equal(waitForLaterPhases ? DayPhase.FreeTime : DayPhase.Inspection, boundary.Flow.Phase);
        Assert.Equal(VoteStatus.Active, session.Status);
        Reject(action, boundary.Flow);
        var passed = host.Step(PlayMode.OnlineHost, false, Timeout - 1);
        Assert.Equal(VoteStatus.Passed, session.Status);
        var result = action.Apply(passed.Flow);
        Assert.True(result.Accepted);
        Assert.Equal(passed.Phase, result.Snapshot.Phase);
        Reject(action, passed.Flow);
        Reject(action, start);

        if (category == VoteCategory.GroupEnding)
        {
            Assert.Equal(new[] { RunFlowOutput.EndingStarted }, result.Outputs);
            Assert.True(result.Snapshot.GroupEnding);
            result = RunFlow.Apply(result.Snapshot, RunFlowInput.EndingCompleted());
            Assert.Equal(RunEndReason.Escaped, result.Snapshot.EndReason);
        }
        else
        {
            Assert.Equal(RunEndReason.Abandoned, result.Snapshot.EndReason);
        }
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, result.Outputs);
        Reject(action, result.Snapshot);
    }

    [Theory]
    [InlineData(VoteCategory.AbandonRun)]
    [InlineData(VoteCategory.GroupEnding)]
    public void PhaseProgress_RejectsRollbackOtherBranchesAndRestarts(VoteCategory category)
    {
        var host = Host(Voters());
        var start = host.Flow;
        var proposal = category == VoteCategory.AbandonRun ? Abandon : Ending;
        var inspection = host.Step(PlayMode.OnlineHost, false, 90 * SimTick.Hz).Flow;
        var sibling = RunFlow.Apply(start, RunFlowInput.PhaseBoundary(DayPhase.Inspection)).Snapshot;
        var foreign = Host(Voters()).Step(PlayMode.OnlineHost, false, 180 * SimTick.Hz).Flow;
        var reloaded = new RunFlowSnapshot(inspection.State, inspection.Generation, inspection.Stage,
            inspection.Day, inspection.Phase, inspection.Wariness, inspection.KillTestNotCounted,
            inspection.GroupEnding, inspection.EndReason);
        Assert.Equal(inspection.Serialize(), reloaded.Serialize());
        Assert.Equal(inspection.ComputeHash(), reloaded.ComputeHash());
        var future = host.Step(PlayMode.OnlineHost, false, 90 * SimTick.Hz).Flow;
        Assert.Equal(future.Serialize(), foreign.Serialize());
        var night = host.Step(PlayMode.OnlineHost, false, (240 + 90) * SimTick.Hz).Flow;
        Assert.True(host.Apply(RunFlowInput.SleepAccepted()).Accepted);
        var retry = RunFlow.Apply(host.Flow, RunFlowInput.SaveFailed()).Snapshot;
        Assert.Equal(night.Serialize(), retry.Serialize());
        Assert.True(host.Apply(RunFlowInput.SaveWritten()).Accepted);
        Assert.Equal(2, host.Flow.Day);

        var restoredFuture = RunFlow.Apply(reloaded, RunFlowInput.PhaseBoundary(DayPhase.Freedom)).Snapshot;
        var nextStage = RunFlow.Apply(inspection, RunFlowInput.StageTransition(true)).Snapshot;
        foreach (var stale in new[] { start, sibling, foreign, reloaded, restoredFuture, retry, host.Flow, nextStage })
        {
            var votes = Voters();
            Assert.True(RunVoteActions.TryStart(inspection, votes, proposal, out var action));
            Assert.True(votes.CastVote(0, VoteChoice.Yes));
            Assert.Equal(VoteStatus.Passed, votes.Step(Timeout).Status);
            Reject(action, stale);
            Reject(action, future);
        }

        var session = Voters();
        Assert.True(RunVoteActions.TryStart(inspection, session, proposal, out var polled));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        Reject(polled, future);
        Assert.Equal(VoteStatus.Passed, session.Step(Timeout).Status);
        Reject(polled, inspection);
        Reject(polled, future);
    }

    [Theory]
    [InlineData(VoteCategory.AbandonRun)]
    [InlineData(VoteCategory.GroupEnding)]
    public void HostBatch_CrossesAllPhasesWithoutIntermediatePoll(VoteCategory category)
    {
        var session = Voters();
        var host = Host(session);
        var proposal = category == VoteCategory.AbandonRun ? Abandon : Ending;
        Assert.True(RunVoteActions.TryStart(host.Flow, session, proposal, out var action));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        var batch = host.Step(PlayMode.Solo, false, (90 + 90 + 240 + 90) * SimTick.Hz);
        Assert.Equal(4, batch.FlowSteps.Count);
        Assert.Equal(DayPhase.FreeTime, batch.Phase);
        Assert.Equal(VoteStatus.Passed, session.Status);
        var result = action.Apply(batch.Flow);
        Assert.True(result.Accepted);
        Assert.Equal(DayPhase.FreeTime, result.Snapshot.Phase);
        Reject(action, batch.Flow);
    }

    [Fact]
    public void SoloAbandon_OnlyAfterCountdown_EndsOnce()
    {
        var day = Day();
        var session = Voters();
        Assert.True(RunVoteActions.TryStart(day, session, Abandon, out var action));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        session.Step(Timeout - 1);
        Reject(action, day);
        Assert.Equal(VoteStatus.Passed, session.Step(Timeout).Status);
        var step = action.Apply(day);
        Assert.True(step.Accepted);
        Assert.Equal(RunFlowState.RunEnded, step.Snapshot.State);
        Assert.Equal(RunEndReason.Abandoned, step.Snapshot.EndReason);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
        Reject(action, day);
        Reject(action, step.Snapshot);
        Reject(action, Day(2));
    }

    [Fact]
    public void CoopAbandon_MajorityWaitsForSlowCountdown()
    {
        var day = Day();
        var session = Voters(3);
        Assert.True(RunVoteActions.TryStart(day, session, Abandon, out var action));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        Assert.True(session.CastVote(1, VoteChoice.Yes));
        Assert.True(session.CastVote(2, VoteChoice.No));

        session.Step(CoopVoteSession.SlowCountdownTicks - 1);
        Reject(action, day);
        session.Step(CoopVoteSession.SlowCountdownTicks);
        var step = action.Apply(day);
        Assert.Equal(RunEndReason.Abandoned, step.Snapshot.EndReason);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
        Reject(action, step.Snapshot);
    }

    [Fact]
    public void SoloEnding_PassedVoteCannotOverrideAnotherEnd()
    {
        var day = Day();
        var session = Voters();
        Assert.True(RunVoteActions.TryStart(day, session, Ending, out var action));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        Assert.Equal(VoteStatus.Passed, session.Step(Timeout).Status);

        var end = RunFlow.Apply(day, RunFlowInput.AllPigsDeadPoolEmpty());
        Assert.Equal(RunEndReason.AllDead, end.Snapshot.EndReason);
        Reject(action, end.Snapshot);
        Reject(action, day);
    }

    [Fact]
    public void CoopEnding_TieAndWithdrawalWait_ThenCompletionEndsOnce()
    {
        var day = Day();
        var session = Voters(2);
        Assert.True(RunVoteActions.TryStart(day, session, Ending, out var action));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        Assert.True(session.CastVote(1, VoteChoice.No));
        session.Step(CoopVoteSession.SlowCountdownTicks);
        Reject(action, day);
        Assert.True(session.CastVote(1, VoteChoice.Yes));
        int deadline = CoopVoteSession.SlowCountdownTicks + Timeout;
        session.Step(deadline - 1);
        Assert.True(session.CastVote(1, VoteChoice.None));
        session.Step(deadline);
        Reject(action, day);
        Assert.True(session.CastVote(1, VoteChoice.Yes));
        Assert.Equal(VoteStatus.Passed, session.Step(deadline + Timeout).Status);
        var step = action.Apply(day);
        Assert.True(step.Accepted);
        Assert.Equal(RunFlowState.Ending, step.Snapshot.State);
        Assert.True(step.Snapshot.GroupEnding);
        Assert.Null(step.Snapshot.EndReason);
        Assert.Equal(new[] { RunFlowOutput.EndingStarted }, step.Outputs);
        Reject(action, day);
        Reject(action, step.Snapshot);
        var end = RunFlow.Apply(step.Snapshot, RunFlowInput.EndingCompleted());
        Assert.Equal(RunEndReason.Escaped, end.Snapshot.EndReason);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, end.Outputs);
        Assert.Empty(RunFlow.Apply(end.Snapshot, RunFlowInput.EndingCompleted()).Outputs);
    }

    [Theory]
    [InlineData(VoteCategory.GroupEnding, "abandon_run")]
    [InlineData(VoteCategory.AbandonRun, "group_ending")]
    [InlineData(VoteCategory.AbandonRun, "sleep")]
    [InlineData(VoteCategory.IrreversibleSharedAction, "sleep")]
    [InlineData(VoteCategory.IrreversibleFork, "group_ending")]
    [InlineData(VoteCategory.StageTransition, "abandon_run")]
    public void WrongPair_DoesNotOpenVote(VoteCategory category, string target)
    {
        var session = Voters();
        Assert.False(RunVoteActions.TryStart(Day(), session, new VoteProposal(category, target), out _));
        Assert.Equal(VoteStatus.Idle, session.Status);
    }

    [Fact]
    public void StateRestrictions_AreCheckedBeforeVoting()
    {
        var session = Voters();
        Assert.False(RunVoteActions.TryStart(RunFlow.Start(), session, Abandon, out _));
        var prologue = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()).Snapshot;
        Assert.False(RunVoteActions.TryStart(prologue, session, Ending, out _));
        Assert.True(RunVoteActions.TryStart(prologue, session, Abandon, out _));
        Assert.False(RunVoteActions.TryStart(prologue, session, Abandon, out _));
    }

    [Theory]
    [InlineData(1)]
    [InlineData(2)]
    public void PassedVote_CannotMoveToAnotherRunEvenWithIdenticalState(int generation)
    {
        var session = Voters();
        var day = Day();
        Assert.True(RunVoteActions.TryStart(day, session, Abandon, out var action));
        session.CastVote(0, VoteChoice.Yes);
        Assert.Equal(VoteStatus.Passed, session.Step(Timeout).Status);
        Reject(action, Day(generation));
        Reject(action, day);
    }

    [Fact]
    public void CancelledOrReplacedProposal_CannotCommit()
    {
        var day = Day();
        var session = Voters();
        Assert.True(RunVoteActions.TryStart(day, session, Abandon, out var cancelled));
        Assert.True(session.CancelVote());
        Reject(cancelled, day);
        Assert.True(RunVoteActions.TryStart(day, session, Abandon, out var old));
        Assert.True(session.TryRevote(Abandon));
        session.CastVote(0, VoteChoice.Yes);
        session.Step(Timeout);
        Reject(old, day);
        Reject(cancelled, day);
    }

    [Fact]
    public void SameTickCancelAndReopen_OnlyNewActionCommits()
    {
        var day = Day();
        var session = Voters();
        Assert.True(RunVoteActions.TryStart(day, session, Abandon, out var oldAction));
        Assert.True(session.CancelVote());
        Assert.True(RunVoteActions.TryStart(day, session, Abandon, out var newAction));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        Assert.Equal(VoteStatus.Passed, session.Step(Timeout).Status);
        Reject(oldAction, day);
        var step = newAction.Apply(day);
        Assert.True(step.Accepted);
        Assert.Equal(RunFlowState.RunEnded, step.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
        Reject(oldAction, day);
        Reject(newAction, day);
    }

    [Fact]
    public void SameTickPreemption_OnlyTheWinningProposalApplies()
    {
        var day = Day();
        var session = Voters();
        Assert.True(RunVoteActions.TryStart(day, session, Abandon, out var old));
        Assert.True(RunVoteActions.TryStart(day, session, Ending, out var replacement));
        session.CastVote(0, VoteChoice.Yes);
        Assert.Equal(VoteStatus.Passed, session.Step(Timeout).Status);
        Reject(old, day);
        Assert.Equal(RunFlowState.Ending, replacement.Apply(day).Snapshot.State);
    }
}
