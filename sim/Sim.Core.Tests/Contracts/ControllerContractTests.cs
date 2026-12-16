using System.Collections.Generic;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests.Contracts;

public sealed class ControllerContractTests
{
    [Fact]
    public void ControllerCommandsUseTheRequestedTickAndSlot()
    {
        IController bot = new FixedController(ControllerKind.Bot, 1, 5, 4);
        var expected = new SimCommand(4, 1, sequence: 0, kind: 1, arg0: 5);
        var firstQueue = new CommandQueue();
        var secondQueue = new CommandQueue();
        bot.CollectCommands(4, firstQueue);
        bot.CollectCommands(4, secondQueue);

        var first = new List<SimCommand>();
        var second = new List<SimCommand>();
        Assert.Equal(1, firstQueue.DrainThrough(4, first));
        Assert.Equal(1, secondQueue.DrainThrough(4, second));
        Assert.Equal(expected, Assert.Single(first));
        Assert.Equal(expected, Assert.Single(second));
    }

    [Fact]
    public void ControllerChangeTakesEffectBeforeInputAtTheScheduledTick()
    {
        var world = new ControllerFixture();
        IControllerAssignments assignments = world;
        const int pig = ControllerFixture.OwnedPig;
        var bot = new FixedController(ControllerKind.Bot, 0, 2, 3);
        var remote = new FixedController(ControllerKind.Remote, 0, 4, 4);
        var ai = new FixedController(ControllerKind.Ai, 0, 0);

        Assert.True(assignments.TryScheduleControllerChange(3, pig, 7, bot));
        Assert.True(assignments.TryScheduleControllerChange(4, pig, 9, remote));
        Assert.True(assignments.TryScheduleControllerChange(5, pig, 0, ai));
        Assert.False(assignments.TryScheduleControllerChange(3, pig, 9, remote));
        Assert.False(assignments.TryScheduleControllerChange(2, pig, 9,
            new FixedController(ControllerKind.Remote, 1, 4, 2)));
        Assert.False(assignments.TryScheduleControllerChange(1, -1, 9, remote));

        var playerSnapshot = world.Advance();
        Assert.Equal(ControllerKind.Local, assignments.GetController(pig).Kind);
        AssertPig(playerSnapshot, x: 1, peer: 7, confirmed: 1);
        Assert.False(assignments.TryScheduleControllerChange(1, pig, 0, ai));
        AssertPig(world.Advance(), x: 1, peer: 7, confirmed: 1);

        var botSnapshot = world.Advance();
        Assert.Same(bot, assignments.GetController(pig));
        AssertPig(botSnapshot, x: 3, peer: 7, confirmed: 3);

        var remoteSnapshot = world.Advance();
        Assert.Same(remote, assignments.GetController(pig));
        AssertPig(remoteSnapshot, x: 7, peer: 9, confirmed: 4);

        var aiSnapshot = world.Advance();
        Assert.Same(ai, assignments.GetController(pig));
        AssertPig(aiSnapshot, x: 7, peer: 0, confirmed: null);
        Assert.Equal(8UL, aiSnapshot.Pigs[1].ControllerPeerId);
        Assert.Equal(10, aiSnapshot.Pigs[1].Position.X);
        AssertPig(playerSnapshot, x: 1, peer: 7, confirmed: 1);

        static void AssertPig(ISimSnapshot snapshot, float x, ulong peer, long? confirmed)
        {
            Assert.Equal(pig, snapshot.Pigs[0].Id);
            Assert.Equal(x, snapshot.Pigs[0].Position.X);
            Assert.Equal(peer, snapshot.Pigs[0].ControllerPeerId);
            Assert.Equal(confirmed, snapshot.GetConfirmedInputTick(pig));
        }
    }
}
