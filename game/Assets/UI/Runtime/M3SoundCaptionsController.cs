using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using UnityEngine;
using UnityEngine.UIElements;

namespace Pig.UI.M3
{
    public enum M3Direction8 { N, NE, E, SE, S, SW, W, NW }
    public enum M3Direction4 { N, E, S, W }
    public enum M3CaptionPriority { Normal = 1, High = 2 }
    public enum M3VoteOutcome { None = 0, Passed = 1, Rejected = 2 }

    /// <summary>Timing and priority rule for a single gameplay_critical caption (ZR-20.7 / audio bank).</summary>
    public sealed class M3CaptionRule
    {
        public string Key { get; }
        public M3CaptionPriority Priority { get; }
        public double DedupeSeconds { get; }
        public double HoldSeconds { get; }
        public bool UsesDirection { get; }

        public M3CaptionRule(string key, M3CaptionPriority priority, double dedupeSeconds, double holdSeconds, bool usesDirection)
        {
            Key = key ?? throw new ArgumentNullException(nameof(key));
            Priority = priority;
            DedupeSeconds = Math.Max(0.0, dedupeSeconds);
            HoldSeconds = Math.Max(0.0, holdSeconds);
            UsesDirection = usesDirection;
        }
    }

    /// <summary>
    /// gameplay_critical sound caption strip (ZR-20.7). Only audible-cue captions from the approved whitelist
    /// are shown; directions are folded 8 -> 4 and drawn as vector icons (never relying on color or fonts alone).
    /// High-priority signals preempt normal signals and queue behind other high-priority signals (alarm first).
    /// Deduplication tracks only actually displayed captions so repeated alarms never starve.
    /// </summary>
    public sealed class M3SoundCaptionsController
    {
        public const string WorkerAlarmKey = "a11y.sub.sfx.worker.alarm";
        public const string WorkerNearKey = "a11y.sub.sfx.worker.near";
        public const string VoteOpenKey = "a11y.sub.sfx.vote.open";
        public const string VoteResultKey = "a11y.sub.sfx.vote.result.res";

        /// <summary>Default hold duration matching game/Assets/Audio/stub-m2.json (worker.alarm and vote.result.res use 2.5 s per ZR-20.7).</summary>
        public const double DisplaySeconds = 2.0;
        /// <summary>Hold duration for worker.alarm (ZR-20.7 / Sim.Core.CaptionBandScheduler.AlarmHoldMs).</summary>
        public const double AlarmHoldSeconds = 2.5;
        /// <summary>Default dedupe window matching game/Assets/Audio/stub-m2.json (vote.* use 0 s).</summary>
        public const double DedupSeconds = 3.0;
        /// <summary>Maximum wait for a queued normal-priority caption while a high-priority caption owns the band (ZR-20.7).</summary>
        public const double NormalMaxWaitSeconds = 0.5;
        public const double MaxShowLatencyMs = 100.0;

        const double Epsilon = 1e-9;
        const string CandidateFeedingKey = "a11y.sub.sfx.feeding.signal";

        static readonly string[] IconVariantClasses =
        {
            "m3-caption-icon-alarm",
            "m3-caption-icon-vote-open",
            "m3-caption-icon-vote-passed",
            "m3-caption-icon-vote-rejected",
            "m3-caption-icon-vote-result",
            "m3-caption-icon-dir-n",
            "m3-caption-icon-dir-e",
            "m3-caption-icon-dir-s",
            "m3-caption-icon-dir-w",
            "m3-caption-icon-ring",
        };

        /// <summary>
        /// Built-in defaults aligned with ZR-20.7, Sim.Core.CaptionBandScheduler, and game/Assets/Audio/stub-m2.json.
        /// worker.alarm holds for 2.5 s per ZR-20.7 / CaptionBandScheduler.AlarmHoldMs; stub-m2.json follow-up is tracked outside game/Assets/UI/**.
        /// feeding.signal is intentionally absent (not approved for gameplay_critical).
        /// </summary>
        static readonly Dictionary<string, M3CaptionRule> DefaultRules = new Dictionary<string, M3CaptionRule>
        {
            { WorkerAlarmKey, new M3CaptionRule(WorkerAlarmKey, M3CaptionPriority.High, 3.0, AlarmHoldSeconds, false) },
            { VoteOpenKey, new M3CaptionRule(VoteOpenKey, M3CaptionPriority.High, 0.0, 2.0, false) },
            { VoteResultKey, new M3CaptionRule(VoteResultKey, M3CaptionPriority.High, 0.0, 2.5, false) },
            { WorkerNearKey, new M3CaptionRule(WorkerNearKey, M3CaptionPriority.Normal, 3.0, 2.0, true) },
        };

