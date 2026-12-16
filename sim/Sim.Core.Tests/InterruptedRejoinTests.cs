using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

/// <summary>
/// M3-GUEST-REJOIN-CASES.2 (R20, R22): a registered guest leaves twice, the second time while
/// choosing a sibling. Real <see cref="ControllerAssignments"/> drive every tick through
/// <see cref="ControllerAssignments.BeginTick"/>, so the K-snapshot shows the applied owner and
/// the acknowledgement history of P1.
/// </summary>
public class InterruptedRejoinTests
{
    private const ulong Guest7 = 7;
    private const ulong Guest8 = 8;
    private const int P1 = 1;
    private const int P2 = 2;
    private static readonly IReadOnlyDictionary<int, Vector3> NoPositions = new Dictionary<int, Vector3>();

    private readonly ITestOutputHelper _output;

    public InterruptedRejoinTests(ITestOutputHelper output) => _output = output;

    [Fact]
    public void GuestInterruptedDuringReselectReturnsToFreeLivePigWithoutChoice()
    {
        var b = new Bench();
        b.RunPrefixUntilGuest8Decides();

        // Tick 5: guest 8 leaves, P1 becomes a live free NPC again.
        b.Confirm(P1);
        Assert.True(b.Lifecycle.Disconnect(Guest8, 5));
        b.Next();

        // Tick 6: guest 7 comes back as the same registered peer.
        SafeJoinDecision? decision = b.Lifecycle.RequestJoin(Guest7, 6);
        var resolved = new List<SafeJoinResolution>(b.Resolve());
        resolved.AddRange(b.Resolve());
        b.Next();

        // Tick 7: the change applies, the new owner's first input is acknowledged.
        resolved.AddRange(b.Resolve());
        b.Confirm(P1);
        b.Next();
        b.Next();

        b.Print(_output);
        Assert.Equal(new[]
        {
            new Row(0, 0, null, null, Guest7, PlayerLifecycleState.Controlling, P1, false),
            new Row(1, Guest7, null, 1, 0, PlayerLifecycleState.AwayFromSession, null, false),
            new Row(2, 0, null, null, Guest8, PlayerLifecycleState.AwayFromSession, null, false),
            new Row(3, Guest8, null, 3, Guest8, PlayerLifecycleState.ChoosingSibling, null, true),
            new Row(4, Guest8, 3, 4, Guest8, PlayerLifecycleState.AwayFromSession, null, false),
            new Row(5, Guest8, 4, 5, 0, PlayerLifecycleState.AwayFromSession, null, false),
            new Row(6, 0, null, null, Guest7, PlayerLifecycleState.Controlling, P1, false),
            new Row(7, Guest7, null, 7, Guest7, PlayerLifecycleState.Controlling, P1, false),
            new Row(8, Guest7, 7, 7, Guest7, PlayerLifecycleState.Controlling, P1, false),
        }, b.Rows);
        Assert.Equal(SafeJoinStatus.Admitted, decision!.Value.Status);
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, decision.Value.Reason);
        Assert.False(decision.Value.RequiresSiblingChoice);
        Assert.Empty(resolved);

        Change[] expected =
        {
            new(1, P1, Guest7, true),
            new(2, P1, 0, true),
            new(3, P1, Guest8, true),
            new(6, P1, 0, true),
            new(7, P1, Guest7, true),
        };
        Assert.Equal(expected, b.Changes);

