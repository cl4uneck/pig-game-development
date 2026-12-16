using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using Sim.Core.Bots;
using Xunit;

namespace Sim.Core.Tests;

public class BotRosterTests
{
    [Theory]
    [InlineData("idle", "B8CF685E6233D0D9")]
    [InlineData("wander", "5D3C3B043352957E")]
    [InlineData("route", "AFC9A349454498DD")]
    [InlineData("forage", "9DC117BE60FA0E83")]
    public void LegacyHash(string policy, string expected)
    {
        var session = T0Content.Session(17);
        var world = session.Load(T0Content.StageId);
        session.Bot(1, policy);
        session.Step(600);
        Assert.Equal(expected, world.StateHash().ToString("X16"));
    }

    private const string White = "breed.large_white";

    [Fact]
    public void CollectionIsPureAndCapturedCommandsReplayWithoutABot()
    {
        var roster = new BotRoster(new BotSlot("breed.mangalica", new[] { "T1" }, "B", "primary"));
        var session = T0Content.Session(17, new T0Config(roster: roster));
        var world = session.Load(T0Content.StageId);
        var bot = new T0Bot(world, 1, T0Bot.Route, null);
        var queue = new CommandQueue();
        var pig = world.Pigs[0];
        float start = pig.WeightKg;
        for (int tick = 1; tick <= 2; tick++)
        {
            ulong before = world.StateHash();
            bot.CollectCommands(tick, queue);
            Assert.Equal(before, world.StateHash());
            var commands = new List<SimCommand>();
            Assert.Equal(1, queue.DrainThrough(tick, commands));
            var command = Assert.Single(commands);
            Assert.True(world.TryEnqueueInput(1, tick, command.Kind, command.Arg0, command.Arg1));
            Assert.Equal((start, 100f, 0f, 0L), (pig.WeightKg, pig.Stamina, pig.ActionNoise, pig.NextAbilityTick));
            world.Step();
        }
        Assert.Null(world.GetController(1));
        Assert.Equal(0, world.RejectedCommands);
        Assert.Equal((start - 0.5f, 80f, 40f, 2L + 30 * SimTick.Hz),
            (pig.WeightKg, pig.Stamina, pig.ActionNoise, pig.NextAbilityTick));
        world.Step();
        Assert.Equal(start - 0.5f, pig.WeightKg);
        Assert.Equal(80f, pig.Stamina);
    }

    [Theory]
    [InlineData(White, "A", 31.25f)]
    [InlineData(White, "B", 40f)]
    [InlineData("breed.mangalica", "A", 25f)]
    [InlineData("breed.mangalica", "B", 40f)]
    [InlineData("breed.pot_bellied", "A", 10f)]
    [InlineData("breed.pot_bellied", "B", 40f)]
    public void T1OnlyAmplifiesLatchNoise(string breed, string ability, float expected)
    {
        var roster = new BotRoster(new BotSlot(breed, new[] { "T1" }, ability, "primary"));
        Assert.Equal(expected, Run(roster, 2).Pigs[0].ActionNoise);
    }

    [Fact]
    public void CorpusLitterSharesBreedAndGenerationAbility()
    {
        BotSlot Slot(string breed, string ability) => new BotSlot(breed, new[] { "neutral" }, ability, "shared_generalist");
        Assert.Throws<ArgumentException>(() => new BotRoster(Slot(White, "A"), Slot("breed.mangalica", "A")));
        Assert.Throws<ArgumentException>(() => new BotRoster(Slot(White, "A"), Slot(White, "C")));
    }

    private static T0World AtSpawn(string breed, T0ActionContext context, string ability = "B")
    {
        var roster = new BotRoster(new BotSlot(breed, new[] { "T1" }, ability, "primary"));
        var map = Run(roster, 0).Map;
        var labels = new Dictionary<string, T0ActionContext> { [map.Spawn.Id] = context };
        var world = new T0World(map, 17, new T0Config(roster: roster, actionContexts: labels));
        Assert.True(world.TryEnqueueInput(1, 1, T0CommandKind.Interact));
        world.Step();
        return world;
    }

