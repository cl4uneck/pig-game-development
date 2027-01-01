using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class StageEventSchedulerTests
{
    private static StageEventScheduler CreateScheduler(ulong seed = 42UL) =>
        new StageEventScheduler(new RngStreams(seed));

    private static StageEventContext MakeContext(
        long tick = 0,
        string stage = "stage1",
        string phase = "feeding",
        int playerCount = 1,
        StageEventPlayMode playMode = StageEventPlayMode.Solo,
        IReadOnlyDictionary<string, object?>? variables = null) =>
        new StageEventContext(tick, stage, phase, playerCount, playMode, variables);

    [Fact]
    public void Guaranteed_HasPriorityOverWeighted_AndPicksLexicographicallyFirstByOrdinal()
    {
        var scheduler = CreateScheduler();
        // Register out of lexicographical order to verify Ordinal sorting.
        scheduler.RegisterRange(new[]
        {
            new StageEventDefinition("stage1.aaa_weighted", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Weighted, weight: 100.0),
            new StageEventDefinition("stage1.z_guaranteed", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Guaranteed),
            new StageEventDefinition("stage1.B_guaranteed", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Guaranteed),
            new StageEventDefinition("stage1.a_guaranteed", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Guaranteed)
        });

        // In ASCII/Ordinal, 'B' (66) < 'a' (97) < 'z' (122).
        var first = scheduler.SelectAndStart(MakeContext(tick: 1));
        Assert.NotNull(first);
        Assert.Equal("stage1.B_guaranteed", first!.Id);

        scheduler.CompleteEvent(first.Id);
        // Mark first as exhausted by maxPerRun or test next eligible guaranteed:
        // Since B_guaranteed has no maxPerRun, let's verify with maxPerRun: 1 in a dedicated scenario.
    }

    [Fact]
    public void Guaranteed_ExhaustedFirst_FallsThroughToNextOrdinalThenWeighted()
    {
        var scheduler = CreateScheduler();
        scheduler.RegisterRange(new[]
        {
            new StageEventDefinition("stage1.weighted", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Weighted, weight: 1.0, maxPerRun: 1),
            new StageEventDefinition("stage1.g2", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Guaranteed, maxPerRun: 1),
            new StageEventDefinition("stage1.g1", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Guaranteed, maxPerRun: 1)
        });

        var s1 = scheduler.SelectAndStart(MakeContext(tick: 1));
        Assert.Equal("stage1.g1", s1?.Id);
        scheduler.CompleteEvent(s1!.Id);

        var s2 = scheduler.SelectAndStart(MakeContext(tick: 2));
        Assert.Equal("stage1.g2", s2?.Id);
        scheduler.CompleteEvent(s2!.Id);

        var s3 = scheduler.SelectAndStart(MakeContext(tick: 3));
        Assert.Equal("stage1.weighted", s3?.Id);
    }

    [Fact]
    public void Weighted_ZeroWeightIsExcluded_AndAllZeroReturnsNull()
    {
        var scheduler = CreateScheduler();
        scheduler.Register(new StageEventDefinition(
            "stage1.zero", "stage1", new[] { "feeding" },
            selectionMode: StageEventSelectionMode.Weighted, weight: 0.0));

        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 1)));

        scheduler.Register(new StageEventDefinition(
            "stage1.nonzero", "stage1", new[] { "feeding" },
            selectionMode: StageEventSelectionMode.Weighted, weight: 2.5));

        var selected = scheduler.SelectAndStart(MakeContext(tick: 2));
        Assert.NotNull(selected);
        Assert.Equal("stage1.nonzero", selected!.Id);
    }

    [Fact]
    public void Weighted_DistributionMatchesWeights_AndIsDeterministic()
    {
        var countsA = RunWeightedSample(seed: 12345UL, reverseRegistration: false);
        var countsB = RunWeightedSample(seed: 12345UL, reverseRegistration: true);

        Assert.Equal(countsA["stage1.heavy"], countsB["stage1.heavy"]);
        Assert.Equal(countsA["stage1.light"], countsB["stage1.light"]);
        Assert.True(countsA["stage1.heavy"] > countsA["stage1.light"] * 2);
    }

    private static Dictionary<string, int> RunWeightedSample(ulong seed, bool reverseRegistration)
    {
        var scheduler = CreateScheduler(seed);
        var defs = new[]
        {
            new StageEventDefinition("stage1.heavy", "stage1", new[] { "feeding" }, weight: 3.0),
            new StageEventDefinition("stage1.light", "stage1", new[] { "feeding" }, weight: 1.0)
        };
        if (reverseRegistration) Array.Reverse(defs);
        scheduler.RegisterRange(defs);

        var counts = new Dictionary<string, int>(StringComparer.Ordinal)
        {
            ["stage1.heavy"] = 0,
            ["stage1.light"] = 0
        };

        for (int tick = 1; tick <= 200; tick++)
        {
            var picked = scheduler.SelectAndStart(MakeContext(tick: tick));
            Assert.NotNull(picked);
            counts[picked!.Id]++;
            scheduler.CompleteEvent(picked.Id);
        }

        return counts;
    }

    [Fact]
    public void Limits_ResetIndependently_DayVsStageVsRun()
    {
        var scheduler = CreateScheduler();
        scheduler.Register(new StageEventDefinition(
            "stage1.limited", "stage1", new[] { "feeding" },
            maxPerDay: 1, maxPerStage: 2, maxPerRun: 3));

        // Day 1, Stage 1: fires once (day=1/1, stage=1/2, run=1/3).
        var e1 = scheduler.SelectAndStart(MakeContext(tick: 10));
        Assert.NotNull(e1);
        scheduler.CompleteEvent(e1!.Id);

        // Same day: blocked by maxPerDay.
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 11)));

        // OnStageChanged must NOT reset maxPerDay.
        scheduler.OnStageChanged();
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 12)));

        // OnNewDay resets maxPerDay; stageCount was cleared by OnStageChanged above, so fires again (day=1/1, stage=1/2, run=2/3).
        scheduler.OnNewDay();
        var e2 = scheduler.SelectAndStart(MakeContext(tick: 13));
        Assert.NotNull(e2);
        scheduler.CompleteEvent(e2!.Id);

        // Next day without stage change: day=0/1, stage=1/2, run=2/3 -> fires 3rd time (run=3/3).
        scheduler.OnNewDay();
        var e3 = scheduler.SelectAndStart(MakeContext(tick: 14));
        Assert.NotNull(e3);
        scheduler.CompleteEvent(e3!.Id);

        // Even after OnNewDay and OnStageChanged, maxPerRun=3 still blocks.
        scheduler.OnNewDay();
        scheduler.OnStageChanged();
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 15)));
        Assert.Equal(3, scheduler.GetRunCount("stage1.limited"));

        // OnNewRun resets everything.
        scheduler.OnNewRun();
        Assert.NotNull(scheduler.SelectAndStart(MakeContext(tick: 16)));
    }

    [Fact]
    public void StageLimit_BlockedUntilOnStageChanged_NotResetByOnNewDay()
    {
        var scheduler = CreateScheduler();
        scheduler.Register(new StageEventDefinition(
            "stage1.stage_capped", "stage1", new[] { "feeding" },
            maxPerDay: 5, maxPerStage: 1, maxPerRun: 5));

        var e1 = scheduler.SelectAndStart(MakeContext(tick: 1));
        Assert.NotNull(e1);
        scheduler.CompleteEvent(e1!.Id);

        // OnNewDay does NOT reset maxPerStage.
        scheduler.OnNewDay();
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 2)));

        // OnStageChanged resets maxPerStage.
        scheduler.OnStageChanged();
        Assert.NotNull(scheduler.SelectAndStart(MakeContext(tick: 3)));
    }

    [Fact]
    public void SameTick_BlocksSecondStart_EvenAfterCompletion()
    {
        var scheduler = CreateScheduler();
        scheduler.RegisterRange(new[]
        {
            new StageEventDefinition("stage1.first", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Guaranteed, maxPerRun: 1),
            new StageEventDefinition("stage1.second", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Guaranteed, maxPerRun: 1)
        });

        var first = scheduler.SelectAndStart(MakeContext(tick: 50));
        Assert.Equal("stage1.first", first?.Id);
        scheduler.CompleteEvent(first!.Id);

        // Same tick 50 must still be blocked.
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 50)));

        // Next tick 51 is allowed.
        var second = scheduler.SelectAndStart(MakeContext(tick: 51));
        Assert.Equal("stage1.second", second?.Id);
    }

    [Fact]
    public void ExclusiveGroup_BlocksOtherEventsInSameGroupUntilCompleted()
    {
        var scheduler = CreateScheduler();
        scheduler.RegisterRange(new[]
        {
            new StageEventDefinition("stage1.group_a1", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Guaranteed, exclusiveGroup: "group.alpha", maxPerRun: 1),
            new StageEventDefinition("stage1.group_a2", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Guaranteed, exclusiveGroup: "group.alpha", maxPerRun: 1),
            new StageEventDefinition("stage1.other", "stage1", new[] { "feeding" },
                selectionMode: StageEventSelectionMode.Weighted, exclusiveGroup: "group.beta", weight: 1.0, maxPerRun: 1)
        });

        var a1 = scheduler.SelectAndStart(MakeContext(tick: 1));
        Assert.Equal("stage1.group_a1", a1?.Id);
        Assert.True(scheduler.IsEventActive("stage1.group_a1"));
        Assert.True(scheduler.IsGroupActive("group.alpha"));

        // group_a2 is blocked by group.alpha, so other (group.beta) is picked on tick 2.
        var other = scheduler.SelectAndStart(MakeContext(tick: 2));
        Assert.Equal("stage1.other", other?.Id);

        // Complete a1 -> group.alpha becomes free.
        Assert.True(scheduler.CompleteEvent("stage1.group_a1"));
        Assert.False(scheduler.IsGroupActive("group.alpha"));

        var a2 = scheduler.SelectAndStart(MakeContext(tick: 3));
        Assert.Equal("stage1.group_a2", a2?.Id);
    }

    [Fact]
    public void Cooldown_EnforcesExactTickBoundary()
    {
        var scheduler = CreateScheduler();
        scheduler.Register(new StageEventDefinition(
            "stage1.cd", "stage1", new[] { "feeding" }, cooldownTicks: 10));

        var e1 = scheduler.SelectAndStart(MakeContext(tick: 100));
        Assert.NotNull(e1);
        scheduler.CompleteEvent(e1!.Id);

        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 109)));
        var e2 = scheduler.SelectAndStart(MakeContext(tick: 110));
        Assert.NotNull(e2);
    }

    [Fact]
    public void Filtering_StagePhasePlayersPlayModeAndConditions()
    {
        var scheduler = CreateScheduler();
        scheduler.Register(new StageEventDefinition(
            "stage1.coop_alert",
            "stage1",
            new[] { "inspection", "cleaning" },
            minPlayers: 2,
            maxPlayers: 4,
            playModes: StageEventPlayMode.Coop,
            conditions: new[]
            {
                new StageEventCondition("run.day", StageEventConditionOp.GreaterOrEqual, 2),
                new StageEventCondition("run.day", StageEventConditionOp.LessThan, 10),
                new StageEventCondition("farm.alert_level", StageEventConditionOp.GreaterThan, 0.25),
                new StageEventCondition("farm.alert_level", StageEventConditionOp.LessOrEqual, 0.75),
                new StageEventCondition("player.trait", StageEventConditionOp.Equal, "trait.noisy"),
                new StageEventCondition("player.role", StageEventConditionOp.NotEqual, "scout")
            }));

        var validVars = new Dictionary<string, object?>
        {
            ["run.day"] = 3,
            ["farm.alert_level"] = 0.75,
            ["player.trait"] = "trait.noisy",
            ["player.role"] = "forager"
        };

        // Wrong stage
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 1, stage: "stage2", phase: "inspection",
            playerCount: 2, playMode: StageEventPlayMode.Coop, variables: validVars)));

        // Wrong phase
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 2, stage: "stage1", phase: "feeding",
            playerCount: 2, playMode: StageEventPlayMode.Coop, variables: validVars)));

        // Too few players
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 3, stage: "stage1", phase: "inspection",
            playerCount: 1, playMode: StageEventPlayMode.Coop, variables: validVars)));

        // Wrong play mode
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 4, stage: "stage1", phase: "inspection",
            playerCount: 2, playMode: StageEventPlayMode.Solo, variables: validVars)));

        // Failing condition (farm.alert_level > 0.75)
        var highAlertVars = new Dictionary<string, object?>(validVars) { ["farm.alert_level"] = 0.8 };
        Assert.Null(scheduler.SelectAndStart(MakeContext(tick: 5, stage: "stage1", phase: "inspection",
            playerCount: 2, playMode: StageEventPlayMode.Coop, variables: highAlertVars)));

        // All match
        var matched = scheduler.SelectAndStart(MakeContext(tick: 6, stage: "stage1", phase: "cleaning",
            playerCount: 4, playMode: StageEventPlayMode.Coop, variables: validVars));
        Assert.NotNull(matched);
        Assert.Equal("stage1.coop_alert", matched!.Id);
    }

    [Fact]
    public void ParseOperator_SupportsAllSchemaOperators()
    {
        Assert.Equal(StageEventConditionOp.LessThan, StageEventCondition.ParseOperator("<"));
        Assert.Equal(StageEventConditionOp.LessOrEqual, StageEventCondition.ParseOperator("<="));
        Assert.Equal(StageEventConditionOp.Equal, StageEventCondition.ParseOperator("=="));
        Assert.Equal(StageEventConditionOp.NotEqual, StageEventCondition.ParseOperator("!="));
        Assert.Equal(StageEventConditionOp.GreaterOrEqual, StageEventCondition.ParseOperator(">="));
        Assert.Equal(StageEventConditionOp.GreaterThan, StageEventCondition.ParseOperator(">"));
        Assert.Throws<ArgumentException>(() => StageEventCondition.ParseOperator("~="));
    }

    [Fact]
    public void Weighted_HugeWeightsOverflowingDouble_DoNotCollapseToLastCandidate()
    {
        var selectedCounts = new Dictionary<string, int>(StringComparer.Ordinal)
        {
            ["stage1.first"] = 0,
            ["stage1.second"] = 0,
            ["stage1.last"] = 0
        };

        for (ulong seed = 1; seed <= 128; seed++)
        {
            var scheduler = CreateScheduler(seed);
            scheduler.RegisterRange(new[]
            {
                new StageEventDefinition("stage1.first", "stage1", new[] { "feeding" },
                    selectionMode: StageEventSelectionMode.Weighted, weight: double.MaxValue * 0.5),
                new StageEventDefinition("stage1.second", "stage1", new[] { "feeding" },
                    selectionMode: StageEventSelectionMode.Weighted, weight: double.MaxValue * 0.5),
                new StageEventDefinition("stage1.last", "stage1", new[] { "feeding" },
                    selectionMode: StageEventSelectionMode.Weighted, weight: double.MaxValue * 0.5)
            });

            var selected = scheduler.SelectAndStart(MakeContext(tick: 1));
            Assert.NotNull(selected);
            selectedCounts[selected!.Id]++;
        }

        Assert.True(selectedCounts["stage1.first"] > 10, $"first count = {selectedCounts["stage1.first"]}");
        Assert.True(selectedCounts["stage1.second"] > 10, $"second count = {selectedCounts["stage1.second"]}");
        Assert.True(selectedCounts["stage1.last"] > 10, $"last count = {selectedCounts["stage1.last"]}");
    }
}
