using System.Collections.Generic;
using System.Linq;
using Sim.Core.Bots;
using Sim.Core.LevelGen;
using Xunit;

namespace Sim.Core.Tests;

public class BotsTests
{
    [Fact]
    public void MapPlacesRotatedModulesAndConnectsEveryKeyPoint()
    {
        T0Map map = T0Content.Session(1).Load(T0Content.StageId).Map;
        Assert.Equal("start.spawn", map.Spawn.Id);
        Assert.Equal(new[] { "yard.ditch", "yard.ramp" }, map.Exits.Select(e => e.Id));
        Assert.Equal(new[] { "feeder.feeder" }, map.Feeders.Select(f => f.Id));

        // guard (rotation 1, origin z -4000) lies north of the junction, feeder (rotation 1) south of it.
        T0KeyPoint junction = map.FindKeyPoint("junction.center")!;
        Assert.True(map.FindKeyPoint("guard.post")!.Z < junction.Z);
        Assert.True(map.FindKeyPoint("feeder.feeder")!.Z > junction.Z);

        var path = new List<(int X, int Z)>();
        foreach (T0KeyPoint from in map.KeyPoints)
            foreach (T0KeyPoint to in map.KeyPoints)
                Assert.True(map.TryFindPath(from.X, from.Z, to.X, to.Z, 0, path), $"{from.Id} -> {to.Id}");
    }

