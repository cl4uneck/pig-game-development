using System;
using System.Numerics;
using Sim.Core.Snapshot;

namespace Sim.Core
{
    public sealed class ProbeMotion : IPigMotion
    {
        public static readonly ProbeMotion Instance = new();

        public static Vector3 Velocity(SimCommand input) => new(input.Arg0, 0, input.Arg1);

        public PigSnapshot Step(PigSnapshot pig, long tick, ReadOnlySpan<SimCommand> commands)
        {
            var velocity = commands.IsEmpty ? Vector3.Zero : Velocity(commands[commands.Length - 1]);
            return new PigSnapshot(pig.Id, pig.Position + velocity * (float)SimTick.SecondsPerTick,
                velocity, pig.ControllerPeerId);
        }
    }
}
