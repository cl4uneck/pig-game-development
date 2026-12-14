#nullable enable
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace Pig.Presentation.Sequences
{
    /// <summary>
    /// Greybox stage of one death clip: ground, light, camera, victim pivot, procedural VFX sets and the
    /// tag/card finale. Everything is built up front and only switched on and moved by
    /// <see cref="DeathClipSequencePlayer"/>, so the hierarchy is the same in every frame and every run.
    /// No ParticleSystem and no UnityEngine.Random: every effect is a pure function of its age and the spec seed.
    /// </summary>
    public sealed class DeathClipStage : IDisposable
    {
        public const float VictimCenterHeight = 0.18f;

        public GameObject Root { get; }
        public Transform World { get; }
        public Transform VictimPivot { get; }
        public GameObject Victim { get; }
        public Camera Camera { get; }
        public Transform Finale { get; }
        public IReadOnlyList<VfxInstance> Vfx => _vfx;
        public IReadOnlyList<string> UnknownVfxSets => _unknownVfx;

        internal GameObject? Tag { get; private set; }
        internal Transform? Stamp { get; private set; }
        internal GameObject? Card { get; private set; }
        internal GameObject? Caption { get; private set; }
        internal Transform? FadeQuad { get; private set; }

        private readonly List<VfxInstance> _vfx = new();
        private readonly List<string> _unknownVfx = new();
        private readonly List<Material> _materials = new();
        private readonly Dictionary<string, Material> _materialCache = new();
        private readonly Transform? _head;

        /// <summary>One effect from a vfx step. <see cref="Update"/> gets the age in seconds since the step.</summary>
        public sealed class VfxInstance
        {
            public string Set { get; }
            public double T0 { get; }
            public GameObject Root { get; }
            internal Action<double> Update { get; }

            internal VfxInstance(string set, double t0, GameObject root, Action<double> update)
            {
                Set = set;
                T0 = t0;
                Root = root;
                Update = update;
            }
        }

        private DeathClipStage(DeathClipSpec spec, GameObject victim)
        {
            Root = new GameObject("DeathClip " + spec.Id);
            World = NewChild("World", Root.transform).transform;

            var ground = Primitive(PrimitiveType.Plane, "Ground", World, Lit(new Color(0.42f, 0.47f, 0.30f)));
            ground.transform.localScale = new Vector3(2f, 1f, 2f);

            var lightGo = NewChild("Sun", Root.transform);
            lightGo.transform.localRotation = Quaternion.Euler(50f, -30f, 0f);
            var light = lightGo.AddComponent<Light>();
            light.type = LightType.Directional;
            light.intensity = 1.2f;

            VictimPivot = NewChild("VictimPivot", World).transform;
            Victim = victim;
            Victim.transform.SetParent(VictimPivot, false);
            Victim.transform.localPosition = Vector3.zero;
            Victim.transform.localRotation = Quaternion.identity;
            var pigMat = Lit(new Color(0.93f, 0.62f, 0.64f));
            foreach (var r in Victim.GetComponentsInChildren<Renderer>(true))
            {
                var mats = new Material[r.sharedMaterials.Length];
                for (int i = 0; i < mats.Length; i++) mats[i] = pigMat;
                r.sharedMaterials = mats;
            }
            // Offline capture renders several frames inside one editor frame: skin from the current bones every time.
            foreach (var smr in Victim.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                smr.forceMatrixRecalculationPerRender = true;
                smr.updateWhenOffscreen = true;
            }
            _head = FindDeep(Victim.transform, "head");

            var camGo = NewChild("Camera", Root.transform);
            Camera = camGo.AddComponent<Camera>();
            Camera.nearClipPlane = 0.05f;
            Camera.farClipPlane = 60f;
            Camera.clearFlags = CameraClearFlags.SolidColor;
            Camera.backgroundColor = new Color(0.62f, 0.74f, 0.82f);
            Camera.fieldOfView = (float)spec.FovDeg;

            Finale = NewChild("Finale", camGo.transform).transform;
            BuildFinale();

            var rng = new SplitMix64((ulong)spec.Seed * 0x9E3779B97F4A7C15UL + 1UL);
            foreach (var step in spec.Steps)
            {
                if (step.Type != "vfx") continue;
                var set = step.Set ?? "";
                var vfx = BuildVfx(set, step.T, rng);
                if (vfx == null)
                {
                    _unknownVfx.Add(set);
                    continue;
                }
                vfx.Root.SetActive(false);
                _vfx.Add(vfx);
            }
        }

        /// <summary>Builds the stage around a victim instance; moves it into <paramref name="scene"/> if valid.</summary>
        public static DeathClipStage Build(DeathClipSpec spec, GameObject victimInstance, Scene scene = default)
        {
            var stage = new DeathClipStage(spec, victimInstance);
            if (scene.IsValid()) SceneManager.MoveGameObjectToScene(stage.Root, scene);
            return stage;
        }

        public Vector3 VictimCenter => VictimPivot.position + new Vector3(0f, VictimCenterHeight, 0f);

        public Vector3 HeadPosition => _head != null ? _head.position : VictimCenter + new Vector3(0f, 0.15f, 0f);

        public void Dispose()
        {
            DestroyObject(Root);
            foreach (var m in _materials) DestroyObject(m);
            _materials.Clear();
            _materialCache.Clear();
        }

        // ---------------------------------------------------------------- finale

        private void BuildFinale()
        {
            // Plane at 0.5 m in front of the camera; the loc key is shown as a placeholder (strings: NR-15).
            Tag = NewChild("Tag", Finale);
            Tag.transform.localPosition = new Vector3(0f, 0f, 0.5f);
            var ear = Primitive(PrimitiveType.Quad, "EarTag", Tag.transform, Unlit(new Color(0.98f, 0.82f, 0.18f)));
            ear.transform.localScale = new Vector3(0.16f, 0.11f, 1f);
            Stamp = Primitive(PrimitiveType.Quad, "Stamp", Tag.transform, Unlit(new Color(0.78f, 0.12f, 0.12f))).transform;
            Stamp.localPosition = new Vector3(0.02f, -0.075f, -0.002f);
            Stamp.localRotation = Quaternion.Euler(0f, 0f, 8f);
            Stamp.localScale = new Vector3(0.24f, 0.05f, 1f);
            Tag.SetActive(false);

            Card = NewChild("Card", Finale);
            Card.transform.localPosition = new Vector3(0f, 0f, 0.5f);
            var paper = Primitive(PrimitiveType.Quad, "Paper", Card.transform, Unlit(new Color(0.93f, 0.89f, 0.78f)));
            paper.transform.localScale = new Vector3(0.42f, 0.26f, 1f);
            var line = Primitive(PrimitiveType.Quad, "Rule", Card.transform, Unlit(new Color(0.3f, 0.3f, 0.35f)));
            line.transform.localPosition = new Vector3(0f, 0.06f, -0.002f);
            line.transform.localScale = new Vector3(0.34f, 0.004f, 1f);
            Card.SetActive(false);

            Caption = NewChild("Caption", Finale);
            Caption.transform.localPosition = new Vector3(0f, -0.15f, 0.5f);
            var band = Primitive(PrimitiveType.Quad, "Band", Caption.transform, Unlit(new Color(0.1f, 0.1f, 0.1f)));
            band.transform.localScale = new Vector3(0.5f, 0.05f, 1f);
            Caption.SetActive(false);

            FadeQuad = Primitive(PrimitiveType.Quad, "Fade", Finale, Unlit(Color.black)).transform;
            FadeQuad.localPosition = new Vector3(0f, 0f, 0.45f);
            FadeQuad.localScale = Vector3.zero;
        }

        // ---------------------------------------------------------------- VFX sets

        private VfxInstance? BuildVfx(string set, double t0, SplitMix64 rng)
        {
            var root = NewChild("vfx " + set, World);
            switch (set)
            {
                case "fence_wire_glow": return FenceWireGlow(root, t0);
                case "sparks_blue": return Sparks(root, t0, rng);
                case "dust_cloud_hooves": return DustCloudHooves(root, t0, rng);
                case "hoofprint_stamp": return HoofprintStamp(root, t0);
                case "fight_cloud": return FightCloud(root, t0, rng);
                case "stars_circle": return StarsCircle(root, t0);
                default:
                    DestroyObject(root);
                    return null;
            }
        }

        // Electric fence along the pig on its far side: two posts, two wires; the wires pulse in thickness.
        private VfxInstance FenceWireGlow(GameObject root, double t0)
        {
            var post = Lit(new Color(0.45f, 0.33f, 0.2f));
            var wire = Unlit(new Color(1f, 0.92f, 0.3f));
            const float x = -0.3f;
            foreach (var z in new[] { -0.9f, 0.9f })
            {
                var p = Primitive(PrimitiveType.Cylinder, "Post", root.transform, post);
                p.transform.localPosition = new Vector3(x, 0.25f, z);
                p.transform.localScale = new Vector3(0.05f, 0.25f, 0.05f);
            }
            var wires = new List<Transform>();
            foreach (var y in new[] { 0.16f, 0.3f })
            {
                var w = Primitive(PrimitiveType.Cylinder, "Wire", root.transform, wire).transform;
                w.localPosition = new Vector3(x, y, 0f);
                w.localRotation = Quaternion.Euler(90f, 0f, 0f);
                wires.Add(w);
            }
            return new VfxInstance("fence_wire_glow", t0, root, age =>
            {
                float pulse = 0.012f + 0.006f * Mathf.Abs(Mathf.Sin((float)(age * Math.PI * 6.0)));
                foreach (var w in wires) w.localScale = new Vector3(pulse, 0.9f, pulse);
            });
        }

        // Blue spark cubes burst from the wire contact point and shrink to nothing in 0.5 s.
        private VfxInstance Sparks(GameObject root, double t0, SplitMix64 rng)
        {
            var mat = Unlit(new Color(0.55f, 0.8f, 1f));
            var origin = new Vector3(-0.22f, 0.24f, 0.05f);
            var parts = new List<(Transform tr, Vector3 dir)>();
            for (int i = 0; i < 12; i++)
            {
                var tr = Primitive(PrimitiveType.Cube, "Spark", root.transform, mat).transform;
                var dir = new Vector3(rng.Range(-1f, 0.4f), rng.Range(-0.3f, 1f), rng.Range(-1f, 1f)).normalized;
                tr.localRotation = Quaternion.Euler(rng.Range(0f, 90f), rng.Range(0f, 90f), 0f);
                parts.Add((tr, dir));
            }
            return new VfxInstance("sparks_blue", t0, root, age =>
            {
                float a = (float)age;
                float s = Mathf.Max(0f, 1f - a / 0.5f) * 0.035f;
                foreach (var (tr, dir) in parts)
                {
                    tr.localPosition = origin + dir * (0.45f * a);
                    tr.localScale = new Vector3(s, s, s);
                }
            });
        }

        // Stampede: a dust cloud of wobbling puffs with dark hooves stomping in rhythm around the victim.
        private VfxInstance DustCloudHooves(GameObject root, double t0, SplitMix64 rng)
        {
            var dust = Lit(new Color(0.74f, 0.68f, 0.56f));
            var hoofMat = Lit(new Color(0.16f, 0.13f, 0.12f));
            var puffs = new List<(Transform tr, Vector3 basePos, float size, float phase)>();
            for (int i = 0; i < 12; i++)
            {
                var tr = Primitive(PrimitiveType.Sphere, "Puff", root.transform, dust).transform;
                float ang = i * Mathf.PI * 2f / 12f + rng.Range(-0.2f, 0.2f);
                float rad = rng.Range(0.55f, 0.95f);
                puffs.Add((tr, new Vector3(Mathf.Cos(ang) * rad, 0.2f, Mathf.Sin(ang) * rad), rng.Range(0.22f, 0.38f),
                    rng.Range(0f, Mathf.PI * 2f)));
            }
            var hooves = new List<(Transform tr, Vector3 basePos, float phase)>();
            for (int i = 0; i < 6; i++)
            {
                var tr = Primitive(PrimitiveType.Cylinder, "Hoof", root.transform, hoofMat).transform;
                float ang = i * Mathf.PI * 2f / 6f + 0.4f;
                hooves.Add((tr, new Vector3(Mathf.Cos(ang) * 0.6f, 0f, Mathf.Sin(ang) * 0.6f), i * 0.5f));
                tr.localScale = new Vector3(0.09f, 0.2f, 0.09f);
            }
            return new VfxInstance("dust_cloud_hooves", t0, root, age =>
            {
                float a = (float)age;
                foreach (var (tr, basePos, size, phase) in puffs)
                {
                    float wob = 1f + 0.12f * Mathf.Sin(a * 14f + phase);
                    tr.localPosition = basePos + new Vector3(0f, 0.05f * Mathf.Sin(a * 9f + phase), 0f);
                    tr.localScale = Vector3.one * (size * wob);
                }
                foreach (var (tr, basePos, phase) in hooves)
                {
                    // Rhythmic stomp, 5 beats per second, out of phase per hoof.
                    float lift = Mathf.Abs(Mathf.Sin(a * Mathf.PI * 5f + phase)) * 0.25f;
                    tr.localPosition = basePos + new Vector3(0f, 0.2f + lift, 0f);
                }
            });
        }

        // Flat hoofprint that lands like a rubber stamp next to the victim (scale 1.4 -> 1 in 0.08 s).
        private VfxInstance HoofprintStamp(GameObject root, double t0)
        {
            var print = Primitive(PrimitiveType.Cylinder, "Hoofprint", root.transform, Unlit(new Color(0.2f, 0.16f, 0.14f))).transform;
            print.localPosition = new Vector3(0.38f, 0.005f, 0.2f);
            return new VfxInstance("hoofprint_stamp", t0, root, age =>
            {
                float k = Mathf.Lerp(1.4f, 1f, Mathf.Clamp01((float)age / 0.08f));
                print.localScale = new Vector3(0.3f * k, 0.004f, 0.36f * k);
            });
        }

        // Cartoon fight cloud with snouts and hooves sticking out; it collapses between 0.4 and 0.6 s of its age.
        private VfxInstance FightCloud(GameObject root, double t0, SplitMix64 rng)
        {
            var cloud = Lit(new Color(0.94f, 0.94f, 0.92f));
            var snout = Lit(new Color(0.93f, 0.55f, 0.58f));
            var hoof = Lit(new Color(0.16f, 0.13f, 0.12f));
            var center = new Vector3(0.25f, 0.3f, 0.35f);
            var parts = new List<(Transform tr, Vector3 basePos, float size, float phase)>();
            for (int i = 0; i < 9; i++)
            {
                var tr = Primitive(PrimitiveType.Sphere, "Puff", root.transform, cloud).transform;
                var off = new Vector3(rng.Range(-0.3f, 0.3f), rng.Range(-0.12f, 0.2f), rng.Range(-0.3f, 0.3f));
                parts.Add((tr, center + off, rng.Range(0.25f, 0.4f), rng.Range(0f, 6.28f)));
            }
            for (int i = 0; i < 4; i++)
            {
                var tr = Primitive(PrimitiveType.Cylinder, i % 2 == 0 ? "Snout" : "Hoof", root.transform,
                    i % 2 == 0 ? snout : hoof).transform;
                float ang = i * Mathf.PI / 2f + 0.3f;
                var dir = new Vector3(Mathf.Cos(ang), 0.2f, Mathf.Sin(ang)).normalized;
                tr.localRotation = Quaternion.FromToRotation(Vector3.up, dir);
                parts.Add((tr, center + dir * 0.33f, 0.08f, ang));
            }
            return new VfxInstance("fight_cloud", t0, root, age =>
            {
                float a = (float)age;
                float collapse = 1f - Mathf.Clamp01((a - 0.4f) / 0.2f);
                foreach (var (tr, basePos, size, phase) in parts)
                {
                    float wob = 1f + 0.18f * Mathf.Sin(a * 22f + phase);
                    tr.localPosition = Vector3.Lerp(center, basePos, collapse) +
                                       new Vector3(0.03f * Mathf.Sin(a * 31f + phase), 0f, 0.03f * Mathf.Cos(a * 27f + phase));
                    float s = size * wob * collapse;
                    tr.localScale = tr.name == "Puff" ? Vector3.one * s : new Vector3(s, s * 1.4f, s);
                }
            });
        }

        // Five yellow stars circling over the victim's head bone.
        private VfxInstance StarsCircle(GameObject root, double t0)
        {
            var mat = Unlit(new Color(1f, 0.85f, 0.1f));
            var stars = new List<Transform>();
            for (int i = 0; i < 5; i++)
            {
                var tr = Primitive(PrimitiveType.Cube, "Star", root.transform, mat).transform;
                tr.localScale = Vector3.one * 0.045f;
                stars.Add(tr);
            }
            return new VfxInstance("stars_circle", t0, root, age =>
            {
                var c = World.InverseTransformPoint(HeadPosition) + new Vector3(0f, 0.14f, 0f);
                float a = (float)age;
                for (int i = 0; i < stars.Count; i++)
                {
                    float ang = a * 7f + i * Mathf.PI * 2f / stars.Count;
                    stars[i].localPosition = c + new Vector3(Mathf.Cos(ang) * 0.13f, 0.02f * Mathf.Sin(ang * 2f), Mathf.Sin(ang) * 0.13f);
                    stars[i].localRotation = Quaternion.Euler(45f, ang * Mathf.Rad2Deg, 45f);
                }
            });
        }

        // ---------------------------------------------------------------- helpers

        private static GameObject NewChild(string name, Transform parent)
        {
            var go = new GameObject(name);
            go.transform.SetParent(parent, false);
            return go;
        }

        private static GameObject Primitive(PrimitiveType type, string name, Transform parent, Material mat)
        {
            var go = GameObject.CreatePrimitive(type);
            go.name = name;
            var col = go.GetComponent<Collider>();
            if (col != null) DestroyObject(col);
            go.GetComponent<Renderer>().sharedMaterial = mat;
            go.transform.SetParent(parent, false);
            return go;
        }

        private Material Lit(Color c) => Mat("Universal Render Pipeline/Lit", c);

        private Material Unlit(Color c) => Mat("Universal Render Pipeline/Unlit", c);

        private Material Mat(string shaderName, Color c)
        {
            var key = shaderName + ColorUtility.ToHtmlStringRGBA(c);
            if (_materialCache.TryGetValue(key, out var cached)) return cached;
            var shader = Shader.Find(shaderName) ?? Shader.Find("Hidden/InternalErrorShader");
            var m = new Material(shader) { name = "deathclip " + key };
            if (m.HasProperty("_BaseColor")) m.SetColor("_BaseColor", c);
            if (m.HasProperty("_Color")) m.SetColor("_Color", c);
            _materials.Add(m);
            _materialCache[key] = m;
            return m;
        }

        private static Transform? FindDeep(Transform t, string name)
        {
            if (t.name == name) return t;
            for (int i = 0; i < t.childCount; i++)
            {
                var r = FindDeep(t.GetChild(i), name);
                if (r != null) return r;
            }
            return null;
        }

        internal static void DestroyObject(Object o)
        {
            if (o == null) return;
            if (Application.isPlaying) Object.Destroy(o);
            else Object.DestroyImmediate(o);
        }
    }

    /// <summary>Small deterministic PRNG (SplitMix64); the clip never touches UnityEngine.Random.</summary>
    public sealed class SplitMix64
    {
        private ulong _state;

        public SplitMix64(ulong seed) => _state = seed;

        public ulong Next()
        {
            ulong z = _state += 0x9E3779B97F4A7C15UL;
            z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9UL;
            z = (z ^ (z >> 27)) * 0x94D049BB133111EBUL;
            return z ^ (z >> 31);
        }

        /// <summary>Uniform in [0, 1) with 24 bits, exact in float.</summary>
        public float Next01() => (Next() >> 40) / 16777216f;

        public float Range(float min, float max) => min + (max - min) * Next01();
    }
}
