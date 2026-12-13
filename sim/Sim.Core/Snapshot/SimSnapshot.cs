using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;

namespace Sim.Core.Snapshot
{
    /// <summary>
    /// K-snapshot v1 implementation: an immutable copy of the authoritative world after a tick.
    /// </summary>
    /// <remarks>
    /// Value rules: pig IDs are unique; position and velocity components are finite (NaN and
    /// infinities throw <see cref="ArgumentException"/>); -0f and +0f hash identically; every event
    /// has a defined kind and a non-empty DetailId, so default(SimEvent) is rejected; confirmed input
    /// ticks lie in [0, Tick] and refer to known pigs; private sections have unique keys.
    /// The world hash covers the tick, every field of every pig, confirmed input ticks, the tick's
    /// events in emission order and every private state section, which carries the shared RNG state.
    /// </remarks>
    public sealed class SimSnapshot : ISimSnapshot
    {
        internal const string HashDomain = "pig.k-snapshot.v1";

        private readonly PigSnapshot[] _pigs;
        private readonly long?[] _confirmedInputTicks;
        private readonly SimEvent[] _events;
        private readonly SimStateSection[] _privateState;

        public SimSnapshot(
            long tick,
            IEnumerable<PigSnapshot> pigs,
            IEnumerable<SimEvent>? events = null,
            IEnumerable<(int PigId, long InputTick)>? confirmedInputTicks = null,
            IEnumerable<SimStateSection>? privateState = null)
        {
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick), tick, "Tick must not be negative.");
            if (pigs == null) throw new ArgumentNullException(nameof(pigs));
            Tick = tick;

            _pigs = ToArray(pigs);
            Array.Sort(_pigs, (a, b) => a.Id.CompareTo(b.Id));
            for (int i = 0; i < _pigs.Length; i++)
            {
                if (i > 0 && _pigs[i - 1].Id == _pigs[i].Id)
                    throw new ArgumentException($"Duplicate pig ID {_pigs[i].Id}.", nameof(pigs));
                SnapshotRules.RequireFinite(_pigs[i].Position, nameof(pigs));
                SnapshotRules.RequireFinite(_pigs[i].Velocity, nameof(pigs));
            }

            _confirmedInputTicks = new long?[_pigs.Length];
            if (confirmedInputTicks != null)
            {
                foreach (var (pigId, inputTick) in confirmedInputTicks)
                {
                    int index = IndexOf(pigId);
                    if (index < 0)
                        throw new ArgumentException($"Confirmed input for unknown pig {pigId}.", nameof(confirmedInputTicks));
                    if (inputTick < 0 || inputTick > tick)
                        throw new ArgumentOutOfRangeException(nameof(confirmedInputTicks), inputTick,
                            $"Confirmed input tick for pig {pigId} must lie in [0, {tick}].");
                    if (_confirmedInputTicks[index].HasValue)
                        throw new ArgumentException($"Duplicate confirmed input for pig {pigId}.", nameof(confirmedInputTicks));
                    _confirmedInputTicks[index] = inputTick;
                }
            }

            _events = events == null ? Array.Empty<SimEvent>() : ToArray(events);
            foreach (var simEvent in _events) SnapshotRules.RequireValid(simEvent, nameof(events));

            _privateState = privateState == null ? Array.Empty<SimStateSection>() : ToArray(privateState);
            foreach (var section in _privateState)
            {
                if (section.Key == null)
                    throw new ArgumentException("default(SimStateSection) is not a valid section.", nameof(privateState));
            }
            Array.Sort(_privateState, (a, b) => string.CompareOrdinal(a.Key, b.Key));
            for (int i = 1; i < _privateState.Length; i++)
            {
                if (string.Equals(_privateState[i - 1].Key, _privateState[i].Key, StringComparison.Ordinal))
                    throw new ArgumentException($"Duplicate private state key '{_privateState[i].Key}'.", nameof(privateState));
            }

            Pigs = new ReadOnlyCollection<PigSnapshot>(_pigs);
            Events = new ReadOnlyCollection<SimEvent>(_events);
            PrivateState = new ReadOnlyCollection<SimStateSection>(_privateState);
        }

        public long Tick { get; }

        public IReadOnlyList<PigSnapshot> Pigs { get; }

        public IReadOnlyList<SimEvent> Events { get; }

        /// <summary>Host-only state sections in ascending ordinal key order.</summary>
        public IReadOnlyList<SimStateSection> PrivateState { get; }

        /// <exception cref="KeyNotFoundException">The snapshot has no pig with this ID.</exception>
        public long? GetConfirmedInputTick(int pigId)
        {
            int index = IndexOf(pigId);
            if (index < 0) throw new KeyNotFoundException($"No pig {pigId} in snapshot at tick {Tick}.");
            return _confirmedInputTicks[index];
        }

        /// <summary>Index of the pig in <see cref="Pigs"/>, or -1.</summary>
        public int IndexOf(int pigId)
        {
            int lo = 0, hi = _pigs.Length - 1;
            while (lo <= hi)
            {
                int mid = lo + ((hi - lo) >> 1);
                int id = _pigs[mid].Id;
                if (id == pigId) return mid;
                if (id < pigId) lo = mid + 1;
                else hi = mid - 1;
            }
            return -1;
        }

        public ulong ComputeWorldHash()
        {
            var h = WorldHasher.Start(HashDomain);
            h.Add(Tick);

            h.Add(_pigs.Length);
            for (int i = 0; i < _pigs.Length; i++)
            {
                var pig = _pigs[i];
                h.Add(pig.Id);
                h.Add(pig.Position.X);
                h.Add(pig.Position.Y);
                h.Add(pig.Position.Z);
                h.Add(pig.Velocity.X);
                h.Add(pig.Velocity.Y);
                h.Add(pig.Velocity.Z);
                h.Add(pig.ControllerPeerId);
                long? confirmed = _confirmedInputTicks[i];
                h.Add(confirmed.HasValue ? (byte)1 : (byte)0);
                if (confirmed.HasValue) h.Add(confirmed.Value);
            }

            h.Add(_events.Length);
            foreach (var simEvent in _events)
            {
                h.Add((int)simEvent.Kind);
                h.Add(simEvent.SubjectId);
                h.Add(simEvent.DetailId);
            }

            h.Add(_privateState.Length);
            foreach (var section in _privateState)
            {
                h.Add(section.Key);
                h.Add(section.Span);
            }

            return h.Finish();
        }

        private static T[] ToArray<T>(IEnumerable<T> source) => new List<T>(source).ToArray();
    }
}
