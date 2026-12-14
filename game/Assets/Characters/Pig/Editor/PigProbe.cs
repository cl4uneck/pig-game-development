#nullable enable
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEditor.Media;
using UnityEngine;
using UnityEngine.Rendering;
using Debug = UnityEngine.Debug;
using Object = UnityEngine.Object;

namespace Pig.Characters.Editor
{
    /// <summary>
    /// Probe 2.6 in Unity: the D2 pig with leg IK on flat ground and on 20° slopes (up, down, across), the
    /// first-person view with the snout, and the cost of four pigs. Measures every clip the way anim_check does
    /// (sole points, contact windows from clips.json, two samples per frame) after the IK, writes a JSON report
    /// and, with a GPU, two mp4 files with contact sheets. Menu items are reachable headless through
    /// <c>unity command editor invoke_menu</c>.
    /// </summary>
    public static class PigProbe
    {
        public const int Substeps = 2;
        public const float SlopeDeg = 20f;
        public const int VideoWidth = 960;
        public const int VideoHeight = 540;
        public const int PerfWarmupFrames = 60;
        public const int PerfFrames = 600;
        public const double PerfBudgetMs = 0.5;

        public sealed class GroundCase
        {
            public string Id = "";
            public PlaneGround Plane = null!;
            public Vector3 Uphill;
        }

        /// <summary>Flat, 20° uphill, 20° downhill and 20° across (uphill to the pig's left).</summary>
        public static List<GroundCase> Grounds(Vector3 forward)
        {
            var right = Vector3.Cross(Vector3.up, forward).normalized;
            return new List<GroundCase>
            {
                new() { Id = "flat", Plane = new PlaneGround(Vector3.zero, Vector3.up), Uphill = Vector3.zero },
                new() { Id = "up20", Plane = PlaneGround.Slope(Vector3.zero, forward, SlopeDeg), Uphill = forward },
                new() { Id = "down20", Plane = PlaneGround.Slope(Vector3.zero, -forward, SlopeDeg), Uphill = -forward },
                new() { Id = "cross20", Plane = PlaneGround.Slope(Vector3.zero, -right, SlopeDeg), Uphill = -right },
            };
        }

        public sealed class LegMetrics
        {
            public string Id = "";
            public List<(int Start, int End)> Windows = new();
            public double SlideCm;
            public double HoverCm;
            public double PenetrationCm;
            public double ReachErrorCm;
        }

        public sealed class ClipMetrics
        {
            public string Clip = "";
            public string Ground = "";
            public bool Loop;
            public double SlideCm;
            public double HoverCm;
            public double SolePenetrationCm;
            public double MeshPenetrationCm;
            public double ReachErrorCm;
            public double LoopRotDeg;
            public double LoopRootCm;
            public double SpeedMps;
            public double BodyDropMaxCm;
            public double BodyTiltMaxDeg;
            /// <summary>Leg samples where the ground was not found: IK skipped the pose, the metrics do not count.</summary>
            public int UngroundedLegSamples;
            public List<LegMetrics> Legs = new();
        }

