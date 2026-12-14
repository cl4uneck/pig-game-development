using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public class PlayerLifecycleTests
{
    private const ulong Guest = 90;
    private const ulong Other = 10;
    private static readonly IReadOnlyDictionary<int, Vector3> NoPositions = new Dictionary<int, Vector3>();

    [Fact]
    public void LobbyJoinWaitsForSafeMomentAndEntersChoice()
    {
        var f = new Fixture(1);
        Assert.Equal(PlayerLifecycleState.Lobby, f.Player.State);
        Assert.Equal(SafeJoinStatus.Waiting, f.Lifecycle.RequestJoin(Guest, 0)!.Value.Status);
        Assert.Empty(f.Lifecycle.ResolveJoins(1, JoinUnsafeFlags.Chase));
        Assert.Equal(PlayerLifecycleState.Lobby, f.Player.State);

        var decision = Assert.Single(f.Lifecycle.ResolveJoins(2, JoinUnsafeFlags.None)).Decision;
        Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, f.Player.State);
        Assert.Empty(f.Assignments.Changes);
    }

    [Fact]
    public void EmptyPoolRejectsJoinWithReasonAndFreeSlots()
    {
        var f = new Fixture(0);
        var decision = f.Lifecycle.RequestJoin(Guest, 0)!.Value;

        Assert.Equal(SafeJoinStatus.Rejected, decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, decision.Reason);
        Assert.Equal(0, decision.FreeSlots);
        Assert.Equal(PlayerLifecycleState.Lobby, f.Player.State);
        Assert.Empty(f.Assignments.Changes);
    }

    [Fact]
    public void PendingJoinUsesGateTimeoutPolicy()
    {
        var f = new Fixture(1, new SafeJoinGate(300, SafeJoinTimeoutPolicy.Reject));
        f.Lifecycle.RequestJoin(Guest, 0);
        Assert.Empty(f.Lifecycle.ResolveJoins(299, JoinUnsafeFlags.Vote));
        var decision = Assert.Single(f.Lifecycle.ResolveJoins(300, JoinUnsafeFlags.Vote)).Decision;
        Assert.Equal(SafeJoinStatus.Rejected, decision.Status);
        Assert.Equal(SafeJoinReason.Timeout, decision.Reason);
        Assert.Equal(300, decision.WaitedTicks);
        Assert.Equal(PlayerLifecycleState.Lobby, f.Player.State);
    }

    [Fact]
    public void ChoiceGivesExactlyOneControllerChange()
    {
        var f = new Fixture(1);
        f.ChooseFirst();
        f.Lifecycle.QueueChoice(Guest, 1, 2);
        f.Lifecycle.AdvanceChoices(2, NoPositions);

        Assert.Equal(PlayerLifecycleState.Controlling, f.Player.State);
        Assert.Equal(1, f.Player.PigId);
        Assert.Equal(Guest, f.Litter.GetSibling(1)!.ControllerPeerId);
        AssertChange(Assert.Single(f.Assignments.Changes), 2, 1, Guest, ControllerKind.Remote);
    }

    [Fact]
    public void ChoiceTimeoutTakesNearestSiblingToActivePlayersAfterTwentySeconds()
    {
        var f = new Fixture(3);
        f.ChooseFirst();
        var other = f.Lifecycle.Register(Other, 1);
        f.Join(Other, 10);
        var positions = new Dictionary<int, Vector3>
        {
            [1] = new Vector3(100, 0, 0),
            [2] = new Vector3(1, 0, 0),
            [3] = new Vector3(101, 0, 0)
        };

        f.Lifecycle.AdvanceChoices(609, positions);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, other.State);
        f.Lifecycle.AdvanceChoices(610, positions);

        Assert.Equal(PlayerLifecycleState.Controlling, other.State);
        Assert.Equal(3, other.PigId);
        Assert.Equal(2, f.Assignments.Changes.Count);
        AssertChange(f.Assignments.Changes[1], 611, 3, Other, ControllerKind.Remote);
    }

    [Fact]
    public void DeathStartsClipAndReleasesControlExactlyOnce()
    {
        var f = new Fixture(2);
        f.ChooseFirst();

        Assert.True(f.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));
        Assert.False(f.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));
        Assert.Equal(PlayerLifecycleState.DeathClip, f.Player.State);
        Assert.Null(f.Player.PigId);
        Assert.False(f.Litter.GetSibling(1)!.IsAlive);
        Assert.Equal(0f, f.Litter.GetSibling(1)!.WeightKg);
        Assert.Equal(2, f.Assignments.Changes.Count);
        AssertChange(f.Assignments.Changes[1], 11, 1, 0, ControllerKind.Ai);
    }

    [Fact]
    public void LeavingDuringDeathClipKeepsSiblingFreeAndRequiresSafeRejoin()
    {
        var f = new Fixture(2);
        f.ChooseFirst();
        Assert.True(f.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10));

        Assert.True(f.Lifecycle.Disconnect(Guest, 20));
        Assert.Equal(PlayerLifecycleState.AwayFromSession, f.Player.State);
        Assert.Null(f.Player.PigId);
        Assert.Equal(2, f.Assignments.Changes.Count);

        Assert.Equal(PlayerLifecycleEvent.None, f.Lifecycle.AdvanceDeathClip(Guest, 25, skip: true));
        Assert.Equal(PlayerLifecycleEvent.None, f.Lifecycle.AdvanceDeathClip(Guest, 115));
        f.Lifecycle.AdvanceChoices(715, NoPositions);

        Assert.Equal(PlayerLifecycleState.AwayFromSession, f.Player.State);
        Assert.False(f.Litter.IsAwaitingChoice(Guest));
        Assert.Equal(0UL, f.Litter.GetSibling(2)!.ControllerPeerId);
        Assert.Equal(2, f.Assignments.Changes.Count);

        Assert.Equal(SafeJoinStatus.Waiting, f.Lifecycle.RequestJoin(Guest, 716)!.Value.Status);
        Assert.Empty(f.Lifecycle.ResolveJoins(717, JoinUnsafeFlags.Chase));
        Assert.Equal(PlayerLifecycleState.AwayFromSession, f.Player.State);
        var decision = Assert.Single(f.Lifecycle.ResolveJoins(718, JoinUnsafeFlags.None)).Decision;
        Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
        Assert.True(decision.RequiresSiblingChoice);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, f.Player.State);
        Assert.Equal(2, f.Assignments.Changes.Count);

        f.Lifecycle.QueueChoice(Guest, 2, 719);
        f.Lifecycle.AdvanceChoices(719, NoPositions);
        Assert.Equal(PlayerLifecycleState.Controlling, f.Player.State);
        Assert.Equal(2, f.Player.PigId);
        Assert.Equal(Guest, f.Litter.GetSibling(2)!.ControllerPeerId);
        Assert.Equal(3, f.Assignments.Changes.Count);
        AssertChange(f.Assignments.Changes[2], 720, 2, Guest, ControllerKind.Remote);
    }

    [Theory]
    [InlineData(true, 25)]
    [InlineData(false, 115)]
    public void ClipSkipAndEndEmitSameChoiceTransitionOnceAndStartNewTimer(bool skip, long finish)
    {
        var f = new Fixture(2);
        f.ChooseFirst();
        f.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10);
        Assert.Equal(PlayerLifecycleEvent.None, f.Lifecycle.AdvanceDeathClip(Guest, 24, skip: true));
        Assert.Equal(PlayerLifecycleState.DeathClip, f.Player.State);
        f.Lifecycle.QueueChoice(Guest, 2, 24);
        f.Lifecycle.AdvanceChoices(24, NoPositions);
        Assert.Equal(PlayerLifecycleEvent.ChoosingSibling, f.Lifecycle.AdvanceDeathClip(Guest, finish, skip));
        Assert.Equal(PlayerLifecycleEvent.None, f.Lifecycle.AdvanceDeathClip(Guest, 115, skip: true));
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, f.Player.State);
        f.Lifecycle.AdvanceChoices(finish + 599, NoPositions);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, f.Player.State);
        f.Lifecycle.AdvanceChoices(finish + 600, NoPositions);
        Assert.Equal(2, f.Player.PigId);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void EmptyPoolAfterClipEliminatesWithoutSpectating(bool skip)
    {
        var f = new Fixture(2);
        f.ChooseFirst();
        f.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10);
        // The pool still had a spare sibling at death, but it was lost during the clip.
        f.Litter.ReportPigDeath(2, 20);

        Assert.Equal(PlayerLifecycleEvent.Eliminated, f.Lifecycle.AdvanceDeathClip(Guest, skip ? 25 : 115, skip));
        Assert.Equal(PlayerLifecycleState.Eliminated, f.Player.State);
        Assert.Null(f.Player.PigId);
        Assert.Null(f.Lifecycle.RequestJoin(Guest, 116));
        f.Lifecycle.QueueChoice(Guest, 2, 116);
        f.Lifecycle.AdvanceChoices(116, NoPositions);
        Assert.Equal(PlayerLifecycleState.Eliminated, f.Player.State);
        Assert.Equal(2, f.Assignments.Changes.Count);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void EliminatedPlayerGetsRunEndTagEvenIfRunEndsDuringClip(bool duringClip)
    {
        var f = new Fixture(1);
        f.ChooseFirst();
        f.Lifecycle.ReportDeath(Guest, DeathCause.Crush, 10);
        if (duringClip) f.Lifecycle.EndRun();
        Assert.Equal(PlayerLifecycleEvent.Eliminated, f.Lifecycle.AdvanceDeathClip(Guest, 115));
        if (!duringClip)
        {
            Assert.Equal(PlayerLifecycleState.Eliminated, f.Player.State);
            f.Lifecycle.EndRun();
        }
        Assert.Equal(PlayerLifecycleState.RunEndTag, f.Player.State);
        Assert.Null(f.Player.PigId);
    }

    [Fact]
    public void LeavingTurnsTheGuestPigIntoAnNpcExactlyOnce()
    {
        var f = new Fixture(1);
        f.ChooseFirst();
        Assert.True(f.Lifecycle.Disconnect(Guest, 2));
        Assert.False(f.Lifecycle.Disconnect(Guest, 2));
        Assert.Equal(PlayerLifecycleState.AwayFromSession, f.Player.State);
        Assert.Null(f.Player.PigId);
        Assert.Equal(0UL, f.Litter.GetSibling(1)!.ControllerPeerId);
        Assert.True(f.Litter.GetSibling(1)!.IsAlive);
        Assert.Equal(2, f.Assignments.Changes.Count);
        AssertChange(f.Assignments.Changes[1], 3, 1, 0, ControllerKind.Ai);
    }

    [Fact]
    public void ReturningGuestGetsLiveNpcPigImmediatelyWithoutChoosing()
    {
        var f = new Fixture(1);
        f.ChooseFirst();
        f.Lifecycle.Disconnect(Guest, 2);

        var decision = f.Lifecycle.RequestJoin(Guest, 3)!.Value;

        Assert.Equal(SafeJoinReason.ReturningToOwnPig, decision.Reason);
        Assert.False(decision.RequiresSiblingChoice);
        Assert.Equal(PlayerLifecycleState.Controlling, f.Player.State);
        Assert.Equal(1, f.Player.PigId);
        Assert.Equal(3, f.Assignments.Changes.Count);
        AssertChange(f.Assignments.Changes[2], 4, 1, Guest, ControllerKind.Remote);
    }

    [Fact]
    public void ReturningGuestWhoseNpcDiedMustChooseAgain()
    {
        var f = new Fixture(2);
        f.ChooseFirst();
        f.Lifecycle.Disconnect(Guest, 2);
        f.Litter.ReportPigDeath(1, 3);
        Assert.Equal(SafeJoinStatus.Waiting, f.Lifecycle.RequestJoin(Guest, 3)!.Value.Status);
        f.Lifecycle.ResolveJoins(3, JoinUnsafeFlags.None);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, f.Player.State);
        Assert.Equal(2, f.Assignments.Changes.Count);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void SameTickRaceGoesToLowestPlayerSlotForFiftyRuns(bool reverse)
    {
        for (int run = 0; run < 50; run++)
        {
            var f = new Fixture(1);
            // Peer order is the reverse of slot order.
            var other = f.Lifecycle.Register(Other, 1);
            f.Join(Guest, 0);
            f.Join(Other, 1);
            foreach (ulong peer in reverse ? new[] { Other, Guest } : new[] { Guest, Other })
                f.Lifecycle.QueueChoice(peer, 1, 2);

            f.Lifecycle.AdvanceChoices(2, NoPositions);

            Assert.Equal(Guest, f.Litter.GetSibling(1)!.ControllerPeerId);
            Assert.Equal(1, f.Player.PigId);
            Assert.Equal(PlayerLifecycleState.ChoosingSibling, other.State);
            Assert.Null(other.PigId);
            AssertChange(Assert.Single(f.Assignments.Changes), 3, 1, Guest, ControllerKind.Remote);
        }
    }

    [Fact]
    public void PigReleasedWhileFormerOwnerIsWaitingCanBeReclaimedAfterGateAdmission()
    {
        var f = new Fixture(2);
        f.ChooseFirst();
        f.Lifecycle.Register(Other, 1);
        f.Lifecycle.Disconnect(Guest, 2);
        f.Join(Other, 3);
        f.Lifecycle.QueueChoice(Other, 1, 3);
        f.Lifecycle.AdvanceChoices(3, NoPositions);
        Assert.Equal(SafeJoinStatus.Waiting, f.Lifecycle.RequestJoin(Guest, 4)!.Value.Status);
        Assert.Empty(f.Lifecycle.ResolveJoins(4, JoinUnsafeFlags.Chase));
        f.Lifecycle.Disconnect(Other, 5);

        var decision = Assert.Single(f.Lifecycle.ResolveJoins(6, JoinUnsafeFlags.None)).Decision;

        Assert.Equal(SafeJoinReason.ReturningToOwnPig, decision.Reason);
        Assert.False(decision.RequiresSiblingChoice);
        Assert.Equal(1, f.Player.PigId);
        Assert.Equal(Guest, f.Litter.GetSibling(1)!.ControllerPeerId);
    }

    [Fact]
    public void RealAssignmentsApplyOwnershipAndClearAcknowledgementsAtNextTick()
    {
        var world = new SimWorldState();
        world.AddPig(new PigSnapshot(1, Vector3.Zero, Vector3.Zero, 0));
        var assignments = new ControllerAssignments(world);
        var npc = new Controller(8, ControllerKind.Ai);
        var remote = new Controller(8, ControllerKind.Remote);
        assignments.Bind(1, npc);
        var litter = new LitterRelayState(new[] { new SiblingSeed(1, 12) }, 123);
        var lifecycle = new PlayerLifecycle(litter, new SafeJoinGate(), new DeathClipTimeline(), assignments,
            (pig, peer) => peer == 0 ? npc : remote);
        lifecycle.Register(Guest, 0);
        lifecycle.RequestJoin(Guest, 0);
        lifecycle.ResolveJoins(0, JoinUnsafeFlags.None);
        lifecycle.QueueChoice(Guest, 1, 0);
        lifecycle.AdvanceChoices(0, NoPositions);

        Assert.Same(npc, assignments.GetController(1));
        assignments.BeginTick();
        Assert.Same(remote, assignments.GetController(1));
        Assert.Equal(Guest, world.Capture().Pigs[0].ControllerPeerId);
        world.ConfirmInput(1, 1);

        Assert.True(lifecycle.ReportDeath(Guest, DeathCause.Crush, 1));
        Assert.Equal(1, world.Capture().GetConfirmedInputTick(1));
        assignments.BeginTick();
        Assert.Same(npc, assignments.GetController(1));
        Assert.Equal(0UL, world.Capture().Pigs[0].ControllerPeerId);
        Assert.Null(world.Capture().GetConfirmedInputTick(1));
    }

    [Fact]
    public void RejectedControllerChangeLeavesManualChoiceAvailableForRetry()
    {
        var f = new Fixture(1);
        f.Join(Guest, 0);
        f.Assignments.Reject = true;
        f.Lifecycle.QueueChoice(Guest, 1, 1);
        f.Lifecycle.AdvanceChoices(1, NoPositions);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, f.Player.State);
        Assert.Equal(0UL, f.Litter.GetSibling(1)!.ControllerPeerId);

        f.Assignments.Reject = false;
        f.Lifecycle.QueueChoice(Guest, 1, 2);
        f.Lifecycle.AdvanceChoices(2, NoPositions);
        Assert.Equal(PlayerLifecycleState.Controlling, f.Player.State);
        Assert.Single(f.Assignments.Changes);
    }

    [Fact]
    public void RejectedAutomaticControllerChangeRetriesTheSamePig()
    {
        var f = new Fixture(2);
        f.Join(Guest, 0);
        f.Assignments.Reject = true;
        f.Lifecycle.AdvanceChoices(600, NoPositions);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, f.Player.State);
        Assert.Null(f.Player.PigId);

        f.Assignments.Reject = false;
        f.Lifecycle.AdvanceChoices(601, NoPositions);
        Assert.Equal(PlayerLifecycleState.Controlling, f.Player.State);
        Assert.Equal(1, f.Player.PigId);
        AssertChange(Assert.Single(f.Assignments.Changes), 602, 1, Guest, ControllerKind.Remote);
    }

    [Theory]
    [InlineData(1, PlayerLifecycleState.Eliminated)]
    [InlineData(2, PlayerLifecycleState.ChoosingSibling)]
    public void AutomaticChoiceDoesNotRetryBindingADeadSibling(int siblings, PlayerLifecycleState expectedState)
    {
        var f = new Fixture(siblings);
        f.Join(Guest, 0);
        f.Assignments.Reject = true;
        f.Lifecycle.AdvanceChoices(600, NoPositions);
        Assert.Equal(1, f.Litter.GetControlledPigId(Guest));

        f.Litter.ReportPigDeath(1, 601);
        f.Assignments.Reject = false;
        f.Lifecycle.AdvanceChoices(601, NoPositions);

        Assert.Equal(expectedState, f.Player.State);
        Assert.Null(f.Player.PigId);
        Assert.Empty(f.Assignments.Changes);
        if (siblings == 2)
        {
            f.Lifecycle.QueueChoice(Guest, 2, 602);
            f.Lifecycle.AdvanceChoices(602, NoPositions);
            Assert.Equal(2, f.Player.PigId);
            AssertChange(Assert.Single(f.Assignments.Changes), 603, 2, Guest, ControllerKind.Remote);
        }
    }

    private static void AssertChange(Change change, long tick, int pigId, ulong peer, ControllerKind kind)
    {
        Assert.Equal((tick, pigId, peer, kind), (change.Tick, change.PigId, change.Peer, change.Controller.Kind));
    }

    private sealed class Fixture
    {
        public readonly LitterRelayState Litter;
        public readonly RecordingAssignments Assignments = new();
        public readonly PlayerLifecycle Lifecycle;
        public readonly PlayerLifecycle.Player Player;

        public Fixture(int siblings, SafeJoinGate? gate = null)
        {
            Litter = new LitterRelayState(Enumerable.Range(1, siblings).Select(id => new SiblingSeed(id, 12)), 123);
            Lifecycle = new PlayerLifecycle(Litter, gate ?? new SafeJoinGate(), new DeathClipTimeline(), Assignments,
                (pig, peer) => new Controller(pig, peer == 0 ? ControllerKind.Ai : ControllerKind.Remote));
            Player = Lifecycle.Register(Guest, 0);
        }

        public void Join(ulong peer, long tick)
        {
            Lifecycle.RequestJoin(peer, tick);
            Lifecycle.ResolveJoins(tick, JoinUnsafeFlags.None);
        }

        public void ChooseFirst()
        {
            Join(Guest, 0);
            Lifecycle.QueueChoice(Guest, 1, 1);
            Lifecycle.AdvanceChoices(1, NoPositions);
        }
    }

    private readonly record struct Change(long Tick, int PigId, ulong Peer, IController Controller);

    private sealed class RecordingAssignments : IControllerAssignments
    {
        public readonly List<Change> Changes = new();
        public bool Reject;

        public IController GetController(int pigId) => new Controller(pigId, ControllerKind.Ai);

        public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
        {
            if (Reject) return false;
            Assert.DoesNotContain(Changes, change => change.Tick == tick && change.PigId == pigId);
            Changes.Add(new Change(tick, pigId, controllerPeerId, controller));
            return true;
        }
    }

    private sealed record Controller(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }
}
