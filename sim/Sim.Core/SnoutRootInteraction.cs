namespace Sim.Core
{
    public enum RootSubstrate
    {
        Unknown,
        Concrete,
        Straw,
        Soil
    }

    /// <summary>
    /// Persistent rooting trace for one target. Passage requirements remain with the caller.
    /// </summary>
    public sealed class SnoutRootInteraction
    {
        public bool HasTrace { get; private set; }

        /// <summary>Apply one tick of host-confirmed contact and held input.</summary>
        public void Step(RootSubstrate material, bool hasContact, bool isHeld)
        {
            if (hasContact && isHeld && (material == RootSubstrate.Straw || material == RootSubstrate.Soil))
            {
                HasTrace = true;
            }
        }
    }
}