        /// <summary>
        /// One clip on one ground: samples 0..frames (two per frame) of a single cycle, solves IK each sample,
        /// measures the soles in their contact windows and every skinned vertex against the ground plane.
        /// </summary>
        public static ClipMetrics Measure(PigRigInstance pig, AnimationClip clip, PigAssets.ClipInfo info, GroundCase ground, int fps)
        {
            pig.Sampler.SetClip(clip, info.Loop);
            pig.Ik.Ground = ground.Plane;
            var legs = pig.Ik.Legs;
            int n = info.Frames * Substeps;
            var soles = legs.Select(_ => new Vector3[n + 1]).ToArray();
            var reach = legs.Select(_ => new float[n + 1]).ToArray();
            var bones = pig.Skeleton.Root.GetComponentsInChildren<Transform>(true);
            Quaternion[]? first = null, last = null;
            Vector3 root0 = default, rootN = default;
            double meshPen = 0, solePen = 0, dropMax = 0, tiltMax = 0;
            int ungrounded = 0;
            for (int s = 0; s <= n; s++)
            {
                double t = Math.Min((double)s / (Substeps * fps), clip.length);
                pig.Sampler.Evaluate(t);
                pig.Ik.Solve();
                dropMax = Math.Max(dropMax, pig.Ik.BodyDrop);
                tiltMax = Math.Max(tiltMax, Quaternion.Angle(Quaternion.identity, pig.Ik.BodyTilt));
                for (int i = 0; i < legs.Length; i++)
                {
                    if (!legs[i].Grounded) ungrounded++;
                    soles[i][s] = legs[i].SoleFinal;
                    reach[i][s] = legs[i].ReachError;
                    solePen = Math.Max(solePen, -ground.Plane.SignedDistance(legs[i].SoleFinal));
                }
                foreach (var v in pig.WorldVertices()) meshPen = Math.Max(meshPen, -ground.Plane.SignedDistance(v));
                if (s == 0)
                {
                    first = bones.Select(b => b.localRotation).ToArray();
                    root0 = pig.Skeleton.Root.position;
                }
                if (s == n)
                {
                    last = bones.Select(b => b.localRotation).ToArray();
                    rootN = pig.Skeleton.Root.position;
                }
            }

            var m = new ClipMetrics { Clip = info.Id, Ground = ground.Id, Loop = info.Loop };
            var normal = ground.Plane.Normal;
            for (int i = 0; i < legs.Length; i++)
            {
                var lm = new LegMetrics { Id = legs[i].Id, Windows = info.ContactWindows(legs[i].Id) };
                foreach (var (start, end) in lm.Windows)
                {
                    var p0 = soles[i][start * Substeps];
                    for (int s = start * Substeps; s <= end * Substeps; s++)
                    {
                        var d = Vector3.ProjectOnPlane(soles[i][s] - p0, normal);
                        lm.SlideCm = Math.Max(lm.SlideCm, d.magnitude * 100);
                        lm.HoverCm = Math.Max(lm.HoverCm, ground.Plane.SignedDistance(soles[i][s]) * 100);
                        lm.ReachErrorCm = Math.Max(lm.ReachErrorCm, reach[i][s] * 100);
                    }
                }
                for (int s = 0; s <= n; s++)
                    lm.PenetrationCm = Math.Max(lm.PenetrationCm, -ground.Plane.SignedDistance(soles[i][s]) * 100);
                m.Legs.Add(lm);
                m.SlideCm = Math.Max(m.SlideCm, lm.SlideCm);
                m.HoverCm = Math.Max(m.HoverCm, lm.HoverCm);
                m.ReachErrorCm = Math.Max(m.ReachErrorCm, lm.ReachErrorCm);
            }
            m.SolePenetrationCm = Math.Max(0, solePen * 100);
            m.MeshPenetrationCm = Math.Max(0, meshPen * 100);
            m.BodyDropMaxCm = dropMax * 100;
            m.BodyTiltMaxDeg = tiltMax;
            m.UngroundedLegSamples = ungrounded;

            // Loop closure (anim_check): every bone except the root returns to its first rotation; the root
            // travels exactly speed x duration along the pig's forward (horizontal part).
            double T = (double)info.Frames / fps;
            for (int b = 0; b < bones.Length; b++)
            {
                if (bones[b] == pig.Skeleton.Root) continue;
                m.LoopRotDeg = Math.Max(m.LoopRotDeg, Quaternion.Angle(first![b], last![b]));
            }
            var travel = Vector3.ProjectOnPlane(rootN - root0, Vector3.up);
            var expect = pig.Forward * (float)(info.SpeedMps * T);
            m.LoopRootCm = (travel - expect).magnitude * 100;
            m.SpeedMps = Vector3.Dot(travel, pig.Forward) / T;
            return m;
        }

        // ---------------------------------------------------------------- performance

        public sealed class PerfResult
        {
            public int Pigs;
            public int Frames;
            public double AnimMeanMs, IkMeanMs, TotalMeanMs, TotalP50Ms, TotalP95Ms, TotalMaxMs, IkP95Ms;
            public string Ground = "";
            public string Sampling = "";
            /// <summary>Leg solves in the measured frames (pigs x 4 legs x frames) and those without ground.</summary>
            public int LegSamples;
            public int UngroundedLegSamples;
            /// <summary>Frames where at least one pig had an ungrounded leg (its IK returned before the body and legs).</summary>
            public int FramesWithIkSkipped;
            /// <summary>The measurement is valid only when every leg of every pig found the ground on every frame.</summary>
            public bool FullIk => UngroundedLegSamples == 0;
        }

