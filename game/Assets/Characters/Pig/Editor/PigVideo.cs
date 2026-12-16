#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEditor.Media;
using UnityEngine;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

namespace Pig.Characters.Editor
{
    /// <summary>
    /// Offline capture for probe 2.6: every clip on flat ground, the gaits on 20° slopes, and the first-person
    /// view, rendered frame by frame (30 fps) into an mp4 (MediaEncoder) plus a 6x3 contact sheet.
    /// The ground is a checker of 25 cm squares, so a sliding hoof is visible against it.
    /// </summary>
    public static class PigVideo
    {
        public sealed class Segment
        {
            public string Clip = "";
            public string Ground = "";
            public int Frames;
            public bool FirstPerson;
        }

        public static List<Segment> ThirdPersonSegments()
        {
            var list = new[] { "idle", "walk", "trot", "run", "eat", "sniff", "downed", "getup" }
                .Select(c => new Segment { Clip = c, Ground = "flat", Frames = 60 }).ToList();
            list.AddRange(new[] { "walk", "trot", "run" }.Select(c => new Segment { Clip = c, Ground = "up20", Frames = 60 }));
            list.Add(new Segment { Clip = "walk", Ground = "down20", Frames = 60 });
            list.Add(new Segment { Clip = "walk", Ground = "cross20", Frames = 60 });
            list.Add(new Segment { Clip = "idle", Ground = "cross20", Frames = 60 });
            return list;
        }

        public static List<Segment> FirstPersonSegments() => new()
        {
            new Segment { Clip = "walk", Ground = "flat", Frames = 90, FirstPerson = true },
            new Segment { Clip = "walk", Ground = "up20", Frames = 90, FirstPerson = true },
            new Segment { Clip = "trot", Ground = "flat", Frames = 60, FirstPerson = true },
            new Segment { Clip = "eat", Ground = "flat", Frames = 60, FirstPerson = true },
            new Segment { Clip = "sniff", Ground = "flat", Frames = 60, FirstPerson = true },
        };

