#nullable enable
using System;
using System.IO;
using System.Linq;
using Pig.Presentation.Sequences;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using Object = UnityEngine.Object;

namespace Pig.Presentation.Editor
{
    /// <summary>
    /// Where the 2.7 probe finds its data: specs in content/deathclips, victim FBX (converted from the 2.7.2 GLB
    /// pose probes by game/Tools/deathclip/glb_to_fbx.py) and baked ragdoll clips under Assets/Presentation/DeathClips.
    /// </summary>
    public static class DeathClipAssets
    {
        public const string AssetRoot = "Assets/Presentation/DeathClips";
        public const string VictimDir = AssetRoot + "/Victims";
        public const string RagdollDir = AssetRoot + "/Ragdoll";

        public static string RepoRoot => Path.GetFullPath(Path.Combine(Application.dataPath, "..", ".."));

        public static string SpecDir => Path.Combine(RepoRoot, "content", "deathclips");

        public static string EvidenceDir => Path.Combine(RepoRoot, ".evidence", "128");

        public static string[] SpecPaths() =>
            Directory.GetFiles(SpecDir, "*.json").OrderBy(p => p, StringComparer.Ordinal).ToArray();

        public static DeathClipSpec LoadSpec(string path) => DeathClipSpec.Parse(File.ReadAllText(path));

        /// <summary>Victim body: the FBX of the clip or of the ragdoll pose probe (same id).</summary>
        public static string VictimModelPath(string victimRef) => $"{VictimDir}/{victimRef}.fbx";

        public static string RagdollClipPath(string ragdollId, int seed) => $"{RagdollDir}/{ragdollId}.seed{seed}.anim";

        public static GameObject InstantiateVictim(string victimRef)
        {
            var path = VictimModelPath(victimRef);
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path)
                         ?? throw new FileNotFoundException("victim model not imported", path);
            var go = Object.Instantiate(prefab);
            go.name = victimRef;
            return go;
        }

        /// <summary>The one-shot clip inside the victim FBX (Unity adds __preview__ copies that we skip).</summary>
        public static AnimationClip LoadFbxClip(string victimRef)
        {
            var path = VictimModelPath(victimRef);
            var clip = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
                .FirstOrDefault(c => !c.name.StartsWith("__preview__", StringComparison.Ordinal));
            return clip ?? throw new InvalidDataException($"{path}: no animation clip");
        }

        public static AnimationClip? LoadVictimClip(DeathClipSpec spec) => spec.VictimMode switch
        {
            "clip" => LoadFbxClip(spec.VictimRef),
            "pose" => LoadFbxClip(spec.VictimRef),
            "baked_ragdoll" => AssetDatabase.LoadAssetAtPath<AnimationClip>(RagdollClipPath(spec.VictimRef, spec.Seed)),
            _ => null,
        };

        /// <summary>
        /// Replaces the open scene with an empty, unsaved one, so probe objects never land in a project scene.
        /// Call again at the end to leave a clean editor (unity close --if-saved).
        /// </summary>
        public static void ScratchScene() => EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
    }
}
