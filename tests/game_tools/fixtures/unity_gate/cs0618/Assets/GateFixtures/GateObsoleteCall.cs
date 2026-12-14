// Red fixture for tools/checks/unity_gate.py: copied into a temporary copy of game/, never into game/.
// The call below raises warning CS0618, and `unity recompile --strict` must fail on it (AGENTS.md 10.2).
using System;

namespace Pig.GateFixtures
{
    public static class GateObsoleteCall
    {
        [Obsolete("unity-gate fixture: CS0618 must fail unity recompile --strict")]
        public static int Old() => 1;
    }

    public static class GateObsoleteCaller
    {
        public static int Use() => GateObsoleteCall.Old();
    }
}
