using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

public class CommandQueueTests
{
    [Fact]
    public void Drain_OrdersByTickThenSlotThenSequence_RegardlessOfArrival()
    {
        var queue = new CommandQueue();
        var arrivals = new[]
        {
            new SimCommand(2, 1, 0, kind: 10),
            new SimCommand(1, 3, 1, kind: 11),
            new SimCommand(1, 0, 5, kind: 12),
            new SimCommand(1, 3, 0, kind: 13),
            new SimCommand(1, 0, 2, kind: 14),
        };
        foreach (var c in arrivals) Assert.True(queue.TryEnqueue(c));

        var output = new List<SimCommand>();
        Assert.Equal(5, queue.DrainThrough(2, output));
        Assert.Equal(new[] { 14, 12, 13, 11, 10 }, output.ConvertAll(c => c.Kind));
    }

    [Fact]
    public void Drain_LeavesFutureTicks()
    {
        var queue = new CommandQueue();
        queue.TryEnqueue(new SimCommand(5, 0, 0, 1));
        queue.TryEnqueue(new SimCommand(6, 0, 0, 2));
        var output = new List<SimCommand>();
        Assert.Equal(1, queue.DrainThrough(5, output));
        Assert.Equal(1, queue.Count);
    }

    [Fact]
    public void Rejects_DuplicateKeyAndLateCommands()
    {
        var queue = new CommandQueue();
        Assert.True(queue.TryEnqueue(new SimCommand(3, 1, 7, 1)));
        Assert.False(queue.TryEnqueue(new SimCommand(3, 1, 7, 2)));
        queue.DrainThrough(3, new List<SimCommand>());
        Assert.False(queue.TryEnqueue(new SimCommand(3, 2, 0, 1)));
        Assert.True(queue.TryEnqueue(new SimCommand(4, 2, 0, 1)));
    }

    [Fact]
    public void SimTick_RunsAt30Hz()
    {
        var tick = new SimTick();
        Assert.Equal(30, SimTick.Hz);
        Assert.Equal(1, tick.Advance());
        Assert.Equal(90, SimTick.FromSeconds(3.0));
        Assert.Equal(2.0, SimTick.ToSeconds(60), 9);
    }
}
