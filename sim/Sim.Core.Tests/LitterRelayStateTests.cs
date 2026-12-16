using System.Collections.Generic;
using System.Numerics;
using Xunit;

namespace Sim.Core.Tests;

public class LitterRelayStateTests
{
    private static readonly float[] DefaultThresholds = { 10f, 20f, 30f };
    private static readonly string[] DefaultSkillPool = { "dig", "sprint", "squeeze", "sniffer" };
    private static readonly string[] DefaultLitterTraits = { "hardy_snout", "night_eyes" };

    private static LitterRelayState CreateState(
        ulong runSeed = 12345UL,
        long choiceTimeoutTicks = LitterRelayState.DefaultChoiceTimeoutTicks)
    {
        var seeds = new[]
        {
            new SiblingSeed(1, 5f),
            new SiblingSeed(2, 5f),
            new SiblingSeed(3, 5f),
        };
        return new LitterRelayState(
            seeds,
            runSeed,
            DefaultThresholds,
            DefaultSkillPool,
            DefaultLitterTraits,
            LitterRelayState.DefaultOffscreenGrowthFactor,
            choiceTimeoutTicks);
    }

    [Fact]
    public void GuestReconnect_ReclaimsPreviousAliveNpcSiblingWithoutChoice()
    {
        var state = CreateState();

        var join = state.JoinPlayer(peerId: 100UL, currentTick: 0);
        Assert.Equal(JoinOutcome.AwaitingChoice, join.Outcome);
        Assert.Equal(3, join.FreeSiblingCount);
        Assert.True(state.IsAwaitingChoice(100UL));
        Assert.True(state.TrySelectSibling(100UL, siblingId: 2));
        Assert.Equal(2, state.GetControlledPigId(100UL));
        Assert.False(state.IsAwaitingChoice(100UL));

        // Guest disconnects: pig 2 becomes NPC (ControllerPeerId == 0)
        Assert.True(state.DisconnectPlayer(100UL));
        Assert.Null(state.GetControlledPigId(100UL));
        Assert.Equal(0UL, state.GetSibling(2)!.ControllerPeerId);
        Assert.Equal(3, state.FreeSiblingCount);

        // Guest reconnects while pig 2 is still alive and free: gets pig 2 immediately
        var rejoin = state.JoinPlayer(peerId: 100UL, currentTick: 50);
        Assert.Equal(JoinOutcome.ReconnectedToPrevious, rejoin.Outcome);
        Assert.Equal(2, rejoin.AssignedPigId);
        Assert.Equal(2, state.GetControlledPigId(100UL));
        Assert.False(state.IsAwaitingChoice(100UL));
    }

    [Fact]
    public void GuestJoin_RejectsWhenPoolIsEmpty()
    {
        var state = new LitterRelayState(
            new[] { new SiblingSeed(1, 5f) },
            runSeed: 42UL);

        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(10UL, 0).Outcome);
        Assert.True(state.TrySelectSibling(10UL, 1));
        Assert.Equal(0, state.FreeSiblingCount);

