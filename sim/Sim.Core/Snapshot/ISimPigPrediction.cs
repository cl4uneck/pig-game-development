using System.Collections.Generic;

namespace Sim.Core.Snapshot
{
    /// <summary>Local prediction and reconciliation for the client's own pig (ADR-002 §6).</summary>
    public interface ISimPigPrediction
    {
        /// <summary>
        /// Replay one owned pig from its authoritative state at snapshot.Tick through throughTick.
        /// The caller supplies only this pig's unconfirmed commands for the current controller,
        /// strictly after snapshot.Tick and at or before throughTick, ordered by CommandQueue.Order.
        /// With no elapsed ticks, return the authoritative pig state.
        /// </summary>
        /// <remarks>
        /// Use the same movement rules as the host. Return local predicted state while preserving
        /// the pig ID and controller. Replay leaves the authoritative world, its event stream and
        /// all shared RNG streams untouched. Any randomness needed for replay must be pig-local
        /// and reproducible from the same authoritative baseline and input.
        /// </remarks>
        PigSnapshot ReplayOwnedPig(
            ISimSnapshot snapshot, int pigId, long throughTick, IReadOnlyList<SimCommand> commands);
    }
}
