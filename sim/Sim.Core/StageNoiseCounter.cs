using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Sim.Core
{
    /// <summary>One counter shared by the party. The caller supplies action and trait data (R36).</summary>
    public sealed class StageNoiseCounter
    {
        private decimal[] _thresholds;
        private int _nextThreshold;

        public decimal Noise { get; private set; }
        public decimal Alertness { get; private set; }

        /// <summary>Configured thresholds in ascending order.</summary>
        public IReadOnlyList<decimal> Thresholds => Array.AsReadOnly(_thresholds);

        /// <summary>Number of thresholds already crossed in the current stage.</summary>
        public int CrossedThresholdCount => _nextThreshold;

        /// <summary>Reports the threshold itself, independent of which player crossed it.</summary>
        public event Action<decimal>? NoiseThresholdCrossed;

        public StageNoiseCounter(params decimal[] thresholds)
        {
            if (thresholds == null) throw new ArgumentNullException(nameof(thresholds));
            var unique = new SortedSet<decimal>(thresholds);
            _thresholds = new decimal[unique.Count];
            unique.CopyTo(_thresholds);
            if (_thresholds.Length > 0 && _thresholds[0] <= 0m)
                throw new ArgumentOutOfRangeException(nameof(thresholds));
        }

        // Caller validates the decoded snapshot state before constructing or adopting it.
        internal StageNoiseCounter(decimal[] thresholds, decimal noise, decimal alertness, int nextThresholdIndex)
        {
            _thresholds = thresholds;
            Noise = noise;
            Alertness = alertness;
            _nextThreshold = nextThresholdIndex;
        }

        /// <summary>Replaces the whole state without raising NoiseThresholdCrossed for old crossings.</summary>
        internal void Adopt(decimal[] thresholds, decimal noise, decimal alertness, int nextThresholdIndex)
        {
            _thresholds = thresholds;
            Noise = noise;
            Alertness = alertness;
            _nextThreshold = nextThresholdIndex;
        }

        public void AddNoise(decimal actionNoise, decimal noiseMultiplier = 1m)
        {
            if (actionNoise < 0m) throw new ArgumentOutOfRangeException(nameof(actionNoise));
            if (noiseMultiplier < 0m) throw new ArgumentOutOfRangeException(nameof(noiseMultiplier));

            Noise += actionNoise * noiseMultiplier;
            while (_nextThreshold < _thresholds.Length && _thresholds[_nextThreshold] <= Noise)
            {
                decimal threshold = _thresholds[_nextThreshold++];
                NoiseThresholdCrossed?.Invoke(threshold);
            }
        }

        /// <summary>Only the caller decides when to apply an alertness penalty (R30).</summary>
        public void AddAlertness(decimal amount)
        {
            if (amount < 0m) throw new ArgumentOutOfRangeException(nameof(amount));
            Alertness += amount;
        }

        public void OnStageChanged()
        {
            Noise = 0m;
            _nextThreshold = 0;
        }

        public ulong StateHash()
        {
            // G29 removes trailing zeros so equal decimal values have identical encodings.
            var state = new StringBuilder();
            state.Append(Noise.ToString("G29", CultureInfo.InvariantCulture));
            state.Append('|').Append(Alertness.ToString("G29", CultureInfo.InvariantCulture));
            state.Append('|').Append(_nextThreshold.ToString(CultureInfo.InvariantCulture));
            for (int i = 0; i < _thresholds.Length; i++)
                state.Append('|').Append(_thresholds[i].ToString("G29", CultureInfo.InvariantCulture));
            return StableHash.Fnv1a64(state.ToString());
        }
    }
}
