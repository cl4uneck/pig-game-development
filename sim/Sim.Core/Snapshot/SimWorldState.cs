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
    /// The shared <see cref="RngStreams"/> passed to the constructor are captured as the private
    /// section <see cref="RngSectionKey"/>, so the world hash covers them and Apply restores them.
    /// </summary>
    public sealed class SimWorldState
    {
        private sealed class PigEntry
        {
            public PigSnapshot Pig;
            public long? ConfirmedInputTick;
            // Runtime only. Applying a snapshot invalidates all bindings through ApplyGeneration.
            public ulong OwnershipGeneration;

            public PigEntry(PigSnapshot pig) => Pig = pig;
        }

        private readonly SortedDictionary<int, PigEntry> _pigs = new SortedDictionary<int, PigEntry>();
        private readonly List<SimEvent> _events = new List<SimEvent>();
        private readonly SortedDictionary<string, SimStateSection> _privateState =
            new SortedDictionary<string, SimStateSection>(StringComparer.Ordinal);

        /// <summary>Private section key that carries the shared RNG streams.</summary>
        public const string RngSectionKey = "rng.shared";

        private readonly RngStreams? _rng;

        public SimWorldState(long tick = 0, RngStreams? rng = null)
        {
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick), tick, "Tick must not be negative.");
            Tick = tick;
            _rng = rng;
        }

        /// <summary>The shared RNG streams owned by this world, or null when the world has none.</summary>
        public RngStreams? Rng => _rng;

        /// <summary>Grows on every <see cref="Apply"/>; runtime bindings use it to drop stale state.</summary>
        internal int ApplyGeneration { get; private set; }

        /// <summary>The latest started tick.</summary>
        public long Tick { get; private set; }

        public int PigCount => _pigs.Count;

        /// <summary>Starts the next tick and clears the previous tick's events.</summary>
        public long BeginTick()
        {
            if (Tick == long.MaxValue) throw new InvalidOperationException("Tick counter is exhausted.");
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

        public bool TryGetPig(int pigId, out PigSnapshot pig) => TryGetPig(pigId, out pig, out _);

        internal bool TryGetPig(int pigId, out PigSnapshot pig, out ulong ownershipGeneration)
        {
            if (_pigs.TryGetValue(pigId, out var entry))
            {
                pig = entry.Pig;
                ownershipGeneration = entry.OwnershipGeneration;
                return true;
            }
            pig = default;
            ownershipGeneration = 0;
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
            if (entry.Pig.ControllerPeerId != controllerPeerId) entry.OwnershipGeneration++;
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
        /// <exception cref="ArgumentException">The key is reserved for the shared RNG section.</exception>
        public void SetPrivateState(string key, ReadOnlySpan<byte> data)
        {
            RequireNotRngKey(key);
            _privateState[key] = new SimStateSection(key, data);
        }

        public bool RemovePrivateState(string key)
        {
            RequireNotRngKey(key);
            return _privateState.Remove(key);
        }

        public SimSnapshot Capture()
        {
            var pigs = new List<PigSnapshot>(_pigs.Count);
            var confirmed = new List<(int, long)>();
            foreach (var entry in _pigs.Values)
            {
                pigs.Add(entry.Pig);
                if (entry.ConfirmedInputTick.HasValue) confirmed.Add((entry.Pig.Id, entry.ConfirmedInputTick.Value));
            }
            var sections = new List<SimStateSection>(_privateState.Values);
            if (_rng != null) sections.Add(new SimStateSection(RngSectionKey, _rng.ExportState()));
            return new SimSnapshot(Tick, pigs, _events, confirmed, sections);
        }

        /// <summary>Replaces the whole state with the snapshot's. Capture right after yields an equal hash.</summary>
        public void Apply(SimSnapshot snapshot)
        {
            if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));
            SimStateSection? rngSection = null;
            foreach (var section in snapshot.PrivateState)
            {
                if (string.Equals(section.Key, RngSectionKey, StringComparison.Ordinal))
                    rngSection = section;
            }
            // Check compatibility and validate the RNG data before any state changes,
            // so an incompatible or bad snapshot leaves the world intact.
            if (_rng == null && rngSection.HasValue)
                throw new ArgumentException($"Snapshot carries '{RngSectionKey}' but this world has no shared RNG.", nameof(snapshot));
            if (_rng != null && !rngSection.HasValue)
                throw new ArgumentException($"Snapshot has no '{RngSectionKey}' section for this world's shared RNG.", nameof(snapshot));
            byte[] rngData = rngSection.HasValue ? rngSection.Value.Data.ToArray() : Array.Empty<byte>();
            if (_rng != null) new RngStreams(_rng.RunSeed).RestoreState(rngData);

            _pigs.Clear();
            foreach (var pig in snapshot.Pigs)
            {
                _pigs.Add(pig.Id, new PigEntry(pig) { ConfirmedInputTick = snapshot.GetConfirmedInputTick(pig.Id) });
            }

            _events.Clear();
            _events.AddRange(snapshot.Events);
            _privateState.Clear();
            foreach (var section in snapshot.PrivateState)
            {
                if (!string.Equals(section.Key, RngSectionKey, StringComparison.Ordinal))
                    _privateState.Add(section.Key, section);
            }
            _rng?.RestoreState(rngData);
            Tick = snapshot.Tick;
            ApplyGeneration++;
        }

        private void RequireNotRngKey(string key)
        {
            if (string.Equals(key, RngSectionKey, StringComparison.Ordinal))
                throw new ArgumentException($"Key '{RngSectionKey}' is reserved for the shared RNG.", nameof(key));
        }

        private PigEntry Get(int pigId)
        {
            if (!_pigs.TryGetValue(pigId, out var entry)) throw new KeyNotFoundException($"No pig {pigId}.");
            return entry;
        }
    }
}
