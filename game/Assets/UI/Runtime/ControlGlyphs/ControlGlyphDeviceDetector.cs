using System;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;

namespace Pig.UI.M3
{
    /// <summary>
    /// Classifies Unity Input System devices into ControlDeviceFamily values.
    /// Includes pure string-based classification so all target families are deterministically testable
    /// without physical Deck or PlayStation hardware.
    /// </summary>
    public static class ControlGlyphDeviceDetector
    {
        public static ControlDeviceFamily Classify(InputDevice device)
        {
            if (device == null) return ControlDeviceFamily.KeyboardMouse;
            return Classify(
                device.layout,
                device.name,
                device.description.product,
                device.description.manufacturer);
        }

        public static bool TryClassify(InputDevice device, out ControlDeviceFamily family)
        {
            if (device == null)
            {
                family = ControlDeviceFamily.KeyboardMouse;
                return false;
            }

            return TryClassify(
                device.layout,
                device.name,
                device.description.product,
                device.description.manufacturer,
                out family);
        }

        public static ControlDeviceFamily Classify(string layout, string name, string product = null, string manufacturer = null)
        {
            return TryClassify(layout, name, product, manufacturer, out var family)
                ? family
                : ControlDeviceFamily.KeyboardMouse;
        }

        public static bool TryClassify(
            string layout,
            string name,
            string product,
            string manufacturer,
            out ControlDeviceFamily family)
        {
            var l = (layout ?? string.Empty).ToLowerInvariant();
            var n = (name ?? string.Empty).ToLowerInvariant();
            var p = (product ?? string.Empty).ToLowerInvariant();
            var m = (manufacturer ?? string.Empty).ToLowerInvariant();
            var combined = $"{l} {n} {p} {m}";

            // Steam Deck must be checked before generic gamepad/xbox fallbacks (Deck exposes Neptune/Steam Deck IDs).
            if (ContainsAny(combined, "steamdeck", "steam deck", "neptune") ||
                (m.Contains("valve") && ContainsAny(combined, "deck", "gamepad", "controller")))
            {
                family = ControlDeviceFamily.SteamDeck;
                return true;
            }

            if (ContainsAny(combined, "dualshock", "dualsense", "playstation", "ps5", "ps4", "ps3") ||
                (m.Contains("sony") && ContainsAny(combined, "wireless controller", "gamepad", "controller", "dual")))
            {
                family = ControlDeviceFamily.PlayStation;
                return true;
            }

            if (ContainsAny(combined, "xinput", "xbox", "x-box"))
            {
                family = ControlDeviceFamily.Xbox;
                return true;
            }

            if (ContainsAny(l, "keyboard", "mouse", "pointer") || ContainsAny(n, "keyboard", "mouse", "pointer"))
            {
                family = ControlDeviceFamily.KeyboardMouse;
                return true;
            }

            if (ContainsAny(l, "gamepad", "joystick") || ContainsAny(n, "gamepad", "joystick"))
            {
                // Generic gamepad defaults to Xbox button layout on desktop PCs.
                family = ControlDeviceFamily.Xbox;
                return true;
            }

            family = ControlDeviceFamily.KeyboardMouse;
            return false;
        }

        static bool ContainsAny(string text, params string[] needles)
        {
            for (int i = 0; i < needles.Length; i++)
                if (text.Contains(needles[i])) return true;
            return false;
        }
    }

    /// <summary>
    /// Tracks the active control device family from Unity Input System events,
    /// with an explicit override for deterministic tests and device previews.
    /// Always call Dispose() to unsubscribe InputSystem callbacks cleanly.
    /// </summary>
    public sealed class ControlGlyphDeviceTracker : IDisposable
    {
        ControlDeviceFamily _detectedDevice;
        ControlDeviceFamily? _overrideDevice;
        bool _subscribed;
        bool _disposed;

        public event Action<ControlDeviceFamily> DeviceChanged;

        public ControlDeviceFamily DetectedDevice => _detectedDevice;
        public ControlDeviceFamily? OverrideDevice => _overrideDevice;
        public ControlDeviceFamily CurrentDevice => _overrideDevice ?? _detectedDevice;
        public bool IsSubscribed => _subscribed;

        public ControlGlyphDeviceTracker(
            ControlDeviceFamily initialDevice = ControlDeviceFamily.KeyboardMouse,
            bool subscribeToInputSystem = true)
        {
            _detectedDevice = initialDevice;
            if (subscribeToInputSystem)
            {
                Subscribe();
            }
        }

        public void Subscribe()
        {
            if (_disposed || _subscribed) return;
            InputSystem.onEvent += OnInputEvent;
            InputSystem.onDeviceChange += OnDeviceChange;
            _subscribed = true;
        }

        public void Unsubscribe()
        {
            if (!_subscribed) return;
            InputSystem.onEvent -= OnInputEvent;
            InputSystem.onDeviceChange -= OnDeviceChange;
            _subscribed = false;
        }

        public void SetOverride(ControlDeviceFamily? deviceOverride)
        {
            var previous = CurrentDevice;
            _overrideDevice = deviceOverride;
            var current = CurrentDevice;
            if (current != previous) DeviceChanged?.Invoke(current);
        }

        public bool NotifyDeviceActivity(InputDevice device)
        {
            if (_disposed || device == null) return false;
            if (!ControlGlyphDeviceDetector.TryClassify(device, out var family)) return false;
            SetDetected(family);
            return true;
        }

        public bool NotifyDeviceActivity(string layout, string name, string product = null, string manufacturer = null)
        {
            if (_disposed) return false;
            if (!ControlGlyphDeviceDetector.TryClassify(layout, name, product, manufacturer, out var family)) return false;
            SetDetected(family);
            return true;
        }

        void SetDetected(ControlDeviceFamily family)
        {
            var previous = CurrentDevice;
            _detectedDevice = family;
            var current = CurrentDevice;
            if (current != previous) DeviceChanged?.Invoke(current);
        }

        void OnInputEvent(InputEventPtr eventPtr, InputDevice device)
        {
            if (_disposed || !eventPtr.valid || device == null) return;
            if (!eventPtr.IsA<StateEvent>() && !eventPtr.IsA<DeltaStateEvent>()) return;
            NotifyDeviceActivity(device);
        }

        void OnDeviceChange(InputDevice device, InputDeviceChange change)
        {
            if (_disposed || device == null) return;
            if (change == InputDeviceChange.Removed || change == InputDeviceChange.Disconnected)
            {
                if (ControlGlyphDeviceDetector.TryClassify(device, out var removedFamily) && removedFamily == _detectedDevice)
                {
                    SetDetected(ControlDeviceFamily.KeyboardMouse);
                }
            }
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            Unsubscribe();
            DeviceChanged = null;
        }
    }
}
