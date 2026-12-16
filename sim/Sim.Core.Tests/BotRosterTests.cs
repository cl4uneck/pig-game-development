using System;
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
