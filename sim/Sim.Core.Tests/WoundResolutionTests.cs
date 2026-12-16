using System;
using Xunit;

namespace Sim.Core.Tests;

public class WoundResolutionTests
{
    [Theory]
    [InlineData(WoundSignal.RescueConfirmed, WoundSignal.RescueLost, WoundOutcome.Rescued, false)]
    [InlineData(WoundSignal.RescueLost, WoundSignal.RescueConfirmed, WoundOutcome.RescueFailed, true)]
    public void FirstConfirmationWinsAndOnlyFailureRequestsRelayOnce(
        WoundSignal first, WoundSignal late, WoundOutcome expected, bool requestRelay)
    {
        var wound = new WoundResolution();
        Assert.Equal(WoundOutcome.Open, wound.Outcome);

        Assert.Equal(requestRelay, wound.Apply(first));
        Assert.Equal(expected, wound.Outcome);

        foreach (var signal in new[] { first, late, late, first })
        {
            Assert.False(wound.Apply(signal));
            Assert.Equal(expected, wound.Outcome);
        }
    }

    [Fact]
    public void UnknownSignalLeavesWoundOpen()
    {
        var wound = new WoundResolution();

        Assert.Throws<ArgumentOutOfRangeException>(() => wound.Apply((WoundSignal)99));
        Assert.Equal(WoundOutcome.Open, wound.Outcome);
        Assert.True(wound.Apply(WoundSignal.RescueLost));
    }
}
