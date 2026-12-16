using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Xunit;

namespace Sim.Core.Tests;

public class FarmFeedingTests
{
    private static readonly float[] TestThresholdsKg = { 2.0f, 2.8f };
    private static readonly string[] TestSkillPool =
    {
        "quick_snout", "quiet_snout", "steady_runner", "rested_runner",
    };

    private static DayPhaseClock CanonicalClock() =>
        new DayPhaseClock(90 * SimTick.Hz, 90 * SimTick.Hz, 240 * SimTick.Hz, 90 * SimTick.Hz);

    private static RunFlowSnapshot StartDayOne()
    {
        RunFlowSnapshot snap = RunFlow.Start();
        snap = RunFlow.Apply(snap, RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(snap, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    private static RunFlowSnapshot AdvanceToNextMorning(DayPhaseClock clock, RunFlowSnapshot daySnap, long currentTick)
    {
        long? untilNext = clock.GetState(currentTick).TicksUntilNextBoundary;
        while (untilNext.HasValue)
        {
            long nextTick = currentTick + untilNext.Value;
            daySnap = DayPhaseDriver.Step(clock, daySnap, currentTick, nextTick).Snapshot;
            currentTick = nextTick;
            untilNext = clock.GetState(currentTick).TicksUntilNextBoundary;
        }

        Assert.Equal(DayPhase.FreeTime, daySnap.Phase);
        RunFlowSnapshot night = RunFlow.Apply(daySnap, RunFlowInput.SleepAccepted()).Snapshot;
        Assert.Equal(RunFlowState.NightWrite, night.State);
        RunFlowSnapshot morning = RunFlow.Apply(night, RunFlowInput.SaveWritten()).Snapshot;
        Assert.Equal(RunFlowState.StageDay, morning.State);
        Assert.Equal(DayPhase.Feeding, morning.Phase);
        return morning;
    }

    private static LitterRelayState CreateLitter(
        ulong runSeed,
        int siblingCount = 3,
        float initialWeightKg = 1.5f,
        float offscreenGrowthFactor = LitterRelayState.DefaultOffscreenGrowthFactor)
    {
        var seeds = new List<SiblingSeed>(siblingCount);
        for (int i = 1; i <= siblingCount; i++)
        {
            seeds.Add(new SiblingSeed(i, initialWeightKg));
        }

        return new LitterRelayState(
            seeds,
            runSeed,
            TestThresholdsKg,
            TestSkillPool,
            litterTraits: null,
            offscreenGrowthFactor: offscreenGrowthFactor);
    }

    private static BodyResources MakeBody(double weightKg, double feedGainKg = BodyResources.DefaultFeedWeightGainKg) =>
        new BodyResources(weightKg, staminaRegenPerSecond: 10.0, feedWeightGainKg: feedGainKg);

    private static void TakeControl(LitterRelayState relay, ulong peerId, int pigId, long tick = 0)
    {
        JoinResult join = relay.JoinPlayer(peerId, tick);
        Assert.Equal(JoinOutcome.AwaitingChoice, join.Outcome);
        Assert.True(relay.TrySelectSibling(peerId, pigId));
    }

    [Fact]
    public void ControlledFeeding_UpdatesBodyAndRelayConsistently_AndRejectsDuplicates()
    {
        var relay = CreateLitter(runSeed: 10UL, initialWeightKg: 1.5f);
        TakeControl(relay, peerId: 100UL, pigId: 1);
        var body = MakeBody(1.5, feedGainKg: 1.25);
        var feeding = new FarmFeeding(relay);
        RunFlowSnapshot day1 = StartDayOne();

        FarmFeedingResult first = feeding.TryFeedControlledPig(day1, 100UL, 1, body, "feed-day1-p1");
        Assert.True(first.Accepted);
        Assert.Equal(FarmFeedingRejection.None, first.Rejection);
        Assert.Equal(1, first.CalendarDay);
        Assert.Equal(1.25, first.AppliedGainKg, 12);
        Assert.Equal(2.75, body.Weight, 12);
        Assert.Equal(2.75f, relay.GetSibling(1)!.WeightKg, 5);
        Assert.True(feeding.HasControlledPigFedOnDay(1, 1));

        ulong bodyHashAfterFirst = body.ComputeStateHash();
        ulong feedingHashAfterFirst = feeding.ComputeStateHash();

        // Duplicate eventId on the same day does not add weight.
        FarmFeedingResult dupSameDay = feeding.TryFeedControlledPig(day1, 100UL, 1, body, "feed-day1-p1");
        Assert.False(dupSameDay.Accepted);
        Assert.Equal(FarmFeedingRejection.DuplicateEvent, dupSameDay.Rejection);
        Assert.Equal(0.0, dupSameDay.AppliedGainKg);

        // Different eventId on the same day also does not add weight.
        FarmFeedingResult secondEventSameDay = feeding.TryFeedControlledPig(day1, 100UL, 1, body, "feed-day1-p1-extra");
        Assert.False(secondEventSameDay.Accepted);
        Assert.Equal(FarmFeedingRejection.AlreadyFedToday, secondEventSameDay.Rejection);

        Assert.Equal(2.75, body.Weight, 12);
        Assert.Equal(2.75f, relay.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(bodyHashAfterFirst, body.ComputeStateHash());
        Assert.Equal(feedingHashAfterFirst, feeding.ComputeStateHash());

        // Replaying day 1 eventId on day 2 is still rejected.
        RunFlowSnapshot day2 = AdvanceToNextMorning(CanonicalClock(), day1, 0);
        Assert.Equal(2, day2.Day);
        FarmFeedingResult replayDay2 = feeding.TryFeedControlledPig(day2, 100UL, 1, body, "feed-day1-p1");
        Assert.False(replayDay2.Accepted);
        Assert.Equal(FarmFeedingRejection.DuplicateEvent, replayDay2.Rejection);
        Assert.Equal(2.75, body.Weight, 12);
        Assert.Equal(2.75f, relay.GetSibling(1)!.WeightKg, 5);

        // Fresh eventId on day 2 succeeds.
        FarmFeedingResult day2Result = feeding.TryFeedControlledPig(day2, 100UL, 1, body, "feed-day2-p1");
        Assert.True(day2Result.Accepted);
        Assert.Equal(2, day2Result.CalendarDay);
        Assert.Equal(4.0, body.Weight, 12);
        Assert.Equal(4.0f, relay.GetSibling(1)!.WeightKg, 5);
    }

    [Fact]
    public void ControlledFeeding_RejectsDeadForeignUnknownAndNpcPigs_WithoutConsumingEventOrDay()
    {
        var relay = CreateLitter(runSeed: 12UL, siblingCount: 4, initialWeightKg: 2.0f);
        TakeControl(relay, peerId: 100UL, pigId: 1);
        TakeControl(relay, peerId: 200UL, pigId: 2);
        Assert.Equal(DeathOutcome.NpcDied, relay.ReportPigDeath(3, 0).Outcome);
        // Pig 4 remains a free NPC.

        var body1 = MakeBody(2.0);
        var body2 = MakeBody(2.0);
        var bodyDead = MakeBody(0.0);
        var bodyNpc = MakeBody(2.0);
        var feeding = new FarmFeeding(relay);
        RunFlowSnapshot day1 = StartDayOne();

        // Dead pig (pig 3).
        FarmFeedingResult deadResult = feeding.TryFeedControlledPig(day1, 100UL, 3, bodyDead, "shared-ev");
        Assert.False(deadResult.Accepted);
        Assert.Equal(FarmFeedingRejection.UnknownOrDeadPig, deadResult.Rejection);
        Assert.Equal(0.0, bodyDead.Weight, 12);
        Assert.Equal(0.0f, relay.GetSibling(3)!.WeightKg, 5);

        // Unknown pig (pig 99).
        FarmFeedingResult unknownResult = feeding.TryFeedControlledPig(day1, 100UL, 99, body1, "shared-ev");
        Assert.False(unknownResult.Accepted);
        Assert.Equal(FarmFeedingRejection.UnknownOrDeadPig, unknownResult.Rejection);

        // Foreign pig (peer 100 tries to feed peer 200's pig 2).
        FarmFeedingResult foreignResult = feeding.TryFeedControlledPig(day1, 100UL, 2, body2, "shared-ev");
        Assert.False(foreignResult.Accepted);
        Assert.Equal(FarmFeedingRejection.NotControlledByActor, foreignResult.Rejection);
        Assert.Equal(2.0, body2.Weight, 12);
        Assert.Equal(2.0f, relay.GetSibling(2)!.WeightKg, 5);

        // Free NPC pig (pig 4) or actorPeerId == 0.
        FarmFeedingResult npcResult = feeding.TryFeedControlledPig(day1, 100UL, 4, bodyNpc, "shared-ev");
        Assert.False(npcResult.Accepted);
        Assert.Equal(FarmFeedingRejection.NotControlledByActor, npcResult.Rejection);
        FarmFeedingResult zeroPeerResult = feeding.TryFeedControlledPig(day1, 0UL, 1, body1, "shared-ev");
        Assert.False(zeroPeerResult.Accepted);
        Assert.Equal(FarmFeedingRejection.NotControlledByActor, zeroPeerResult.Rejection);

        // Rejected calls did not consume "shared-ev" or Day 1 for Pig 1 or Pig 2.
        Assert.True(feeding.TryFeedControlledPig(day1, 100UL, 1, body1, "shared-ev").Accepted);
        Assert.True(feeding.TryFeedControlledPig(day1, 200UL, 2, body2, "shared-ev").Accepted);
        Assert.Equal(3.0, body1.Weight, 12);
        Assert.Equal(3.0f, relay.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(3.0, body2.Weight, 12);
        Assert.Equal(3.0f, relay.GetSibling(2)!.WeightKg, 5);
    }

    [Fact]
    public void ControlledFeeding_PreFedBodyOrSameDayReconnect_KeepsBodyAndRelaySynchronized()
    {
        var relay = CreateLitter(runSeed: 15UL, siblingCount: 2, initialWeightKg: 2.0f);
        TakeControl(relay, peerId: 100UL, pigId: 1);
        var feeding = new FarmFeeding(relay);
        RunFlowSnapshot day1 = StartDayOne();

        // Body already fed directly on day 1 -> FarmFeeding must reject and keep Relay unchanged.
        var preFedBody = MakeBody(2.0);
        Assert.True(preFedBody.TryFeed("direct-feed", 1));
        FarmFeedingResult preFedResult = feeding.TryFeedControlledPig(day1, 100UL, 1, preFedBody, "other-feed");
        Assert.False(preFedResult.Accepted);
        Assert.Equal(FarmFeedingRejection.DuplicateEvent, preFedResult.Rejection);
        Assert.Equal(3.0, preFedBody.Weight, 12);
        Assert.Equal(2.0f, relay.GetSibling(1)!.WeightKg, 5);

        // Feed validly through FarmFeeding with a clean body, then disconnect and reconnect on the same day.
        var body1 = MakeBody(2.0);
        Assert.True(feeding.TryFeedControlledPig(day1, 100UL, 1, body1, "host-feed-1").Accepted);
        Assert.Equal(3.0f, relay.GetSibling(1)!.WeightKg, 5);

        Assert.True(relay.DisconnectPlayer(100UL));
        Assert.Equal(JoinOutcome.ReconnectedToPrevious, relay.JoinPlayer(100UL, 1).Outcome);

        var freshBody = MakeBody(3.0);
        FarmFeedingResult repeatSameDay = feeding.TryFeedControlledPig(day1, 100UL, 1, freshBody, "host-feed-2");
        Assert.False(repeatSameDay.Accepted);
        Assert.Equal(FarmFeedingRejection.AlreadyFedToday, repeatSameDay.Rejection);
        Assert.Equal(3.0, freshBody.Weight, 12);
        Assert.Equal(3.0f, relay.GetSibling(1)!.WeightKg, 5);
    }

    [Fact]
    public void FarmFeedingEvent_AppliesOffscreenFactorOnce_IgnoresRetriesAndPlayerCount_AndLeavesQ7TreeUntouched()
    {
        // Q7 choice tree remains independent of farm feeding.
        var q7Choice = new SkillLevelChoice(new Dictionary<int, IReadOnlyList<string>>
        {
            [1] = new[] { "quick_snout", "quiet_snout" },
            [2] = new[] { "steady_runner", "rested_runner" },
        });
        Assert.True(q7Choice.TryChoose("pig-1", 1, "quiet_snout"));

        LitterRelayState RunWithPlayers(int activePlayers)
        {
            var relay = CreateLitter(runSeed: 42UL, siblingCount: 6, initialWeightKg: 1.5f, offscreenGrowthFactor: 0.7f);
            for (int p = 1; p <= activePlayers; p++)
            {
                TakeControl(relay, (ulong)(100 * p), p);
            }

            var feeding = new FarmFeeding(relay);
            RunFlowSnapshot day1 = StartDayOne();

            // Controlled feedings do not trigger offscreen growth.
            for (int p = 1; p <= activePlayers; p++)
            {
                var body = MakeBody(1.5);
                Assert.True(feeding.TryFeedControlledPig(day1, (ulong)(100 * p), p, body, $"p-{p}-d1").Accepted);
            }

            // Separate farm feeding event calls ApplyOffscreenGrowthFromPlayerGain once with 1.0f reference gain.
            FarmFeedingResult farm = feeding.TryApplyFarmFeeding(day1, "farm-day-1", 1.0f);
            Assert.True(farm.Accepted);
            Assert.Equal(0.7, farm.AppliedGainKg, 6);
            Assert.True(feeding.HasFarmFedOnDay(1));

            // Client retries (same eventId and distinct eventId on the same day) must not sum.
            FarmFeedingResult retrySame = feeding.TryApplyFarmFeeding(day1, "farm-day-1", 1.0f);
            FarmFeedingResult retryOther = feeding.TryApplyFarmFeeding(day1, "farm-day-1-retry", 1.0f);
            Assert.False(retrySame.Accepted);
            Assert.Equal(FarmFeedingRejection.DuplicateEvent, retrySame.Rejection);
            Assert.False(retryOther.Accepted);
            Assert.Equal(FarmFeedingRejection.AlreadyFedToday, retryOther.Rejection);

            return relay;
        }

        LitterRelayState solo = RunWithPlayers(1);
        LitterRelayState soloReplay = RunWithPlayers(1);
        LitterRelayState duo = RunWithPlayers(2);
        LitterRelayState quad = RunWithPlayers(4);

        // Shared offscreen siblings 5..6 grow identically: 1.5 + 0.7 * 1.0 = 2.2 (single factor application).
        for (int id = 5; id <= 6; id++)
        {
            Assert.Equal(2.2f, solo.GetSibling(id)!.WeightKg, 5);
            Assert.Equal(solo.GetSibling(id)!.WeightKg, duo.GetSibling(id)!.WeightKg, 5);
            Assert.Equal(solo.GetSibling(id)!.WeightKg, quad.GetSibling(id)!.WeightKg, 5);
            Assert.Equal(solo.GetSibling(id)!.Skills, soloReplay.GetSibling(id)!.Skills);
            Assert.Contains(Assert.Single(solo.GetSibling(id)!.Skills), TestSkillPool);
            Assert.Contains(Assert.Single(duo.GetSibling(id)!.Skills), TestSkillPool);
            Assert.Contains(Assert.Single(quad.GetSibling(id)!.Skills), TestSkillPool);
        }

        // Q7 thresholds, skill pool, and committed Q7 choice were not altered.
        Assert.Equal(TestThresholdsKg, solo.WeightThresholdsKg);
        Assert.Equal(TestSkillPool, solo.BreedSkillPool);
        Assert.False(q7Choice.TryChoose("pig-1", 1, "quick_snout"));
        Assert.True(q7Choice.TryGetChoice("pig-1", 1, out string? chosen));
        Assert.Equal("quiet_snout", chosen);
    }

    [Fact]
    public void TwoDaysWithControlTransfer_MatchesSiblingCardProjection_AndSameSeedProducesSameSkills()
    {
        (IReadOnlyList<SiblingCard> Day1Cards, IReadOnlyList<SiblingCard> Day2Cards, ulong Hash, double ControlledDay2Weight, float RelayDay2Weight)
            SimulateTwoDays(ulong runSeed)
        {
            DayPhaseClock clock = CanonicalClock();
            RunFlowSnapshot snap = StartDayOne();
            var relay = CreateLitter(runSeed, siblingCount: 3, initialWeightKg: 1.5f, offscreenGrowthFactor: 0.7f);
            var feeding = new FarmFeeding(relay);
            var positions = new Dictionary<int, Vector3>
            {
                [1] = new Vector3(1f, 0f, 0f),
                [2] = new Vector3(2f, 0f, 0f),
                [3] = new Vector3(3f, 0f, 0f),
            };

            // Day 1: Peer 100 controls Pig 1; Pig 2 and Pig 3 are free NPCs.
            TakeControl(relay, 100UL, 1, tick: 0);
            var body1 = MakeBody(relay.GetSibling(1)!.WeightKg);

            Assert.True(feeding.TryFeedControlledPig(snap, 100UL, 1, body1, "ctrl-day1").Accepted);
            Assert.True(feeding.TryApplyFarmFeeding(snap, "farm-day1", 1.0f).Accepted);

            IReadOnlyList<SiblingCard> day1Cards = SiblingCardProjection.Capture(relay, positions);
            // Pig 1 is controlled (excluded). Pig 2 and Pig 3 grew 1.5 + 0.7 = 2.2 (>= 2.0 threshold -> 1 skill each).
            Assert.Equal(new[] { 2, 3 }, day1Cards.Select(c => c.PigId).ToArray());
            Assert.All(day1Cards, c =>
            {
                Assert.Equal(2.2f, c.WeightKg, 5);
                Assert.Single(c.Skills);
            });

            // Advance Day 1 to FreeTime and sleep -> Day 2 Feeding.
            snap = AdvanceToNextMorning(clock, snap, 0);
            Assert.Equal(2, snap.Day);
            Assert.Equal(DayPhase.Feeding, snap.Phase);

            // Control transfer: Peer 100 releases Pig 1 (becomes free NPC at 2.5 kg), Peer 200 joins and takes Pig 2.
            Assert.True(relay.DisconnectPlayer(100UL));
            TakeControl(relay, 200UL, 2, tick: 100);
            var body2 = MakeBody(relay.GetSibling(2)!.WeightKg); // 2.2 kg carried from Day 1 offscreen growth.

            Assert.True(feeding.TryFeedControlledPig(snap, 200UL, 2, body2, "ctrl-day2").Accepted);
            Assert.True(feeding.TryApplyFarmFeeding(snap, "farm-day2", 1.0f).Accepted);

            // Pig 2: 2.2 + 1.0 = 3.2 in both BodyResources and Relay; skills preserved from Day 1 (not reset).
            Assert.Equal(3.2f, (float)body2.Weight, 5);
            Assert.Equal(3.2f, relay.GetSibling(2)!.WeightKg, 5);
            Assert.Single(relay.GetSibling(2)!.Skills);

            // Pig 1 (now NPC): 2.5 + 0.7 = 3.2 (>= 2.0 and >= 2.8 -> 2 skills).
            // Pig 3 (NPC both days): 2.2 + 0.7 = 2.9 (>= 2.8 -> 2 skills).
            IReadOnlyList<SiblingCard> day2Cards = SiblingCardProjection.Capture(relay, positions);
            Assert.Equal(new[] { 1, 3 }, day2Cards.Select(c => c.PigId).ToArray());
            Assert.Equal(3.2f, day2Cards[0].WeightKg, 5);
            Assert.Equal(2, day2Cards[0].Skills.Count);
            Assert.Equal(2.9f, day2Cards[1].WeightKg, 5);
            Assert.Equal(2, day2Cards[1].Skills.Count);

            return (day1Cards, day2Cards, feeding.ComputeStateHash(), body2.Weight, relay.GetSibling(2)!.WeightKg);
        }

        var runA = SimulateTwoDays(42UL);
        var runB = SimulateTwoDays(42UL);

        Assert.Equal(runA.Hash, runB.Hash);
        Assert.Equal(runA.ControlledDay2Weight, runB.ControlledDay2Weight);
        Assert.Equal(runA.RelayDay2Weight, runB.RelayDay2Weight);
        Assert.Equal(runA.Day1Cards.Count, runB.Day1Cards.Count);
        Assert.Equal(runA.Day2Cards.Count, runB.Day2Cards.Count);

        for (int i = 0; i < runA.Day2Cards.Count; i++)
        {
            Assert.Equal(runA.Day2Cards[i].PigId, runB.Day2Cards[i].PigId);
            Assert.Equal(runA.Day2Cards[i].WeightKg, runB.Day2Cards[i].WeightKg, 5);
            Assert.Equal(runA.Day2Cards[i].Position, runB.Day2Cards[i].Position);
            Assert.Equal(runA.Day2Cards[i].Skills, runB.Day2Cards[i].Skills);
        }
    }

    [Fact]
    public void TwoDaysWithDeathRelay_ExcludesDeadPigAndProjectsRemainingSiblings()
    {
        DayPhaseClock clock = CanonicalClock();
        RunFlowSnapshot snap = StartDayOne();
        var relay = CreateLitter(99UL, siblingCount: 3, initialWeightKg: 1.5f);
        var feeding = new FarmFeeding(relay);
        var positions = new Dictionary<int, Vector3>
        {
            [1] = Vector3.UnitX,
            [2] = Vector3.UnitY,
            [3] = Vector3.UnitZ,
        };

        TakeControl(relay, 100UL, 1, tick: 0);
        var body1 = MakeBody(1.5);
        Assert.True(feeding.TryFeedControlledPig(snap, 100UL, 1, body1, "d1-p1").Accepted);
        Assert.True(feeding.TryApplyFarmFeeding(snap, "d1-farm", 1.0f).Accepted);

        // Pig 1 dies on Day 1; Peer 100 selects Pig 2.
        DeathResult death = relay.ReportPigDeath(1, currentTick: 10);
        Assert.Equal(DeathOutcome.AwaitingSiblingChoice, death.Outcome);
        Assert.True(relay.TrySelectSibling(100UL, 2));

        // Dead Pig 1 cannot be fed even on Day 1 or Day 2.
        Assert.Equal(FarmFeedingRejection.UnknownOrDeadPig,
            feeding.TryFeedControlledPig(snap, 100UL, 1, body1, "d1-dead").Rejection);

        snap = AdvanceToNextMorning(clock, snap, 0);
        var body2 = MakeBody(relay.GetSibling(2)!.WeightKg);
        Assert.True(feeding.TryFeedControlledPig(snap, 100UL, 2, body2, "d2-p2").Accepted);
        Assert.True(feeding.TryApplyFarmFeeding(snap, "d2-farm", 1.0f).Accepted);

        IReadOnlyList<SiblingCard> cards = SiblingCardProjection.Capture(relay, positions);
        SiblingCard remaining = Assert.Single(cards);
        Assert.Equal(3, remaining.PigId);
        Assert.Equal(2.9f, remaining.WeightKg, 5);
        Assert.Equal(2, remaining.Skills.Count);
        Assert.Equal(Vector3.UnitZ, remaining.Position);
    }

    [Fact]
    public void MissedFeedingPhaseOrDay_IsNotRepeatedOrCreditedRetroactively()
    {
        DayPhaseClock clock = CanonicalClock();
        RunFlowSnapshot snap = StartDayOne();
        var relay = CreateLitter(runSeed: 7UL, siblingCount: 2, initialWeightKg: 1.5f);
        var feeding = new FarmFeeding(relay);
        TakeControl(relay, 100UL, 1);
        var body1 = MakeBody(1.5);

        // Advance past DayPhase.Feeding into Inspection on Day 1 without feeding.
        long feedingEnd = clock.GetState(0).TicksUntilNextBoundary!.Value;
        snap = DayPhaseDriver.Step(clock, snap, 0, feedingEnd).Snapshot;
        Assert.Equal(DayPhase.Inspection, snap.Phase);

        // Late feeding attempts in Inspection / Cleaning / FreeTime / NightWrite are rejected.
        Assert.Equal(FarmFeedingRejection.NotInFeedingPhase,
            feeding.TryFeedControlledPig(snap, 100UL, 1, body1, "late-ctrl-1").Rejection);
        Assert.Equal(FarmFeedingRejection.NotInFeedingPhase,
            feeding.TryApplyFarmFeeding(snap, "late-farm-1", 1.0f).Rejection);
        Assert.Equal(1.5, body1.Weight, 12);
        Assert.Equal(1.5f, relay.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(1.5f, relay.GetSibling(2)!.WeightKg, 5);
        Assert.False(feeding.HasFarmFedOnDay(1));
        Assert.False(feeding.HasControlledPigFedOnDay(1, 1));

        // Transition through NightWrite to Day 2 Feeding.
        RunFlowSnapshot day2 = AdvanceToNextMorning(clock, snap, feedingEnd);
        Assert.Equal(2, day2.Day);
        Assert.Equal(DayPhase.Feeding, day2.Phase);

        // Feeding on Day 2 credits ONLY Day 2's single portion (Day 1 is not made up).
        Assert.True(feeding.TryFeedControlledPig(day2, 100UL, 1, body1, "day2-ctrl").Accepted);
        Assert.True(feeding.TryApplyFarmFeeding(day2, "day2-farm", 1.0f).Accepted);

        Assert.Equal(2.5, body1.Weight, 12);
        Assert.Equal(2.5f, relay.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(2.2f, relay.GetSibling(2)!.WeightKg, 5);
        Assert.Single(relay.GetSibling(2)!.Skills);
        Assert.False(feeding.HasFarmFedOnDay(1));
        Assert.True(feeding.HasFarmFedOnDay(2));
    }

    [Fact]
    public void NonStageDayStatesAndInvalidArguments_BehaveCorrectly()
    {
        var relay = CreateLitter(runSeed: 5UL, siblingCount: 2, initialWeightKg: 2.0f);
        TakeControl(relay, 100UL, 1);
        var body = MakeBody(2.0);
        var feeding = new FarmFeeding(relay);

        RunFlowSnapshot generation = RunFlow.Start();
        RunFlowSnapshot prologue = RunFlow.Apply(generation, RunFlowInput.LayoutAccepted()).Snapshot;
        RunFlowSnapshot day1 = RunFlow.Apply(prologue, RunFlowInput.PrologueCompleted()).Snapshot;
        RunFlowSnapshot forkVote = RunFlow.Apply(day1, RunFlowInput.ForkZoneGathered()).Snapshot;
        RunFlowSnapshot closed = RunFlow.Apply(day1, RunFlowInput.HostExited()).Snapshot;

        foreach (RunFlowSnapshot nonStageDay in new[] { generation, prologue, forkVote, closed })
        {
            Assert.Equal(FarmFeedingRejection.NotInFeedingPhase,
                feeding.TryFeedControlledPig(nonStageDay, 100UL, 1, body, "ev").Rejection);
            Assert.Equal(FarmFeedingRejection.NotInFeedingPhase,
                feeding.TryApplyFarmFeeding(nonStageDay, "farm-ev").Rejection);
        }

        Assert.Throws<ArgumentNullException>(() => new FarmFeeding(null!));
        Assert.Throws<ArgumentNullException>(() => feeding.TryFeedControlledPig(null!, 100UL, 1, body, "ev"));
        Assert.Throws<ArgumentNullException>(() => feeding.TryFeedControlledPig(day1, 100UL, 1, null!, "ev"));
        Assert.ThrowsAny<ArgumentException>(() => feeding.TryFeedControlledPig(day1, 100UL, 1, body, ""));
        Assert.ThrowsAny<ArgumentException>(() => feeding.TryFeedControlledPig(day1, 100UL, 1, body, "   "));

        Assert.Throws<ArgumentNullException>(() => feeding.TryApplyFarmFeeding(null!, "farm-ev"));
        Assert.ThrowsAny<ArgumentException>(() => feeding.TryApplyFarmFeeding(day1, ""));
        Assert.Throws<ArgumentOutOfRangeException>(() => feeding.TryApplyFarmFeeding(day1, "farm-ev", -0.1f));
        Assert.Throws<ArgumentOutOfRangeException>(() => feeding.TryApplyFarmFeeding(day1, "farm-ev", float.NaN));
        Assert.Throws<ArgumentOutOfRangeException>(() => feeding.TryApplyFarmFeeding(day1, "farm-ev", float.PositiveInfinity));
    }

    [Fact]
    public void ControlledFeedThenDisconnectBeforeFarmFeeding_ExcludesAlreadyFedPig_PreservesOtherNpcGrowth_AndGrowsNextDay()
    {
        DayPhaseClock clock = CanonicalClock();
        RunFlowSnapshot day1 = StartDayOne();
        var relay = CreateLitter(runSeed: 42UL, siblingCount: 3, initialWeightKg: 1.5f);
        var feeding = new FarmFeeding(relay);

        TakeControl(relay, peerId: 100UL, pigId: 1, tick: 0);
        var body1 = MakeBody(1.5, feedGainKg: 1.0);

        // Day 1: Peer 100 feeds Pig 1 (1.5 -> 2.5 kg), then disconnects before farm feeding.
        Assert.True(feeding.TryFeedControlledPig(day1, 100UL, 1, body1, "ctrl-d1-p1").Accepted);
        Assert.True(feeding.HasControlledPigFedOnDay(1, 1));
        Assert.True(relay.DisconnectPlayer(100UL));
        Assert.Equal(0UL, relay.GetSibling(1)!.ControllerPeerId);

        // Day 1 farm feeding must skip Pig 1 while still growing remaining free NPCs (Pig 2 & Pig 3).
        FarmFeedingResult day1Farm = feeding.TryApplyFarmFeeding(day1, "farm-d1", 1.0f);
        Assert.True(day1Farm.Accepted);
        Assert.Equal(2.5f, relay.GetSibling(1)!.WeightKg, 5);
        Assert.Empty(relay.GetSibling(1)!.Skills);
        Assert.Equal(2.2f, relay.GetSibling(2)!.WeightKg, 5);
        Assert.Single(relay.GetSibling(2)!.Skills);
        Assert.Equal(2.2f, relay.GetSibling(3)!.WeightKg, 5);
        Assert.Single(relay.GetSibling(3)!.Skills);

        // Peer 100 reconnects on Day 1: BodyResources and Relay stay synchronized at 2.5 kg.
        JoinResult rejoin = relay.JoinPlayer(100UL, 10);
        Assert.Equal(JoinOutcome.ReconnectedToPrevious, rejoin.Outcome);
        Assert.Equal(1, rejoin.AssignedPigId);
        Assert.Equal(2.5, body1.Weight, 12);
        Assert.Equal((float)body1.Weight, relay.GetSibling(1)!.WeightKg, 5);

        // Day 2: if Pig 1 is disconnected as an NPC before Day 2 farm feeding, it grows normally on Day 2.
        RunFlowSnapshot day2 = AdvanceToNextMorning(clock, day1, 0);
        Assert.True(relay.DisconnectPlayer(100UL));
        Assert.True(feeding.TryApplyFarmFeeding(day2, "farm-d2", 1.0f).Accepted);
        Assert.Equal(3.2f, relay.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(2, relay.GetSibling(1)!.Skills.Count);
        Assert.Equal(2.9f, relay.GetSibling(2)!.WeightKg, 5);
        Assert.Equal(2.9f, relay.GetSibling(3)!.WeightKg, 5);
    }

    [Fact]
    public void FarmFeedingThenJoinSameDay_RejectsControlledFeedForNpcFedOffscreen_WithoutMutatingOrBlockingOtherPigsOrNextDay()
    {
        DayPhaseClock clock = CanonicalClock();
        RunFlowSnapshot day1 = StartDayOne();
        var relay = CreateLitter(runSeed: 42UL, siblingCount: 3, initialWeightKg: 1.5f);
        var feeding = new FarmFeeding(relay);

        // Peer 100 controls Pig 1 (not yet fed); Pig 2 and Pig 3 are free NPCs.
        TakeControl(relay, peerId: 100UL, pigId: 1, tick: 0);
        var body1 = MakeBody(1.5, feedGainKg: 1.0);

        // Day 1 farm feeding runs -> Pig 2 & Pig 3 get +0.7 kg (1.5 -> 2.2) and 1 skill; Pig 1 does not.
        FarmFeedingResult day1Farm = feeding.TryApplyFarmFeeding(day1, "farm-d1", 1.0f);
        Assert.True(day1Farm.Accepted);
        Assert.Equal(1.5f, relay.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(2.2f, relay.GetSibling(2)!.WeightKg, 5);
        Assert.Single(relay.GetSibling(2)!.Skills);

        // Peer 200 joins on Day 1 and selects Pig 2.
        TakeControl(relay, peerId: 200UL, pigId: 2, tick: 5);
        var body2 = MakeBody(relay.GetSibling(2)!.WeightKg, feedGainKg: 1.0);
        ulong body2HashBefore = body2.ComputeStateHash();
        ulong feedingHashBefore = feeding.ComputeStateHash();

        // Peer 200 cannot feed Pig 2 again on Day 1; rejection causes zero mutation and does not consume eventId.
        FarmFeedingResult blockedSameDay = feeding.TryFeedControlledPig(day1, 200UL, 2, body2, "ctrl-p2-reuse-check");
        Assert.False(blockedSameDay.Accepted);
        Assert.Equal(FarmFeedingRejection.AlreadyFedToday, blockedSameDay.Rejection);
        Assert.Equal(0.0, blockedSameDay.AppliedGainKg);
        Assert.Equal(2.2, body2.Weight, 5);
        Assert.Equal(2.2f, relay.GetSibling(2)!.WeightKg, 5);
        Assert.Equal(body2HashBefore, body2.ComputeStateHash());
        Assert.Equal(feedingHashBefore, feeding.ComputeStateHash());

        // Peer 100's Pig 1 was controlled during farm feeding (never fed on Day 1) -> can still eat on Day 1.
        FarmFeedingResult pig1Day1 = feeding.TryFeedControlledPig(day1, 100UL, 1, body1, "ctrl-d1-p1");
        Assert.True(pig1Day1.Accepted);
        Assert.Equal(2.5, body1.Weight, 12);
        Assert.Equal(2.5f, relay.GetSibling(1)!.WeightKg, 5);

        // Day 2: Pig 2 can be fed normally (and rejected Day 1 eventId was not consumed).
        RunFlowSnapshot day2 = AdvanceToNextMorning(clock, day1, 0);
        FarmFeedingResult pig2Day2 = feeding.TryFeedControlledPig(day2, 200UL, 2, body2, "ctrl-p2-reuse-check");
        Assert.True(pig2Day2.Accepted);
        Assert.Equal(3.2, body2.Weight, 5);
        Assert.Equal(3.2f, relay.GetSibling(2)!.WeightKg, 5);
    }

    [Fact]
    public void SameDayFeedingExclusion_IsDeterministicAcrossRuns_AndAllowsFilteredRelayGrowthDirectly()
    {
        (ulong feedingHash, float[] weights, int[] skillCounts) RunScenario(ulong seed)
        {
            var relay = CreateLitter(seed, siblingCount: 4, initialWeightKg: 1.5f);
            var feeding = new FarmFeeding(relay);
            RunFlowSnapshot day1 = StartDayOne();

            TakeControl(relay, 100UL, 1, tick: 0);
            var body1 = MakeBody(1.5);
            Assert.True(feeding.TryFeedControlledPig(day1, 100UL, 1, body1, "d1-p1").Accepted);
            Assert.True(relay.DisconnectPlayer(100UL));

            Assert.True(feeding.TryApplyFarmFeeding(day1, "d1-farm", 1.0f).Accepted);

            TakeControl(relay, 200UL, 2, tick: 10);
            var body2 = MakeBody(relay.GetSibling(2)!.WeightKg);
            Assert.Equal(FarmFeedingRejection.AlreadyFedToday,
                feeding.TryFeedControlledPig(day1, 200UL, 2, body2, "d1-p2").Rejection);

            return (
                feeding.ComputeStateHash(),
                relay.Siblings.Select(s => s.WeightKg).ToArray(),
                relay.Siblings.Select(s => s.Skills.Count).ToArray());
        }

        var a = RunScenario(777UL);
        var b = RunScenario(777UL);
        Assert.Equal(a.feedingHash, b.feedingHash);
        Assert.Equal(a.weights, b.weights);
        Assert.Equal(a.skillCounts, b.skillCounts);
        Assert.Equal(new[] { 2.5f, 2.2f, 2.2f, 2.2f }, a.weights);
        Assert.Equal(new[] { 0, 1, 1, 1 }, a.skillCounts);

        // Direct LitterRelayState compatibility: unfiltered vs filtered ApplyOffscreenGrowthFromPlayerGain.
        var direct = CreateLitter(777UL, siblingCount: 3, initialWeightKg: 1.5f);
        direct.ApplyOffscreenGrowthFromPlayerGain(1.0f, pigId => pigId != 1);
        Assert.Equal(1.5f, direct.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(2.2f, direct.GetSibling(2)!.WeightKg, 5);
        Assert.Equal(2.2f, direct.GetSibling(3)!.WeightKg, 5);
        Assert.Throws<ArgumentOutOfRangeException>(() => direct.ApplyOffscreenGrowthFromPlayerGain(-1f, _ => true));
    }

    [Fact]
    public void DisconnectBeforeFarmFeeding_ThenReconnectSameDay_RejectsSecondFeed_WithoutChangingHasControlledFlag()
    {
        RunFlowSnapshot day1 = StartDayOne();
        var relay = CreateLitter(runSeed: 55UL, siblingCount: 2, initialWeightKg: 1.5f);
        var feeding = new FarmFeeding(relay);

        TakeControl(relay, peerId: 100UL, pigId: 1, tick: 0);
        // Peer 100 disconnects BEFORE feeding Pig 1; Pig 1 grows offscreen during farm feeding.
        Assert.True(relay.DisconnectPlayer(100UL));
        Assert.True(feeding.TryApplyFarmFeeding(day1, "farm-d1", 1.0f).Accepted);

        Assert.False(feeding.HasControlledPigFedOnDay(1, 1));
        Assert.True(feeding.HasOffscreenPigFedOnDay(1, 1));
        Assert.True(feeding.HasPigFedOnDay(1, 1));
        Assert.Equal(2.2f, relay.GetSibling(1)!.WeightKg, 5);

        // Peer 100 reconnects on the same day and tries controlled feeding -> rejected as AlreadyFedToday.
        JoinResult rejoin = relay.JoinPlayer(100UL, 10);
        Assert.Equal(JoinOutcome.ReconnectedToPrevious, rejoin.Outcome);
        Assert.Equal(1, rejoin.AssignedPigId);
        var body1 = MakeBody(relay.GetSibling(1)!.WeightKg);
        ulong hashBefore = body1.ComputeStateHash();

        FarmFeedingResult retry = feeding.TryFeedControlledPig(day1, 100UL, 1, body1, "ctrl-after-offscreen");
        Assert.False(retry.Accepted);
        Assert.Equal(FarmFeedingRejection.AlreadyFedToday, retry.Rejection);
        Assert.Equal(2.2, body1.Weight, 5);
        Assert.Equal(2.2f, relay.GetSibling(1)!.WeightKg, 5);
        Assert.Equal(hashBefore, body1.ComputeStateHash());
    }
}
