using System.Collections.Generic;
using System.Linq;
using NUnit.Framework;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace Pig.Probes.GreyPigs.Tests
{
    // Проба 2.3.2: раскладка стада детерминирована, а собранные рецептом ассеты дают серую
    // анимированную свинью (Generic-аватар с root motion, зацикленные клипы, серый материал).
    public sealed class GreyPigsProbeTests
    {
        const string Folder = "Assets/Probes/GreyPigs";
        const string ModelPath = Folder + "/pig.fbx";
        const string MaterialPath = Folder + "/GreyPig.mat";
        const string PrefabPath = Folder + "/GreyPig.prefab";
        const string ScenePath = Folder + "/GreyPigs.unity";
        static readonly string[] HerdClips = { "idle", "walk", "trot", "eat", "sniff" };

        [Test]
        public void Layout_SameSeed_SameHerd()
        {
            var a = GreyPigLayout.Build(GreyPigLayout.DefaultCount, GreyPigLayout.DefaultSeed);
            var b = GreyPigLayout.Build(GreyPigLayout.DefaultCount, GreyPigLayout.DefaultSeed);
            Assert.AreEqual(GreyPigLayout.DefaultCount, a.Length);
            for (int i = 0; i < a.Length; i++)
            {
                Assert.AreEqual(a[i].Anchor, b[i].Anchor);
                Assert.AreEqual(a[i].Clip, b[i].Clip);
                Assert.AreEqual(a[i].CycleOffset, b[i].CycleOffset);
                Assert.AreEqual(a[i].CircleRadius, b[i].CircleRadius);
            }

            var other = GreyPigLayout.Build(GreyPigLayout.DefaultCount, GreyPigLayout.DefaultSeed + 1);
            Assert.IsTrue(Enumerable.Range(0, a.Length).Any(i => a[i].Clip != other[i].Clip || a[i].CycleOffset != other[i].CycleOffset),
                "другой сид должен давать другое стадо");
        }

        [Test]
        public void Layout_MixesClipsAndKeepsPigsApart()
        {
            var slots = GreyPigLayout.Build(GreyPigLayout.DefaultCount, GreyPigLayout.DefaultSeed);
            foreach (GreyPigClip clip in System.Enum.GetValues(typeof(GreyPigClip)))
            {
                Assert.IsTrue(slots.Any(s => s.Clip == clip), $"в стаде нет клипа {clip}");
            }
            Assert.AreEqual(slots.Length, slots.Select(s => s.Anchor).Distinct().Count(), "две свиньи в одной клетке");
            foreach (var s in slots)
            {
                Assert.That(s.CycleOffset, Is.InRange(0f, 0.9999999f));
                Assert.That(s.FatWeight, Is.InRange(0f, 100f));
                if (s.IsMoving)
                {
                    // Круг не выходит за половину шага сетки за вычетом полудлины свиньи (0,39 м).
                    Assert.That(s.CircleRadius, Is.GreaterThan(0f).And.LessThan(GreyPigLayout.Spacing - 0.39f * 2f));
                    Assert.Greater(GreyPigLayout.ClipSpeed(s.Clip), 0f);
                }
                else
                {
                    Assert.AreEqual(0f, s.CircleRadius);
                }
            }
        }

        [Test]
        public void Model_HerdClipsLoopAndStayInPlace()
        {
            var clips = AssetDatabase.LoadAllAssetsAtPath(ModelPath).OfType<AnimationClip>()
                .Where(c => !c.name.StartsWith("__preview__"))
                .ToDictionary(c => c.name);
            foreach (var id in HerdClips)
            {
                Assert.IsTrue(clips.ContainsKey(id), $"нет клипа {id}");
                var clip = clips[id];
                Assert.IsTrue(AnimationUtility.GetAnimationClipSettings(clip).loopTime, $"{id} не зациклен");
                // Движение вперёд вынесено в root motion аватара: скорость клипа равна clips.json,
                // а Animator с applyRootMotion = false играет шаг на месте.
                Assert.That(clip.averageSpeed.z, Is.EqualTo(ExpectedSpeed(id)).Within(0.005f), $"{id}: скорость root motion");
                Assert.That(Mathf.Abs(clip.averageSpeed.x), Is.LessThan(0.005f), $"{id}: боковой снос");
            }
        }

        static float ExpectedSpeed(string id) => id == "walk" ? 0.22f : id == "trot" ? 0.52f : 0f;

        [Test]
        public void Prefab_IsGreyAnimatedPig()
        {
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(PrefabPath);
            Assert.IsNotNull(prefab, PrefabPath);
            var animator = prefab.GetComponent<Animator>();
            Assert.IsNotNull(animator);
            Assert.IsNotNull(animator.avatar);
            Assert.IsTrue(animator.avatar.isValid);
            Assert.IsNull(animator.runtimeAnimatorController, "клипы играет GreyPigHerd через Playables");
            Assert.IsFalse(animator.applyRootMotion);
            var probe = Object.Instantiate(prefab);
            try
            {
                var probeAnimator = probe.GetComponent<Animator>();
                probeAnimator.Rebind();
                Assert.IsTrue(probeAnimator.hasRootMotion, "у аватара нет кости root motion");
            }
            finally
            {
                Object.DestroyImmediate(probe);
            }

            var material = AssetDatabase.LoadAssetAtPath<Material>(MaterialPath);
            var renderers = prefab.GetComponentsInChildren<SkinnedMeshRenderer>();
            Assert.AreEqual(1, renderers.Length);
            Assert.IsTrue(renderers[0].sharedMaterials.All(m => m == material));
            var c = material.GetColor("_BaseColor");
            Assert.That(c.r, Is.EqualTo(c.g).Within(1e-4f).And.EqualTo(c.b).Within(1e-4f), "материал не серый");
            Assert.GreaterOrEqual(renderers[0].sharedMesh.GetBlendShapeIndex("fat"), 0);
            Assert.GreaterOrEqual(renderers[0].sharedMesh.GetBlendShapeIndex("thin"), 0);
        }

        [Test]
        public void Scene_HasHerdRecorderAndCamera()
        {
            var setup = EditorSceneManager.GetSceneManagerSetup();
            var scene = EditorSceneManager.OpenScene(ScenePath, OpenSceneMode.Additive);
            try
            {
                var roots = scene.GetRootGameObjects();
                var herd = roots.Select(r => r.GetComponent<GreyPigHerd>()).Single(h => h != null);
                Assert.AreEqual(GreyPigLayout.DefaultCount, herd.Count);
                Assert.AreEqual(AssetDatabase.LoadAssetAtPath<GameObject>(PrefabPath), herd.PigPrefab);
                Assert.AreEqual(HerdClips, herd.Clips.Select(c => c != null ? c.name : null).ToArray());

                var recorder = roots.Select(r => r.GetComponent<GreyPigsFrameRecorder>()).Single(r => r != null);
                Assert.Greater(recorder.WindowSeconds, 0f);
                Assert.IsTrue(roots.Any(r => r.GetComponent<Camera>() != null && r.CompareTag("MainCamera")));
            }
            finally
            {
                EditorSceneManager.CloseScene(scene, true);
                if (setup.Length > 0)
                {
                    EditorSceneManager.RestoreSceneManagerSetup(setup);
                }
            }
        }
    }
}
