using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public class PlayerDeathCommitTests
{
    private readonly SimWorldState _world = new();
    private readonly ControllerAssignments _assignments;
    private readonly PlayerLifecycle _lifecycle;
    private readonly ITestOutputHelper _output;
    private readonly PlayerLifecycle.Player[] _players;

    public PlayerDeathCommitTests(ITestOutputHelper output)
    {
        _output = output;
        _assignments = new ControllerAssignments(_world);
        var litter = new LitterRelayState(new[] { new SiblingSeed(11, 12), new SiblingSeed(22, 12) }, 123);
        _lifecycle = new PlayerLifecycle(litter, new SafeJoinGate(), new DeathClipTimeline(), _assignments,
            (pig, peer) => new Controller(pig, peer == 0 ? ControllerKind.Ai : ControllerKind.Remote));
        _players = new[] { _lifecycle.Register(7, 0), _lifecycle.Register(8, 1) };
        foreach (var player in _players)
        {
            int pig = player.PlayerSlot == 0 ? 11 : 22;
            _world.AddPig(new PigSnapshot(pig, Vector3.Zero, Vector3.Zero, 0));
            _assignments.Bind(pig, new Controller(pig, ControllerKind.Ai));
            _lifecycle.RequestJoin(player.PeerId, 0);
            _lifecycle.ResolveJoins(0, JoinUnsafeFlags.None);
            _lifecycle.QueueChoice(player.PeerId, pig, 0);
        }
        _lifecycle.AdvanceChoices(0, new Dictionary<int, Vector3>());
        _assignments.BeginTick();
        Assert.Equal(11, _players[0].PigId);
        Assert.Equal(22, _players[1].PigId);
        _world.ConfirmInput(11, 1);
    }

    private bool Commit(PlayerLifecycle.Player player, DeathCause cause) =>
        PlayerDeathCommit.TryCommit(_world, _lifecycle, player, cause);

    private SimSnapshot Capture()
    {
        var snapshot = _world.Capture();
        var events = snapshot.Events.Select(e => $"{e.Kind}({e.SubjectId},{e.DetailId})");
        _output.WriteLine($"tick={snapshot.Tick} Events=[{string.Join(", ", events)}] hash={snapshot.ComputeWorldHash():x16}");
        return snapshot;
    }

    [Theory]
    [InlineData(DeathCause.ElectricFence, "electric_fence")]
    [InlineData(DeathCause.Crush, "crush")]
    [InlineData(DeathCause.Fight, "fight")]
    public void DeathEmitsOnceBeforeControllerAndAcknowledgementChange(DeathCause cause, string id)
    {
        var player = _players[0];
        Assert.True(Commit(player, cause));
        Assert.Null(player.PigId);
        Assert.Equal(PlayerLifecycleState.DeathClip, player.State);
        Assert.False(Commit(player, cause));
        var current = Capture();
        Assert.Equal(new SimEvent(SimEventKind.PigDied, 11, id), Assert.Single(current.Events));
        Assert.Equal(7UL, current.Pigs[0].ControllerPeerId);
        Assert.Equal(ControllerKind.Remote, _assignments.GetController(11).Kind);
        Assert.Equal(1L, current.GetConfirmedInputTick(11));

        Assert.Equal(2L, _assignments.BeginTick());
        var next = Capture();
        Assert.Empty(next.Events);
        Assert.Equal(0UL, next.Pigs[0].ControllerPeerId);
        Assert.Equal(ControllerKind.Ai, _assignments.GetController(11).Kind);
        Assert.Null(next.GetConfirmedInputTick(11));
    }

    [Fact]
    public void SchedulingConflictLeavesPlayerAndSnapshotUnchanged()
    {
        var player = _players[0];
        Assert.True(_assignments.TryScheduleControllerChange(2, 11, 9, new Controller(11, ControllerKind.Remote)));
        var before = Capture();
        Assert.False(Commit(player, DeathCause.Crush));
        Assert.Equal(PlayerLifecycleState.Controlling, player.State);
        Assert.Equal(11, player.PigId);
        var after = Capture();
        Assert.Empty(after.Events);
        Assert.Equal(before.ComputeWorldHash(), after.ComputeWorldHash());
        _assignments.BeginTick();
        Assert.Equal(9UL, _world.Capture().Pigs[0].ControllerPeerId);
    }

    [Fact]
    public void TwoDeathsKeepEmissionOrderAndHashAcrossReadsWireAndRestore()
    {
        Assert.True(Commit(_players[1], DeathCause.Fight));
        Assert.True(Commit(_players[0], DeathCause.Crush));
        var original = Capture();
        var decoded = SimSnapshotSerializer.Deserialize(SimSnapshotSerializer.Serialize(original));
        var restored = new SimWorldState();
        restored.Apply(decoded);
        var expected = new[]
        {
            new SimEvent(SimEventKind.PigDied, 22, "fight"),
            new SimEvent(SimEventKind.PigDied, 11, "crush")
        };
        foreach (var snapshot in new[] { original, Capture(), decoded, restored.Capture() })
        {
            Assert.Equal(expected, snapshot.Events);
            Assert.Equal(original.ComputeWorldHash(), snapshot.ComputeWorldHash());
        }
        restored.BeginTick();
        Assert.Empty(restored.Capture().Events);
    }

    private sealed record Controller(int PlayerSlot, ControllerKind Kind) : IController
    {
        public void CollectCommands(long tick, CommandQueue queue) { }
    }
}