        sealed class PendingCaption
        {
            public M3CaptionRule Rule;
            public M3Direction8? Direction;
            public M3VoteOutcome? VoteOutcome;
            public double EnqueuedAt;
            public int Seq;
        }

        readonly VisualElement _bar, _icon;
        readonly Label _text;
        readonly M3UiLocalization _loc;
        readonly Func<double> _clock;
        readonly Dictionary<string, M3CaptionRule> _rules;
        readonly Dictionary<string, double> _lastShown = new Dictionary<string, double>();
        readonly List<PendingCaption> _queue = new List<PendingCaption>();

        bool _enabled = true;
        string _currentKey;
        M3CaptionRule _currentRule;
        double _shownAt = double.NegativeInfinity;
        double _expiresAt = double.NegativeInfinity;
        int _seq;

        public bool Enabled
        {
            get => _enabled;
            set
            {
                _enabled = value;
                if (!value) Clear();
            }
        }
        public bool IsShowing { get; private set; }
        public string CurrentKey => _currentKey;
        public M3Direction4? CurrentDirection { get; private set; }
        public M3VoteOutcome? CurrentVoteOutcome { get; private set; }
        public string CurrentIconKind { get; private set; }
        public int QueuedCount => _queue.Count;
        public double LastShowLatencyMs { get; private set; }
        public VisualElement Bar => _bar;
        public VisualElement Icon => _icon;

        public M3SoundCaptionsController(
            VisualElement parent,
            M3UiLocalization loc,
            Func<double> clock = null,
            IDictionary<string, M3CaptionRule> rules = null)
        {
            _loc = loc;
            _clock = clock ?? (() => Time.realtimeSinceStartupAsDouble);
            _rules = rules != null
                ? new Dictionary<string, M3CaptionRule>(rules)
                : new Dictionary<string, M3CaptionRule>(DefaultRules);

            _bar = new VisualElement { name = "sound-captions" };
            _bar.AddToClassList("m3-captions");
            _bar.AddToClassList(M3ScreenController.HiddenClass);
            _icon = new VisualElement { name = "caption-icon" };
            _icon.AddToClassList("m3-caption-icon");
            _icon.generateVisualContent += DrawIcon;
            _text = new Label { name = "caption-text" };
            _text.AddToClassList("m3-caption-text");
            _bar.Add(_icon);
            _bar.Add(_text);
            parent.Add(_bar);
        }

        public static bool IsGameplayCritical(string key) => key != null && DefaultRules.ContainsKey(key);

        public static bool TryGetDefaultRule(string key, out M3CaptionRule rule)
        {
            if (key == null)
            {
                rule = null;
                return false;
            }
            return DefaultRules.TryGetValue(key, out rule);
        }

        public bool TryGetRule(string key, out M3CaptionRule rule)
        {
            if (key == null)
            {
                rule = null;
                return false;
            }
            return _rules.TryGetValue(key, out rule);
        }

