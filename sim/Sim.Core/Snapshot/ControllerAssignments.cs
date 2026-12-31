using System;
using System.Collections.Generic;

namespace Sim.Core.Snapshot
{
    /// <summary>
    /// Host-side controller slots over a <see cref="SimWorldState"/> (ADR-002 §3, ADR-003).
    /// Join, leave and death are the same scheduled change: at the start of its tick the pig gets
    /// the new controller and peer together, and its acknowledgement history restarts.
    /// </summary>
    /// <remarks>
    /// Drive ticks through <see cref="BeginTick"/>, not <see cref="SimWorldState.BeginTick"/>,
    /// so scheduled changes apply before input is collected. Controllers are runtime bindings and
    /// are not part of the snapshot: <see cref="SimWorldState.Apply"/> drops every binding and every
    /// scheduled change, so rebind the controllers of the restored pigs with <see cref="Bind"/>.
    /// </remarks>
    public sealed class ControllerAssignments : IControllerAssignments
    {
        private readonly SimWorldState _world;
        private int _applyGeneration;
        private readonly SortedDictionary<int, IController> _controllers = new SortedDictionary<int, IController>();
        private readonly SortedDictionary<(long Tick, int PigId), (ulong PeerId, IController Controller)> _pending =
            new SortedDictionary<(long Tick, int PigId), (ulong PeerId, IController Controller)>();

        public ControllerAssignments(SimWorldState world)
        {
            _world = world ?? throw new ArgumentNullException(nameof(world));
            _applyGeneration = world.ApplyGeneration;
        }

        /// <summary>
        /// Binds the current command source of a pig without touching its peer or acknowledgement
        /// history: initial setup, or rebinding after a snapshot is applied.
        /// </summary>
        public void Bind(int pigId, IController controller)
        {
            if (controller == null) throw new ArgumentNullException(nameof(controller));
            if (!_world.TryGetPig(pigId, out _)) throw new KeyNotFoundException($"No pig {pigId}.");
            DropStaleBindings();
            _controllers[pigId] = controller;
        }

        /// <exception cref="KeyNotFoundException">The pig has no bound controller.</exception>
        public IController GetController(int pigId)
        {
            DropStaleBindings();
            if (!_controllers.TryGetValue(pigId, out var controller))
                throw new KeyNotFoundException($"No controller bound to pig {pigId}.");
            return controller;
        }

        /// <summary>
        /// Schedules one controller change per pig and tick. The tick must be in the future,
        /// the pig must have a bound controller, and the new controller must use the same player slot.
        /// </summary>
        public bool TryScheduleControllerChange(long tick, int pigId, ulong controllerPeerId, IController controller)
        {
            if (controller == null) throw new ArgumentNullException(nameof(controller));
            DropStaleBindings();
            if (tick <= _world.Tick) return false;
            if (!_world.TryGetPig(pigId, out _)) return false;
            if (!_controllers.TryGetValue(pigId, out var current)) return false;
            if (current.PlayerSlot != controller.PlayerSlot) return false;
            var key = (tick, pigId);
            if (_pending.ContainsKey(key)) return false;
            _pending.Add(key, (controllerPeerId, controller));
            return true;
        }

        /// <summary>Starts the next world tick and applies the changes scheduled for it in pig ID order.</summary>
        public long BeginTick()
        {
            DropStaleBindings();
            long tick = _world.BeginTick();
            var due = new List<KeyValuePair<(long Tick, int PigId), (ulong PeerId, IController Controller)>>();
            foreach (var entry in _pending)
            {
                if (entry.Key.Tick > tick) break;
                due.Add(entry);
            }

            foreach (var entry in due)
            {
                _pending.Remove(entry.Key);
                int pigId = entry.Key.PigId;
                if (entry.Key.Tick < tick || !_world.TryGetPig(pigId, out var pig)) continue;
                if (pig.ControllerPeerId != entry.Value.PeerId && entry.Value.Controller is RemoteInputController remote)
                    remote.ResetInput();
                _controllers[pigId] = entry.Value.Controller;
                _world.ChangeController(pigId, entry.Value.PeerId);
            }

            return tick;
        }

        /// <summary>Asks every bound controller, in pig ID order, for its commands at the current tick.</summary>
        public void CollectCommands(CommandQueue queue)
        {
            if (queue == null) throw new ArgumentNullException(nameof(queue));
            DropStaleBindings();
            foreach (var controller in _controllers.Values) controller.CollectCommands(_world.Tick, queue);
        }

        /// <summary>After a snapshot is applied, bindings and scheduled changes belong to the old world.</summary>
        private void DropStaleBindings()
        {
            if (_applyGeneration == _world.ApplyGeneration) return;
            _controllers.Clear();
            _pending.Clear();
            _applyGeneration = _world.ApplyGeneration;
        }
    }
}
