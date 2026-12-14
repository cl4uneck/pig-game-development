using System;

namespace Sim.Core
{
    /// <summary>Single outcome of a death clip: skip and natural end lead to the same transition (R19, R34).</summary>
    public enum DeathClipEvent
    {
        None = 0,
        ProceedToSiblingChoice = 1,
    }

    /// <summary>
    /// R34 timing of a death clip in sim ticks (death_clip.*, killtest-spec section 6). Block lengths
    /// (card, impact, cause readability) only check the budget; the frames themselves are Unity (2.7).
    /// </summary>
    public sealed class DeathClipTimeline
    {
        public const double DefaultTotalMaxSeconds = 3.5;
        public const double DefaultSkipAfterSeconds = 0.5;
        public const double DefaultCardSeconds = 1.0;
        public const double DefaultImpactMaxSeconds = 0.6;
        public const double DefaultCauseReadableMaxSeconds = 1.5;

        public long TotalMaxTicks { get; }
        public long SkipAfterTicks { get; }
        public long CardTicks { get; }
        public long ImpactMaxTicks { get; }
        public long CauseReadableMaxTicks { get; }

        public DeathClipTimeline(
            double totalMaxSeconds = DefaultTotalMaxSeconds,
            double skipAfterSeconds = DefaultSkipAfterSeconds,
            double cardSeconds = DefaultCardSeconds,
            double impactMaxSeconds = DefaultImpactMaxSeconds,
            double causeReadableMaxSeconds = DefaultCauseReadableMaxSeconds)
        {
            TotalMaxTicks = ToTicksFloor(totalMaxSeconds, nameof(totalMaxSeconds));
            SkipAfterTicks = ToTicksCeiling(skipAfterSeconds, nameof(skipAfterSeconds));
            CardTicks = ToTicks(cardSeconds, nameof(cardSeconds));
            ImpactMaxTicks = ToTicks(impactMaxSeconds, nameof(impactMaxSeconds));
            CauseReadableMaxTicks = ToTicks(causeReadableMaxSeconds, nameof(causeReadableMaxSeconds));

            if (TotalMaxTicks <= 0)
                throw new ArgumentOutOfRangeException(nameof(totalMaxSeconds), "death_clip.total_max_s must be positive.");
            if (SkipAfterTicks >= TotalMaxTicks)
                throw new ArgumentOutOfRangeException(nameof(skipAfterSeconds),
                    "death_clip.skip_after_s must be less than death_clip.total_max_s.");

            double blocksSeconds = impactMaxSeconds + causeReadableMaxSeconds + cardSeconds;
            if (blocksSeconds > totalMaxSeconds + SecondsEpsilon)
                throw new ArgumentException(
                    $"death_clip: impact_max_s + cause_readable_max_s + card_s ({blocksSeconds} s) exceeds " +
                    $"total_max_s ({totalMaxSeconds} s).", nameof(totalMaxSeconds));
        }

        /// <summary>
        /// Starts the clip for one viewer. Only the dead player's own client can skip; skipping is local
        /// and never changes another viewer's playback (R34).
        /// </summary>
        public DeathClipPlayback Start(DeathCause cause, long startTick, bool isLocalVictim)
        {
            if (!DeathCauses.IsDefined(cause)) throw new ArgumentOutOfRangeException(nameof(cause));
            if (startTick < 0) throw new ArgumentOutOfRangeException(nameof(startTick));
            return new DeathClipPlayback(this, cause, startTick, isLocalVictim);
        }

        private const double SecondsEpsilon = 1e-9;

        /// <summary>Nearest whole tick; avoids floor artifacts such as 0.3 * 30 = 8.999...</summary>
        private static long ToTicks(double seconds, string name)
        {
            CheckSeconds(seconds, name);
            return (long)Math.Round(seconds * SimTick.Hz, MidpointRounding.AwayFromZero);
        }

        /// <summary>Last tick not later than the limit (a maximum must never be exceeded).</summary>
        private static long ToTicksFloor(double seconds, string name)
        {
            CheckSeconds(seconds, name);
            return (long)Math.Floor(seconds * SimTick.Hz + SecondsEpsilon);
        }

        /// <summary>First tick at or after the threshold (a minimum must never be undercut).</summary>
        private static long ToTicksCeiling(double seconds, string name)
        {
            CheckSeconds(seconds, name);
            return (long)Math.Ceiling(seconds * SimTick.Hz - SecondsEpsilon);
        }

        private static void CheckSeconds(double seconds, string name)
        {
            if (double.IsNaN(seconds) || double.IsInfinity(seconds) || seconds < 0)
                throw new ArgumentOutOfRangeException(name);
        }
    }

    /// <summary>One viewer's playback of a death clip. Emits ProceedToSiblingChoice exactly once.</summary>
    public sealed class DeathClipPlayback
    {
        private readonly DeathClipTimeline _timeline;

        public DeathCause Cause { get; }
        public long StartTick { get; }
        public bool IsLocalVictim { get; }
        public long EndTick => StartTick + _timeline.TotalMaxTicks;
        public long SkipAvailableTick => StartTick + _timeline.SkipAfterTicks;

        public bool IsFinished { get; private set; }
        public bool WasSkipped { get; private set; }

        /// <summary>Tick of the transition; the end tick if the clip ran out, even when noticed later.</summary>
        public long? FinishedTick { get; private set; }

        internal DeathClipPlayback(DeathClipTimeline timeline, DeathCause cause, long startTick, bool isLocalVictim)
        {
            _timeline = timeline;
            Cause = cause;
            StartTick = startTick;
            IsLocalVictim = isLocalVictim;
        }

        public bool CanSkip(long tick)
        {
            CheckTick(tick);
            return IsLocalVictim && !IsFinished && tick >= SkipAvailableTick && tick < EndTick;
        }

        /// <summary>Advances to <paramref name="tick"/>; returns the transition once when the clip ends.</summary>
        public DeathClipEvent Update(long tick)
        {
            CheckTick(tick);
            if (IsFinished || tick < EndTick) return DeathClipEvent.None;
            return Finish(EndTick, skipped: false);
        }

        /// <summary>
        /// Skip request from this viewer. Rejected (None) before skip_after_s or for non-victims; past the
        /// end it behaves like Update, so repeated or late skips never yield a second event.
        /// </summary>
        public DeathClipEvent Skip(long tick)
        {
            CheckTick(tick);
            if (IsFinished) return DeathClipEvent.None;
            if (tick >= EndTick) return Update(tick);
            if (!CanSkip(tick)) return DeathClipEvent.None;
            return Finish(tick, skipped: true);
        }

        private DeathClipEvent Finish(long tick, bool skipped)
        {
            IsFinished = true;
            WasSkipped = skipped;
            FinishedTick = tick;
            return DeathClipEvent.ProceedToSiblingChoice;
        }

        private void CheckTick(long tick)
        {
            if (tick < StartTick) throw new ArgumentOutOfRangeException(nameof(tick));
        }
    }
}
