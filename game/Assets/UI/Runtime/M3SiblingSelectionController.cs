using System;
using System.Collections.Generic;
using UnityEngine.UIElements;

namespace Pig.UI.M3
{
    [Serializable]
    public sealed class M3SiblingCard
    {
        public string id;
        public string nameKey;
        public int weightKg;
        public string locationKey;
        public string traitKey;
    }

    /// <summary>sibling-selection.uxml: one card per available sibling, or the empty state.</summary>
    public sealed class M3SiblingSelectionController : M3ScreenController
    {
        readonly VisualElement _available, _empty;
        readonly ScrollView _options;
        readonly Label _countdown;
        IReadOnlyList<M3SiblingCard> _cards = new List<M3SiblingCard>();
        int _seconds;

        public event Action<string> SiblingChosen;
        public event Action Dismissed;

        public int CardCount => _cards.Count;
        public bool IsEmpty => _cards.Count == 0;

        public M3SiblingSelectionController(VisualElement root, M3UiLocalization loc) : base(root, loc)
        {
            _available = Root.Q("sibling-available");
            _empty = Root.Q("sibling-empty");
            _options = Root.Q<ScrollView>("sibling-options");
            _countdown = Root.Q<Label>("sibling-countdown");
            if (_available == null || _empty == null || _options == null)
                throw new ArgumentException("root does not contain sibling-selection.uxml");
            Root.Q<Button>("leave-sibling-choice").clicked += () => Dismissed?.Invoke();
            _options.Clear(); // cards are generated from data
        }

        public void Show(IReadOnlyList<M3SiblingCard> cards, int secondsRemaining)
        {
            _cards = cards ?? new List<M3SiblingCard>();
            _seconds = secondsRemaining;
            Render();
            FocusButton(IsEmpty ? "leave-sibling-choice" : "choose-sibling");
        }

        public void SetSecondsRemaining(int seconds)
        {
            _seconds = seconds;
            Loc.Set(_countdown, "ui_m3.sibling.countdown", new Dictionary<string, string> { { "seconds", seconds.ToString() } });
        }

        /// <summary>Re-render after a locale or input-device change.</summary>
        public void Render()
        {
            SetVisible(_available, !IsEmpty);
            SetVisible(_empty, IsEmpty);
            _options.Clear();
            for (int i = 0; i < _cards.Count; i++) _options.Add(BuildCard(_cards[i], i));
            Loc.Bind(Root);
            SetSecondsRemaining(_seconds);
        }

        VisualElement BuildCard(M3SiblingCard c, int index)
        {
            var card = new VisualElement { name = "sibling-card-" + index };
            card.AddToClassList("m3-card");
            card.Add(MakeLabel("sibling-name", "m3-card-title", c.nameKey));
            card.Add(MakeLabel("sibling-weight", "m3-copy", "ui_m3.sibling.weight", ("weight", c.weightKg.ToString())));
            card.Add(MakeLabel("sibling-location", "m3-copy", "ui_m3.sibling.location", ("location", Loc.Get(c.locationKey))));
            card.Add(MakeLabel("sibling-trait", "m3-copy", "ui_m3.sibling.trait", ("trait", Loc.Get(c.traitKey))));
            var choose = new Button { name = index == 0 ? "choose-sibling" : "choose-sibling-" + index };
            choose.AddToClassList("m3-button");
            choose.AddToClassList("m3-primary");
            Loc.Set(choose, "ui_m3.sibling.choose");
            string id = c.id;
            choose.clicked += () => SiblingChosen?.Invoke(id);
            card.Add(choose);
            return card;
        }

        Label MakeLabel(string name, string cls, string key, params (string, string)[] vars)
        {
            var l = new Label { name = name };
            l.AddToClassList(cls);
            var d = new Dictionary<string, string>();
            foreach (var (k, v) in vars) d[k] = v;
            Loc.Set(l, key, d);
            return l;
        }
    }
}