        /// <summary>
        /// Four pigs on a 20° slope collider (PhysicsGround raycasts, the runtime path): per frame each pig samples
        /// its clip through the PlayableGraph and solves IK. Times the main-thread work only (no skinning, no render).
        /// Each clip is sampled within one cycle (<paramref name="oneCycle"/>), so the root never walks off the
        /// pig's spot and the hooves stay over the slope near the model floor; after the timed part every leg of
        /// every pig is checked for ground, and a single miss marks the run as not measuring the full IK.
        /// <paramref name="oneCycle"/> = false continues the loops with the root travel (negative control: the pigs
        /// walk up the slope while their model floor stays at height 0, the raycasts miss and the IK returns early).
        /// </summary>
        public static PerfResult MeasurePerf(Dictionary<string, AnimationClip> clips, List<PigAssets.ClipInfo> infos, int fps,
            bool oneCycle = true)
        {
            var pigs = new List<PigRigInstance>();
            GameObject? slope = null;
            try
            {
                var gaits = new[] { "walk", "trot", "run", "walk" };
                for (int i = 0; i < 4; i++)
                {
                    var pig = new PigRigInstance("perf pig " + i);
                    var info = infos.First(c => c.Id == gaits[i]);
                    pig.Sampler.SetClip(clips[info.Id], info.Loop);
                    pigs.Add(pig);
                }
                var fwd = pigs[0].Forward;
                var right = Vector3.Cross(Vector3.up, fwd).normalized;
                slope = new GameObject("perf slope");
                var box = slope.AddComponent<BoxCollider>();
                box.size = new Vector3(40f, 1f, 40f);
                slope.transform.rotation = Quaternion.FromToRotation(Vector3.up, PlaneGround.Slope(Vector3.zero, fwd, SlopeDeg).Normal);
                slope.transform.position = -0.5f * slope.transform.up;
                Physics.SyncTransforms();
                for (int i = 0; i < pigs.Count; i++)
                {
                    pigs[i].Go.transform.position = right * (i - 1.5f) * 0.8f;
                    pigs[i].Ik.Ground = new PhysicsGround(Physics.defaultPhysicsScene, ~0);
                }

                var anim = new double[PerfFrames];
                var ik = new double[PerfFrames];
                double tick = 1000.0 / Stopwatch.Frequency;
                int legSamples = 0, ungrounded = 0, skippedFrames = 0;
                for (int f = -PerfWarmupFrames; f < PerfFrames; f++)
                {
                    double time = (double)(f + PerfWarmupFrames) / fps;
                    long t0 = Stopwatch.GetTimestamp();
                    foreach (var p in pigs)
                    {
                        if (oneCycle) p.Sampler.Evaluate(time % p.Sampler.Clip!.length);
                        else p.Sampler.Sample(time);
                    }
                    long t1 = Stopwatch.GetTimestamp();
                    foreach (var p in pigs) p.Ik.Solve();
                    long t2 = Stopwatch.GetTimestamp();
                    if (f < 0) continue;
                    anim[f] = (t1 - t0) * tick;
                    ik[f] = (t2 - t1) * tick;
                    bool skipped = false;
                    foreach (var p in pigs)
                    {
                        foreach (var leg in p.Ik.Legs)
                        {
                            legSamples++;
                            if (leg.Grounded) continue;
                            ungrounded++;
                            skipped = true;
                        }
                    }
                    if (skipped) skippedFrames++;
                }
                var total = anim.Zip(ik, (a, b) => a + b).OrderBy(x => x).ToArray();
                var ikSorted = ik.OrderBy(x => x).ToArray();
                return new PerfResult
                {
                    Pigs = pigs.Count,
                    Frames = PerfFrames,
                    Ground = "BoxCollider 20° + PhysicsGround raycasts",
                    Sampling = oneCycle ? "each clip within one cycle (time % length), pig stays on its spot"
                                        : "loops continued with root travel",
                    LegSamples = legSamples,
                    UngroundedLegSamples = ungrounded,
                    FramesWithIkSkipped = skippedFrames,
                    AnimMeanMs = anim.Average(),
                    IkMeanMs = ik.Average(),
                    TotalMeanMs = total.Average(),
                    TotalP50Ms = Percentile(total, 0.50),
                    TotalP95Ms = Percentile(total, 0.95),
                    TotalMaxMs = total[^1],
                    IkP95Ms = Percentile(ikSorted, 0.95),
                };
            }
            finally
            {
                foreach (var p in pigs) p.Dispose();
                if (slope != null) Object.DestroyImmediate(slope);
            }
        }

