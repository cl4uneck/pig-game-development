using System;
using System.Numerics;
using System.Text;

namespace Sim.Core.Snapshot
{
    /// <summary>
    /// Value rules shared by the snapshot, its serializer and the world state.
    /// Floats: NaN and infinities are rejected, so equal snapshots always compare equal;
    /// -0f and +0f are equal values and hash identically (see <see cref="CanonicalBits"/>).
    /// </summary>
    internal static class SnapshotRules
    {
        /// <summary>Strict UTF-8: unpaired surrogates and invalid bytes throw instead of becoming U+FFFD.</summary>
        public static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);

        public static void RequireFinite(Vector3 value, string paramName)
        {
            if (!IsFinite(value))
                throw new ArgumentException($"Vector components must be finite, got {value}.", paramName);
        }

        public static bool IsFinite(Vector3 value) => IsFinite(value.X) && IsFinite(value.Y) && IsFinite(value.Z);

        public static bool IsFinite(float value) => !float.IsNaN(value) && !float.IsInfinity(value);

        /// <summary>IEEE-754 bits with -0f folded into +0f. Only finite values reach the hash.</summary>
        public static int CanonicalBits(float value)
        {
            if (!IsFinite(value)) throw new InvalidOperationException("Non-finite float in snapshot state.");
            return value == 0f ? 0 : BitConverter.SingleToInt32Bits(value);
        }

        /// <summary>Event detail IDs and section keys: non-null, non-empty, valid UTF-8.</summary>
        public static void RequireStableCode(string? code, string paramName)
        {
            if (code == null) throw new ArgumentNullException(paramName);
            if (code.Length == 0) throw new ArgumentException("Stable code must not be empty.", paramName);
            try
            {
                Utf8.GetByteCount(code);
            }
            catch (EncoderFallbackException e)
            {
                throw new ArgumentException("Stable code must be valid UTF-16 text.", paramName, e);
            }
        }

        public static void RequireValid(SimEvent simEvent, string paramName)
        {
            if (!Enum.IsDefined(typeof(SimEventKind), simEvent.Kind))
                throw new ArgumentException($"Unknown event kind {(int)simEvent.Kind}.", paramName);
            if (simEvent.DetailId == null)
                throw new ArgumentException("Event DetailId is null; default(SimEvent) is not a valid event.", paramName);
            RequireStableCode(simEvent.DetailId, paramName);
        }
    }
}
