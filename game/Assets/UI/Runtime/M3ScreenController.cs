using System;
using System.Collections.Generic;
using UnityEngine.UIElements;

namespace Pig.UI.M3
{
    /// <summary>
    /// Base for M3 screens. Handles keyboard/gamepad navigation (NavigationMove/Submit/Cancel events)
    /// with predictable cyclic focus over visible buttons only. Never touches Time.timeScale.
    /// </summary>
    public abstract class M3ScreenController
    {
        public const string HiddenClass = "m3-hidden";

        protected readonly VisualElement Root;
        protected readonly M3UiLocalization Loc;

        protected M3ScreenController(VisualElement root, M3UiLocalization loc)
        {
            Root = root ?? throw new ArgumentNullException(nameof(root));
            Loc = loc ?? throw new ArgumentNullException(nameof(loc));
            Root.RegisterCallback<NavigationMoveEvent>(OnNavigationMove, TrickleDown.TrickleDown);
            Root.RegisterCallback<NavigationCancelEvent>(OnNavigationCancelInternal);
        }

        public string FocusedName => (Root.panel?.focusController?.focusedElement as VisualElement)?.name;

        protected static void SetVisible(VisualElement e, bool visible)
        {
            if (e == null) return;
            if (visible) e.RemoveFromClassList(HiddenClass); else e.AddToClassList(HiddenClass);
        }

        public static bool IsVisible(VisualElement e)
        {
            for (var p = e; p != null; p = p.parent)
                if (p.ClassListContains(HiddenClass) || p.resolvedStyle.display == DisplayStyle.None) return false;
            return true;
        }

        public bool IsVisibleName(string name)
        {
            var e = Root.Q(name);
            return e != null && IsVisible(e);
        }

        protected List<Button> VisibleButtons()
        {
            var list = new List<Button>();
            Root.Query<Button>().ForEach(b => { if (b.focusable && b.enabledSelf && IsVisible(b)) list.Add(b); });
            return list;
        }

        protected void FocusButton(string name)
        {
            var b = Root.Q<Button>(name);
            if (b == null) return;
            if (IsVisible(b)) b.Focus();
            // Style/display of a just-shown element resolves on the next panel update: retry until focus lands.
            int attempts = 0;
            b.schedule.Execute(() => { if (IsVisible(b)) b.Focus(); })
                .Every(16).Until(() => (Root.panel?.focusController?.focusedElement == b) || ++attempts > 30);
        }

        public void MoveFocus(bool forward)
        {
            var buttons = VisibleButtons();
            if (buttons.Count == 0) return;
            int idx = buttons.IndexOf(Root.panel?.focusController?.focusedElement as Button);
            int next = idx < 0 ? (forward ? 0 : buttons.Count - 1)
                : (idx + (forward ? 1 : buttons.Count - 1)) % buttons.Count;
            buttons[next].Focus();
        }

        void OnNavigationMove(NavigationMoveEvent evt)
        {
            bool? forward = null;
            switch (evt.direction)
            {
                case NavigationMoveEvent.Direction.Down:
                case NavigationMoveEvent.Direction.Right:
                case NavigationMoveEvent.Direction.Next: forward = true; break;
                case NavigationMoveEvent.Direction.Up:
                case NavigationMoveEvent.Direction.Left:
                case NavigationMoveEvent.Direction.Previous: forward = false; break;
            }
            if (forward == null) return;
            MoveFocus(forward.Value);
            evt.StopPropagation();
            Root.panel?.focusController?.IgnoreEvent(evt);
        }

        void OnNavigationCancelInternal(NavigationCancelEvent evt)
        {
            if (OnCancel()) { evt.StopPropagation(); Root.panel?.focusController?.IgnoreEvent(evt); }
        }

        /// <summary>Return true when the cancel request was consumed.</summary>
        protected virtual bool OnCancel() => false;
    }
}
