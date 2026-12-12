using System;
using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core.Snapshot
{
    /// <summary>
    /// Mutable authoritative state behind the K-snapshot: tick, pigs, confirmed input ticks,
    /// the current tick's events and host-only state sections. The simulation mutates it during a
    /// tick and calls <see cref="Capture"/> after the tick; <see cref="Apply"/> restores a snapshot
    /// (save load, rewind, replica). All iteration is in ascending pig ID or ordinal key order.
    /// </summary>
    public sealed class SimWorldState
    {
        private sealed class PigEntry
        {
            public PigSnapshot Pig;
            public long? ConfirmedInputTick;

            public PigEntry(PigSnapshot pig) => Pig = pig;
        }

        private readonly SortedDictionary<int, PigEntry> _pigs = new SortedDictionary<int, PigEntry>();
        private readonly List<SimEvent> _events = new List<SimEvent>();
        private readonly SortedDictionary<string, SimStateSection> _privateState =
            new SortedDictionary<string, SimStateSection>(StringComparer.Ordinal);

        public SimWorldState(long tick = 0)
        {
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick), tick, "Tick must not be negative.");
            Tick = tick;
        }

        /// <summary>The latest started tick.</summary>
        public long Tick { get; private set; }

        public int PigCount => _pigs.Count;

        /// <summary>Starts the next tick and clears the previous tick's events.</summary>
        public long BeginTick()
        {
            _events.Clear();
            return ++Tick;
        }

        public void AddPig(PigSnapshot pig)
        {
            SnapshotRules.RequireFinite(pig.Position, nameof(pig));
            SnapshotRules.RequireFinite(pig.Velocity, nameof(pig));
            if (_pigs.ContainsKey(pig.Id)) throw new ArgumentException($"Duplicate pig ID {pig.Id}.", nameof(pig));
            _pigs.Add(pig.Id, new PigEntry(pig));
        }

        public bool TryGetPig(int pigId, out PigSnapshot pig)
        {
            if (_pigs.TryGetValue(pigId, out var entry))
            {
                pig = entry.Pig;
                return true;
            }
            pig = default;
            return false;
        }

        /// <summary>Moves a pig. Kinematic state only: the controller changes through <see cref="ChangeController"/>.</summary>
        public void SetKinematics(int pigId, Vector3 position, Vector3 velocity)
        {
            SnapshotRules.RequireFinite(position, nameof(position));
            SnapshotRules.RequireFinite(velocity, nameof(velocity));
            var entry = Get(pigId);
            entry.Pig = new PigSnapshot(pigId, position, velocity, entry.Pig.ControllerPeerId);
        }

        /// <summary>Assigns the authorized peer (0 for AI) and starts a new acknowledgement history.</summary>
        public void ChangeController(int pigId, ulong controllerPeerId)
        {
            var entry = Get(pigId);
            entry.Pig = new PigSnapshot(pigId, entry.Pig.Position, entry.Pig.Velocity, controllerPeerId);
            entry.ConfirmedInputTick = null;
        }

        /// <summary>Records that the host applied input stamped with <paramref name="inputTick"/> for this pig.</summary>
        public void ConfirmInput(int pigId, long inputTick)
        {
            if (inputTick < 0 || inputTick > Tick)
                throw new ArgumentOutOfRangeException(nameof(inputTick), inputTick, $"Input tick must lie in [0, {Tick}].");
            var entry = Get(pigId);
            if (!entry.ConfirmedInputTick.HasValue || inputTick > entry.ConfirmedInputTick.Value)
                entry.ConfirmedInputTick = inputTick;
        }

        /// <summary>Appends an event to the current tick in emission order.</summary>
        public void Emit(SimEvent simEvent)
        {
            SnapshotRules.RequireValid(simEvent, nameof(simEvent));
            _events.Add(simEvent);
        }

        /// <summary>Stores or replaces a host-only state section, for example encoded RNG streams.</summary>
        public void SetPrivateState(string key, ReadOnlySpan<byte> data) =>
            _privateState[key] = new SimStateSection(key, data);

        public bool RemovePrivateState(string key) => _privateState.Remove(key);

        public SimSnapshot Capture()
        {
            var pigs = new List<PigSnapshot>(_pigs.Count);
            var confirmed = new List<(int, long)>();
            foreach (var entry in _pigs.Values)
            {
                pigs.Add(entry.Pig);
                if (entry.ConfirmedInputTick.HasValue) confirmed.Add((entry.Pig.Id, entry.ConfirmedInputTick.Value));
            }
            return new SimSnapshot(Tick, pigs, _events, confirmed, _privateState.Values);
        }

        /// <summary>Replaces the whole state with the snapshot's. Capture right after yields an equal hash.</summary>
        public void Apply(SimSnapshot snapshot)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            _pigs.Clear();
            foreach (var pig in snapshot.Pigs)
            {
                _pigs.Add(pig.Id, new PigEntry(pig) { ConfirmedInputTick = snapshot.GetConfirmedInputTick(pig.Id) });
            }

            _events.Clear();
            _events.AddRange(snapshot.Events);
            _privateState.Clear();
            foreach (var section in snapshot.PrivateState) _privateState.Add(section.Key, section);
            Tick = snapshot.Tick;
        }

        private PigEntry Get(int pigId)
        {
            if (!_pigs.TryGetValue(pigId, out var entry)) throw new KeyNotFoundException($"No pig {pigId}.");
            return entry;
        }
    }
}