        /// <summary>Loads caption rules from an audio-bank JSON file (game/Assets/Audio/stub-m2.json schema).</summary>
        public static Dictionary<string, M3CaptionRule> LoadRulesFromBankJson(string json)
        {
            var result = new Dictionary<string, M3CaptionRule>();
            if (string.IsNullOrWhiteSpace(json)) return result;

            int eventMapIdx = json.IndexOf("\"event-map\"", StringComparison.Ordinal);
            if (eventMapIdx < 0) return result;
            int mapStart = json.IndexOf('{', eventMapIdx);
            if (mapStart < 0) return result;
            int mapEnd = FindMatchingBrace(json, mapStart);
            if (mapEnd < 0) return result;

            int pos = mapStart + 1;
            while (pos < mapEnd)
            {
                int objStart = json.IndexOf('{', pos);
                if (objStart < 0 || objStart >= mapEnd) break;
                int objEnd = FindMatchingBrace(json, objStart);
                if (objEnd < 0 || objEnd > mapEnd) break;

                string entry = json.Substring(objStart, objEnd - objStart + 1);
                if (Regex.IsMatch(entry, "\"gameplay_critical\"\\s*:\\s*true\\b"))
                {
                    int capIdx = entry.IndexOf("\"caption\"", StringComparison.Ordinal);
                    if (capIdx >= 0)
                    {
                        int capStart = entry.IndexOf('{', capIdx);
                        int capEnd = capStart >= 0 ? FindMatchingBrace(entry, capStart) : -1;
                        if (capStart >= 0 && capEnd >= 0)
                        {
                            string cap = entry.Substring(capStart, capEnd - capStart + 1);
                            string key = MatchString(cap, "key");
                            if (!string.IsNullOrEmpty(key) && key != CandidateFeedingKey && !result.ContainsKey(key))
                            {
                                string priorityStr = MatchString(cap, "priority");
                                M3CaptionPriority priority = string.Equals(priorityStr, "high", StringComparison.OrdinalIgnoreCase)
                                    ? M3CaptionPriority.High
                                    : M3CaptionPriority.Normal;
                                double dedupeSeconds = MatchInt(cap, "dedupe_window_ms", (int)(DedupSeconds * 1000)) / 1000.0;
                                double holdSeconds = MatchInt(cap, "max_hold_ms", (int)(DisplaySeconds * 1000)) / 1000.0;
                                string direction = MatchString(cap, "direction");
                                bool usesDirection = string.Equals(direction, "voice", StringComparison.OrdinalIgnoreCase);
                                result[key] = new M3CaptionRule(key, priority, dedupeSeconds, holdSeconds, usesDirection);
                            }
                        }
                    }
                }
                pos = objEnd + 1;
            }
            return result;
        }

        /// <summary>Editor/test convenience: reads caption rules from game/Assets/Audio/stub-m2.json next to game/.</summary>
        public static Dictionary<string, M3CaptionRule> LoadRulesFromRepository()
        {
            string path = Path.GetFullPath(Path.Combine(Application.dataPath, "Audio", "stub-m2.json"));
            return LoadRulesFromBankJson(File.ReadAllText(path));
        }

        /// <summary>Folds 8 directions into 4: diagonals round clockwise (NE->E, SE->S, SW->W, NW->N).</summary>
        public static M3Direction4 Fold(M3Direction8 d)
        {
            switch (d)
            {
                case M3Direction8.N: case M3Direction8.NW: return M3Direction4.N;
                case M3Direction8.E: case M3Direction8.NE: return M3Direction4.E;
                case M3Direction8.S: case M3Direction8.SE: return M3Direction4.S;
                default: return M3Direction4.W;
            }
        }

        /// <summary>
        /// Submits a caption event. Returns true when the caption is immediately displayed on the band;
        /// returns false when disabled, rejected, deduplicated (not currently shown), or queued behind another signal.
        /// </summary>
        public bool Post(string key, M3Direction8? direction = null, M3VoteOutcome? voteOutcome = null)
        {
            var sw = Stopwatch.StartNew();
            if (!Enabled || string.IsNullOrEmpty(key) || !_rules.TryGetValue(key, out var rule)) return false;

            double now = _clock();
            AdvancePast(now);

            if (IsQueued(key)) return false;
            if (rule.DedupeSeconds > 0.0 && _lastShown.TryGetValue(key, out double last) && now - last < rule.DedupeSeconds - Epsilon)
                return IsShowing && _currentKey == key;

            if (!IsShowing)
            {
                Display(rule, direction, voteOutcome, now);
                sw.Stop();
                LastShowLatencyMs = sw.Elapsed.TotalMilliseconds;
                return true;
            }

            if (_currentKey == key)
            {
                if (rule.Priority == M3CaptionPriority.High)
                {
                    // Same-class high with zero dedupe restarts the hold timer and updates outcome/icon in place.
                    Display(rule, direction, voteOutcome, now);
                    sw.Stop();
                    LastShowLatencyMs = sw.Elapsed.TotalMilliseconds;
                }
                return true;
            }

            if (rule.Priority == M3CaptionPriority.High && _currentRule.Priority == M3CaptionPriority.Normal)
            {
                Display(rule, direction, voteOutcome, now);
                sw.Stop();
                LastShowLatencyMs = sw.Elapsed.TotalMilliseconds;
                return true;
            }

            // High waits behind other high (alarm first); normal waits up to NormalMaxWaitSeconds behind high.
            _queue.Add(new PendingCaption
            {
                Rule = rule,
                Direction = direction,
                VoteOutcome = rule.Key == VoteResultKey ? NormalizeOutcome(voteOutcome) : null,
                EnqueuedAt = now,
                Seq = _seq++,
            });
            return false;
        }

