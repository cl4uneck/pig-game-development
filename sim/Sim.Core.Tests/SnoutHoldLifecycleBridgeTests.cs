using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

// Рабочая связь PlayerLifecycle и ControllerAssignments с удержанием щеколды
// (snout.md: «Смерть управляемой свиньи», «Выбор сиблинга», «Возврат гостя»; killtest-spec R18–R22).
public sealed class SnoutHoldLifecycleBridgeTests
{
    private const int HoldTicks = 12 * SimTick.Hz; // action.latch.base_s при нейтральной загрузке.
    private static readonly ResolvedLoadout Neutral = new("large_white", 1, MetaProgressionMode.Full,
        new[] { TraitDefinition.Neutral() }, null, null);
    private static readonly IReadOnlyDictionary<int, Vector3> NoPositions = new Dictionary<int, Vector3>();

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void DeathCancelsHoldImmediatelyAndLeavesTargetInConfirmedState(int players)
    {
        var h = new Harness(players);
        h.HoldFor(1, HoldTicks - 1);
        Assert.Equal(HoldTicks - 1, h.Latch.HeldTicks);

        long tick = h.NextTick();
        Assert.True(h.Lifecycle.ReportDeath(Harness.Peer(1), DeathCause.Crush, tick));
        Assert.Equal(PlayerLifecycleState.DeathClip, h.Players(1).State);
        Assert.Equal(0, h.Latch.HeldTicks);
        Assert.False(h.Latch.IsOpen);

        // Ввод старого контроллера в тот же тик уже не доходит до действий пятака.
        Assert.Null(h.Hold(1));
        Assert.Equal(0, h.Latch.HeldTicks);
        bool held = h.Bridge.FilterHeld(1, tick, true);
        Assert.False(held);
        var floor = new SnoutRootInteraction();
        floor.Step(RootSubstrate.Soil, hasContact: true, isHeld: held);
        Assert.False(floor.HasTrace);
        var bowl = new IntVector3Mm(100, 0, 0);
        Assert.Equal(bowl, SnoutNudgeInteraction.ResolvePosition(bowl, new IntVector3Mm(50, 0, 0),
            isMovable: true, requiresLargeBody: false, hasLargeBody: false, isHeld: held,
            hasConfirmedContact: true, hasForwardStep: true));
        Assert.Empty(h.Openings);

        h.NextTick();
        Assert.Equal(0UL, h.ControllerPeer(1));
        Assert.Equal(ControllerKind.Ai, h.Assignments.GetController(1).Kind);
        h.AssertSingleOpeningByOthers(except: 1);
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void SiblingChoiceGivesPigWithoutHoldAndNeedsFreshFullHold(int players)
    {
        List<(long, int, bool)> first = RunSiblingChoice(players, out Harness h);

        Assert.Equal(h.Spare, h.Players(1).PigId);
        Assert.Equal(Harness.Peer(1), h.ControllerPeer(h.Spare));
        Assert.Equal(20f, Assert.Single(h.Openings).Noise);
        Assert.Equal(h.Spare, h.Openings[0].PigId);
        h.AssertNoReopening();

        // Повтор того же примера даёт ту же последовательность тиков и удержаний.
        Assert.Equal(first, RunSiblingChoice(players, out _));
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void GuestLeaveTurnsPigToNpcAndReturningGuestGetsLivePigWithoutHold(int players)
    {
        var h = new Harness(players);
        h.HoldFor(1, HoldTicks - 1);

        long left = h.NextTick();
        Assert.True(h.Lifecycle.Disconnect(Harness.Peer(1), left));
        Assert.Equal(0, h.Latch.HeldTicks);
        Assert.Null(h.Hold(1));
        Assert.Equal(0, h.Latch.HeldTicks);

        h.NextTick();
        Assert.Equal(0UL, h.ControllerPeer(1));
        Assert.Equal(ControllerKind.Ai, h.Assignments.GetController(1).Kind);
        Assert.Equal(PlayerLifecycleState.AwayFromSession, h.Players(1).State);

        // NPC продолжает давить; возврат гостя отменяет и это удержание.
        h.HoldFor(1, HoldTicks - 1);
        Assert.Equal(HoldTicks - 1, h.Latch.HeldTicks);
        long back = h.NextTick();
        var decision = h.Lifecycle.RequestJoin(Harness.Peer(1), back)!.Value;
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, decision.Reason);
        Assert.False(decision.RequiresSiblingChoice);
        Assert.Equal(0, h.Latch.HeldTicks);
        Assert.Null(h.Hold(1));
        Assert.Equal(0, h.Latch.HeldTicks);

        h.NextTick();
        Assert.Equal(Harness.Peer(1), h.ControllerPeer(1));
        Assert.True(h.Players(1).State == PlayerLifecycleState.Controlling);
        h.HoldFor(1, HoldTicks - 1, alreadyInTick: true);
        Assert.False(h.Latch.IsOpen);
        Assert.Empty(h.Openings);
        h.HoldFor(1, 1);
        Assert.Equal(20f, Assert.Single(h.Openings).Noise);
        h.AssertNoReopening();
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void ChangeOfAnotherPigKeepsHoldAndRejectedChangeCancelsNothing(int players)
    {
        var h = new Harness(players);
        h.HoldFor(1, HoldTicks - 2);

        long tick = h.NextTick();
        Assert.True(h.Lifecycle.ReportDeath(Harness.Peer(2), DeathCause.Crush, tick));
        // Устаревший тик: ControllerAssignments отклоняет смену, смерть не записана.
        Assert.False(h.Lifecycle.ReportDeath(Harness.Peer(1), DeathCause.Crush, tick - 1));
        Assert.Equal(HoldTicks - 2, h.Latch.HeldTicks);

        Assert.Null(h.Hold(1));
        Assert.Equal(HoldTicks - 1, h.Latch.HeldTicks);
        h.HoldFor(1, 1);
        Assert.Equal(20f, Assert.Single(h.Openings).Noise);
        h.AssertNoReopening();
    }

    private static List<(long, int, bool)> RunSiblingChoice(int players, out Harness h)
    {
        h = new Harness(players);
        var trace = new List<(long, int, bool)>();
        ulong peer = Harness.Peer(1);
        h.HoldFor(1, HoldTicks / 2);

        long died = h.NextTick();
        Assert.True(h.Lifecycle.ReportDeath(peer, DeathCause.Crush, died));
        Assert.Equal(0, h.Latch.HeldTicks);

        // Пока идёт ролик смерти, NPC-сиблинг почти открывает ту же щеколду.
        for (int i = 1; i < HoldTicks; i++)
        {
            long tick = h.NextTick();
            Assert.Null(h.Hold(h.Spare));
            h.Lifecycle.AdvanceDeathClip(peer, tick, skip: true);
            trace.Add((tick, h.Latch.HeldTicks, h.Latch.IsOpen));
        }
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, h.Players(1).State);
        Assert.Equal(HoldTicks - 1, h.Latch.HeldTicks);

        long chose = h.NextTick();
        h.Lifecycle.QueueChoice(peer, h.Spare, chose);
        h.Lifecycle.AdvanceChoices(chose, NoPositions);
        Assert.Equal(PlayerLifecycleState.Controlling, h.Players(1).State);
        Assert.Equal(0, h.Latch.HeldTicks);
        Assert.Null(h.Hold(h.Spare));
        Assert.Equal(0, h.Latch.HeldTicks);
        trace.Add((chose, h.Latch.HeldTicks, h.Latch.IsOpen));

        for (int i = 1; i < HoldTicks; i++)
        {
            h.HoldFor(h.Spare, 1);
            trace.Add((h.Tick, h.Latch.HeldTicks, h.Latch.IsOpen));
        }
        Assert.False(h.Latch.IsOpen);
        Assert.Empty(h.Openings);
        h.HoldFor(h.Spare, 1);
        trace.Add((h.Tick, h.Latch.HeldTicks, h.Latch.IsOpen));
        Assert.True(h.Latch.IsOpen);
        return trace;
    }

    private sealed class Harness
    {
        public readonly SimWorldState World = new();
        public readonly ControllerAssignments Assignments;
        public readonly SnoutHoldLifecycleBridge Bridge;
        public readonly PlayerLifecycle Lifecycle;
        public readonly SnoutLatchInteraction Latch = new();
        public readonly List<(long Tick, int PigId, float Noise)> Openings = new();
        public readonly int PlayerCount;
        public readonly int Spare;
        private readonly Dictionary<int, PigResourceState> _resources = new();
        private readonly Dictionary<int, PlayerLifecycle.Player> _players = new();

        public Harness(int players)
        {
            PlayerCount = players;
            Spare = players + 1;
            Assignments = new ControllerAssignments(World);
            for (int pig = 1; pig <= Spare; pig++)
            {
                World.AddPig(new PigSnapshot(pig, Vector3.Zero, Vector3.Zero, 0));
                Assignments.Bind(pig, new Controller(pig, ControllerKind.Ai));
                _resources[pig] = new PigResourceState(10f, 80f);
            }

            Bridge = new SnoutHoldLifecycleBridge(Assignments,
                pig => _resources.TryGetValue(pig, out var resources) ? resources : null);
            Bridge.Track(Latch);
            var litter = new LitterRelayState(Enumerable.Range(1, Spare).Select(id => new SiblingSeed(id, 12)), 123);
            Lifecycle = new PlayerLifecycle(litter, new SafeJoinGate(), new DeathClipTimeline(), Bridge,
                (pig, peer) => new Controller(pig, peer == 0 ? ControllerKind.Ai : ControllerKind.Remote));

            for (int k = 1; k <= players; k++)
            {
                _players[k] = Lifecycle.Register(Peer(k), k - 1);
                Lifecycle.RequestJoin(Peer(k), 0);
            }
            Lifecycle.ResolveJoins(0, JoinUnsafeFlags.None);
            for (int k = 1; k <= players; k++) Lifecycle.QueueChoice(Peer(k), k, 0);
            Lifecycle.AdvanceChoices(0, NoPositions);
            NextTick();
            for (int k = 1; k <= players; k++)
            {
                Assert.Equal(PlayerLifecycleState.Controlling, _players[k].State);
                Assert.Equal(Peer(k), ControllerPeer(k));
            }
        }

        public static ulong Peer(int player) => (ulong)(100 + player);

        public long Tick => World.Tick;

        public PlayerLifecycle.Player Players(int player) => _players[player];

        public long NextTick() => Assignments.BeginTick();

        public ulong ControllerPeer(int pigId) => World.Capture().Pigs.Single(p => p.Id == pigId).ControllerPeerId;

        /// <summary>One host tick of held latch input for the pig, filtered through the bridge.</summary>
        public SnoutLatchOpening? Hold(int pigId)
        {
            var opening = Latch.Tick(Bridge.FilterHeld(pigId, Tick, true), true, true, Neutral, _resources[pigId]);
            if (opening.HasValue) Openings.Add((Tick, pigId, opening.Value.Noise));
            return opening;
        }

        public void HoldFor(int pigId, int ticks, bool alreadyInTick = false)
        {
            for (int i = 0; i < ticks; i++)
            {
                if (!alreadyInTick || i > 0) NextTick();
                Hold(pigId);
            }
        }

        public void AssertSingleOpeningByOthers(int except)
        {
            for (int k = 1; k <= PlayerCount; k++)
            {
                if (k == except) continue;
                HoldFor(k, HoldTicks);
            }
            var opening = Assert.Single(Openings);
            Assert.Equal(20f, opening.Noise);
            Assert.NotEqual(except, opening.PigId);
        }

        public void AssertNoReopening()
        {
            for (int k = 1; k <= PlayerCount; k++) HoldFor(k, HoldTicks);
            Assert.Single(Openings);
            Assert.True(Latch.IsOpen);
        }
    }

    private sealed record Controller(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }
}
