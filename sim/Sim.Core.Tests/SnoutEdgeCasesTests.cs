using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public sealed class SnoutEdgeCasesTests
{
    private const int HoldTicks = 12 * SimTick.Hz;
    private static readonly ResolvedLoadout Neutral = new("large_white", 1, MetaProgressionMode.Full,
        new[] { TraitDefinition.Neutral() }, null, null);

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void OnlyFirstPlayerOpensSharedLatchEvenWhenOthersHoldForFullDuration(int players)
    {
        var latch = new SnoutLatchInteraction();
        var openings = new List<SnoutLatchOpening>();
        for (int slot = 0; slot < players; slot++)
        {
            var pig = new PigResourceState(10f, 80f);
            for (int tick = 1; tick <= HoldTicks; tick++)
            {
                var opening = latch.Tick(true, true, true, Neutral, pig);
                if (opening.HasValue)
                    openings.Add(opening.Value);

                Assert.Equal(slot > 0 || tick == HoldTicks, latch.IsOpen);
                Assert.Equal(latch.IsOpen ? 0 : tick, latch.HeldTicks);
            }
            Assert.Equal(20f, Assert.Single(openings).Noise);
        }
    }

    [Theory]
    [InlineData(2)]
    [InlineData(4)]
    public void MovingBowlInvalidatesOldContactAndExposesStrawToNextPlayer(int players)
    {
        var responses = new Dictionary<string, SnoutProbeResult>
        {
            ["metal"] = new("ring", 1m),
            ["straw"] = new("rustle", 0.1m)
        };
        var floor = new SnoutRootInteraction();
        var bowl = new IntVector3Mm(0, 0, 0);
        var step = new IntVector3Mm(100, 0, 0);

        for (int slot = 0; slot < players; slot++)
        {
            // Все начинают у исходной позиции. После промаха игрок подходит к миске.
            bool atOrigin = bowl.Equals(new IntVector3Mm(0, 0, 0));
            var probe = SnoutProbeInteraction.Evaluate(true, atOrigin ? "metal" : "straw", responses);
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

    // Пропуск интеграции §10: PlayerLifecycle и ControllerAssignments не передают в Tick
    // смерть, смену контроллера или выход гостя. Проверяем контракт с момента потери ввода.
    [Theory]
    [InlineData(true)]  // Гость вернулся к своей свинье.
    [InlineData(false)] // После смерти выбран сиблинг.
    public void LostInputCancelsFinalTickAndRequiresFreshContactAndFullHold(bool samePig)
    {
        var latch = new SnoutLatchInteraction();
        var original = new PigResourceState(10f, 80f);
        var next = samePig ? original : new PigResourceState(10f, 80f);
        var floor = new SnoutRootInteraction();
        var start = new IntVector3Mm(100, 0, 0);

        for (int tick = 1; tick < HoldTicks; tick++)
            Assert.Null(latch.Tick(true, true, true, Neutral, original));
        Assert.Equal(HoldTicks - 1, latch.HeldTicks);

        Assert.Null(latch.Tick(false, true, true, Neutral, original));
        Assert.Equal(0, latch.HeldTicks);
        Assert.False(latch.IsOpen);
        floor.Step(RootSubstrate.Soil, hasContact: true, isHeld: false);
        Assert.False(floor.HasTrace);
        Assert.Equal(start, SnoutNudgeInteraction.ResolvePosition(start, new IntVector3Mm(50, 0, 0),
            true, false, false, isHeld: false, hasConfirmedContact: true, hasForwardStep: true));

        Assert.Null(latch.Tick(true, false, true, Neutral, next));
        Assert.Null(latch.Tick(true, true, false, Neutral, next));
        Assert.Equal(0, latch.HeldTicks);
        for (int tick = 1; tick < HoldTicks; tick++)
            Assert.Null(latch.Tick(true, true, true, Neutral, next));
        Assert.False(latch.IsOpen);
        Assert.Equal(20f, Assert.IsType<SnoutLatchOpening>(latch.Tick(true, true, true, Neutral, next)).Noise);
        Assert.True(latch.IsOpen);
    }
}