        public void Tick()
        {
            if (!_enabled)
            {
                Clear();
                return;
            }
            AdvancePast(_clock());
        }

        /// <summary>Clears the active caption and pending queue without wiping dedupe timestamps.</summary>
        public void Clear()
        {
            _queue.Clear();
            HideCurrent();
        }

        void AdvancePast(double now)
        {
            if (!_enabled)
            {
                Clear();
                return;
            }
            while (true)
            {
                int expiryIndex = -1;
                double expiryAt = double.PositiveInfinity;
                for (int i = 0; i < _queue.Count; i++)
                {
                    if (_queue[i].Rule.Priority == M3CaptionPriority.High) continue;
                    double deadline = _queue[i].EnqueuedAt + NormalMaxWaitSeconds;
                    if (deadline < expiryAt)
                    {
                        expiryAt = deadline;
                        expiryIndex = i;
                    }
                }

                // Band freeing ties favor a waiting normal signal at its exact deadline.
                if (IsShowing && _expiresAt <= now + Epsilon && _expiresAt <= expiryAt + Epsilon)
                {
                    double t = _expiresAt;
                    HideCurrent();
                    DrainAt(t);
                    continue;
                }

                if (expiryIndex >= 0 && expiryAt < now - Epsilon)
                {
                    _queue.RemoveAt(expiryIndex);
                    continue;
                }

                break;
            }
        }

        void DrainAt(double showTime)
        {
            if (!_enabled)
            {
                Clear();
                return;
            }
            int bestIndex = -1;
            long bestRank = long.MaxValue;
            for (int i = 0; i < _queue.Count; i++)
            {
                long rank = Rank(_queue[i]);
                if (rank < bestRank)
                {
                    bestRank = rank;
                    bestIndex = i;
                }
            }
            if (bestIndex < 0) return;

            PendingCaption next = _queue[bestIndex];
            _queue.RemoveAt(bestIndex);
            Display(next.Rule, next.Direction, next.VoteOutcome, showTime);
        }

        static long Rank(PendingCaption item)
        {
            long group = item.Rule.Key == WorkerAlarmKey
                ? 0
                : item.Rule.Priority == M3CaptionPriority.High ? 1 : 2;
            return group * 1_000_000L + item.Seq;
        }

        bool IsQueued(string key)
        {
            for (int i = 0; i < _queue.Count; i++)
                if (_queue[i].Rule.Key == key) return true;
            return false;
        }

        static M3VoteOutcome? NormalizeOutcome(M3VoteOutcome? outcome)
        {
            if (!outcome.HasValue || outcome.Value == M3VoteOutcome.None) return null;
            return outcome.Value;
        }

        void Display(M3CaptionRule rule, M3Direction8? direction, M3VoteOutcome? voteOutcome, double showTime)
        {
            _lastShown[rule.Key] = showTime;
            _currentKey = rule.Key;
            _currentRule = rule;
            _shownAt = showTime;
            _expiresAt = showTime + rule.HoldSeconds;
            CurrentDirection = direction.HasValue ? Fold(direction.Value) : (M3Direction4?)null;
            CurrentVoteOutcome = rule.Key == VoteResultKey ? NormalizeOutcome(voteOutcome) : null;
            _loc.Set(_text, rule.Key);
            ApplyIcon(rule.Key, CurrentDirection, CurrentVoteOutcome);
            _bar.RemoveFromClassList(M3ScreenController.HiddenClass);
            IsShowing = true;
        }

        void HideCurrent()
        {
            IsShowing = false;
            _currentKey = null;
            _currentRule = null;
            _shownAt = double.NegativeInfinity;
            _expiresAt = double.NegativeInfinity;
            CurrentDirection = null;
            CurrentVoteOutcome = null;
            CurrentIconKind = null;
            ClearIconClasses();
            _icon.MarkDirtyRepaint();
            _bar.AddToClassList(M3ScreenController.HiddenClass);
        }

        void ClearIconClasses()
        {
            foreach (var cls in IconVariantClasses) _icon.RemoveFromClassList(cls);
        }