        var rejected = state.JoinPlayer(20UL, 10);
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, rejected.Outcome);
        Assert.Null(rejected.AssignedPigId);
        Assert.Equal(0, rejected.FreeSiblingCount);
        Assert.False(string.IsNullOrEmpty(rejected.Reason));
        Assert.False(state.IsAwaitingChoice(20UL));
    }

    [Fact]
    public void SiblingRace_OnlyFirstPlayerClaimsSibling()
    {
        var state = CreateState();
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(10UL, 0).Outcome);
        Assert.Equal(JoinOutcome.AwaitingChoice, state.JoinPlayer(20UL, 0).Outcome);

        Assert.True(state.TrySelectSibling(10UL, 1));
        Assert.False(state.TrySelectSibling(20UL, 1));
        Assert.True(state.IsAwaitingChoice(20UL));
        Assert.True(state.TrySelectSibling(20UL, 2));
    }

    [Fact]
    public void DeathWithoutFreeSiblings_EliminatesPlayerAndEndsRunWhenAllDead()
    {
        var state = new LitterRelayState(
            new[] { new SiblingSeed(1, 5f), new SiblingSeed(2, 5f) },
            runSeed: 99UL);

        state.JoinPlayer(10UL, 0);
        state.TrySelectSibling(10UL, 1);
        state.JoinPlayer(20UL, 0);
        state.TrySelectSibling(20UL, 2);

        // Player 10 dies with 0 free siblings -> eliminated, run continues because player 20 is alive
        var firstDeath = state.ReportPigDeath(1, currentTick: 100);
        Assert.Equal(DeathOutcome.PlayerEliminated, firstDeath.Outcome);
        Assert.Equal(10UL, firstDeath.OwnerPeerId);
        Assert.False(firstDeath.IsRunEnded);
        Assert.True(state.IsPlayerEliminated(10UL));
        Assert.Equal(JoinOutcome.RejectedPoolEmpty, state.JoinPlayer(10UL, 110).Outcome);

        // Player 20 dies with 0 free siblings -> eliminated and run ends
        var secondDeath = state.ReportPigDeath(2, currentTick: 200);
        Assert.Equal(DeathOutcome.PlayerEliminated, secondDeath.Outcome);
        Assert.Equal(20UL, secondDeath.OwnerPeerId);
        Assert.True(secondDeath.IsRunEnded);
        Assert.True(state.IsRunEnded);
    }

    [Fact]
    public void SelectionTimeout_AutoSelectsClosestSiblingWithSmallerIdTieBreak()
    {
        var state = new LitterRelayState(
            new[]
            {
                new SiblingSeed(1, 5f),
                new SiblingSeed(2, 5f),
                new SiblingSeed(3, 5f),
                new SiblingSeed(4, 5f),
            },
            runSeed: 777UL,
            choiceTimeoutTicks: 600L);

        // Peer 10 controls pig 1 at (10, 0, 0); Peer 20 controls pig 2 at (0, 0, 0)
        state.JoinPlayer(10UL, 0);
        state.TrySelectSibling(10UL, 1);
        state.JoinPlayer(20UL, 0);
        state.TrySelectSibling(20UL, 2);

        // Peer 20 dies at tick 100 -> awaits choice until tick 700
        var death = state.ReportPigDeath(2, currentTick: 100);
        Assert.Equal(DeathOutcome.AwaitingSiblingChoice, death.Outcome);

        var positions = new Dictionary<int, Vector3>
        {
            [1] = new Vector3(10f, 0f, 0f),
            [3] = new Vector3(12f, 0f, 0f), // distSq = 4 to active pig 1
            [4] = new Vector3(12f, 0f, 0f), // equidistant tie with pig 3 -> smaller ID (3) must win
        };

        // Before deadline: no auto-selection
        Assert.Empty(state.AdvanceTick(699, positions));
        Assert.True(state.IsAwaitingChoice(20UL));

        // At deadline (tick 700): pig 3 is auto-selected
        var events = state.AdvanceTick(700, positions);
        var autoPick = Assert.Single(events);
        Assert.Equal(20UL, autoPick.PeerId);
        Assert.Equal(3, autoPick.AssignedPigId);
        Assert.Equal(700L, autoPick.Tick);
        Assert.Equal(4f, autoPick.DistanceSquared, 3);
        Assert.Equal(3, state.GetControlledPigId(20UL));
        Assert.False(state.IsAwaitingChoice(20UL));
    }

    [Fact]
    public void Death_ResetsDeadPigWeightAndSkillsWithoutTransferringToNextSibling()
    {
        var state = CreateState();

        state.JoinPlayer(10UL, 0);
        state.TrySelectSibling(10UL, 1);
        Assert.True(state.TryAddControlledPigWeight(1, 18f));
        Assert.True(state.TryAddControlledPigSkill(1, "personal_dash"));

        var pig1 = state.GetSibling(1)!;
        Assert.Equal(23f, pig1.WeightKg, 3);
        Assert.Contains("personal_dash", pig1.Skills);

        var death = state.ReportPigDeath(1, currentTick: 50);
        Assert.Equal(DeathOutcome.AwaitingSiblingChoice, death.Outcome);

        // Dead pig's personal weight and skills are wiped
        Assert.False(pig1.IsAlive);
        Assert.Equal(0UL, pig1.ControllerPeerId);
        Assert.Equal(0f, pig1.WeightKg, 3);
        Assert.Empty(pig1.Skills);

        // Next sibling keeps only its own state; litter traits remain preserved
        Assert.True(state.TrySelectSibling(10UL, 2));
        var pig2 = state.GetSibling(2)!;
        Assert.Equal(5f, pig2.WeightKg, 3);
        Assert.DoesNotContain("personal_dash", pig2.Skills);
        Assert.Equal(DefaultLitterTraits, state.LitterTraits);
    }

    [Fact]
    public void OffscreenGrowth_AppliesZeroPointSevenFactorAndDeterministicPcg32Skills()
    {
        var stateA = CreateState(runSeed: 55555UL);
        var stateB = CreateState(runSeed: 55555UL);

        // Peer 10 controls pig 1 in both runs; pigs 2 and 3 are off-screen NPCs
        stateA.JoinPlayer(10UL, 0);
        stateA.TrySelectSibling(10UL, 1);
        stateB.JoinPlayer(10UL, 0);
        stateB.TrySelectSibling(10UL, 1);

        // Active player gains 10 kg -> off-screen siblings gain 7 kg (5 -> 12 kg, crossing 10 kg threshold)
        stateA.ApplyOffscreenGrowthFromPlayerGain(10f);
        stateB.ApplyOffscreenGrowthFromPlayerGain(10f);

        // Controlled pig 1 did not receive off-screen growth
        Assert.Equal(5f, stateA.GetSibling(1)!.WeightKg, 3);
        Assert.Empty(stateA.GetSibling(1)!.Skills);

        // Off-screen pigs 2 and 3 grew by 0.7 * 10 = 7 kg and unlocked 1 skill each deterministically
        var pig2A = stateA.GetSibling(2)!;
        var pig3A = stateA.GetSibling(3)!;
        var pig2B = stateB.GetSibling(2)!;
        var pig3B = stateB.GetSibling(3)!;

        Assert.Equal(12f, pig2A.WeightKg, 3);
        Assert.Equal(12f, pig3A.WeightKg, 3);
        Assert.Single(pig2A.Skills);
        Assert.Single(pig3A.Skills);
        Assert.Equal(pig2A.Skills, pig2B.Skills);
        Assert.Equal(pig3A.Skills, pig3B.Skills);

        // Another 30 kg gain -> +21 kg (12 -> 33 kg), crossing both 20 kg and 30 kg thresholds
        stateA.ApplyOffscreenGrowthFromPlayerGain(30f);
        stateB.ApplyOffscreenGrowthFromPlayerGain(30f);

        Assert.Equal(33f, pig2A.WeightKg, 3);
        Assert.Equal(3, pig2A.Skills.Count);
        Assert.Equal(3, pig3A.Skills.Count);
        Assert.Equal(pig2A.Skills, pig2B.Skills);
        Assert.Equal(pig3A.Skills, pig3B.Skills);
    }
}
