using System;

namespace Sim.Core
{
    public enum WoundSignal
    {
        RescueConfirmed = 1,
        RescueLost = 2
    }

    public enum WoundOutcome
    {
        Open,
        Rescued,
        RescueFailed
    }

    /// <summary>One open wound. The host supplies confirmations in authoritative order.</summary>
    public sealed class WoundResolution
    {
        public WoundOutcome Outcome { get; private set; } = WoundOutcome.Open;

        /// <returns>True only on the transition that requests a sibling from the litter relay.</returns>
        public bool Apply(WoundSignal signal)
        {
            if (Outcome != WoundOutcome.Open) return false;

            switch (signal)
            {
                case WoundSignal.RescueConfirmed:
                    Outcome = WoundOutcome.Rescued;
                    return false;
                case WoundSignal.RescueLost:
                    Outcome = WoundOutcome.RescueFailed;
                    return true;
                default:
                    throw new ArgumentOutOfRangeException(nameof(signal));
            }
        }
    }
}