        void ApplyIcon(string key, M3Direction4? dir, M3VoteOutcome? voteOutcome)
        {
            ClearIconClasses();
            var s = _icon.style;
            Color amber = new Color(1f, 0.81f, 0.38f);
            Color sage = new Color(0.86f, 0.92f, 0.79f);
            Color mutedRed = new Color(0.90f, 0.48f, 0.40f);
            Color neutral = new Color(0.83f, 0.86f, 0.80f);

            Color borderColor = amber;
            string iconKind = "ring";
            string variantClass = "m3-caption-icon-ring";

            if (key == WorkerAlarmKey)
            {
                iconKind = "alarm";
                variantClass = "m3-caption-icon-alarm";
                borderColor = amber;
            }
            else if (key == VoteOpenKey)
            {
                iconKind = "vote-open";
                variantClass = "m3-caption-icon-vote-open";
                borderColor = amber;
            }
            else if (key == VoteResultKey)
            {
                if (voteOutcome == M3VoteOutcome.Passed)
                {
                    iconKind = "vote-passed";
                    variantClass = "m3-caption-icon-vote-passed";
                    borderColor = sage;
                }
                else if (voteOutcome == M3VoteOutcome.Rejected)
                {
                    iconKind = "vote-rejected";
                    variantClass = "m3-caption-icon-vote-rejected";
                    borderColor = mutedRed;
                }
                else
                {
                    iconKind = "vote-result";
                    variantClass = "m3-caption-icon-vote-result";
                    borderColor = neutral;
                }
            }
            else if (dir.HasValue)
            {
                string suffix = dir.Value.ToString().ToLowerInvariant();
                iconKind = "dir-" + suffix;
                variantClass = "m3-caption-icon-dir-" + suffix;
                borderColor = amber;
            }

            CurrentIconKind = iconKind;
            _icon.AddToClassList(variantClass);

            var sc = new StyleColor(borderColor);
            s.borderTopColor = s.borderBottomColor = s.borderLeftColor = s.borderRightColor = sc;
            if (dir.HasValue)
            {
                s.borderTopWidth = dir == M3Direction4.N ? 8 : 2;
                s.borderBottomWidth = dir == M3Direction4.S ? 8 : 2;
                s.borderLeftWidth = dir == M3Direction4.W ? 8 : 2;
                s.borderRightWidth = dir == M3Direction4.E ? 8 : 2;
            }
            else
            {
                s.borderTopWidth = s.borderBottomWidth = s.borderLeftWidth = s.borderRightWidth = 2;
            }
            _icon.MarkDirtyRepaint();
        }

