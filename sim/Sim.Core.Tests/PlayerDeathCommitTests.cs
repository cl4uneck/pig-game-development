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
    private readonly DeathClipTimeline _clips = new();
    private readonly ITestOutputHelper _output;

    public PlayerDeathCommitTests(ITestOutputHelper output)
    {
        _output = output;
        _assignments = new ControllerAssignments(_world);
    }

    private (PlayerLifecycle Life, PlayerLifecycle.Player First, PlayerLifecycle.Player Second, LitterRelayState Litter)
        Start(bool spareSibling = false)
    {
        int[] ids = spareSibling ? new[] { 11, 22, 33 } : new[] { 11, 22 };
        var litter = new LitterRelayState(ids.Select(id => new SiblingSeed(id, 12)).ToArray(), 123);
        var life = new PlayerLifecycle(litter, new SafeJoinGate(), _clips, _assignments,
            (pig, peer) => new Controller(pig, peer == 0 ? ControllerKind.Ai : ControllerKind.Remote));
        foreach (int pig in ids)
        {
            _world.AddPig(new PigSnapshot(pig, Vector3.Zero, Vector3.Zero, 0));
            _assignments.Bind(pig, new Controller(pig, ControllerKind.Ai));
        }
        var first = life.Register(7, 0);
        var second = life.Register(8, 1);
        foreach (var player in new[] { first, second })
        {
            life.RequestJoin(player.PeerId, 0);
            life.ResolveJoins(0, JoinUnsafeFlags.None);
            life.QueueChoice(player.PeerId, ids[player.PlayerSlot], 0);
        }
        life.AdvanceChoices(0, new Dictionary<int, Vector3>());
        _assignments.BeginTick();
        Assert.Equal(11, first.PigId);
        Assert.Equal(22, second.PigId);
        return (life, first, second, litter);
    }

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
        var (life, player, _, _) = Start();
        _world.ConfirmInput(11, 1);
        Assert.True(PlayerDeathCommit.TryCommit(_world, life, player, 11, cause));
        Assert.Null(player.PigId);
        Assert.Equal(PlayerLifecycleState.DeathClip, player.State);
        Assert.False(PlayerDeathCommit.TryCommit(_world, life, player, 11, cause));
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

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void LateRetryCannotKillNewSiblingButANewDeathWithTheSameCauseCan(bool skip)
    {
        var (life, player, partner, litter) = Start(spareSibling: true);
        _world.ConfirmInput(22, _world.Tick);
        bool Deliver(int victimId) => PlayerDeathCommit.TryCommit(_world, life, player, victimId, DeathCause.Crush);

        Assert.True(Deliver(11));
        Assert.False(Deliver(11));
        Assert.Equal(new SimEvent(SimEventKind.PigDied, 11, "crush"), Assert.Single(Capture().Events));
        long deadline = _world.Tick + (skip ? _clips.SkipAfterTicks : _clips.TotalMaxTicks);
        while (_world.Tick < deadline) _assignments.BeginTick();
        Assert.Equal(PlayerLifecycleEvent.ChoosingSibling, life.AdvanceDeathClip(7, _world.Tick, skip));
        Assert.False(Deliver(11));
        life.QueueChoice(7, 33, _world.Tick);
        life.AdvanceChoices(_world.Tick, new Dictionary<int, Vector3>());
        _assignments.BeginTick();

        var before = Capture();
        Assert.Equal(7UL, before.Pigs.Single(p => p.Id == 33).ControllerPeerId);
        Assert.False(Deliver(11));
        var after = Capture();
        Assert.Empty(after.Events);
        Assert.Equal(before.ComputeWorldHash(), after.ComputeWorldHash());
        Assert.Equal(PlayerLifecycleState.Controlling, player.State);
        Assert.Equal(33, player.PigId);
        Assert.True(litter.GetSibling(33)!.IsAlive);

        // A rejected retry must leave the next controller change available for the real death.
        Assert.True(Deliver(33));
        var current = Capture();
        Assert.Equal(new SimEvent(SimEventKind.PigDied, 33, "crush"), Assert.Single(current.Events));
        Assert.False(litter.GetSibling(33)!.IsAlive);
        Assert.Equal(PlayerLifecycleState.DeathClip, player.State);
        Assert.Equal(22, partner.PigId);
        Assert.True(litter.GetSibling(22)!.IsAlive);
        Assert.Equal(8UL, current.Pigs.Single(p => p.Id == 22).ControllerPeerId);
        Assert.Equal(1L, current.GetConfirmedInputTick(22));
    }

    [Fact]
    public void SchedulingConflictLeavesPlayerAndSnapshotUnchanged()
    {
        var (life, player, _, _) = Start();
        _world.ConfirmInput(11, 1);
        Assert.True(_assignments.TryScheduleControllerChange(2, 11, 9, new Controller(11, ControllerKind.Remote)));
        var before = Capture();
        Assert.False(PlayerDeathCommit.TryCommit(_world, life, player, 11, DeathCause.Crush));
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
        var (life, first, second, _) = Start();
        _world.ConfirmInput(11, 1);
        Assert.True(PlayerDeathCommit.TryCommit(_world, life, second, 22, DeathCause.Fight));
        Assert.True(PlayerDeathCommit.TryCommit(_world, life, first, 11, DeathCause.Crush));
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
