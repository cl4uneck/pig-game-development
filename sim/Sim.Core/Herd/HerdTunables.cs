using System;
using System.Collections.Generic;

namespace Sim.Core.Herd
{
    /// <summary>
    /// Herd numbers (ADR-014 tunable keys, prefix "herd."). Defaults are T0 hypotheses for B5.1, not team
    /// decisions; the host may override any of them from content/tunables through <see cref="FromValues"/>.
    /// </summary>
    public sealed class HerdTunables
    {
        /// <summary>Key, default and allowed range of one tunable; content/tunables/herd must carry the same numbers.</summary>
        public readonly struct Spec
        {
            public readonly string Key;
            public readonly double Default, Min, Max;
            public Spec(string key, double value, double min, double max) => (Key, Default, Min, Max) = (key, value, min, max);
        }

        // Index order is the property order below. Units are in the key suffix.
        private static readonly Spec[] Specs =
        {
            new Spec("herd.neighbor_radius_m", 1.6, 0.5, 5.0),
            new Spec("herd.separation_radius_m", 0.75, 0.2, 2.0),
            new Spec("herd.max_speed_mps", 1.0, 0.3, 3.0), // body.move_speed_mps default (ZR-12)
            new Spec("herd.max_accel_mps2", 4.0, 0.5, 20.0),
            new Spec("herd.seek_gain_per_s", 2.0, 0.0, 10.0),
            new Spec("herd.separation_accel_mps2", 6.0, 0.0, 30.0),
            new Spec("herd.alignment_gain_per_s", 0.5, 0.0, 5.0),
            new Spec("herd.cohesion_gain_per_s2", 0.2, 0.0, 5.0),
            new Spec("herd.rank_yield_share", 0.5, 0.0, 1.0),
            new Spec("herd.waypoint_radius_m", 0.5, 0.1, 2.0),
            new Spec("herd.arrive_radius_m", 1.5, 0.3, 5.0),
            new Spec("herd.progress_epsilon_m", 0.05, 0.001, 1.0),
            new Spec("herd.repath_after_s", 2.0, 0.2, 10.0),
            new Spec("herd.ghost_after_s", 4.0, 0.5, 10.0),
            new Spec("herd.leader_lag_distance_m", 5.0, 1.0, 30.0),
            new Spec("herd.leader_wait_speed_factor", 0.6, 0.1, 1.0),
            new Spec("herd.stuck_limit_s", 10.0, 1.0, 60.0), // acceptance criterion 2.3: no pig stuck longer
            new Spec("herd.max_replans_per_tick", 4, 1, 64), // ADR-003 section 2: spread replans over ticks
        };

        private readonly float[] _values;

        private HerdTunables(float[] values) => _values = values;

        public static HerdTunables Default { get; } = FromValues(new Dictionary<string, double>());

        public static IReadOnlyList<Spec> Specifications => Specs;

        public static IReadOnlyList<string> Keys { get; } = Array.ConvertAll(Specs, s => s.Key);

        /// <summary>Missing keys keep their default. Unknown "herd." keys and values outside min..max throw.</summary>
        public static HerdTunables FromValues(IReadOnlyDictionary<string, double> values)
        {
            var result = new float[Specs.Length];
            var known = new HashSet<string>(StringComparer.Ordinal);
            for (int i = 0; i < Specs.Length; i++)
            {
                var spec = Specs[i];
                known.Add(spec.Key);
                double value = values.TryGetValue(spec.Key, out double given) ? given : spec.Default;
                if (!(value >= spec.Min && value <= spec.Max))
                    throw new ArgumentOutOfRangeException(nameof(values), $"{spec.Key} = {value} outside {spec.Min}..{spec.Max}");
                result[i] = (float)value;
            }
            foreach (var key in values.Keys)
                if (key.StartsWith("herd.", StringComparison.Ordinal) && !known.Contains(key))
                    throw new ArgumentException("Unknown herd tunable " + key, nameof(values));
            if (result[1] > result[0]) throw new ArgumentException("herd.separation_radius_m exceeds herd.neighbor_radius_m");
            if (result[13] < result[12]) throw new ArgumentException("herd.ghost_after_s is shorter than herd.repath_after_s");
            return new HerdTunables(result);
        }

        public float NeighborRadius => _values[0];
        public float SeparationRadius => _values[1];
        public float MaxSpeed => _values[2];
        public float MaxAccel => _values[3];
        public float SeekGain => _values[4];
        public float SeparationAccel => _values[5];
        public float AlignmentGain => _values[6];
        public float CohesionGain => _values[7];
        /// <summary>Share of a contact push moved from the higher rank onto the lower rank (ADR-003 yield priority).</summary>
        public float RankYieldShare => _values[8];
        public float WaypointRadius => _values[9];
        public float ArriveRadius => _values[10];
        public float ProgressEpsilon => _values[11];
        public float RepathAfterSeconds => _values[12];
        public float GhostAfterSeconds => _values[13];
        public float LeaderLagDistance => _values[14];
        public float LeaderWaitSpeedFactor => _values[15];
        public float StuckLimitSeconds => _values[16];
        /// <summary>Path queries a stuck pig may start per tick across the whole herd, in id order.</summary>
        public int MaxReplansPerTick => (int)_values[17];

        internal int Ticks(float seconds) => Math.Max(1, (int)SimTick.FromSeconds(seconds));
    }
}
