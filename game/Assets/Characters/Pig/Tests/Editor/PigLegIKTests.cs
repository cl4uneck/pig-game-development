#nullable enable
using System.Collections.Generic;
using System.Linq;
using NUnit.Framework;
using Pig.Characters.Editor;
using UnityEngine;

namespace Pig.Characters.Tests
{
    /// <summary>
    /// Roadmap 2.6 in Unity: the two-bone solver, the ground planes, the imported D2 pig (8 clips, rig budget),
    /// the IK criteria (slide &lt; 2 cm, penetration &lt; 1 cm, closed loops) for every clip on flat ground and on
    /// 20° slopes, and the first-person snout view. Thresholds come from tools/anim/anim-thresholds.json.
    /// </summary>
    public sealed class PigLegIKTests
    {
        private static readonly string[] GroundIds = { "flat", "up20", "down20", "cross20" };

        private static IEnumerable<TestCaseData> ClipGroundCases() =>
            from clip in PigAssets.LoadClipInfos()
            from ground in GroundIds
            select new TestCaseData(clip.Id, ground).SetName($"Criteria_{clip.Id}_{ground}");

        [SetUp]
        public void SetUp() => PigAssets.ScratchScene();

        [TearDown]
        public void TearDown() => PigAssets.ScratchScene();

        [Test]
        public void TwoBoneSolverReachesTargetsAndKeepsTheKneeSide()
        {
            var a = new GameObject("a").transform;
            var b = new GameObject("b").transform;
            var c = new GameObject("c").transform;
            try
            {
                b.SetParent(a, false);
                c.SetParent(b, false);
                var targets = new[]
                {
                    new Vector3(0f, -0.15f, 0.03f), new Vector3(0.02f, -0.12f, -0.05f),
                    new Vector3(0f, -0.19f, 0f), new Vector3(-0.03f, -0.08f, 0.06f),
                };
                foreach (var target in targets)
                {
                    a.SetPositionAndRotation(Vector3.zero, Quaternion.identity);
                    b.localPosition = new Vector3(0f, -0.1f, 0.03f);
                    b.localRotation = Quaternion.identity;
                    c.localPosition = new Vector3(0f, -0.1f, -0.03f);
                    var bendBefore = Vector3.Cross(c.position - a.position, b.position - a.position).normalized;
                    PigLegIK.SolveTwoBone(a, b, c, target, Vector3.right);
                    Assert.That(Vector3.Distance(c.position, target), Is.LessThan(1e-4f), $"target {target}");
                    var bendAfter = Vector3.Cross(c.position - a.position, b.position - a.position).normalized;
                    Assert.That(Vector3.Dot(bendBefore, bendAfter), Is.GreaterThan(0.5f), "knee flipped");
                }
            }
            finally
            {
                Object.DestroyImmediate(a.gameObject);
            }
        }

        [Test]
        public void SlopePlaneRisesUphillByTheSlopeAngle()
        {
            var plane = PlaneGround.Slope(Vector3.zero, Vector3.forward, 20f);
            Assert.That(plane.Sample(new Vector3(0.3f, 5f, 1f), out var p, out var n), Is.True);
            Assert.That(p.y, Is.EqualTo(Mathf.Tan(20f * Mathf.Deg2Rad)).Within(1e-5f));
            Assert.That(Vector3.Angle(n, Vector3.up), Is.EqualTo(20f).Within(1e-3f));
            Assert.That(plane.SignedDistance(p + n * 0.01f), Is.EqualTo(0.01f).Within(1e-6f));
        }

        [Test]
        public void ImportedPigHasEightClipsAndFitsTheRigBudget()
        {
            PigAssets.ConfigureImporter();
            var clips = PigAssets.LoadClips();
            var ids = PigAssets.LoadClipInfos().Select(i => i.Id).ToList();
            Assert.That(ids, Has.Count.EqualTo(8));
            CollectionAssert.IsSubsetOf(ids, clips.Keys);
            using var pig = new PigRigInstance("test pig");
            Assert.That(pig.Skeleton.Root.GetComponentsInChildren<Transform>(true).Length, Is.LessThanOrEqualTo(35));
            Assert.That(pig.Skin.sharedMesh.triangles.Length / 3, Is.LessThanOrEqualTo(5000));
            Assert.That(pig.Skeleton.HeadCam, Is.Not.Null, "head_cam socket");
            foreach (var info in PigAssets.LoadClipInfos())
                Assert.That(clips[info.Id].length * PigAssets.Fps, Is.EqualTo(info.Frames).Within(0.01), info.Id);
        }

