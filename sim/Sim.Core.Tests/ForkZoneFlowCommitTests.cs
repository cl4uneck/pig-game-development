using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public class ForkZoneFlowCommitTests
{
    private const string FeedYard = "fork.m3.feed_yard";
    private const string Service = "service";
    private const string Yard = "yard";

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
        Assert.Equal(VoteStatus.Idle, commit.VoteSession.Status);
        Assert.False(commit.ChooseBranch(0, Service));
        Assert.Equal(VoteStatus.Idle, commit.VoteSession.Status);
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
        VoteSnapshot active = commit.VoteSession.GetSnapshot();
        Assert.Equal(VoteStatus.Active, active.Status);
        Assert.Equal(VoteCategory.IrreversibleFork, active.Proposal.Category);
        Assert.Equal(FeedYard + ":service", active.Proposal.TargetId);
        Assert.Equal(VoteCountdownMode.Unanimous, active.CountdownMode);
        Assert.Equal(CoopVoteSession.UnanimousCountdownTicks, active.RemainingCountdownTicks);

        var beforePass = commit.Step(CoopVoteSession.UnanimousCountdownTicks - 1);
        Assert.False(beforePass.Committed);
        Assert.Null(beforePass.ResolveStep);
        Assert.Equal(VoteStatus.Active, commit.VoteSession.Status);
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
        Assert.Equal(VoteStatus.Passed, commit.VoteSession.Status);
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
        Assert.Equal(VoteStatus.Idle, commit.VoteSession.Status);
        Assert.False(commit.ChooseBranch(0, Service));
        Assert.False(commit.ChooseBranch(2, Service));
        Assert.Equal(VoteStatus.Idle, commit.VoteSession.Status);
        Assert.False(commit.VoteSession.IsEligibleVoter(2));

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
        VoteSnapshot oneYes = commit.VoteSession.GetSnapshot();
        Assert.Equal(VoteStatus.Active, oneYes.Status);
        Assert.Equal(FeedYard + ":yard", oneYes.Proposal.TargetId);
        Assert.Equal(1, oneYes.YesCount);
        Assert.Equal(2, oneYes.VotingPoolCount);
        Assert.Equal(VoteCountdownMode.None, oneYes.CountdownMode);
        Assert.Equal(0, oneYes.RemainingCountdownTicks);

        Assert.True(commit.ChooseBranch(1, Yard));
        VoteSnapshot bothYes = commit.VoteSession.GetSnapshot();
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

        VoteSnapshot tie = commit.VoteSession.GetSnapshot();
        Assert.Equal(VoteStatus.Active, tie.Status);
        Assert.Equal(FeedYard + ":service", tie.Proposal.TargetId);
        Assert.Equal(1, tie.YesCount);
        Assert.Equal(1, tie.NoCount);
        Assert.Equal(VoteCountdownMode.None, tie.CountdownMode);

        var stuck = commit.Step(CoopVoteSession.SilenceTimeoutTicks + 600);
        Assert.True(stuck.IsNoOp);
        Assert.Equal(VoteStatus.Active, commit.VoteSession.Status);
        Assert.False(commit.IsLocked);
        Assert.Equal(RunFlowState.ForkVote, commit.Flow.State);
        Assert.False(commit.IsBranchOpen(Service));
        Assert.False(commit.IsBranchOpen(Yard));

        Assert.True(commit.ChooseBranch(1, Service));
        VoteSnapshot agreed = commit.VoteSession.GetSnapshot();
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

        Assert.True(commit.VoteSession.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, FeedYard + ":yard")));
        Assert.True(commit.VoteSession.CastVote(0, VoteChoice.Yes));
        var revisited = commit.Step(CoopVoteSession.UnanimousCountdownTicks + 2 + CoopVoteSession.UnanimousCountdownTicks);
        Assert.True(revisited.IsNoOp);
        Assert.Equal(VoteStatus.Passed, commit.VoteSession.Status);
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
        Assert.True(commit.VoteSession.CancelVote());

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
        Assert.True(commit.VoteSession.CancelVote());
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

        VoteSnapshot snap = commit.VoteSession.GetSnapshot();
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

        VoteSnapshot snap = commit.VoteSession.GetSnapshot();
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
        Assert.Equal(VoteStatus.Idle, commit.VoteSession.Status);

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
        Assert.Equal(VoteStatus.Active, commit.VoteSession.Status);

        commit.SetInSafeZone(1, false);
        var cancelled = commit.Step(CoopVoteSession.UnanimousCountdownTicks);
        Assert.False(cancelled.Committed);
        Assert.NotNull(cancelled.ResolveStep);
        Assert.Equal(RunFlowState.StageDay, commit.Flow.State);
        Assert.Equal(VoteStatus.Cancelled, commit.VoteSession.Status);
        Assert.False(commit.IsLocked);
    }

    [Fact]
    public void ComputeHash_DistinguishesPerSlotVoteChoicesAndAbstentions()
    {
        var yesNo = CoopCommit(2, out _);
        Assert.True(yesNo.Step(0).Opened);
        Assert.True(yesNo.ChooseBranch(0, Service));
        Assert.True(yesNo.ChooseBranch(1, Yard));

        var noYes = CoopCommit(2, out _);
        Assert.True(noYes.Step(0).Opened);
        Assert.True(noYes.VoteSession.TryStartVote(new VoteProposal(VoteCategory.IrreversibleFork, FeedYard + ":service")));
        Assert.True(noYes.VoteSession.CastVote(0, VoteChoice.No));
        Assert.True(noYes.VoteSession.CastVote(1, VoteChoice.Yes));

        Assert.Equal(yesNo.VoteSession.GetSnapshot().YesCount, noYes.VoteSession.GetSnapshot().YesCount);
        Assert.Equal(yesNo.VoteSession.GetSnapshot().NoCount, noYes.VoteSession.GetSnapshot().NoCount);
        Assert.NotEqual(yesNo.ComputeHash(), noYes.ComputeHash());

        var abstainA = CoopCommit(2, out _);
        Assert.True(abstainA.Step(0).Opened);
        Assert.True(abstainA.ChooseBranch(1, Service));
        Assert.Equal(VoteStatus.Active, abstainA.Step(CoopVoteSession.SilenceTimeoutTicks).Vote.Status);
        Assert.True(abstainA.VoteSession.IsAbstained(0));

        var abstainB = CoopCommit(2, out _);
        Assert.True(abstainB.Step(0).Opened);
        Assert.True(abstainB.ChooseBranch(0, Service));
        Assert.Equal(VoteStatus.Active, abstainB.Step(CoopVoteSession.SilenceTimeoutTicks).Vote.Status);
        Assert.True(abstainB.VoteSession.IsAbstained(1));

        Assert.NotEqual(abstainA.ComputeHash(), abstainB.ComputeHash());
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
        Assert.Equal(VoteStatus.Idle, commit.VoteSession.Status);

        Assert.True(commit.ChooseBranch(0, Yard));
        Assert.Equal(VoteStatus.Active, commit.VoteSession.Status);
        Assert.Equal(VoteCategory.IrreversibleFork, commit.VoteSession.CurrentProposal.Category);
        Assert.Equal(FeedYard + ":yard", commit.VoteSession.CurrentProposal.TargetId);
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
