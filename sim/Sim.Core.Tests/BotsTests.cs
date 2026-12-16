using System.Collections.Generic;
using System.Linq;
using Sim.Core.Bots;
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
}
