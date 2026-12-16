using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Source cell of a confirmed sound. Not derived from the stage total (R2).</summary>
    public readonly struct NoiseSourceCell : IEquatable<NoiseSourceCell>
    {
        public int X { get; }
        public int Y { get; }
        public NoiseSourceCell(int x, int y) { X = x; Y = y; }
        public bool Equals(NoiseSourceCell other) => X == other.X && Y == other.Y;
        public override bool Equals(object? obj) => obj is NoiseSourceCell other && Equals(other);
        public override int GetHashCode() => unchecked(X * 397 ^ Y);
        public static bool operator ==(NoiseSourceCell a, NoiseSourceCell b) => a.Equals(b);
        public static bool operator !=(NoiseSourceCell a, NoiseSourceCell b) => !a.Equals(b);
    }

    /// <summary>One local stimulus: unique event ID, source cell, tick and the applied noise value.</summary>
    public readonly struct NoiseStimulus : IEquatable<NoiseStimulus>
    {
        public string EventId { get; }
        public NoiseSourceCell Source { get; }
        public int Tick { get; }
        public decimal AppliedNoise { get; }

        public NoiseStimulus(string eventId, NoiseSourceCell source, int tick, decimal appliedNoise)
        {
            EventId = eventId;
            Source = source;
            Tick = tick;
            AppliedNoise = appliedNoise;
        }

        public bool Equals(NoiseStimulus other) => EventId == other.EventId && Source == other.Source
            && Tick == other.Tick && AppliedNoise == other.AppliedNoise;
        public override bool Equals(object? obj) => obj is NoiseStimulus other && Equals(other);
        public override int GetHashCode() => unchecked((int)StableHash.Mix64(StableHash.Mix64(StableHash.Fnv1a64(EventId) ^ (ulong)Source.X ^ ((ulong)Source.Y << 32)) ^ (ulong)Tick));
    }

    public enum NoiseReceiptOutcome
    {
        /// <summary>First delivery: the stimulus is recorded and the counter changed once.</summary>
        Applied,
        /// <summary>Repeat delivery of the same ID and place: nothing changes.</summary>
        Duplicate,
        /// <summary>Same ID with a different place: diagnosed, nothing changes.</summary>
        PlaceMismatch,
    }

    /// <summary>
    /// Links each confirmed noise contribution to its source cell by a stage-unique event ID (R2, R36).
    /// The stage counter changes once per ID; a hearing radius is not defined here.
    /// </summary>
    public sealed class StageNoiseReceipt
    {
        private readonly StageNoiseCounter _counter;
        private readonly Dictionary<string, NoiseStimulus> _byId = new Dictionary<string, NoiseStimulus>(StringComparer.Ordinal);
        private readonly List<NoiseStimulus> _stimuli = new List<NoiseStimulus>();
        private readonly List<string> _diagnostics = new List<string>();

        public StageNoiseReceipt(StageNoiseCounter counter)
        {
            _counter = counter ?? throw new ArgumentNullException(nameof(counter));
        }

        /// <summary>Stimuli in delivery order, one per applied event ID.</summary>
        public IReadOnlyList<NoiseStimulus> Stimuli => _stimuli;

        /// <summary>The stage counter this receipt feeds.</summary>
        public StageNoiseCounter Counter => _counter;

        /// <summary>One line per place mismatch, in delivery order.</summary>
        public IReadOnlyList<string> Diagnostics => _diagnostics;

        /// <summary>Replaces the recorded receipts; the caller validates uniqueness and order first.</summary>
        internal void Adopt(IReadOnlyList<NoiseStimulus> stimuli, IReadOnlyList<string> diagnostics)
        {
            _byId.Clear();
            _stimuli.Clear();
            _diagnostics.Clear();
            for (int i = 0; i < stimuli.Count; i++)
            {
                NoiseStimulus stimulus = stimuli[i];
                _byId[stimulus.EventId] = stimulus;
                _stimuli.Add(stimulus);
            }
            for (int i = 0; i < diagnostics.Count; i++) _diagnostics.Add(diagnostics[i]);
        }

        /// <summary>The caller passes the multiplier once; it is applied exactly once per new ID.</summary>
        public NoiseReceiptOutcome Confirm(string eventId, NoiseSourceCell source, int tick,
            decimal actionNoise, decimal noiseMultiplier = 1m)
        {
            if (string.IsNullOrEmpty(eventId)) throw new ArgumentException("Event ID is required.", nameof(eventId));

            if (_byId.TryGetValue(eventId, out NoiseStimulus known))
            {
                if (known.Source == source) return NoiseReceiptOutcome.Duplicate;
                _diagnostics.Add($"place mismatch for '{eventId}': recorded ({known.Source.X},{known.Source.Y}), got ({source.X},{source.Y}) at tick {tick}");
                return NoiseReceiptOutcome.PlaceMismatch;
            }

            // Validate first so a rejected call leaves no receipt behind.
            if (actionNoise < 0m) throw new ArgumentOutOfRangeException(nameof(actionNoise));
            if (noiseMultiplier < 0m) throw new ArgumentOutOfRangeException(nameof(noiseMultiplier));

            // Record the receipt before the counter changes: AddNoise raises NoiseThresholdCrossed
            // synchronously, so a re-entrant Confirm of the same ID sees Duplicate, and an exception
            // thrown by a handler cannot lose the receipt. The counter advances its threshold index
            // before invoking handlers, so after such an exception the noise stays applied once and
            // a redelivery of the same ID yields Duplicate.
            var stimulus = new NoiseStimulus(eventId, source, tick, actionNoise * noiseMultiplier);
            _byId.Add(eventId, stimulus);
            _stimuli.Add(stimulus);
            _counter.AddNoise(actionNoise, noiseMultiplier);
            return NoiseReceiptOutcome.Applied;
        }

        /// <summary>A new stage allows IDs to repeat. Resets the counter and the receipts.</summary>
        public void OnStageChanged()
        {
            _counter.OnStageChanged();
            _byId.Clear();
            _stimuli.Clear();
            _diagnostics.Clear();
        }
    }
}
