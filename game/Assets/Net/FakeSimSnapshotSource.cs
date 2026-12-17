using System;
using System.Collections.Generic;
using System.Numerics;
using Sim.Core;
using Sim.Core.Snapshot;

namespace Pig.Net
{
    /// <summary>Two living siblings in the host/guest fixture. The host reference is the origin.</summary>
    internal sealed class FakeSimSnapshotSource
    {
        private readonly SimWorldState _world = new();
        private readonly ControllerAssignments _bindings;
        private readonly Dictionary<int, Vector3> _positions = new();
        private readonly CommandQueue _commands = new();
        private readonly List<SimCommand> _batch = new();
        private PlayerLifecycle _session;
        private PlayerLifecycle.Player _guest;
        private int? _choice;

        private sealed class Driver : IController
        {
            public int PlayerSlot { get; }
            public ControllerKind Kind { get; }
            public readonly Dictionary<long, (SimCommand Input, Vector3? Target)> Pending = new();

            public Driver(int pig, ulong peer)
            {
                PlayerSlot = pig;
                Kind = peer == 0 ? ControllerKind.Ai : ControllerKind.Remote;
            }

            public void CollectCommands(long tick, CommandQueue queue)
            {
                if (Kind == ControllerKind.Ai)
                    queue.TryEnqueue(new SimCommand(tick, PlayerSlot, 0, LoopbackPeer.MoveInputKind, 1));
                else if (Pending.TryGetValue(tick, out var input))
                    queue.TryEnqueue(input.Input);
            }
        }

        public FakeSimSnapshotSource()
        {
            _bindings = new ControllerAssignments(_world);
            for (int id = 1; id <= 2; id++)
            {
                _world.AddPig(new PigSnapshot(id, id == 1 ? Vector3.Zero : Vector3.UnitZ, Vector3.Zero, 0));
                _bindings.Bind(id, new Driver(id, 0));
            }
        }

        public void Join(ulong peer)
        {
            // A single transport seat, no deaths or growth in this probe. Keep the world and
            // both pigs across connections, discard the previous guest's choice history.
            var litter = new LitterRelayState(new[] { new SiblingSeed(1, 12), new SiblingSeed(2, 12) }, 61);
            _session = new PlayerLifecycle(litter, new SafeJoinGate(), new DeathClipTimeline(), _bindings,
                (pig, owner) => new Driver(pig, owner));
            _guest = _session.Register(peer, 0);
            _session.RequestJoin(peer, _world.Tick);
            _session.ResolveJoins(_world.Tick, JoinUnsafeFlags.None);
            _choice = null;
        }

        public void Choose(ulong peer, int pig)
        {
            if (_guest?.PeerId != peer || pig is not (1 or 2)) return;
            _choice = pig;
            _session.QueueChoice(peer, pig, _world.Tick);
        }

        public void Leave(ulong peer)
        {
            if (_guest?.PeerId != peer) return;
            if (!_session.Disconnect(peer, _world.Tick))
                throw new InvalidOperationException("Failed to release sibling");
            _session = null;
            _guest = null;
            _choice = null;
        }

        public static bool IsMovement(SimCommand command, int pig) =>
            pig is 1 or 2 && command.PlayerSlot == pig && command.Kind == LoopbackPeer.MoveInputKind &&
            command.Arg0 is >= -1 and <= 1 && command.Arg1 is >= -1 and <= 1;

        public void QueueInput(ulong sender, SimCommand command, Vector3? target)
        {
            if (_guest?.PeerId != sender || _guest.PigId is not int id || !IsMovement(command, id) ||
                command.Tick <= _world.Tick || command.Tick - _world.Tick > SimTick.Hz ||
                !_world.TryGetPig(id, out var pig) || pig.ControllerPeerId != sender)
                return;
            var pending = ((Driver)_bindings.GetController(id)).Pending;
            if (!pending.TryGetValue(command.Tick, out var previous) || command.Sequence > previous.Input.Sequence)
                pending[command.Tick] = (command, target);
        }

        public SimSnapshot Advance()
        {
            if (_guest?.State == PlayerLifecycleState.ChoosingSibling)
            {
                for (int id = 1; id <= 2; id++)
                {
                    _world.TryGetPig(id, out var pig);
                    _positions[id] = pig.Position;
                }
                _session.AdvanceChoices(_world.Tick, _positions, Vector3.Zero);
            }
            long tick = _bindings.BeginTick();
            if (_choice is int desired && _guest is { State: PlayerLifecycleState.ChoosingSibling } choosing)
                _session.QueueChoice(choosing.PeerId, desired, _world.Tick);
            _bindings.CollectCommands(_commands);
            _batch.Clear();
            _commands.DrainThrough(tick, _batch);
            if (_guest?.PigId is int owned) Move(owned, Vector3.Zero);
            foreach (var command in _batch)
            {
                int id = command.PlayerSlot;
                var driver = (Driver)_bindings.GetController(id);
                var velocity = ProbeMotion.Velocity(command);
                if (driver.Kind == ControllerKind.Ai)
                {
                    if (id == 1) velocity *= 3;
                }
                else
                {
                    driver.Pending.Remove(tick, out var input);
                    if (input.Target.HasValue)
                    {
                        _world.TryGetPig(id, out var pig);
                        var delta = input.Target.Value - pig.Position;
                        float limit = MathF.Sqrt(2) / SimTick.Hz;
                        if (delta.LengthSquared() > limit * limit) delta = Vector3.Normalize(delta) * limit;
                        velocity = delta * SimTick.Hz;
                    }
                    _world.ConfirmInput(id, tick);
                }
                Move(id, velocity);
            }
            return _world.Capture();
        }

        private void Move(int pigId, Vector3 velocity)
        {
            _world.TryGetPig(pigId, out var pig);
            _world.SetKinematics(pigId, pig.Position + velocity * (float)SimTick.SecondsPerTick, velocity);
        }
    }
}
