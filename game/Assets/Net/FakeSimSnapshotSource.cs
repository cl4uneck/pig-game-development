using System.Collections.Generic;
using System.Numerics;
using Sim.Core;
using Sim.Core.Snapshot;

namespace Pig.Net
{
    /// <summary>The two-pig fixture behind the loopback K-snapshots.</summary>
    internal sealed class FakeSimSnapshotSource
    {
        private const int AiPigId = 1;
        private const int GuestPigId = LoopbackPeer.GuestPigId;

        private readonly SimWorldState _world = new SimWorldState();
        private readonly Dictionary<long, SimCommand> _pending = new Dictionary<long, SimCommand>();
        private ulong _guestController;

        public FakeSimSnapshotSource()
        {
            _world.AddPig(new PigSnapshot(AiPigId, Vector3.Zero, Vector3.Zero, 0));
            _world.AddPig(new PigSnapshot(GuestPigId, Vector3.UnitZ, Vector3.Zero, 0));
        }

        public void SetGuestController(ulong peerId)
        {
            if (_guestController == peerId) return;
            _guestController = peerId;
            _pending.Clear();
            _world.ChangeController(GuestPigId, peerId);
        }

        public static bool IsMovement(SimCommand command) =>
            command.PlayerSlot == GuestPigId && command.Kind == LoopbackPeer.MoveInputKind &&
            command.Arg0 is >= -1 and <= 1 && command.Arg1 is >= -1 and <= 1;

        public void QueueInput(ulong sender, SimCommand command)
        {
            // A one-second lookahead bounds the buffer. A newer sequence supersedes the
            // previous movement for that tick, even if the network reorders the messages.
            if (sender == 0 || sender != _guestController || !IsMovement(command) ||
                command.Tick <= _world.Tick || command.Tick - _world.Tick > SimTick.Hz)
                return;
            if (!_pending.TryGetValue(command.Tick, out var previous) || command.Sequence > previous.Sequence)
                _pending[command.Tick] = command;
        }

        public SimSnapshot Advance()
        {
            long tick = _world.BeginTick();
            Move(AiPigId, Vector3.UnitX);

            var guestVelocity = _guestController == 0 ? Vector3.UnitX : Vector3.Zero;
            if (_pending.Remove(tick, out var input))
            {
                guestVelocity = new Vector3(input.Arg0, 0, input.Arg1);
                _world.ConfirmInput(GuestPigId, tick);
            }
            Move(GuestPigId, guestVelocity);
            return _world.Capture();
        }

        private void Move(int pigId, Vector3 velocity)
        {
            _world.TryGetPig(pigId, out var pig);
            _world.SetKinematics(pigId, pig.Position + velocity * (float)SimTick.SecondsPerTick, velocity);
        }
    }
}
