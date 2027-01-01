using System;
using System.Collections.Generic;
using UnityEngine.UIElements;

namespace Pig.UI.M3
{
    /// <summary>
    /// Renders a single device-specific control glyph badge using shape + device USS classes
    /// and font-safe label text (never relying on color alone).
    /// </summary>
    public sealed class ControlGlyphBadge : VisualElement
    {
        public const string BaseClass = "m3-glyph-badge";
        public const string LabelClass = "m3-glyph-label";
        public const string FallbackClass = "m3-glyph-fallback";

        readonly Label _label;
        string _deviceClass;
        string _shapeClass;

        public ControlGlyphDescriptor CurrentGlyph { get; private set; }
        public string LabelText => _label.text;
        public string AccessibleText => CurrentGlyph?.AccessibleText ?? string.Empty;

        public ControlGlyphBadge()
        {
            AddToClassList(BaseClass);
            pickingMode = PickingMode.Ignore;
            _label = new Label { name = "glyph-label" };
            _label.AddToClassList(LabelClass);
            _label.pickingMode = PickingMode.Ignore;
            Add(_label);
        }

        public ControlGlyphBadge(ControlGlyphDescriptor glyph) : this()
        {
            SetGlyph(glyph);
        }

        public void SetGlyph(ControlGlyphDescriptor glyph)
        {
            CurrentGlyph = glyph ?? ControlGlyphDescriptor.CreateFallback(string.Empty, ControlDeviceFamily.KeyboardMouse);
            name = "glyph-" + SanitizeName(CurrentGlyph.ActionId);
            _label.text = CurrentGlyph.Label;
            tooltip = CurrentGlyph.AccessibleText;

            if (!string.IsNullOrEmpty(_deviceClass)) RemoveFromClassList(_deviceClass);
            _deviceClass = DeviceClass(CurrentGlyph.DeviceFamily);
            AddToClassList(_deviceClass);

            if (!string.IsNullOrEmpty(_shapeClass)) RemoveFromClassList(_shapeClass);
            _shapeClass = ShapeClass(CurrentGlyph.Shape);
            AddToClassList(_shapeClass);

            if (CurrentGlyph.IsFallback) AddToClassList(FallbackClass);
            else RemoveFromClassList(FallbackClass);
        }

        public static string DeviceClass(ControlDeviceFamily family)
        {
            switch (family)
            {
                case ControlDeviceFamily.Xbox: return "m3-glyph-device-xbox";
                case ControlDeviceFamily.PlayStation: return "m3-glyph-device-playstation";
                case ControlDeviceFamily.SteamDeck: return "m3-glyph-device-steamdeck";
                default: return "m3-glyph-device-kbm";
            }
        }

        public static string ShapeClass(ControlGlyphShape shape)
        {
            switch (shape)
            {
                case ControlGlyphShape.WideKey: return "m3-glyph-shape-wide-key";
                case ControlGlyphShape.MouseButton: return "m3-glyph-shape-mouse";
                case ControlGlyphShape.FaceCircle: return "m3-glyph-shape-circle";
                case ControlGlyphShape.BumperPill: return "m3-glyph-shape-pill";
                case ControlGlyphShape.TriggerTab: return "m3-glyph-shape-trigger";
                case ControlGlyphShape.DpadCross: return "m3-glyph-shape-dpad";
                case ControlGlyphShape.StickRing: return "m3-glyph-shape-stick";
                case ControlGlyphShape.SystemOval: return "m3-glyph-shape-oval";
                case ControlGlyphShape.FallbackBox: return "m3-glyph-shape-fallback";
                default: return "m3-glyph-shape-key";
            }
        }

        static string SanitizeName(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "unknown";
            return raw.Trim().ToLowerInvariant().Replace(' ', '-').Replace(':', '-');
        }
    }

    /// <summary>
    /// UI Toolkit element that renders a localized prompt template with inline ControlGlyphBadge chips.
    /// Automatically unsubscribes from any bound ControlGlyphDeviceTracker when detached from the panel.
    /// </summary>
    public sealed class ControlGlyphPromptView : VisualElement, IDisposable
    {
        public const string RootClass = "m3-glyph-prompt";
        public const string TextClass = "m3-glyph-prompt-text";

        readonly List<ControlGlyphBadge> _badges = new List<ControlGlyphBadge>();
        IControlGlyphProvider _provider;
        ControlGlyphDeviceTracker _tracker;
        ControlDeviceFamily _deviceFamily = ControlDeviceFamily.KeyboardMouse;
        string _template = string.Empty;
        bool _trackerHooked;
        bool _disposed;

