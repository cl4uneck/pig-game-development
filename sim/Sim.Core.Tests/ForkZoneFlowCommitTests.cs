using System;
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

    private static RunFlowSnapshot AdvanceToDay(RunFlowSnapshot start, int targetDay)
    {
        RunFlowSnapshot flow = start;
        while (flow.Day < targetDay)
        {
            flow = AdvanceToFreeTime(flow);
            flow = RunFlow.Apply(flow, RunFlowInput.SleepAccepted()).Snapshot;
            flow = RunFlow.Apply(flow, RunFlowInput.SaveWritten()).Snapshot;
        }
        return flow;
    }

    private static RunFlowSnapshot AdvanceToFreeTime(RunFlowSnapshot flow)
    {
        while (flow.Phase < DayPhase.FreeTime)
            flow = RunFlow.Apply(flow, RunFlowInput.PhaseBoundary(flow.Phase + 1)).Snapshot;
        return flow;
    }

    private static RunFlowSnapshot WithStageAndWariness(RunFlowSnapshot flow, int stage, int wariness)
    {
        while (flow.Stage < stage)
            flow = RunFlow.Apply(flow, RunFlowInput.StageTransition(byVote: true)).Snapshot;
        for (int i = 0; i < wariness; i++)
        {
            flow = RunFlow.Apply(flow, RunFlowInput.FarmBoundaryCrossed()).Snapshot;
            flow = RunFlow.Apply(flow, RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Returned)).Snapshot;
        }
        return flow;
    }

    private static DayPhaseClock TestPhaseClock() => new DayPhaseClock(10, 10, 10, 10);

    private static ForkZoneFlowCommit HostFork(HostDayClock host)
    {
        var commit = ForkZoneFlowCommit.CreateForHost(host);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);
        return commit;
    }

    [Fact]
    public void LateGatherCommitsAtSameInstant()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = ForkZoneFlowCommit.CreateForHost(host);
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: 90);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.False(commit.Step(host.TotalTicks).Committed);
        Assert.Equal(90, commit.Vote.OpenedAtTick);
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: 89);
        Assert.False(commit.Step(host.TotalTicks).Committed);
        host.Step(PlayMode.Solo, overlayOpen: false);
        Assert.True(commit.Step(host.TotalTicks).Committed);
    }

    [Fact]
    public void HostBound_LateAgreementStartsFullCountdownAtInputTick()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        commit.SetParticipant(1, ControllerKind.Remote);
        commit.SetInSafeZone(1, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 90);
        Assert.True(commit.ChooseBranch(1, Service));
        Assert.False(commit.Step(host.TotalTicks).Committed);
        Assert.Equal(90, commit.Vote.RemainingCountdownTicks);
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 90);
        Assert.True(commit.Step(host.TotalTicks).Committed);
    }

    [Fact]
    public void VoteAgesDuringPauseIfFutureTickProvided()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        host.Step(PlayMode.Solo, overlayOpen: true, ticks: 90);
        Assert.Equal(0, host.TotalTicks);
        ulong before = commit.ComputeHash();
        Assert.Throws<ArgumentOutOfRangeException>(() => commit.Step(90));
        Assert.Equal(before, commit.ComputeHash());
        Assert.False(commit.Step(host.TotalTicks).Committed);
        Assert.Equal(RunFlowState.ForkVote, host.Flow.State);
    }

    [Fact]
    public void ReentryAdoptsWrongVote()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: 89);
        Assert.False(commit.Step(host.TotalTicks).Committed);
        Assert.True(host.Apply(RunFlowInput.VoteResolved(false)).Accepted);
        Assert.True(host.Apply(RunFlowInput.ForkZoneGathered()).Accepted);
        var replacement = host.Flow;
        host.Step(PlayMode.Solo, overlayOpen: false);
        var result = commit.Step(host.TotalTicks);
        Assert.False(result.Committed);
        Assert.Null(result.ResolveStep);
        Assert.Same(replacement, host.Flow);
        Assert.False(commit.IsLocked);
        Assert.False(commit.ChooseBranch(0, Service));
        Assert.Equal(VoteStatus.Cancelled, commit.Vote.Status);
        Assert.True(commit.Step(host.TotalTicks).IsNoOp);
    }

    [Fact]
    public void HostBound_ReplacementInvalidatesInputAndHashBeforeNextPoll()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        ulong before = commit.ComputeHash();
        Assert.True(host.Apply(RunFlowInput.VoteResolved(false)).Accepted);
        Assert.True(host.Apply(RunFlowInput.ForkZoneGathered()).Accepted);
        Assert.NotEqual(before, commit.ComputeHash());
        Assert.False(commit.IsVoteOpen);
        Assert.False(commit.ChooseBranch(0, Service));
        Assert.False(commit.QueueBranchChoice(0, Service, 1));
        Assert.False(commit.TryRevote(0, Service));
        Assert.True(commit.TryGatherZone().IsNoOp);
        Assert.True(commit.Step(0).IsNoOp);
        Assert.Equal(RunFlowState.ForkVote, host.Flow.State);
    }

    [Fact]
    public void HostBound_QueuedDeadlineObjectionPrecedesTimerDuringCatchUp()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.True(commit.QueueBranchChoice(0, Service, 90));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: 90);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.False(commit.Step(host.TotalTicks).Committed);
        Assert.Equal(VoteChoice.Yes, commit.GetVote(0));
        Assert.Equal(90, commit.Vote.RemainingCountdownTicks);
    }

    [Fact]
    public void HostBound_QueueBranchChoice_RejectsPastHostTick()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: 50);

        Assert.False(commit.QueueBranchChoice(0, Service, 10));

        host.Step(PlayMode.Solo, overlayOpen: false, ticks: 40);
        var result = commit.Step(host.TotalTicks);
        Assert.True(result.Committed);
        Assert.Equal(Yard, commit.LockedBranchId);
        Assert.Equal(VoteChoice.Yes, commit.GetVote(0));
    }

    [Fact]
    public void HostBound_QueueBranchChoice_AtElapsedDeadline_RejectsAndPreservesPassedVote()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);

        Assert.False(commit.QueueBranchChoice(0, Service, CoopVoteSession.UnanimousCountdownTicks));

        var result = commit.Step(host.TotalTicks);
        Assert.True(result.Committed);
        Assert.Equal(Yard, commit.LockedBranchId);
        Assert.Equal(VoteChoice.Yes, commit.GetVote(0));
    }

    [Fact]
    public void HostBound_DisconnectParticipant_BeforeStep_PreservesElapsedQueuedVote()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        commit.SetParticipant(1, ControllerKind.Remote);
        commit.SetInSafeZone(1, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.QueueBranchChoice(1, Yard, 50));
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 100);

        Assert.True(commit.DisconnectParticipant(1));

        var result = commit.Step(host.TotalTicks);
        Assert.False(result.Committed);
        Assert.Equal(VoteChoice.No, commit.GetVote(1));
        Assert.Equal(1, result.Vote.NoCount);
    }

    [Fact]
    public void StaleSnapshotResolvesDifferentStage()
    {
        var commit = CoopCommit(1, out _);
        var gathered = commit.TryGatherZone();
        Assert.True(commit.ChooseBranch(0, Yard));
        var cancel = RunFlow.Apply(gathered.Flow, RunFlowInput.VoteResolved(false));
        var stage = RunFlow.Apply(cancel.Snapshot, RunFlowInput.StageTransition(byVote: true));
        Assert.Equal(2, stage.Snapshot.Stage);
        var replacement = RunFlow.Apply(stage.Snapshot, RunFlowInput.ForkZoneGathered()).Snapshot;
        var result = commit.Step(replacement, 90);
        Assert.False(result.Committed);
        Assert.Null(result.ResolveStep);
        Assert.Same(replacement, result.Flow);
        Assert.False(commit.IsLocked);
        Assert.False(commit.TryGatherZone(stage.Snapshot).Opened);
    }

    [Fact]
    public void LostOriginInHash()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var stale = HostFork(host);
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: 40);
        Assert.True(host.Apply(RunFlowInput.SleepAccepted()).Accepted);
        Assert.True(host.Apply(RunFlowInput.SaveWritten()).Accepted);
        Assert.True(stale.Step(host.TotalTicks).IsNoOp);
        var fresh = HostFork(host);
        Assert.NotEqual(stale.ComputeHash(), fresh.ComputeHash());
        Assert.False(stale.TryGatherZone().Opened);
        Assert.True(fresh.TryGatherZone().Opened);
    }

    [Fact]
    public void HostBound_PhaseBoundaryDuringForkVote_PreservesNewPhaseDayStageAndWariness()
    {
        RunFlowSnapshot initial = WithStageAndWariness(AdvanceToDay(StageDay(), 5), stage: 2, wariness: 3);
        var host = new HostDayClock(TestPhaseClock(), initialFlow: initial);
        var commit = ForkZoneFlowCommit.CreateForHost(host);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);

        var gathered = commit.Step(host.TotalTicks);
        Assert.True(gathered.Opened);
        Assert.Equal(RunFlowState.ForkVote, host.Flow.State);
        Assert.Equal(DayPhase.Feeding, host.Flow.Phase);

        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.IsVoteOpen);

        // Cross Feeding -> Inspection -> Freedom while ForkVote is active.
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 20);
        Assert.Equal(RunFlowState.ForkVote, host.Flow.State);
        Assert.Equal(DayPhase.Freedom, host.Flow.Phase);
        Assert.Equal(DayPhase.Freedom, commit.Flow.Phase);

        // Finish unanimous countdown (90 ticks from tick 0; host is at tick 20).
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 70);
        var resolved = commit.Step(host.TotalTicks);

        Assert.True(resolved.Committed);
        Assert.Equal(RunFlowState.StageDay, host.Flow.State);
        Assert.Equal(DayPhase.FreeTime, host.Flow.Phase);
        Assert.Equal(5, host.Flow.Day);
        Assert.Equal(2, host.Flow.Stage);
        Assert.Equal(3, host.Flow.Wariness);
        Assert.Equal(Service, commit.LockedBranchId);
        Assert.False(commit.IsVoteOpen);
    }

    [Fact]
    public void HostBound_ExternalRunEndedDuringForkVote_DoesNotRollbackAndCancelsVote()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = ForkZoneFlowCommit.CreateForHost(host);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.Step(host.TotalTicks).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.IsVoteOpen);

        Assert.True(host.Apply(RunFlowInput.AbandonRunAccepted()).Accepted);
        Assert.Equal(RunFlowState.RunEnded, host.Flow.State);
        Assert.False(commit.IsVoteOpen);
        Assert.False(commit.ChooseBranch(0, Yard));

        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);
        var result = commit.Step(host.TotalTicks);

        Assert.False(result.Committed);
        Assert.Null(result.ResolveStep);
        Assert.Equal(RunFlowState.RunEnded, host.Flow.State);
        Assert.Equal(RunEndReason.Abandoned, host.Flow.EndReason);
        Assert.Equal(VoteStatus.Cancelled, commit.Vote.Status);
        Assert.False(commit.IsLocked);
        Assert.True(commit.TryGatherZone().IsNoOp);
    }

    [Fact]
    public void HostBound_ExternalSessionClosedDuringForkVote_DoesNotRollbackAndCancelsVote()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = ForkZoneFlowCommit.CreateForHost(host);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.Step(host.TotalTicks).Opened);
        Assert.True(commit.ChooseBranch(0, Service));

        Assert.True(host.Apply(RunFlowInput.HostExited()).Accepted);
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 10);
        var result = commit.Step(host.TotalTicks);

        Assert.False(result.Committed);
        Assert.Null(result.ResolveStep);
        Assert.Equal(RunFlowState.SessionClosed, host.Flow.State);
        Assert.Equal(VoteStatus.Cancelled, commit.Vote.Status);
        Assert.False(commit.IsLocked);
        Assert.False(commit.IsVoteOpen);
    }

    [Fact]
    public void HostBound_ExternalDayAdvance_PreventsOpeningAndDoesNotRollback()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = ForkZoneFlowCommit.CreateForHost(host);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);

        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 40);
        Assert.True(host.Apply(RunFlowInput.SleepAccepted()).Accepted);
        Assert.True(host.Apply(RunFlowInput.SaveWritten()).Accepted);
        Assert.Equal(2, host.Flow.Day);

        var gathered = commit.TryGatherZone();
        Assert.True(gathered.IsNoOp);
        Assert.Equal(RunFlowState.StageDay, host.Flow.State);
        Assert.Equal(2, host.Flow.Day);
        Assert.False(commit.IsOpened);

        var stepped = commit.Step(host.TotalTicks);
        Assert.True(stepped.IsNoOp);
        Assert.Equal(RunFlowState.StageDay, host.Flow.State);
        Assert.Equal(2, host.Flow.Day);
    }

    [Fact]
    public void HostBound_ExternalGenerationChangeDuringForkVote_CancelsVoteAndDoesNotCommit()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = ForkZoneFlowCommit.CreateForHost(host);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.Step(host.TotalTicks).Opened);
        Assert.True(commit.ChooseBranch(0, Service));

        Assert.True(host.Apply(RunFlowInput.AbandonRunAccepted()).Accepted);
        Assert.True(host.Apply(RunFlowInput.LegacyRecorded(continueLineage: true)).Accepted);
        Assert.True(host.Apply(RunFlowInput.LayoutAccepted()).Accepted);
        Assert.True(host.Apply(RunFlowInput.PrologueCompleted()).Accepted);
        Assert.Equal(2, host.Flow.Generation);
        Assert.Equal(RunFlowState.StageDay, host.Flow.State);

        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);
        var result = commit.Step(host.TotalTicks);
        Assert.False(result.Committed);
        Assert.False(result.Opened);
        Assert.Null(result.ResolveStep);
        Assert.Equal(2, host.Flow.Generation);
        Assert.Equal(RunFlowState.StageDay, host.Flow.State);
        Assert.Equal(VoteStatus.Cancelled, commit.Vote.Status);
        Assert.False(commit.IsLocked);
    }

    [Fact]
    public void HostBound_AfterNormalCancel_SameZoneDoesNotReopen()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = ForkZoneFlowCommit.CreateForHost(host);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.Step(host.TotalTicks).Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.True(commit.CancelVote());
        Assert.False(commit.IsVoteOpen);

        host.Step(PlayMode.OnlineHost, overlayOpen: false);
        Assert.Equal(RunFlowState.StageDay, commit.Step(host.TotalTicks).Flow.State);
        host.Step(PlayMode.OnlineHost, overlayOpen: false);
        var repeat = commit.Step(host.TotalTicks);
        Assert.True(repeat.IsNoOp);
        Assert.Equal(RunFlowState.StageDay, host.Flow.State);
    }

    [Fact]
    public void SnapshotOverload_OnHostBoundCommit_ThrowsInvalidOperationException()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = ForkZoneFlowCommit.CreateForHost(host);
        Assert.Throws<InvalidOperationException>(() => commit.TryGatherZone(host.Flow));
        Assert.Throws<InvalidOperationException>(() => commit.Step(host.Flow, host.TotalTicks));
    }

    [Fact]
    public void SnapshotOverload_PhaseBoundaryDuringForkVote_PreservesNewPhaseDayStageAndWariness()
    {
        RunFlowSnapshot initial = WithStageAndWariness(AdvanceToDay(StageDay(), 7), stage: 3, wariness: 2);
        var commit = new ForkZoneFlowCommit(initial);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);

        var gathered = commit.TryGatherZone(initial);
        Assert.True(gathered.Opened);
        RunFlowSnapshot voting = gathered.Flow;
        Assert.True(commit.ChooseBranch(0, Yard));

        RunFlowSnapshot freedom = RunFlow.Apply(
            RunFlow.Apply(voting, RunFlowInput.PhaseBoundary(DayPhase.Inspection)).Snapshot,
            RunFlowInput.PhaseBoundary(DayPhase.Freedom)).Snapshot;

        var resolved = commit.Step(freedom, CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(resolved.Committed);
        Assert.Equal(RunFlowState.StageDay, resolved.Flow.State);
        Assert.Equal(DayPhase.Freedom, resolved.Flow.Phase);
        Assert.Equal(7, resolved.Flow.Day);
        Assert.Equal(3, resolved.Flow.Stage);
        Assert.Equal(2, resolved.Flow.Wariness);
        Assert.Equal(Yard, commit.LockedBranchId);
    }

    [Theory]
    [InlineData(RunFlowState.DeathTag)]
    [InlineData(RunFlowState.NightWrite)]
    [InlineData(RunFlowState.EscapeAttempt)]
    [InlineData(RunFlowState.RunEnded)]
    [InlineData(RunFlowState.SessionClosed)]
    public void SnapshotOverload_ExternalNonForkStates_DoNotRollbackAndCancelPendingVote(RunFlowState target)
    {
        RunFlowSnapshot baseFlow = StageDay();
        var commit = new ForkZoneFlowCommit(baseFlow);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.TryGatherZone(baseFlow).Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.IsVoteOpen);

        RunFlowSnapshot external = target switch
        {
            RunFlowState.DeathTag => RunFlow.Apply(
                RunFlow.Apply(baseFlow, RunFlowInput.FarmBoundaryCrossed()).Snapshot,
                RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Died)).Snapshot,
            RunFlowState.NightWrite => RunFlow.Apply(AdvanceToFreeTime(baseFlow), RunFlowInput.SleepAccepted()).Snapshot,
            RunFlowState.EscapeAttempt => RunFlow.Apply(baseFlow, RunFlowInput.FarmBoundaryCrossed()).Snapshot,
            RunFlowState.RunEnded => RunFlow.Apply(baseFlow, RunFlowInput.AbandonRunAccepted()).Snapshot,
            RunFlowState.SessionClosed => RunFlow.Apply(baseFlow, RunFlowInput.HostExited()).Snapshot,
            _ => throw new ArgumentOutOfRangeException(nameof(target))
        };

        var stepped = commit.Step(external, CoopVoteSession.UnanimousCountdownTicks);
        Assert.False(stepped.Committed);
        Assert.Null(stepped.ResolveStep);
        Assert.Equal(target, stepped.Flow.State);
        Assert.Equal(target, commit.Flow.State);
        Assert.Equal(VoteStatus.Cancelled, commit.Vote.Status);
        Assert.False(commit.IsVoteOpen);
        Assert.False(commit.IsLocked);

        var gathered = commit.TryGatherZone(external);
        Assert.True(gathered.IsNoOp);
        Assert.Equal(target, gathered.Flow.State);
    }

    [Fact]
    public void SnapshotOverload_ExternalDayOrGenerationChange_DoesNotRollbackOrOpen()
    {
        RunFlowSnapshot day1 = StageDay();
        RunFlowSnapshot day2 = AdvanceToDay(day1, 2);
        RunFlowSnapshot gen2 = RunFlow.Apply(
            RunFlow.Apply(
                RunFlow.Apply(
                    RunFlow.Apply(day1, RunFlowInput.AbandonRunAccepted()).Snapshot,
                    RunFlowInput.LegacyRecorded(true)).Snapshot,
                RunFlowInput.LayoutAccepted()).Snapshot,
            RunFlowInput.PrologueCompleted()).Snapshot;

        var idleDay1 = new ForkZoneFlowCommit(day1);
        idleDay1.SetParticipant(0, ControllerKind.Local);
        idleDay1.SetInSafeZone(0, true);
        Assert.True(idleDay1.TryGatherZone(day2).IsNoOp);
        Assert.Equal(2, idleDay1.Flow.Day);
        Assert.False(idleDay1.IsOpened);

        var votingDay1 = new ForkZoneFlowCommit(day1);
        votingDay1.SetParticipant(0, ControllerKind.Local);
        votingDay1.SetInSafeZone(0, true);
        Assert.True(votingDay1.TryGatherZone(day1).Opened);
        Assert.True(votingDay1.ChooseBranch(0, Service));

        var genResult = votingDay1.Step(gen2, CoopVoteSession.UnanimousCountdownTicks);
        Assert.False(genResult.Committed);
        Assert.False(genResult.Opened);
        Assert.Equal(2, genResult.Flow.Generation);
        Assert.Equal(RunFlowState.StageDay, genResult.Flow.State);
        Assert.Equal(VoteStatus.Cancelled, votingDay1.Vote.Status);
        Assert.False(votingDay1.IsLocked);
    }

    [Fact]
    public void Day180_PhaseBoundaryAndExternalEnd_BehaveWithoutRollback()
    {
        RunFlowSnapshot day180 = AdvanceToDay(StageDay(), RunScoringCalculator.MaxFarmDays);
        Assert.Equal(180, day180.Day);

        var commit = new ForkZoneFlowCommit(day180);
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetInSafeZone(0, true);
        var gathered = commit.TryGatherZone(day180);
        Assert.True(gathered.Opened);
        Assert.True(commit.ChooseBranch(0, Service));

        RunFlowSnapshot freeTime180 = AdvanceToFreeTime(gathered.Flow);
        var resolved = commit.Step(freeTime180, CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(resolved.Committed);
        Assert.Equal(180, resolved.Flow.Day);
        Assert.Equal(DayPhase.FreeTime, resolved.Flow.Phase);
        Assert.Equal(RunFlowState.StageDay, resolved.Flow.State);
        Assert.Equal(Service, commit.LockedBranchId);

        // External DeathTag and RunEnded on Day 180 never roll back.
        var abortCommit = new ForkZoneFlowCommit(day180);
        abortCommit.SetParticipant(0, ControllerKind.Local);
        abortCommit.SetInSafeZone(0, true);
        Assert.True(abortCommit.TryGatherZone(day180).Opened);
        RunFlowSnapshot death180 = RunFlow.Apply(
            RunFlow.Apply(day180, RunFlowInput.FarmBoundaryCrossed()).Snapshot,
            RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Died)).Snapshot;
        var deathRes = abortCommit.Step(death180, 10);
        Assert.False(deathRes.Committed);
        Assert.Null(deathRes.ResolveStep);
        Assert.Equal(RunFlowState.DeathTag, deathRes.Flow.State);
        Assert.Equal(180, deathRes.Flow.Day);
    }

    [Theory]
    [InlineData((ControllerKind)99)]
    [InlineData((ControllerKind)(-1))]
    public void SetParticipant_InvalidControllerKind_ThrowsArgumentOutOfRangeException(ControllerKind kind)
    {
        var commit = new ForkZoneFlowCommit(StageDay());
        Assert.Throws<ArgumentOutOfRangeException>(() => commit.SetParticipant(0, kind));
    }

    [Fact]
    public void SetParticipant_Bot_CountsAsActiveParticipantAndVotes()
    {
        var commit = new ForkZoneFlowCommit(StageDay());
        commit.SetParticipant(0, ControllerKind.Local);
        commit.SetParticipant(1, ControllerKind.Bot);
        commit.SetInSafeZone(0, true);
        Assert.False(commit.AllActivePlayersInSafeZone);
        Assert.True(commit.Step(0).IsNoOp);

        commit.SetInSafeZone(1, true);
        Assert.True(commit.AllActivePlayersInSafeZone);
        Assert.True(commit.Step(1).Opened);
        Assert.True(commit.IsEligibleVoter(1));
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.False(commit.Step(91).Committed);
        Assert.True(commit.ChooseBranch(1, Service));
        Assert.True(commit.Step(181).Committed);
        Assert.Equal(Service, commit.LockedBranchId);
    }

    [Fact]
    public void IsVoteOpen_TracksActiveVoteStateThroughLifecycle()
    {
        var commit = SoloCommit(out _);
        Assert.False(commit.IsOpened);
        Assert.False(commit.IsVoteOpen);

        commit.SetInSafeZone(0, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.IsOpened);
        Assert.False(commit.IsVoteOpen);

        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.IsOpened);
        Assert.True(commit.IsVoteOpen);

        Assert.True(commit.CancelVote());
        Assert.True(commit.IsOpened);
        Assert.False(commit.IsVoteOpen);

        Assert.Equal(RunFlowState.StageDay, commit.Step(1).Flow.State);
        Assert.True(commit.IsOpened);
        Assert.False(commit.IsVoteOpen);

        commit.SetInSafeZone(0, false);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.Step(2).Opened);
        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.True(commit.IsVoteOpen);
        Assert.True(commit.Step(2 + CoopVoteSession.UnanimousCountdownTicks).Committed);
        Assert.True(commit.IsOpened);
        Assert.True(commit.IsLocked);
        Assert.False(commit.IsVoteOpen);
    }

    [Fact]
    public void HostBound_SetParticipantLeave_PreservesElapsedQueuedVoteAndStartsCountdownAtHostTick()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        commit.SetParticipant(1, ControllerKind.Remote);
        commit.SetInSafeZone(1, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.QueueBranchChoice(1, Yard, 50));
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 100);

        commit.SetParticipant(1, ControllerKind.Remote, isActive: false);

        Assert.Equal(VoteStatus.Active, commit.Vote.Status);
        Assert.Equal(VoteCountdownMode.Unanimous, commit.Vote.CountdownMode);
        Assert.Equal(1, commit.Vote.VotingPoolCount);
        Assert.Equal(1, commit.Vote.YesCount);
        Assert.Equal(0, commit.Vote.NoCount);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, commit.Vote.RemainingCountdownTicks);
        Assert.False(commit.Step(host.TotalTicks).Committed);

        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks - 1);
        Assert.False(commit.Step(host.TotalTicks).Committed);
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 1);
        var result = commit.Step(host.TotalTicks);
        Assert.True(result.Committed);
        Assert.Equal(Service, commit.LockedBranchId);
    }

    [Fact]
    public void HostBound_SetParticipantJoin_AfterUnanimousDeadline_PreservesPassedVote()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);

        commit.SetParticipant(1, ControllerKind.Remote);

        Assert.Equal(VoteStatus.Passed, commit.Vote.Status);
        var result = commit.Step(host.TotalTicks);
        Assert.True(result.Committed);
        Assert.Equal(VoteStatus.Passed, result.Vote.Status);
        Assert.Equal(Service, commit.LockedBranchId);
        Assert.Equal(RunFlowState.StageDay, host.Flow.State);
    }

    [Fact]
    public void HostBound_IncompleteRosterBetweenSteps_CannotPassOnNextRosterRefresh()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));

        commit.SetParticipant(1, ControllerKind.Remote);
        commit.SetParticipant(1, ControllerKind.Remote, isActive: false);
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);
        commit.SetParticipant(0, ControllerKind.Local);

        var lost = commit.Step(host.TotalTicks);
        Assert.False(lost.Committed);
        Assert.Equal(VoteStatus.Cancelled, lost.Vote.Status);
        Assert.Equal(RunFlowState.StageDay, lost.Flow.State);
        var fresh = commit.Step(host.TotalTicks);
        Assert.True(fresh.Opened);
        Assert.Null(fresh.ResolveStep);
        Assert.Equal(VoteStatus.Idle, fresh.Vote.Status);
        Assert.True(commit.ChooseBranch(0, Yard));
    }

    [Fact]
    public void HostBound_SetParticipantJoin_RestartsSilenceWindowAtFreshGathering()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        commit.SetParticipant(1, ControllerKind.Remote);
        commit.SetInSafeZone(1, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.ChooseBranch(1, Yard));
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 500);

        commit.SetParticipant(2, ControllerKind.Remote);
        commit.SetInSafeZone(2, true);
        Assert.Equal(VoteStatus.Cancelled, commit.Step(host.TotalTicks).Vote.Status);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.ChooseBranch(1, Yard));

        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 400);
        Assert.True(commit.DisconnectParticipant(2));
        Assert.False(commit.IsAbstained(2));

        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: CoopVoteSession.SilenceTimeoutTicks - 401);
        Assert.True(commit.ReconnectParticipant(2));
        Assert.False(commit.IsAbstained(2));

        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 1);
        Assert.True(commit.DisconnectParticipant(2));
        Assert.True(commit.IsAbstained(2));
    }

    [Fact]
    public void HostBound_SetInSafeZoneFalse_AfterUnanimousDeadline_PreservesPassedVote()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        commit.SetParticipant(1, ControllerKind.Remote);
        commit.SetInSafeZone(1, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.ChooseBranch(1, Service));
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);

        commit.SetInSafeZone(1, false);

        Assert.Equal(VoteStatus.Passed, commit.Vote.Status);
        var result = commit.Step(host.TotalTicks);
        Assert.True(result.Committed);
        Assert.Equal(VoteStatus.Passed, result.Vote.Status);
        Assert.Equal(Service, commit.LockedBranchId);
        Assert.True(commit.IsBranchOpen(Service));
        Assert.False(commit.IsBranchOpen(Yard));
        Assert.Equal(RunFlowState.StageDay, host.Flow.State);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void HostBound_SetInSafeZoneFalse_BeforeUnanimousDeadline_CancelsVote(bool returnAndRefreshRoster)
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        commit.SetParticipant(1, ControllerKind.Remote);
        commit.SetInSafeZone(1, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        Assert.True(commit.ChooseBranch(1, Service));
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks - 1);

        commit.SetInSafeZone(1, false);
        if (returnAndRefreshRoster)
            commit.SetInSafeZone(1, true);
        host.Step(PlayMode.OnlineHost, overlayOpen: false, ticks: 1);
        if (returnAndRefreshRoster)
            commit.SetParticipant(0, ControllerKind.Local);

        var result = commit.Step(host.TotalTicks);
        Assert.False(result.Committed);
        Assert.Equal(VoteStatus.Cancelled, result.Vote.Status);
        Assert.Equal(RunFlowState.StageDay, host.Flow.State);
        Assert.False(commit.IsLocked);
    }

    [Fact]
    public void HostBound_LockedBranchPersistsAcrossNightWithinSameStage_AndResetsOnNewStageOrGeneration()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var day1 = HostFork(host);
        Assert.True(day1.TryGatherZone().Opened);
        Assert.True(day1.ChooseBranch(0, Service));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);
        var firstCommit = day1.Step(host.TotalTicks);
        Assert.True(firstCommit.Committed);
        Assert.Equal(Service, day1.LockedBranchId);

        // Advance to FreeTime on day 1 and transition through night to day 2 of the same stage.
        while (host.Phase < DayPhase.FreeTime)
            host.Step(PlayMode.Solo, overlayOpen: false, ticks: 10);
        Assert.True(host.Apply(RunFlowInput.SleepAccepted()).Accepted);
        Assert.True(host.Apply(RunFlowInput.SaveWritten()).Accepted);
        Assert.Equal(1, host.Flow.Generation);
        Assert.Equal(1, host.Flow.Stage);
        Assert.Equal(2, host.Flow.Day);

        // A new host-bound coordinator on day 2 of the same stage must keep the locked branch.
        var day2 = HostFork(host);
        Assert.True(day2.IsOpened);
        Assert.True(day2.IsLocked);
        Assert.Equal(Service, day2.LockedBranchId);
        Assert.True(day2.IsBranchOpen(Service));
        Assert.False(day2.IsBranchOpen(Yard));
        Assert.False(day2.IsVoteOpen);

        var secondGather = day2.TryGatherZone();
        Assert.True(secondGather.IsNoOp);
        Assert.False(secondGather.Opened);
        Assert.False(day2.ChooseBranch(0, Yard));
        Assert.False(day2.TryRevote(0, Yard));
        Assert.False(day2.QueueBranchChoice(0, Yard, host.TotalTicks + 1));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);
        var secondCommit = day2.Step(host.TotalTicks);
        Assert.False(secondCommit.Committed);
        Assert.Equal(Service, day2.LockedBranchId);
        Assert.True(day2.IsBranchOpen(Service));
        Assert.False(day2.IsBranchOpen(Yard));
        Assert.False(day2.TryPassThrough(0, Yard));
        Assert.True(day2.TryPassThrough(0, Service));

        // Advancing to the next stage resets the lock cleanly.
        Assert.True(host.Apply(RunFlowInput.StageTransition(byVote: true)).Accepted);
        Assert.Equal(2, host.Flow.Stage);
        var stage2 = HostFork(host);
        Assert.False(stage2.IsLocked);
        Assert.True(stage2.TryGatherZone().Opened);
        Assert.True(stage2.ChooseBranch(0, Yard));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);
        var stage2Commit = stage2.Step(host.TotalTicks);
        Assert.True(stage2Commit.Committed);
        Assert.Equal(Yard, stage2.LockedBranchId);

        // Starting a new generation resets the lock cleanly.
        Assert.True(host.Apply(RunFlowInput.AbandonRunAccepted()).Accepted);
        Assert.True(host.Apply(RunFlowInput.LegacyRecorded(continueLineage: true)).Accepted);
        Assert.True(host.Apply(RunFlowInput.LayoutAccepted()).Accepted);
        Assert.True(host.Apply(RunFlowInput.PrologueCompleted()).Accepted);
        Assert.Equal(2, host.Flow.Generation);
        Assert.Equal(1, host.Flow.Stage);
        var gen2 = HostFork(host);
        Assert.False(gen2.IsLocked);
        Assert.True(gen2.TryGatherZone().Opened);
        Assert.True(gen2.ChooseBranch(0, Service));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(gen2.Step(host.TotalTicks).Committed);
        Assert.Equal(Service, gen2.LockedBranchId);
    }

    [Fact]
    public void HostBound_ComputeHash_IncludesLiveHostTickBeforeStep()
    {
        var clock = new DayPhaseClock(1000, 1000, 1000, 1000);
        var host89 = new HostDayClock(clock, initialFlow: StageDay());
        var host90 = new HostDayClock(clock, initialFlow: StageDay());
        var commit89 = HostFork(host89);
        var commit90 = HostFork(host90);

        Assert.True(commit89.TryGatherZone().Opened);
        Assert.True(commit90.TryGatherZone().Opened);
        Assert.True(commit89.ChooseBranch(0, Service));
        Assert.True(commit90.ChooseBranch(0, Service));
        Assert.Equal(commit89.ComputeHash(), commit90.ComputeHash());

        host89.Step(PlayMode.Solo, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks - 1);
        host90.Step(PlayMode.Solo, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);
        Assert.Equal(host89.Phase, host90.Phase);
        Assert.NotEqual(commit89.ComputeHash(), commit90.ComputeHash());

        commit89.SetInSafeZone(0, false);
        commit90.SetInSafeZone(0, false);
        var res89 = commit89.Step(host89.TotalTicks);
        var res90 = commit90.Step(host90.TotalTicks);
        Assert.Equal(VoteStatus.Cancelled, res89.Vote.Status);
        Assert.False(res89.Committed);
        Assert.Equal(VoteStatus.Passed, res90.Vote.Status);
        Assert.True(res90.Committed);
    }

    private static RunFlowSnapshot LockedServiceFlow(out string locked)
    {
        var commit = SoloCommit(out _);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        var result = commit.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(result.Committed);
        locked = commit.LockedBranchId;
        return result.Flow;
    }

    private static void AssertYardStaysClosed(ForkZoneFlowCommit restored)
    {
        Assert.True(restored.IsLocked);
        Assert.Equal(Service, restored.LockedBranchId);
        Assert.True(restored.IsBranchOpen(Service));
        Assert.False(restored.IsBranchOpen(Yard));
        restored.SetParticipant(0, ControllerKind.Local);
        restored.SetInSafeZone(0, true);
        var regather = restored.TryGatherZone();
        Assert.False(regather.Opened);
        Assert.False(restored.ChooseBranch(0, Yard));
        Assert.False(restored.TryRevote(0, Yard));
        Assert.False(restored.TryPassThrough(0, Yard));
        Assert.True(restored.TryPassThrough(0, Service));
    }

    [Fact]
    public void RunFlowSnapshotRestore_NextDay_KeepsIrreversibleLock()
    {
        RunFlowSnapshot committed = LockedServiceFlow(out string locked);
        Assert.Equal(Service, locked);

        RunFlowSnapshot day2 = AdvanceToDay(committed, 2);
        Assert.Equal(2, day2.Day);
        Assert.Equal(committed.Stage, day2.Stage);

        AssertYardStaysClosed(new ForkZoneFlowCommit(day2));
    }

    [Fact]
    public void HostRecreatedFromFlow_NextDay_KeepsIrreversibleLock()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(commit.Step(host.TotalTicks).Committed);

        host.Step(PlayMode.Solo, overlayOpen: false, ticks: 30);
        Assert.Equal(DayPhase.FreeTime, host.Phase);
        Assert.True(host.Apply(RunFlowInput.SleepAccepted()).Accepted);
        Assert.True(host.Apply(RunFlowInput.SaveWritten()).Accepted);
        Assert.Equal(2, host.Flow.Day);

        var recreated = new HostDayClock(TestPhaseClock(), initialFlow: host.Flow);
        var restored = ForkZoneFlowCommit.CreateForHost(recreated);
        AssertYardStaysClosed(restored);
    }

    [Fact]
    public void LockedSnapshot_StageChange_ResetsLock()
    {
        RunFlowSnapshot committed = LockedServiceFlow(out _);
        RunFlowSnapshot nextStage = RunFlow.Apply(committed, RunFlowInput.StageTransition(byVote: true)).Snapshot;
        Assert.Equal(committed.Stage + 1, nextStage.Stage);

        var fresh = new ForkZoneFlowCommit(nextStage);
        Assert.False(fresh.IsLocked);
        Assert.Equal(string.Empty, fresh.LockedBranchId ?? string.Empty);
        fresh.SetParticipant(0, ControllerKind.Local);
        fresh.SetInSafeZone(0, true);
        Assert.True(fresh.TryGatherZone().Opened);
        Assert.True(fresh.ChooseBranch(0, Yard));
        Assert.True(fresh.Step(CoopVoteSession.UnanimousCountdownTicks).Committed);
        Assert.Equal(Yard, fresh.LockedBranchId);
    }

    [Fact]
    public void SerializedSnapshot_PreservesLockAndHashAndKeepsYardClosed()
    {
        RunFlowSnapshot unlocked = StageDay();
        RunFlowSnapshot committed = LockedServiceFlow(out _);
        Assert.Equal(unlocked.Generation, committed.Generation);
        Assert.Equal(unlocked.Stage, committed.Stage);
        Assert.Equal(unlocked.Day, committed.Day);
        Assert.Equal(unlocked.Phase, committed.Phase);
        Assert.Equal(unlocked.State, committed.State);

        byte[] bytes = committed.Serialize();
        RunFlowSnapshot loaded = RunFlowSnapshot.Deserialize(bytes);

        Assert.NotEqual(unlocked.ComputeHash(), committed.ComputeHash());
        Assert.Equal(committed.ComputeHash(), loaded.ComputeHash());
        Assert.Equal(bytes, loaded.Serialize());
        Assert.Equal(RunFlowSnapshot.SerializedSize, unlocked.Serialize().Length);
        AssertYardStaysClosed(new ForkZoneFlowCommit(loaded));
    }

    [Fact]
    public void Unbound_Commit_ResolveStepSnapshot_MatchesFlowAndKeepsLock()
    {
        var commit = SoloCommit(out _);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));

        var result = commit.Step(CoopVoteSession.UnanimousCountdownTicks);

        Assert.True(result.Committed);
        Assert.NotNull(result.ResolveStep);
        Assert.Same(result.Flow, result.ResolveStep!.Value.Snapshot);
        Assert.Equal(new[] { RunFlowOutput.ForkActionApplied }, result.ResolveStep.Value.Outputs);
        AssertYardStaysClosed(new ForkZoneFlowCommit(result.ResolveStep.Value.Snapshot));
    }

    [Fact]
    public void HostBound_Commit_ResolveStepSnapshot_MatchesFlowAndKeepsLock()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        var commit = HostFork(host);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        host.Step(PlayMode.Solo, overlayOpen: false, ticks: CoopVoteSession.UnanimousCountdownTicks);

        var result = commit.Step(host.TotalTicks);

        Assert.True(result.Committed);
        Assert.NotNull(result.ResolveStep);
        Assert.Same(host.Flow, result.Flow);
        Assert.Same(result.Flow, result.ResolveStep!.Value.Snapshot);
        Assert.Equal(new[] { RunFlowOutput.ForkActionApplied }, result.ResolveStep.Value.Outputs);
        AssertYardStaysClosed(new ForkZoneFlowCommit(result.ResolveStep.Value.Snapshot));
    }

    [Fact]
    public void HostDayClock_LockForkBranch_RejectsDifferentForkWhenOccupied()
    {
        var host = new HostDayClock(TestPhaseClock(), initialFlow: StageDay());
        host.LockForkBranch(host.Flow.Generation, host.Flow.Stage, FeedYard, Service);

        Assert.Throws<InvalidOperationException>(() =>
            host.LockForkBranch(host.Flow.Generation, host.Flow.Stage, "fork.m3.other", "left"));
        AssertYardStaysClosed(new ForkZoneFlowCommit(host.Flow));
    }

    [Fact]
    public void Unbound_SyncFlow_StaleUnlockedSnapshotSameStageAndGeneration_KeepsLock()
    {
        var commit = SoloCommit(out _);
        commit.SetInSafeZone(0, true);
        Assert.True(commit.TryGatherZone().Opened);
        Assert.True(commit.ChooseBranch(0, Service));
        var committed = commit.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(committed.Committed);

        RunFlowSnapshot staleDay1 = StageDay();
        var afterStaleDay1 = commit.Step(staleDay1, CoopVoteSession.UnanimousCountdownTicks + 1);
        Assert.True(commit.IsLocked);
        Assert.Equal(Service, commit.LockedBranchId);
        AssertYardStaysClosed(new ForkZoneFlowCommit(commit.Flow));
        AssertYardStaysClosed(new ForkZoneFlowCommit(afterStaleDay1.Flow));

        RunFlowSnapshot staleDay2 = AdvanceToDay(StageDay(), 2);
        var afterStaleDay2 = commit.Step(staleDay2, CoopVoteSession.UnanimousCountdownTicks + 2);
        Assert.True(commit.IsLocked);
        Assert.Equal(Service, commit.LockedBranchId);
        AssertYardStaysClosed(new ForkZoneFlowCommit(commit.Flow));
        AssertYardStaysClosed(new ForkZoneFlowCommit(afterStaleDay2.Flow));
    }
}
