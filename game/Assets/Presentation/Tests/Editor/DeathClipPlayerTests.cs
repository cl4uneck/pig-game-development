#nullable enable
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using NUnit.Framework;
using Pig.Presentation.Editor;
using Pig.Presentation.Sequences;
using Sim.Core;
using UnityEditor;
using UnityEngine;

namespace Pig.Presentation.Tests
{
    /// <summary>
    /// Roadmap 2.7: each DeathClipSpec plays deterministically (two runs, equal frame hashes), the baked ragdoll has
    /// no NaN, the clip is 2-4 s, skip works from skip_after_s within one frame, and the transition to sibling
    /// choice is in the playback log. Headless; video is written by DeathClipProbe on a machine with a GPU.
    /// </summary>
    public sealed class DeathClipPlayerTests
    {
        private static IEnumerable<string> SpecIds() =>
            DeathClipAssets.SpecPaths().Select(Path.GetFileNameWithoutExtension);

        private static DeathClipSpec Load(string id) =>
            DeathClipAssets.LoadSpec(Path.Combine(DeathClipAssets.SpecDir, id + ".json"));

        [SetUp]
        public void SetUp() => DeathClipAssets.ScratchScene();

        [TearDown]
        public void TearDown() => DeathClipAssets.ScratchScene();

        [Test]
        public void EverySimCauseHasASpec()
        {
            var causes = SpecIds().Select(id => Load(id).Cause).ToList();
            CollectionAssert.AreEquivalent(DeathCauses.All, causes);
        }

        [TestCaseSource(nameof(SpecIds))]
        public void ReplayIsDeterministicFiniteAndEndsInTransition(string id)
        {
            var spec = Load(id);
            var a = DeathClipProbe.Run(spec);
            var b = DeathClipProbe.Run(spec);

            CollectionAssert.AreEqual(a.FrameHashes, b.FrameHashes, "frame hashes differ between two runs");
            CollectionAssert.IsEmpty(a.NaNFrames, "NaN or Infinity in a transform");
            CollectionAssert.IsEmpty(a.UnknownVfx, "vfx set without a greybox implementation");

            double seconds = (double)a.FramesDrawn / DeathClipSequencePlayer.FramesPerSecond;
            Assert.That(seconds, Is.InRange(2.0, 4.0), "clip length");
            Assert.That(seconds, Is.LessThanOrEqualTo(DeathClipTimeline.DefaultTotalMaxSeconds + 1e-9));
            Assert.AreEqual(a.FrameCount, a.TransitionFrame, "transition must come on the end frame");
            Assert.IsFalse(a.Skipped);
            Assert.That(a.Log.Count(e => e.Type == "transition"), Is.EqualTo(1));
            Assert.That(a.Log.Any(e => e.Type == "cut"), "finale cut is logged");
            Assert.That(a.Log.Any(e => e.Type == "audio_cut"), "audio cut is logged");
        }

        [TestCaseSource(nameof(SpecIds))]
        public void SkipIsRejectedBeforeSkipAfterAndTransitionsWithinOneFrame(string id)
        {
            var spec = Load(id);
            var probe = DeathClipProbe.Run(spec);
            int avail = probe.SkipAvailableFrame;
            Assert.That(avail, Is.EqualTo(15), "skip_after_s 0.5 s at 30 Hz");

            var run = DeathClipProbe.Run(spec, new[] { 0, avail - 1, avail });
            CollectionAssert.AreEqual(new[] { 0, avail - 1 }, run.RejectedSkipFrames);
            Assert.IsTrue(run.Skipped);
            Assert.That(run.TransitionFrame - run.SkipRequestFrame, Is.InRange(0, 1));
            Assert.AreEqual(avail, run.FramesDrawn, "nothing is drawn after the skip");
            Assert.That(run.Log.Count(e => e.Type == "transition"), Is.EqualTo(1));
            // Skipped and natural runs share the frames before the skip.
            CollectionAssert.AreEqual(probe.FrameHashes.Take(avail), run.FrameHashes);
        }

