using System;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core.Snapshot;
using Sim.Core.Tests.Contracts;

namespace Sim.Core.Tests.Snapshot;

/// <summary>
/// ControllerFixture rebuilt on the real implementation: SimWorldState, ControllerAssignments
/// and SimSnapshot. Same pigs, peers, controllers and movement rule as the contract fixture.
/// </summary>
internal sealed class SnapshotTestWorld
{
    public const int OwnedPig = ControllerFixture.OwnedPig;
    public const int OtherPig = ControllerFixture.OtherPig;

    private readonly CommandQueue _commands = new();

    public SnapshotTestWorld()
    {
        State.AddPig(new PigSnapshot(OwnedPig, Vector3.Zero, Vector3.Zero, 7));
        State.AddPig(new PigSnapshot(OtherPig, Vector3.Zero, Vector3.Zero, 8));
        Assignments = new ControllerAssignments(State);
        Assignments.Bind(OwnedPig, new FixedController(ControllerKind.Local, 0, 1, 1, 3));
        Assignments.Bind(OtherPig, new FixedController(ControllerKind.Remote, 1, 5, 2, 4));
    }

    public SimWorldState State { get; } = new();

    public ControllerAssignments Assignments { get; }

    public SimSnapshot Capture() => State.Capture();

    public SimSnapshot Advance(params SimEvent[] events)
    {
        long tick = Assignments.BeginTick();
        Assignments.CollectCommands(_commands);

        var inputs = new List<SimCommand>();
        _commands.DrainThrough(tick, inputs);
        foreach (var command in inputs)
        {
            int pigId = command.PlayerSlot == 0 ? OwnedPig : OtherPig;
            if (!State.TryGetPig(pigId, out var pig)) throw new InvalidOperationException($"Lost pig {pigId}.");
            State.SetKinematics(pigId, pig.Position + new Vector3(command.Arg0, 0, 0), pig.Velocity);
            State.ConfirmInput(pigId, command.Tick);
        }

        foreach (var simEvent in events) State.Emit(simEvent);
        return State.Capture();
    }
}

/// <summary>The contract fixture's movement rule: a command sets x velocity, then the pig moves by it.</summary>
internal class KinematicMotion : IPigMotion
{
    public virtual PigSnapshot Step(PigSnapshot pig, long tick, ReadOnlySpan<SimCommand> commands)
    {
        var velocity = pig.Velocity;
        foreach (var command in commands) velocity = new Vector3(command.Arg0, 0, 0);
        return new PigSnapshot(pig.Id, pig.Position + velocity, velocity, pig.ControllerPeerId);
    }
}

/// <summary>Broken motion for the mutant check: it draws from the shared herd stream.</summary>
internal sealed class SharedRngMotion(RngStreams shared) : KinematicMotion
{
    public override PigSnapshot Step(PigSnapshot pig, long tick, ReadOnlySpan<SimCommand> commands)
    {
        shared.Get("herd").NextUInt();
        return base.Step(pig, tick, commands);
    }
}
