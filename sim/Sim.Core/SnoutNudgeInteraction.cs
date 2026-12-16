namespace Sim.Core
{
    /// <summary>Resolves the host-confirmed displacement of a snout nudge (R2).</summary>
    public static class SnoutNudgeInteraction
    {
        /// <summary>Applies the target's configured displacement when the current tick permits a nudge.</summary>
        /// <param name="position">The target's current position in millimetres.</param>
        /// <param name="displacement">The fixture's allowed displacement in millimetres in the push direction.</param>
        /// <param name="isMovable">Whether the target can be moved this tick.</param>
        /// <param name="requiresLargeBody">Whether the target requires the large body preset.</param>
        /// <param name="hasLargeBody">Whether the acting pig has the large body preset.</param>
        /// <param name="isHeld">Whether the nudge action is held.</param>
        /// <param name="hasConfirmedContact">Whether the host confirms braced contact this tick.</param>
        /// <param name="hasForwardStep">Whether the pig steps into the target this tick.</param>
        public static IntVector3Mm ResolvePosition(
            IntVector3Mm position,
            IntVector3Mm displacement,
            bool isMovable,
            bool requiresLargeBody,
            bool hasLargeBody,
            bool isHeld,
            bool hasConfirmedContact,
            bool hasForwardStep)
        {
            if (!isMovable || !isHeld || !hasConfirmedContact || !hasForwardStep
                || (requiresLargeBody && !hasLargeBody))
            {
                return position;
            }

            return position + displacement;
        }
    }
}
