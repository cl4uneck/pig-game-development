using System;
using System.Collections.Generic;
using System.Diagnostics;
using UnityEngine;
using UnityEngine.UIElements;

namespace Pig.UI.M3
{
    public enum M3Direction8 { N, NE, E, SE, S, SW, W, NW }
    public enum M3Direction4 { N, E, S, W }

    /// <summary>
    /// gameplay_critical sound caption strip (ZR-20). Only audible-cue captions from a fixed whitelist are shown;
    /// directions are folded 8 -> 4 and shown as an icon (never as text only).
    /// </summary>
    public sealed class M3SoundCaptionsController
    {
        public const double DisplaySeconds = 3.0;
        public const double DedupSeconds = 1.5;
        public const double MaxShowLatencyMs = 100.0;

        /// <summary>key -> priority. feeding.signal is intentionally absent (not approved for gameplay_critical).</summary>
        static readonly Dictionary<string, int> Whitelist = new Dictionary<string, int>
        {
            { "a11y.sub.sfx.worker.alarm", 3 },
            { "a11y.sub.sfx.worker.near", 2 },
            { "a11y.sub.sfx.vote.open", 1 },
            { "a11y.sub.sfx.vote.result.res", 1 },
        };

        readonly VisualElement _bar, _icon;
        readonly Label _text;
        readonly M3UiLocalization _loc;
        readonly Func<double> _clock;
        string _currentKey;
        int _currentPriority;
        double _shownAt = double.NegativeInfinity;
        readonly Dictionary<string, double> _lastSeen = new Dictionary<string, double>();

        public bool Enabled { get; set; } = true;
        public bool IsShowing { get; private set; }
        public string CurrentKey => _currentKey;
        public M3Direction4? CurrentDirection { get; private set; }
        public double LastShowLatencyMs { get; private set; }
        public VisualElement Bar => _bar;

        public M3SoundCaptionsController(VisualElement parent, M3UiLocalization loc, Func<double> clock = null)
        {
            _loc = loc;
            _clock = clock ?? (() => Time.realtimeSinceStartupAsDouble);
            _bar = new VisualElement { name = "sound-captions" };
            _bar.AddToClassList("m3-captions");
            _bar.AddToClassList("m3-hidden");
            _icon = new VisualElement { name = "caption-icon" };
            _icon.AddToClassList("m3-caption-icon");
            _text = new Label { name = "caption-text" };
            _text.AddToClassList("m3-caption-text");
            _bar.Add(_icon);
            _bar.Add(_text);
            parent.Add(_bar);
        }

        public static bool IsGameplayCritical(string key) => key != null && Whitelist.ContainsKey(key);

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

        /// <summary>Returns true when the caption is now displayed.</summary>
        public bool Post(string key, M3Direction8? direction = null)
        {
            var sw = Stopwatch.StartNew();
            if (!Enabled || !Whitelist.TryGetValue(key ?? "", out int priority)) return false;
            double now = _clock();
            Tick();
            if (_lastSeen.TryGetValue(key, out double last) && now - last < DedupSeconds)
            {
                _lastSeen[key] = now;
                return IsShowing && _currentKey == key;
            }
            _lastSeen[key] = now;
            if (IsShowing && priority < _currentPriority) return false;
            _currentKey = key;
            _currentPriority = priority;
            _shownAt = now;
            CurrentDirection = direction.HasValue ? Fold(direction.Value) : (M3Direction4?)null;
            _loc.Set(_text, key);
            ApplyIcon(CurrentDirection);
            _bar.RemoveFromClassList(M3ScreenController.HiddenClass);
            IsShowing = true;
            sw.Stop();
            LastShowLatencyMs = sw.Elapsed.TotalMilliseconds;
            return true;
        }

        public void Tick()
        {
            if (IsShowing && _clock() - _shownAt >= DisplaySeconds) Clear();
        }

        public void Clear()
        {
            IsShowing = false;
            _currentKey = null;
            CurrentDirection = null;
            _bar.AddToClassList(M3ScreenController.HiddenClass);
        }

        void ApplyIcon(M3Direction4? dir)
        {
            // Font-independent icon: a square whose pointing side is thick (direction) or a full ring (no direction).
            var s = _icon.style;
            var accent = new StyleColor(new Color(1f, 0.81f, 0.38f));
            s.borderTopWidth = s.borderBottomWidth = s.borderLeftWidth = s.borderRightWidth = 3;
            s.borderTopColor = s.borderBottomColor = s.borderLeftColor = s.borderRightColor = accent;
            if (dir.HasValue)
            {
                s.borderTopWidth = dir == M3Direction4.N ? 10 : 2;
                s.borderBottomWidth = dir == M3Direction4.S ? 10 : 2;
                s.borderLeftWidth = dir == M3Direction4.W ? 10 : 2;
                s.borderRightWidth = dir == M3Direction4.E ? 10 : 2;
            }
        }
    }
}
