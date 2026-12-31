using System;
using System.IO;
using UnityEngine;
using UnityEngine.UIElements;

namespace Pig.UI.M3.Tests
{
    /// <summary>Real UIDocument + PanelSettings rendered into a RenderTexture of the requested resolution.</summary>
    public sealed class M3PanelHost : IDisposable
    {
        readonly GameObject _go;
        readonly RenderTexture _rt;
        readonly PanelSettings _settings;
        readonly ThemeStyleSheet _theme;

        public UIDocument Document { get; }
        public VisualElement Root => Document.rootVisualElement;
        public int Width { get; }
        public int Height { get; }

        public M3PanelHost(int width, int height)
        {
            Width = width; Height = height;
            _rt = new RenderTexture(width, height, 24) { name = $"m3-panel-{width}x{height}" };
            _rt.Create();
            _theme = ScriptableObject.CreateInstance<ThemeStyleSheet>();
            _settings = ScriptableObject.CreateInstance<PanelSettings>();
            _settings.scaleMode = PanelScaleMode.ConstantPixelSize;
            _settings.scale = 1f;
            _settings.targetTexture = _rt;
            _settings.themeStyleSheet = _theme;
            _go = new GameObject("M3PanelHost");
            _go.SetActive(false);
            Document = _go.AddComponent<UIDocument>();
            Document.panelSettings = _settings;
            _go.SetActive(true);
            var r = Document.rootVisualElement;
            // The empty runtime theme carries no font: give the test panel the built-in one so text really measures.
            r.style.unityFontDefinition = new StyleFontDefinition(FontDefinition.FromFont(Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf")));
            r.style.position = Position.Absolute;
            r.style.left = 0; r.style.top = 0; r.style.right = 0; r.style.bottom = 0;
        }

        public static VisualTreeAsset LoadUxml(string file)
        {
#if UNITY_EDITOR
            var asset = UnityEditor.AssetDatabase.LoadAssetAtPath<VisualTreeAsset>("Assets/UI/M3/" + file);
            if (asset == null) throw new FileNotFoundException("Assets/UI/M3/" + file);
            return asset;
#else
            throw new NotSupportedException("UXML loading in tests requires the Editor");
#endif
        }

        /// <summary>Replaces the document content with the screen and returns the instantiated tree.</summary>
        public VisualElement Show(string uxml)
        {
            Root.Clear();
            var tree = LoadUxml(uxml).Instantiate();
            tree.style.flexGrow = 1;
            Root.Add(tree);
            return tree;
        }

        public void Dispose()
        {
            UnityEngine.Object.Destroy(_go);
            UnityEngine.Object.Destroy(_settings);
            UnityEngine.Object.Destroy(_theme);
            _rt.Release();
            UnityEngine.Object.Destroy(_rt);
        }
    }

    [Serializable] public sealed class FixtureRoles { public string host; public string guest; }
    [Serializable] public sealed class FixtureLeave { public string initialFocus; public string returnFocus; public FixtureRoles noticeByRole; }
    [Serializable] public sealed class FixtureSibling { public string id; public string nameKey; public int weightKg; public string locationKey; public string traitKey; }
    [Serializable] public sealed class FixtureState
    {
        public string screen; public string initialFocus; public string[] visible; public string[] hidden;
        public int secondsRemaining; public FixtureSibling[] siblings; public bool hostTickContinues;
        public bool voteTimersContinue; public bool castsVote; public FixtureLeave leaveConfirmation;
    }
    [Serializable] public sealed class Fixture
    {
        public FixtureState siblingAvailable; public FixtureState siblingPoolEmpty; public FixtureState localPauseOverlay;
        public static Fixture Load() =>
            JsonUtility.FromJson<Fixture>(File.ReadAllText(Path.Combine(Application.dataPath, "UI", "M3", "ui-states.fixture.json")));
    }
}