    [Theory]
    [InlineData(T0ActionContext.Cold, 84f)]
    [InlineData(T0ActionContext.Hot, 75f)]
    [InlineData(T0ActionContext.Ordinary, 80f)]
    public void MangalicaClimateOnlyChangesStamina(T0ActionContext context, float stamina)
    {
        var pig = AtSpawn("breed.mangalica", context).Pigs[0];
        Assert.Equal(stamina, pig.Stamina);
        Assert.Equal(40f, pig.ActionNoise);
        Assert.Equal(1 + 2 * SimTick.Hz, pig.ActionEndTick);
    }

    [Theory]
    [InlineData(White, T0ActionContext.Latch, 9.6f, 25f)]
    [InlineData(White, T0ActionContext.NarrowGap, 12f, 20f)]
    [InlineData("breed.pot_bellied", T0ActionContext.NarrowGap, 9.6f, 20f)]
    [InlineData("breed.pot_bellied", T0ActionContext.HighThreshold, 15f, 20f)]
    [InlineData("breed.pot_bellied", T0ActionContext.Latch, 12f, 20f)]
    public void OrdinaryActionDuringCooldownUsesObstacle(string breed, T0ActionContext context,
        float seconds, float noise)
    {
        var world = AtSpawn(breed, context);
        var pig = world.Pigs[0];
        Assert.Equal(40f, pig.ActionNoise);
        long end = pig.ActionEndTick;
        Assert.True(world.TryEnqueueInput(1, end, T0CommandKind.Interact));
        world.Step((int)(end - world.Tick));
        Assert.Equal(end + (long)Math.Ceiling(seconds * SimTick.Hz), pig.ActionEndTick);
        Assert.Equal(noise, pig.ActionNoise);
        Assert.Equal(80f, pig.Stamina);
        Assert.Equal(0, world.RejectedCommands);
    }

    [Fact]
    public void SqueezeCannotBypassHighThreshold()
    {
        var world = AtSpawn("breed.pot_bellied", T0ActionContext.HighThreshold, "A");
        var pig = world.Pigs[0];
        Assert.Equal(1 + 15 * SimTick.Hz, pig.ActionEndTick);
        Assert.Equal((100f, 20f, 0L), (pig.Stamina, pig.ActionNoise, pig.NextAbilityTick));
    }

