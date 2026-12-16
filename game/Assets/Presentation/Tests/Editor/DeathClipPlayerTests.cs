#nullable enable
using System.Collections.Generic;
using System.IO;
using System.Linq;
using NUnit.Framework;
using Pig.Presentation.Editor;
using Pig.Presentation.Sequences;
using Sim.Core;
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

        [Test]
        public void BakedRagdollHasNoNaNIsDeterministicAndMatchesShippedClip()
        {
            var spec = DeathClipAssets.SpecPaths().Select(DeathClipAssets.LoadSpec)
                .Single(s => s.VictimMode == "baked_ragdoll");
            int frames = DeathClipProbe.FramesUntilCut(spec);
            foreach (var seed in DeathClipRagdollBaker.ProbeSeeds)
            {
                var a = DeathClipRagdollBaker.Bake(spec.VictimRef, seed, frames);
                var b = DeathClipRagdollBaker.Bake(spec.VictimRef, seed, frames);
                try
                {
                    CollectionAssert.IsEmpty(a.NaNFrames, $"seed {seed}: NaN in the ragdoll");
                    Assert.AreEqual(a.ClipHash, b.ClipHash, $"seed {seed}: two bakes differ");
                    Assert.IsTrue(a.IsolatedPhysics, "bake must run in its own physics scene");
                    Assert.That(a.MaxPelvisHeight, Is.LessThan(1.5f), $"seed {seed}: ragdoll exploded");
                    if (seed == spec.Seed)
                    {
                        var shipped = DeathClipAssets.LoadVictimClip(spec);
                        Assert.IsNotNull(shipped, "baked clip for the spec seed is committed");
                        Assert.AreEqual(a.ClipHash, DeathClipRagdollBaker.HashClip(shipped!, spec.VictimRef, frames),
                            "committed clip is stale: run Tools/Pig/Death Clips/Bake ragdolls");
                    }
                }
                finally
                {
                    Object.DestroyImmediate(a.Clip);
                    Object.DestroyImmediate(b.Clip);
                }
            }
        }

        [Test]
        public void SpecParserRejectsUnknownCause()
        {
            var json = File.ReadAllText(Path.Combine(DeathClipAssets.SpecDir, "fight.none.json"))
                .Replace("\"cause\": \"fight\"", "\"cause\": \"capture\"").Replace("\"fight.none\"", "\"capture.none\"");
            Assert.Throws<System.FormatException>(() => DeathClipSpec.Parse(json));
        }
    }
}
