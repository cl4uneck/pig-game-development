#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Pig.Presentation.Sequences;
using Sim.Core;
using UnityEditor;
using UnityEditor.Media;
using UnityEngine;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

namespace Pig.Presentation.Editor
{
    /// <summary>
    /// Probe 2.7 in the editor: bakes the ragdoll, plays every DeathClipSpec twice and compares frame hashes,
    /// checks skip and the transition to sibling choice, and (with a GPU) writes an mp4 and a contact sheet per clip.
    /// Menu items are reachable headless: unity command editor invoke_menu.
    /// </summary>
    public static class DeathClipProbe
    {
        public const int VideoWidth = 960;
        public const int VideoHeight = 540;

        public sealed class RunResult
        {
            public string SpecId = "";
            public int FramesDrawn;
            public List<ulong> FrameHashes = new();
            public List<int> NaNFrames = new();
            public List<DeathClipLogEntry> Log = new();
            public int? TransitionFrame;
            public bool Skipped;
            public int? SkipRequestFrame;
            public List<int> RejectedSkipFrames = new();
            public List<string> UnknownVfx = new();
            public int FrameCount;
            public int SkipAvailableFrame;
            public ulong FinalHash;
        }

        /// <summary>Plays one spec headless. <paramref name="skipAtFrames"/> are skip presses, in order.</summary>
        public static RunResult Run(DeathClipSpec spec, IReadOnlyList<int>? skipAtFrames = null,
            Action<DeathClipSequencePlayer>? onFrame = null)
        {
            var clip = DeathClipAssets.LoadVictimClip(spec)
                       ?? throw new FileNotFoundException($"{spec.Id}: victim clip '{spec.VictimRef}' (seed {spec.Seed}) is missing; bake it first");
            var victim = DeathClipAssets.InstantiateVictim(spec.VictimRef);
            var stage = DeathClipStage.Build(spec, victim);
            var result = new RunResult { SpecId = spec.Id };
            try
            {
                var player = new DeathClipSequencePlayer(spec, stage, clip);
                result.FrameCount = player.FrameCount;
                result.SkipAvailableFrame = player.SkipAvailableFrame;
                result.UnknownVfx.AddRange(stage.UnknownVfxSets);
                int skipIndex = 0;
                ulong final = 14695981039346656037UL;
                // Hard stop: a broken clip must not hang the editor.
                for (int guard = 0; guard < 10 * DeathClipSequencePlayer.FramesPerSecond && !player.IsFinished; guard++)
                {
                    while (skipAtFrames != null && skipIndex < skipAtFrames.Count && skipAtFrames[skipIndex] == player.Frame)
                    {
                        skipIndex++;
                        var frameBefore = player.Frame;
                        if (player.RequestSkip() == DeathClipEvent.None) result.RejectedSkipFrames.Add(frameBefore);
                    }
                    if (player.IsFinished) break;
                    if (player.Tick() != DeathClipEvent.None) break;
                    var h = DeathClipFrameHasher.Hash(stage.Root, stage.Camera, out bool nan);
                    if (nan) result.NaNFrames.Add(player.Frame - 1);
                    result.FrameHashes.Add(h);
                    final = (final ^ h) * 1099511628211UL;
                    onFrame?.Invoke(player);
                }
                result.FramesDrawn = result.FrameHashes.Count;
                result.TransitionFrame = player.TransitionFrame;
                result.Skipped = player.WasSkipped;
                result.SkipRequestFrame = player.SkipRequestFrame;
                result.Log.AddRange(player.Log);
                result.FinalHash = final;
            }
            finally
            {
                stage.Dispose();
            }
            return result;
        }

        [MenuItem("Tools/Pig/Death Clips/Bake ragdolls")]
        public static void BakeRagdollsMenu()
        {
            DeathClipAssets.ScratchScene();
            try
            {
                foreach (var spec in DeathClipAssets.SpecPaths().Select(DeathClipAssets.LoadSpec))
                {
                    if (spec.VictimMode != "baked_ragdoll") continue;
                    var bake = DeathClipRagdollBaker.Bake(spec.VictimRef, spec.Seed, FramesUntilCut(spec));
                    try
                    {
                        if (bake.NaNFrames.Count > 0) throw new InvalidOperationException($"{spec.Id}: NaN in bake");
                        Debug.Log($"DEATHCLIP_BAKE {DeathClipRagdollBaker.Save(bake)} hash={bake.ClipHash:x16}");
                    }
                    finally
                    {
                        Object.DestroyImmediate(bake.Clip);
                    }
                }
            }
            finally
            {
                DeathClipAssets.ScratchScene();
            }
        }

