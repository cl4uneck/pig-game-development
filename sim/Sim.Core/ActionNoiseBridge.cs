using System;

namespace Sim.Core
{
    /// <summary>
    /// Passes a confirmed snout or ability action into <see cref="StageNoiseReceipt.Confirm"/> exactly once.
    /// Base noise (action.base_noise) and the trait multiplier (trait.broad_snout.noise_mult) are supplied
    /// by the caller from content/tunables; no number is hard-coded here. How the counter affects workers is
    /// not defined (Q13) and is not implemented.
    /// </summary>
    public sealed class ActionNoiseBridge
    {
        private readonly StageNoiseReceipt _receipt;
        private readonly decimal _baseNoise;
        private readonly decimal _broadSnoutMultiplier;

        public ActionNoiseBridge(StageNoiseReceipt receipt, decimal baseNoise, decimal broadSnoutNoiseMultiplier)
        {
            _receipt = receipt ?? throw new ArgumentNullException(nameof(receipt));
            if (baseNoise < 0m) throw new ArgumentOutOfRangeException(nameof(baseNoise));
            if (broadSnoutNoiseMultiplier < 0m) throw new ArgumentOutOfRangeException(nameof(broadSnoutNoiseMultiplier));
            _baseNoise = baseNoise;
            _broadSnoutMultiplier = broadSnoutNoiseMultiplier;
        }

        public decimal BaseNoise => _baseNoise;
        public decimal BroadSnoutNoiseMultiplier => _broadSnoutMultiplier;

        /// <summary>Noise one action adds to the stage counter for the given trait state.</summary>
        public decimal NoiseFor(bool hasBroadSnout) => _baseNoise * (hasBroadSnout ? _broadSnoutMultiplier : 1m);

        /// <summary>Delivers a confirmed action. A repeat of the same ID and cell is a Duplicate; another cell is a PlaceMismatch.</summary>
        public NoiseReceiptOutcome Deliver(string eventId, NoiseSourceCell source, int tick, bool hasBroadSnout)
        {
            return _receipt.Confirm(eventId, source, tick, _baseNoise, hasBroadSnout ? _broadSnoutMultiplier : 1m);
        }
    }
}