        private static double Percentile(double[] sorted, double q) =>
            sorted[Math.Min(sorted.Length - 1, (int)Math.Floor(q * (sorted.Length - 1) + 0.5))];

        // ---------------------------------------------------------------- report

        [MenuItem("Tools/Pig/Pig 2.6/Run probe (report + video)")]
        public static void RunProbeMenu() => RunProbe(video: true);

        [MenuItem("Tools/Pig/Pig 2.6/Run probe (report only)")]
        public static void RunProbeReportOnly() => RunProbe(video: false);

        public static string RunProbe(bool video)
        {
            Directory.CreateDirectory(PigAssets.EvidenceDir);
            var th = PigAssets.LoadThresholds();
            double slideMax = (double)th["slide_cm_max"]!;
            double penMax = (double)th["penetration_cm_max"]!;
            double hoverMax = (double)th["hover_cm_max"]!;
            double loopRotMax = (double)th["loop_rot_deg_max"]!;
            double loopRootMax = (double)th["loop_root_cm_max"]!;
            int fps = PigAssets.Fps;
            var modelFull = Path.Combine(PigAssets.RepoRoot, "game", PigAssets.ModelPath);
            var report = new JObject
            {
                ["schema"] = "pig26-probe.v1",
                ["task"] = "2.6 (#139)",
                ["unity"] = Application.unityVersion,
                ["batchmode"] = Application.isBatchMode,
                ["graphics_device"] = SystemInfo.graphicsDeviceType.ToString(),
                ["gpu"] = SystemInfo.graphicsDeviceName,
                ["cpu"] = SystemInfo.processorType,
                ["created_utc"] = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ"),
                ["model"] = new JObject
                {
                    ["asset"] = PigAssets.ModelPath,
                    ["source"] = PigAssets.SourceModel,
                    ["sha256"] = PigAssets.Sha256(modelFull),
                    ["source_sha256"] = PigAssets.Sha256(Path.Combine(PigAssets.RepoRoot, PigAssets.SourceModel)),
                },
                ["fps"] = fps,
                ["substeps"] = Substeps,
                ["slope_deg"] = SlopeDeg,
                ["thresholds"] = new JObject
                {
                    ["source"] = PigAssets.ThresholdsFile,
                    ["slide_cm_max"] = slideMax,
                    ["penetration_cm_max"] = penMax,
                    ["hover_cm_max"] = hoverMax,
                    ["loop_rot_deg_max"] = loopRotMax,
                    ["loop_root_cm_max"] = loopRootMax,
                    ["perf_4_pigs_ms_max"] = PerfBudgetMs,
                },
            };
            bool ok = true;
            PigAssets.ScratchScene();
            try
            {
                PigAssets.ConfigureImporter();
                var clips = PigAssets.LoadClips();
                var infos = PigAssets.LoadClipInfos();
                var missing = infos.Where(i => !clips.ContainsKey(i.Id)).Select(i => i.Id).ToList();
                report["clips_imported"] = new JArray(infos.Where(i => clips.ContainsKey(i.Id)).Select(i => new JObject
                {
                    ["id"] = i.Id,
                    ["unity_name"] = clips[i.Id].name,
                    ["frames"] = i.Frames,
                    ["length_s"] = Math.Round(clips[i.Id].length, 5),
                    ["length_frames"] = Math.Round(clips[i.Id].length * fps, 3),
                    ["loop"] = i.Loop,
                    ["speed_mps"] = i.SpeedMps,
                }));
                report["clips_missing"] = new JArray(missing);
                report["clip_curves"] = new JArray(infos.Where(i => clips.ContainsKey(i.Id)).Select(i => CurveInfo(i.Id, clips[i.Id])));
                ok &= missing.Count == 0 && infos.Count == 8;

                using (var pig = new PigRigInstance("probe pig"))
                {
                    var bounds = pig.WorldVertices().Aggregate(new Bounds(pig.Go.transform.position, Vector3.zero),
                        (b, v) => { b.Encapsulate(v); return b; });
                    report["rig"] = new JObject
                    {
                        ["bones"] = pig.Skeleton.Root.GetComponentsInChildren<Transform>(true).Length,
                        ["skin_bones"] = pig.Skin.bones.Length,
                        ["tris"] = pig.Skin.sharedMesh.triangles.Length / 3,
                        ["blend_shapes"] = new JArray(Enumerable.Range(0, pig.Skin.sharedMesh.blendShapeCount)
                            .Select(i => pig.Skin.sharedMesh.GetBlendShapeName(i))),
                        ["forward"] = Vec(pig.Forward),
                        ["bind_pose_size_m"] = Vec(bounds.size),
                        ["legs"] = new JArray(pig.Ik.Legs.Select(l => new JObject
                        {
                            ["id"] = l.Id,
                            ["upper_m"] = Math.Round(l.UpperLength, 4),
                            ["lower_m"] = Math.Round(l.LowerLength, 4),
                        })),
                    };

                    var results = new JArray();
                    foreach (var ground in Grounds(pig.Forward))
                    {
                        foreach (var info in infos.Where(i => clips.ContainsKey(i.Id)))
                        {
                            var m = Measure(pig, clips[info.Id], info, ground, fps);
                            bool slideOk = m.SlideCm < slideMax;
                            bool penOk = m.SolePenetrationCm < penMax && m.MeshPenetrationCm < penMax;
                            bool hoverOk = m.HoverCm < hoverMax;
                            bool loopOk = !m.Loop || (m.LoopRotDeg < loopRotMax && m.LoopRootCm < loopRootMax);
                            bool groundedOk = m.UngroundedLegSamples == 0;
                            bool pass = slideOk && penOk && hoverOk && loopOk && groundedOk;
                            ok &= pass;
                            results.Add(new JObject
                            {
                                ["clip"] = m.Clip,
                                ["ground"] = m.Ground,
                                ["pass"] = pass,
                                ["slide_cm"] = R(m.SlideCm),
                                ["hover_cm"] = R(m.HoverCm),
                                ["sole_penetration_cm"] = R(m.SolePenetrationCm),
                                ["mesh_penetration_cm"] = R(m.MeshPenetrationCm),
                                ["ik_reach_error_cm"] = R(m.ReachErrorCm),
                                ["loop"] = m.Loop,
                                ["loop_rot_deg"] = R(m.LoopRotDeg),
                                ["loop_root_cm"] = R(m.LoopRootCm),
                                ["speed_mps"] = R(m.SpeedMps),
                                ["body_drop_max_cm"] = R(m.BodyDropMaxCm),
                                ["body_tilt_max_deg"] = R(m.BodyTiltMaxDeg),
                                ["ungrounded_leg_samples"] = m.UngroundedLegSamples,
                                ["legs"] = new JArray(m.Legs.Select(l => new JObject
                                {
                                    ["id"] = l.Id,
                                    ["windows"] = new JArray(l.Windows.Select(w => new JArray(w.Start, w.End))),
                                    ["slide_cm"] = R(l.SlideCm),
                                    ["hover_cm"] = R(l.HoverCm),
                                    ["penetration_cm"] = R(l.PenetrationCm),
                                    ["reach_error_cm"] = R(l.ReachErrorCm),
                                })),
                            });
                        }
                    }
                    report["clips"] = results;
                    var all = results.Cast<JObject>().ToList();
                    report["summary"] = new JObject
                    {
                        ["cases"] = all.Count,
                        ["passed"] = all.Count(r => (bool)r["pass"]!),
                        ["slide_cm_max"] = all.Max(r => (double)r["slide_cm"]!),
                        ["sole_penetration_cm_max"] = all.Max(r => (double)r["sole_penetration_cm"]!),
                        ["mesh_penetration_cm_max"] = all.Max(r => (double)r["mesh_penetration_cm"]!),
                        ["hover_cm_max"] = all.Max(r => (double)r["hover_cm"]!),
                        ["loop_rot_deg_max"] = all.Where(r => (bool)r["loop"]!).Max(r => (double)r["loop_rot_deg"]!),
                        ["loop_root_cm_max"] = all.Where(r => (bool)r["loop"]!).Max(r => (double)r["loop_root_cm"]!),
                        ["ungrounded_leg_samples"] = all.Sum(r => (int)r["ungrounded_leg_samples"]!),
                    };

                    var fp = FirstPersonCheck(pig, clips, infos, fps);
                    report["first_person"] = fp;
                    ok &= (bool)fp["pass"]!;
                }

                var perf = MeasurePerf(clips, infos, fps);
                bool perfOk = perf.FullIk && perf.TotalP95Ms < PerfBudgetMs;
                ok &= perfOk;
                report["perf"] = new JObject
                {
                    ["pigs"] = perf.Pigs,
                    ["frames"] = perf.Frames,
                    ["ground"] = perf.Ground,
                    ["sampling"] = perf.Sampling,
                    ["leg_samples"] = perf.LegSamples,
                    ["ungrounded_leg_samples"] = perf.UngroundedLegSamples,
                    ["frames_with_ik_skipped"] = perf.FramesWithIkSkipped,
                    ["full_ik"] = perf.FullIk,
                    ["scope"] = "main thread: PlayableGraph.Evaluate of the clip + PigLegIK.Solve, per frame for all pigs; editor, Mono JIT",
                    ["anim_mean_ms"] = R(perf.AnimMeanMs, 4),
                    ["ik_mean_ms"] = R(perf.IkMeanMs, 4),
                    ["ik_p95_ms"] = R(perf.IkP95Ms, 4),
                    ["total_mean_ms"] = R(perf.TotalMeanMs, 4),
                    ["total_p50_ms"] = R(perf.TotalP50Ms, 4),
                    ["total_p95_ms"] = R(perf.TotalP95Ms, 4),
                    ["total_max_ms"] = R(perf.TotalMaxMs, 4),
                    ["pass"] = perfOk,
                };

                if (video)
                {
                    if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
                    {
                        report["video"] = "skipped: no graphics device";
                    }
                    else
                    {
                        PigAssets.ScratchScene();
                        report["video"] = new JArray(
                            PigVideo.Record("pig26_clips", PigVideo.ThirdPersonSegments(), clips, infos, fps),
                            PigVideo.Record("pig26_first_person", PigVideo.FirstPersonSegments(), clips, infos, fps));
                    }
                }
            }
            catch (Exception e)
            {
                ok = false;
                report["error"] = e.ToString();
                Debug.LogException(e);
            }
            finally
            {
                PigAssets.ScratchScene();
            }

            report["pass"] = ok;
            var path = Path.Combine(PigAssets.EvidenceDir, "pig26_probe.json");
            File.WriteAllText(path, report.ToString(Formatting.Indented) + "\n");
            Debug.Log($"PIG26_PROBE {(ok ? "PASS" : "FAIL")} {path}");
            return path;
        }