        [TestCaseSource(nameof(SpecIds))]
        public void VictimClipAndSquashMoveTheVictim(string id)
        {
            var spec = Load(id);
            var victim = DeathClipAssets.InstantiateVictim(spec.VictimRef);
            using var stage = DeathClipStage.Build(spec, victim);
            var player = new DeathClipSequencePlayer(spec, stage, DeathClipAssets.LoadVictimClip(spec));
            var pelvis = victim.GetComponentsInChildren<Transform>(true).First(t => t.name == "pelvis");
            player.Tick();
            var start = pelvis.position;
            float startTop = Top(victim);
            while (player.Frame < 24) player.Tick();
            float moved = (pelvis.position - start).magnitude;
            float endTop = Top(victim);
            TestContext.WriteLine($"{id}: pelvis moved {moved:F3} m, top {startTop:F3} -> {endTop:F3}, pivot {stage.VictimPivot.localScale}");
            Assert.That(moved, Is.GreaterThan(0.02f), "victim clip does not move the rig");
            Assert.That(endTop, Is.LessThan(startTop * 0.8f), "victim is not squashed or knocked down before the cut");
        }

        private static float Top(GameObject go)
        {
            float top = float.MinValue;
            foreach (var r in go.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                var mesh = new Mesh();
                r.BakeMesh(mesh, true);
                foreach (var v in mesh.vertices) top = Mathf.Max(top, r.transform.TransformPoint(v).y);
                Object.DestroyImmediate(mesh);
            }
            return top;
        }

        [Test]
        public void FreezeStopsVictimClipTimeOnly()
        {
            var spec = Load("electric_fence.none");
            var victim = DeathClipAssets.InstantiateVictim(spec.VictimRef);
            using var stage = DeathClipStage.Build(spec, victim);
            var player = new DeathClipSequencePlayer(spec, stage, DeathClipAssets.LoadVictimClip(spec));
            Assert.AreEqual(0.6, player.ClipTimeAt(0.6), 1e-9);
            Assert.AreEqual(0.6, player.ClipTimeAt(0.7), 1e-9);
            Assert.AreEqual(0.6, player.ClipTimeAt(0.8), 1e-9);
            Assert.AreEqual(0.7, player.ClipTimeAt(0.9), 1e-9);
        }

        private static DeathClipSpec RagdollSpec() => DeathClipAssets.SpecPaths().Select(DeathClipAssets.LoadSpec)
            .Single(s => s.VictimMode == "baked_ragdoll");

        [Test]
        public void BakedRagdollHasNoNaNIsDeterministicAndMatchesShippedClip()
        {
            var spec = RagdollSpec();
            int frames = DeathClipProbe.FramesUntilCut(spec);
            foreach (var seed in DeathClipRagdollBaker.ProbeSeeds.Append(spec.Seed).Distinct())
            {
                var a = DeathClipRagdollBaker.Bake(spec.VictimRef, seed, frames);
                DeathClipRagdollBaker.BakeResult? b = null;
                try
                {
                    b = DeathClipRagdollBaker.Bake(spec.VictimRef, seed, frames);
                    foreach (var bake in new[] { a, b })
                    {
                        CollectionAssert.IsEmpty(bake.NaNFrames, $"seed {seed}: non-finite transform");
                        Assert.IsTrue(bake.IsolatedPhysics, $"seed {seed}: bake must use isolated physics");
                        Assert.That(bake.MaxPelvisHeight, Is.LessThan(1.5f), $"seed {seed}: ragdoll exploded");
                    }
                    Assert.AreEqual(a.ClipHash, b.ClipHash, $"seed {seed}: two bakes differ");
                    if (seed != spec.Seed) continue;

                    var shipped = DeathClipAssets.LoadVictimClip(spec);
                    Assert.IsNotNull(shipped, $"seed {seed}: missing committed ragdoll clip");
                    AssertClipMatches(spec, a.Clip, shipped!);
                    // PhysX is repeatable locally, but only the authoring platform must match bit for bit.
                    if (RuntimeInformation.IsOSPlatform(OSPlatform.OSX) &&
                        RuntimeInformation.ProcessArchitecture == Architecture.Arm64)
                        Assert.AreEqual(a.ClipHash, DeathClipRagdollBaker.HashClip(shipped!, spec.VictimRef, frames),
                            $"seed {seed}: committed clip is stale on macOS ARM64");
                }
                finally
                {
                    Object.DestroyImmediate(a.Clip);
                    if (b != null) Object.DestroyImmediate(b.Clip);
                }
            }
        }

