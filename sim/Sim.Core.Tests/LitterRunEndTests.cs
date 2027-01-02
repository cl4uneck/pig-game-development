using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public class LitterRunEndTests
{
    private const ulong Alice = 10;
    private const ulong Bob = 20;
    private static readonly IReadOnlyDictionary<int, Vector3> NoPositions = new Dictionary<int, Vector3>();

    private static RunFlowSnapshot DayOne()
    {
        var state = RunFlow.Start();
        state = RunFlow.Apply(state, RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(state, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    private static RunFlowSnapshot EscapeAttemptState() =>
        RunFlow.Apply(DayOne(), RunFlowInput.FarmBoundaryCrossed()).Snapshot;

    private static RunFlowSnapshot EndingState() =>
        RunFlow.Apply(EscapeAttemptState(), RunFlowInput.EscapeResolved(EscapeAttemptOutcome.Escaped)).Snapshot;

    [Fact]
    public void LastDeath_EndsRunOnceThroughRunFlowAndClosesControl()
    {
        var f = new Fixture(1);
        var alice = f.Register(Alice, 0);
        var bob = f.Register(Bob, 1); // stays in Lobby and must not block the ending
        f.JoinAndChoose(Alice, 1, 0);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        Assert.Equal(PlayerLifecycleState.DeathClip, alice.State);
        Assert.Equal(0, f.Litter.FreeSiblingCount);

        var result = f.Runner().Step(f.Flow);

        Assert.True(result.EndResult.RunEnded);
        Assert.Equal(RunEndReason.AllDead, result.EndResult.Reason);
        Assert.Equal(RunFlowState.RunEnded, result.Flow.State);
        Assert.Equal(RunEndReason.AllDead, result.Flow.EndReason);
        var step = Assert.Single(result.FlowSteps);
        Assert.True(step.Accepted);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);

        // Control is closed: no join, no sibling choice, and the clip ends with the run-end tag.
        Assert.Null(f.Lifecycle.RequestJoin(Bob, 11));
        Assert.Equal(PlayerLifecycleEvent.Eliminated, f.Lifecycle.AdvanceDeathClip(Alice, 25, skip: true));
        Assert.Equal(PlayerLifecycleState.RunEndTag, alice.State);
        f.Lifecycle.QueueChoice(Alice, 1, 26);
        f.Lifecycle.AdvanceChoices(26, NoPositions);
        Assert.Equal(PlayerLifecycleState.RunEndTag, alice.State);
        Assert.Equal(PlayerLifecycleState.Lobby, bob.State);
    }

    [Fact]
    public void RepeatedTick_DoesNotEmitSecondRunEnd()
    {
        var f = new Fixture(1);
        f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        var runner = f.Runner();

        var first = runner.Step(f.Flow);
        Assert.True(first.EndResult.RunEnded);
        Assert.Single(first.FlowSteps);

        var repeat = runner.Step(first.Flow);
        Assert.False(repeat.EndResult.RunEnded);
        Assert.Equal(RunEndReason.AllDead, repeat.EndResult.Reason);
        Assert.Empty(repeat.FlowSteps);
        Assert.Same(first.Flow, repeat.Flow);

        // Re-sending the stale pre-ending snapshot must not replay the event either.
        var stale = runner.Step(f.Flow);
        Assert.False(stale.EndResult.RunEnded);
        Assert.Equal(RunEndReason.AllDead, stale.EndResult.Reason);
        Assert.Empty(stale.FlowSteps);
        Assert.Equal(RunFlowState.RunEnded, stale.Flow.State);
        Assert.Equal(RunEndReason.AllDead, stale.Flow.EndReason);
    }

    [Fact]
    public void TwoSimultaneousDeaths_WithOneFreeSibling_WaitThenKeepRunAliveForSurvivor()
    {
        var f = new Fixture(3);
        f.Register(Alice, 0);
        f.Register(Bob, 1);
        f.JoinAndChoose(Alice, 1, 0);
        f.JoinAndChoose(Bob, 2, 2);
        var runner = f.Runner();

        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        Assert.True(f.Lifecycle.ReportDeath(Bob, DeathCause.Crush, 10));
        Assert.Equal(1, f.Litter.FreeSiblingCount);

        var waiting = runner.Step(f.Flow);
        Assert.False(waiting.EndResult.RunEnded);
        Assert.Null(waiting.EndResult.Reason);
        Assert.Empty(waiting.FlowSteps);
        Assert.Equal(RunFlowState.StageDay, waiting.Flow.State);

        Assert.Equal(PlayerLifecycleEvent.ChoosingSibling, f.Lifecycle.AdvanceDeathClip(Alice, 25, skip: true));
        Assert.Equal(PlayerLifecycleEvent.ChoosingSibling, f.Lifecycle.AdvanceDeathClip(Bob, 25, skip: true));
        var bothChoosing = runner.Step(waiting.Flow);
        Assert.False(bothChoosing.EndResult.RunEnded);
        Assert.Null(bothChoosing.EndResult.Reason);

        f.Lifecycle.QueueChoice(Alice, 3, 26);
        f.Lifecycle.AdvanceChoices(26, NoPositions);
        Assert.Equal(PlayerLifecycleState.Controlling, f.Players[0].State);
        var afterChoice = runner.Step(bothChoosing.Flow);
        Assert.False(afterChoice.EndResult.RunEnded);
        Assert.Null(afterChoice.EndResult.Reason);

        // Bob's deadline expires with the pool now empty: Bob is eliminated, Alice keeps the run going.
        f.Lifecycle.AdvanceChoices(625, NoPositions);
        Assert.Equal(PlayerLifecycleState.Eliminated, f.Players[1].State);
        Assert.Equal(PlayerLifecycleState.Controlling, f.Players[0].State);
        var oneSurvivor = runner.Step(afterChoice.Flow);
        Assert.False(oneSurvivor.EndResult.RunEnded);
        Assert.Null(oneSurvivor.EndResult.Reason);
        Assert.Empty(oneSurvivor.FlowSteps);

        // Only the death of the last surviving player ends the run.
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 626));
        var ended = runner.Step(oneSurvivor.Flow);
        Assert.True(ended.EndResult.RunEnded);
        Assert.Equal(RunEndReason.AllDead, ended.EndResult.Reason);
        Assert.Equal(RunEndReason.AllDead, ended.Flow.EndReason);
    }

    [Fact]
    public void LateRegisteredGuest_ControllingLastFreeSibling_PreventsAllDeadAfterFirstDeath()
    {
        var f = new Fixture(2);
        f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);
        var runner = f.Runner();

        // Bob connects and registers after LitterRunEnd was created, taking the last free sibling.
        f.Register(Bob, 1);
        f.JoinAndChoose(Bob, 2, 2);
        Assert.Equal(0, f.Litter.FreeSiblingCount);

        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        Assert.Equal(new[] { RunParticipant.Dead, RunParticipant.Alive }, runner.BuildParticipants());

        var whileBobAlive = runner.Step(f.Flow);
        Assert.False(whileBobAlive.EndResult.RunEnded);
        Assert.Null(whileBobAlive.EndResult.Reason);
        Assert.Empty(whileBobAlive.FlowSteps);
        Assert.Equal(RunFlowState.StageDay, whileBobAlive.Flow.State);

        Assert.True(f.Lifecycle.ReportDeath(Bob, DeathCause.Crush, 12));
        var afterBobDies = runner.Step(whileBobAlive.Flow);
        Assert.True(afterBobDies.EndResult.RunEnded);
        Assert.Equal(RunEndReason.AllDead, afterBobDies.EndResult.Reason);
        Assert.Equal(RunFlowState.RunEnded, afterBobDies.Flow.State);
    }

    [Fact]
    public void AfterEndedRun_ChoosingPlayersCannotSelectSibling()
    {
        var f = new Fixture(3);
        var alice = f.Register(Alice, 0);
        var bob = f.Register(Bob, 1);
        f.JoinAndChoose(Alice, 1, 0);
        f.JoinAndChoose(Bob, 2, 2);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        Assert.True(f.Lifecycle.ReportDeath(Bob, DeathCause.Crush, 10));
        Assert.Equal(PlayerLifecycleEvent.ChoosingSibling, f.Lifecycle.AdvanceDeathClip(Alice, 25, skip: true));
        Assert.Equal(PlayerLifecycleEvent.ChoosingSibling, f.Lifecycle.AdvanceDeathClip(Bob, 25, skip: true));

        var result = f.Runner().Step(f.Flow, abandonRunAccepted: true);
        Assert.True(result.EndResult.RunEnded);
        Assert.Equal(RunEndReason.Abandoned, result.EndResult.Reason);
        int changesBefore = f.Assignments.Changes.Count;

        f.Lifecycle.QueueChoice(Alice, 3, 26);
        f.Lifecycle.QueueChoice(Bob, 3, 26);
        f.Lifecycle.AdvanceChoices(26, NoPositions);

        Assert.Equal(0UL, f.Litter.GetSibling(3)!.ControllerPeerId);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, alice.State);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, bob.State);
        Assert.Equal(changesBefore, f.Assignments.Changes.Count);
    }

    [Fact]
    public void NpcDeathAndLobbyPlayer_DoNotCountAsPlayers()
    {
        var f = new Fixture(1);
        f.Register(Alice, 0); // still in Lobby

        var death = f.Litter.ReportPigDeath(1, 0);
        Assert.Equal(DeathOutcome.NpcDied, death.Outcome);
        Assert.Equal(0, f.Litter.FreeSiblingCount);

        var runner = f.Runner();
        Assert.Equal(new[] { RunParticipant.Npc }, runner.BuildParticipants());
        var result = runner.Step(f.Flow);
        Assert.False(result.EndResult.RunEnded);
        Assert.Null(result.EndResult.Reason);
        Assert.Empty(result.FlowSteps);
        Assert.Equal(RunFlowState.StageDay, result.Flow.State);
    }

    [Fact]
    public void PlayerLeavingDuringDeathClip_LeavesNoParticipantsAndDoesNotEndRun()
    {
        var f = new Fixture(1);
        var alice = f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        Assert.True(f.Lifecycle.Disconnect(Alice, 11));
        Assert.Equal(PlayerLifecycleState.AwayFromSession, alice.State);
        Assert.Equal(0, f.Litter.FreeSiblingCount);

        var result = f.Runner().Step(f.Flow);
        Assert.False(result.EndResult.RunEnded);
        Assert.Null(result.EndResult.Reason);
        Assert.Empty(result.FlowSteps);
        Assert.Equal(RunFlowState.StageDay, result.Flow.State);
    }

    [Fact]
    public void DeathSimultaneousWithSuccessfulEscape_EndsAsEscapedOnce()
    {
        var escape = new EscapeAttemptCommit(new RngStreams(2)).Commit(DayOne(), 10);
        var f = new Fixture(1, escape.Snapshot);
        var alice = f.Register(Alice, 0);
        var bob = f.Register(Bob, 1);
        f.JoinAndChoose(Alice, 1, 0);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        var runner = f.Runner();

        var result = runner.Step(f.Flow, escaped: true, escapeCommit: escape);

        Assert.True(result.EndResult.RunEnded);
        Assert.Equal(RunEndReason.Escaped, result.EndResult.Reason);
        Assert.Equal(RunFlowState.RunEnded, result.Flow.State);
        Assert.Equal(RunEndReason.Escaped, result.Flow.EndReason);
        var step = Assert.Single(result.FlowSteps);
        Assert.True(step.Accepted);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
        Assert.Null(f.Lifecycle.RequestJoin(Bob, 11));
        Assert.Equal(PlayerLifecycleEvent.Eliminated, f.Lifecycle.AdvanceDeathClip(Alice, 25, skip: true));
        Assert.Equal(PlayerLifecycleState.RunEndTag, alice.State);

        var repeat = runner.Step(result.Flow, escaped: true, escapeCommit: escape);
        Assert.False(repeat.EndResult.RunEnded);
        Assert.Equal(RunEndReason.Escaped, repeat.EndResult.Reason);
        Assert.Empty(repeat.FlowSteps);

        var staleRepeat = runner.Step(f.Flow, escaped: true, escapeCommit: escape);
        Assert.False(staleRepeat.EndResult.RunEnded);
        Assert.Equal(RunEndReason.Escaped, staleRepeat.EndResult.Reason);
        Assert.Empty(staleRepeat.FlowSteps);
        Assert.Equal(RunFlowState.RunEnded, staleRepeat.Flow.State);
        Assert.Equal(RunEndReason.Escaped, staleRepeat.Flow.EndReason);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void UncommittedEscape_CannotPublishAnUnsavableEnd(bool endingStarted)
    {
        var world = new SimWorldState(rng: new RngStreams(2));
        var commit = new EscapeAttemptCommit(world.Rng!);
        var f = new Fixture(1, endingStarted ? EndingState() : EscapeAttemptState());
        var alice = f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);

        var result = f.Runner().Step(f.Flow, escaped: true);

        Assert.Empty(commit.CommittedAttemptIds);
        if (!endingStarted)
            new EscapeRunSnapshot(result.Flow, commit.CommittedAttemptIds).StoreIn(world);
        Assert.False(result.RunEnded);
        Assert.Empty(result.FlowSteps);
        Assert.Same(f.Flow, result.Flow);
        Assert.Equal(PlayerLifecycleState.Controlling, alice.State);
    }

    [Theory]
    [InlineData(2UL, false)]
    [InlineData(4UL, true)]
    public void CommittedEscape_SavesAllIdsAndNeverReplaysTheCrossing(ulong seed, bool returnedFirst)
    {
        var world = new SimWorldState(rng: new RngStreams(seed));
        var commit = new EscapeAttemptCommit(world.Rng!);
        var f = new Fixture(1);
        f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);
        var runner = f.Runner();
        var flow = f.Flow;
        if (returnedFirst)
        {
            var returned = commit.Commit(flow, 17);
            Assert.Equal(EscapeAttemptOutcome.Returned, returned.Attempt?.Outcome);
            flow = returned.Snapshot;
            Assert.False(runner.Step(flow, escaped: true, escapeCommit: returned).RunEnded);
            Assert.True(commit.Commit(flow, 17).IsDuplicate);
        }

        var escape = commit.Commit(flow, 18);
        Assert.Equal(EscapeAttemptOutcome.Escaped, escape.Attempt?.Outcome);
        Assert.Equal(new[] { RunFlowOutput.EndingStarted }, escape.ResolutionStep!.Value.Outputs);
        var rng = world.Rng!.ExportState();
        Assert.False(runner.Step(escape.Snapshot, escapeCommit: escape).RunEnded);
        var result = runner.Step(escape.Snapshot, escaped: true, escapeCommit: escape);
        Assert.True(result.RunEnded);
        Assert.Equal(RunEndReason.Escaped, result.Flow.EndReason);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested },
            Assert.Single(result.FlowSteps).Outputs);
        var replay = runner.Step(escape.Snapshot, escaped: true, escapeCommit: escape);
        Assert.False(replay.RunEnded);
        Assert.Empty(replay.FlowSteps);
        Assert.Same(result.Flow, replay.Flow);

        new EscapeRunSnapshot(result.Flow, commit.CommittedAttemptIds).StoreIn(world);
        var restored = EscapeRunSnapshot.Restore(world.Capture());
        Assert.Equal(result.Flow.Serialize(), restored.Flow.Serialize());
        Assert.Equal(returnedFirst ? new long[] { 17, 18 } : new long[] { 18 }, restored.CommittedAttemptIds);
        var resumed = EscapeAttemptCommit.Restore(world, restored);
        Assert.True(resumed.Commit(restored.Flow, 18).IsDuplicate);
        Assert.Equal(rng, world.Rng.ExportState());
    }

    [Fact]
    public void DuplicateRejectedAndForeignResults_CannotCompleteTheCurrentEnding()
    {
        var f = new Fixture(1);
        var runner = f.Runner();
        var commit = new EscapeAttemptCommit(new RngStreams(2));
        var escape = commit.Commit(f.Flow, 18);
        var ending = escape.Snapshot;
        var duplicate = commit.Commit(ending, 18);
        var rejected = commit.Commit(ending, 19);
        var foreign = new EscapeAttemptCommit(new RngStreams(2)).Commit(DayOne(), 18);
        Assert.True(duplicate.IsDuplicate);
        Assert.False(rejected.BoundaryStep!.Value.Accepted);
        Assert.Equal(foreign.Snapshot.Serialize(), ending.Serialize());
        foreach (var invalid in new[] { duplicate, rejected, foreign })
        {
            var ignored = runner.Step(ending, escaped: true, escapeCommit: invalid);
            Assert.Empty(ignored.FlowSteps);
            Assert.False(ignored.RunEnded);
            Assert.Same(ending, ignored.Flow);
        }
        Assert.Equal(18L, Assert.Single(commit.CommittedAttemptIds));
        Assert.True(runner.Step(ending, escaped: true, escapeCommit: escape).RunEnded);
    }

    [Theory]
    [InlineData(false, RunEndReason.AllDead)]
    [InlineData(true, RunEndReason.Abandoned)]
    public void FailedEscape_DoesNotSuppressOtherSameTickOutcomes(bool abandon, RunEndReason expected)
    {
        var f = new Fixture(1);
        f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);
        var commit = new EscapeAttemptCommit(new RngStreams(1));
        var died = commit.Commit(f.Flow, 21);
        Assert.Equal(EscapeAttemptOutcome.Died, died.Attempt?.Outcome);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));

        var result = f.Runner().Step(died.Snapshot, escaped: true, abandonRunAccepted: abandon, escapeCommit: died);

        Assert.True(result.RunEnded);
        Assert.Equal(expected, result.Reason);
        Assert.Single(result.FlowSteps);
        var saved = new EscapeRunSnapshot(result.Flow, commit.CommittedAttemptIds);
        Assert.Equal(21L, Assert.Single(saved.CommittedAttemptIds));
    }

    [Fact]
    public void GroupEnding_WaitsForCompletionAndNeedsNoAttemptId()
    {
        var ending = RunFlow.Apply(DayOne(), RunFlowInput.GroupEndingAccepted()).Snapshot;
        var runner = new Fixture(1).Runner();
        Assert.False(runner.Step(ending).RunEnded);
        var result = runner.Step(ending, escaped: true);
        Assert.True(result.RunEnded);
        Assert.Equal(RunEndReason.Escaped, result.Reason);
        Assert.Empty(new EscapeRunSnapshot(result.Flow).CommittedAttemptIds);
    }

    [Fact]
    public void SameTickPriority_AbandonmentBeatsAllDead()
    {
        var f = new Fixture(1);
        f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));

        var result = f.Runner().Step(f.Flow, abandonRunAccepted: true);

        Assert.True(result.EndResult.RunEnded);
        Assert.Equal(RunEndReason.Abandoned, result.EndResult.Reason);
        Assert.Equal(RunEndReason.Abandoned, result.Flow.EndReason);
        var step = Assert.Single(result.FlowSteps);
        Assert.True(step.Accepted);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
    }

    [Fact]
    public void SameTickPriority_EscapeBeatsAbandonmentAndAllDead()
    {
        var escape = new EscapeAttemptCommit(new RngStreams(2)).Commit(DayOne(), 10);
        var f = new Fixture(1, escape.Snapshot);
        f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));

        var result = f.Runner().Step(f.Flow, escaped: true, abandonRunAccepted: true, escapeCommit: escape);

        Assert.True(result.EndResult.RunEnded);
        Assert.Equal(RunEndReason.Escaped, result.EndResult.Reason);
        Assert.Equal(RunEndReason.Escaped, result.Flow.EndReason);
        var step = Assert.Single(result.FlowSteps);
        Assert.True(step.Accepted);
        Assert.Equal(new[] { RunFlowOutput.RunEnded, RunFlowOutput.FarmMemoryRecordRequested }, step.Outputs);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void HostExit_ClosesSessionWithoutRunEndEvent(bool lastPigDies)
    {
        var f = new Fixture(1);
        f.Register(Alice, 0);
        f.Register(Bob, 1);
        f.JoinAndChoose(Alice, 1, 0);
        if (lastPigDies) Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));

        var result = f.Runner().Step(f.Flow, hostExited: true);

        Assert.Equal(RunFlowState.SessionClosed, result.Flow.State);
        Assert.Null(result.Flow.EndReason);
        Assert.False(result.EndResult.RunEnded);
        Assert.Null(result.EndResult.Reason);
        var step = Assert.Single(result.FlowSteps);
        Assert.True(step.Accepted);
        Assert.Equal(new[] { RunFlowOutput.SessionClosed }, step.Outputs);
        Assert.DoesNotContain(RunFlowOutput.RunEnded, step.Outputs);
        Assert.Null(f.Lifecycle.RequestJoin(Bob, 11));
    }

    [Theory]
    [InlineData(PlayerLifecycleState.Lobby, RunParticipant.Npc)]
    [InlineData(PlayerLifecycleState.AwayFromSession, RunParticipant.Npc)]
    [InlineData(PlayerLifecycleState.Controlling, RunParticipant.Alive)]
    [InlineData(PlayerLifecycleState.ChoosingSibling, RunParticipant.Dead)]
    [InlineData(PlayerLifecycleState.DeathClip, RunParticipant.Dead)]
    [InlineData(PlayerLifecycleState.Eliminated, RunParticipant.Eliminated)]
    [InlineData(PlayerLifecycleState.RunEndTag, RunParticipant.Eliminated)]
    public void ParticipantMapping_UsesActualPlayerState(PlayerLifecycleState state, RunParticipant expected)
    {
        Assert.Equal(expected, LitterRunEnd.ToParticipant(state));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void LastSiblingReservedByAutoChoice_WaitsForBindingUnlessPigDies(bool survives)
    {
        var f = new Fixture(2);
        var alice = f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        Assert.Equal(PlayerLifecycleEvent.ChoosingSibling, f.Lifecycle.AdvanceDeathClip(Alice, 25, skip: true));
        var runner = f.Runner();
        long deadline = 25 + f.Litter.ChoiceTimeoutTicks;
        f.Assignments.Reject = true;
        f.Lifecycle.AdvanceChoices(deadline, NoPositions);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, alice.State);
        Assert.Equal(2, f.Litter.GetControlledPigId(Alice));
        Assert.Equal(0, f.Litter.FreeSiblingCount);

        var waiting = runner.Step(f.Flow);
        Assert.False(waiting.RunEnded);
        Assert.Empty(waiting.FlowSteps);

        if (!survives) f.Litter.ReportPigDeath(2, deadline + 1);
        f.Assignments.Reject = false;
        f.Lifecycle.AdvanceChoices(deadline + 1, NoPositions);
        var result = runner.Step(waiting.Flow);
        Assert.Equal(!survives, result.RunEnded);
        Assert.Equal(survives ? (RunEndReason?)null : RunEndReason.AllDead, result.Reason);
        Assert.Equal(survives ? PlayerLifecycleState.Controlling : PlayerLifecycleState.RunEndTag, alice.State);
    }

    [Fact]
    public void AbandonWithReservedSibling_PreventsBindingRetryAndRepeatedRunEnd()
    {
        var f = new Fixture(1);
        var alice = f.Register(Alice, 0);
        f.Join(Alice, 0);
        long deadline = f.Litter.ChoiceTimeoutTicks;
        f.Assignments.Reject = true;
        f.Lifecycle.AdvanceChoices(deadline, NoPositions);
        Assert.Equal(1, f.Litter.GetControlledPigId(Alice));
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, alice.State);

        var runner = f.Runner();
        var ended = runner.Step(f.Flow, abandonRunAccepted: true);
        Assert.True(ended.RunEnded);
        Assert.Equal(RunEndReason.Abandoned, ended.Reason);
        Assert.Single(ended.FlowSteps);

        f.Assignments.Reject = false;
        f.Lifecycle.AdvanceChoices(deadline + 1, NoPositions);
        Assert.Empty(f.Assignments.Changes);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, alice.State);

        var replay = runner.Step(f.Flow, abandonRunAccepted: true);
        Assert.Same(ended.Flow, replay.Flow);
        Assert.False(replay.RunEnded);
        Assert.Empty(replay.FlowSteps);
    }

    [Fact]
    public void HostExit_StaysClosedOnRepeatedExitAndStaleDeathTick()
    {
        var f = new Fixture(1);
        f.Register(Alice, 0);
        f.JoinAndChoose(Alice, 1, 0);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        var runner = f.Runner();
        var closed = runner.Step(f.Flow, hostExited: true);
        Assert.Empty(runner.Step(closed.Flow, hostExited: true).FlowSteps);
        Assert.Empty(runner.Step(f.Flow, hostExited: true).FlowSteps);
        var repeat = runner.Step(f.Flow);
        Assert.Same(closed.Flow, repeat.Flow);
        Assert.Null(repeat.Reason);
        Assert.False(repeat.RunEnded);
        Assert.Empty(repeat.FlowSteps);
    }

    [Fact]
    public void RejectedTransition_DoesNotPublishReasonOrCloseControl()
    {
        var f = new Fixture(1, RunFlow.Start());
        f.Register(Alice, 0);
        var runner = f.Runner();
        var rejected = runner.Step(f.Flow, abandonRunAccepted: true);
        Assert.Equal(RunFlowRejection.NotAllowedInState, Assert.Single(rejected.FlowSteps).Rejection);
        Assert.Null(rejected.Reason);
        Assert.False(rejected.RunEnded);
        f.JoinAndChoose(Alice, 1, 0);
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        Assert.Equal(RunEndReason.AllDead, runner.Step(DayOne()).Reason);
    }

    [Fact]
    public void GuestDisconnect_ReturnedPigCanSaveTheLastPlayerUntilItDies()
    {
        var f = new Fixture(2);
        f.Register(Alice, 1);
        f.Register(Bob, 0);
        f.JoinAndChoose(Alice, 1, 0);
        f.JoinAndChoose(Bob, 2, 2);
        var runner = f.Runner();
        Assert.True(f.Lifecycle.ReportDeath(Alice, DeathCause.Crush, 10));
        Assert.True(f.Lifecycle.Disconnect(Bob, 10));
        Assert.Equal(new[] { RunParticipant.Npc, RunParticipant.Dead }, runner.BuildParticipants());
        Assert.Equal(1, f.Litter.FreeSiblingCount);
        Assert.False(runner.Step(f.Flow).RunEnded);
        Assert.Equal(DeathOutcome.NpcDied, f.Litter.ReportPigDeath(2, 11).Outcome);
        Assert.Equal(RunEndReason.AllDead, runner.Step(f.Flow).Reason);
    }

    [Fact]
    public void ExistingOutcome_SurvivesHostExitAndStaleSnapshots()
    {
        var f = new Fixture(1);
        f.Register(Alice, 0);
        var ended = RunFlow.Apply(f.Flow, RunFlowInput.AbandonRunAccepted()).Snapshot;
        var runner = f.Runner();
        Assert.Empty(runner.Step(ended).FlowSteps);
        Assert.Null(f.Lifecycle.RequestJoin(Alice, 1));
        var closed = runner.Step(f.Flow, hostExited: true);
        Assert.Equal(RunFlowState.SessionClosed, closed.Flow.State);
        Assert.Equal(RunEndReason.Abandoned, closed.Reason);
        Assert.False(closed.RunEnded);
        Assert.Equal(new[] { RunFlowOutput.SessionClosed }, Assert.Single(closed.FlowSteps).Outputs);
        Assert.Same(closed.Flow, runner.Step(ended).Flow);
    }

    [Fact]
    public void InvalidInputs_AreRejected()
    {
        var f = new Fixture(1);
        Assert.Throws<ArgumentNullException>(() => new LitterRunEnd(null!));
        var runner = f.Runner();
        Assert.Throws<ArgumentNullException>(() => runner.Step(null!));
        Assert.Throws<ArgumentOutOfRangeException>(() => LitterRunEnd.ToParticipant((PlayerLifecycleState)999));
    }

    private sealed class Fixture
    {
        public readonly LitterRelayState Litter;
        public readonly RecordingAssignments Assignments = new();
        public readonly PlayerLifecycle Lifecycle;
        public readonly List<PlayerLifecycle.Player> Players = new();
        public readonly RunFlowSnapshot Flow;

        public Fixture(int siblings, RunFlowSnapshot? flow = null)
        {
            Litter = new LitterRelayState(Enumerable.Range(1, siblings).Select(id => new SiblingSeed(id, 12)), 123);
            Lifecycle = new PlayerLifecycle(Litter, new SafeJoinGate(), new DeathClipTimeline(), Assignments,
                (pig, peer) => new Controller(pig, peer == 0 ? ControllerKind.Ai : ControllerKind.Remote));
            Flow = flow ?? DayOne();
        }

        public PlayerLifecycle.Player Register(ulong peer, int slot)
        {
            var player = Lifecycle.Register(peer, slot);
            Players.Add(player);
            return player;
        }

        public void Join(ulong peer, long tick)
        {
            Assert.NotNull(Lifecycle.RequestJoin(peer, tick));
            Lifecycle.ResolveJoins(tick, JoinUnsafeFlags.None);
        }

        public void Choose(ulong peer, int pigId, long tick)
        {
            Lifecycle.QueueChoice(peer, pigId, tick);
            Lifecycle.AdvanceChoices(tick, NoPositions);
        }

        public void JoinAndChoose(ulong peer, int pigId, long tick)
        {
            Join(peer, tick);
            Choose(peer, pigId, tick + 1);
        }

        public LitterRunEnd Runner() => new(Lifecycle);
    }

    private sealed record Controller(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }

    private readonly record struct Change(long Tick, int PigId, ulong Peer);

    private sealed class RecordingAssignments : IControllerAssignments
    {
        public readonly List<Change> Changes = new();
        public bool Reject;

        public IController GetController(int pigId) => new Controller(pigId, ControllerKind.Ai);

        public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
        {
            if (Reject) return false;
            Assert.DoesNotContain(Changes, change => change.Tick == tick && change.PigId == pigId);
            Changes.Add(new Change(tick, pigId, controllerPeerId));
            return true;
        }
    }
}
