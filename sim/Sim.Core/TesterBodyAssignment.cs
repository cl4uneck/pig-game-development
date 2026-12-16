using System;

namespace Sim.Core
{
    /// <summary>M3 R4–R7: the host's anonymous tester slot fixes the whole litter's profile across generations.</summary>
    public static class TesterBodyAssignment
    {
        public static string ForSlot(int testerSlot) => testerSlot switch
        {
            1 or 3 or 5 => "large",
            2 or 4 => "small",
            _ => throw new ArgumentOutOfRangeException(nameof(testerSlot), testerSlot, "Expected a tester slot from 1 to 5.")
        };
    }
}
