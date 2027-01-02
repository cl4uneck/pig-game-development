using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public class HostSessionLoopTests
{
    private readonly ITestOutputHelper _output;
    private readonly SimWorldState _world = new();
    private readonly SafeJoinGate _gate = new();
    private readonly HostSessionLoop _loop;
    private readonly PlayerLifecycle _players;
    private readonly List<SimCommand> _applied = new();
    private readonly ulong[] _peers = { 1, 7, 8 };
    private readonly PlayerLifecycle.Player _waiting;
    private int _collections;

    public HostSessionLoopTests(ITestOutputHelper output)
    {
        _output = output;
        var assignments = new ControllerAssignments(_world);
        var litter = new LitterRelayState(Enumerable.Range(1, 4).Select(id => new SiblingSeed(id, 12)), 123);
        _players = new PlayerLifecycle(litter, _gate, new DeathClipTimeline(), assignments,
            (pig, peer) => new Source(this, pig - 1, peer == 1 ? ControllerKind.Local :
                peer == 0 ? ControllerKind.Ai : ControllerKind.Remote));
        _loop = new HostSessionLoop(_world, assignments, _players, _peers[0], command =>
        {
            _applied.Add(command);
            _world.ConfirmInput(command.PlayerSlot + 1, command.Tick);
        });
        for (int i = 0; i < _peers.Length; i++)
        {
            _world.AddPig(new PigSnapshot(i + 1, default, default, 0));
            assignments.Bind(i + 1, new Source(this, i, ControllerKind.Ai));
            _players.Register(_peers[i], i);
            Assert.Equal(SafeJoinStatus.Waiting, _loop.RequestJoin(_peers[i])!.Value.Status);
            Assert.Equal(SafeJoinStatus.Admitted, Assert.Single(_loop.ResolveJoins(JoinUnsafeFlags.None)).Decision.Status);
            _players.QueueChoice(_peers[i], i + 1, 0);
        }
        _players.AdvanceChoices(0, new Dictionary<int, Vector3>());
        _waiting = _players.Register(9, 3);
        Assert.True(_loop.Apply(RunFlowInput.LayoutAccepted()).Accepted);
        Assert.True(_loop.Apply(RunFlowInput.PrologueCompleted()).Accepted);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void R4_HostExitFreezesWorldAndPendingWork(bool voting)
    {
        var before = Assert.IsType<SimSnapshot>(_loop.Tick());
        Assert.Equal(_peers, before.Pigs.Select(p => p.ControllerPeerId));
        Assert.Equal(3, _collections);
        Assert.Equal(3, _applied.Count);
        Assert.True(_loop.TryEnqueue(new SimCommand(2, 1, 5, 1)));
        Assert.True(_loop.TryScheduleControllerChange(2, 2, 0, new Source(this, 1, ControllerKind.Ai)));
        Assert.Equal(SafeJoinStatus.Waiting, _loop.RequestJoin(9)!.Value.Status);
        Assert.Empty(_loop.ResolveJoins(JoinUnsafeFlags.Vote));
        if (voting)
        {
            for (var phase = DayPhase.Inspection; phase <= DayPhase.Freedom; phase++)
                Assert.True(_loop.Apply(RunFlowInput.PhaseBoundary(phase)).Accepted);
            Assert.True(_loop.Apply(RunFlowInput.ForkZoneGathered()).Accepted);
        }
        Assert.Equal(voting ? RunFlowState.ForkVote : RunFlowState.StageDay, _loop.Flow.State);
        Trace("before", before);

        var exit = _loop.Apply(RunFlowInput.HostExited());
        Assert.True(exit.Accepted);
        Assert.Equal(RunFlowOutput.SessionClosed, Assert.Single(exit.Outputs));
        Assert.Equal(RunFlowState.SessionClosed, exit.Snapshot.State);
        Assert.Null(exit.Snapshot.EndReason);
        Assert.False(exit.Snapshot.GroupEnding);

        foreach (var late in new[] { RunFlowInput.VoteResolved(true), RunFlowInput.HostExited() })
        {
            var step = _loop.Apply(late);
            Assert.Equal(RunFlowRejection.Terminal, step.Rejection);
            Assert.Empty(step.Outputs);
            Assert.Same(exit.Snapshot, _loop.Flow);
            Assert.False(_loop.TryEnqueue(new SimCommand(2, 1, 6, 1)));
            Assert.False(_loop.TryEnqueue(new SimCommand(2, 2, 7, 1)));
            Assert.False(_loop.TryScheduleControllerChange(2, 3, 0, new Source(this, 2, ControllerKind.Ai)));
            Assert.False(_loop.DisconnectGuest(7));
            Assert.Null(_loop.RequestJoin(9));
            Assert.Empty(_loop.ResolveJoins(JoinUnsafeFlags.None));
            Assert.Null(_loop.Tick());
            Assert.True(_gate.IsPending(9));
            Assert.Equal(PlayerLifecycleState.Lobby, _waiting.State);
            var after = _world.Capture();
            Assert.Equal(1, after.Tick);
            Assert.Equal(before.ComputeWorldHash(), after.ComputeWorldHash());
            Assert.Equal(_peers, after.Pigs.Select(p => p.ControllerPeerId));
            for (int pig = 1; pig <= 3; pig++)
            {
                Assert.Equal(1, before.GetConfirmedInputTick(pig));
                Assert.Equal(before.GetConfirmedInputTick(pig), after.GetConfirmedInputTick(pig));
            }
            Assert.Equal(3, _collections);
            Assert.Equal(3, _applied.Count);
            Trace("after", after);
        }
    }

    [Fact]
    public void HostExitDuringSiblingChoiceDoesNotEndRunOrAdmitNewGuests()
    {
        Assert.NotNull(_loop.Tick());
        Assert.Equal(SafeJoinStatus.Waiting, _loop.RequestJoin(9)!.Value.Status);
        Assert.Single(_loop.ResolveJoins(JoinUnsafeFlags.None));
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, _waiting.State);

        Assert.True(_loop.Apply(RunFlowInput.HostExited()).Accepted);
        Assert.Null(_loop.RequestJoin(10));
        Assert.Null(_loop.Tick());
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, _waiting.State);
        Assert.Null(_loop.Flow.EndReason);
        Assert.Equal(1, _world.Tick);
    }

    [Fact]
    public void GuestExitReleasesOnlyItsPigAndHostKeepsTicking()
    {
        Assert.NotNull(_loop.Tick());
        Assert.True(_loop.DisconnectGuest(7));
        Assert.True(_loop.TryEnqueue(new SimCommand(2, 2, 5, 1)));
        var next = Assert.IsType<SimSnapshot>(_loop.Tick());
        Assert.Equal(2, next.Tick);
        Assert.Equal(new ulong[] { 1, 0, 8 }, next.Pigs.Select(p => p.ControllerPeerId));
        Assert.Null(next.GetConfirmedInputTick(2));
        Assert.Contains(new SimCommand(2, 2, 5, 1), _applied);
        Assert.Equal(RunFlowState.StageDay, _loop.Flow.State);
    }

    [Fact]
    public void HostCannotBeReleasedAsAGuest()
    {
        Assert.NotNull(_loop.Tick());
        Assert.False(_loop.DisconnectGuest(_peers[0]));
        var next = Assert.IsType<SimSnapshot>(_loop.Tick());
        Assert.Equal(_peers, next.Pigs.Select(p => p.ControllerPeerId));
        Assert.Equal(2, next.GetConfirmedInputTick(1));
        Assert.Equal(RunFlowOutput.SessionClosed, Assert.Single(_loop.Apply(RunFlowInput.HostExited()).Outputs));
        Assert.Null(_loop.Tick());
    }

    [Fact]
    public void HostExitBeforeFirstTickLeavesInitialAssignmentsPending()
    {
        var initial = _world.Capture();
        Assert.True(_loop.Apply(RunFlowInput.HostExited()).Accepted);
        Assert.Null(_loop.Tick());
        Assert.Equal(0, _world.Tick);
        Assert.Equal(initial.ComputeWorldHash(), _world.Capture().ComputeWorldHash());
        Assert.Equal(0, _collections);
        Assert.Empty(_applied);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void HostExitAtJoinDeadlinePreemptsUnresolvedAdmission(bool exitFirst)
    {
        Assert.Equal(SafeJoinStatus.Waiting, _loop.RequestJoin(9)!.Value.Status);
        for (long tick = 1; tick < _gate.MaxWaitTicks; tick++)
        {
            Assert.NotNull(_loop.Tick());
            Assert.Empty(_loop.ResolveJoins(JoinUnsafeFlags.Vote));
        }
        Assert.Equal(_gate.MaxWaitTicks - 1, _loop.RequestJoin(9)!.Value.WaitedTicks);
        var deadline = Assert.IsType<SimSnapshot>(_loop.Tick());
        Assert.Equal(_gate.MaxWaitTicks, deadline.Tick);
        if (!exitFirst)
        {
            var decision = Assert.Single(_loop.ResolveJoins(JoinUnsafeFlags.Vote)).Decision;
            Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
            Assert.Equal(SafeJoinReason.Timeout, decision.Reason);
            Assert.Equal(_gate.MaxWaitTicks, decision.WaitedTicks);
        }

        Assert.True(_loop.Apply(RunFlowInput.HostExited()).Accepted);
        Assert.Empty(_loop.ResolveJoins(JoinUnsafeFlags.Vote));
        Assert.Null(_loop.Tick());
        Assert.Equal(exitFirst, _gate.IsPending(9));
        Assert.Equal(exitFirst ? PlayerLifecycleState.Lobby : PlayerLifecycleState.ChoosingSibling, _waiting.State);
        Assert.Equal(deadline.ComputeWorldHash(), _world.Capture().ComputeWorldHash());
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void ReturningGuestRegainsControlOnlyIfHostStillTicks(bool exitBeforeBinding)
    {
        Assert.NotNull(_loop.Tick());
        Assert.True(_loop.DisconnectGuest(7));
        var npc = Assert.IsType<SimSnapshot>(_loop.Tick());
        Assert.Equal(0UL, npc.Pigs[1].ControllerPeerId);
        Assert.Null(npc.GetConfirmedInputTick(2));
        var rejoin = _loop.RequestJoin(7)!.Value;
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, rejoin.Reason);
        Assert.False(rejoin.RequiresSiblingChoice);
        Assert.Null(_loop.RequestJoin(7));
        if (!exitBeforeBinding)
        {
            var returned = Assert.IsType<SimSnapshot>(_loop.Tick());
            Assert.Equal(_peers, returned.Pigs.Select(p => p.ControllerPeerId));
            Assert.Equal(3, returned.GetConfirmedInputTick(2));
        }

        Assert.True(_loop.Apply(RunFlowInput.HostExited()).Accepted);
        Assert.Null(_loop.RequestJoin(7));
        Assert.Null(_loop.Tick());
        var frozen = _world.Capture();
        Assert.Equal(exitBeforeBinding ? 2 : 3, frozen.Tick);
        Assert.Equal(exitBeforeBinding ? 0UL : 7UL, frozen.Pigs[1].ControllerPeerId);
        Assert.Equal(exitBeforeBinding ? null : (long?)3, frozen.GetConfirmedInputTick(2));
    }

    [Fact]
    public void HostExitPreventsQueuedGuestFromReclaimingNewlyReleasedPig()
    {
        Assert.NotNull(_loop.Tick());
        Assert.True(_loop.DisconnectGuest(7));
        Assert.NotNull(_loop.Tick());
        Assert.Equal(SafeJoinStatus.Waiting, _loop.RequestJoin(9)!.Value.Status);
        Assert.Single(_loop.ResolveJoins(JoinUnsafeFlags.None));
        _players.QueueChoice(9, 2, _world.Tick);
        _players.AdvanceChoices(_world.Tick, new Dictionary<int, Vector3>());
        Assert.Equal(9UL, Assert.IsType<SimSnapshot>(_loop.Tick()).Pigs[1].ControllerPeerId);

        var queued = _loop.RequestJoin(7)!.Value;
        Assert.Equal(SafeJoinStatus.Waiting, queued.Status);
        Assert.Equal(1, queued.FreeSlots);
        Assert.Empty(_loop.ResolveJoins(JoinUnsafeFlags.NightSave));
        Assert.True(_loop.DisconnectGuest(9));
        var released = Assert.IsType<SimSnapshot>(_loop.Tick());
        Assert.Equal(0UL, released.Pigs[1].ControllerPeerId);

        Assert.True(_loop.Apply(RunFlowInput.HostExited()).Accepted);
        Assert.Null(_loop.RequestJoin(7));
        Assert.Empty(_loop.ResolveJoins(JoinUnsafeFlags.None));
        Assert.True(_gate.IsPending(7));
        Assert.Null(_loop.Tick());
        Assert.Equal(released.ComputeWorldHash(), _world.Capture().ComputeWorldHash());
    }

    private void Trace(string phase, SimSnapshot snapshot) =>
        _output.WriteLine($"R4 {phase} {_loop.Flow.State} tick={snapshot.Tick} hash={snapshot.ComputeWorldHash():x16} " +
            $"collections={_collections} applied={_applied.Count} ack={snapshot.GetConfirmedInputTick(2)}");

    private sealed record Source(HostSessionLoopTests Fixture, int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue)
        {
            Fixture._collections++;
            if (Kind != ControllerKind.Ai) queue.TryEnqueue(new SimCommand(tick, PlayerSlot, 0, 1));
        }
    }
}