        private static IEnumerable<(string path, System.Type type, string property)> Bindings(AnimationClip clip) =>
            AnimationUtility.GetCurveBindings(clip).Where(c => c.type == typeof(Transform))
                .Select(c => (c.path, c.type, c.propertyName));

        private static void AssertClipMatches(DeathClipSpec spec, AnimationClip fresh, AnimationClip shipped)
        {
            int frames = DeathClipProbe.FramesUntilCut(spec);
            const int fps = DeathClipRagdollBaker.Fps;
            Assert.AreEqual(fps, shipped.frameRate, $"seed {spec.Seed}: frame rate");
            Assert.AreEqual((frames - 1f) / fps, shipped.length, 1e-5f, $"seed {spec.Seed}: duration");
            CollectionAssert.AreEquivalent(Bindings(fresh), Bindings(shipped), $"seed {spec.Seed}: curve bindings");

            var left = DeathClipAssets.InstantiateVictim(spec.VictimRef);
            GameObject? right = null;
            try
            {
                right = DeathClipAssets.InstantiateVictim(spec.VictimRef);
                var bones = left.GetComponentsInChildren<Transform>(true).Select(bone =>
                {
                    string path = AnimationUtility.CalculateTransformPath(bone, left.transform);
                    var peer = path.Length == 0 ? right.transform : right.transform.Find(path);
                    Assert.IsNotNull(peer, $"seed {spec.Seed}: missing bone {path}");
                    return (path, bone, peer);
                }).ToArray();
                // Windows x64 vs macOS ARM64: max local drift 1.09e-7 m before launch and 5.85e-7 m after.
                // Scale and Quaternion.Angle measured zero. Allow one float step near a unit quaternion dot.
                for (int frame = 0; frame < frames; frame++)
                {
                    float time = (float)frame / fps;
                    fresh.SampleAnimation(left, time);
                    shipped.SampleAnimation(right, time);
                    bool launched = frame >= DeathClipRagdollBaker.LaunchFrame;
                    foreach (var (path, a, b) in bones)
                    {
                        string at = $"seed {spec.Seed}, frame {frame}, bone {(path.Length == 0 ? "<root>" : path)}";
                        Assert.IsTrue(Finite(a) && Finite(b), $"{at}: non-finite pose");
                        Assert.That(Vector3.Distance(a.localPosition, b.localPosition),
                            Is.LessThanOrEqualTo(launched ? 1e-6f : 2e-7f), $"{at}: position delta");
                        Assert.That(Quaternion.Angle(a.localRotation, b.localRotation),
                            Is.LessThanOrEqualTo(0.06f), $"{at}: rotation delta (degrees)");
                        Assert.That(Vector3.Distance(a.localScale, b.localScale),
                            Is.LessThanOrEqualTo(1e-6f), $"{at}: scale delta");
                        if (a.name == "pelvis")
                            Assert.That(Mathf.Max(a.position.y, b.position.y), Is.LessThan(1.5f), $"{at}: pelvis height");
                    }
                }
            }
            finally
            {
                Object.DestroyImmediate(left);
                Object.DestroyImmediate(right);
            }
        }

        private static bool Finite(Transform bone)
        {
            var q = bone.localRotation;
            return float.IsFinite(bone.localPosition.sqrMagnitude) && float.IsFinite(Quaternion.Dot(q, q))
                && float.IsFinite(bone.localScale.sqrMagnitude);
        }

        private static void WithClipCopy(System.Action<DeathClipSpec, AnimationClip, AnimationClip> check)
        {
            var spec = RagdollSpec();
            var original = DeathClipAssets.LoadVictimClip(spec)!;
            var copy = Object.Instantiate(original);
            try { check(spec, original, copy); }
            finally { Object.DestroyImmediate(copy); }
        }