        // Resolving the queue on every later tick, past the old 20 s choice deadline,
        // neither schedules a second change nor restarts the acknowledgement history.
        while (b.Tick < 610)
        {
            Assert.Empty(b.Resolve());
            b.Next();
        }
        Assert.Equal(expected, b.Changes);
        Assert.Equal(new Row(610, Guest7, 7, 7, Guest7, PlayerLifecycleState.Controlling, P1, false), b.Current());
        Assert.Null(b.G8.PigId);
        Assert.Equal(PlayerLifecycleState.AwayFromSession, b.G8.State);
    }

    [Fact]
    public void OccupiedPigOpensRealChoiceTimerAndKeepsTheOtherOwner()
    {
        var b = new Bench();
        b.RunPrefixUntilGuest8Decides();

        // Tick 5: guest 8 stays on P1.
        b.Confirm(P1);
        b.Next();

        // Tick 6: P1 is busy, so guest 7 waits for a safe moment and opens a choice.
        b.Confirm(P1);
        Assert.Equal(SafeJoinStatus.Waiting, b.Lifecycle.RequestJoin(Guest7, 6)!.Value.Status);
        SafeJoinDecision decision = Assert.Single(b.Resolve()).Decision;
        Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
        Assert.True(decision.RequiresSiblingChoice);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, b.G7.State);
        Assert.True(b.Litter.IsAwaitingChoice(Guest7));

        // The choice timer is the litter's real 20 s deadline: 6 + 600.
        while (b.Tick < 606)
        {
            Assert.Equal(PlayerLifecycleState.ChoosingSibling, b.G7.State);
            Assert.True(b.Litter.IsAwaitingChoice(Guest7));
            b.Next();
            b.Confirm(P1);
        }

        b.Next();
        Assert.Equal(PlayerLifecycleState.Controlling, b.G7.State);
        Assert.Equal(P2, b.G7.PigId);
        Assert.Equal(Guest7, b.Peer(P2));
        Assert.Equal(Guest7, b.Litter.GetSibling(P2)!.ControllerPeerId);

        // Guest 8 kept P1 and its acknowledgement history.
        Assert.Equal(PlayerLifecycleState.Controlling, b.G8.State);
        Assert.Equal(P1, b.G8.PigId);
        Assert.Equal(Guest8, b.Peer(P1));
        Assert.Equal(Guest8, b.Litter.GetSibling(P1)!.ControllerPeerId);
        Assert.Equal(606, b.Ack(P1));
        Assert.Equal(new[]
        {
            new Change(1, P1, Guest7, true),
            new Change(2, P1, 0, true),
            new Change(3, P1, Guest8, true),
            new Change(607, P2, Guest7, true),
        }, b.Changes);
    }

    [Fact]
    public void DeadPigIsNotRevivedAndOpensChoice()
    {
        var b = new Bench();
        b.RunPrefixUntilGuest8Decides();

        // Tick 5: P1 dies under guest 8.
        Assert.True(b.Lifecycle.ReportDeath(Guest8, DeathCause.Crush, 5));
        b.Next();

        // Tick 6: guest 7 must choose; P1 stays dead and unowned.
        Assert.Equal(SafeJoinStatus.Waiting, b.Lifecycle.RequestJoin(Guest7, 6)!.Value.Status);
        SafeJoinDecision decision = Assert.Single(b.Resolve()).Decision;
        Assert.True(decision.RequiresSiblingChoice);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, b.G7.State);
        Assert.True(b.Litter.IsAwaitingChoice(Guest7));
        Assert.Null(b.G7.PigId);
        b.Lifecycle.QueueChoice(Guest7, P2, 6);
        b.Next();
        b.Next();

        Assert.Equal(PlayerLifecycleState.Controlling, b.G7.State);
        Assert.Equal(P2, b.G7.PigId);
        Assert.Equal(Guest7, b.Peer(P2));
        Assert.False(b.Litter.GetSibling(P1)!.IsAlive);
        Assert.Equal(0UL, b.Litter.GetSibling(P1)!.ControllerPeerId);
        Assert.Equal(0UL, b.Peer(P1));
        Assert.Equal(new[]
        {
            new Change(1, P1, Guest7, true),
            new Change(2, P1, 0, true),
            new Change(3, P1, Guest8, true),
            new Change(6, P1, 0, true),
            new Change(7, P2, Guest7, true),
        }, b.Changes);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void EmptyPoolRejectsReturnWithoutTouchingTheBusyPig(bool whileWaiting)
    {
        var b = new Bench();
        b.RunPrefixUntilGuest8Decides();

        // Guest 8 keeps P1; P2 is the only reserve and dies as an NPC.
        b.Confirm(P1);
        if (whileWaiting)
        {
            Assert.Equal(SafeJoinStatus.Waiting, b.Lifecycle.RequestJoin(Guest7, 5)!.Value.Status);
            Assert.Empty(b.Resolve(JoinUnsafeFlags.Chase));
        }
        b.Litter.ReportPigDeath(P2, 5);
        b.Next();

        b.Confirm(P1);
        SafeJoinDecision decision = whileWaiting
            ? Assert.Single(b.Resolve()).Decision
            : b.Lifecycle.RequestJoin(Guest7, 6)!.Value;
        b.Next();

        Assert.Equal(SafeJoinStatus.Rejected, decision.Status);
        Assert.Equal(SafeJoinReason.NoFreeSiblings, decision.Reason);
        Assert.Equal(0, decision.FreeSlots);
        Assert.Equal(new Row(6, Guest8, 5, 6, Guest8, PlayerLifecycleState.AwayFromSession, null, false), b.Rows[^1]);
        Assert.Equal(PlayerLifecycleState.Controlling, b.G8.State);
        Assert.Equal(P1, b.G8.PigId);
        Assert.Equal(new[]
        {
            new Change(1, P1, Guest7, true),
            new Change(2, P1, 0, true),
            new Change(3, P1, Guest8, true),
        }, b.Changes);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void RejectedScheduleKeepsGuestAwayUntilRetrySucceeds(bool waitingAtGate)
    {
        var b = new Bench();
        b.RunPrefixUntilGuest8Decides();

        b.Confirm(P1);
        if (waitingAtGate)
        {
            Assert.Equal(SafeJoinStatus.Waiting, b.Lifecycle.RequestJoin(Guest7, 5)!.Value.Status);
            Assert.Empty(b.Resolve(JoinUnsafeFlags.Chase));
        }
        b.Next();

        // Tick 6: guest 8 leaves first, so P1 already has a change scheduled for tick 7.
        Assert.True(b.Lifecycle.Disconnect(Guest8, 6));
        if (waitingAtGate)
        {
            SafeJoinDecision waiting = Assert.Single(b.Resolve()).Decision;
            Assert.Equal(SafeJoinStatus.Waiting, waiting.Status);
        }
        else
        {
            Assert.Null(b.Lifecycle.RequestJoin(Guest7, 6));
        }
        b.Next();
        Assert.Equal(new Row(6, Guest8, 5, 5, 0, PlayerLifecycleState.AwayFromSession, null, false), b.Rows[^1]);

        // Tick 7: the retry binds P1 once.
        SafeJoinDecision decision = waitingAtGate
            ? Assert.Single(b.Resolve()).Decision
            : b.Lifecycle.RequestJoin(Guest7, 7)!.Value;
        Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, decision.Reason);
        Assert.False(decision.RequiresSiblingChoice);
        b.Next();
        Assert.Empty(b.Resolve());
        b.Next();

        Assert.Equal(new Row(8, Guest7, null, null, Guest7, PlayerLifecycleState.Controlling, P1, false), b.Rows[^1]);
        Assert.Equal(new[]
        {
            new Change(1, P1, Guest7, true),
            new Change(2, P1, 0, true),
            new Change(3, P1, Guest8, true),
            new Change(7, P1, 0, true),
            new Change(7, P1, Guest7, false),
            new Change(8, P1, Guest7, true),
        }, b.Changes);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void AdmissionUsesThePigTheLitterRestoresForTheGuest(bool conflictingChange)
    {
        // The litter already remembers P1 for guest 7, the fresh lifecycle does not.
        var b = new Bench();
        b.Litter.JoinPlayer(Guest7, 0);
        Assert.True(b.Litter.TrySelectSibling(Guest7, P1));
        Assert.True(b.Litter.DisconnectPlayer(Guest7));
        if (conflictingChange)
            Assert.True(b.Assignments.TryScheduleControllerChange(1, P1, 0, new Controller(P1, ControllerKind.Ai, 0)));

        Assert.Equal(SafeJoinStatus.Waiting, b.Lifecycle.RequestJoin(Guest7, 0)!.Value.Status);
        SafeJoinDecision decision = Assert.Single(b.Resolve()).Decision;
        if (conflictingChange)
        {
            Assert.Equal(SafeJoinStatus.Waiting, decision.Status);
            Assert.Equal(PlayerLifecycleState.Lobby, b.G7.State);
            Assert.False(b.Litter.IsAwaitingChoice(Guest7));
            Assert.Equal(0UL, b.Litter.GetSibling(P1)!.ControllerPeerId);
            b.Next();
            decision = Assert.Single(b.Resolve()).Decision;
        }

        Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, decision.Reason);
        Assert.False(decision.RequiresSiblingChoice);
        Assert.False(b.Litter.IsAwaitingChoice(Guest7));
        b.Next();
        b.Next();

        long applied = conflictingChange ? 2 : 1;
        Assert.Equal(PlayerLifecycleState.Controlling, b.G7.State);
        Assert.Equal(P1, b.G7.PigId);
        Assert.Equal(Guest7, b.Peer(P1));
        Assert.Equal(Guest7, b.Litter.GetSibling(P1)!.ControllerPeerId);
        Assert.Single(b.Changes, change => change.Peer == Guest7 && change.Accepted);
        Assert.Equal(new Change(applied, P1, Guest7, true), b.Changes.Last());
    }

    private readonly record struct Row(long Tick, ulong SnapshotPeer, long? AckAtStart, long? Ack,
        ulong LitterOwner, PlayerLifecycleState State, int? PigId, bool AwaitingChoice);

    private readonly record struct Change(long Tick, int PigId, ulong Peer, bool Accepted);

    private sealed class Bench
    {
        public readonly SimWorldState World = new();
        public readonly ControllerAssignments Assignments;
        public readonly LitterRelayState Litter;
        public readonly PlayerLifecycle Lifecycle;
        public readonly PlayerLifecycle.Player G7;
        public readonly PlayerLifecycle.Player G8;
        public readonly List<Row> Rows = new();
        public readonly List<Change> Changes = new();
        private long? _ackAtStart;

        public Bench()
        {
            foreach (int pig in new[] { P1, P2 })
                World.AddPig(new PigSnapshot(pig, Vector3.Zero, Vector3.Zero, 0));
            Assignments = new ControllerAssignments(World);
            foreach (int pig in new[] { P1, P2 })
                Assignments.Bind(pig, new Controller(pig, ControllerKind.Ai, 0));
            Litter = new LitterRelayState(new[] { new SiblingSeed(P1, 12), new SiblingSeed(P2, 12) }, 123);
            Lifecycle = new PlayerLifecycle(Litter, new SafeJoinGate(), new DeathClipTimeline(),
                new RecordingAssignments(this),
                (pig, peer) => new Controller(pig, peer == 0 ? ControllerKind.Ai : ControllerKind.Remote, peer));
            G7 = Lifecycle.Register(Guest7, 0);
            G8 = Lifecycle.Register(Guest8, 1);
        }

        public long Tick => World.Tick;

        /// <summary>Ticks 0-4 of the issue: 7 takes P1, leaves, 8 takes P1, 7 returns and drops the choice.</summary>
        public void RunPrefixUntilGuest8Decides()
        {
            // Tick 0: guest 7 chooses P1.
            Join(Guest7);
            Lifecycle.QueueChoice(Guest7, P1, Tick);
            Next();

            // Tick 1: guest 7 leaves while controlling P1.
            Confirm(P1);
            Assert.True(Lifecycle.Disconnect(Guest7, Tick));
            Next();

            // Tick 2: guest 8 takes the free P1.
            Join(Guest8);
            Lifecycle.QueueChoice(Guest8, P1, Tick);
            Next();

            // Tick 3: guest 7 returns, P1 is busy, so the guest has to choose.
            Confirm(P1);
            Assert.Equal(SafeJoinStatus.Waiting, Lifecycle.RequestJoin(Guest7, Tick)!.Value.Status);
            Assert.True(Assert.Single(Resolve()).Decision.RequiresSiblingChoice);
            Next();

            // Tick 4: guest 7 leaves during the choice.
            Confirm(P1);
            Assert.True(Lifecycle.Disconnect(Guest7, Tick));
            Next();
        }

        public void Join(ulong peer)
        {
            Lifecycle.RequestJoin(peer, Tick);
            Resolve();
        }

        public IReadOnlyList<SafeJoinResolution> Resolve(JoinUnsafeFlags flags = JoinUnsafeFlags.None) =>
            Lifecycle.ResolveJoins(Tick, flags);

        /// <summary>The host applied the current player controller's input stamped with this tick.</summary>
        public void Confirm(int pigId)
        {
            if (Peer(pigId) != 0) World.ConfirmInput(pigId, Tick);
        }

        /// <summary>Ends the tick: resolves choices, records the row, starts the next tick through the real assignments.</summary>
        public void Next()
        {
            Lifecycle.AdvanceChoices(Tick, NoPositions);
            Rows.Add(Current());
            Assignments.BeginTick();
            _ackAtStart = Ack(P1);
        }

        public Row Current() => new(Tick, Peer(P1), _ackAtStart, Ack(P1), Litter.GetSibling(P1)!.ControllerPeerId,
            G7.State, G7.PigId, Litter.IsAwaitingChoice(Guest7));

        public ulong Peer(int pigId) => World.Capture().Pigs.Single(pig => pig.Id == pigId).ControllerPeerId;

        public long? Ack(int pigId) => World.Capture().GetConfirmedInputTick(pigId);

        public void Print(ITestOutputHelper output)
        {
            output.WriteLine("| tick | K peer P1 | ack P1 at start | ack P1 | litter P1 | guest 7 State | PigId | IsAwaitingChoice |");
            output.WriteLine("|---|---|---|---|---|---|---|---|");
            foreach (Row row in Rows)
            {
                output.WriteLine($"| {row.Tick} | {row.SnapshotPeer} | {Show(row.AckAtStart)} | {Show(row.Ack)} | " +
                    $"{row.LitterOwner} | {row.State} | {Show(row.PigId)} | {row.AwaitingChoice} |");
            }
        }

        private static string Show<T>(T? value) where T : struct => value.HasValue ? value.Value.ToString()! : "-";

        private sealed class RecordingAssignments : IControllerAssignments
        {
            private readonly Bench _bench;

            public RecordingAssignments(Bench bench) => _bench = bench;

            public IController GetController(int pigId) => _bench.Assignments.GetController(pigId);

            public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
            {
                bool accepted = _bench.Assignments.TryScheduleControllerChange(tick, pigId, controllerPeerId, controller);
                _bench.Changes.Add(new Change(tick, pigId, controllerPeerId, accepted));
                return accepted;
            }
        }
    }

    private sealed record Controller(int PlayerSlot, ControllerKind Kind, ulong Peer) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }
}