        /// <summary>
        /// First-person view: the snout tip must be in front of the near plane and inside the frame on every
        /// frame of idle, walk (flat and 20° up), eat and sniff.
        /// </summary>
        public static JObject FirstPersonCheck(PigRigInstance pig, Dictionary<string, AnimationClip> clips,
            List<PigAssets.ClipInfo> infos, int fps)
        {
            var camGo = new GameObject("fp camera");
            try
            {
                var cam = camGo.AddComponent<Camera>();
                cam.aspect = (float)VideoWidth / VideoHeight;
                var fp = pig.Go.AddComponent<PigFirstPersonCamera>();
                fp.applyInLateUpdate = false;
                fp.targetCamera = cam;
                fp.Bind();
                var grounds = Grounds(pig.Forward);
                var cases = new JArray();
                bool ok = fp.Socket != null && fp.Socket.name == PigSkeleton.HeadCamBone;
                foreach (var (clipId, groundId) in new[] { ("idle", "flat"), ("walk", "flat"), ("walk", "up20"), ("eat", "flat"), ("sniff", "flat") })
                {
                    var info = infos.First(i => i.Id == clipId);
                    var ground = grounds.First(g => g.Id == groundId);
                    pig.Sampler.SetClip(clips[clipId], info.Loop);
                    pig.Ik.Ground = ground.Plane;
                    float minY = 1f, maxY = 0f, minX = 1f, maxX = 0f;
                    int visible = 0;
                    for (int f = 0; f <= info.Frames; f++)
                    {
                        pig.Sampler.Evaluate(Math.Min((double)f / fps, clips[clipId].length));
                        pig.Ik.Solve();
                        fp.Apply();
                        var vp = cam.WorldToViewportPoint(fp.Socket!.TransformPoint(fp.SnoutLocal));
                        bool inView = vp.z > cam.nearClipPlane && vp.x is > 0f and < 1f && vp.y is > 0f and < 1f;
                        if (inView) visible++;
                        minY = Mathf.Min(minY, vp.y);
                        maxY = Mathf.Max(maxY, vp.y);
                        minX = Mathf.Min(minX, vp.x);
                        maxX = Mathf.Max(maxX, vp.x);
                    }
                    bool caseOk = visible == info.Frames + 1;
                    ok &= caseOk;
                    cases.Add(new JObject
                    {
                        ["clip"] = clipId,
                        ["ground"] = groundId,
                        ["frames"] = info.Frames + 1,
                        ["snout_visible_frames"] = visible,
                        ["snout_viewport_y"] = new JArray(R(minY, 3), R(maxY, 3)),
                        ["snout_viewport_x"] = new JArray(R(minX, 3), R(maxX, 3)),
                        ["pass"] = caseOk,
                    });
                }
                var result = new JObject
                {
                    ["socket"] = fp.Socket?.name,
                    ["vertical_fov_deg"] = fp.verticalFov,
                    ["pitch_down_deg"] = R(fp.PitchDown, 2),
                    ["snout_rest_viewport_y"] = fp.snoutViewportY,
                    ["stabilize"] = fp.stabilize,
                    ["near_clip_m"] = fp.nearClip,
                    ["cases"] = cases,
                    ["pass"] = ok,
                };
                Object.DestroyImmediate(fp);
                return result;
            }
            finally
            {
                Object.DestroyImmediate(camGo);
            }
        }

