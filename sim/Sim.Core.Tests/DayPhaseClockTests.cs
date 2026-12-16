using System;
using Xunit;

namespace Sim.Core.Tests;

public class DayPhaseClockTests
{
    private static DayPhaseClock CreateCanonicalClock() =>
        new DayPhaseClock(90 * SimTick.Hz, 90 * SimTick.Hz, 240 * SimTick.Hz, 90 * SimTick.Hz);

    [Theory]
    [InlineData(0L, DayPhase.Feeding, 2700L, false)]
    [InlineData(2699L, DayPhase.Feeding, 1L, false)]
    [InlineData(2700L, DayPhase.Inspection, 2700L, false)]
    [InlineData(5399L, DayPhase.Inspection, 1L, false)]
    [InlineData(5400L, DayPhase.Freedom, 7200L, false)]
    [InlineData(12599L, DayPhase.Freedom, 1L, false)]
    [InlineData(12600L, DayPhase.Cleaning, 2700L, false)]
    [InlineData(15299L, DayPhase.Cleaning, 1L, false)]
    [InlineData(15300L, DayPhase.FreeTime, null, true)]
    [InlineData(15301L, DayPhase.FreeTime, null, true)]
    [InlineData(long.MaxValue, DayPhase.FreeTime, null, true)]
    public void GetState_UsesExactCanonicalBoundariesAt30Hz(
        long elapsedTicks, DayPhase phase, long? ticksUntilNextBoundary, bool canSleep)
    {
        var state = CreateCanonicalClock().GetState(elapsedTicks);

        Assert.Equal(phase, state.Phase);
        Assert.Equal(ticksUntilNextBoundary, state.TicksUntilNextBoundary);
        Assert.Equal(canSleep, state.CanSleep);
    }

    [Fact]
    public void GetState_UsesTheFinalTickOfAJumpAndIsIndependentOfQueryHistory()
    {
        var schedule = CreateCanonicalClock();
        var clock = new SimTick();
        var beforeJump = schedule.GetState(clock.Current);

        var jumpedClock = new SimTick(start: 12605);
        var afterJump = schedule.GetState(jumpedClock.Current);

        Assert.Equal(DayPhase.Cleaning, afterJump.Phase);
        Assert.Equal<long?>(2695, afterJump.TicksUntilNextBoundary);
        Assert.Equal(afterJump, schedule.GetState(jumpedClock.Current));
        Assert.Equal(afterJump, CreateCanonicalClock().GetState(jumpedClock.Current));
        Assert.Equal(beforeJump, schedule.GetState(clock.Current));
    }

    [Theory]
    [InlineData(0, 1, 1, 1, "feedingTicks")]
    [InlineData(1, -1, 1, 1, "inspectionTicks")]
    [InlineData(1, 1, 0, 1, "freedomTicks")]
    [InlineData(1, 1, 1, -1, "cleaningTicks")]
    public void Constructor_RejectsNonPositiveDurations(
        int feedingTicks, int inspectionTicks, int freedomTicks, int cleaningTicks, string parameter)
    {
        Assert.Throws<ArgumentOutOfRangeException>(parameter,
            () => new DayPhaseClock(feedingTicks, inspectionTicks, freedomTicks, cleaningTicks));
    }

    [Fact]
    public void GetState_RejectsNegativeElapsedTicks()
    {
        var schedule = CreateCanonicalClock();

        Assert.Throws<ArgumentOutOfRangeException>("elapsedTicks", () => schedule.GetState(-1));
    }

    [Theory]
    [InlineData(long.MaxValue, 1L, 1L, 1L)]
    [InlineData(long.MaxValue - 1, 1L, 1L, 1L)]
    [InlineData(long.MaxValue - 2, 1L, 1L, 1L)]
    public void Constructor_RejectsOverflow(long feedingTicks, long inspectionTicks, long freedomTicks, long cleaningTicks)
    {
        Assert.Throws<OverflowException>(
            () => new DayPhaseClock(feedingTicks, inspectionTicks, freedomTicks, cleaningTicks));
    }

    [Fact]
    public void GetState_AllowsTheLastBoundaryAtLongMaxValue()
    {
        var schedule = new DayPhaseClock(1, 2, 3, long.MaxValue - 6);

        Assert.Equal<long?>(1, schedule.GetState(long.MaxValue - 1).TicksUntilNextBoundary);
        Assert.True(schedule.GetState(long.MaxValue).CanSleep);
    }
}
