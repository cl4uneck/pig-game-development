using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public sealed class RemoteInputControllerTests(ITestOutputHelper output)
{
    // Pig IDs and player slots differ on purpose: the controller checks the slot, the world the pig.
    private const int PigA = 10;
    private const int SlotA = 1;
    private const int PigB = 20;
    private const int SlotB = 2;
    private const ulong PeerA = 7;
    private const ulong PeerB = 8;
    private const ulong NewPeer = 9;
    private const int Move = 1;

    [Fact]
    public void AcceptsOnlyTheCurrentPeerForTheBoundPigAndSlot()
    {
        var host = new Host();
        var a = host.BindRemote(PigA, SlotA);
        var b = host.BindRemote(PigB, SlotB);

        Assert.False(a.TryReceive(0, Cmd(1, SlotA, 0, 1)));
        Assert.False(a.TryReceive(PeerB, Cmd(1, SlotA, 0, 1)));
        Assert.False(a.TryReceive(99, Cmd(1, SlotA, 0, 1)));
        Assert.False(a.TryReceive(PeerA, Cmd(1, SlotB, 0, 1)));
        Assert.False(a.TryReceive(PeerA, Cmd(1, PigA, 0, 1)));
        Assert.False(b.TryReceive(PeerA, Cmd(1, SlotB, 0, 1)));
        Assert.False(a.TryReceive(PeerA, Cmd(0, SlotA, 0, 1)));
        Assert.False(a.TryReceive(PeerA, Cmd(1 + SimTick.Hz, SlotA, 0, 1)));

        var unknown = new RemoteInputController(host.World, host.Assignments, pigId: 42, playerSlot: 3);
        Assert.False(unknown.TryReceive(PeerA, Cmd(1, 3, 0, 1)));
        var unbound = new RemoteInputController(host.World, host.Assignments, PigA, SlotA);
        Assert.False(unbound.TryReceive(PeerA, Cmd(1, SlotA, 0, 1)));
        Assert.Equal(0, a.BufferedCount + b.BufferedCount + unknown.BufferedCount + unbound.BufferedCount);

        Assert.True(a.TryReceive(PeerA, Cmd(1, SlotA, 0, 1)));
        Assert.True(a.TryReceive(PeerA, Cmd(SimTick.Hz, SlotA, 0, 1)));
        var applied = host.Step();
        Assert.Equal(new[] { Cmd(1, SlotA, 0, 1) }, applied);
        Assert.Equal(1, host.Confirmed(PigA));
        Assert.Null(host.Confirmed(PigB));

        var queue = new CommandQueue();
        unknown.CollectCommands(1, queue);
        unbound.CollectCommands(1, queue);
        Assert.Equal(0, queue.Count);
        Assert.False(unknown.TryConfirmApplied(Cmd(1, 3, 0, 1)));
        Assert.False(unbound.TryConfirmApplied(Cmd(1, SlotA, 0, 1)));
    }

    [Fact]
    public void RemoteControllerOfAnAiPigAcceptsNoPeer()
    {
        var host = new Host(peerB: 0);
        var b = host.BindRemote(PigB, SlotB);

        Assert.False(b.TryReceive(0, Cmd(1, SlotB, 0, 1)));
        Assert.False(b.TryReceive(PeerB, Cmd(1, SlotB, 0, 1)));
        Assert.Empty(host.Step());
        Assert.Null(host.Confirmed(PigB));
    }

    [Fact]
    public void ConfirmsOnlyTheAppliedCommandOfTheCurrentAssignment()
    {
        var host = new Host();
        var a = host.BindRemote(PigA, SlotA);
        Assert.True(a.TryReceive(PeerA, Cmd(1, SlotA, 0, 3)));
        Assert.True(a.TryReceive(PeerA, Cmd(1, SlotA, 0, 2)));
        Assert.False(a.TryReceive(PeerA, Cmd(1, SlotA, 0, 3)));
        Assert.True(a.TryReceive(PeerA, Cmd(2, SlotA, 0, 1)));

        Assert.False(a.TryConfirmApplied(Cmd(0, SlotA, 0, 2)));
        long tick = host.Assignments.BeginTick();
        Assert.False(a.TryConfirmApplied(Cmd(tick, SlotA, 0, 2)));

        var queue = new CommandQueue();
        host.Assignments.CollectCommands(queue);
        var batch = new List<SimCommand>();
        queue.DrainThrough(tick, batch);
        Assert.Equal(new[] { Cmd(1, SlotA, 0, 2) }, batch);

        Assert.False(a.TryConfirmApplied(Cmd(1, SlotA, 0, 3)));
        Assert.False(a.TryConfirmApplied(Cmd(1, SlotA, 1, 2)));
        Assert.False(a.TryConfirmApplied(Cmd(1, SlotB, 0, 2)));
        Assert.False(a.TryConfirmApplied(Cmd(2, SlotA, 0, 1)));
        Assert.Null(host.Confirmed(PigA));
        Assert.True(a.TryConfirmApplied(batch[0]));
        Assert.Equal(1, host.Confirmed(PigA));

        var replaced = host.Remote(PigA, SlotA);
        Assert.True(host.Assignments.TryScheduleControllerChange(2, PigA, PeerA, replaced));
        Assert.Empty(host.Step());
        Assert.False(a.TryConfirmApplied(Cmd(2, SlotA, 0, 1)));
        Assert.Null(host.Confirmed(PigA));
    }

    [Fact]
    public void CollectingLeavesTheWorldUnchangedAndRepeatsTheSameCommands()
    {
        var host = new Host();
        var a = host.BindRemote(PigA, SlotA);
        var b = host.BindRemote(PigB, SlotB);
        Assert.True(a.TryReceive(PeerA, Cmd(1, SlotA, 1, 1)));
        Assert.True(a.TryReceive(PeerA, Cmd(1, SlotA, 0, -1)));
        Assert.True(b.TryReceive(PeerB, Cmd(1, SlotB, 0, 2)));

        long tick = host.Assignments.BeginTick();
        ulong before = host.Hash();
        var first = new CommandQueue();
        var second = new CommandQueue();
        host.Assignments.CollectCommands(first);
        host.Assignments.CollectCommands(second);
        Assert.Equal(before, host.Hash());

        var firstBatch = new List<SimCommand>();
        var secondBatch = new List<SimCommand>();
        first.DrainThrough(tick, firstBatch);
        second.DrainThrough(tick, secondBatch);
        Assert.Equal(new[] { Cmd(1, SlotA, 0, -1), Cmd(1, SlotA, 1, 1), Cmd(1, SlotB, 0, 2) }, firstBatch);
        Assert.Equal(firstBatch, secondBatch);
        Assert.Equal(3, a.BufferedCount + b.BufferedCount);
    }

    [Fact]
    public void TraceSevenToAiToNineAndBackToSeven()
    {
        var first = RunHandoverTrace();
        var second = RunHandoverTrace();
        Assert.Equal(first, second);
        foreach (var line in first) output.WriteLine(line.ToString());
    }

    private List<TraceLine> RunHandoverTrace()
    {
        var host = new Host();
        var seven = host.BindRemote(PigA, SlotA);
        var b = host.BindRemote(PigB, SlotB);
        var trace = new List<TraceLine>();

        void Record(IReadOnlyList<SimCommand> applied)
        {
            host.World.TryGetPig(PigA, out var pig);
            trace.Add(new TraceLine(host.World.Tick, pig.ControllerPeerId,
                string.Join(" ", applied.Select(c => c.ToString())),
                host.Confirmed(PigA), host.Confirmed(PigB), host.Hash()));
        }

        void SendB(long tick) => Assert.True(b.TryReceive(PeerB, Cmd(tick, SlotB, 0, 1)));

        // Ticks 1-4: peer 7 drives pig A. Before tick 4 it also sends input for ticks 5, 6 and 11.
        var ai = new AiController(SlotA);
        Assert.True(host.Assignments.TryScheduleControllerChange(5, PigA, 0, ai));
        for (long t = 1; t <= 4; t++)
        {
            Assert.True(seven.TryReceive(PeerA, Cmd(t, SlotA, 0, 1)));
            SendB(t);
            if (t == 4)
            {
                Assert.True(seven.TryReceive(PeerA, Cmd(5, SlotA, 0, 10)));
                Assert.True(seven.TryReceive(PeerA, Cmd(6, SlotA, 0, 10)));
                Assert.True(seven.TryReceive(PeerA, Cmd(11, SlotA, 0, 10)));
            }
            var applied = host.Step();
            Assert.Equal(new[] { Cmd(t, SlotA, 0, 1), Cmd(t, SlotB, 0, 1) }, applied);
            Assert.Equal(t, host.Confirmed(PigA));
            Record(applied);
        }

        // Ticks 5-6: AI. Input buffered by peer 7 for these ticks stays with the old controller.
        var nine = host.Remote(PigA, SlotA);
        Assert.True(host.Assignments.TryScheduleControllerChange(7, PigA, NewPeer, nine));
        for (long t = 5; t <= 6; t++)
        {
            SendB(t);
            var applied = host.Step();
            Assert.Equal(new[] { Cmd(t, SlotB, 0, 1) }, applied);
            Assert.Null(host.Confirmed(PigA));
            Assert.False(seven.TryReceive(PeerA, Cmd(t + 1, SlotA, 0, 1)));
            Assert.False(nine.TryReceive(NewPeer, Cmd(t + 1, SlotA, 0, 1)));
            Assert.False(seven.TryConfirmApplied(Cmd(t, SlotA, 0, 10)));
            Record(applied);
        }

        // Ticks 7-9: peer 9. The previous peer 7 is rejected by both controllers.
        var sevenAgain = host.Remote(PigA, SlotA);
        Assert.True(host.Assignments.TryScheduleControllerChange(10, PigA, PeerA, sevenAgain));
        for (long t = 7; t <= 9; t++)
        {
            if (t > 7) Assert.True(nine.TryReceive(NewPeer, Cmd(t, SlotA, 0, 2)));
            Assert.False(nine.TryReceive(PeerA, Cmd(t, SlotA, 1, 5)));
            Assert.False(seven.TryReceive(PeerA, Cmd(t, SlotA, 1, 5)));
            Assert.False(sevenAgain.TryReceive(PeerA, Cmd(t, SlotA, 1, 5)));
            SendB(t);
            var applied = host.Step();
            var expected = t > 7 ? new[] { Cmd(t, SlotA, 0, 2), Cmd(t, SlotB, 0, 1) } : new[] { Cmd(t, SlotB, 0, 1) };
            Assert.Equal(expected, applied);
            Assert.Equal(t > 7 ? t : (long?)null, host.Confirmed(PigA));
            Record(applied);
        }

        // Ticks 10-12: peer 7 again, through a new controller. Its old input for tick 11 is not applied.
        Assert.True(nine.TryReceive(NewPeer, Cmd(10, SlotA, 0, 2)));
        for (long t = 10; t <= 12; t++)
        {
            if (t == 12) Assert.True(sevenAgain.TryReceive(PeerA, Cmd(t, SlotA, 0, 3)));
            if (t > 10) Assert.False(nine.TryReceive(NewPeer, Cmd(t, SlotA, 0, 2)));
            SendB(t);
            var applied = host.Step();
            var expected = t == 12 ? new[] { Cmd(t, SlotA, 0, 3), Cmd(t, SlotB, 0, 1) } : new[] { Cmd(t, SlotB, 0, 1) };
            Assert.Equal(expected, applied);
            Assert.Equal(t == 12 ? 12L : (long?)null, host.Confirmed(PigA));
            Record(applied);
        }

        // Pig B kept its own peer, input and acknowledgement throughout.
        Assert.All(trace, line => Assert.Equal(line.Tick, line.ConfirmedB));
        host.World.TryGetPig(PigA, out var a);
        host.World.TryGetPig(PigB, out var pigB);
        Assert.Equal(new Vector3(4 + 2 * 2 + 3, 0, 0), a.Position);
        Assert.Equal(new Vector3(12, 0, 0), pigB.Position);
        Assert.Equal(PeerB, pigB.ControllerPeerId);
        return trace;
    }

    [Fact]
    public void SameInstanceRegainingThePigAfterAiStartsWithAnEmptyBuffer()
    {
        var host = new Host();
        var seven = host.BindRemote(PigA, SlotA);
        Assert.True(host.Assignments.TryScheduleControllerChange(2, PigA, 0, new AiController(SlotA)));
        Assert.True(host.Assignments.TryScheduleControllerChange(4, PigA, PeerA, seven));
        Assert.True(seven.TryReceive(PeerA, Cmd(4, SlotA, 0, 9)));
        Assert.True(seven.TryReceive(PeerA, Cmd(5, SlotA, 0, 9)));

        for (int i = 0; i < 3; i++) Assert.Empty(host.Step());
        Assert.Equal(2, seven.BufferedCount);

        Assert.Empty(host.Step());
        Assert.Equal(0, seven.BufferedCount);
        Assert.True(seven.TryReceive(PeerA, Cmd(5, SlotA, 0, 1)));
        Assert.Equal(new[] { Cmd(5, SlotA, 0, 1) }, host.Step());
        Assert.Equal(5, host.Confirmed(PigA));
    }

    [Fact]
    public void SameInstanceRegainingThePigOnTheNextTickBeforeItsFirstCollectionStartsEmpty()
    {
        // Tick 0: bind, accept peer 7 input for tick 2. Tick 1: AI only. Tick 2: the same instance, peer 7 again.
        var host = new Host();
        var seven = host.BindRemote(PigA, SlotA);
        Assert.True(host.Assignments.TryScheduleControllerChange(1, PigA, 0, new AiController(SlotA)));
        Assert.True(host.Assignments.TryScheduleControllerChange(2, PigA, PeerA, seven));
        var stale = Cmd(2, SlotA, 0, 9);
        Assert.True(seven.TryReceive(PeerA, stale));

        Assert.Empty(host.Step());
        Assert.Equal(1, seven.BufferedCount);
        Assert.Null(host.Confirmed(PigA));

        Assert.Empty(host.Step());
        Assert.Equal(2, host.World.Tick);
        Assert.Same(seven, host.Assignments.GetController(PigA));
        Assert.Equal(0, seven.BufferedCount);
        Assert.False(seven.TryConfirmApplied(stale));
        Assert.Null(host.Confirmed(PigA));
        Assert.True(host.World.TryGetPig(PigA, out var pig));
        Assert.Equal(Vector3.Zero, pig.Position);

        Assert.True(seven.TryReceive(PeerA, Cmd(3, SlotA, 0, 1)));
        Assert.Equal(new[] { Cmd(3, SlotA, 0, 1) }, host.Step());
        Assert.Equal(3, host.Confirmed(PigA));
    }

    [Fact]
    public void InputBufferedBeforeTheFirstCollectionReachesAnUninterruptedAssignment()
    {
        var host = new Host();
        var seven = host.BindRemote(PigA, SlotA);
        Assert.True(seven.TryReceive(PeerA, Cmd(1, SlotA, 0, 1)));
        Assert.True(seven.TryReceive(PeerA, Cmd(2, SlotA, 0, 2)));
        Assert.True(seven.TryReceive(PeerA, Cmd(3, SlotA, 0, 3)));

        Assert.Equal(new[] { Cmd(1, SlotA, 0, 1) }, host.Step());
        Assert.Equal(1, host.Confirmed(PigA));
        Assert.True(seven.TryReceive(PeerA, Cmd(4, SlotA, 0, 4)));
        Assert.Equal(new[] { Cmd(2, SlotA, 0, 2) }, host.Step());
        Assert.Equal(new[] { Cmd(3, SlotA, 0, 3) }, host.Step());
        Assert.Equal(new[] { Cmd(4, SlotA, 0, 4) }, host.Step());
        Assert.Equal(4, host.Confirmed(PigA));
        Assert.True(host.World.TryGetPig(PigA, out var pig));
        Assert.Equal(new Vector3(10, 0, 0), pig.Position);
    }

    [Fact]
    public void SameInstanceReturningFromASilentPeerDoesNotReplayOldInput()
    {
        var host = new Host();
        var remote = host.BindRemote(PigA, SlotA);
        var stale = Cmd(2, SlotA, 0, 9);
        Assert.True(remote.TryReceive(PeerA, stale));
        Assert.True(host.Assignments.TryScheduleControllerChange(1, PigA, NewPeer, remote));
        Assert.True(host.Assignments.TryScheduleControllerChange(2, PigA, PeerA, remote));

        Assert.Empty(host.Step());
        Assert.True(host.World.TryGetPig(PigA, out var silent));
        Assert.Equal(NewPeer, silent.ControllerPeerId);

        var applied = host.Step();
        Assert.True(host.World.TryGetPig(PigA, out var returned));
        Assert.Equal(PeerA, returned.ControllerPeerId);
        Assert.Null(host.Confirmed(PigA));
        Assert.Empty(applied);
        Assert.False(remote.TryConfirmApplied(stale));
        Assert.Equal(Vector3.Zero, returned.Position);

        var fresh = Cmd(3, SlotA, 0, 1);
        Assert.True(remote.TryReceive(PeerA, fresh));
        Assert.Equal(new[] { fresh }, host.Step());
        Assert.Equal(3, host.Confirmed(PigA));
    }

    [Fact]
    public void DirectRoundTripAfterCollectionInvalidatesConfirmation()
    {
        var host = new Host();
        var remote = host.BindRemote(PigA, SlotA);
        var stale = Cmd(1, SlotA, 0, 9);
        Assert.True(remote.TryReceive(PeerA, stale));
        host.Assignments.BeginTick();
        var queue = new CommandQueue();
        host.Assignments.CollectCommands(queue);
        Assert.Equal(1, queue.Count);

        host.World.ChangeController(PigA, NewPeer);
        host.World.ChangeController(PigA, PeerA);
        Assert.False(remote.TryConfirmApplied(stale));
        Assert.Null(host.Confirmed(PigA));
    }

    [Theory]
    [InlineData(NewPeer)]
    [InlineData(0UL)]
    public void DirectRoundTripBetweenTicksInvalidatesInputEvenWhenThePeerReturns(ulong interimPeer)
    {
        var host = new Host();
        var remote = host.BindRemote(PigA, SlotA);
        Assert.True(remote.TryReceive(PeerA, Cmd(1, SlotA, 0, 9)));
        var hash = host.Hash();
        host.World.ChangeController(PigA, interimPeer);
        host.World.ChangeController(PigA, PeerA);
        Assert.Equal(hash, host.Hash());
        Assert.Empty(host.Step());
        Assert.Null(host.Confirmed(PigA));

        // A smaller stale payload must not win the same tick and sequence in the next assignment.
        Assert.True(remote.TryReceive(PeerA, Cmd(2, SlotA, 0, 1)));
        host.World.ChangeController(PigA, interimPeer);
        host.World.ChangeController(PigA, PeerA);
        var fresh = Cmd(2, SlotA, 0, 2);
        Assert.True(remote.TryReceive(PeerA, fresh));
        Assert.Equal(new[] { fresh }, host.Step());
        Assert.Equal(2, host.Confirmed(PigA));
    }

    [Fact]
    public void CollectionDropsBufferedInputWhenTheWorldChangesPeerDirectly()
    {
        var host = new Host();
        var remote = host.BindRemote(PigA, SlotA);
        Assert.True(remote.TryReceive(PeerA, Cmd(2, SlotA, 0, 9)));

        host.World.ChangeController(PigA, NewPeer);
        Assert.Empty(host.Step());
        host.World.ChangeController(PigA, PeerA);
        Assert.Empty(host.Step());
        Assert.Null(host.Confirmed(PigA));
    }

    [Fact]
    public void HandoverClearsInputBeforeCollectionAndPreservesTheNewOwnersCommands()
    {
        var host = new Host();
        var remote = host.BindRemote(PigA, SlotA);
        Assert.True(remote.TryReceive(PeerA, Cmd(2, SlotA, 0, 1)));
        Assert.True(host.Assignments.TryScheduleControllerChange(1, PigA, NewPeer, remote));
        Assert.Equal(1, host.Assignments.BeginTick());
        Assert.Equal(0, remote.BufferedCount);

        var hash = host.Hash();
        var fresh = Cmd(2, SlotA, 0, 2);
        Assert.False(remote.TryReceive(PeerA, fresh));
        Assert.True(remote.TryReceive(NewPeer, fresh));
        Assert.Equal(hash, host.Hash());

        // Reaffirming the same peer on the same instance does not interrupt ownership.
        Assert.True(host.Assignments.TryScheduleControllerChange(2, PigA, NewPeer, remote));
        Assert.Equal(new[] { fresh }, host.Step());
        Assert.Equal(2, host.Confirmed(PigA));
    }

    [Fact]
    public void SameInstanceHandedToAnotherPeerDropsThePreviousPeersInput()
    {
        var host = new Host();
        var a = host.BindRemote(PigA, SlotA);
        Assert.True(host.Assignments.TryScheduleControllerChange(2, PigA, NewPeer, a));
        Assert.True(a.TryReceive(PeerA, Cmd(2, SlotA, 0, 1)));
        Assert.True(a.TryReceive(PeerA, Cmd(3, SlotA, 0, 1)));

        Assert.Empty(host.Step());
        Assert.Empty(host.Step());
        Assert.False(a.TryReceive(PeerA, Cmd(3, SlotA, 0, 1)));
        Assert.True(a.TryReceive(NewPeer, Cmd(4, SlotA, 1, 2)));
        Assert.Equal(1, a.BufferedCount);
        Assert.Empty(host.Step());
        Assert.Null(host.Confirmed(PigA));
        Assert.Equal(new[] { Cmd(4, SlotA, 1, 2) }, host.Step());
        Assert.Equal(4, host.Confirmed(PigA));
    }

    [Fact]
    public void AppliedSnapshotDropsInputBufferedBeforeIt()
    {
        var host = new Host();
        var a = host.BindRemote(PigA, SlotA);
        Assert.Empty(host.Step());
        var saved = host.World.Capture();
        Assert.True(a.TryReceive(PeerA, Cmd(2, SlotA, 0, 1)));

        host.World.Apply(saved);
        Assert.False(a.TryReceive(PeerA, Cmd(2, SlotA, 0, 1)));
        host.Assignments.Bind(PigA, a);
        host.Assignments.Bind(PigB, new AiController(SlotB));
        Assert.True(a.TryReceive(PeerA, Cmd(3, SlotA, 0, 4)));
        Assert.Equal(1, a.BufferedCount);
        Assert.Empty(host.Step());
        Assert.Equal(new[] { Cmd(3, SlotA, 0, 4) }, host.Step());
    }

    [Fact]
    public void RepeatedAndReorderedDeliveryGivesTheQueueOrderAndTheSameHashes()
    {
        var deliveries = new List<(ulong Peer, int Pig, SimCommand Command)>();
        for (long t = 1; t <= 6; t++)
        {
            for (uint seq = 0; seq < RemoteInputController.MaxCommandsPerTick + 2; seq++)
                deliveries.Add((PeerA, PigA, Cmd(t, SlotA, seq, (int)(seq % 3) - 1, (int)t)));
            deliveries.Add((PeerA, PigA, Cmd(t, SlotA, 1, 4)));
            deliveries.Add((PeerB, PigB, Cmd(t, SlotB, 0, 2)));
            deliveries.Add((PeerB, PigB, Cmd(t, SlotB, 0, -2)));
            deliveries.Add((PeerA, PigB, Cmd(t, SlotB, 0, -9)));
            deliveries.Add((PeerB, PigA, Cmd(t, SlotA, 0, -9)));
        }

        var canonical = Deliver(deliveries);
        var reversed = Deliver(Enumerable.Reverse(deliveries).ToList());
        var random = new Random(1362);
        var shuffled = deliveries.Concat(deliveries).OrderBy(_ => random.Next()).ToList();
        var repeated = Deliver(shuffled);

        Assert.Equal(canonical, reversed);
        Assert.Equal(canonical, repeated);

        // The reference: authorized commands straight into a CommandQueue, in delivery order.
        var queue = new CommandQueue();
        foreach (var d in deliveries)
        {
            bool authorized = (d.Pig == PigA && d.Peer == PeerA) || (d.Pig == PigB && d.Peer == PeerB);
            if (authorized && d.Command.Sequence < RemoteInputController.MaxCommandsPerTick) queue.TryEnqueue(d.Command);
        }
        var expected = new List<SimCommand>();
        queue.DrainThrough(6, expected);
        Assert.Equal(expected, canonical.Applied);
        Assert.Equal(expected.OrderBy(c => c, CommandQueue.Order), canonical.Applied);
        Assert.Equal(6 * (RemoteInputController.MaxCommandsPerTick + 1), canonical.Applied.Count);
    }

    private static DeliveryResult Deliver(IReadOnlyList<(ulong Peer, int Pig, SimCommand Command)> deliveries)
    {
        var host = new Host();
        var controllers = new Dictionary<int, RemoteInputController>
        {
            [PigA] = host.BindRemote(PigA, SlotA),
            [PigB] = host.BindRemote(PigB, SlotB),
        };
        foreach (var d in deliveries) controllers[d.Pig].TryReceive(d.Peer, d.Command);

        var applied = new List<SimCommand>();
        var hashes = new List<ulong>();
        var confirmed = new List<(long?, long?)>();
        for (int t = 1; t <= 6; t++)
        {
            applied.AddRange(host.Step());
            hashes.Add(host.Hash());
            confirmed.Add((host.Confirmed(PigA), host.Confirmed(PigB)));
        }
        return new DeliveryResult(applied, hashes, confirmed);
    }

    private static SimCommand Cmd(long tick, int slot, uint sequence, int arg0, int arg1 = 0) =>
        new SimCommand(tick, slot, sequence, Move, arg0, arg1);

    private sealed record TraceLine(long Tick, ulong PeerA, string Applied, long? ConfirmedA, long? ConfirmedB, ulong Hash)
    {
        public override string ToString() =>
            $"tick {Tick,2} peerA {PeerA} confirmedA {ConfirmedA?.ToString() ?? "-",2} confirmedB {ConfirmedB?.ToString() ?? "-",2} " +
            $"hash {Hash:x16} applied [{Applied}]";
    }

    private sealed class DeliveryResult(List<SimCommand> applied, List<ulong> hashes, List<(long?, long?)> confirmed)
        : IEquatable<DeliveryResult>
    {
        public List<SimCommand> Applied { get; } = applied;

        public List<ulong> Hashes { get; } = hashes;

        public List<(long?, long?)> Confirmed { get; } = confirmed;

        public bool Equals(DeliveryResult? other) =>
            other != null && Applied.SequenceEqual(other.Applied) && Hashes.SequenceEqual(other.Hashes) &&
            Confirmed.SequenceEqual(other.Confirmed);

        public override bool Equals(object? obj) => Equals(obj as DeliveryResult);

        public override int GetHashCode() => Applied.Count;
    }

    /// <summary>Host tick over the real ControllerAssignments, CommandQueue and SimWorldState.</summary>
    private sealed class Host
    {
        private readonly CommandQueue _queue = new();
        private readonly Dictionary<int, int> _pigBySlot = new() { [SlotA] = PigA, [SlotB] = PigB };

        public Host(ulong peerA = PeerA, ulong peerB = PeerB)
        {
            World.AddPig(new PigSnapshot(PigA, Vector3.Zero, Vector3.Zero, peerA));
            World.AddPig(new PigSnapshot(PigB, Vector3.Zero, Vector3.Zero, peerB));
            Assignments = new ControllerAssignments(World);
        }

        public SimWorldState World { get; } = new();

        public ControllerAssignments Assignments { get; }

        public RemoteInputController Remote(int pigId, int slot) => new(World, Assignments, pigId, slot);

        public RemoteInputController BindRemote(int pigId, int slot)
        {
            var controller = Remote(pigId, slot);
            Assignments.Bind(pigId, controller);
            return controller;
        }

        /// <summary>Begin tick, collect, drain, apply each command as movement and confirm it.</summary>
        public List<SimCommand> Step()
        {
            long tick = Assignments.BeginTick();
            Assignments.CollectCommands(_queue);
            var batch = new List<SimCommand>();
            _queue.DrainThrough(tick, batch);
            foreach (var command in batch)
            {
                int pigId = _pigBySlot[command.PlayerSlot];
                World.TryGetPig(pigId, out var pig);
                World.SetKinematics(pigId, pig.Position + new Vector3(command.Arg0, command.Arg1, 0), Vector3.Zero);
                if (Assignments.GetController(pigId) is RemoteInputController remote)
                    Assert.True(remote.TryConfirmApplied(command));
            }
            return batch;
        }

        public ulong Hash() => World.Capture().ComputeWorldHash();

        public long? Confirmed(int pigId) => World.Capture().GetConfirmedInputTick(pigId);
    }

    private sealed class AiController(int slot) : IController
    {
        public ControllerKind Kind => ControllerKind.Ai;

        public int PlayerSlot => slot;

        public void CollectCommands(long tick, CommandQueue queue)
        {
        }
    }
}
