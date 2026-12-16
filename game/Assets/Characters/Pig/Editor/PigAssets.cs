#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using Object = UnityEngine.Object;

namespace Pig.Characters.Editor
{
    /// <summary>
    /// Where the 2.6 probe finds its data. The model is the D2 export assets/source/pig/pig.fbx copied byte for
    /// byte (same sha256, no Blender step): mesh, 30-bone rig and the eight clips. Clip metadata (frames, loop,
    /// speed, gait phases and duty) comes from assets/source/pig/clips.json, the same file anim_check reads.
    /// </summary>
    public static class PigAssets
    {
        public const string ModelPath = "Assets/Characters/Pig/Model/pig.fbx";
        public const string SourceModel = "assets/source/pig/pig.fbx";
        public const string ClipsFile = "assets/source/pig/clips.json";
        public const string ThresholdsFile = "tools/anim/anim-thresholds.json";
        public const string EvidenceRel = "assets/source/pig/unity";

        public static string RepoRoot => Path.GetFullPath(Path.Combine(Application.dataPath, "..", ".."));
        public static string EvidenceDir => Path.Combine(RepoRoot, EvidenceRel);

        public sealed class ClipInfo
        {
            public string Id = "";
            public int Frames;
            public bool Loop;
            public double SpeedMps;
            public double Duty;
            public Dictionary<string, double> Phases = new();

            /// <summary>animlib.in_contact: planted while the leg phase is below the duty factor.</summary>
            public bool InContact(string legId, int frame)
            {
                if (Duty >= 1.0) return true;
                Phases.TryGetValue(legId, out var ph);
                double p = ((double)frame / Frames + ph) % 1.0;
                return p < Duty - 1e-9;
            }

            /// <summary>animlib.contact_windows: inclusive [start, end] frame runs in 0..frames.</summary>
            public List<(int Start, int End)> ContactWindows(string legId)
            {
                var wins = new List<(int, int)>();
                int? start = null;
                for (int f = 0; f <= Frames; f++)
                {
                    bool c = InContact(legId, f);
                    if (c && start == null) start = f;
                    if (!c && start != null)
                    {
                        wins.Add((start.Value, f - 1));
                        start = null;
                    }
                }
                if (start != null) wins.Add((start.Value, Frames));
                return wins;
            }
        }

        public static int Fps => (int)(JObject.Parse(File.ReadAllText(Path.Combine(RepoRoot, ClipsFile)))["fps"] ?? 30);

        public static List<ClipInfo> LoadClipInfos()
        {
            var root = JObject.Parse(File.ReadAllText(Path.Combine(RepoRoot, ClipsFile)));
            var list = new List<ClipInfo>();
            foreach (var c in (JArray)root["clips"]!)
            {
                var gait = (JObject)c["gait"]!;
                var info = new ClipInfo
                {
                    Id = (string)c["id"]!,
                    Frames = (int)c["frames"]!,
                    Loop = (bool)c["loop"]!,
                    SpeedMps = (double)c["speed_mps"]!,
                    Duty = (double)gait["duty"]!,
                };
                foreach (var p in (JObject)gait["phases"]!) info.Phases[p.Key] = (double)p.Value!;
                list.Add(info);
            }
            return list;
        }

        public static JObject LoadThresholds() => JObject.Parse(File.ReadAllText(Path.Combine(RepoRoot, ThresholdsFile)));

        /// <summary>
        /// Import settings of the pig FBX: Generic rig, no keyframe reduction (the probe measures the clips as
        /// baked), no cameras or lights, no imported materials (the PigToon shader reads the vertex palette).
        /// Returns true when something changed and the model was reimported.
        /// </summary>
        public static bool ConfigureImporter()
        {
            var importer = (ModelImporter?)AssetImporter.GetAtPath(ModelPath)
                           ?? throw new FileNotFoundException("pig model not imported", ModelPath);
            bool changed = false;
            void Set<T>(T current, T wanted, Action<T> apply)
            {
                if (EqualityComparer<T>.Default.Equals(current, wanted)) return;
                apply(wanted);
                changed = true;
            }
            Set(importer.animationType, ModelImporterAnimationType.Generic, v => importer.animationType = v);
            Set(importer.animationCompression, ModelImporterAnimationCompression.Off, v => importer.animationCompression = v);
            Set(importer.resampleCurves, true, v => importer.resampleCurves = v);
            Set(importer.importCameras, false, v => importer.importCameras = v);
            Set(importer.importLights, false, v => importer.importLights = v);
            Set(importer.importBlendShapes, true, v => importer.importBlendShapes = v);
            Set(importer.materialImportMode, ModelImporterMaterialImportMode.None, v => importer.materialImportMode = v);
            Set(importer.isReadable, true, v => importer.isReadable = v);
            if (changed) importer.SaveAndReimport();
            return changed;
        }

        [MenuItem("Tools/Pig/Pig 2.6/Configure model import")]
        public static void ConfigureImporterMenu() =>
            Debug.Log($"PIG26_IMPORT {(ConfigureImporter() ? "updated" : "unchanged")} {ModelPath}");

        /// <summary>Clips of the FBX by D2 id ("rig|walk" → "walk"); Unity's __preview__ copies are skipped.</summary>
        public static Dictionary<string, AnimationClip> LoadClips()
        {
            var result = new Dictionary<string, AnimationClip>(StringComparer.Ordinal);
            foreach (var clip in AssetDatabase.LoadAllAssetsAtPath(ModelPath).OfType<AnimationClip>())
            {
                if (clip.name.StartsWith("__preview__", StringComparison.Ordinal)) continue;
                int bar = clip.name.LastIndexOf('|');
                result[bar >= 0 ? clip.name[(bar + 1)..] : clip.name] = clip;
            }
            return result;
        }

        private static Material? _material;

        /// <summary>PigToon with the vertex palette of the D2 mesh (shared by all probe instances).</summary>
        public static Material PigMaterial()
        {
            if (_material != null) return _material;
            var shader = Shader.Find("Pig/PigToon") ?? Shader.Find("Universal Render Pipeline/Lit");
            _material = new Material(shader) { name = "pig26 PigToon", hideFlags = HideFlags.DontSave };
            return _material;
        }

        public static GameObject InstantiatePig(string name)
        {
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(ModelPath)
                         ?? throw new FileNotFoundException("pig model not imported", ModelPath);
            var go = Object.Instantiate(prefab);
            go.name = name;
            go.transform.SetPositionAndRotation(Vector3.zero, Quaternion.identity);
            var mat = PigMaterial();
            foreach (var r in go.GetComponentsInChildren<Renderer>(true))
            {
                var mats = new Material[Math.Max(1, r.sharedMaterials.Length)];
                for (int i = 0; i < mats.Length; i++) mats[i] = mat;
                r.sharedMaterials = mats;
            }
            // Offline capture renders several frames inside one editor frame: skin from the current bones every time.
            foreach (var smr in go.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                smr.forceMatrixRecalculationPerRender = true;
                smr.updateWhenOffscreen = true;
            }
            return go;
        }

        /// <summary>Replaces the open scene with an empty, unsaved one, so probe objects never land in a project scene.</summary>
        public static void ScratchScene() => EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);

        public static string Sha256(string path)
        {
            using var sha = System.Security.Cryptography.SHA256.Create();
            using var f = File.OpenRead(path);
            return string.Concat(sha.ComputeHash(f).Select(b => b.ToString("x2")));
        }
    }
}
