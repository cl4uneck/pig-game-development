using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public class FeedYardVoteCommitTests
{
    private const string FeedYard = "fork.m3.feed_yard";

    [Theory]
    [InlineData("service", "yard")]
    [InlineData("yard", "service")]
    public void PassedVoteLocksOneBranchAndKeepsItOpenForTrailingPlayers(string chosen, string other)
    {
        var fork = new IrreversibleForkState(FeedYard, "service", "yard");
        Assert.True(fork.TryOpen(allActivePlayersInSafeArea: true));
        var vote = StartYesVote(VoteCategory.IrreversibleFork, $"{FeedYard}:{chosen}");

        var active = vote.Step(CoopVoteSession.UnanimousCountdownTicks - 1);
        Assert.Equal(VoteStatus.Active, active.Status);
        Assert.False(FeedYardVoteCommit.TryCommit(fork, active));
        Assert.False(fork.IsLocked);

        var passed = vote.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, passed.Status);
        Assert.True(FeedYardVoteCommit.TryCommit(fork, passed));
        Assert.Equal(chosen, fork.LockedBranchId);

        Assert.True(fork.TryPassThrough(0, chosen));
        Assert.False(FeedYardVoteCommit.TryCommit(fork, passed));
        Assert.True(fork.TryPassThrough(1, chosen));
        Assert.False(fork.TryPassThrough(1, other));
        Assert.True(fork.IsBranchOpen(chosen));
        Assert.False(fork.IsBranchOpen(other));
    }

    [Fact]
    public void PassedVoteDoesNotOpenTheForkOrLockAClosedFork()
    {
        var fork = new IrreversibleForkState(FeedYard, "service", "yard");
        Assert.False(fork.TryOpen(allActivePlayersInSafeArea: false));
        var vote = StartYesVote(VoteCategory.IrreversibleFork, $"{FeedYard}:service");

        Assert.False(FeedYardVoteCommit.TryCommit(fork, vote.Step(CoopVoteSession.UnanimousCountdownTicks)));

        Assert.False(fork.IsOpened);
        Assert.False(fork.IsLocked);
    }

    [Theory]
    [InlineData(VoteCategory.GroupEnding, FeedYard + ":service")]
    [InlineData(VoteCategory.IrreversibleFork, "fork.m3.other:service")]
    [InlineData(VoteCategory.IrreversibleFork, FeedYard)]
    [InlineData(VoteCategory.IrreversibleFork, FeedYard + ":shortcut")]
    [InlineData(VoteCategory.IrreversibleFork, FeedYard + ":service:yard")]
    public void PassedVoteWithUnrelatedCategoryOrTargetCannotLockTheFork(VoteCategory category, string target)
    {
        var fork = new IrreversibleForkState(FeedYard, "service", "yard", "shortcut");
        Assert.True(fork.TryOpen(allActivePlayersInSafeArea: true));
        var vote = StartYesVote(category, target);

        Assert.False(FeedYardVoteCommit.TryCommit(fork, vote.Step(CoopVoteSession.UnanimousCountdownTicks)));

        Assert.False(fork.IsLocked);
    }

    [Fact]
    public void FeedYardVoteCannotLockADifferentFork()
    {
        var fork = new IrreversibleForkState("fork.m3.other", "service", "yard");
        Assert.True(fork.TryOpen(allActivePlayersInSafeArea: true));
        var vote = StartYesVote(VoteCategory.IrreversibleFork, $"{FeedYard}:service");

        Assert.False(FeedYardVoteCommit.TryCommit(fork, vote.Step(CoopVoteSession.UnanimousCountdownTicks)));

        Assert.False(fork.IsLocked);
    }

    [Fact]
    public void CancelledVoteDoesNotLockTheForkAndLaterVoteCannotReplaceCommittedBranch()
    {
        var fork = new IrreversibleForkState(FeedYard, "service", "yard");
        Assert.True(fork.TryOpen(allActivePlayersInSafeArea: true));
        var vote = StartYesVote(VoteCategory.IrreversibleFork, $"{FeedYard}:yard");
        Assert.True(vote.CancelVote());
        var cancelled = vote.GetSnapshot();
        Assert.False(FeedYardVoteCommit.TryCommit(fork, cancelled));
        Assert.False(fork.IsLocked);

        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, $"{FeedYard}:service")));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        Assert.True(FeedYardVoteCommit.TryCommit(fork, vote.Step(CoopVoteSession.UnanimousCountdownTicks)));

        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, $"{FeedYard}:yard")));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        Assert.False(FeedYardVoteCommit.TryCommit(fork, vote.Step(2 * CoopVoteSession.UnanimousCountdownTicks)));
        Assert.False(FeedYardVoteCommit.TryCommit(fork, cancelled));
        Assert.Equal("service", fork.LockedBranchId);
    }

    private static CoopVoteSession StartYesVote(VoteCategory category, string target)
    {
        var session = new CoopVoteSession();
        session.SetParticipant(0, isNpc: false);
        Assert.True(session.TryStartVote(new VoteProposal(category, target)));
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        return session;
    }
}