        [TestCaseSource(nameof(ClipGroundCases))]
        public void IkMeetsTheRoadmapCriteria(string clipId, string groundId)
        {
            var th = PigAssets.LoadThresholds();
            var clips = PigAssets.LoadClips();
            var info = PigAssets.LoadClipInfos().First(i => i.Id == clipId);
            using var pig = new PigRigInstance("test pig");
            var ground = PigProbe.Grounds(pig.Forward).First(g => g.Id == groundId);
            var m = PigProbe.Measure(pig, clips[clipId], info, ground, PigAssets.Fps);
            Assert.That(m.SlideCm, Is.LessThan((double)th["slide_cm_max"]!), "slide");
            Assert.That(m.SolePenetrationCm, Is.LessThan((double)th["penetration_cm_max"]!), "sole penetration");
            Assert.That(m.MeshPenetrationCm, Is.LessThan((double)th["penetration_cm_max"]!), "mesh penetration");
            Assert.That(m.HoverCm, Is.LessThan((double)th["hover_cm_max"]!), "hover");
            Assert.That(m.UngroundedLegSamples, Is.EqualTo(0), "every leg finds the ground on every sample");
            if (!info.Loop) return;
            Assert.That(m.LoopRotDeg, Is.LessThan((double)th["loop_rot_deg_max"]!), "loop rotation");
            Assert.That(m.LoopRootCm, Is.LessThan((double)th["loop_root_cm_max"]!), "loop root");
        }

        [Test]
        public void WithoutIkTheSlopeBreaksTheCriteria()
        {
            // Negative control: the clip alone on a 20° slope sinks the uphill hooves into the ground.
            var th = PigAssets.LoadThresholds();
            var clips = PigAssets.LoadClips();
            var info = PigAssets.LoadClipInfos().First(i => i.Id == "walk");
            using var pig = new PigRigInstance("test pig");
            pig.Ik.weight = 0f;
            var ground = PigProbe.Grounds(pig.Forward).First(g => g.Id == "up20");
            var m = PigProbe.Measure(pig, clips["walk"], info, ground, PigAssets.Fps);
            Assert.That(m.SolePenetrationCm, Is.GreaterThan((double)th["penetration_cm_max"]!));
        }

        [Test]
        public void PerfRunSolvesTheFullIkForAllSixteenLegs()
        {
            // The timing is only meaningful when no pig's IK returns early on a missed raycast.
            var perf = PigProbe.MeasurePerf(PigAssets.LoadClips(), PigAssets.LoadClipInfos(), PigAssets.Fps);
            Assert.That(perf.LegSamples, Is.EqualTo(perf.Pigs * 4 * perf.Frames));
            Assert.That(perf.UngroundedLegSamples, Is.EqualTo(0));
            Assert.That(perf.FullIk, Is.True);
        }

        [Test]
        public void PerfRunDetectsSkippedIk()
        {
            // Negative control: loops continued with root travel walk the pigs up the 20° slope while their
            // model floor stays at height 0; the raycasts miss and the run must not count as a full-IK measurement.
            var perf = PigProbe.MeasurePerf(PigAssets.LoadClips(), PigAssets.LoadClipInfos(), PigAssets.Fps, oneCycle: false);
            Assert.That(perf.UngroundedLegSamples, Is.GreaterThan(0));
            Assert.That(perf.FullIk, Is.False);
        }

        [Test]
        public void FirstPersonViewKeepsTheSnoutInFrame()
        {
            var clips = PigAssets.LoadClips();
            using var pig = new PigRigInstance("test pig");
            var fp = PigProbe.FirstPersonCheck(pig, clips, PigAssets.LoadClipInfos(), PigAssets.Fps);
            Assert.That((string?)fp["socket"], Is.EqualTo(PigSkeleton.HeadCamBone));
            Assert.That((bool)fp["pass"]!, Is.True, fp.ToString());
        }
    }
}
