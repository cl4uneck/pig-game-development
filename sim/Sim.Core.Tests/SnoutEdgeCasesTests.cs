using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public sealed class SnoutEdgeCasesTests
{
    private const int HoldTicks = 12 * SimTick.Hz;
    private static readonly ResolvedLoadout Neutral = new("large_white", 1, MetaProgressionMode.Full,
        new[] { TraitDefinition.Neutral() }, null, null);
    private static readonly IReadOnlyDictionary<int, Vector3> NoPositions = new Dictionary<int, Vector3>();
    private static readonly IReadOnlyDictionary<string, SnoutProbeResult> ProbeResponses =
        new Dictionary<string, SnoutProbeResult>
        {
            ["metal"] = new("ring", 1m),
            ["straw"] = new("rustle", 0.1m)
        };

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void OnlyFirstPlayerOpensSharedLatchEvenWhenOthersHoldForFullDuration(int players)
    {
        var latch = new SnoutLatchInteraction();
        var stageNoise = new StageNoiseCounter();
        var openings = new List<SnoutLatchOpening>();
        for (int slot = 0; slot < players; slot++)
        {
            var pig = new PigResourceState(10f, 80f);
            for (int tick = 1; tick <= HoldTicks; tick++)
            {
                var opening = latch.Tick(true, true, true, Neutral, pig);
                if (opening.HasValue)
                {
                    openings.Add(opening.Value);
                    stageNoise.AddNoise((decimal)opening.Value.Noise);
                }

                Assert.Equal(slot > 0 || tick == HoldTicks, latch.IsOpen);
                Assert.Equal(latch.IsOpen ? 0 : tick, latch.HeldTicks);
            }
            Assert.Equal(20f, Assert.Single(openings).Noise);
            Assert.Equal(20m, stageNoise.Noise);
        }
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void MovingBowlInvalidatesOldContactAndExposesStrawToNextPlayer(int players)
    {
        var floor = new SnoutRootInteraction();
        var bowl = new IntVector3Mm(0, 0, 0);
        var step = new IntVector3Mm(100, 0, 0);

        for (int slot = 0; slot < players; slot++)
        {
            // Все начинают у исходной позиции. После промаха игрок подходит к миске.
            bool atOrigin = bowl.Equals(new IntVector3Mm(0, 0, 0));
            var probe = SnoutProbeInteraction.Evaluate(true, atOrigin ? "metal" : "straw", ProbeResponses);
            Assert.Equal(slot == 0 ? "ring" : "rustle", probe.ResponseId);
            Assert.Equal(slot == 0 ? 1m : 0.1m, probe.NoiseContribution);
            floor.Step(RootSubstrate.Straw, hasContact: !atOrigin, isHeld: true);
            Assert.Equal(slot != 0, floor.HasTrace);

            bowl = Push(bowl, atOrigin);
            if (slot > 0)
            {
                Assert.Equal(new IntVector3Mm(slot * 100, 0, 0), bowl);
                bowl = Push(bowl, true);
            }
            Assert.Equal(new IntVector3Mm((slot + 1) * 100, 0, 0), bowl);
        }

        IntVector3Mm Push(IntVector3Mm position, bool contact) =>
            SnoutNudgeInteraction.ResolvePosition(position, step, isMovable: true, requiresLargeBody: false,
                hasLargeBody: false, isHeld: true, hasConfirmedContact: contact, hasForwardStep: true);
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void DeathAndSiblingChoiceCancelUnfinishedHoldAndRequireFreshHoldOverSharedTargets(int players)
    {
        var h = new CoopHarness(players);
        h.HoldLatchFor(1, HoldTicks - 1);
        Assert.Equal(HoldTicks - 1, h.Latch.HeldTicks);

        long diedTick = h.NextTick();
        Assert.True(h.Lifecycle.ReportDeath(CoopHarness.Peer(1), DeathCause.Crush, diedTick));
        Assert.Equal(PlayerLifecycleState.DeathClip, h.Player(1).State);
        Assert.Null(h.Player(1).PigId);
        Assert.Equal(0, h.Latch.HeldTicks);
        Assert.False(h.Latch.IsOpen);

        // В ролик смерти старый контроллер заблокирован: все 4 действия не дают побочного эффекта на общие цели.
        h.AssertActionsBlockedOnTick(1, diedTick);
        Assert.Equal(0m, h.StageNoise.Noise);

        long clipTick = h.NextTick();
        Assert.Equal(0UL, h.ControllerPeer(1));
        Assert.Equal(ControllerKind.Ai, h.Assignments.GetController(1).Kind);
        // До истечения skip_after_s ролик смерти не пропускается и игрок не получает выбора.
        Assert.Equal(PlayerLifecycleEvent.None,
            h.Lifecycle.AdvanceDeathClip(CoopHarness.Peer(1), clipTick, skip: true));
        Assert.Equal(PlayerLifecycleState.DeathClip, h.Player(1).State);

        for (int i = 1; i < 15; i++)
            clipTick = h.NextTick();
        Assert.Equal(PlayerLifecycleEvent.ChoosingSibling,
            h.Lifecycle.AdvanceDeathClip(CoopHarness.Peer(1), clipTick, skip: true));
        Assert.Equal(PlayerLifecycleState.ChoosingSibling, h.Player(1).State);
        Assert.Null(h.Player(1).PigId);
        Assert.Equal(0, h.World.Capture().Pigs.Count(p => p.ControllerPeerId == CoopHarness.Peer(1)));

        // Пока игрок выбирает сиблинга, свободный сиблинг (NPC) почти завершает удержание той же щеколды.
        h.HoldLatchFor(h.Spare, HoldTicks - 1);
        Assert.Equal(HoldTicks - 1, h.Latch.HeldTicks);

        long chooseTick = h.NextTick();
        h.Lifecycle.QueueChoice(CoopHarness.Peer(1), h.Spare, chooseTick);
        h.Lifecycle.AdvanceChoices(chooseTick, NoPositions);
        Assert.Equal(PlayerLifecycleState.Controlling, h.Player(1).State);
        Assert.Equal(h.Spare, h.Player(1).PigId);
        Assert.Equal(0, h.Latch.HeldTicks);
        Assert.False(h.Latch.IsOpen);
        h.AssertActionsBlockedOnTick(h.Spare, chooseTick);

        h.NextTick();
        Assert.Equal(CoopHarness.Peer(1), h.ControllerPeer(h.Spare));
        Assert.Equal(ControllerKind.Remote, h.Assignments.GetController(h.Spare).Kind);

        // Новый контроллер сиблинга начинает в состоянии «Готов» и обязан выдержать полный цикл заново.
        h.HoldLatchFor(h.Spare, HoldTicks - 1, alreadyInTick: true);
        Assert.False(h.Latch.IsOpen);
        Assert.Equal(0m, h.StageNoise.Noise);

        h.HoldLatchFor(h.Spare, 1);
        Assert.True(h.Latch.IsOpen);
        Assert.Equal(20m, h.StageNoise.Noise);

        // Повторное удержание вторым игроком по уже открытой щеколде не даёт второго вклада шума.
        h.HoldLatchFor(2, HoldTicks);
        Assert.Equal(20f, Assert.Single(h.Openings).Noise);
        Assert.Equal(20m, h.StageNoise.Noise);
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void ControllerChangeCancelsTargetPigHoldWithoutSideEffectsAndRejectsInvalidSchedule(int players)
    {
        var h = new CoopHarness(players);
        var otherLatch = new SnoutLatchInteraction();
        h.Bridge.Track(otherLatch);
        var pig2Resources = h.Resources(2);

        h.HoldLatchFor(1, HoldTicks - 1);
        for (int i = 0; i < HoldTicks / 2; i++)
            Assert.Null(otherLatch.Tick(true, true, true, Neutral, pig2Resources));

        // Отклонённая смена (устаревший тик или неверный слот) ничего не отменяет.
        var replacement = new Controller(0, ControllerKind.Remote);
        Assert.False(h.Bridge.TryScheduleControllerChange(h.Tick, 1, 901UL, replacement));
        Assert.False(h.Bridge.TryScheduleControllerChange(h.Tick + 1, 1, 901UL, new Controller(99, ControllerKind.Remote)));
        Assert.Equal(HoldTicks - 1, h.Latch.HeldTicks);
        Assert.Equal(HoldTicks / 2, otherLatch.HeldTicks);

        // Принятая смена контроллера на следующем тике немедленно сбрасывает только удержание свиньи 1.
        long swapTick = h.Tick + 1;
        Assert.True(h.Bridge.TryScheduleControllerChange(swapTick, 1, 901UL, replacement));
        Assert.Equal(0, h.Latch.HeldTicks);
        Assert.False(h.Latch.IsOpen);
        Assert.Equal(HoldTicks / 2, otherLatch.HeldTicks);
        h.AssertActionsBlockedOnTick(1, h.Tick);

        Assert.Equal(swapTick, h.NextTick());
        Assert.Same(replacement, h.Assignments.GetController(1));
        Assert.Equal(901UL, h.ControllerPeer(1));
        Assert.True(h.Bridge.FilterHeld(1, swapTick, true));

        h.HoldLatchFor(1, HoldTicks - 1, alreadyInTick: true);
        Assert.False(h.Latch.IsOpen);
        h.HoldLatchFor(1, 1);
        Assert.True(h.Latch.IsOpen);
        Assert.Equal(20m, h.StageNoise.Noise);
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void GuestLeaveAndReturnCancelHoldAndExposeSharedTargetState(int players)
    {
        var h = new CoopHarness(players);
        ulong guestPeer = CoopHarness.Peer(2);

        h.HoldLatchFor(2, HoldTicks - 1);
        long leaveTick = h.NextTick();
        Assert.True(h.Lifecycle.Disconnect(guestPeer, leaveTick));
        Assert.Equal(0, h.Latch.HeldTicks);
        Assert.False(h.Latch.IsOpen);
        h.AssertActionsBlockedOnTick(2, leaveTick);

        h.NextTick();
        Assert.Equal(0UL, h.ControllerPeer(2));
        Assert.Equal(ControllerKind.Ai, h.Assignments.GetController(2).Kind);
        Assert.Equal(PlayerLifecycleState.AwayFromSession, h.Player(2).State);

        // Пока гостя нет, NPC почти дожимает щеколду; возврат гостя сбрасывает незавершённое удержание NPC.
        h.HoldLatchFor(2, HoldTicks - 1);
        Assert.Equal(HoldTicks - 1, h.Latch.HeldTicks);

        long returnTick = h.NextTick();
        SafeJoinDecision decision = h.Lifecycle.RequestJoin(guestPeer, returnTick)!.Value;
        Assert.Equal(SafeJoinStatus.Admitted, decision.Status);
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, decision.Reason);
        Assert.False(decision.RequiresSiblingChoice);
        Assert.Equal(0, h.Latch.HeldTicks);
        h.AssertActionsBlockedOnTick(2, returnTick);

        h.NextTick();
        Assert.Equal(guestPeer, h.ControllerPeer(2));
        Assert.Equal(PlayerLifecycleState.Controlling, h.Player(2).State);
        h.HoldLatchFor(2, HoldTicks - 1, alreadyInTick: true);
        Assert.False(h.Latch.IsOpen);

        // Гость выходит повторно; первый игрок завершает действия над общими целями.
        long secondLeaveTick = h.NextTick();
        Assert.True(h.Lifecycle.Disconnect(guestPeer, secondLeaveTick));
        Assert.Equal(0, h.Latch.HeldTicks);

        h.NextTick();
        h.HoldLatchFor(1, HoldTicks);
        Assert.True(h.Latch.IsOpen);
        h.Bowl = SnoutNudgeInteraction.ResolvePosition(h.Bowl, new IntVector3Mm(100, 0, 0),
            isMovable: true, requiresLargeBody: false, hasLargeBody: false,
            isHeld: h.Bridge.FilterHeld(1, h.Tick, true), hasConfirmedContact: true, hasForwardStep: true);
        h.Floor.Step(RootSubstrate.Soil, hasContact: true, isHeld: h.Bridge.FilterHeld(1, h.Tick, true));

        // Вернувшийся гость видит подтверждённое состояние общих целей и не открывает запор повторно.
        long secondReturnTick = h.NextTick();
        SafeJoinDecision secondDecision = h.Lifecycle.RequestJoin(guestPeer, secondReturnTick)!.Value;
        Assert.Equal(SafeJoinReason.ReturningToOwnPig, secondDecision.Reason);
        h.NextTick();
        Assert.Equal(guestPeer, h.ControllerPeer(2));
        Assert.True(h.Latch.IsOpen);
        Assert.Equal(new IntVector3Mm(200, 0, 0), h.Bowl);
        Assert.True(h.Floor.HasTrace);
        h.HoldLatchFor(2, HoldTicks, alreadyInTick: true);
        Assert.Equal(20f, Assert.Single(h.Openings).Noise);
        Assert.Equal(20m, h.StageNoise.Noise);

        // Закрытие сессии хостом блокирует повторный вход гостя.
        long endTick = h.NextTick();
        Assert.True(h.Lifecycle.Disconnect(guestPeer, endTick));
        h.Lifecycle.EndRun();
        Assert.Null(h.Lifecycle.RequestJoin(guestPeer, endTick + 1));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void ToleranceBoundariesSeparateValidAndInvalidFixturesAcrossAllSnoutActions(bool validFixture)
    {
        var latch = new SnoutLatchInteraction();
        var floor = new SnoutRootInteraction();
        var stageNoise = new StageNoiseCounter();
        var pig = new PigResourceState(10f, 80f);
        var startBowl = new IntVector3Mm(0, 0, 0);

        SnoutProbeResult probe = SnoutProbeInteraction.Evaluate(
            contactConfirmed: validFixture, materialId: "metal", ProbeResponses);
        stageNoise.AddNoise(probe.NoiseContribution);
        Assert.Equal(validFixture, probe.Accepted);
        Assert.Equal(validFixture ? "ring" : null, probe.ResponseId);

        IntVector3Mm movedBowl = SnoutNudgeInteraction.ResolvePosition(
            startBowl, new IntVector3Mm(100, 0, 0),
            isMovable: true, requiresLargeBody: true, hasLargeBody: validFixture,
            isHeld: true, hasConfirmedContact: validFixture, hasForwardStep: true);
        Assert.Equal(validFixture ? new IntVector3Mm(100, 0, 0) : startBowl, movedBowl);

        for (int tick = 1; tick <= HoldTicks; tick++)
        {
            var opening = latch.Tick(
                held: true, hasValidContact: validFixture, hasFreeTravel: validFixture, Neutral, pig);
            if (opening.HasValue)
                stageNoise.AddNoise((decimal)opening.Value.Noise);
        }
        Assert.Equal(validFixture, latch.IsOpen);
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(10f, pig.WeightKg);

        floor.Step(validFixture ? RootSubstrate.Soil : RootSubstrate.Concrete,
            hasContact: validFixture, isHeld: true);
        Assert.Equal(validFixture, floor.HasTrace);
        Assert.Equal(validFixture ? 21m : 0m, stageNoise.Noise);
    }

    private sealed class CoopHarness
    {
        public readonly SimWorldState World = new();
        public readonly ControllerAssignments Assignments;
        public readonly SnoutHoldLifecycleBridge Bridge;
        public readonly PlayerLifecycle Lifecycle;
        public readonly SnoutLatchInteraction Latch = new();
        public readonly SnoutRootInteraction Floor = new();
        public readonly StageNoiseCounter StageNoise = new();
        public readonly List<(long Tick, int PigId, float Noise)> Openings = new();
        public readonly int Spare;
        public IntVector3Mm Bowl = new(100, 0, 0);
        private readonly Dictionary<int, PigResourceState> _resources = new();
        private readonly Dictionary<int, PlayerLifecycle.Player> _players = new();

        public CoopHarness(int players)
        {
            Spare = players + 1;
            Assignments = new ControllerAssignments(World);
            for (int pig = 1; pig <= Spare; pig++)
            {
                World.AddPig(new PigSnapshot(pig, Vector3.Zero, Vector3.Zero, 0));
                Assignments.Bind(pig, new Controller(pig - 1, ControllerKind.Ai));
                _resources[pig] = new PigResourceState(10f, 80f);
            }

            Bridge = new SnoutHoldLifecycleBridge(Assignments,
                pig => _resources.TryGetValue(pig, out var resources) ? resources : null);
            Bridge.Track(Latch);
            var litter = new LitterRelayState(
                Enumerable.Range(1, Spare).Select(id => new SiblingSeed(id, 12)), 123);
            Lifecycle = new PlayerLifecycle(litter, new SafeJoinGate(), new DeathClipTimeline(), Bridge,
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

        public SnoutLatchOpening? HoldLatch(int pigId)
        {
            var opening = Latch.Tick(Bridge.FilterHeld(pigId, Tick, true), true, true, Neutral, _resources[pigId]);
            if (opening.HasValue)
            {
                Openings.Add((Tick, pigId, opening.Value.Noise));
                StageNoise.AddNoise((decimal)opening.Value.Noise);
            }
            return opening;
        }

        public void HoldLatchFor(int pigId, int ticks, bool alreadyInTick = false)
        {
            for (int i = 0; i < ticks; i++)
            {
                if (!alreadyInTick || i > 0) NextTick();
                HoldLatch(pigId);
            }
        }

        public void AssertActionsBlockedOnTick(int pigId, long tick)
        {
            bool held = Bridge.FilterHeld(pigId, tick, true);
            Assert.False(held);
            Assert.Null(HoldLatch(pigId));
            Assert.Equal(0, Latch.HeldTicks);
            Assert.False(Latch.IsOpen);

            var probe = SnoutProbeInteraction.Evaluate(held, "metal", ProbeResponses);
            Assert.False(probe.Accepted);
            Assert.Equal(0m, probe.NoiseContribution);

            IntVector3Mm beforeBowl = Bowl;
            Bowl = SnoutNudgeInteraction.ResolvePosition(Bowl, new IntVector3Mm(50, 0, 0),
                isMovable: true, requiresLargeBody: false, hasLargeBody: false,
                isHeld: held, hasConfirmedContact: true, hasForwardStep: true);
            Assert.Equal(beforeBowl, Bowl);

            bool hadTrace = Floor.HasTrace;
            Floor.Step(RootSubstrate.Soil, hasContact: true, isHeld: held);
            Assert.Equal(hadTrace, Floor.HasTrace);
        }
    }

    private sealed record Controller(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }
}
