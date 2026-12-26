using System;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    /// <summary>Host entry point for player deaths in the current K-snapshot tick.</summary>
    public static class PlayerDeathCommit
    {
        /// <summary>
        /// Pass the player instance registered in this exact <paramref name="lifecycle"/> (and same session)
        /// and the world backing its assignments; lookup is performed by <see cref="PlayerLifecycle.Player.PeerId"/>,
        /// which does not distinguish player instances from different sessions.
        /// The lifecycle schedules the controller change for the next tick.
        /// </summary>
        public static bool TryCommit(SimWorldState world, PlayerLifecycle lifecycle,
            PlayerLifecycle.Player player, DeathCause cause)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            if (lifecycle == null) throw new ArgumentNullException(nameof(lifecycle));
            if (player == null) throw new ArgumentNullException(nameof(player));

            // ReportDeath clears PigId when it releases the victim.
            if (player.PigId is not int pigId || !lifecycle.ReportDeath(player.PeerId, cause, world.Tick))
                return false;

            world.Emit(new SimEvent(SimEventKind.PigDied, pigId, DeathCauses.ToId(cause)));
            return true;
        }
    }
}
