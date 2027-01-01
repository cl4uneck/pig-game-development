using UnityEngine;
using UnityEngine.UIElements;

namespace Pig.UI.M3
{
    /// <summary>
    /// MonoBehaviour host for a ControlGlyphPromptView.
    /// Explicitly unsubscribes from device tracking and clears prompt state on OnDisable so there are zero lifecycle leaks.
    /// </summary>
    [DisallowMultipleComponent]
    public sealed class ControlGlyphPromptHost : MonoBehaviour
    {
        UIDocument _document;
        ControlGlyphPromptView _promptView;
        ControlGlyphDeviceTracker _tracker;
        bool _ownsTracker;
        string _promptTemplate = string.Empty;
        IControlGlyphProvider _provider = LocalControlGlyphProvider.Default;

        public ControlGlyphPromptView PromptView => _promptView;
        public ControlGlyphDeviceTracker Tracker => _tracker;
        public bool IsSubscribed { get; private set; }
        public string ActiveTemplate => _promptTemplate;

        public void Initialize(
            UIDocument document,
            string promptTemplate,
            ControlGlyphDeviceTracker tracker = null,
            IControlGlyphProvider provider = null)
        {
            Detach();
            _document = document;
            _promptTemplate = promptTemplate ?? string.Empty;
            _provider = provider ?? LocalControlGlyphProvider.Default;

            // Injected trackers can be shared. Only manage the Input System lifetime
            // of a tracker created here, including when Initialize replaces it.
            if (tracker == null || !ReferenceEquals(tracker, _tracker))
            {
                if (_ownsTracker) _tracker.Dispose();
                _ownsTracker = tracker == null;
                _tracker = tracker ?? new ControlGlyphDeviceTracker(subscribeToInputSystem: false);
            }

            if (isActiveAndEnabled)
            {
                Attach();
            }
        }

        public void SetPromptTemplate(string template)
        {
            _promptTemplate = template ?? string.Empty;
            _promptView?.SetPrompt(_promptTemplate);
        }

        public void SetProvider(IControlGlyphProvider provider)
        {
            _provider = provider ?? LocalControlGlyphProvider.Default;
            _promptView?.SetProvider(_provider);
        }

        void OnEnable()
        {
            Attach();
        }

        void OnDisable()
        {
            Detach();
        }

        void OnDestroy()
        {
            Detach();
            if (_ownsTracker) _tracker.Dispose();
            _tracker = null;
            _ownsTracker = false;
        }

        void Attach()
        {
            if (IsSubscribed || _tracker == null || _document == null) return;
            var root = _document.rootVisualElement;
            if (root == null) return;

            _promptView = new ControlGlyphPromptView(_provider) { name = "control-glyph-prompt-host-view" };
            _promptView.SetPrompt(_promptTemplate);
            if (_ownsTracker) _tracker.Subscribe();
            _tracker.DeviceChanged += OnDeviceChanged;
            _promptView.SetDevice(_tracker.CurrentDevice);
            root.Add(_promptView);
            IsSubscribed = true;
        }

        void Detach()
        {
            if (_tracker != null && IsSubscribed)
            {
                _tracker.DeviceChanged -= OnDeviceChanged;
                if (_ownsTracker) _tracker.Unsubscribe();
            }
            IsSubscribed = false;

            if (_promptView != null)
            {
                _promptView.RemoveFromHierarchy();
                _promptView.Dispose();
                _promptView = null;
            }
        }

        void OnDeviceChanged(ControlDeviceFamily family)
        {
            _promptView?.SetDevice(family);
        }
    }
}