        void DrawIcon(MeshGenerationContext ctx)
        {
            if (string.IsNullOrEmpty(CurrentIconKind)) return;
            Rect r = _icon.contentRect;
            if (r.width <= 1f || r.height <= 1f) return;

            var p = ctx.painter2D;
            float cx = r.center.x;
            float cy = r.center.y;
            float u = Mathf.Min(r.width, r.height) * 0.5f;
            p.lineCap = LineCap.Round;
            p.lineJoin = LineJoin.Round;

            switch (CurrentIconKind)
            {
                case "alarm":
                    // Warm-amber diamond with exclamation mark (shape carries meaning, not red color alone).
                    p.strokeColor = new Color(1f, 0.81f, 0.38f);
                    p.lineWidth = 2.2f;
                    p.BeginPath();
                    p.MoveTo(new Vector2(cx, cy - u * 0.85f));
                    p.LineTo(new Vector2(cx + u * 0.85f, cy));
                    p.LineTo(new Vector2(cx, cy + u * 0.85f));
                    p.LineTo(new Vector2(cx - u * 0.85f, cy));
                    p.ClosePath();
                    p.Stroke();

                    p.lineWidth = 2.4f;
                    p.BeginPath();
                    p.MoveTo(new Vector2(cx, cy - u * 0.42f));
                    p.LineTo(new Vector2(cx, cy + u * 0.14f));
                    p.Stroke();
                    p.BeginPath();
                    p.MoveTo(new Vector2(cx, cy + u * 0.40f));
                    p.LineTo(new Vector2(cx, cy + u * 0.46f));
                    p.Stroke();
                    break;

                case "vote-open":
                    // Double checkmarks (ZR-20.7).
                    p.strokeColor = new Color(1f, 0.81f, 0.38f);
                    p.lineWidth = 2.2f;
                    StrokeCheck(p, cx - u * 0.25f, cy, u * 0.55f);
                    StrokeCheck(p, cx + u * 0.28f, cy, u * 0.55f);
                    break;

                case "vote-passed":
                    // Single large checkmark for passed vote.
                    p.strokeColor = new Color(0.86f, 0.92f, 0.79f);
                    p.lineWidth = 2.8f;
                    StrokeCheck(p, cx, cy, u * 0.90f);
                    break;

                case "vote-rejected":
                    // Crisp X cross for rejected vote.
                    p.strokeColor = new Color(0.90f, 0.48f, 0.40f);
                    p.lineWidth = 2.8f;
                    p.BeginPath();
                    p.MoveTo(new Vector2(cx - u * 0.52f, cy - u * 0.52f));
                    p.LineTo(new Vector2(cx + u * 0.52f, cy + u * 0.52f));
                    p.MoveTo(new Vector2(cx + u * 0.52f, cy - u * 0.52f));
                    p.LineTo(new Vector2(cx - u * 0.52f, cy + u * 0.52f));
                    p.Stroke();
                    break;

                case "vote-result":
                    // Neutral bar when outcome is unspecified.
                    p.strokeColor = new Color(0.83f, 0.86f, 0.80f);
                    p.lineWidth = 2.6f;
                    p.BeginPath();
                    p.MoveTo(new Vector2(cx - u * 0.45f, cy));
                    p.LineTo(new Vector2(cx + u * 0.45f, cy));
                    p.Stroke();
                    break;

                case "dir-n":
                case "dir-e":
                case "dir-s":
                case "dir-w":
                    p.fillColor = new Color(1f, 0.81f, 0.38f);
                    p.BeginPath();
                    if (CurrentIconKind == "dir-n")
                    {
                        p.MoveTo(new Vector2(cx, cy - u * 0.58f));
                        p.LineTo(new Vector2(cx + u * 0.52f, cy + u * 0.42f));
                        p.LineTo(new Vector2(cx - u * 0.52f, cy + u * 0.42f));
                    }
                    else if (CurrentIconKind == "dir-s")
                    {
                        p.MoveTo(new Vector2(cx, cy + u * 0.58f));
                        p.LineTo(new Vector2(cx + u * 0.52f, cy - u * 0.42f));
                        p.LineTo(new Vector2(cx - u * 0.52f, cy - u * 0.42f));
                    }
                    else if (CurrentIconKind == "dir-e")
                    {
                        p.MoveTo(new Vector2(cx + u * 0.58f, cy));
                        p.LineTo(new Vector2(cx - u * 0.42f, cy - u * 0.52f));
                        p.LineTo(new Vector2(cx - u * 0.42f, cy + u * 0.52f));
                    }
                    else
                    {
                        p.MoveTo(new Vector2(cx - u * 0.58f, cy));
                        p.LineTo(new Vector2(cx + u * 0.42f, cy - u * 0.52f));
                        p.LineTo(new Vector2(cx + u * 0.42f, cy + u * 0.52f));
                    }
                    p.ClosePath();
                    p.Fill();
                    break;
            }
        }

        static void StrokeCheck(Painter2D p, float cx, float cy, float size)
        {
            p.BeginPath();
            p.MoveTo(new Vector2(cx - size * 0.50f, cy + size * 0.04f));
            p.LineTo(new Vector2(cx - size * 0.12f, cy + size * 0.42f));
            p.LineTo(new Vector2(cx + size * 0.52f, cy - size * 0.42f));
            p.Stroke();
        }

        static int FindMatchingBrace(string text, int openIndex)
        {
            int depth = 0;
            bool inString = false;
            for (int i = openIndex; i < text.Length; i++)
            {
                char c = text[i];
                if (inString)
                {
                    if (c == '\\') { i++; continue; }
                    if (c == '"') inString = false;
                    continue;
                }
                if (c == '"') inString = true;
                else if (c == '{') depth++;
                else if (c == '}')
                {
                    depth--;
                    if (depth == 0) return i;
                }
            }
            return -1;
        }

        static string MatchString(string jsonObject, string field)
        {
            var m = Regex.Match(jsonObject, "\"" + Regex.Escape(field) + "\"\\s*:\\s*\"([^\"]*)\"");
            return m.Success ? m.Groups[1].Value : null;
        }

        static int MatchInt(string jsonObject, string field, int fallback)
        {
            var m = Regex.Match(jsonObject, "\"" + Regex.Escape(field) + "\"\\s*:\\s*(\\d+)");
            return m.Success && int.TryParse(m.Groups[1].Value, out int v) ? v : fallback;
        }
    }
}