    [Fact]
    public void BreedScoreMatchesContent()
    {
        using var data = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(RepoPaths.Content, "data", "breeds.json")));
        foreach (var breed in data.RootElement.GetProperty("items").EnumerateArray())
        {
            var slot = new BotSlot(breed.GetProperty("id").GetString()!, new[] { "neutral" }, "A", "primary");
            var bot = Assert.IsType<T0Bot>(Run(new BotRoster(slot), 0).GetController(1));
            Assert.Equal(breed.GetProperty("scoreMult").GetDouble(), bot.Score(RunOutcome.Escape, 1).BreedMultiplier);
        }
    }

    private static T0World Run(BotRoster roster, int ticks, bool viaSession = false)
    {
        var config = new T0Config(players: roster.Count, roster: viaSession ? null : roster);
        var session = T0Content.Session(17, config);
        var world = session.Load(T0Content.StageId);
        for (int i = 1; i <= roster.Count; ++i)
            session.Bot(i, T0Bot.Route, roster: viaSession ? roster : null);
        session.Step(ticks);
        return world;
    }

    [Fact]
    public void SameSeedReplaysButBreedAndTraitsChangeActions()
    {
        var white = new BotRoster(new BotSlot(White, new[] { "neutral" }, "A", "primary"));
        var small = new BotRoster(new BotSlot("breed.pot_bellied", new[] { "neutral" }, "A", "primary"));
        var cautious = new BotRoster(new BotSlot(White, new[] { "T2" }, "A", "primary"));
        var world = Run(white, 9 * SimTick.Hz);
        Assert.Equal(world.StateHash(), Run(white, 9 * SimTick.Hz).StateHash());
        foreach (var roster in new[] { small, cautious })
        {
            var other = Run(roster, 9 * SimTick.Hz);
            Assert.NotEqual(world.StateHash(), other.StateHash());
            Assert.NotEqual(world.Pigs[0].MovedMm, other.Pigs[0].MovedMm);
        }
    }

    [Fact]
    public void EscapesScoreWithThePlayedBreedAndTraits()
    {
        int Score(string breed, string trait)
        {
            var world = Run(new BotRoster(new BotSlot(breed, new[] { trait }, "A", "primary")), 3600);
            Assert.True(world.Escaped);
            return Assert.IsType<T0Bot>(world.GetController(1)).Score(RunOutcome.Escape, 1).RoundedScore;
        }
        Assert.True(Score("breed.mangalica", "neutral") > Score(White, "neutral"));
        Assert.True(Score(White, "T1") > Score(White, "neutral"));
    }

    [Fact]
    public void RosterMustMatchPlayerSlotsAndTraitGroups()
    {
        var solo = new BotRoster(new BotSlot(White, new[] { "neutral" }, "A", "primary"));
        Assert.Throws<ArgumentException>(() => new T0Config(players: 2, roster: solo));
        Assert.Throws<ArgumentException>(() => new BotSlot(White, new[] { "T1", "T2" }, "A", "primary"));
        Assert.Throws<ArgumentException>(() => new BotRoster());
        Assert.Same(solo, new T0Config(roster: solo).With(siblings: 2).Roster);
    }

    [Fact]
    public void ExplicitTraitPairAppliesCostsAndCooldownOnce()
    {
        var roster = new BotRoster(new BotSlot(White, new[] { "T2", "T3" }, "B", "primary"));
        var initial = Run(roster, 0).Pigs[0];
        var pig = Run(roster, 2, viaSession: true).Pigs[0];
        Assert.Equal(initial.WeightKg - 0.5f, pig.WeightKg);
        Assert.Equal(84f, pig.Stamina);
        Assert.Equal(32f, pig.ActionNoise);
        Assert.Equal(2 + (long)Math.Ceiling(37.5 * SimTick.Hz), pig.NextAbilityTick);
    }

    [Fact]
    public void SplitRolesChangeDeparturePerSlot()
    {
        BotSlot Slot(string role) => new BotSlot(White, new[] { "neutral" }, "B", role);
        var shared = Slot("shared_generalist");
        var same = Run(new BotRoster(shared, shared, shared, shared), 3 * SimTick.Hz);
        var split = Run(new BotRoster(Slot("scout"), Slot("heavy"), Slot("support"), Slot("runner")), 3 * SimTick.Hz);
        Assert.Equal(same.Pigs[0].MovedMm, same.Pigs[1].MovedMm);
        Assert.True(split.Pigs[0].MovedMm > split.Pigs[1].MovedMm);
        Assert.NotEqual(same.Pigs[0].MovedMm, split.Pigs[0].MovedMm);
        Assert.NotEqual(split.Pigs[2].MovedMm, split.Pigs[3].MovedMm);
    }

    [Theory]
    [InlineData("unknown", "T1", "A", "primary")]
    [InlineData(White, "unknown", "A", "primary")]
    [InlineData(White, "T1", "unknown", "primary")]
    [InlineData(White, "T1", "A", "unknown")]
    [InlineData(White, "T1", "A", "runner")]
    public void InvalidSoloAssignmentFails(string breed, string trait, string ability, string role)
    {
        Assert.Throws<ArgumentException>(() => new BotRoster(new BotSlot(breed, new[] { trait }, ability, role)));
    }
}
