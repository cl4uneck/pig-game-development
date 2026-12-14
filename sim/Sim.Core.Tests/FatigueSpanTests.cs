using System;
using Xunit;

namespace Sim.Core.Tests;

public class FatigueSpanTests
{
    // 30 Hz: feeding 90 s, inspection 90 s, freedom 240 s, cleaning 90 s (ZR-11 table).
    private static readonly DayPhaseClock Clock = new DayPhaseClock(2700, 2700, 7200, 2700);
    private const double Tol = 1e-9;

    private static double Run(long start, long span, double f = 0.0,
        PigWeightClass w = PigWeightClass.Normal, PigSatietyClass s = PigSatietyClass.Normal,
        bool sprint = false, bool paused = false)
        => FatigueSpan.Advance(Clock, start, span, f, w, s, sprint, paused);

    [Fact]
    public void ManualSum_BeforeCleaningEnd_Is35()
    {
        // 90*2 + 90*4 + 240*5 + 90*4 = 2100 per-minute-seconds / 60 = 35.
        Assert.Equal(35.0, Run(0, 15300), 9);
    }

    [Fact]
    public void ManualSum_AfterCleaning_UsesAfterCleaningRate()
    {
        // 510 s boundary + 33 s at 5/min = 35 + 2.75.
        Assert.Equal(37.75, Run(0, 15300 + 990), 9);
        Assert.Equal(2.75, Run(15300, 990), 9);
    }

    [Fact]
    public void SpanCrossingSeveralPhases_MatchesManualSum()
    {
        // From 60 s into feeding (30 s left at 2) through inspection (4) and 60 s of freedom (5).
        long start = 60 * 30;
        long span = (30 + 90 + 60) * 30;
        double expected = (30 * 2.0 + 90 * 4.0 + 60 * 5.0) / 60.0;
        Assert.Equal(expected, Run(start, span), 9);
    }

    [Fact]
    public void FractionalSecond_UsesTickDuration()
    {
        // 1 tick = 1/30 s at 2/min.
        Assert.Equal(2.0 / 60.0 / 30.0, Run(0, 1), 12);
        // 45 ticks = 1.5 s straddling nothing.
        Assert.Equal(2.0 * 1.5 / 60.0, Run(0, 45), 12);
        // Boundary straddle: last tick of feeding + first of inspection.
        Assert.Equal((2.0 + 4.0) / 60.0 / 30.0, Run(2699, 2), 12);
    }

    [Fact]
    public void DifferentSplits_AgreeWithinTolerance()
    {
        double whole = Run(0, 20000, 0.0, PigWeightClass.Heavy, PigSatietyClass.Hungry, true);
        double f = 0.0;
        long pos = 0;
        foreach (long chunk in new long[] { 1, 7, 2699, 3, 4000, 5000, 8290 })
        {
            f = Run(pos, chunk, f, PigWeightClass.Heavy, PigSatietyClass.Hungry, true);
            pos += chunk;
        }
        Assert.Equal(20000, pos);
        Assert.Equal(whole, f, 9);

        double perTick = 0.0;
        for (long t = 0; t < 20000; t++)
            perTick = Run(t, 1, perTick, PigWeightClass.Heavy, PigSatietyClass.Hungry, true);
        Assert.InRange(Math.Abs(whole - perTick), 0.0, 1e-8);
    }

    [Fact]
    public void WeightSatietyAndSprint_Applied()
    {
        // Normal 35 * 1.2 * 1.1 over the pre-cleaning day (no sprint).
        Assert.Equal(35.0 * 1.2 * 1.1, Run(0, 15300, 0.0, PigWeightClass.Heavy, PigSatietyClass.Overeaten), 9);
        // Sprint adds 0.5/min over 510 s.
        Assert.Equal(35.0 + 0.5 * 510 / 60.0, Run(0, 15300, 0.0, sprint: true), 9);
    }

    [Fact]
    public void Paused_AddsNothing()
    {
        Assert.Equal(12.5, Run(0, 15300, 12.5, paused: true));
        Assert.Equal(12.5, Run(0, 0, 12.5));
    }

    [Fact]
    public void Saturation_ClampsAtMax_AndStays()
    {
        Assert.Equal(PigFatigueModel.MaxFatigue, Run(15300, 30 * 3600));
        Assert.Equal(PigFatigueModel.MaxFatigue, Run(0, 10, 100.0));
    }

    [Fact]
    public void NoSleepReset_EvenWhenSleepAllowed()
    {
        double f = Run(0, 15300 + 30 * 600);
        Assert.True(f > 35.0);
        Assert.True(PigFatigueModel.CanSleep(1000));
        Assert.Equal(f, Run(15300 + 30 * 600, 0, f));
    }

    [Fact]
    public void Deterministic_Repeat()
    {
        Assert.Equal(Run(100, 9999, 3.0), Run(100, 9999, 3.0));
    }

    [Fact]
    public void FreeTime_MapsToAfterCleaning_AndInvalidInputsThrow()
    {
        Assert.Equal(FatigueDayPhase.AfterCleaning, FatigueSpan.ToFatiguePhase(DayPhase.FreeTime));
        Assert.Throws<ArgumentNullException>(() => FatigueSpan.Advance(null!, 0, 1, 0, PigWeightClass.Normal, PigSatietyClass.Normal));
        Assert.Throws<ArgumentOutOfRangeException>(() => Run(-1, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => Run(0, -1));
        Assert.Throws<ArgumentOutOfRangeException>(() => Run(0, 1, 101.0));
        Assert.Throws<ArgumentOutOfRangeException>(() => Run(0, 1, double.NaN));
    }
}
