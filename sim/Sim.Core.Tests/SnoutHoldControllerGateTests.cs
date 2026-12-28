using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public sealed class SnoutHoldControllerGateTests
{
    private const int HoldTicks = 12 * SimTick.Hz;
    private static readonly ResolvedLoadout Neutral = new("large_white", 1, MetaProgressionMode.Full,
        new[] { TraitDefinition.Neutral() }, null, null);
    private static readonly IReadOnlyDictionary<int, Vector3> NoPositions = new Dictionary<int, Vector3>();

    [Fact]
    public void ConstructorAndNullControllerChecksThrowArgumentNullException()
    {
        var world = new SimWorldState();
        var assignments = new ControllerAssignments(world);
        var bridge = new SnoutHoldLifecycleBridge(assignments, _ => null);

        Assert.Throws<ArgumentNullException>(() => new SnoutHoldControllerGate(null!));
        Assert.Throws<ArgumentNullException>(() => new SnoutHoldControllerGate(null!, _ => false));

        var gate = new SnoutHoldControllerGate(bridge);
        Assert.Throws<ArgumentNullException>(() => gate.TryScheduleControllerChange(1, 1, 0, null!));
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void ActiveHoldRejectsLeaveReturnAndChoiceAndKeepsPreviousOwner(int players)
    {
        var h = new Harness(players);
        IController initialOwner = h.Assignments.GetController(1);
        int initialCount = h.Spy.ScheduledChanges.Count;

        h.HoldFor(1, HoldTicks / 2);
        Assert.True(h.Gate.IsHoldActive(1));
        Assert.True(h.Gate.IsBlocked(1, h.Tick + 1));

        // 1. Выход владельца отклонён, пока удержание активно; не удерживающая свинья 2 меняется штатно.
        long tick = h.NextTick();
        Assert.False(h.Lifecycle.Disconnect(Harness.Peer(1), tick));
        Assert.Equal(PlayerLifecycleState.Controlling, h.Player(1).State);
        Assert.Equal(1, h.Player(1).PigId);
        Assert.Same(initialOwner, h.Assignments.GetController(1));
        Assert.Equal(Harness.Peer(1), h.ControllerPeer(1));
        Assert.Equal(initialCount, h.Spy.ScheduledChanges.Count);

        Assert.True(h.Lifecycle.Disconnect(Harness.Peer(2), tick));
        h.NextTick();
        Assert.Equal(0UL, h.ControllerPeer(2));
        Assert.Equal(ControllerKind.Ai, h.Assignments.GetController(2).Kind);

        // 2. Возврат гостя в удерживающую NPC-свинью отклонён, владелец остаётся NPC.
        h.HoldFor(2, 5);
        long returnTick = h.NextTick();
        Assert.Null(h.Lifecycle.RequestJoin(Harness.Peer(2), returnTick));
        Assert.Equal(PlayerLifecycleState.AwayFromSession, h.Player(2).State);
        Assert.Equal(0UL, h.ControllerPeer(2));
        Assert.Equal(ControllerKind.Ai, h.Assignments.GetController(2).Kind);

        // 3. Выбор свободного сиблинга отклонён, пока тот удерживает цель.
        h.Gate.ReleaseHold(1);
        h.Latch.Tick(false, false, false, Neutral, h.Resources(1));
        long dieTick = h.NextTick();
        Assert.True(h.Lifecycle.ReportDeath(Harness.Peer(1), DeathCause.Crush, dieTick));
        for (int i = 0; i < 15; i++)
        {
            long clipTick = h.NextTick();
            if (h.Lifecycle.AdvanceDeathClip(Harness.Peer(1), clipTick, skip: true) ==
                PlayerLifecycleEvent.ChoosingSibling)
                break;
        }
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, h.Player(1).State);

        h.HoldFor(h.Spare, 5);
        long chooseTick = h.NextTick();
        h.Lifecycle.QueueChoice(Harness.Peer(1), h.Spare, chooseTick);
        h.Lifecycle.AdvanceChoices(chooseTick, NoPositions);
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, h.Player(1).State);
        Assert.Null(h.Player(1).PigId);
        Assert.Equal(0UL, h.ControllerPeer(h.Spare));
        Assert.Equal(ControllerKind.Ai, h.Assignments.GetController(h.Spare).Kind);
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void ReleaseMarkDoesNotSurviveNewExternalHoldStartedWithoutPolling(int players)
    {
        var h = new Harness(players, useExternalLatchPredicate: true);
        IController owner = h.Assignments.GetController(1);
        int scheduled = h.Spy.ScheduledChanges.Count;

        // Удержание -> отпускание -> новое удержание без промежуточного опроса IsHoldActive.
        h.HoldFor(1, 3);
        h.ReleaseHold(1);
        h.HoldFor(1, 3);

        Assert.True(h.Gate.IsHoldActive(1));
        Assert.True(h.Gate.IsBlocked(1, h.Tick + 1));
        Assert.False(h.Lifecycle.Disconnect(Harness.Peer(1), h.NextTick()));
        Assert.Equal(PlayerLifecycleState.Controlling, h.Player(1).State);
        Assert.Same(owner, h.Assignments.GetController(1));
        Assert.Equal(Harness.Peer(1), h.ControllerPeer(1));
        Assert.Equal(scheduled, h.Spy.ScheduledChanges.Count);

        // То же для прерывания и смерти, и повторно после реального отпускания.
        Assert.True(h.Gate.InterruptHold(1));
        h.Latch.Tick(false, false, false, Neutral, h.Resources(1));
        h.HoldFor(1, 3);
        Assert.False(h.Lifecycle.Disconnect(Harness.Peer(1), h.NextTick()));
        Assert.Equal(scheduled, h.Spy.ScheduledChanges.Count);

        h.ReleaseHold(1);
        Assert.False(h.Gate.IsHoldActive(1));
        Assert.True(h.Lifecycle.Disconnect(Harness.Peer(1), h.NextTick()));
        Assert.Equal(scheduled + 1, h.Spy.ScheduledChanges.Count);
    }

    [Fact]
    public void BridgeHoldBlockRejectsControllerChangeUntilBlockedTickPasses()
    {
        var h = new Harness(2);
        long blockedUntil = h.Tick + 4;
        var futureController = new Controller(0, ControllerKind.Bot);
        Assert.True(h.Bridge.TryScheduleControllerChange(blockedUntil, 1, 777UL, futureController));
        int scheduledBefore = h.Spy.ScheduledChanges.Count;

        // Пока SnoutHoldLifecycleBridge сообщает блокировку, Gate отклоняет смену контроллера.
        long tick = h.NextTick();
        Assert.True(h.Bridge.IsHoldBlocked(1, tick + 1));
        Assert.True(h.Gate.IsBlocked(1, tick + 1));
        Assert.False(h.Gate.TryScheduleControllerChange(tick + 1, 1, 0UL, new Controller(0, ControllerKind.Ai)));
        Assert.False(h.Gate.TryScheduleControllerChange(tick + 2, 1, 0UL, new Controller(0, ControllerKind.Ai)));
        Assert.Equal(scheduledBefore, h.Spy.ScheduledChanges.Count);
        Assert.Equal(Harness.Peer(1), h.ControllerPeer(1));

        while (h.Tick < blockedUntil)
            h.NextTick();

        Assert.Same(futureController, h.Assignments.GetController(1));
        Assert.Equal(777UL, h.ControllerPeer(1));
        Assert.False(h.Bridge.IsHoldBlocked(1, h.Tick + 1));
        Assert.False(h.Gate.IsBlocked(1, h.Tick + 1));

        var postBlockController = new Controller(0, ControllerKind.Remote);
        Assert.True(h.Gate.TryScheduleControllerChange(h.Tick + 1, 1, Harness.Peer(1), postBlockController));
        h.NextTick();
        Assert.Same(postBlockController, h.Assignments.GetController(1));
        Assert.Equal(Harness.Peer(1), h.ControllerPeer(1));
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void NormalReleaseAndInterruptionLiftBlockAndPerformSingleControllerTransition(int players)
    {
        // Штатное отпускание:
        var released = new Harness(players);
        released.HoldFor(1, HoldTicks - 1);
        int beforeRelease = released.Spy.ScheduledChanges.Count;

        long blockedTick = released.NextTick();
        Assert.False(released.Lifecycle.Disconnect(Harness.Peer(1), blockedTick));
        Assert.Equal(beforeRelease, released.Spy.ScheduledChanges.Count);

        released.ReleaseHold(1);
        Assert.False(released.Gate.IsHoldActive(1));
        Assert.False(released.Gate.IsBlocked(1, released.Tick + 1));

        long releaseTick = released.NextTick();
        Assert.True(released.Lifecycle.Disconnect(Harness.Peer(1), releaseTick));
        Assert.Equal(beforeRelease + 1, released.Spy.ScheduledChanges.Count);
        released.NextTick();
        Assert.Equal(0UL, released.ControllerPeer(1));
        Assert.Equal(ControllerKind.Ai, released.Assignments.GetController(1).Kind);

        // Прерывание удержания (даже если внешний индикатор удержания ещё не сброшен до смены):
        var interrupted = new Harness(players, useExternalLatchPredicate: true);
        interrupted.HoldFor(1, HoldTicks - 1);
        int beforeInterrupt = interrupted.Spy.ScheduledChanges.Count;
        Assert.True(interrupted.Gate.IsHoldActive(1));

        Assert.False(interrupted.Lifecycle.Disconnect(Harness.Peer(1), interrupted.NextTick()));
        Assert.True(interrupted.Gate.InterruptHold(1));
        Assert.False(interrupted.Gate.IsHoldActive(1));

        long interruptTick = interrupted.NextTick();
        Assert.True(interrupted.Lifecycle.Disconnect(Harness.Peer(1), interruptTick));
        Assert.Equal(0, interrupted.Latch.HeldTicks);
        Assert.Equal(beforeInterrupt + 1, interrupted.Spy.ScheduledChanges.Count);

        interrupted.NextTick();
        Assert.Equal(0UL, interrupted.ControllerPeer(1));
        Assert.Equal(ControllerKind.Ai, interrupted.Assignments.GetController(1).Kind);

        // Повторное удержание после прерывания снова блокирует смену.
        interrupted.HoldFor(1, 3);
        Assert.True(interrupted.Gate.IsHoldActive(1));
        Assert.Null(interrupted.Lifecycle.RequestJoin(Harness.Peer(1), interrupted.NextTick()));
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void DeathClearsHoldBlockAndTransitionsOnceDeterministically(int players)
    {
        List<string> first = RunDeathScenario(players, out Harness h);
        List<string> second = RunDeathScenario(players, out _);

        Assert.Equal(first, second);
        Assert.Equal(PlayerLifecycleState.DeathClip, h.Player(1).State);
        Assert.Null(h.Player(1).PigId);
        Assert.Equal(0, h.Latch.HeldTicks);
        Assert.False(h.Latch.IsOpen);
        Assert.Equal(0UL, h.ControllerPeer(1));
        Assert.Equal(ControllerKind.Ai, h.Assignments.GetController(1).Kind);
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void RepeatedRequestsDuringBlockCreateNoDeferredDuplicatesAndStayDeterministic(int players)
    {
        List<string> first = RunRepeatedRequestsScenario(players, out Harness h1);
        List<string> second = RunRepeatedRequestsScenario(players, out Harness h2);

        Assert.Equal(first, second);
        Assert.Equal(h1.Spy.ScheduledChanges, h2.Spy.ScheduledChanges);

        var pig1Changes = h1.Spy.ScheduledChanges.Where(c => c.PigId == 1).ToList();
        Assert.Equal(2, pig1Changes.Count); // 1: начальный вход, 2: ровно один переход после отпускания.
        Assert.Equal(Harness.Peer(1), pig1Changes[0].PeerId);
        Assert.Equal(ControllerKind.Remote, pig1Changes[0].Kind);
        Assert.Equal(0UL, pig1Changes[1].PeerId);
        Assert.Equal(ControllerKind.Ai, pig1Changes[1].Kind);
    }

    private static List<string> RunDeathScenario(int players, out Harness h)
    {
        h = new Harness(players, useExternalLatchPredicate: true);
        var trace = new List<string>();
        h.HoldFor(1, HoldTicks - 1);
        trace.Add(SnapshotLine(h, "held"));

        for (int i = 0; i < 3; i++)
        {
            long blockedTick = h.NextTick();
            bool disconnected = h.Lifecycle.Disconnect(Harness.Peer(1), blockedTick);
            trace.Add($"blocked:{blockedTick}:{disconnected}:{h.ControllerPeer(1)}");
        }

        int beforeDeathCount = h.Spy.ScheduledChanges.Count;
        long deathTick = h.NextTick();
        Assert.True(h.Gate.NotifyDeath(1));
        Assert.False(h.Gate.IsHoldActive(1));
        Assert.True(h.Lifecycle.ReportDeath(Harness.Peer(1), DeathCause.Crush, deathTick));
        Assert.Equal(beforeDeathCount + 1, h.Spy.ScheduledChanges.Count);
        trace.Add(SnapshotLine(h, "reported"));

        h.NextTick();
        trace.Add(SnapshotLine(h, "applied"));
        return trace;
    }

    private static List<string> RunRepeatedRequestsScenario(int players, out Harness h)
    {
        h = new Harness(players);
        var trace = new List<string>();
        h.HoldFor(1, 10);
        int scheduledBeforeBlock = h.Spy.ScheduledChanges.Count;

        for (int i = 0; i < 5; i++)
        {
            long t = h.NextTick();
            Assert.False(h.Lifecycle.Disconnect(Harness.Peer(1), t));
            Assert.False(h.Gate.TryScheduleControllerChange(t + 1, 1, 0UL, new Controller(0, ControllerKind.Ai)));
            trace.Add(SnapshotLine(h, $"retry-{i}"));
        }
        Assert.Equal(scheduledBeforeBlock, h.Spy.ScheduledChanges.Count);

        h.ReleaseHold(1);
        long releaseTick = h.NextTick();
        Assert.True(h.Lifecycle.Disconnect(Harness.Peer(1), releaseTick));
        // Повторный запрос на тот же тик после снятия блокировки также не создаёт дубль.
        Assert.False(h.Gate.TryScheduleControllerChange(releaseTick + 1, 1, 0UL, new Controller(0, ControllerKind.Ai)));
        Assert.Equal(scheduledBeforeBlock + 1, h.Spy.ScheduledChanges.Count);
        trace.Add(SnapshotLine(h, "scheduled"));

        h.NextTick();
        trace.Add(SnapshotLine(h, "settled"));
        return trace;
    }

    private static string SnapshotLine(Harness h, string label) =>
        $"{label}|t={h.Tick}|p1_state={h.Player(1).State}|peer={h.ControllerPeer(1)}|" +
        $"kind={h.Assignments.GetController(1).Kind}|held={h.Latch.HeldTicks}|open={h.Latch.IsOpen}|" +
        $"sched={h.Spy.ScheduledChanges.Count}";

    private sealed class Harness
    {
        public readonly SimWorldState World = new();
        public readonly ControllerAssignments Assignments;
        public readonly RecordingAssignmentsSpy Spy;
        public readonly SnoutHoldLifecycleBridge Bridge;
        public readonly SnoutHoldControllerGate Gate;
        public readonly PlayerLifecycle Lifecycle;
        public readonly SnoutLatchInteraction Latch = new();
        public readonly int Spare;
        private readonly Dictionary<int, PigResourceState> _resources = new();
        private readonly Dictionary<int, PlayerLifecycle.Player> _players = new();
        private readonly bool _useExternalLatchPredicate;

        public Harness(int players, bool useExternalLatchPredicate = false)
        {
            _useExternalLatchPredicate = useExternalLatchPredicate;
            Spare = players + 1;
            Assignments = new ControllerAssignments(World);
            Spy = new RecordingAssignmentsSpy(Assignments);
            for (int pig = 1; pig <= Spare; pig++)
            {
                World.AddPig(new PigSnapshot(pig, Vector3.Zero, Vector3.Zero, 0));
                Assignments.Bind(pig, new Controller(pig - 1, ControllerKind.Ai));
                _resources[pig] = new PigResourceState(10f, 80f);
            }

            Bridge = new SnoutHoldLifecycleBridge(Spy,
                pig => _resources.TryGetValue(pig, out var resources) ? resources : null);
            Bridge.Track(Latch);
            Gate = useExternalLatchPredicate
                ? new SnoutHoldControllerGate(Bridge, _ => Latch.HeldTicks > 0)
                : new SnoutHoldControllerGate(Bridge);

            var litter = new LitterRelayState(
                Enumerable.Range(1, Spare).Select(id => new SiblingSeed(id, 12)), 123);
            Lifecycle = new PlayerLifecycle(litter, new SafeJoinGate(), new DeathClipTimeline(), Gate,
                (pig, peer) => new Controller(pig - 1, peer == 0 ? ControllerKind.Ai : ControllerKind.Remote));

            for (int k = 1; k <= players; k++)
            {
                _players[k] = Lifecycle.Register(Peer(k), k - 1);
                Lifecycle.RequestJoin(Peer(k), 0);
            }
            Lifecycle.ResolveJoins(0, JoinUnsafeFlags.None);
            for (int k = 1; k <= players; k++)
                Lifecycle.QueueChoice(Peer(k), k, 0);
            Lifecycle.AdvanceChoices(0, NoPositions);
            NextTick();
        }

        public static ulong Peer(int player) => (ulong)(100 + player);

        public long Tick => World.Tick;

        public PlayerLifecycle.Player Player(int player) => _players[player];

        public PigResourceState Resources(int pigId) => _resources[pigId];

        public long NextTick() => Assignments.BeginTick();

        public ulong ControllerPeer(int pigId) =>
            World.Capture().Pigs.Single(p => p.Id == pigId).ControllerPeerId;

        public void HoldFor(int pigId, int ticks)
        {
            if (!_useExternalLatchPredicate)
                Gate.BeginHold(pigId);

            for (int i = 0; i < ticks; i++)
            {
                NextTick();
                Latch.Tick(Gate.FilterHeld(pigId, Tick, true), true, true, Neutral, _resources[pigId]);
            }
        }

        public void ReleaseHold(int pigId)
        {
            Gate.ReleaseHold(pigId);
            Latch.Tick(false, false, false, Neutral, _resources[pigId]);
        }
    }

    private sealed class RecordingAssignmentsSpy : IControllerAssignments
    {
        private readonly IControllerAssignments _inner;
        public readonly List<(long Tick, int PigId, ulong PeerId, ControllerKind Kind)> ScheduledChanges = new();

        public RecordingAssignmentsSpy(IControllerAssignments inner) => _inner = inner;

        public IController GetController(int pigId) => _inner.GetController(pigId);

        public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
        {
            if (!_inner.TryScheduleControllerChange(tick, pigId, controllerPeerId, controller))
                return false;

            ScheduledChanges.Add((tick, pigId, controllerPeerId, controller.Kind));
            return true;
        }
    }

    private sealed record Controller(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }
}
