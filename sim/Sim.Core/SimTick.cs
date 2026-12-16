namespace Sim.Core
{
    /// <summary>Fixed simulation clock. The sim tick is also the network tick (ADR-003).</summary>
    public sealed class SimTick
    {
        public const int Hz = 30;
        public const double SecondsPerTick = 1.0 / Hz;

        public long Current { get; private set; }

        public SimTick(long start = 0)
        {
            if (start < 0) throw new System.ArgumentOutOfRangeException(nameof(start));
            Current = start;
        }

        public long Advance() => ++Current;

        public static long FromSeconds(double seconds) => (long)System.Math.Floor(seconds * Hz);

        public static double ToSeconds(long tick) => tick * SecondsPerTick;
    }
}
