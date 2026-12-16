using System;
using Xunit;

namespace Sim.Core.Tests;

public class WorkerDutyScheduleTests
{
    private static WorkerDutySchedule CreateSchedule(DayPhaseClock? clock = null) =>
        new WorkerDutySchedule(clock ?? new DayPhaseClock(2700, 2700, 7200, 2700),
            "feed", "inspect", "patrol", "clean", "idle");

    [Theory]
    [InlineData(0L, "feed")]
    [InlineData(2699L, "feed")]
    [InlineData(2700L, "inspect")]
    [InlineData(2701L, "inspect")]
    [InlineData(5399L, "inspect")]
    [InlineData(5400L, "patrol")]
    [InlineData(5401L, "patrol")]
    [InlineData(12599L, "patrol")]
    [InlineData(12600L, "clean")]
    [InlineData(12601L, "clean")]
    [InlineData(15299L, "clean")]
    [InlineData(15300L, "idle")]
    [InlineData(15301L, "idle")]
    [InlineData(long.MaxValue, "idle")]
    public void GetGoal_UsesCurrentPhaseBeforeAtAndAfterBoundaries(long tick, string expected)
    {
        var schedule = CreateSchedule();
        Assert.Equal(expected, schedule.GetGoal(tick));
        Assert.Equal(expected, schedule.GetGoal(tick));
        Assert.Equal(expected, CreateSchedule().GetGoal(tick));
    }

    [Fact]
    public void GetGoal_UnfinishedDutyAndDistractionDoNotQueueMissedDuties()
    {
        var schedule = CreateSchedule();
        Assert.Equal("feed", schedule.GetGoal(2699)); // Feeding remains unfinished.
        Assert.Equal("inspect", schedule.GetGoal(2700));
        // Worker is distracted throughout the rest of inspection and freedom.
        Assert.Equal("clean", schedule.GetGoal(12605));
        Assert.Equal("clean", schedule.GetGoal(15299));
        Assert.Equal("idle", schedule.GetGoal(15300));
        Assert.Equal("idle", schedule.GetGoal(long.MaxValue));
    }

    [Fact]
    public void GetGoal_UsesSuppliedClockAndCallerGoalIdentifiers()
    {
        var schedule = new WorkerDutySchedule(new DayPhaseClock(1, 2, 3, 4),
            "barn-a", "barn-b", "yard", "sink", "rest");
        Assert.Equal("barn-a", schedule.GetGoal(0));
        Assert.Equal("barn-b", schedule.GetGoal(1));
        Assert.Equal("yard", schedule.GetGoal(3));
        Assert.Equal("sink", schedule.GetGoal(6));
        Assert.Equal("rest", schedule.GetGoal(10));
        // A new day is represented by caller resetting elapsed ticks.
        Assert.Equal("barn-a", schedule.GetGoal(0));
    }

    [Fact]
    public void GetGoal_RejectsNegativeElapsedTicks() =>
        Assert.Throws<ArgumentOutOfRangeException>("elapsedTicks", () => CreateSchedule().GetGoal(-1));

    [Fact]
    public void Constructor_RejectsMissingClock() =>
        Assert.Throws<ArgumentNullException>("clock",
            () => new WorkerDutySchedule(null!, "a", "b", "c", "d", "e"));

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData(" ")]
    public void Constructor_RejectsMissingGoalForEveryPhase(string? goal)
    {
        var clock = new DayPhaseClock(1, 1, 1, 1);
        Assert.Throws<ArgumentException>("feedingGoalId", () => new WorkerDutySchedule(clock, goal!, "b", "c", "d", "e"));
        Assert.Throws<ArgumentException>("inspectionGoalId", () => new WorkerDutySchedule(clock, "a", goal!, "c", "d", "e"));
        Assert.Throws<ArgumentException>("freedomGoalId", () => new WorkerDutySchedule(clock, "a", "b", goal!, "d", "e"));
        Assert.Throws<ArgumentException>("cleaningGoalId", () => new WorkerDutySchedule(clock, "a", "b", "c", goal!, "e"));
        Assert.Throws<ArgumentException>("freeTimeGoalId", () => new WorkerDutySchedule(clock, "a", "b", "c", "d", goal!));
    }
}
