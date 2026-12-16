using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Bridge from audio subtitle events to the caption band scheduler (ZR-20.7).
    /// Maps approved critical a11y subtitle keys to CaptionClass and converts sim ticks to ms.
    /// Decision only: no text, no rendering.
    /// </summary>
    public static class AudioCaptionBridge
    {
        public const string KeyWorkerAlarm = "a11y.sub.sfx.worker.alarm";
        public const string KeyWorkerNear = "a11y.sub.sfx.worker.near";
        public const string KeyVoteOpen = "a11y.sub.sfx.vote.open";
        public const string KeyVoteResult = "a11y.sub.sfx.vote.result.res";

        /// <summary>Candidate key outside the approved ZR-20.7 minimum: never forwarded.</summary>
        public const string KeyFeedingSignal = "a11y.sub.sfx.feeding.signal";

        /// <summary>Explicit key to class table (the only copy of the key list in code).</summary>
        public static IReadOnlyDictionary<string, CaptionClass> KeyMap { get; } = new Dictionary<string, CaptionClass>
        {
            { KeyWorkerAlarm, CaptionClass.Alarm },
            { KeyWorkerNear, CaptionClass.WorkerNear },
            { KeyVoteOpen, CaptionClass.VoteOpen },
            { KeyVoteResult, CaptionClass.VoteResult },
        };

        /// <summary>Tick to whole milliseconds: tick * 1000 / Hz in integers (floor), no accumulated error.</summary>
        public static int TickToMs(long tick)
        {
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick));
            return checked((int)(tick * 1000L / SimTick.Hz));
        }

        /// <summary>
        /// Forward one event. Returns the scheduler decision, or null when the event is not forwarded
        /// (not gameplay-critical, or the unapproved feeding key). Unknown critical key throws.
        /// </summary>
        public static CaptionBandEvent? Submit(CaptionBandScheduler scheduler, in SubtitleCueEvent e)
        {
            if (scheduler == null) throw new ArgumentNullException(nameof(scheduler));
            if (!e.IsGameplayCritical) return null;
            if (e.SubtitleKey == KeyFeedingSignal) return null;
            if (e.SubtitleKey == null || !KeyMap.TryGetValue(e.SubtitleKey, out CaptionClass cls))
                throw new ArgumentException(
                    "Unknown critical subtitle key '" + (e.SubtitleKey ?? "<null>") +
                    "': add it to AudioCaptionBridge.KeyMap or mark the cue non-critical.",
                    nameof(e));
            return scheduler.Submit(cls, TickToMs(e.Tick));
        }

        /// <summary>Forward all events of a tick in order; returns decisions of forwarded events only.</summary>
        public static IReadOnlyList<CaptionBandEvent> SubmitAll(CaptionBandScheduler scheduler, AudioTickResult result)
        {
            if (result == null) throw new ArgumentNullException(nameof(result));
            var list = new List<CaptionBandEvent>();
            foreach (SubtitleCueEvent e in result.SubtitleEvents)
            {
                CaptionBandEvent? d = Submit(scheduler, e);
                if (d.HasValue) list.Add(d.Value);
            }
            return list;
        }
    }
}
