using System;
using System.Collections.Generic;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>
    /// Host-side command source for a pig driven by a remote guest (ADR-002 §3, netcode contract v1).
    /// The network layer hands over each command together with its sender, which arrives separately
    /// from <see cref="SimCommand"/>. The host accepts input only from the peer recorded in the pig's
    /// <c>controllerPeerId</c>, only while this instance is the pig's bound controller, and only for this
    /// controller's player slot. The pig ID and the player slot are independent numbers.
    /// </summary>
    /// <remarks>
    /// One instance stands for one assignment. Input buffered for a future tick stays with this
    /// instance: a controller change at that tick binds another source, so the buffered input never
    /// reaches it, even when the same peer gets the pig back after AI. If the host binds this same
    /// instance again after it missed at least one tick, or after a snapshot is applied, the buffer
    /// starts empty. The missed tick is counted from the last tick this instance was seen bound: the
    /// last collection or, before the first collection, the world tick of the last accepted command. Input buffered from one peer is dropped when another peer is accepted, and only
    /// input from the pig's current peer is collected or confirmed.
    /// Collection is deterministic and does not change the world: the same buffered input yields the
    /// same commands, and delivery order or repeated delivery does not change them.
    /// </remarks>
    public sealed class RemoteInputController : IController
    {
        /// <summary>Most commands kept per tick: the ones with the smallest sequence numbers.</summary>
        public const int MaxCommandsPerTick = 8;

        private readonly SimWorldState _world;
        private readonly IControllerAssignments _assignments;
        private readonly int _maxTicksAhead;
        private readonly SortedDictionary<long, SortedDictionary<uint, SimCommand>> _buffer =
            new SortedDictionary<long, SortedDictionary<uint, SimCommand>>();
        private ulong _bufferPeer;
        private long? _lastCollectedTick;
        private long? _lastBoundTick;
        private int _applyGeneration;

        /// <param name="world">Authoritative world that holds the pig's <c>controllerPeerId</c>.</param>
        /// <param name="assignments">Assignments that bind this controller to <paramref name="pigId"/>.</param>
        /// <param name="pigId">The pig this controller drives.</param>
        /// <param name="playerSlot">Command slot of the pig, the same as its previous controller's.</param>
        /// <param name="maxTicksAhead">How many ticks past the current one a command may target.</param>
        public RemoteInputController(SimWorldState world, IControllerAssignments assignments, int pigId,
            int playerSlot, int maxTicksAhead = SimTick.Hz)
        {
            if (maxTicksAhead < 1)
                throw new ArgumentOutOfRangeException(nameof(maxTicksAhead), maxTicksAhead, "Must be at least one tick.");
            _world = world ?? throw new ArgumentNullException(nameof(world));
            _assignments = assignments ?? throw new ArgumentNullException(nameof(assignments));
            PigId = pigId;
            PlayerSlot = playerSlot;
            _maxTicksAhead = maxTicksAhead;
            _applyGeneration = world.ApplyGeneration;
        }

        public ControllerKind Kind => ControllerKind.Remote;

        public int PlayerSlot { get; }

        public int PigId { get; }

        /// <summary>Number of buffered commands, for diagnostics and tests.</summary>
        public int BufferedCount
        {
            get
            {
                int count = 0;
                foreach (var commands in _buffer.Values) count += commands.Count;
                return count;
            }
        }

        /// <summary>
        /// Buffers a command received from <paramref name="senderPeerId"/> for a future tick.
        /// For the same tick and sequence the lexicographically smallest (Kind, Arg0, Arg1) payload wins,
        /// as in <see cref="CommandQueue"/>; past <see cref="MaxCommandsPerTick"/> the smallest sequence
        /// numbers stay. Repeated or reordered delivery therefore gives the same buffer.
        /// </summary>
        /// <returns>
        /// False for peer zero, a sender other than the pig's current <c>controllerPeerId</c>, an unknown
        /// pig, a controller that is not the pig's current one, a different player slot, a tick that has
        /// already started or lies more than the allowed number of ticks ahead, a duplicate, or a command
        /// that loses to a buffered one. Rejected commands leave the buffer unchanged.
        /// </returns>
        public bool TryReceive(ulong senderPeerId, SimCommand command)
        {
            if (!IsAuthorized(senderPeerId)) return false;
            if (command.PlayerSlot != PlayerSlot) return false;
            if (command.Tick <= _world.Tick || command.Tick - _world.Tick > _maxTicksAhead) return false;

            DropIfRebound(_world.Tick);
            _lastBoundTick = _world.Tick;
            if (_bufferPeer != senderPeerId)
            {
                // Input of a previous peer belongs to another assignment.
                _buffer.Clear();
                _bufferPeer = senderPeerId;
            }

            if (!_buffer.TryGetValue(command.Tick, out var commands))
            {
                commands = new SortedDictionary<uint, SimCommand>();
                _buffer.Add(command.Tick, commands);
            }

            if (commands.TryGetValue(command.Sequence, out var existing))
            {
                var payload = (command.Kind, command.Arg0, command.Arg1);
                if (payload.CompareTo((existing.Kind, existing.Arg0, existing.Arg1)) >= 0) return false;
                commands[command.Sequence] = command;
                return true;
            }

            if (commands.Count >= MaxCommandsPerTick)
            {
                uint largest = Last(commands);
                if (command.Sequence > largest) return false;
                commands.Remove(largest);
            }

            commands.Add(command.Sequence, command);
            return true;
        }

        /// <summary>
        /// Enqueues the buffered commands for <paramref name="tick"/> in sequence order when they came
        /// from the pig's current peer. The world is not touched; buffered input for earlier ticks is pruned.
        /// </summary>
        public void CollectCommands(long tick, CommandQueue queue)
        {
            if (queue == null) throw new ArgumentNullException(nameof(queue));
            DropIfRebound(tick);
            _lastCollectedTick = tick;
            _lastBoundTick = tick;
            while (_buffer.Count > 0)
            {
                long first = First(_buffer);
                if (first >= tick) break;
                _buffer.Remove(first);
            }

            if (!_world.TryGetPig(PigId, out var pig) || pig.ControllerPeerId == 0 ||
                pig.ControllerPeerId != _bufferPeer || !_buffer.TryGetValue(tick, out var commands))
            {
                return;
            }
            foreach (var command in commands.Values) queue.TryEnqueue(command);
        }

        /// <summary>
        /// Records through <see cref="SimWorldState.ConfirmInput"/> that the host applied
        /// <paramref name="applied"/> for this pig. Call it with each command drained from the queue
        /// and actually applied at the current tick.
        /// </summary>
        /// <returns>
        /// True only if this controller is the pig's current one, collected the current tick, and
        /// buffered exactly this command from the pig's current peer. Otherwise nothing changes.
        /// </returns>
        public bool TryConfirmApplied(SimCommand applied)
        {
            if (applied.PlayerSlot != PlayerSlot || applied.Tick != _world.Tick) return false;
            if (_lastCollectedTick != applied.Tick || _applyGeneration != _world.ApplyGeneration) return false;
            if (!IsAuthorized(_bufferPeer)) return false;
            if (!_buffer.TryGetValue(applied.Tick, out var commands) ||
                !commands.TryGetValue(applied.Sequence, out var buffered) || !buffered.Equals(applied))
            {
                return false;
            }

            _world.ConfirmInput(PigId, applied.Tick);
            return true;
        }

        /// <summary>The sender is the pig's current non-AI peer and this instance is its bound controller.</summary>
        private bool IsAuthorized(ulong senderPeerId)
        {
            if (senderPeerId == 0) return false;
            if (!_world.TryGetPig(PigId, out var pig) || pig.ControllerPeerId != senderPeerId) return false;
            try
            {
                return ReferenceEquals(_assignments.GetController(PigId), this);
            }
            catch (KeyNotFoundException)
            {
                return false;
            }
        }

        /// <summary>
        /// A bound controller is collected on every tick. A missed tick or an applied snapshot means
        /// this instance was bound again, so input buffered under the earlier binding is dropped.
        /// The reference point is the last tick this instance was seen bound: its last collection,
        /// or the world tick at which it accepted a command, so input accepted before the first
        /// collection is dropped too when the instance misses the tick after it.
        /// </summary>
        private void DropIfRebound(long tick)
        {
            bool rebound = _applyGeneration != _world.ApplyGeneration ||
                (_lastBoundTick.HasValue &&
                    (tick < _lastBoundTick.Value || tick > _lastBoundTick.Value + 1));
            if (!rebound) return;
            _buffer.Clear();
            _bufferPeer = 0;
            _lastCollectedTick = null;
            _lastBoundTick = null;
            _applyGeneration = _world.ApplyGeneration;
        }

        private static long First(SortedDictionary<long, SortedDictionary<uint, SimCommand>> buffer)
        {
            foreach (var key in buffer.Keys) return key;
            throw new InvalidOperationException("Buffer is empty.");
        }

        private static uint Last(SortedDictionary<uint, SimCommand> commands)
        {
            uint last = 0;
            foreach (var key in commands.Keys) last = key;
            return last;
        }
    }
}
