using System;
using System.Collections.Generic;

namespace Sim.Core
{
    public readonly struct SnoutProbeResult
    {
        // The default result represents a rejected probe and contributes no noise.
        public bool Accepted => ResponseId != null;
        public string? ResponseId { get; }
        public decimal NoiseContribution { get; }

        public SnoutProbeResult(string responseId, decimal noiseContribution)
        {
            if (string.IsNullOrWhiteSpace(responseId))
                throw new ArgumentException("A response ID is required.", nameof(responseId));
            if (noiseContribution < 0m)
                throw new ArgumentOutOfRangeException(nameof(noiseContribution));

            ResponseId = responseId;
            NoiseContribution = noiseContribution;
        }
    }

    public static class SnoutProbeInteraction
    {
        /// <summary>
        /// Resolves host-confirmed contact using fixture/content material feedback.
        /// Contact geometry and applying the returned noise belong to the caller;
        /// probing never changes the target's lock or passage state (R1).
        /// </summary>
        public static SnoutProbeResult Evaluate(
            bool contactConfirmed,
            string? materialId,
            IReadOnlyDictionary<string, SnoutProbeResult> materialResponses)
        {
            if (materialResponses == null)
                throw new ArgumentNullException(nameof(materialResponses));

            if (!contactConfirmed || string.IsNullOrWhiteSpace(materialId))
                return default;

            return materialResponses.TryGetValue(materialId, out SnoutProbeResult response)
                ? response
                : default;
        }
    }
}
