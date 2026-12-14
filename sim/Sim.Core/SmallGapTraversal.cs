using System;

namespace Sim.Core
{
    public sealed class SmallGapTraversal
    {
        public IntVector3Mm PositionMm { get; private set; }
        public bool IsComplete { get; private set; }

        public SmallGapTraversal(IntVector3Mm entryMm, IntVector3Mm exitMm,
            StageNoiseReceipt receipt, string eventId, NoiseSourceCell source)
        {
            PositionMm = entryMm;
        }

        public bool TryStart(int tick, PassageEdgeSpec edge, PigPassageProfile profile,
            PassageWorldContext world, ResolvedLoadout loadout, PigResourceState resources,
            bool useSqueeze, float baseDurationSeconds, float baseNoise) => throw new NotImplementedException();

        public bool Tick(int tick) => throw new NotImplementedException();
    }
}
