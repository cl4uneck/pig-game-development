using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Session mode as seen by the pause policy (R27).</summary>
    public enum PlayMode
    {
        Solo = 0,
        OnlineHost = 1,
        OnlineGuest = 2,
    }

    /// <summary>Plain input for one pause decision. No dependency on vote/run state.</summary>
    public readonly struct PauseInput : IEquatable<PauseInput>
    {
        public long Tick { get; }
        public PlayMode Mode { get; }
        public bool OverlayOpen { get; }

        public PauseInput(long tick, PlayMode mode, bool overlayOpen)
        {
            Tick = tick;
            Mode = mode;
            OverlayOpen = overlayOpen;
        }

        public bool Equals(PauseInput other) =>
            Tick == other.Tick && Mode == other.Mode && OverlayOpen == other.OverlayOpen;

        public override bool Equals(object obj) => obj is PauseInput o && Equals(o);

        public override int GetHashCode() => unchecked((int)(Tick * 31 + (int)Mode * 3 + (OverlayOpen ? 1 : 0)));
    }

    /// <summary>Result of the pause policy for a single tick.</summary>
    public readonly struct PauseDecision : IEquatable<PauseDecision>
    {
        /// <summary>Whether the sim tick (and day clock, vote timers) advances this tick.</summary>
        public bool ShouldAdvanceTick { get; }

        /// <summary>Whether the pause overlay is shown locally.</summary>
        public bool OverlayVisible { get; }

        /// <summary>An open overlay never counts as a vote (R27); always false.</summary>
        public bool OverlayCountsAsVote => false;

        public PauseDecision(bool shouldAdvanceTick, bool overlayVisible)
        {
            ShouldAdvanceTick = shouldAdvanceTick;
            OverlayVisible = overlayVisible;
        }

        public bool Equals(PauseDecision other) =>
            ShouldAdvanceTick == other.ShouldAdvanceTick && OverlayVisible == other.OverlayVisible;

        public override bool Equals(object obj) => obj is PauseDecision o && Equals(o);

        public override int GetHashCode() => (ShouldAdvanceTick ? 2 : 0) | (OverlayVisible ? 1 : 0);
    }

    /// <summary>
    /// Pause policy (R27, R13). Solo: pause stops the sim tick and the game day clock.
    /// Online (host or guest): the pause menu is a local overlay; the host tick, day clock and
    /// vote timers keep running and an open overlay is not a vote. Stateless: the mode is read
    /// per tick, so a solo/online switch applies on the next tick and skipped ticks are never
    /// accumulated or replayed.
    /// </summary>
    public static class PausePolicy
    {
        public static bool ShouldAdvanceTick(PlayMode mode, bool overlayOpen) =>
            mode != PlayMode.Solo || !overlayOpen;

        public static PauseDecision Decide(PauseInput input) =>
            new PauseDecision(ShouldAdvanceTick(input.Mode, input.OverlayOpen), input.OverlayOpen);

        /// <summary>Stable FNV-1a hash of the decision sequence for replay checks.</summary>
        public static ulong HashDecisions(IReadOnlyList<PauseInput> inputs)
        {
            ulong hash = StableHash.FnvOffsetBasis;
            Span<byte> buf = stackalloc byte[10];
            for (int i = 0; i < inputs.Count; i++)
            {
                PauseInput input = inputs[i];
                PauseDecision d = Decide(input);
                long t = input.Tick;
                for (int b = 0; b < 8; b++) buf[b] = (byte)(t >> (8 * b));
                buf[8] = (byte)input.Mode;
                buf[9] = (byte)((d.ShouldAdvanceTick ? 1 : 0) | (d.OverlayVisible ? 2 : 0) | (d.OverlayCountsAsVote ? 4 : 0));
                hash = StableHash.Fnv1a64(buf, hash);
            }
            return hash;
        }
    }
}