        private static EditorCurveBinding PelvisCurve(AnimationClip clip, string property) =>
            AnimationUtility.GetCurveBindings(clip).Single(c => c.path.EndsWith("/pelvis") && c.propertyName == property);

        [Test]
        public void MissingCurveIsRejected() => WithClipCopy((spec, original, copy) =>
        {
            AnimationUtility.SetEditorCurve(copy, PelvisCurve(copy, "m_LocalScale.x"), null);
            var error = Assert.Throws<AssertionException>(() => AssertClipMatches(spec, original, copy));
            StringAssert.Contains("curve bindings", error.Message);
        });

        [Test]
        public void ChangedDurationIsRejected() => WithClipCopy((spec, original, copy) =>
        {
            var binding = PelvisCurve(copy, "m_LocalPosition.x");
            var curve = AnimationUtility.GetEditorCurve(copy, binding);
            curve.AddKey(copy.length + 1f / DeathClipRagdollBaker.Fps, curve.Evaluate(copy.length));
            AnimationUtility.SetEditorCurve(copy, binding, curve);
            var error = Assert.Throws<AssertionException>(() => AssertClipMatches(spec, original, copy));
            StringAssert.Contains("duration", error.Message);
        });

        [Test]
        public void FiveCentimetrePelvisShiftIsRejected() => WithClipCopy((spec, original, copy) =>
        {
            var binding = PelvisCurve(copy, "m_LocalPosition.x");
            var curve = AnimationUtility.GetEditorCurve(copy, binding);
            var key = curve[0];
            key.value += 0.05f;
            curve.MoveKey(0, key);
            AnimationUtility.SetEditorCurve(copy, binding, curve);
            var error = Assert.Throws<AssertionException>(() => AssertClipMatches(spec, original, copy));
            StringAssert.Contains("position delta", error.Message);
        });

        [TestCase(10f)]
        [TestCase(0f)]
        public void RotationComparisonIgnoresSignButRejectsTenDegrees(float degrees) => WithClipCopy((spec, original, copy) =>
        {
            var bindings = "xyzw".Select(axis => PelvisCurve(copy, "m_LocalRotation." + axis)).ToArray();
            var curves = bindings.Select(binding => AnimationUtility.GetEditorCurve(copy, binding)).ToArray();
            var q = new Quaternion(curves[0][0].value, curves[1][0].value, curves[2][0].value, curves[3][0].value);
            var rotated = Quaternion.AngleAxis(degrees, Vector3.up) * q;
            for (int i = 0; i < curves.Length; i++)
            {
                var keys = curves[i].keys;
                keys[0].value = rotated[i];
                for (int j = 0; j < keys.Length; j++)
                {
                    keys[j].value *= -1;
                    keys[j].inTangent *= -1;
                    keys[j].outTangent *= -1;
                }
                curves[i].keys = keys;
            }
            AnimationUtility.SetEditorCurves(copy, bindings, curves);
            if (degrees == 0f)
                AssertClipMatches(spec, original, copy);
            else
            {
                var error = Assert.Throws<AssertionException>(() => AssertClipMatches(spec, original, copy));
                StringAssert.Contains("rotation delta", error.Message);
            }
        });

        [Test]
        public void DifferentSeedIsRejected() => WithClipCopy((spec, _, copy) =>
        {
            int otherSeed = DeathClipRagdollBaker.ProbeSeeds.First(seed => seed != spec.Seed);
            var other = DeathClipRagdollBaker.Bake(spec.VictimRef, otherSeed, DeathClipProbe.FramesUntilCut(spec));
            try
            {
                var error = Assert.Throws<AssertionException>(() => AssertClipMatches(spec, other.Clip, copy));
                StringAssert.Contains("delta", error.Message);
            }
            finally { Object.DestroyImmediate(other.Clip); }
        });

        [Test]
        public void SpecParserRejectsUnknownCause()
        {
            var json = File.ReadAllText(Path.Combine(DeathClipAssets.SpecDir, "fight.none.json"))
                .Replace("\"cause\": \"fight\"", "\"cause\": \"capture\"").Replace("\"fight.none\"", "\"capture.none\"");
            Assert.Throws<System.FormatException>(() => DeathClipSpec.Parse(json));
        }
    }
}
