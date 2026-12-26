using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public class ForkZoneFlowCommitTests
{
    private const string FeedYard = "fork.m3.feed_yard";
    private const string Service = "service";
    private const string Yard = "yard";

    [Fact]
    public void PublicApi_DoesNotExposeMutableForkState()
    {
        var api = typeof(ForkZoneFlowCommit);
        Assert.DoesNotContain(api.GetMethods(), method => method.ReturnType == typeof(CoopVoteSession));
        Assert.DoesNotContain(api.GetFields(), field => field.FieldType == typeof(CoopVoteSession));
        Assert.DoesNotContain(api.GetMethods(), method => method.ReturnType == typeof(IrreversibleForkState));
        Assert.DoesNotContain(api.GetFields(), field => field.FieldType == typeof(IrreversibleForkState));
    }

    [Fact]
    public void Solo_OutsideProposalCannotCommitOnGatheringTick()
    {
        var commit = SoloCommit(out _);
        Assert.False(commit.ChooseBranch(0, Service));
        Assert.False(commit.TryRevote(0, Service));
        Assert.False(commit.QueueBranchChoice(0, Service, 1));
        commit.Step(89);
        commit.SetInSafeZone(0, true);
        var gathered = commit.Step(90);
        Assert.True(gathered.Opened);
        Assert.False(gathered.Committed);
        Assert.Equal(VoteStatus.Idle, gathered.Vote.Status);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.False(commit.Step(179).Committed);
        Assert.True(commit.Step(180).Committed);
    }

    [Fact]
    public void Regather_ConfirmedReturningHumanCanObject()
    {
        var commit = OpenServiceVote();
        Assert.True(commit.DisconnectParticipant(1));
        commit.SetInSafeZone(1, false);
        Assert.Equal(VoteStatus.Cancelled, commit.Step(1).Vote.Status);
        Assert.True(commit.ReconnectParticipant(1));
        Assert.False(commit.ChooseBranch(1, Yard));
        commit.SetInSafeZone(1, true);
        Assert.True(commit.Step(2).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.ChooseBranch(1, Yard));
        Assert.False(commit.Step(992).Committed);
    }

    [Fact]
    public void DisconnectedPlayer_CannotSetProposalBeforeConnectedPlayerChooses()
    {
        var commit = CoopCommit(2, out _);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.DisconnectParticipant(1));
        Assert.True(commit.IsEligibleVoter(1));

        Assert.False(commit.ChooseBranch(1, Service));
        Assert.Equal(VoteStatus.Idle, commit.Vote.Status);

        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.Equal(ForkZoneFlowCommit.YardTargetId, commit.Vote.Proposal.TargetId);
        Assert.Equal(VoteChoice.Yes, commit.GetVote(0));
    }

    [Fact]
    public void Solo_NotInZone_DoesNotOpenForkOrStartVote()
    {
        var commit = SoloCommit(out _);

        var early = commit.Step(0);

        Assert.True(early.IsNoOp);
        Assert.False(early.Opened);
        Assert.False(commit.IsOpened);
        Assert.False(commit.IsLocked);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
        Assert.Equal(VoteStatus.Idle, commit.Vote.Status);
        Assert.False(commit.ChooseBranch(0, Service));
        Assert.Equal(VoteStatus.Idle, commit.Vote.Status);
    }

    [Fact]
    public void Solo_FullGather_OpensIrreversibleForkVoteAndCommitsService()
    {
        var commit = SoloCommit(out _);
        commit.SetInSafeZone(0, true);

        var gathered = commit.Step(0);

        Assert.True(gathered.Opened);
        Assert.NotNull(gathered.ZoneStep);
        RunFlowStep zoneStep = gathered.ZoneStep!.Value;
        Assert.True(zoneStep.Accepted);
        Assert.Equal(RunFlowState.ForkVote, zoneStep.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.ForkVoteStarted }, zoneStep.Outputs);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);
        Assert.True(commit.IsOpened);
        Assert.False(commit.IsLocked);

        Assert.True(commit.ChooseBranch(0, Service));
        VoteSnapshot active = commit.Vote;
        Assert.Equal(VoteStatus.Active, active.Status);
        Assert.Equal(VoteCategory.IrreversibleFork, active.Proposal.Category);
        Assert.Equal(FeedYard + ":service", active.Proposal.TargetId);
        Assert.Equal(VoteCountdownMode.Unanimous, active.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, active.RemainingCountdownTicks);

        var beforePass = commit.Step(CoopVoteSession.UnanimousCountdownTicks - 1);
        Assert.False(beforePass.Committed);
        Assert.Null(beforePass.ResolveStep);
        Assert.Equal(VoteStatus.Active, commit.Vote.Status);
        Assert.False(commit.IsLocked);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);

        var passed = commit.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(passed.Committed);
        Assert.NotNull(passed.ResolveStep);
        RunFlowStep resolveStep = passed.ResolveStep!.Value;
        Assert.True(resolveStep.Accepted);
        Assert.Equal(RunFlowState.StageDay, resolveStep.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.ForkActionApplied }, resolveStep.Outputs);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
        Assert.Equal(VoteStatus.Passed, commit.Vote.Status);
        Assert.Equal(Service, commit.LockedBranchId);
        Assert.True(commit.IsBranchOpen(Service));
        Assert.False(commit.IsBranchOpen(Yard));
        Assert.True(commit.TryPassThrough(0, Service));
        Assert.False(commit.TryPassThrough(0, Yard));
        Assert.True(commit.HasPlayerPassed(0));
    }

    [Theory]
    [InlineData(Service, Yard)]
    [InlineData(Yard, Service)]
    public void Solo_EachBranchLocksItselfAndClosesTheOtherEntrance(string chosen, string other)
    {
        var commit = SoloCommit(out _);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, chosen));

        var result = commit.Step(CoopVoteSession.UnanimousCountdownTicks);

        Assert.True(result.Committed);
        Assert.Equal(chosen, commit.LockedBranchId);
        Assert.True(commit.IsBranchOpen(chosen));
        Assert.False(commit.IsBranchOpen(other));
        Assert.True(commit.TryPassThrough(0, chosen));
        Assert.False(commit.TryPassThrough(0, other));
        Assert.False(commit.TryPassThrough(1, other));
        Assert.True(commit.TryPassThrough(1, chosen));
    }

    [Fact]
    public void Coop_PartialGather_DoesNotOpenForkOrStartVote()
    {
        var commit = new ForkZoneFlowCommit(StageDay());
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetParticipant(1, ControllerKind.Remote);
        commit.SetParticipant(2, ControllerKind.Ai);
        commit.SetInSafeZone(0, true);
        commit.SetInSafeZone(2, true);
        Assert.False(commit.AllActivePlayersInSafeZone);

        var partial = commit.Step(0);

        Assert.True(partial.IsNoOp);
        Assert.False(commit.IsOpened);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
        Assert.Equal(VoteStatus.Idle, commit.Vote.Status);
        Assert.False(commit.ChooseBranch(0, Service));
        Assert.False(commit.ChooseBranch(2, Service));
        Assert.Equal(VoteStatus.Idle, commit.Vote.Status);
        Assert.False(commit.IsEligibleVoter(2));

        commit.SetInSafeZone(1, true);
        Assert.True(commit.AllActivePlayersInSafeZone);
        var gathered = commit.Step(0);

        Assert.True(gathered.Opened);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);
        Assert.Equal(new[] { RunFlowOutput.ForkVoteStarted }, gathered.ZoneStep!.Value.Outputs);
    }

    [Fact]
    public void Coop_BothPlayersChooseSameBranch_UnanimousVoteCommitsIt()
    {
        var commit = CoopCommit(2, out _);
        var gathered = commit.Step(0);
        Assert.True(gathered.Opened);

        Assert.True(commit.ChooseBranch(0, Yard));
        VoteSnapshot oneYes = commit.Vote;
        Assert.Equal(VoteStatus.Active, oneYes.Status);
        Assert.Equal(FeedYard + ":yard", oneYes.Proposal.TargetId);
        Assert.Equal(1, oneYes.YesCount);
        Assert.Equal(2, oneYes.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, oneYes.CountdownMode);
        Assert.Equal(0, oneYes.RemainingCountdownTicks);

        Assert.True(commit.ChooseBranch(1, Yard));
        VoteSnapshot bothYes = commit.Vote;
        Assert.Equal(2, bothYes.YesCount);
        Assert.Equal(VoteCountdownMode.Unanimous, bothYes.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, bothYes.RemainingCountdownTicks);

        var beforePass = commit.Step(CoopVoteSession.UnanimousCountdownTicks - 1);
        Assert.False(beforePass.Committed);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);

        var passed = commit.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(passed.Committed);
        Assert.Equal(Yard, commit.LockedBranchId);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
        Assert.Equal(new[] { RunFlowOutput.ForkActionApplied }, passed.ResolveStep!.Value.Outputs);
        Assert.True(commit.IsBranchOpen(Yard));
        Assert.False(commit.IsBranchOpen(Service));
    }

    [Fact]
    public void Coop_PlayersChooseDifferentBranches_TieDoesNotCommitUntilConsensus()
    {
        var commit = CoopCommit(2, out _);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.ChooseBranch(1, Yard));

        VoteSnapshot tie = commit.Vote;
        Assert.Equal(VoteStatus.Active, tie.Status);
        Assert.Equal(FeedYard + ":service", tie.Proposal.TargetId);
        Assert.Equal(1, tie.YesCount);
        Assert.Equal(1, tie.NoCount);
        Assert.Equal(VoteCountdownMode.None, tie.CountdownMode);

        var stuck = commit.Step(CoopVoteSession.SilenceTimeoutTicks + 600);
        Assert.True(stuck.IsNoOp);
        Assert.Equal(VoteStatus.Active, commit.Vote.Status);
        Assert.False(commit.IsLocked);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);
        Assert.False(commit.IsBranchOpen(Service));
        Assert.False(commit.IsBranchOpen(Yard));

        Assert.True(commit.ChooseBranch(1, Service));
        VoteSnapshot agreed = commit.Vote;
        Assert.Equal(2, agreed.YesCount);
        Assert.Equal(VoteCountdownMode.Unanimous, agreed.CountdownMode);

        var passed = commit.Step(CoopVoteSession.SilenceTimeoutTicks + 600 + CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(passed.Committed);
        Assert.Equal(Service, commit.LockedBranchId);
        Assert.True(commit.IsBranchOpen(Service));
        Assert.False(commit.IsBranchOpen(Yard));
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
    }

    [Fact]
    public void AfterCommit_RepeatGatherAndRepeatVoteDoNotReopenOrChangeBranch()
    {
        var commit = SoloCommit(out _);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.Step(CoopVoteSession.UnanimousCountdownTicks).Committed);
        ulong lockedHash = commit.ComputeHash();

        var repeatGather = commit.TryGatherZone();
        Assert.True(repeatGather.IsNoOp);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
        Assert.Equal(lockedHash, commit.ComputeHash());

        var sameTick = commit.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(sameTick.IsNoOp);
        Assert.Equal(lockedHash, commit.ComputeHash());

        commit.SetInSafeZone(0, false);
        Assert.True(commit.Step(CoopVoteSession.UnanimousCountdownTicks + 1).IsNoOp);
        commit.SetInSafeZone(0, true);
        var regathered = commit.Step(CoopVoteSession.UnanimousCountdownTicks + 2);
        Assert.True(regathered.IsNoOp);
        Assert.Null(regathered.ZoneStep);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
        Assert.Equal(Service, commit.LockedBranchId);
        Assert.False(commit.ChooseBranch(0, Service));
        Assert.False(commit.ChooseBranch(0, Yard));

        Assert.False(commit.TryRevote(0, Yard));
        Assert.False(commit.QueueBranchChoice(0, Yard, 100));
        var revisited = commit.Step(CoopVoteSession.UnanimousCountdownTicks + 2 + CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(revisited.IsNoOp);
        Assert.Equal(VoteStatus.Passed, commit.Vote.Status);
        Assert.Equal(Service, commit.LockedBranchId);
        Assert.True(commit.IsBranchOpen(Service));
        Assert.False(commit.IsBranchOpen(Yard));
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
    }

    [Fact]
    public void CancelledVote_ReturnsFlowToStageDayAndRegatherAfterLeavingAllowsFreshVote()
    {
        var commit = SoloCommit(out _);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.True(commit.CancelVote());

        var cancelled = commit.Step(1);

        Assert.NotNull(cancelled.ResolveStep);
        Assert.True(cancelled.ResolveStep!.Value.Accepted);
        Assert.Equal(RunFlowState.StageDay, cancelled.ResolveStep.Value.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.ForkVoteCancelled }, cancelled.ResolveStep.Value.Outputs);
        Assert.False(cancelled.Committed);
        Assert.False(commit.IsLocked);
        Assert.False(commit.IsBranchOpen(Service));
        Assert.False(commit.IsBranchOpen(Yard));
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);

        // The same gathered zone does not reopen the fork on its own.
        var sameGather = commit.Step(2);
        Assert.Null(sameGather.ZoneStep);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
        Assert.False(commit.ChooseBranch(0, Service));

        commit.SetInSafeZone(0, false);
        Assert.True(commit.Step(3).IsNoOp);
        commit.SetInSafeZone(0, true);
        var regathered = commit.Step(4);
        Assert.True(regathered.Opened);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);
        Assert.True(commit.ChooseBranch(0, Service));
        var passed = commit.Step(4 + CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(passed.Committed);
        Assert.Equal(Service, commit.LockedBranchId);
        Assert.True(commit.IsBranchOpen(Service));
        Assert.False(commit.IsBranchOpen(Yard));
    }

    [Fact]
    public void CancelledVote_LeaveAndReenterWithoutIntermediateStep_ReopensFork()
    {
        var commit = SoloCommit(out _);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.True(commit.CancelVote());
        Assert.Equal(RunFlowState.StageDay, commit.Step(1).Flow.State);

        commit.SetInSafeZone(0, false);
        commit.SetInSafeZone(0, true);
        var regathered = commit.Step(2);

        Assert.True(regathered.Opened);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);
    }

    [Fact]
    public void Coop_ThreePlayersStrictMajority_UsesSlowCountdownAndCommits()
    {
        var commit = CoopCommit(3, out _);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.True(commit.ChooseBranch(1, Yard));
        Assert.True(commit.ChooseBranch(2, Service));

        VoteSnapshot snap = commit.Vote;
        Assert.Equal(VoteCountdownMode.Slow, snap.CountdownMode);
        Assert.Equal(CoopVoteSession.SlowCountdownTicks, snap.RemainingCountdownTicks);

        var beforePass = commit.Step(CoopVoteSession.SlowCountdownTicks - 1);
        Assert.False(beforePass.Committed);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);

        var passed = commit.Step(CoopVoteSession.SlowCountdownTicks);
        Assert.True(passed.Committed);
        Assert.Equal(Yard, commit.LockedBranchId);
        Assert.True(commit.IsBranchOpen(Yard));
        Assert.False(commit.IsBranchOpen(Service));
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
    }

    [Fact]
    public void Coop_ThreePlayersMajorityOpposesFirstProposal_DoesNotCommitFirstProposal()
    {
        var commit = CoopCommit(3, out _);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.ChooseBranch(1, Yard));
        Assert.True(commit.ChooseBranch(2, Yard));

        VoteSnapshot snap = commit.Vote;
        Assert.Equal(VoteStatus.Active, snap.Status);
        Assert.Equal(FeedYard + ":service", snap.Proposal.TargetId);
        Assert.Equal(1, snap.YesCount);
        Assert.Equal(2, snap.NoCount);
        Assert.Equal(VoteCountdownMode.None, snap.CountdownMode);
        Assert.Equal(0, snap.RemainingCountdownTicks);

        var afterSlow = commit.Step(CoopVoteSession.SlowCountdownTicks);
        Assert.True(afterSlow.IsNoOp);
        Assert.False(afterSlow.Committed);
        Assert.False(commit.IsLocked);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);
        Assert.False(commit.IsBranchOpen(Service));
        Assert.False(commit.IsBranchOpen(Yard));
    }

    [Fact]
    public void Coop_PlayerLeavesZoneBeforeFirstChooseBranch_RefusesVoteAndReturnsToStageDay()
    {
        var commit = CoopCommit(2, out _);
        Assert.True(commit.Step(0).Opened);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);

        commit.SetInSafeZone(1, false);
        Assert.False(commit.AllActivePlayersInSafeZone);
        Assert.False(commit.ChooseBranch(0, Service));
        Assert.Equal(VoteStatus.Idle, commit.Vote.Status);

        var lost = commit.Step(1);
        Assert.False(lost.Committed);
        Assert.NotNull(lost.ResolveStep);
        Assert.Equal(RunFlowState.StageDay, lost.ResolveStep!.Value.Snapshot.State);
        Assert.Equal(new[] { RunFlowOutput.ForkVoteCancelled }, lost.ResolveStep.Value.Outputs);
        Assert.False(commit.IsLocked);

        commit.SetInSafeZone(1, true);
        var reopened = commit.Step(2);
        Assert.True(reopened.Opened);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.True(commit.ChooseBranch(1, Yard));
        var committed = commit.Step(2 + CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(committed.Committed);
        Assert.Equal(Yard, commit.LockedBranchId);
    }

    [Fact]
    public void Coop_PlayerLeavesZoneDuringActiveVote_CancelsVoteBeforeCommit()
    {
        var commit = CoopCommit(2, out _);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.ChooseBranch(1, Service));
        Assert.Equal(VoteStatus.Active, commit.Vote.Status);

        commit.SetInSafeZone(1, false);
        var cancelled = commit.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.False(cancelled.Committed);
        Assert.NotNull(cancelled.ResolveStep);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
        Assert.Equal(VoteStatus.Cancelled, commit.Vote.Status);
        Assert.False(commit.IsLocked);
    }

    [Fact]
    public void ComputeHash_DistinguishesPerSlotVoteChoices()
    {
        var yesNo = CoopCommit(2, out _);
        Assert.True(yesNo.Step(0).Opened);
        Assert.True(yesNo.ChooseBranch(0, Service));
        Assert.True(yesNo.ChooseBranch(1, Yard));

        var noYes = CoopCommit(2, out _);
        Assert.True(noYes.Step(0).Opened);
        Assert.True(noYes.ChooseBranch(1, Service));
        Assert.True(noYes.ChooseBranch(0, Yard));

        Assert.Equal(yesNo.Vote.YesCount, noYes.Vote.YesCount);
        Assert.Equal(yesNo.Vote.NoCount, noYes.Vote.NoCount);
        Assert.NotEqual(yesNo.ComputeHash(), noYes.ComputeHash());
    }

    [Fact]
    public void Regather_AfterCancelledPlayerLeavesRoster_DoesNotReplayCancellation()
    {
        var commit = CoopCommit(2, out _);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        commit.SetInSafeZone(1, false);
        Assert.Equal(VoteStatus.Cancelled, commit.Step(1).Vote.Status);
        commit.SetParticipant(1, ControllerKind.Remote, false);

        var fresh = commit.Step(2);
        Assert.True(fresh.Opened);
        Assert.Null(fresh.ResolveStep);
        Assert.Equal(RunFlowState.ForkVote, fresh.Flow.State);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.True(commit.Step(2 + CoopVoteSession.UnanimousCountdownTicks).Committed);
        Assert.Equal(Yard, commit.LockedBranchId);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void BriefZoneExit_InvalidatesPendingVoteEvenIfPlayerReturnsBeforeStep(bool poll)
    {
        var commit = CoopCommit(2, out _);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.ChooseBranch(1, Service));
        commit.SetInSafeZone(1, false);
        if (poll) Assert.True(commit.TryGatherZone().IsNoOp);
        commit.SetInSafeZone(1, true);
        Assert.False(commit.ChooseBranch(0, Service));

        var lost = commit.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(VoteStatus.Cancelled, lost.Vote.Status);
        Assert.Equal(RunFlowState.StageDay, lost.Flow.State);
        Assert.False(commit.IsLocked);
        Assert.True(commit.Step(CoopVoteSession.UnanimousCountdownTicks + 1).Opened);
    }

    private static ForkZoneFlowCommit OpenServiceVote(int players = 2)
    {
        var commit = CoopCommit(players, out _);
        Assert.True(commit.Step(0).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        return commit;
    }

    [Fact]
    public void CancelledProposal_CannotRestartBeforeResolution()
    {
        var commit = OpenServiceVote();
        Assert.True(commit.CancelVote());
        Assert.False(commit.ChooseBranch(1, Yard));
        Assert.False(commit.TryRevote(1, Yard));
        Assert.False(commit.QueueBranchChoice(1, Yard, 1));
        Assert.Equal(RunFlowState.StageDay, commit.Step(1).Flow.State);
    }

    [Fact]
    public void Revote_ReverseConsensusNeedsNewChoicesAndFullCountdown()
    {
        var commit = OpenServiceVote();
        Assert.True(commit.ChooseBranch(1, Service));
        commit.Step(89);
        Assert.True(commit.QueueBranchChoice(1, Service, 90));
        Assert.True(commit.TryRevote(1, Yard));
        Assert.Equal(ForkZoneFlowCommit.YardTargetId, commit.Vote.Proposal.TargetId);
        Assert.Equal(2, commit.Vote.SilentCount);
        Assert.Equal(0, commit.Vote.RemainingCountdownTicks);
        Assert.True(commit.ChooseBranch(1, Yard));
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.False(commit.Step(178).Committed);
        Assert.True(commit.Step(179).Committed);
        Assert.Equal(Yard, commit.LockedBranchId);
    }

    [Fact]
    public void InvalidInputsAndLostGatheringCannotChangeVote()
    {
        var commit = OpenServiceVote();
        ulong before = commit.ComputeHash();
        Assert.False(commit.TryRevote(1, "other"));
        Assert.False(commit.QueueBranchChoice(1, "other", 1));
        Assert.False(commit.TryRevote(2, Yard));
        Assert.False(commit.QueueBranchChoice(2, Yard, 1));
        Assert.Equal(before, commit.ComputeHash());
        commit.SetInSafeZone(1, false);
        Assert.False(commit.WithdrawVote(0));
        Assert.False(commit.TryRevote(0, Yard));
        Assert.False(commit.QueueBranchChoice(0, Yard, 1));
    }

    [Theory]
    [InlineData(900)]
    [InlineData(990)]
    public void QueuedOpposition_PrecedesTimeoutAndCommit(int tick)
    {
        var commit = OpenServiceVote();
        Assert.True(commit.QueueBranchChoice(1, Yard, tick));
        var result = commit.Step(990);
        Assert.False(result.Committed);
        Assert.Equal(1, result.Vote.NoCount);
        Assert.Equal(VoteCountdownMode.None, result.Vote.CountdownMode);
    }

    [Fact]
    public void Regather_StillAwayGuestCannotVoteWithoutConfirmedReturn()
    {
        var commit = OpenServiceVote();
        Assert.True(commit.DisconnectParticipant(1));
        commit.SetInSafeZone(1, false);
        commit.Step(1);
        commit.SetParticipant(1, ControllerKind.Remote);
        commit.SetInSafeZone(1, true);
        Assert.True(commit.Step(2).Opened);
        Assert.True(commit.IsDisconnected(1));
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.False(commit.ChooseBranch(1, Yard));
        Assert.False(commit.TryRevote(1, Yard));
        Assert.False(commit.QueueBranchChoice(1, Yard, 3));
        Assert.True(commit.Step(992).Committed);
    }

    [Fact]
    public void ReturnMidVote_DropsQueuedInputButKeepsPriorOpposition()
    {
        var commit = OpenServiceVote();
        Assert.True(commit.ChooseBranch(1, Yard));
        Assert.True(commit.QueueBranchChoice(1, Service, 2));
        Assert.True(commit.DisconnectParticipant(1));
        Assert.False(commit.WithdrawVote(1));
        commit.Step(1);
        Assert.True(commit.ReconnectParticipant(1));
        Assert.False(commit.ReconnectParticipant(1));
        Assert.False(commit.ReconnectParticipant(2));
        Assert.False(commit.Step(990).Committed);
        Assert.Equal(VoteChoice.No, commit.GetVote(1));
        Assert.True(commit.ChooseBranch(1, Service));
        Assert.True(commit.Step(1080).Committed);
    }

    [Fact]
    public void ReturnMidVote_KeepsOriginalSilenceDeadline()
    {
        var commit = OpenServiceVote();
        Assert.True(commit.DisconnectParticipant(1));
        commit.Step(899);
        Assert.True(commit.ReconnectParticipant(1));
        Assert.Equal(1, commit.Step(900).Vote.AbstainedCount);
        Assert.True(commit.Step(990).Committed);
    }

    [Fact]
    public void FourPlayers_OnlyThreeVotesStartMajorityCountdown()
    {
        var commit = OpenServiceVote(4);
        Assert.True(commit.ChooseBranch(1, Service));
        Assert.Equal(VoteCountdownMode.None, commit.Step(300).Vote.CountdownMode);
        Assert.True(commit.ChooseBranch(2, Service));
        Assert.Equal(VoteCountdownMode.Slow, commit.Vote.CountdownMode);
        Assert.False(commit.Step(599).Committed);
        Assert.True(commit.Step(600).Committed);
    }

    [Fact]
    public void LateOpposition_RejoinsPoolAndStopsUnanimousCountdown()
    {
        var commit = OpenServiceVote();
        const int timeout = CoopVoteSession.SilenceTimeoutTicks;
        Assert.Equal(VoteCountdownMode.Unanimous, commit.Step(timeout).Vote.CountdownMode);
        Assert.True(commit.ChooseBranch(1, Yard));
        var tie = commit.Step(timeout + CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(2, tie.Vote.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, tie.Vote.CountdownMode);
        Assert.False(tie.Committed);
    }

    [Fact]
    public void ComputeHash_DistinguishesSilenceRestartedByWithdrawal()
    {
        var silent = OpenServiceVote();
        var withdrawn = OpenServiceVote();
        silent.Step(100);
        withdrawn.Step(100);
        Assert.True(withdrawn.ChooseBranch(1, Yard));
        Assert.True(withdrawn.WithdrawVote(1));
        Assert.Equal(silent.Vote, withdrawn.Vote);
        Assert.NotEqual(silent.ComputeHash(), withdrawn.ComputeHash());

        const int deadline = CoopVoteSession.SilenceTimeoutTicks + CoopVoteSession.UnanimousCountdownTicks;
        Assert.True(silent.Step(deadline).Committed);
        Assert.False(withdrawn.Step(deadline).Committed);
        Assert.True(withdrawn.Step(deadline + 100).Committed);
    }

    [Fact]
    public void ComputeHash_DistinguishesAbstentionsWithIdenticalChoicesAndNoRunningTimers()
    {
        static ForkZoneFlowCommit CancelWithOneAbstention(int lateSlot)
        {
            var commit = OpenServiceVote(3);
            commit.Step(100);
            Assert.True(commit.ChooseBranch(lateSlot, Yard));
            Assert.True(commit.WithdrawVote(lateSlot));
            Assert.Equal(1, commit.Step(CoopVoteSession.SilenceTimeoutTicks).Vote.AbstainedCount);
            Assert.True(commit.CancelVote());
            return commit;
        }

        var a = CancelWithOneAbstention(1);
        var b = CancelWithOneAbstention(2);
        Assert.Equal(a.Vote, b.Vote);
        for (int slot = 0; slot < 3; slot++)
            Assert.Equal(a.GetVote(slot), b.GetVote(slot));
        Assert.False(a.IsAbstained(1));
        Assert.True(b.IsAbstained(1));
        Assert.NotEqual(a.ComputeHash(), b.ComputeHash());
    }

    [Fact]
    public void ComputeHash_DistinguishesDisconnectAndQueuedInput()
    {
        var commit = OpenServiceVote();
        ulong initial = commit.ComputeHash();
        Assert.True(commit.QueueBranchChoice(1, Yard, 30));
        Assert.NotEqual(initial, commit.ComputeHash());
        Assert.True(commit.DisconnectParticipant(1));
        Assert.NotEqual(initial, commit.ComputeHash());
        Assert.False(commit.ChooseBranch(1, Service));
    }

    [Fact]
    public void FourPlayers_PassageHashIsOrderIndependentAndSurvivesRosterChanges()
    {
        var a = OpenServiceVote(4);
        var b = OpenServiceVote(4);
        foreach (var commit in new[] { a, b })
        {
            for (int slot = 1; slot < 4; slot++)
                Assert.True(commit.ChooseBranch(slot, Service));
            Assert.True(commit.Step(CoopVoteSession.UnanimousCountdownTicks).Committed);
        }

        for (int slot = 0; slot < 4; slot++)
        {
            Assert.True(a.TryPassThrough(slot, Service));
            Assert.True(b.TryPassThrough(3 - slot, Service));
            Assert.False(a.TryPassThrough(slot, Yard));
            if (slot < 3) Assert.NotEqual(a.ComputeHash(), b.ComputeHash());
        }
        Assert.Equal(a.ComputeHash(), b.ComputeHash());
        a.SetParticipant(0, ControllerKind.Local, false);
        Assert.True(a.HasPlayerPassed(0));
        Assert.False(a.IsBranchOpen(Yard));
    }

    [Fact]
    public void ReplacingNpcWithHumanRequiresFreshZoneMembership()
    {
        var commit = CoopCommit(1, out _);
        commit.SetParticipant(1, ControllerKind.Ai);
        commit.SetInSafeZone(1, true);
        commit.SetParticipant(1, ControllerKind.Remote);
        Assert.False(commit.Step(0).Opened);
        commit.SetInSafeZone(1, true);
        Assert.True(commit.Step(1).Opened);
    }

    [Fact]
    public void InvalidBranchUnknownPlayerAndNpcCannotStartTheVote()
    {
        var commit = new ForkZoneFlowCommit(StageDay());
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetParticipant(5, ControllerKind.Ai);
        commit.SetInSafeZone(0, true);
        commit.SetInSafeZone(5, true);
        Assert.True(commit.TryGatherZone().Opened);

        Assert.False(commit.ChooseBranch(0, "shortcut"));
        Assert.False(commit.ChooseBranch(0, string.Empty));
        Assert.False(commit.ChooseBranch(0, "fork.m3.feed_yard:service"));
        Assert.False(commit.ChooseBranch(1, Service));
        Assert.False(commit.ChooseBranch(5, Service));
        Assert.Equal(VoteStatus.Idle, commit.Vote.Status);

        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.Equal(VoteStatus.Active, commit.Vote.Status);
        Assert.Equal(VoteCategory.IrreversibleFork, commit.Vote.Proposal.Category);
        Assert.Equal(FeedYard + ":yard", commit.Vote.Proposal.TargetId);
    }

    [Fact]
    public void NpcOnlyZoneNeverOpensTheFork()
    {
        var commit = new ForkZoneFlowCommit(StageDay());
        commit.SetParticipant(3, ControllerKind.Ai);
        commit.SetInSafeZone(3, true);

        var step = commit.Step(0);

        Assert.True(step.IsNoOp);
        Assert.False(commit.AllActivePlayersInSafeZone);
        Assert.False(commit.IsOpened);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
    }

    [Fact]
    public void HashAndBranchChoiceAreDeterministic()
    {
        (ulong Hash, string Branch) RunSolo(string branch)
        {
            var commit = SoloCommit(out _);
            commit.SetInSafeZone(0, true);
            Assert.True(commit.Step(0).Opened);
            Assert.True(commit.ChooseBranch(0, branch));
            Assert.True(commit.Step(CoopVoteSession.UnanimousCountdownTicks).Committed);
            return (commit.ComputeHash(), commit.LockedBranchId);
        }

        (ulong Hash, string Branch) RunCoop()
        {
            var commit = CoopCommit(2, out _);
            Assert.True(commit.Step(0).Opened);
            Assert.True(commit.ChooseBranch(1, Yard));
            Assert.True(commit.ChooseBranch(0, Yard));
            Assert.True(commit.Step(CoopVoteSession.UnanimousCountdownTicks).Committed);
            return (commit.ComputeHash(), commit.LockedBranchId);
        }

        var serviceA = RunSolo(Service);
        var serviceB = RunSolo(Service);
        var yard = RunSolo(Yard);
        var coopA = RunCoop();
        var coopB = RunCoop();

        Assert.Equal(serviceA, serviceB);
        Assert.Equal(coopA, coopB);
        Assert.NotEqual(serviceA.Hash, yard.Hash);
        Assert.Equal(Service, serviceA.Branch);
        Assert.Equal(Yard, yard.Branch);
        Assert.Equal(Yard, coopA.Branch);
    }

    private static ForkZoneFlowCommit SoloCommit(out int humanCount)
    {
        humanCount = 1;
        var commit = new ForkZoneFlowCommit(StageDay());
        commit.SetParticipant(0, ControllerKind.Local);
        return commit;
    }

    private static ForkZoneFlowCommit CoopCommit(int players, out int humanCount)
    {
        humanCount = players;
        var commit = new ForkZoneFlowCommit(StageDay());
        for (int slot = 0; slot < players; slot++)
            commit.SetParticipant(slot, slot == 0 ? ControllerKind.Local : ControllerKind.Remote);
        for (int slot = 0; slot < players; slot++)
            commit.SetInSafeZone(slot, true);
        return commit;
    }

    private static RunFlowSnapshot StageDay()
    {
        var prologue = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(prologue, RunFlowInput.PrologueCompleted()).Snapshot;
    }
}
