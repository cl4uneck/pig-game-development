using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class PhaseEventCommitTests
{
    private const string Stage = "stage1";

    // Short day: feeding 10, inspection 10, freedom 10, cleaning 10 ticks; boundaries at 10, 20, 30, 40.
    private static DayPhaseClock ShortClock() => new DayPhaseClock(10, 10, 10, 10);

    private static DayPhaseClock CanonicalClock() =>
        new DayPhaseClock(90 * SimTick.Hz, 90 * SimTick.Hz, 240 * SimTick.Hz, 90 * SimTick.Hz);

    private static StageEventScheduler Scheduler(ulong seed, params StageEventDefinition[] events)
    {
        var scheduler = new StageEventScheduler(new RngStreams(seed));
        scheduler.RegisterRange(events);
        return scheduler;
    }

    private static StageEventDefinition Guaranteed(string id, params string[] phases) =>
        new StageEventDefinition(id, Stage, phases, selectionMode: StageEventSelectionMode.Guaranteed);

    private static StageEventDefinition Weighted(string id, double weight, params string[] phases) =>
        new StageEventDefinition(id, Stage, phases, weight: weight);

    private static readonly string[] AllEventPhases = { "feeding", "inspection", "free_window", "cleaning" };

    private static IReadOnlyList<StageEventDefinition> WeightedPool() => new[]
    {
        Weighted("stage1.feed_spill", 3.0, AllEventPhases),
        Weighted("stage1.fence_rattle", 2.0, AllEventPhases),
        Weighted("stage1.radio_static", 1.0, AllEventPhases),
        Weighted("stage1.never", 0.0, AllEventPhases),
        new StageEventDefinition("stage1.coop_crowd", Stage, AllEventPhases, minPlayers: 2,
            playModes: StageEventPlayMode.Coop, weight: 4.0),
        new StageEventDefinition("stage1.solo_whisper", Stage, AllEventPhases, maxPlayers: 1,
            playModes: StageEventPlayMode.Solo, weight: 4.0),
    };

    private static string? Id(PhaseEventStart start) => start.Event?.Id;

    [Theory]
    [InlineData(DayPhase.Feeding, "feeding")]
    [InlineData(DayPhase.Inspection, "inspection")]
    [InlineData(DayPhase.Freedom, "free_window")]
    [InlineData(DayPhase.Cleaning, "cleaning")]
    [InlineData(DayPhase.FreeTime, "free_time")]
    public void PhaseId_MapsDayPhasesToEventSchemaIds(DayPhase phase, string expected)
    {
        Assert.Equal(expected, PhaseEventCommit.PhaseId(phase));
    }

    [Fact]
    public void BeginDay_AsksSchedulerWithDayPhaseAndPlayers_AtDayStartTick()
    {
        var conditioned = new StageEventDefinition("stage1.day3_feeding", Stage, new[] { "feeding" },
            selectionMode: StageEventSelectionMode.Guaranteed,
            conditions: new[]
            {
                new StageEventCondition(PhaseEventCommit.DayVariable, StageEventConditionOp.Equal, 3),
                new StageEventCondition(PhaseEventCommit.PlayersVariable, StageEventConditionOp.Equal, 1),
                new StageEventCondition("farm.alert_level", StageEventConditionOp.LessThan, 0.5),
            });
        var scheduler = Scheduler(7, conditioned);
        var commit = new PhaseEventCommit(scheduler, name => name == "farm.alert_level" ? 0.25 : null);

        PhaseEventStart? dayTwo = commit.BeginDay(2, 500, Stage, 1, StageEventPlayMode.Solo);
        Assert.NotNull(dayTwo);
        Assert.False(dayTwo!.Value.Started);

        PhaseEventStart start = commit.BeginDay(3, 1000, Stage, 1, StageEventPlayMode.Solo)!.Value;
        Assert.Equal("stage1.day3_feeding", Id(start));
        Assert.Equal(3, start.Day);
        Assert.Equal(DayPhase.Feeding, start.Phase);
        Assert.Equal("feeding", start.PhaseId);
        Assert.Equal(0, start.DayTick);
        Assert.Equal(1000, start.Tick);
        Assert.True(scheduler.TryGetLastStartTick("stage1.day3_feeding", out long tick));
        Assert.Equal(1000, tick);
        Assert.True(commit.IsCommitted(DayPhase.Feeding));
        Assert.False(commit.IsCommitted(DayPhase.Inspection));
    }

    [Fact]
    public void EveryBoundary_StartsItsEventAtTheExactBoundaryTick_WhenOneStepOvershootsAll()
    {
        var clock = ShortClock();
        var scheduler = Scheduler(1,
            Guaranteed("stage1.a_inspection", "inspection"),
            Guaranteed("stage1.b_freedom", "free_window"),
            Guaranteed("stage1.c_cleaning", "cleaning"));
        var commit = new PhaseEventCommit(scheduler);
        commit.BeginDay(1, 100, Stage, 1, StageEventPlayMode.Solo);

        // One catch-up step from day tick 0 to 45 (absolute 100 -> 145), no player input in between.
        var edges = DayPhaseEdges.Collect(clock, 0, 45);
        var starts = commit.Commit(edges, 45, 145, Stage, 1, StageEventPlayMode.Solo);

        Assert.Equal(new[] { DayPhase.Inspection, DayPhase.Freedom, DayPhase.Cleaning, DayPhase.FreeTime },
            starts.Select(s => s.Phase));
        Assert.Equal(new long[] { 10, 20, 30, 40 }, starts.Select(s => s.DayTick));
        Assert.Equal(new long[] { 110, 120, 130, 140 }, starts.Select(s => s.Tick));
        Assert.Equal(new[] { "stage1.a_inspection", "stage1.b_freedom", "stage1.c_cleaning", null },
            starts.Select(Id));

        Assert.True(scheduler.TryGetLastStartTick("stage1.b_freedom", out long freedomTick));
        Assert.Equal(120, freedomTick);
        Assert.Equal(5, commit.DayLog.Count);
    }

    [Fact]
    public void Selection_FollowsSchedulerSelectionModeAndWeights_ForTheSameContexts()
    {
        var clock = ShortClock();
        var pool = WeightedPool().Concat(new[] { Guaranteed("stage1.zz_cleaning_bell", "cleaning") }).ToArray();

        string[] phaseIds = { "feeding", "inspection", "free_window", "cleaning", "free_time" };
        for (ulong seed = 1; seed <= 20; seed++)
        {
            var scheduler = Scheduler(seed, pool);
            var commit = new PhaseEventCommit(scheduler);
            var oracle = Scheduler(seed, pool);
            var got = new List<string?>();
            var expected = new List<string?>();

            for (int day = 1; day <= 3; day++)
            {
                long dayStart = 1000L * day;
                oracle.OnNewDay();
                for (int b = 0; b < phaseIds.Length; b++)
                {
                    long dayTick = 10L * b;
                    PhaseEventStart start = b == 0
                        ? commit.BeginDay(day, dayStart, Stage, 1, StageEventPlayMode.Solo)!.Value
                        : Assert.Single(commit.Commit(DayPhaseEdges.Collect(clock, dayTick - 10, dayTick), dayTick,
                            dayStart + dayTick, Stage, 1, StageEventPlayMode.Solo));
                    got.Add(Id(start));
                    if (start.Event != null) scheduler.CompleteEvent(start.Event.Id);

                    string? oracleId = oracle.SelectAndStart(new StageEventContext(dayStart + dayTick, Stage,
                        phaseIds[b], 1, StageEventPlayMode.Solo))?.Id;
                    expected.Add(oracleId);
                }
                // Keep oracle events active until night to model sampling without replacement.
                foreach (var definition in pool)
                {
                    oracle.CompleteEvent(definition.Id);
                }
            }

            Assert.Equal(expected, got);
            // Guaranteed beats every weighted candidate at its boundary; weight 0 and coop-only never start in solo.
            Assert.All(got.Where((_, i) => i % 5 == 3), id => Assert.Equal("stage1.zz_cleaning_bell", id));
            Assert.DoesNotContain("stage1.never", got);
            Assert.DoesNotContain("stage1.coop_crowd", got);
        }
    }

    [Fact]
    public void SoloAndCoop_GetEventsForTheirPartySize()
    {
        var clock = ShortClock();
        var pool = new[]
        {
            new StageEventDefinition("stage1.coop_crowd", Stage, new[] { "inspection" }, minPlayers: 2,
                playModes: StageEventPlayMode.Coop, selectionMode: StageEventSelectionMode.Guaranteed),
            new StageEventDefinition("stage1.solo_whisper", Stage, new[] { "inspection" }, maxPlayers: 1,
                playModes: StageEventPlayMode.Solo, selectionMode: StageEventSelectionMode.Guaranteed),
            new StageEventDefinition("stage1.full_house", Stage, new[] { "cleaning" }, minPlayers: 4,
                playModes: StageEventPlayMode.Coop, selectionMode: StageEventSelectionMode.Guaranteed,
                conditions: new[] { new StageEventCondition(PhaseEventCommit.PlayersVariable, StageEventConditionOp.Equal, 4) }),
        };

        var solo = new PhaseEventCommit(Scheduler(3, pool));
        solo.BeginDay(1, 0, Stage, 1, StageEventPlayMode.Solo);
        var soloStarts = solo.Commit(DayPhaseEdges.Collect(clock, 0, 40), 40, 40, Stage, 1, StageEventPlayMode.Solo);
        Assert.Equal("stage1.solo_whisper", Id(soloStarts.Single(s => s.Phase == DayPhase.Inspection)));
        Assert.False(soloStarts.Single(s => s.Phase == DayPhase.Cleaning).Started);

        var coopThree = new PhaseEventCommit(Scheduler(3, pool));
        coopThree.BeginDay(1, 0, Stage, 3, StageEventPlayMode.Coop);
        var threeStarts = coopThree.Commit(DayPhaseEdges.Collect(clock, 0, 40), 40, 40, Stage, 3, StageEventPlayMode.Coop);
        Assert.Equal("stage1.coop_crowd", Id(threeStarts.Single(s => s.Phase == DayPhase.Inspection)));
        Assert.False(threeStarts.Single(s => s.Phase == DayPhase.Cleaning).Started);

        var coopFour = new PhaseEventCommit(Scheduler(3, pool));
        coopFour.BeginDay(1, 0, Stage, 4, StageEventPlayMode.Coop);
        var fourStarts = coopFour.Commit(DayPhaseEdges.Collect(clock, 0, 40), 40, 40, Stage, 4, StageEventPlayMode.Coop);
        Assert.Equal("stage1.full_house", Id(fourStarts.Single(s => s.Phase == DayPhase.Cleaning)));
    }

    [Fact]
    public void MissedBoundary_IsNotRetriedOnLaterTicksOfTheSameDay_EvenWhenTheEventBecomesEligible()
    {
        var clock = ShortClock();
        var scheduler = Scheduler(5, new StageEventDefinition("stage1.coop_crowd", Stage, new[] { "inspection" },
            minPlayers: 2, playModes: StageEventPlayMode.Coop, selectionMode: StageEventSelectionMode.Guaranteed));
        var commit = new PhaseEventCommit(scheduler);
        commit.BeginDay(1, 0, Stage, 1, StageEventPlayMode.Solo);

        // Solo at the inspection boundary: nothing is eligible, the boundary is missed.
        var missed = Assert.Single(commit.Commit(DayPhaseEdges.Collect(clock, 9, 10), 10, 10, Stage, 1,
            StageEventPlayMode.Solo));
        Assert.Equal(DayPhase.Inspection, missed.Phase);
        Assert.False(missed.Started);

        // A guest joins on the next tick; the next steps and a late re-delivery of the boundary start nothing.
        Assert.Empty(commit.Commit(DayPhaseEdges.Collect(clock, 10, 11), 11, 11, Stage, 2, StageEventPlayMode.Coop));
        Assert.Empty(commit.Commit(new[] { new DayPhaseEdge(10, DayPhase.Feeding, DayPhase.Inspection) }, 12, 12,
            Stage, 2, StageEventPlayMode.Coop));
        Assert.Equal(0, scheduler.GetDayCount("stage1.coop_crowd"));

        // The next day the boundary is asked again with the new party.
        commit.BeginDay(2, 100, Stage, 2, StageEventPlayMode.Coop);
        var nextDay = Assert.Single(commit.Commit(DayPhaseEdges.Collect(clock, 0, 10), 10, 110, Stage, 2,
            StageEventPlayMode.Coop));
        Assert.Equal("stage1.coop_crowd", Id(nextDay));
        Assert.Equal(110, nextDay.Tick);
    }

    [Fact]
    public void PlayedEvent_DoesNotRepeatOnTheNextTickOfTheSameDay()
    {
        var clock = ShortClock();
        var scheduler = Scheduler(9,
            Guaranteed("stage1.feed_spill", "inspection"),
            new StageEventDefinition("stage1.alarm", Stage, new[] { "free_window", "cleaning" },
                selectionMode: StageEventSelectionMode.Guaranteed, maxPerDay: 1));
        var commit = new PhaseEventCommit(scheduler);
        commit.BeginDay(1, 0, Stage, 1, StageEventPlayMode.Solo);

        var played = Assert.Single(commit.Commit(DayPhaseEdges.Collect(clock, 0, 10), 10, 10, Stage, 1,
            StageEventPlayMode.Solo));
        Assert.Equal("stage1.feed_spill", Id(played));
        // The event finishes (or players ignore it) right away; the scheduler would pick it again if asked.
        Assert.True(scheduler.CompleteEvent("stage1.feed_spill"));

        for (long t = 10; t < 19; t++)
        {
            Assert.Empty(commit.Commit(DayPhaseEdges.Collect(clock, t, t + 1), t + 1, t + 1, Stage, 1,
                StageEventPlayMode.Solo));
            Assert.Empty(commit.Commit(new[] { new DayPhaseEdge(10, DayPhase.Feeding, DayPhase.Inspection) }, t + 1,
                t + 1, Stage, 1, StageEventPlayMode.Solo));
        }
        Assert.Equal(1, scheduler.GetDayCount("stage1.feed_spill"));

        // An event listed for two phases with maxPerDay 1 plays at the first boundary only.
        var rest = commit.Commit(DayPhaseEdges.Collect(clock, 19, 40), 40, 40, Stage, 1, StageEventPlayMode.Solo);
        Assert.Equal(new[] { "stage1.alarm", null, null }, rest.Select(Id));
        Assert.Equal(1, scheduler.GetDayCount("stage1.alarm"));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void CompletedGuaranteedEvent_IsExcludedBeforeNextPhaseSelection_UntilNewDay(bool withAlternative)
    {
        var clock = ShortClock();
        var alarm = Guaranteed("stage1.alarm", "inspection", "free_window");
        Assert.Null(alarm.MaxPerDay);
        var scheduler = Scheduler(9, alarm);
        if (withAlternative) scheduler.Register(Weighted("stage1.radio", 2, "free_window"));
        var commit = new PhaseEventCommit(scheduler);

        for (int day = 1; day <= 2; day++)
        {
            long start = (day - 1) * 1000L;
            commit.BeginDay(day, start, Stage, 1, StageEventPlayMode.Solo);
            var inspection = Assert.Single(commit.Commit(DayPhaseEdges.Collect(clock, 0, 10), 10, start + 10,
                Stage, 1, StageEventPlayMode.Solo));
            Assert.Equal(alarm.Id, Id(inspection));
            Assert.True(scheduler.CompleteEvent(alarm.Id));

            var freedom = Assert.Single(commit.Commit(DayPhaseEdges.Collect(clock, 10, 20), 20, start + 20,
                Stage, 1, StageEventPlayMode.Solo));
            Assert.Equal(withAlternative ? "stage1.radio" : null, Id(freedom));
            Assert.Equal(1, scheduler.GetDayCount(alarm.Id));
            if (withAlternative) Assert.True(scheduler.CompleteEvent("stage1.radio"));
        }
    }

    [Fact]
    public void RepeatedBoundary_DoesNotAskTheSchedulerOrConsumeRandomness()
    {
        var clock = ShortClock();
        var withRepeats = new PhaseEventCommit(Scheduler(11, WeightedPool().ToArray()));
        var clean = new PhaseEventCommit(Scheduler(11, WeightedPool().ToArray()));

        Assert.Equal(Id(clean.BeginDay(1, 0, Stage, 2, StageEventPlayMode.Coop)!.Value),
            Id(withRepeats.BeginDay(1, 0, Stage, 2, StageEventPlayMode.Coop)!.Value));
        // Repeating BeginDay for the open day at the same tick is a no-op.
        Assert.Null(withRepeats.BeginDay(1, 0, Stage, 2, StageEventPlayMode.Coop));

        var first = withRepeats.Commit(DayPhaseEdges.Collect(clock, 0, 25), 25, 25, Stage, 2, StageEventPlayMode.Coop);
        Assert.Empty(withRepeats.Commit(DayPhaseEdges.Collect(clock, 0, 25), 25, 25, Stage, 2, StageEventPlayMode.Coop));
        var last = withRepeats.Commit(DayPhaseEdges.Collect(clock, 15, 40), 40, 40, Stage, 2, StageEventPlayMode.Coop);

        var expected = clean.Commit(DayPhaseEdges.Collect(clock, 0, 40), 40, 40, Stage, 2, StageEventPlayMode.Coop);
        Assert.Equal(expected, first.Concat(last));
        Assert.Equal(clean.DayLog, withRepeats.DayLog);
    }

    [Fact]
    public void NewDay_ResetsTheLedgerAndPerDayLimits()
    {
        var clock = ShortClock();
        var scheduler = Scheduler(13, new StageEventDefinition("stage1.daily", Stage, new[] { "inspection" },
            selectionMode: StageEventSelectionMode.Guaranteed, maxPerDay: 1));
        var commit = new PhaseEventCommit(scheduler);

        for (int day = 1; day <= 3; day++)
        {
            long dayStart = 100L * day;
            commit.BeginDay(day, dayStart, Stage, 1, StageEventPlayMode.Solo);
            Assert.False(commit.IsCommitted(DayPhase.Inspection));
            var start = Assert.Single(commit.Commit(DayPhaseEdges.Collect(clock, 0, 10), 10, dayStart + 10, Stage, 1,
                StageEventPlayMode.Solo));
            Assert.Equal("stage1.daily", Id(start));
            Assert.Equal(day, start.Day);
            scheduler.CompleteEvent("stage1.daily");
        }
        Assert.Equal(3, scheduler.GetRunCount("stage1.daily"));

        // A new litter restarts the day number at a later tick: that is a new day, not a repeat.
        commit.BeginDay(1, 900, Stage, 1, StageEventPlayMode.Solo);
        Assert.Equal("stage1.daily", Id(Assert.Single(commit.Commit(DayPhaseEdges.Collect(clock, 0, 10), 10, 910,
            Stage, 1, StageEventPlayMode.Solo))));
    }

    [Fact]
    public void HostDayClock_StartsEventsAtBoundariesWithoutPlayerActions_AndPauseDelaysOnlyTheClock()
    {
        var hostClock = new HostDayClock(ShortClock(), new SimTick(start: 50));
        Assert.True(hostClock.Apply(RunFlowInput.LayoutAccepted()).Accepted);
        Assert.True(hostClock.Apply(RunFlowInput.PrologueCompleted()).Accepted);

        var scheduler = Scheduler(17, Guaranteed("stage1.inspection_call", "inspection"));
        var commit = new PhaseEventCommit(scheduler);
        commit.BeginDay(hostClock.Flow.Day, hostClock.TotalTicks, Stage, 1, StageEventPlayMode.Solo);

        var starts = new List<PhaseEventStart>();
        starts.AddRange(commit.Commit(hostClock.Step(PlayMode.Solo, overlayOpen: false, ticks: 7), Stage, 1,
            StageEventPlayMode.Solo));
        // Solo pause: no ticks, no boundaries, no events.
        var paused = hostClock.Step(PlayMode.Solo, overlayOpen: true, ticks: 30);
        Assert.Equal(0, paused.AdvancedTicks);
        Assert.Empty(commit.Commit(paused, Stage, 1, StageEventPlayMode.Solo));
        starts.AddRange(commit.Commit(hostClock.Step(PlayMode.Solo, overlayOpen: false, ticks: 6), Stage, 1,
            StageEventPlayMode.Solo));

        var call = Assert.Single(starts);
        Assert.Equal("stage1.inspection_call", Id(call));
        Assert.Equal(10, call.DayTick);
        Assert.Equal(60, call.Tick);
        Assert.Equal(63, hostClock.TotalTicks);

        // A step reported for another day is refused until the host opens that day.
        var other = new PhaseEventCommit(Scheduler(17));
        other.BeginDay(5, 0, Stage, 1, StageEventPlayMode.Solo);
        var hostTwo = new HostDayClock(ShortClock());
        hostTwo.Apply(RunFlowInput.LayoutAccepted());
        hostTwo.Apply(RunFlowInput.PrologueCompleted());
        var stepTwo = hostTwo.Step(PlayMode.Solo, overlayOpen: false, ticks: 15);
        Assert.Throws<InvalidOperationException>(() => other.Commit(stepTwo, Stage, 1, StageEventPlayMode.Solo));
    }

    [Theory]
    [InlineData(1, StageEventPlayMode.Solo)]
    [InlineData(2, StageEventPlayMode.Coop)]
    [InlineData(4, StageEventPlayMode.Coop)]
    public void FullRun_IsDeterministicForTheSameSeedAndInput(int players, StageEventPlayMode mode)
    {
        static List<string> Run(ulong seed, int players, StageEventPlayMode mode)
        {
            var clockMode = mode == StageEventPlayMode.Coop ? PlayMode.OnlineHost : PlayMode.Solo;
            var hostClock = new HostDayClock(CanonicalClock(), new SimTick(start: 12));
            hostClock.Apply(RunFlowInput.LayoutAccepted());
            hostClock.Apply(RunFlowInput.PrologueCompleted());
            var scheduler = Scheduler(seed, WeightedPool().ToArray());
            var commit = new PhaseEventCommit(scheduler);
            var log = new List<string>();

            for (int day = 1; day <= 4; day++)
            {
                PhaseEventStart feeding = commit.BeginDay(hostClock.Flow.Day, hostClock.TotalTicks, Stage, players, mode)!.Value;
                log.Add(feeding.ToString());
                if (feeding.Event != null) scheduler.CompleteEvent(feeding.Event.Id);
                // Uneven steps, a repeated step result, and an overlay that pauses only solo.
                var stepSizes = new long[] { 1, 2699, 1, 900, 2000, 3600, 7199, 1, 2700, 2700, 500 };
                foreach (long size in stepSizes)
                {
                    bool overlayOpen = size == 900 && day % 2 == 0;
                    var step = hostClock.Step(clockMode, overlayOpen, ticks: size);
                    Assert.Equal(overlayOpen && mode == StageEventPlayMode.Solo ? 0 : size, step.AdvancedTicks);
                    foreach (var s in commit.Commit(step, Stage, players, mode))
                    {
                        log.Add(s.ToString());
                        if (s.Event != null) scheduler.CompleteEvent(s.Event.Id);
                    }
                    Assert.Empty(commit.Commit(step, Stage, players, mode));
                }

                Assert.True(hostClock.CanSleep);
                Assert.True(hostClock.Apply(RunFlowInput.SleepAccepted()).Accepted);
                Assert.True(hostClock.Apply(RunFlowInput.SaveWritten()).Accepted);
            }

            return log;
        }

        var first = Run(21, players, mode);
        var second = Run(21, players, mode);
        Assert.Equal(first, second);
        Assert.Equal(4 * 5, first.Count);
        Assert.Contains(first, line => !line.EndsWith("none", StringComparison.Ordinal));
        Assert.DoesNotContain(first, line => line.Contains("stage1.never", StringComparison.Ordinal));
        string excluded = mode == StageEventPlayMode.Solo ? "stage1.coop_crowd" : "stage1.solo_whisper";
        Assert.DoesNotContain(first, line => line.Contains(excluded, StringComparison.Ordinal));
    }

    [Theory]
    [InlineData(-1)]
    [InlineData(5)]
    public void InvalidDestination_RejectsTheWholeStepBeforeSelection(int destination)
    {
        var rng = new Pcg32(23, 1);
        var scheduler = new StageEventScheduler(rng);
        scheduler.Register(Weighted("stage1.call", 1, "inspection"));
        var commit = new PhaseEventCommit(scheduler);
        commit.BeginDay(1, 0, Stage, 1, StageEventPlayMode.Solo);
        ulong before = rng.State;
        var inspection = new DayPhaseEdge(10, DayPhase.Feeding, DayPhase.Inspection);
        var invalid = new DayPhaseEdge(20, DayPhase.Inspection, (DayPhase)destination);

        Assert.Throws<ArgumentOutOfRangeException>("edges", () =>
            commit.Commit(new[] { inspection, invalid }, 20, 20, Stage, 1, StageEventPlayMode.Solo));
        Assert.Single(commit.DayLog);
        Assert.False(commit.IsCommitted(DayPhase.Inspection));
        Assert.Equal(0, scheduler.GetDayCount("stage1.call"));
        Assert.Equal(before, rng.State);

        var retry = commit.Commit(DayPhaseEdges.Collect(ShortClock(), 0, 20), 20, 20, Stage, 1, StageEventPlayMode.Solo);
        Assert.Equal(new string?[] { "stage1.call", null }, retry.Select(Id));
    }

    [Fact]
    public void InvalidInput_IsRejectedWithoutTouchingTheLedger()
    {
        var clock = ShortClock();
        var scheduler = Scheduler(23, Guaranteed("stage1.call", "inspection"));
        var commit = new PhaseEventCommit(scheduler);

        Assert.Throws<ArgumentNullException>(() => new PhaseEventCommit(null!));
        Assert.Throws<InvalidOperationException>(() =>
            commit.Commit(DayPhaseEdges.Collect(clock, 0, 10), 10, 10, Stage, 1, StageEventPlayMode.Solo));
        Assert.Empty(commit.Commit(Array.Empty<DayPhaseEdge>(), 0, 0, Stage, 1, StageEventPlayMode.Solo));
        Assert.Throws<ArgumentOutOfRangeException>(() => commit.BeginDay(0, 0, Stage, 1, StageEventPlayMode.Solo));
        Assert.Throws<ArgumentOutOfRangeException>(() => commit.BeginDay(1, -1, Stage, 1, StageEventPlayMode.Solo));
        Assert.Throws<ArgumentOutOfRangeException>(() => commit.BeginDay(1, 0, Stage, 1, StageEventPlayMode.Both));
        Assert.Throws<ArgumentException>(() => commit.BeginDay(1, 0, "", 1, StageEventPlayMode.Solo));
        Assert.Equal(0, commit.Day);

        commit.BeginDay(1, 0, Stage, 1, StageEventPlayMode.Solo);
        var inspection = new DayPhaseEdge(10, DayPhase.Feeding, DayPhase.Inspection);
        var freedom = new DayPhaseEdge(20, DayPhase.Inspection, DayPhase.Freedom);

        // An edge past the step end, or out of order, rejects the whole step before any boundary is committed.
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            commit.Commit(new[] { inspection, freedom }, 15, 15, Stage, 1, StageEventPlayMode.Solo));
        Assert.Throws<ArgumentException>(() =>
            commit.Commit(new[] { freedom, inspection }, 25, 25, Stage, 1, StageEventPlayMode.Solo));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            commit.Commit(new[] { inspection }, 10, 5, Stage, 1, StageEventPlayMode.Solo));
        Assert.False(commit.IsCommitted(DayPhase.Inspection));
        Assert.Equal(0, scheduler.GetDayCount("stage1.call"));

        Assert.Equal("stage1.call", Id(Assert.Single(commit.Commit(new[] { inspection }, 10, 10, Stage, 1,
            StageEventPlayMode.Solo))));
    }
}
