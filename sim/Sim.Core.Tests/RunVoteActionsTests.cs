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
