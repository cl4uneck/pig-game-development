using System.Linq;
using System.Numerics;
using Sim.Core.Herd;
using Sim.Core.Snapshot;
using Xunit;

namespace Sim.Core.Tests;

public class HerdProbeTests
{
    [Fact]
    public void ThirtyMovingNpcsAndTwoBotPlayersRoundTripWithinDatagramBudget()
    {
        var world = new HerdProbeWorld(7);
        var moved = new bool[30];
        var first = world.Step();
        Assert.Equal(32, first.Pigs.Count);
        Assert.Equal(30, first.Pigs.Count(p => p.ControllerPeerId == 0));
        Assert.NotEqual(0UL, first.Pigs[0].ControllerPeerId);
        Assert.Equal(7UL, first.Pigs[1].ControllerPeerId);
        var predictor = new SimPigPrediction(HerdProbeWorld.Motion);
        for (int tick = 2; tick <= 180; tick++)
        {
            var command = HerdProbeBot.Move(2, tick);
            var predicted = predictor.ReplayOwnedPig(first, 2, tick, new[] { command });
            Assert.True(world.TryMove(7, command));
            var host = world.Step();
            Assert.Equal(predicted.Position, host.Pigs[1].Position);
            Assert.NotEqual(first.Pigs[0].Position, host.Pigs[0].Position);
            var bytes = HerdProbeFrame.Encode(host);
            Assert.True(bytes.Length * SimTick.Hz < 32000);
            Assert.True(HerdProbeFrame.TryDecode(bytes, 7, out var guest));
            Assert.Equal(tick, guest!.Tick);
            Assert.Equal(tick, guest.GetConfirmedInputTick(2));
            for (int i = 2; i < 32; ++i)
            {
                var npc = host.Pigs[i];
                moved[i - 2] |= npc.Position != first.Pigs[i].Position;
                Assert.InRange(npc.Velocity.Length(), 0, 3.0001f);
                Assert.InRange(Vector3.Distance(npc.Position, guest.Pigs[i].Position), 0, .001f);
            }
            first = host;
        }
        Assert.All(moved, Assert.True);
    }

    [Fact]
    public void OnlyGuestControlsSecondPigAndVotesOncePerSeat()
    {
        var world = new HerdProbeWorld(7);
        Assert.False(world.TryMove(8, HerdProbeBot.Move(2, 1)));
        Assert.False(world.TryMove(7, HerdProbeBot.Move(1, 1)));
        Assert.False(world.TryMove(7, HerdProbeBot.Move(2, 31)));
        Assert.False(world.TryMove(7, new SimCommand(1, 2, 1, 1, 9)));
        var snapshot = world.Step();
        Assert.False(world.TryMove(7, HerdProbeBot.Move(2, 1)));
        Assert.Null(snapshot.GetConfirmedInputTick(2));
        Assert.False(HerdProbeFrame.TryDecode(new byte[5], 7, out _));
        Assert.False(world.TryVote(8, VoteChoice.Yes));
        Assert.True(world.TryVote(7, VoteChoice.No));
        for (int i = 0; i < 100; ++i) world.Step();
        Assert.Equal(VoteCountdownMode.None, world.Vote.CountdownMode);
        Assert.Equal(2, world.Vote.EligibleCount);
        Assert.True(world.TryVote(7, VoteChoice.Yes));
        for (int i = 0; i < CoopVoteSession.UnanimousCountdownTicks; ++i) world.Step();
        Assert.Equal(VoteStatus.Passed, world.Vote.Status);
    }
}