        public IControlGlyphProvider Provider => _provider;
        public ControlDeviceFamily ActiveDevice => _deviceFamily;
        public string Template => _template;
        public IReadOnlyList<ControlGlyphBadge> Badges => _badges;
        public string PlainText => ControlGlyphFormatter.FormatPlainText(_template, _deviceFamily, _provider);
        public string AccessibleText => ControlGlyphFormatter.FormatAccessibleText(_template, _deviceFamily, _provider);

        public ControlGlyphPromptView(IControlGlyphProvider provider = null)
        {
            _provider = provider ?? LocalControlGlyphProvider.Default;
            AddToClassList(RootClass);
            RegisterCallback<AttachToPanelEvent>(OnAttachToPanel);
            RegisterCallback<DetachFromPanelEvent>(OnDetachFromPanel);
        }

        public void SetProvider(IControlGlyphProvider provider)
        {
            _provider = provider ?? LocalControlGlyphProvider.Default;
            Rebuild();
        }

        public void SetDevice(ControlDeviceFamily deviceFamily)
        {
            if (_deviceFamily == deviceFamily && childCount > 0) return;
            _deviceFamily = deviceFamily;
            Rebuild();
        }

        public void SetPrompt(string template)
        {
            _template = template ?? string.Empty;
            Rebuild();
        }

        public void SetLocalizedPrompt(M3UiLocalization loc, string key, IDictionary<string, string> vars = null)
        {
            if (loc == null) throw new ArgumentNullException(nameof(loc));
            _provider = loc.GlyphProvider ?? LocalControlGlyphProvider.Default;
            _deviceFamily = loc.ActiveDeviceFamily;
            _template = loc.GetPromptTemplate(key, vars);
            Rebuild();
        }

        public void BindTracker(ControlGlyphDeviceTracker tracker)
        {
            if (_disposed) return;
            if (ReferenceEquals(_tracker, tracker))
            {
                if (_tracker != null) SetDevice(_tracker.CurrentDevice);
                return;
            }

            UnhookTracker();
            _tracker = tracker;
            if (_tracker != null)
            {
                _deviceFamily = _tracker.CurrentDevice;
                HookTracker();
            }
            Rebuild();
        }

        public void UnbindTracker()
        {
            UnhookTracker();
            _tracker = null;
        }

        void HookTracker()
        {
            if (_tracker == null || _trackerHooked || _disposed) return;
            _tracker.DeviceChanged += OnTrackedDeviceChanged;
            _trackerHooked = true;
        }

        void UnhookTracker()
        {
            if (_tracker == null || !_trackerHooked) return;
            _tracker.DeviceChanged -= OnTrackedDeviceChanged;
            _trackerHooked = false;
        }

        void OnAttachToPanel(AttachToPanelEvent _)
        {
            if (_tracker != null && !_disposed)
            {
                HookTracker();
                SetDevice(_tracker.CurrentDevice);
            }
        }

        void OnDetachFromPanel(DetachFromPanelEvent _)
        {
            UnhookTracker();
        }

        void OnTrackedDeviceChanged(ControlDeviceFamily family)
        {
            if (_disposed) return;
            SetDevice(family);
        }

        void Rebuild()
        {
            Clear();
            _badges.Clear();
            if (string.IsNullOrEmpty(_template)) return;

            var resolver = _provider ?? LocalControlGlyphProvider.Default;
            var segments = ControlGlyphFormatter.Tokenize(_template);
            for (int i = 0; i < segments.Count; i++)
            {
                var segment = segments[i];
                if (segment.Kind == ControlPromptSegmentKind.Text)
                {
                    if (string.IsNullOrEmpty(segment.Value)) continue;
                    var textLabel = new Label(segment.Value);
                    textLabel.AddToClassList(TextClass);
                    textLabel.pickingMode = PickingMode.Ignore;
                    Add(textLabel);
                }
                else
                {
                    var badge = new ControlGlyphBadge(resolver.Resolve(segment.Value, _deviceFamily));
                    _badges.Add(badge);
                    Add(badge);
                }
            }
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            UnbindTracker();
            UnregisterCallback<AttachToPanelEvent>(OnAttachToPanel);
            UnregisterCallback<DetachFromPanelEvent>(OnDetachFromPanel);
            Clear();
            _badges.Clear();
        }
    }
}
