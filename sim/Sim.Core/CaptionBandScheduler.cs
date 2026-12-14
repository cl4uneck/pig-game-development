using System;
using System.Collections.Generic;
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
    /// Deterministic "which caption owns the band" rule from ZR-20.7. Time is integer milliseconds on
    /// the caller's clock and must not go backwards. Decision only: no text, no rendering.
    /// Boundary choices where the source is open: the 150 ms exit of worker_near is visual only and
    /// follows the 2000 ms hold (the band is free at hold end); a repeat at exactly the dedupe window
    /// is a new show; a waiting normal signal is shown when the band frees exactly at its deadline.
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
        private readonly int[] _lastAcceptedMs = new int[4];
        private readonly bool[] _everAccepted = new bool[4];
        private bool _active;
        private CaptionClass _activeClass;
        private int _activeStartMs;
        private int _activeEndMs;
        private int _fadeUntilMs = int.MinValue;
        private int _nowMs = int.MinValue;
        private int _seq;

        public IReadOnlyList<CaptionBandEvent> Log => _log;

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

        /// <summary>Feed a signal at <paramref name="nowMs"/>. Returns the log event describing the decision.</summary>
        public CaptionBandEvent Submit(CaptionClass captionClass, int nowMs)
        {
            AdvanceTo(nowMs);
            int cls = (int)captionClass;
            if (cls < 0 || cls > 3) throw new ArgumentOutOfRangeException(nameof(captionClass));

            int window = DedupeMs(captionClass);
            if (window > 0 && _everAccepted[cls] && nowMs - _lastAcceptedMs[cls] < window)
                return Record(nowMs, CaptionBandEventKind.Deduplicated, captionClass);

            if (_active && _activeClass == captionClass)
            {
                if (IsHigh(captionClass))
                {
                    // Same-class high restarts the timer, never a second caption.
                    _activeEndMs = nowMs + HoldMs(captionClass);
                    _lastAcceptedMs[cls] = nowMs;
                    _everAccepted[cls] = true;
                    return Record(nowMs, CaptionBandEventKind.Restarted, captionClass);
                }
                return Record(nowMs, CaptionBandEventKind.Deduplicated, captionClass);
            }

            for (int i = 0; i < _queue.Count; i++)
            {
                if (_queue[i].Class == captionClass)
                    return Record(nowMs, CaptionBandEventKind.Deduplicated, captionClass);
            }

            _lastAcceptedMs[cls] = nowMs;
            _everAccepted[cls] = true;

            if (!_active)
                return Show(captionClass, nowMs);

            if (IsHigh(captionClass) && !IsHigh(_activeClass))
            {
                Record(nowMs, CaptionBandEventKind.Preempted, _activeClass);
                return Show(captionClass, nowMs);
            }

            _queue.Add(new Pending(captionClass, nowMs, _seq++));
            return Record(nowMs, CaptionBandEventKind.Queued, captionClass);
        }

        /// <summary>Advance the clock and report what the band shows at <paramref name="nowMs"/>.</summary>
        public CaptionBandFrame Frame(int nowMs)
        {
            AdvanceTo(nowMs);
            if (_active)
                return new CaptionBandFrame(true, _activeClass, _activeStartMs, _activeEndMs, false);
            if (nowMs < _fadeUntilMs)
                return new CaptionBandFrame(true, CaptionClass.WorkerNear, _activeStartMs, _activeEndMs, true);
            return new CaptionBandFrame(false, CaptionClass.Alarm, 0, 0, false);
        }

        /// <summary>Stable digest of the log (FNV-1a 64), for determinism checks and replay hashes.</summary>
        public ulong Digest()
        {
            var sb = new StringBuilder();
            for (int i = 0; i < _log.Count; i++)
            {
                CaptionBandEvent e = _log[i];
                sb.Append(e.TimeMs).Append(':').Append((int)e.Kind).Append(':').Append((int)e.Class).Append(';');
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
            _activeEndMs = timeMs + HoldMs(captionClass);
            _fadeUntilMs = int.MinValue;
            return Record(timeMs, CaptionBandEventKind.Shown, captionClass);
        }

        private void AdvanceTo(int nowMs)
        {
            if (nowMs < _nowMs) throw new ArgumentException("Time must not go backwards.", nameof(nowMs));
            _nowMs = nowMs;

            while (true)
            {
                int expiryAt = int.MaxValue;
                int expiryIndex = -1;
                for (int i = 0; i < _queue.Count; i++)
                {
                    if (IsHigh(_queue[i].Class)) continue;
                    int deadline = _queue[i].EnqueuedMs + NormalMaxWaitMs;
                    if (deadline < expiryAt)
                    {
                        expiryAt = deadline;
                        expiryIndex = i;
                    }
                }

                // Band frees first on a tie, so a waiting normal signal at its exact deadline still shows.
                if (_active && _activeEndMs <= nowMs && _activeEndMs <= expiryAt)
                {
                    int t = _activeEndMs;
                    _active = false;
                    Record(t, CaptionBandEventKind.Expired, _activeClass);
                    if (_activeClass == CaptionClass.WorkerNear) _fadeUntilMs = t + WorkerNearFadeMs;
                    Drain(t);
                    continue;
                }

                if (expiryIndex >= 0 && expiryAt <= nowMs)
                {
                    Record(expiryAt, CaptionBandEventKind.Dropped, _queue[expiryIndex].Class);
                    _queue.RemoveAt(expiryIndex);
                    continue;
                }
                break;
            }
        }

        private void Drain(int timeMs)
        {
            if (_queue.Count == 0) return;
            int best = -1;
            for (int i = 0; i < _queue.Count; i++)
            {
                if (best < 0 || Rank(_queue[i]) < Rank(_queue[best])) best = i;
            }
            CaptionClass next = _queue[best].Class;
            _queue.RemoveAt(best);
            Show(next, timeMs);
        }

        // Lower is earlier: alarm, then other high in arrival order, then normal in arrival order.
        private static long Rank(Pending p)
        {
            long group = p.Class == CaptionClass.Alarm ? 0 : IsHigh(p.Class) ? 1 : 2;
            return group * 1_000_000L + p.Seq;
        }
    }
}