        /// <summary>Which bones the clip drives: IK writes root, legs and hooves, so these must be keyed every frame.</summary>
        public static JObject CurveInfo(string id, AnimationClip clip)
        {
            var bindings = AnimationUtility.GetCurveBindings(clip);
            static string Bone(string path) => path.Substring(path.LastIndexOf('/') + 1);
            var rot = new HashSet<string>(bindings.Where(b => b.propertyName.StartsWith("m_LocalRotation", StringComparison.Ordinal)
                                                             || b.propertyName.StartsWith("localEulerAngles", StringComparison.Ordinal))
                .Select(b => Bone(b.path)));
            var pos = new HashSet<string>(bindings.Where(b => b.propertyName.StartsWith("m_LocalPosition", StringComparison.Ordinal))
                .Select(b => Bone(b.path)));
            var ikBones = new List<string> { PigSkeleton.RootBone };
            foreach (var (_, u, l, f) in PigSkeleton.LegBones) ikBones.AddRange(new[] { u, l, f });
            return new JObject
            {
                ["clip"] = id,
                ["bindings"] = bindings.Length,
                ["rotation_bones"] = rot.Count,
                ["position_bones"] = pos.Count,
                ["ik_bones_without_rotation"] = new JArray(ikBones.Where(b => !rot.Contains(b))),
                ["root_has_position"] = pos.Contains(PigSkeleton.RootBone),
            };
        }

        internal static JArray Vec(Vector3 v) => new(R(v.x, 4), R(v.y, 4), R(v.z, 4));

        internal static double R(double v, int digits = 3) => Math.Round(v, digits);
    }
}
