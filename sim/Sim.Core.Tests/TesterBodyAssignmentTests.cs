using System;
using Xunit;

namespace Sim.Core.Tests;

public class TesterBodyAssignmentTests
{
    [Theory]
    [InlineData(1, "large")]
    [InlineData(2, "small")]
    [InlineData(3, "large")]
    [InlineData(4, "small")]
    [InlineData(5, "large")]
    public void SessionProfileFollowsFixedSlotMap(int testerSlot, string expected)
    {
        Assert.Equal(expected, TesterBodyAssignment.ForSlot(testerSlot));
    }

    [Theory]
    [InlineData(int.MinValue)]
    [InlineData(-1)]
    [InlineData(0)]
    [InlineData(6)]
    [InlineData(int.MaxValue)]
    public void InvalidSlotHasNoFallback(int testerSlot)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => TesterBodyAssignment.ForSlot(testerSlot));
    }

    [Theory]
    [InlineData(1, 2)]
    [InlineData(4, 5)]
    public void ReconnectAndGenerationTwoReuseOriginalSlot(int testerSlot, int otherSlot)
    {
        string initial = TesterBodyAssignment.ForSlot(testerSlot);
        Assert.NotEqual(initial, TesterBodyAssignment.ForSlot(otherSlot));

        string reconnect = TesterBodyAssignment.ForSlot(testerSlot);
        string generationTwo = TesterBodyAssignment.ForSlot(testerSlot);
        Assert.Equal(initial, reconnect);
        Assert.Equal(initial, generationTwo);
    }
}
