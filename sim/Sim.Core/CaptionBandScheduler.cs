using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Sim.Core
{
    /// <summary>Class of a gameplay-critical sound caption (ZR-20.7).</summary>
    public enum CaptionClass
    {
        Alarm = 0,
        WorkerNear = 1,
        VoteOpen = 2,
        VoteResult = 3,
    }

    /// <summary>What the scheduler did with a submitted signal or with the band over time.</summary>
    public enum CaptionBandEventKind
    {
        Shown = 0,
        Restarted = 1,
        Queued = 2,
        Deduplicated = 3,
        Preempted = 4,
        Expired = 5,
        Dropped = 6,
    }

    /// <summary>One entry of the scheduler log. TimeMs is the moment the decision took effect.</summary>
    public readonly struct CaptionBandEvent
    {
        public CaptionBandEvent(int timeMs, CaptionBandEventKind kind, CaptionClass captionClass)
        {
            TimeMs = timeMs;
            Kind = kind;
            Class = captionClass;
        }

        public int TimeMs { get; }
        public CaptionBandEventKind Kind { get; }
        public CaptionClass Class { get; }
    }

    /// <summary>What the caption band shows at a moment. Not Visible means an empty band.</summary>
    public readonly struct CaptionBandFrame
    {
        public CaptionBandFrame(bool visible, CaptionClass captionClass, int startedAtMs, int holdEndMs, bool fading)
        {
            Visible = visible;
            Class = captionClass;
            StartedAtMs = startedAtMs;
            HoldEndMs = holdEndMs;
            Fading = fading;
        }

        public bool Visible { get; }
        public CaptionClass Class { get; }
        public int StartedAtMs { get; }
        public int HoldEndMs { get; }

        /// <summary>True only for worker_near during its 150 ms exit after the hold.</summary>
        public bool Fading { get; }
    }

    /// <summary>
    /// Delay record for a signal that waited in the queue: from arriving to its first frame on the
    /// band. PostFreeMs is the gap from the band freeing to the frame; zero here does not mean the
    /// 100 ms first-frame limit from the event was met.
    /// </summary>
    public readonly struct CaptionBandLatency
    {
        public CaptionBandLatency(CaptionClass captionClass, int eventMs, int shownMs, int postFreeMs)
        {
            Class = captionClass;
            EventMs = eventMs;
            ShownMs = shownMs;
            PostFreeMs = postFreeMs;
        }

        public CaptionClass Class { get; }

        /// <summary>The moment the signal arrived and was enqueued.</summary>
        public int EventMs { get; }

        /// <summary>The moment the signal first took the band.</summary>
        public int ShownMs { get; }

        /// <summary>From the band freeing to the frame (0 when the frame is the freeing moment).</summary>
        public int PostFreeMs { get; }

        /// <summary>ShownMs - EventMs: the waiting time the 100 ms limit is measured against.</summary>
        public int WaitMs => ShownMs - EventMs;
    }

    /// <summary>
    /// Deterministic "which caption owns the band" rule from ZR-20.7. Time is integer milliseconds on
    /// the caller's clock and must not go backwards. Decision only: no text, no rendering.
    /// Boundary choices where the source is open: the 150 ms exit of worker_near is visual only and
    /// follows the 2000 ms hold (the band is free at hold end); a repeat at exactly the dedupe window
    /// is a new show; a waiting normal signal is shown when the band frees exactly at its deadline.
    /// On one timestamp (a frame's arrivals, <see cref="SubmitBatch"/>) the finished show ends first,
    /// then arrivals are collected and deduplicated, then one signal is chosen: alarm, other high by
    /// arrival, then a current normal; the dedupe window of a waiting high counts from enqueueing
    /// (dev#1115, proposal for m3-muted-caption-timeline.md).
    /// </summary>
    public sealed class CaptionBandScheduler
    {
        public const int AlarmHoldMs = 2500;
        public const int WorkerNearHoldMs = 2000;
        public const int WorkerNearFadeMs = 150;
        public const int VoteOpenHoldMs = 2000;
        public const int VoteResultHoldMs = 2500;
        public const int DedupeWindowMs = 3000;
        public const int NormalMaxWaitMs = 500;

        private readonly struct Pending
        {
            public Pending(CaptionClass captionClass, int enqueuedMs, int seq)
            {
                Class = captionClass;
                EnqueuedMs = enqueuedMs;
                Seq = seq;
            }

            public CaptionClass Class { get; }
            public int EnqueuedMs { get; }
            public int Seq { get; }
        }

        private readonly List<Pending> _queue = new List<Pending>();
        private readonly List<CaptionBandEvent> _log = new List<CaptionBandEvent>();
        private readonly List<CaptionBandLatency> _latencies = new List<CaptionBandLatency>();
        private readonly int[] _lastAcceptedMs = new int[4];
        private readonly bool[] _everAccepted = new bool[4];
        private bool _active;
        private CaptionClass _activeClass;
        private int _activeStartMs;
        private long _activeEndMs;
        private long _fadeUntilMs = long.MinValue;
        private int _nowMs = int.MinValue;
        private int _seq;

        public IReadOnlyList<CaptionBandEvent> Log => _log;

        /// <summary>Waiting times of signals that took the band from the queue, in show order.</summary>
        public IReadOnlyList<CaptionBandLatency> Latencies => _latencies;

        public static bool IsHigh(CaptionClass captionClass) => captionClass != CaptionClass.WorkerNear;

        public static int HoldMs(CaptionClass captionClass)
        {
            switch (captionClass)
            {
                case CaptionClass.Alarm: return AlarmHoldMs;
                case CaptionClass.WorkerNear: return WorkerNearHoldMs;
                case CaptionClass.VoteOpen: return VoteOpenHoldMs;
                case CaptionClass.VoteResult: return VoteResultHoldMs;
                default: throw new ArgumentOutOfRangeException(nameof(captionClass));
            }
        }

        /// <summary>Dedupe window: 3000 ms for alarm and worker_near, 0 for votes (one open, one caption).</summary>
        public static int DedupeMs(CaptionClass captionClass)
            => captionClass == CaptionClass.Alarm || captionClass == CaptionClass.WorkerNear ? DedupeWindowMs : 0;

        /// <summary>Feed one signal at <paramref name="nowMs"/>. Returns the log event describing the decision.</summary>
        public CaptionBandEvent Submit(CaptionClass captionClass, int nowMs)
            => Step(nowMs, new[] { captionClass })[0];

        /// <summary>
        /// Feed all arrivals of one frame at <paramref name="nowMs"/>, in arrival order. The finished
        /// show ends first, arrivals are collected and deduplicated, then one signal is chosen from
        /// the queue and the arrivals together: alarm, other high by arrival, then a current normal.
        /// Returns one decision event per arrival, in arrival order.
        /// </summary>
        public CaptionBandEvent[] SubmitBatch(int nowMs, params CaptionClass[] arrivals)
        {
            if (arrivals == null) throw new ArgumentNullException(nameof(arrivals));
            return Step(nowMs, arrivals);
        }

        /// <summary>Advance the clock and report what the band shows at <paramref name="nowMs"/>.</summary>
        public CaptionBandFrame Frame(int nowMs)
        {
            Step(nowMs, Array.Empty<CaptionClass>());
            if (_active)
                return new CaptionBandFrame(true, _activeClass, _activeStartMs,
                    _activeEndMs > int.MaxValue ? int.MaxValue : (int)_activeEndMs, false);
            if (nowMs < _fadeUntilMs)
                return new CaptionBandFrame(true, CaptionClass.WorkerNear, _activeStartMs,
                    _activeEndMs > int.MaxValue ? int.MaxValue : (int)_activeEndMs, true);
            return new CaptionBandFrame(false, CaptionClass.Alarm, 0, 0, false);
        }

        // One decision point: resolve the past, expire the finished show, collect and deduplicate the
        // frame's arrivals, then choose one signal from the queue and the arrivals together.
        private CaptionBandEvent[] Step(int nowMs, CaptionClass[] arrivals)
        {
            if (nowMs < _nowMs) throw new ArgumentException("Time must not go backwards.", nameof(nowMs));
            _nowMs = nowMs;

            AdvancePast(nowMs);

            // The show that ends exactly now ends before anything else is decided.
            if (_active && _activeEndMs <= nowMs)
            {
                int t = (int)_activeEndMs;
                _active = false;
                Record(t, CaptionBandEventKind.Expired, _activeClass);
                if (_activeClass == CaptionClass.WorkerNear) _fadeUntilMs = (long)t + WorkerNearFadeMs;
            }

            var result = new CaptionBandEvent[arrivals.Length];
            var fresh = new List<Pending>();   // arrivals accepted as new, in arrival order
            var freshSlot = new List<int>();   // their indexes into result

            // Collect the frame's arrivals and filter repeats before choosing anything. The dedupe
            // window of a waiting high counts from enqueueing, not from the show.
            for (int i = 0; i < arrivals.Length; i++)
            {
                CaptionClass cls = ValidateClass(arrivals[i]);
                int c = (int)cls;
                int window = DedupeMs(cls);
                if (ContainsClass(fresh, cls) || ContainsClass(_queue, cls))
                    result[i] = Record(nowMs, CaptionBandEventKind.Deduplicated, cls);
                else if (window > 0 && _everAccepted[c] && (long)nowMs - _lastAcceptedMs[c] < window)
                    result[i] = Record(nowMs, CaptionBandEventKind.Deduplicated, cls);
                else if (_active && _activeClass == cls)
                {
                    if (IsHigh(cls))
                    {
                        // Same-class high restarts the timer, never a second caption.
                        _activeEndMs = (long)nowMs + HoldMs(cls);
                        _lastAcceptedMs[c] = nowMs;
                        _everAccepted[c] = true;
                        result[i] = Record(nowMs, CaptionBandEventKind.Restarted, cls);
                    }
                    else
                        result[i] = Record(nowMs, CaptionBandEventKind.Deduplicated, cls);
                }
                else
                {
                    _lastAcceptedMs[c] = nowMs;
                    _everAccepted[c] = true;
                    fresh.Add(new Pending(cls, nowMs, _seq++));
                    freshSlot.Add(i);
                }
            }

            Choose(nowMs, fresh, freshSlot, result);

            // The 500 ms deadline of a waiting normal: one last try, then dropped without return.
            for (int i = _queue.Count - 1; i >= 0; i--)
            {
                if (IsHigh(_queue[i].Class)) continue;
                if ((long)_queue[i].EnqueuedMs + NormalMaxWaitMs <= nowMs)
                {
                    Record(nowMs, CaptionBandEventKind.Dropped, _queue[i].Class);
                    _queue.RemoveAt(i);
                }
            }

            return result;
        }

        // Choose one signal from the queue and the fresh arrivals together.
        private void Choose(int nowMs, List<Pending> fresh, List<int> freshSlot, CaptionBandEvent[] result)
        {
            if (!_active)
            {
                // The band is free: the best-ranked candidate takes it now.
                int bestFresh = BestFresh(fresh, matchHighOnly: false);
                int bestQueue = BestQueue(matchHighOnly: false);
                if (bestFresh >= 0 && (bestQueue < 0 || Rank(fresh[bestFresh]) < Rank(_queue[bestQueue])))
                {
                    result[freshSlot[bestFresh]] = Show(fresh[bestFresh].Class, nowMs);
                    fresh.RemoveAt(bestFresh);
                    freshSlot.RemoveAt(bestFresh);
                }
                else if (bestQueue >= 0)
                {
                    Pending p = _queue[bestQueue];
                    _queue.RemoveAt(bestQueue);
                    ShowQueued(p, nowMs, nowMs);
                }
                // The rest of the arrivals wait in the queue.
                QueueFresh(nowMs, fresh, freshSlot, result);
                return;
            }

            // The band is busy. A high still takes it from a normal; high never displaces high.
            if (!IsHigh(_activeClass))
            {
                int bestFresh = BestFresh(fresh, matchHighOnly: true);
                int bestQueue = BestQueue(matchHighOnly: true);
                if (bestFresh >= 0 && (bestQueue < 0 || Rank(fresh[bestFresh]) < Rank(_queue[bestQueue])))
                {
                    Record(nowMs, CaptionBandEventKind.Preempted, _activeClass);
                    result[freshSlot[bestFresh]] = Show(fresh[bestFresh].Class, nowMs);
                    fresh.RemoveAt(bestFresh);
                    freshSlot.RemoveAt(bestFresh);
                }
                else if (bestQueue >= 0)
                {
                    Record(nowMs, CaptionBandEventKind.Preempted, _activeClass);
                    Pending p = _queue[bestQueue];
                    _queue.RemoveAt(bestQueue);
                    ShowQueued(p, nowMs, nowMs);
                }
            }

            // The rest of the arrivals wait in the queue.
            QueueFresh(nowMs, fresh, freshSlot, result);
        }

        private void QueueFresh(int nowMs, List<Pending> fresh, List<int> freshSlot, CaptionBandEvent[] result)
        {
            for (int i = 0; i < fresh.Count; i++)
            {
                _queue.Add(fresh[i]);
                result[freshSlot[i]] = Record(nowMs, CaptionBandEventKind.Queued, fresh[i].Class);
            }
        }

        private static int BestFresh(List<Pending> fresh, bool matchHighOnly)
        {
            int best = -1;
            for (int i = 0; i < fresh.Count; i++)
            {
                if (matchHighOnly && !IsHigh(fresh[i].Class)) continue;
                if (best < 0 || Rank(fresh[i]) < Rank(fresh[best])) best = i;
            }
            return best;
        }

        private int BestQueue(bool matchHighOnly)
        {
            int best = -1;
            for (int i = 0; i < _queue.Count; i++)
            {
                if (matchHighOnly && !IsHigh(_queue[i].Class)) continue;
                if (best < 0 || Rank(_queue[i]) < Rank(_queue[best])) best = i;
            }
            return best;
        }

        /// <summary>Stable digest of the log (FNV-1a 64), for determinism checks and replay hashes.</summary>
        public ulong Digest()
        {
            var sb = new StringBuilder();
            for (int i = 0; i < _log.Count; i++)
            {
                CaptionBandEvent e = _log[i];
                sb.Append(e.TimeMs.ToString(CultureInfo.InvariantCulture))
                    .Append(':')
                    .Append(((int)e.Kind).ToString(CultureInfo.InvariantCulture))
                    .Append(':')
                    .Append(((int)e.Class).ToString(CultureInfo.InvariantCulture))
                    .Append(';');
            }
            return StableHash.Fnv1a64(sb.ToString());
        }

        private CaptionBandEvent Record(int timeMs, CaptionBandEventKind kind, CaptionClass captionClass)
        {
            var e = new CaptionBandEvent(timeMs, kind, captionClass);
            _log.Add(e);
            return e;
        }

        private CaptionBandEvent Show(CaptionClass captionClass, int timeMs)
        {
            _active = true;
            _activeClass = captionClass;
            _activeStartMs = timeMs;
            _activeEndMs = (long)timeMs + HoldMs(captionClass);
            _fadeUntilMs = long.MinValue;
            return Record(timeMs, CaptionBandEventKind.Shown, captionClass);
        }

        private CaptionBandEvent ShowQueued(in Pending p, int timeMs, int freeMs)
        {
            CaptionBandEvent e = Show(p.Class, timeMs);
            _latencies.Add(new CaptionBandLatency(p.Class, p.EnqueuedMs, timeMs, timeMs - freeMs));
            return e;
        }

        private static CaptionClass ValidateClass(CaptionClass captionClass)
        {
            int cls = (int)captionClass;
            if (cls < 0 || cls > 3) throw new ArgumentOutOfRangeException(nameof(captionClass));
            return captionClass;
        }

        private static bool ContainsClass(List<Pending> list, CaptionClass captionClass)
        {
            for (int i = 0; i < list.Count; i++)
                if (list[i].Class == captionClass) return true;
            return false;
        }

        // Resolve everything strictly before nowMs: expire finished shows (the queue drains at the
        // freeing moment) and drop waiting normals past their 500 ms deadline. Events at nowMs itself
        // are decided by Step, after the frame's arrivals are collected.
        private void AdvancePast(int nowMs)
        {
            while (true)
            {
                long expiryAt = long.MaxValue;
                int expiryIndex = -1;
                for (int i = 0; i < _queue.Count; i++)
                {
                    if (IsHigh(_queue[i].Class)) continue;
                    long deadline = (long)_queue[i].EnqueuedMs + NormalMaxWaitMs;
                    if (deadline < expiryAt)
                    {
                        expiryAt = deadline;
                        expiryIndex = i;
                    }
                }

                // Band frees first on a tie, so a waiting normal signal at its exact deadline still shows.
                if (_active && _activeEndMs < nowMs && _activeEndMs <= expiryAt)
                {
                    int t = (int)_activeEndMs;
                    _active = false;
                    Record(t, CaptionBandEventKind.Expired, _activeClass);
                    if (_activeClass == CaptionClass.WorkerNear) _fadeUntilMs = (long)t + WorkerNearFadeMs;
                    Drain(t);
                    continue;
                }

                if (expiryIndex >= 0 && expiryAt < nowMs)
                {
                    Record((int)expiryAt, CaptionBandEventKind.Dropped, _queue[expiryIndex].Class);
                    _queue.RemoveAt(expiryIndex);
                    continue;
                }
                break;
            }
        }

        private void Drain(int timeMs)
        {
            int best = BestQueue(matchHighOnly: false);
            if (best < 0) return;
            Pending p = _queue[best];
            _queue.RemoveAt(best);
            ShowQueued(p, timeMs, timeMs);
        }

        // Lower is earlier: alarm, then other high in arrival order, then normal in arrival order.
        private static long Rank(Pending p)
        {
            long group = p.Class == CaptionClass.Alarm ? 0 : IsHigh(p.Class) ? 1 : 2;
            return group * 1_000_000L + p.Seq;
        }
    }
}