        [MenuItem("Tools/Pig/Death Clips/Run probe (report + video)")]
        public static void RunProbeMenu() => RunProbe(video: true);

        [MenuItem("Tools/Pig/Death Clips/Run probe (report only)")]
        public static void RunProbeReportOnly() => RunProbe(video: false);

        /// <summary>Frames the victim is on screen: up to the cut (the whole clip if there is no cut).</summary>
        public static int FramesUntilCut(DeathClipSpec spec)
        {
            var cut = spec.Steps.FirstOrDefault(s => s.Type == "cut");
            double end = cut?.T ?? spec.DurationS;
            return (int)Math.Round(end * DeathClipSequencePlayer.FramesPerSecond) + 1;
        }

        public static string RunProbe(bool video)
        {
            Directory.CreateDirectory(DeathClipAssets.EvidenceDir);
            var report = new JObject
            {
                ["schema"] = "deathclip-probe.v1",
                ["task"] = "2.7 (#128)",
                ["unity"] = Application.unityVersion,
                ["batchmode"] = Application.isBatchMode,
                ["graphics_device"] = SystemInfo.graphicsDeviceType.ToString(),
                ["gpu"] = SystemInfo.graphicsDeviceName,
                ["fps"] = DeathClipSequencePlayer.FramesPerSecond,
                ["created_utc"] = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ"),
            };
            var ragdolls = new JArray();
            var clips = new JArray();
            bool ok = true;
            DeathClipAssets.ScratchScene();
            try
            {
                var specs = DeathClipAssets.SpecPaths().Select(DeathClipAssets.LoadSpec).ToList();

                foreach (var spec in specs.Where(s => s.VictimMode == "baked_ragdoll"))
                {
                    var seeds = DeathClipRagdollBaker.ProbeSeeds.Contains(spec.Seed)
                        ? DeathClipRagdollBaker.ProbeSeeds
                        : DeathClipRagdollBaker.ProbeSeeds.Append(spec.Seed).ToArray();
                    foreach (var seed in seeds)
                    {
                        int frames = FramesUntilCut(spec);
                        var a = DeathClipRagdollBaker.Bake(spec.VictimRef, seed, frames);
                        DeathClipRagdollBaker.BakeResult? b = null;
                        try
                        {
                            b = DeathClipRagdollBaker.Bake(spec.VictimRef, seed, frames);
                            bool det = a.ClipHash == b.ClipHash;
                            bool fine = a.NaNFrames.Count == 0 && b.NaNFrames.Count == 0;
                            var shipped = AssetDatabase.LoadAssetAtPath<AnimationClip>(DeathClipAssets.RagdollClipPath(spec.VictimRef, seed));
                            ulong? shippedHash = shipped != null ? DeathClipRagdollBaker.HashClip(shipped, spec.VictimRef, frames) : null;
                            bool shippedMatchesBake = shippedHash == a.ClipHash;
                            bool isAuthoringPlatform =
                                RuntimeInformation.IsOSPlatform(OSPlatform.OSX) &&
                                RuntimeInformation.ProcessArchitecture == Architecture.Arm64;
                            // Match #1539: only macOS ARM64 requires bitwise hash parity; non-spec probe seeds have no shipped clip.
                            bool shippedOk = (seed != spec.Seed && shipped == null)
                                || (shipped != null && (!isAuthoringPlatform || shippedMatchesBake));
                            ok &= det && fine && shippedOk;
                            ragdolls.Add(new JObject
                            {
                                ["ragdoll"] = spec.VictimRef,
                                ["seed"] = seed,
                                ["used_by_spec"] = seed == spec.Seed ? spec.Id : null,
                                ["frames"] = frames,
                                ["launch_frame"] = DeathClipRagdollBaker.LaunchFrame,
                                ["substeps_per_frame"] = DeathClipRagdollBaker.Substeps,
                                ["isolated_physics_scene"] = a.IsolatedPhysics,
                                ["nan_frames"] = new JArray(a.NaNFrames.Concat(b.NaNFrames).Distinct()),
                                ["bake_hash_a"] = a.ClipHash.ToString("x16"),
                                ["bake_hash_b"] = b.ClipHash.ToString("x16"),
                                ["deterministic"] = det,
                                ["shipped_clip_hash"] = shippedHash?.ToString("x16"),
                                ["shipped_matches_bake"] = shippedMatchesBake,
                                ["max_pelvis_height_m"] = Math.Round(a.MaxPelvisHeight, 4),
                            });
                        }
                        finally
                        {
                            Object.DestroyImmediate(a.Clip);
                            if (b != null) Object.DestroyImmediate(b.Clip);
                        }
                    }
                }

                foreach (var spec in specs)
                {
                    var runA = Run(spec);
                    var runB = Run(spec);
                    int mismatch = -1;
                    for (int i = 0; i < Math.Min(runA.FrameHashes.Count, runB.FrameHashes.Count); i++)
                        if (runA.FrameHashes[i] != runB.FrameHashes[i]) { mismatch = i; break; }
                    bool det = mismatch < 0 && runA.FrameHashes.Count == runB.FrameHashes.Count;

                    // Skip: one press a frame before skip_after_s (must be rejected), one at skip_after_s.
                    int avail = runA.SkipAvailableFrame;
                    var runSkip = Run(spec, new[] { avail - 1, avail });
                    int? latency = runSkip.TransitionFrame - runSkip.SkipRequestFrame;

                    double drawnSeconds = (double)runA.FramesDrawn / DeathClipSequencePlayer.FramesPerSecond;
                    bool lenOk = drawnSeconds >= 2.0 - 1e-9 && drawnSeconds <= 4.0 + 1e-9;
                    bool transitionOk = runA.TransitionFrame == runA.FrameCount && !runA.Skipped &&
                                        runA.Log.Any(e => e.Type == "transition");
                    bool skipOk = runSkip.Skipped && runSkip.RejectedSkipFrames.SequenceEqual(new[] { avail - 1 }) &&
                                  latency is >= 0 and <= 1;
                    bool nanOk = runA.NaNFrames.Count == 0 && runB.NaNFrames.Count == 0 && runSkip.NaNFrames.Count == 0;
                    ok &= det && lenOk && transitionOk && skipOk && nanOk && runA.UnknownVfx.Count == 0;

                    var entry = new JObject
                    {
                        ["id"] = spec.Id,
                        ["cause"] = spec.CauseId,
                        ["victim"] = new JObject { ["mode"] = spec.VictimMode, ["ref"] = spec.VictimRef, ["seed"] = spec.Seed },
                        ["camera"] = spec.CameraPreset,
                        ["frames_drawn"] = runA.FramesDrawn,
                        ["duration_s"] = Math.Round(drawnSeconds, 4),
                        ["duration_in_2_4_s"] = lenOk,
                        ["deterministic"] = det,
                        ["first_mismatch_frame"] = mismatch < 0 ? null : mismatch,
                        ["final_hash_a"] = runA.FinalHash.ToString("x16"),
                        ["final_hash_b"] = runB.FinalHash.ToString("x16"),
                        ["nan_frames"] = new JArray(runA.NaNFrames.Concat(runB.NaNFrames).Concat(runSkip.NaNFrames).Distinct()),
                        ["unknown_vfx"] = new JArray(runA.UnknownVfx),
                        ["transition"] = new JObject
                        {
                            ["event"] = DeathClipEvent.ProceedToSiblingChoice.ToString(),
                            ["frame"] = runA.TransitionFrame,
                            ["skipped"] = runA.Skipped,
                            ["ok"] = transitionOk,
                        },
                        ["skip"] = new JObject
                        {
                            ["available_frame"] = avail,
                            ["rejected_frames"] = new JArray(runSkip.RejectedSkipFrames),
                            ["request_frame"] = runSkip.SkipRequestFrame,
                            ["transition_frame"] = runSkip.TransitionFrame,
                            ["latency_frames"] = latency,
                            ["ok"] = skipOk,
                        },
                        ["frame_hashes_a"] = new JArray(runA.FrameHashes.Select(h => h.ToString("x16"))),
                        ["log"] = new JArray(runA.Log.Select(e => e.ToString())),
                    };

                    if (video)
                    {
                        if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
                        {
                            entry["video"] = "skipped: no graphics device";
                        }
                        else
                        {
                            var (mp4, sheet, hashMatch) = Record(spec, runA);
                            entry["video"] = new JObject
                            {
                                ["mp4"] = Path.GetRelativePath(DeathClipAssets.RepoRoot, mp4).Replace('\\', '/'),
                                ["contact_sheet"] = Path.GetRelativePath(DeathClipAssets.RepoRoot, sheet).Replace('\\', '/'),
                                ["width"] = VideoWidth,
                                ["height"] = VideoHeight,
                                ["frames"] = runA.FramesDrawn,
                                ["hashes_match_headless_run"] = hashMatch,
                            };
                            ok &= hashMatch;
                        }
                    }
                    clips.Add(entry);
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
                DeathClipAssets.ScratchScene();
            }

            report["ragdolls"] = ragdolls;
            report["clips"] = clips;
            report["pass"] = ok;
            var path = Path.Combine(DeathClipAssets.EvidenceDir, "deathclip_probe.json");
            File.WriteAllText(path, report.ToString(Formatting.Indented) + "\n");
            Debug.Log($"DEATHCLIP_PROBE {(ok ? "PASS" : "FAIL")} {path}");
            return path;
        }

        /// <summary>Renders a clip frame by frame into an mp4 (MediaEncoder) and a 6x3 contact sheet PNG.</summary>
        private static (string mp4, string sheet, bool hashMatch) Record(DeathClipSpec spec, RunResult reference)
        {
            var dir = Path.Combine(DeathClipAssets.EvidenceDir, "video");
            Directory.CreateDirectory(dir);
            var mp4 = Path.Combine(dir, spec.Id + ".mp4");
            var sheetPath = Path.Combine(dir, spec.Id + ".sheet.png");
            if (File.Exists(mp4)) File.Delete(mp4);

            var rt = new RenderTexture(VideoWidth, VideoHeight, 24, RenderTextureFormat.ARGB32) { antiAliasing = 4 };
            rt.Create();
            var frameTex = new Texture2D(VideoWidth, VideoHeight, TextureFormat.RGBA32, false);
            const int cols = 6, rows = 3, thumbW = 320, thumbH = 180;
            var sheet = new Texture2D(cols * thumbW, rows * thumbH, TextureFormat.RGBA32, false);
            // Two rows for the action up to the cut, one row for the tag and the card.
            int total = reference.FramesDrawn;
            int cutFrame = Math.Min(total - 1, FramesUntilCut(spec) - 1);
            int action = cols * (rows - 1);
            var picks = Enumerable.Range(0, action)
                .Select(i => (int)Math.Round(i * (cutFrame - 1) / (double)(action - 1)))
                .Concat(Enumerable.Range(0, cols).Select(i => cutFrame + (int)Math.Round(i * (total - 1 - cutFrame) / (double)(cols - 1))))
                .ToArray();
            int drawn = 0;

            var attrs = new VideoTrackAttributes
            {
                frameRate = new MediaRational(DeathClipSequencePlayer.FramesPerSecond),
                width = VideoWidth,
                height = VideoHeight,
                includeAlpha = false,
                bitRateMode = VideoBitrateMode.High,
            };
            RunResult run;
            using (var encoder = new MediaEncoder(mp4, attrs))
            {
                run = Run(spec, null, player =>
                {
                    var cam = player.Stage.Camera;
                    cam.targetTexture = rt;
                    var request = new RenderPipeline.StandardRequest { destination = rt };
                    if (RenderPipeline.SupportsRenderRequest(cam, request)) RenderPipeline.SubmitRenderRequest(cam, request);
                    else cam.Render();
                    var prev = RenderTexture.active;
                    RenderTexture.active = rt;
                    frameTex.ReadPixels(new Rect(0, 0, VideoWidth, VideoHeight), 0, 0);
                    frameTex.Apply();
                    RenderTexture.active = prev;
                    cam.targetTexture = null;
                    encoder.AddFrame(frameTex);

                    int index = drawn++;
                    for (int k = 0; k < picks.Length; k++)
                    {
                        if (picks[k] != index) continue;
                        int cx = k % cols, cy = rows - 1 - k / cols;
                        for (int y = 0; y < thumbH; y++)
                        for (int x = 0; x < thumbW; x++)
                            sheet.SetPixel(cx * thumbW + x, cy * thumbH + y,
                                frameTex.GetPixel(x * VideoWidth / thumbW, y * VideoHeight / thumbH));
                    }
                });
            }
            sheet.Apply();
            File.WriteAllBytes(sheetPath, sheet.EncodeToPNG());
            rt.Release();
            Object.DestroyImmediate(rt);
            Object.DestroyImmediate(frameTex);
            Object.DestroyImmediate(sheet);
            bool match = run.FrameHashes.SequenceEqual(reference.FrameHashes);
            return (mp4, sheetPath, match);
        }
    }
}