        public static JObject Record(string name, List<Segment> segments, Dictionary<string, AnimationClip> clips,
            List<PigAssets.ClipInfo> infos, int fps)
        {
            Directory.CreateDirectory(PigAssets.EvidenceDir);
            var mp4 = Path.Combine(PigAssets.EvidenceDir, name + ".mp4");
            var sheetPath = Path.Combine(PigAssets.EvidenceDir, name + ".sheet.png");
            if (File.Exists(mp4)) File.Delete(mp4);

            var owned = new List<Object>();
            var root = new GameObject("pig26 video");
            var pig = new PigRigInstance("video pig");
            try
            {
                var sun = new GameObject("Sun");
                sun.transform.SetParent(root.transform, false);
                sun.transform.rotation = Quaternion.LookRotation(new Vector3(-0.4f, -0.8f, 0.45f));
                var light = sun.AddComponent<Light>();
                light.type = LightType.Directional;
                light.intensity = 1.2f;
                light.shadows = LightShadows.Soft;

                var camGo = new GameObject("Camera");
                camGo.transform.SetParent(root.transform, false);
                var cam = camGo.AddComponent<Camera>();
                cam.clearFlags = CameraClearFlags.SolidColor;
                cam.backgroundColor = new Color(0.62f, 0.74f, 0.82f);
                cam.farClipPlane = 60f;
                cam.aspect = (float)PigProbe.VideoWidth / PigProbe.VideoHeight;

                var fp = pig.Go.AddComponent<PigFirstPersonCamera>();
                fp.applyInLateUpdate = false;
                fp.targetCamera = cam;
                fp.Bind();

                var checker = new Texture2D(2, 2, TextureFormat.RGBA32, false)
                {
                    filterMode = FilterMode.Point,
                    wrapMode = TextureWrapMode.Repeat,
                    hideFlags = HideFlags.DontSave,
                };
                var a = new Color(0.45f, 0.50f, 0.32f);
                var b = new Color(0.36f, 0.41f, 0.25f);
                checker.SetPixels(new[] { a, b, b, a });
                checker.Apply();
                owned.Add(checker);
                var groundMat = new Material(Shader.Find("Universal Render Pipeline/Lit")) { hideFlags = HideFlags.DontSave };
                groundMat.mainTexture = checker;
                const float planeSize = 30f;
                groundMat.mainTextureScale = new Vector2(planeSize / 0.5f, planeSize / 0.5f);
                owned.Add(groundMat);

                var grounds = PigProbe.Grounds(pig.Forward);
                var visuals = new Dictionary<string, GameObject>();
                foreach (var g in grounds)
                {
                    var plane = GameObject.CreatePrimitive(PrimitiveType.Plane);
                    plane.name = "Ground " + g.Id;
                    Object.DestroyImmediate(plane.GetComponent<Collider>());
                    plane.transform.SetParent(root.transform, false);
                    plane.transform.SetPositionAndRotation(g.Plane.Point, Quaternion.FromToRotation(Vector3.up, g.Plane.Normal));
                    plane.transform.localScale = Vector3.one * (planeSize / 10f);
                    plane.GetComponent<MeshRenderer>().sharedMaterial = groundMat;
                    plane.SetActive(false);
                    visuals[g.Id] = plane;
                }

                int total = segments.Sum(s => s.Frames);
                const int cols = 6, rows = 3, thumbW = 320, thumbH = 180;
                var picks = Enumerable.Range(0, cols * rows)
                    .Select(i => (int)Math.Round(i * (total - 1) / (double)(cols * rows - 1))).ToArray();
                var rt = new RenderTexture(PigProbe.VideoWidth, PigProbe.VideoHeight, 24, RenderTextureFormat.ARGB32) { antiAliasing = 4 };
                rt.Create();
                owned.Add(rt);
                var frameTex = new Texture2D(PigProbe.VideoWidth, PigProbe.VideoHeight, TextureFormat.RGBA32, false);
                owned.Add(frameTex);
                var sheet = new Texture2D(cols * thumbW, rows * thumbH, TextureFormat.RGBA32, false);
                owned.Add(sheet);

                var attrs = new VideoTrackAttributes
                {
                    frameRate = new MediaRational(fps),
                    width = (uint)PigProbe.VideoWidth,
                    height = (uint)PigProbe.VideoHeight,
                    includeAlpha = false,
                    bitRateMode = VideoBitrateMode.Medium,
                };
                var segJson = new JArray();
                int drawn = 0;
                var right = Vector3.Cross(Vector3.up, pig.Forward).normalized;
                using (var encoder = new MediaEncoder(mp4, attrs))
                {
                    foreach (var seg in segments)
                    {
                        var info = infos.First(i => i.Id == seg.Clip);
                        var ground = grounds.First(g => g.Id == seg.Ground);
                        foreach (var v in visuals) v.Value.SetActive(v.Key == seg.Ground);
                        pig.Sampler.SetClip(clips[seg.Clip], info.Loop);
                        pig.Ik.Ground = ground.Plane;
                        segJson.Add(new JObject
                        {
                            ["clip"] = seg.Clip,
                            ["ground"] = seg.Ground,
                            ["view"] = seg.FirstPerson ? "first_person" : "third_person",
                            ["start_frame"] = drawn,
                            ["frames"] = seg.Frames,
                        });
                        for (int f = 0; f < seg.Frames; f++)
                        {
                            pig.Sampler.Sample((double)f / fps);
                            pig.Ik.Solve();
                            if (seg.FirstPerson)
                            {
                                fp.Apply();
                            }
                            else
                            {
                                PlaceThirdPerson(cam, pig, right, seg.Ground == "cross20");
                            }
                            Render(cam, rt, frameTex);
                            encoder.AddFrame(frameTex);
                            int index = drawn++;
                            for (int k = 0; k < picks.Length; k++)
                            {
                                if (picks[k] != index) continue;
                                int cx = k % cols, cy = rows - 1 - k / cols;
                                for (int y = 0; y < thumbH; y++)
                                for (int x = 0; x < thumbW; x++)
                                    sheet.SetPixel(cx * thumbW + x, cy * thumbH + y,
                                        frameTex.GetPixel(x * PigProbe.VideoWidth / thumbW, y * PigProbe.VideoHeight / thumbH));
                            }
                        }
                    }
                }
                sheet.Apply();
                File.WriteAllBytes(sheetPath, sheet.EncodeToPNG());
                rt.Release();
                return new JObject
                {
                    ["mp4"] = Path.GetRelativePath(PigAssets.RepoRoot, mp4).Replace('\\', '/'),
                    ["contact_sheet"] = Path.GetRelativePath(PigAssets.RepoRoot, sheetPath).Replace('\\', '/'),
                    ["width"] = PigProbe.VideoWidth,
                    ["height"] = PigProbe.VideoHeight,
                    ["fps"] = fps,
                    ["frames"] = drawn,
                    ["segments"] = segJson,
                };
            }
            finally
            {
                pig.Dispose();
                Object.DestroyImmediate(root);
                foreach (var o in owned) Object.DestroyImmediate(o);
            }
        }

        /// <summary>Side view at hoof height that follows the body; across the slope it looks from the downhill front.</summary>
        private static void PlaceThirdPerson(Camera cam, PigRigInstance pig, Vector3 right, bool cross)
        {
            var legs = pig.Ik.Legs;
            var feet = Vector3.zero;
            foreach (var l in legs) feet += l.SoleFinal;
            feet /= legs.Length;
            var target = feet + Vector3.up * 0.16f;
            var offset = cross ? (right * 0.95f + pig.Forward * 0.8f) : right * 1.25f;
            cam.fieldOfView = 34f;
            cam.nearClipPlane = 0.05f;
            cam.transform.SetPositionAndRotation(target + offset + Vector3.up * 0.22f,
                Quaternion.LookRotation(target - (target + offset + Vector3.up * 0.22f), Vector3.up));
        }

        private static void Render(Camera cam, RenderTexture rt, Texture2D frameTex)
        {
            cam.targetTexture = rt;
            var request = new RenderPipeline.StandardRequest { destination = rt };
            if (RenderPipeline.SupportsRenderRequest(cam, request)) RenderPipeline.SubmitRenderRequest(cam, request);
            else cam.Render();
            var prev = RenderTexture.active;
            RenderTexture.active = rt;
            frameTex.ReadPixels(new Rect(0, 0, rt.width, rt.height), 0, 0);
            frameTex.Apply();
            RenderTexture.active = prev;
            cam.targetTexture = null;
        }
    }
}
