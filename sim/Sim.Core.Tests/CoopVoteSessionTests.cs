using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class CoopVoteSessionTests
{
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void UndefinedChoice_LeavesHashQueueAndSilenceDeadlineUnchanged(bool queued)
    {
        var vote = new CoopVoteSession();
        vote.SetParticipant(0, isNpc: false);
        vote.SetParticipant(1, isNpc: false);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, ForkZoneFlowCommit.ServiceTargetId)));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        ulong before = vote.AppendParticipantHash(0);
        Assert.False(queued ? vote.QueueVote(1, (VoteChoice)256, 1) : vote.CastVote(1, (VoteChoice)256));
        Assert.Equal(before, vote.AppendParticipantHash(0));
        Assert.Equal(VoteChoice.None, vote.GetVote(1));
        Assert.Equal(VoteStatus.Active, vote.Step(989).Status);
        Assert.Equal(VoteStatus.Passed, vote.Step(990).Status);
    }

    [Fact]
    public void UndefinedCategory_CannotStartOrReplaceProposal()
    {
        var vote = new CoopVoteSession();
        var invalid = new VoteProposal((VoteCategory)257, ForkZoneFlowCommit.ServiceTargetId);
        Assert.False(vote.TryStartVote(invalid));
        Assert.Equal(VoteStatus.Idle, vote.Status);
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, ForkZoneFlowCommit.ServiceTargetId)));
        var before = vote.GetSnapshot();
        Assert.False(vote.TryRevote(new VoteProposal((VoteCategory)(-1), "invalid")));
        Assert.False(vote.TryStartVote(new[] { VoteCategory.StageTransition, invalid.Category }, "invalid"));
        Assert.False(vote.TryRevote(new[] { VoteCategory.IrreversibleFork, invalid.Category }, "invalid"));
        Assert.Equal(before, vote.GetSnapshot());
    }

    [Theory]
    [InlineData((ControllerKind)99)]
    [InlineData((ControllerKind)(-1))]
    public void SetParticipant_InvalidControllerKind_ThrowsArgumentOutOfRangeException(ControllerKind kind)
    {
        var vote = new CoopVoteSession();
        Assert.Throws<ArgumentOutOfRangeException>(() => vote.SetParticipant(0, kind));
    }

    [Fact]
    public void SetParticipant_Bot_CountsAsEligibleVoterAndCanVote()
    {
        var vote = new CoopVoteSession();
        vote.SetParticipant(0, ControllerKind.Bot);
        Assert.True(vote.IsEligibleVoter(0));
        Assert.True(vote.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, ForkZoneFlowCommit.ServiceTargetId)));
        Assert.True(vote.CastVote(0, VoteChoice.Yes));
        Assert.Equal(VoteCountdownMode.Unanimous, vote.GetSnapshot().CountdownMode);
    }

    [Fact]
    public void ResolveHighestPriorityCategory_NullOrEmpty_ThrowsArgumentException()
    {
        Assert.Throws<ArgumentException>(() => CoopVoteSession.ResolveHighestPriorityCategory(null!));
        Assert.Throws<ArgumentException>(() => CoopVoteSession.ResolveHighestPriorityCategory(System.Array.Empty<VoteCategory>()));
    }

    [Theory]
    [InlineData((VoteCategory)(-1), VoteCategory.StageTransition)]
    [InlineData(VoteCategory.StageTransition, (VoteCategory)(-1))]
    [InlineData(VoteCategory.IrreversibleFork, (VoteCategory)257)]
    public void ResolveHighestPriorityCategory_InvalidCategory_ThrowsArgumentOutOfRangeException(
        VoteCategory first, VoteCategory second)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            CoopVoteSession.ResolveHighestPriorityCategory(new[] { first, second }));
    }

    [Fact]
    public void TryStartVoteAndTryRevote_CategoryList_RejectsNullEmptyAndInvalid()
    {
        var vote = new CoopVoteSession();
        vote.SetParticipant(0, ControllerKind.Local);
        Assert.False(vote.TryStartVote((IReadOnlyList<VoteCategory>)null!, "target"));
        Assert.False(vote.TryStartVote(System.Array.Empty<VoteCategory>(), "target"));
        Assert.False(vote.TryStartVote(new[] { (VoteCategory)(-1) }, "target"));
        Assert.False(vote.TryStartVote(new[] { VoteCategory.StageTransition, (VoteCategory)(-1) }, "target"));
        Assert.Equal(VoteStatus.Idle, vote.Status);

        Assert.True(vote.TryStartVote(new[] { VoteCategory.IrreversibleFork }, ForkZoneFlowCommit.ServiceTargetId));
        VoteSnapshot before = vote.GetSnapshot();
        Assert.False(vote.TryRevote((IReadOnlyList<VoteCategory>)null!, "target"));
        Assert.False(vote.TryRevote(System.Array.Empty<VoteCategory>(), "target"));
        Assert.False(vote.TryRevote(new[] { (VoteCategory)(-1) }, "target"));
        Assert.False(vote.TryRevote(new[] { VoteCategory.StageTransition, (VoteCategory)(-1) }, "target"));
        Assert.Equal(before, vote.GetSnapshot());
    }

    [Fact]
    public void CategoryPriority_ResolvesHighestAndPreemptsLowerPriorityOnly()
    {
        var resolved = CoopVoteSession.ResolveHighestPriorityCategory(new[]
        {
            VoteCategory.IrreversibleSharedAction,
            VoteCategory.GroupEnding,
            VoteCategory.IrreversibleFork,
            VoteCategory.AbandonRun
        });
        Assert.Equal(VoteCategory.IrreversibleFork, resolved);

        Assert.Equal(
            VoteCategory.StageTransition,
            CoopVoteSession.ResolveHighestPriorityCategory(new[]
            {
                VoteCategory.IrreversibleSharedAction,
                VoteCategory.StageTransition
            }));

        var session = new CoopVoteSession();
        session.SetParticipant(0, isNpc: false);

        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.AbandonRun, "run.abort")));
        Assert.False(session.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, "gate.open")));
        Assert.False(session.TryStartVote(new VoteProposal(VoteCategory.AbandonRun, "run.abort.2")));
        Assert.Equal(VoteCategory.AbandonRun, session.CurrentProposal.Category);

        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, "fork.m3.feed_yard")));
        Assert.Equal(VoteCategory.IrreversibleFork, session.CurrentProposal.Category);

        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.StageTransition, "stage.2")));
        Assert.Equal(VoteCategory.StageTransition, session.CurrentProposal.Category);
    }

    [Fact]
    public void SoloPlayer_YesStartsUnanimousCountdownAndPassesIn3Seconds()
    {
        var session = new CoopVoteSession();
        session.SetParticipant(0, isNpc: false);
        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.StageTransition, "stage.2")));

        Assert.True(session.CastVote(0, VoteChoice.Yes));
        VoteSnapshot snap = session.GetSnapshot();
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, snap.RemainingCountdownTicks); // 90 ticks = 3s

        snap = session.Step(89);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(1, snap.RemainingCountdownTicks);

        snap = session.Step(90);
        Assert.Equal(VoteStatus.Passed, snap.Status);
        Assert.Equal(0, snap.RemainingCountdownTicks);
    }

    [Fact]
    public void TwoPlayers_SilenceTimeout30sThenUnanimous3s_PassesAt33Seconds()
    {
        var session = new CoopVoteSession();
        session.SetParticipant(0, isNpc: false);
        session.SetParticipant(1, isNpc: false);
        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, "fork.m3.feed_yard")));

        Assert.True(session.CastVote(0, VoteChoice.Yes));

        // Before 30s (899 ticks), player 1 is still in the voting pool -> 1/2 -> no countdown.
        VoteSnapshot snap = session.Step(899);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(0, snap.AbstainedCount);

        // At 30s (900 ticks), player 1 times out as abstained -> 1/1 -> unanimous 3s countdown starts.
        snap = session.Step(900);
        Assert.True(session.IsAbstained(1));
        Assert.Equal(1, snap.VotingPoolCount);
        Assert.Equal(1, snap.AbstainedCount);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, snap.RemainingCountdownTicks);

        // 3s later (990 ticks total = 30s + 3s), vote passes.
        snap = session.Step(989);
        Assert.Equal(VoteStatus.Active, snap.Status);
        snap = session.Step(990);
        Assert.Equal(VoteStatus.Passed, snap.Status);
    }

    [Fact]
    public void TwoPlayers_AbstainedReturnsWithNoVote_CreatesTieAndResetsCountdown()
    {
        var session = new CoopVoteSession();
        session.SetParticipant(0, isNpc: false);
        session.SetParticipant(1, isNpc: false);
        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.GroupEnding, "ending.escape")));

        Assert.True(session.CastVote(0, VoteChoice.Yes));
        VoteSnapshot snap = session.Step(900);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);

        snap = session.Step(945);
        Assert.Equal(45, snap.RemainingCountdownTicks);

        // Player 1 votes No after timing out -> returns to pool, 1 Yes vs 1 No tie -> resets countdown.
        Assert.True(session.CastVote(1, VoteChoice.No));
        Assert.False(session.IsAbstained(1));

        snap = session.GetSnapshot();
        Assert.Equal(2, snap.VotingPoolCount);
        Assert.Equal(0, snap.AbstainedCount);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(1, snap.NoCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);

        snap = session.Step(1500);
        Assert.Equal(VoteStatus.Active, snap.Status);
    }

    [Fact]
    public void FourPlayers_Tie2Of4Blocks_StrictMajority3Of4Uses10s_UnanimousUses3s()
    {
        var session = new CoopVoteSession();
        for (int i = 0; i < 4; i++) session.SetParticipant(i, isNpc: false);
        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.AbandonRun, "run.abort")));

        // 2 Yes, 2 No -> tie (no strict majority).
        Assert.True(session.CastVote(0, VoteChoice.Yes));
        Assert.True(session.CastVote(1, VoteChoice.Yes));
        Assert.True(session.CastVote(2, VoteChoice.No));
        Assert.True(session.CastVote(3, VoteChoice.No));

        VoteSnapshot snap = session.GetSnapshot();
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);

        // Player 2 switches to Yes -> 3/4 strict majority -> 10s (300 ticks) slow countdown.
        Assert.True(session.CastVote(2, VoteChoice.Yes));
        snap = session.GetSnapshot();
        Assert.Equal(VoteCountdownMode.Slow, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.SlowCountdownTicks, snap.RemainingCountdownTicks);

        snap = session.Step(299);
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(1, snap.RemainingCountdownTicks);

        snap = session.Step(300);
        Assert.Equal(VoteStatus.Passed, snap.Status);
    }

    [Fact]
    public void WithdrawVoteOrPlayerJoin_ImmediatelyResetsCountdown()
    {
        var session = new CoopVoteSession();
        session.SetParticipant(0, isNpc: false);
        session.SetParticipant(1, isNpc: false);
        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.StageTransition, "stage.2")));

        Assert.True(session.CastVote(0, VoteChoice.Yes));
        Assert.True(session.CastVote(1, VoteChoice.Yes));
        VoteSnapshot snap = session.Step(40);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
        Assert.Equal(50, snap.RemainingCountdownTicks);

        // Player 1 withdraws vote -> condition lost -> countdown resets immediately.
        Assert.True(session.CastVote(1, VoteChoice.None));
        snap = session.GetSnapshot();
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);

        // Restore unanimity (90 ticks).
        Assert.True(session.CastVote(1, VoteChoice.Yes));
        snap = session.Step(80); // 40 ticks into unanimous -> 50 remaining
        Assert.Equal(50, snap.RemainingCountdownTicks);

        // Player 2 connects -> 2/3 strict majority -> resets to Slow (300 ticks).
        session.SetParticipant(2, ControllerKind.Remote);
        snap = session.GetSnapshot();
        Assert.Equal(3, snap.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Slow, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.SlowCountdownTicks, snap.RemainingCountdownTicks);

        // Player 3 connects -> 2/4 tie -> resets to None.
        session.SetParticipant(3, ControllerKind.Remote);
        snap = session.GetSnapshot();
        Assert.Equal(4, snap.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);
    }

    [Fact]
    public void NpcControllers_AreIgnoredInPoolAndCannotVote()
    {
        var session = new CoopVoteSession();
        session.SetParticipant(0, ControllerKind.Local);
        session.SetParticipant(10, ControllerKind.Ai);
        session.SetParticipant(11, isNpc: true);

        Assert.True(session.IsEligibleVoter(0));
        Assert.False(session.IsEligibleVoter(10));
        Assert.False(session.IsEligibleVoter(11));

        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.IrreversibleSharedAction, "door.lock")));
        Assert.False(session.CastVote(10, VoteChoice.No));
        Assert.False(session.CastVote(11, VoteChoice.No));
        Assert.True(session.CastVote(0, VoteChoice.Yes));

        VoteSnapshot snap = session.GetSnapshot();
        Assert.Equal(1, snap.EligibleCount);
        Assert.Equal(1, snap.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.Unanimous, snap.CountdownMode);
    }

    [Fact]
    public void IrreversibleFork_FeedYard_RequiresAllActivePlayersInSafeAreaAndNeverLocksOutTrailingPlayers()
    {
        var fork = new IrreversibleForkState("fork.m3.feed_yard", "service", "yard");

        Assert.False(fork.IsOpened);
        Assert.False(fork.TryOpen(allActivePlayersInSafeArea: false));
        Assert.False(fork.TryLockBranch("service"));

        Assert.True(fork.TryOpen(allActivePlayersInSafeArea: true));
        Assert.True(fork.IsOpened);

        // Vote resolves branch selection once.
        var session = new CoopVoteSession();
        for (int i = 0; i < 4; i++) session.SetParticipant(i, isNpc: false);
        Assert.True(session.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, "fork.m3.feed_yard:service")));
        for (int i = 0; i < 4; i++) Assert.True(session.CastVote(i, VoteChoice.Yes));
        VoteSnapshot snap = session.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Passed, snap.Status);

        Assert.True(fork.TryLockBranch("service"));
        Assert.True(fork.IsLocked);
        Assert.Equal("service", fork.LockedBranchId);

        // Irreversible: cannot re-lock the other branch.
        Assert.False(fork.TryLockBranch("yard"));
        Assert.True(fork.IsBranchOpen("service"));
        Assert.False(fork.IsBranchOpen("yard"));

        // Passing through does not close the chosen branch behind the first player.
        for (int i = 0; i < 4; i++)
        {
            Assert.True(fork.TryPassThrough(i, "service"));
            Assert.False(fork.TryPassThrough(i, "yard"));
            Assert.True(fork.HasPlayerPassed(i));
        }
        Assert.True(fork.IsBranchOpen("service"));
    }

    [Fact]
    public void Determinism_IdenticalInputsProduceIdenticalSnapshots()
    {
        VoteSnapshot RunScenario()
        {
            var s = new CoopVoteSession(initialTick: 100);
            s.SetParticipant(0, ControllerKind.Local);
            s.SetParticipant(1, ControllerKind.Remote);
            s.SetParticipant(2, ControllerKind.Remote);
            s.SetParticipant(99, ControllerKind.Ai);
            s.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, "fork.m3.feed_yard"));
            s.CastVote(0, VoteChoice.Yes);
            s.CastVote(99, VoteChoice.No);
            s.Step(1000); // 900 ticks later: players 1 & 2 time out
            s.CastVote(1, VoteChoice.No);
            s.Step(1050);
            s.CastVote(1, VoteChoice.Yes);
            return s.Step(1350);
        }

        VoteSnapshot a = RunScenario();
        VoteSnapshot b = RunScenario();

        Assert.Equal(a.Status, b.Status);
        Assert.Equal(a.Proposal, b.Proposal);
        Assert.Equal(a.CountdownMode, b.CountdownMode);
        Assert.Equal(a.RemainingCountdownTicks, b.RemainingCountdownTicks);
        Assert.Equal(a.VotingPoolCount, b.VotingPoolCount);
        Assert.Equal(a.YesCount, b.YesCount);
        Assert.Equal(a.NoCount, b.NoCount);
        Assert.Equal(a.AbstainedCount, b.AbstainedCount);
        Assert.Equal(a.OpenedAtTick, b.OpenedAtTick);
    }
}
