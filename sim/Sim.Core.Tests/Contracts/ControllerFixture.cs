using System.Collections.Generic;
using System.Linq;
using System.Numerics;
using Sim.Core.Snapshot;

namespace Sim.Core.Tests.Contracts;

internal sealed class ControllerFixture : IControllerAssignments
{
    public const int OwnedPig = 10;
    public const int OtherPig = 11;

    private readonly CommandQueue _commands = new();
    private readonly SimTick _clock = new();
    private readonly Dictionary<int, (ulong Peer, IController Source)> _assignments = new()
    {
        [OwnedPig] = (7, new FixedController(ControllerKind.Local, 0, 1, 1, 3)),
        [OtherPig] = (8, new FixedController(ControllerKind.Remote, 1, 5, 2, 4)),
    };
    private readonly Dictionary<(long Tick, int Pig), (ulong Peer, IController Source)> _pending = new();
    private readonly Dictionary<int, int> _positions = new() { [OwnedPig] = 0, [OtherPig] = 0 };
    private readonly Dictionary<int, long?> _confirmed = new() { [OwnedPig] = null, [OtherPig] = null };

    public IController GetController(int pigId) => _assignments[pigId].Source;

    public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
    {
        return tick > _clock.Current &&
            _assignments.TryGetValue(pigId, out var current) &&
            current.Source.PlayerSlot == controller.PlayerSlot &&
            _pending.TryAdd((tick, pigId), (controllerPeerId, controller));
    }

    public ISimSnapshot Capture(params SimEvent[] events) =>
        new SnapshotFixture(_clock.Current, _assignments.Select(entry => new PigSnapshot(
            entry.Key, new Vector3(_positions[entry.Key], 0, 0), Vector3.Zero, entry.Value.Peer)),
            events, _confirmed);

    public ISimSnapshot Advance(params SimEvent[] events)
    {
        long tick = _clock.Advance();
        foreach (int pigId in new[] { OwnedPig, OtherPig })
        {
            if (_pending.Remove((tick, pigId), out var change))
            {
                _assignments[pigId] = change;
                _confirmed[pigId] = null;
            }

            GetController(pigId).CollectCommands(tick, _commands);
        }

        var inputs = new List<SimCommand>();
        _commands.DrainThrough(tick, inputs);
        foreach (var command in inputs)
        {
            int pigId = command.PlayerSlot == 0 ? OwnedPig : OtherPig;
            _positions[pigId] += command.Arg0;
            _confirmed[pigId] = command.Tick;
        }

        return Capture(events);
    }
}

internal sealed class FixedController(ControllerKind kind, int slot, int direction, params long[] inputTicks)
    : IController
{
    public ControllerKind Kind => kind;
    public int PlayerSlot => slot;

    public void CollectCommands(long tick, CommandQueue queue)
    {
        if (inputTicks.Contains(tick))
            queue.TryEnqueue(new SimCommand(tick, PlayerSlot, sequence: 0, kind: 1, arg0: direction));
    }
}