    [Fact]
    public void RouteBotEscapesThroughTheFeeder()
    {
        T0Session session = T0Content.Session(5);
        T0World world = session.Load(T0Content.StageId);
        session.Bot(1, T0Bot.Route, new Dictionary<string, string> { ["dwell_ticks"] = "15" });
        Assert.Equal(ControllerKind.Bot, world.GetController(1)!.Kind);
        session.Step(5 * 60 * SimTick.Hz);
        Assert.True(world.Escaped);
        Assert.Equal(new[] { "start.spawn", "feeder.feeder", "yard.ditch" }, world.Route);
        Assert.Equal(1, world.Pigs[0].Meals);
        Assert.Equal(0, world.UnreachableGoals);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void RouteReplaysEveryArrivalWithOrWithoutStop(bool stop)
    {
        (ulong AfterInput, ulong AfterResume, ulong Final) Run()
        {
            T0Session session = T0Content.Session(1, new T0Config(players: 1));
            T0World world = session.Load(T0Content.StageId);
            session.Bot(1, T0Bot.Route, new Dictionary<string, string> { ["dwell_ticks"] = "0" });
            session.Step(3);
            Assert.True(world.Pigs[0].IsMoving);
            if (stop) Assert.True(session.Input(1, 4, [(T0CommandKind.Stop, 0, 0)]));
            session.Step(1);
            Assert.Equal(!stop, world.Pigs[0].IsMoving);
            ulong afterInput = world.StateHash();
            session.Step(1);
            Assert.True(world.Pigs[0].IsMoving);
            ulong afterResume = world.StateHash();
            session.Step(8998);
            Assert.Equal(new[] { "start.spawn", "feeder.feeder", "yard.ditch" }, world.Route);
            Assert.Equal(1, world.Pigs[0].Meals);
            Assert.True(world.Escaped);
            Assert.Equal(0, world.RejectedCommands);
            Assert.Equal(0, world.UnreachableGoals);
            return (afterInput, afterResume, world.StateHash());
        }

        Assert.Equal(Run(), Run());
    }

    [Theory]
    [InlineData("feeder.feeder")]
    [InlineData("yard.ditch")]
    public void RouteFinishesTheLastSegmentAfterStopInsideTargetCell(string target)
    {
        T0Session session = T0Content.Session(1);
        T0World world = session.Load(T0Content.StageId);
        session.Bot(1, T0Bot.Route);
        T0Pig pig = world.Pigs[0];
        while (world.Tick < 9000 && world.Map.KeyPointAt(pig.X, pig.Z)?.Id != target) session.Step(1);
        Assert.True(pig.IsMoving);
        Assert.True(session.Input(1, world.Tick + 1, [(T0CommandKind.Stop, 0, 0)]));
        session.Step(9000);
        Assert.Equal(new[] { "start.spawn", "feeder.feeder", "yard.ditch" }, world.Route);
        Assert.Equal(1, pig.Meals);
        Assert.True(world.Escaped);
    }

    [Fact]
    public void RouteDoesNotSkipAnIsolatedFeederEvenWhenTheExitIsReachable()
    {
        var layout = LayoutDescriptor.FromPlacements(1, "stage.test", new string('a', 64), new string('b', 64),
            [new SlotPlacement("pen", "module.pen", "main", 0)], null);
        var graph = new ModuleGraph("module.pen", "main", 0, 0, 5000, 1000,
            [new("a", 500, 500), new("b", 1500, 500), new("c", 4500, 500)],
            [new("a", "b", 1000)],
            [new("spawn", "a", "spawn"), new("exit", "b", "exit"), new("food", "c", "objective")]);
        T0Map map = T0Map.Build(layout, new Dictionary<string, (int, int)> { ["pen"] = (0, 0) },
            new Dictionary<(string, string), ModuleGraph> { [("module.pen", "main")] = graph }, "pen", "pen");
        var world = new T0World(map, 1, new T0Config(siblings: 0));
        world.SetController(1, new T0Bot(world, 1, T0Bot.Route, null));
        world.Step(10 * SimTick.Hz);
        Assert.InRange(world.UnreachableGoals, 1, 11);
        Assert.Equal(new[] { "pen.spawn" }, world.Route);
        Assert.Equal(0, world.Pigs[0].Meals);
        Assert.False(world.Escaped);
    }

    [Theory]
    [InlineData(T0Bot.Idle, false, false)]
    [InlineData(T0Bot.Wander, true, false)]
    [InlineData(T0Bot.Forage, true, true)]
    public void OtherPoliciesReplayMovementAndFeedingAfterStop(string policy, bool moves, bool eats)
    {
        ulong Run()
        {
            T0Session session = T0Content.Session(1);
            T0World world = session.Load(T0Content.StageId);
            session.Bot(1, policy, new Dictionary<string, string> { ["dwell_ticks"] = "0" });
            session.Step(3);
            Assert.True(session.Input(1, 4, [(T0CommandKind.Stop, 0, 0)]));
            session.Step(9000);
            Assert.Equal(moves, world.Pigs[0].MovedMm > 0);
            Assert.Equal(eats, world.Pigs[0].Meals > 0);
            Assert.Equal(0, world.RejectedCommands);
            return world.StateHash();
        }

        Assert.Equal(Run(), Run());
    }

    [Fact]
    public void AccumulatorGrowsIdleSiblingsByShareOfPlayerMeals()
    {
        T0Session session = T0Content.Session(9, new T0Config(siblings: 3));
        T0World world = session.Load(T0Content.StageId);
        var start = world.Pigs.ToDictionary(p => p.Id, p => (p.X, p.Z, p.WeightKg));
        session.Bot(1, T0Bot.Forage);
        session.Step(15 * 60 * SimTick.Hz);

        T0Pig player = world.Pigs[0];
        Assert.True(player.Meals >= 10);
        foreach (T0Pig sibling in world.Pigs.Where(p => !p.IsPlayer))
        {
            Assert.Null(world.GetController(sibling.Slot));
            Assert.Equal((start[sibling.Id].X, start[sibling.Id].Z), (sibling.X, sibling.Z));
            Assert.Equal(0, sibling.Meals);
            Assert.Equal(start[sibling.Id].WeightKg + player.Meals * 0.7f, sibling.WeightKg, 0.001f);
        }
    }

    [Fact]
    public void FullModelSiblingsRunTheSameControllerAsAiAndFeedThemselves()
    {
        T0Session session = T0Content.Session(9, new T0Config(siblings: 3, model: SiblingModel.FullSimulation));
        T0World world = session.Load(T0Content.StageId);
        session.Step(15 * 60 * SimTick.Hz);

        Assert.Equal(0, world.Pigs[0].Meals);
        foreach (T0Pig sibling in world.Pigs.Where(p => !p.IsPlayer))
        {
            var controller = Assert.IsType<T0Bot>(world.GetController(sibling.Slot));
            Assert.Equal(ControllerKind.Ai, controller.Kind);
            Assert.Equal(T0Bot.Forage, controller.Policy);
            Assert.True(sibling.Meals >= 10, $"sibling {sibling.Id} ate {sibling.Meals} times");
            Assert.True(sibling.MovedMm > 0);
        }
        Assert.Throws<System.ArgumentException>(() => world.SetController(100, new T0Bot(world, 100, T0Bot.Idle, null)));
    }

    [Fact]
    public void FullModelStateIsLargerPerSibling()
    {
        int Bytes(SiblingModel model, int siblings)
        {
            T0World world = T0Content.Session(2, new T0Config(siblings: siblings, model: model)).Load(T0Content.StageId);
            world.Step(100);
            return world.ExportState().Length;
        }

        int accumulatorPerSibling = (Bytes(SiblingModel.Accumulator, 10) - Bytes(SiblingModel.Accumulator, 0)) / 10;
        int fullPerSibling = (Bytes(SiblingModel.FullSimulation, 10) - Bytes(SiblingModel.FullSimulation, 0)) / 10;
        Assert.Equal(16, accumulatorPerSibling);
        Assert.True(fullPerSibling > 4 * accumulatorPerSibling, $"full {fullPerSibling} B per sibling");
    }

    [Fact]
    public void AccumulatorOffscreenGrowthDoesNotMultiplyByPlayerCount()
    {
        float MeasureOffscreenDelta(int players, int mealRounds)
        {
            var config = new T0Config(players: players, siblings: 3, model: SiblingModel.Accumulator, eatCooldownTicks: 5);
            T0World world = T0Content.Session(17, config).Load(T0Content.StageId);
            var startWeights = world.Pigs.Where(p => !p.IsPlayer).ToDictionary(p => p.Id, p => p.WeightKg);
            T0KeyPoint feeder = world.Map.Feeders[0];

            for (int slot = 1; slot <= players; slot++)
                Assert.True(world.TryEnqueueInput(slot, world.Tick + 1, T0CommandKind.MoveTo, feeder.X, feeder.Z));

            world.Step(1);
            for (int i = 0; i < 3000 && world.Pigs.Any(p => p.IsPlayer && p.IsMoving); i++)
                world.Step(1);
            Assert.All(world.Pigs.Where(p => p.IsPlayer), p => Assert.False(p.IsMoving));

            for (int round = 0; round < mealRounds; round++)
            {
                for (int slot = 1; slot <= players; slot++)
                    Assert.True(world.TryEnqueueInput(slot, world.Tick + 1, T0CommandKind.Eat));
                world.Step(1);
                if (round + 1 < mealRounds) world.Step((int)config.EatCooldownTicks);
            }

            Assert.Equal(0, world.RejectedCommands);
            Assert.All(world.Pigs.Where(p => p.IsPlayer), p => Assert.Equal(mealRounds, p.Meals));
            var deltas = world.Pigs.Where(p => !p.IsPlayer).Select(p => p.WeightKg - startWeights[p.Id]).ToList();
            Assert.All(deltas, d => Assert.Equal(mealRounds * config.FeedGainKg * config.OffscreenGrowthFactor, d, 0.001f));
            return deltas[0];
        }

        float delta1p = MeasureOffscreenDelta(players: 1, mealRounds: 2);
        float delta4p = MeasureOffscreenDelta(players: 4, mealRounds: 2);
        Assert.Equal(delta1p, delta4p, 0.001f);
    }

    [Fact]
    public void AccumulatorOffscreenGrowthMatchesSoloWhenPlayersEatStaggered()
    {
        var config = new T0Config(players: 4, siblings: 2, model: SiblingModel.Accumulator, eatCooldownTicks: 5);
        T0World world = T0Content.Session(23, config).Load(T0Content.StageId);
        var startWeights = world.Pigs.Where(p => !p.IsPlayer).ToDictionary(p => p.Id, p => p.WeightKg);
        T0KeyPoint feeder = world.Map.Feeders[0];

        for (int slot = 1; slot <= config.Players; slot++)
            Assert.True(world.TryEnqueueInput(slot, world.Tick + 1, T0CommandKind.MoveTo, feeder.X, feeder.Z));

        world.Step(1);
        for (int i = 0; i < 3000 && world.Pigs.Any(p => p.IsPlayer && p.IsMoving); i++)
            world.Step(1);

        // Stagger each player's first meal beyond EatCooldownTicks: still only 1 meal per player!
        for (int slot = 1; slot <= config.Players; slot++)
        {
            Assert.True(world.TryEnqueueInput(slot, world.Tick + 1, T0CommandKind.Eat));
            world.Step((int)config.EatCooldownTicks + 1);
        }

        Assert.Equal(0, world.RejectedCommands);
        foreach (T0Pig sibling in world.Pigs.Where(p => !p.IsPlayer))
            Assert.Equal(config.FeedGainKg * config.OffscreenGrowthFactor, sibling.WeightKg - startWeights[sibling.Id], 0.001f);
    }
}
