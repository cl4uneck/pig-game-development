using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// R34: the three M3 death causes that have their own clip (ZR-16). Capture and other causes are Q11, not here.
    /// </summary>
    public enum DeathCause
    {
        ElectricFence = 0,
        Crush = 1,
        Fight = 2,
    }

    /// <summary>Stable snake_case ids used by content/sim/death_causes.json and death_clip.&lt;reason&gt;.</summary>
    public static class DeathCauses
    {
        private static readonly DeathCause[] AllCauses = { DeathCause.ElectricFence, DeathCause.Crush, DeathCause.Fight };

        /// <summary>All causes in declaration order.</summary>
        public static IReadOnlyList<DeathCause> All { get; } = Array.AsReadOnly(AllCauses);

        public static string ToId(DeathCause cause)
        {
            switch (cause)
            {
                case DeathCause.ElectricFence: return "electric_fence";
                case DeathCause.Crush: return "crush";
                case DeathCause.Fight: return "fight";
                default: throw new ArgumentOutOfRangeException(nameof(cause));
            }
        }

        /// <summary>Exact, case-sensitive match of a snake_case id.</summary>
        public static bool TryParse(string? id, out DeathCause cause)
        {
            foreach (var candidate in AllCauses)
            {
                if (string.Equals(ToId(candidate), id, StringComparison.Ordinal))
                {
                    cause = candidate;
                    return true;
                }
            }
            cause = default;
            return false;
        }

        public static bool IsDefined(DeathCause cause) => cause >= DeathCause.ElectricFence && cause <= DeathCause.Fight;
    }
}
