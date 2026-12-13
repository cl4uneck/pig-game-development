using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class StageNoiseCounterTests
{
    [Fact]
    public void PlayersShareNoiseAndOnlyTheActingPlayersTraitApplies()
    {
        var counter = new StageNoiseCounter();
        counter.AddNoise(25m, 1.25m);
        Assert.Equal(31.25m, counter.Noise);
        counter.AddNoise(10m);
        Assert.Equal(41.25m, counter.Noise);
        Assert.Equal(0m, counter.Alertness);
    }

    [Fact]
    public void CrossingsAreOrderedOncePerStageIncludingExactHits()
    {
        decimal[] thresholds = { 30m, 10m, 10m, 20m };
        var counter = new StageNoiseCounter(thresholds);
        thresholds[0] = 100m;
        var events = new List<decimal>();
        counter.NoiseThresholdCrossed += events.Add;

        counter.AddNoise(8m, 1.25m);
        Assert.Equal(new[] { 10m }, events);
        counter.AddNoise(25m);
        counter.AddNoise(1m);
        Assert.Equal(new[] { 10m, 20m, 30m }, events);

        counter.OnStageChanged();
        Assert.Equal(0m, counter.Noise);
        counter.AddNoise(10m);
        Assert.Equal(new[] { 10m, 20m, 30m, 10m }, events);
    }

    [Fact]
    public void PlayerOrderDoesNotChangeCrossingsOrHash()
    {
        static (decimal[], ulong) Run(params decimal[] contributions)
        {
            var counter = new StageNoiseCounter(0.2m, 0.3m, 0.6m, 1m);
            var events = new List<decimal>();
            counter.NoiseThresholdCrossed += events.Add;
            foreach (decimal contribution in contributions)
                counter.AddNoise(contribution);
            return (events.ToArray(), counter.StateHash());
        }

        var (events, hash) = Run(0.1m, 0.2m, 0.3m);
        var (reverseEvents, reverseHash) = Run(0.3m, 0.2m, 0.1m);
        Assert.Equal(new[] { 0.2m, 0.3m, 0.6m }, events);
        Assert.Equal(events, reverseEvents);
        Assert.Equal(hash, reverseHash);
    }

    [Fact]
    public void HashTracksBothValuesAndIgnoresDecimalScale()
    {
        var counter = new StageNoiseCounter();
        ulong initial = counter.StateHash();
        counter.AddNoise(20m, 1.25m);
        ulong noisy = counter.StateHash();
        Assert.NotEqual(initial, noisy);
        counter.OnStageChanged();
        Assert.Equal(initial, counter.StateHash());
        counter.AddNoise(25m);
        Assert.Equal(noisy, counter.StateHash());

        counter.AddAlertness(0.05m);
        counter.AddAlertness(0.10m);
        Assert.Equal(0.15m, counter.Alertness);
        Assert.Equal(25m, counter.Noise);
        Assert.NotEqual(noisy, counter.StateHash());
        counter.OnStageChanged();
        Assert.Equal(0.15m, counter.Alertness);
    }

    [Fact]
    public void InvalidContributionsCannotReduceNoiseOrTriggerEvents()
    {
        var counter = new StageNoiseCounter(1m);
        counter.NoiseThresholdCrossed += _ => Assert.Fail("Unexpected crossing");
        Assert.Throws<ArgumentOutOfRangeException>(() => counter.AddNoise(-1m));
        Assert.Throws<ArgumentOutOfRangeException>(() => counter.AddNoise(2m, -1m));
        Assert.Throws<ArgumentOutOfRangeException>(() => counter.AddAlertness(-1m));
        counter.AddNoise(2m, 0m);
        counter.AddNoise(0m);
        Assert.Equal(0m, counter.Noise);
        Assert.Equal(0m, counter.Alertness);
    }

    [Fact]
    public void ThresholdsMustBePositive()
    {
        Assert.Throws<ArgumentNullException>(() => new StageNoiseCounter(null!));
        Assert.Throws<ArgumentOutOfRangeException>(() => new StageNoiseCounter(0m));
        Assert.Throws<ArgumentOutOfRangeException>(() => new StageNoiseCounter(-1m));
    }
}
