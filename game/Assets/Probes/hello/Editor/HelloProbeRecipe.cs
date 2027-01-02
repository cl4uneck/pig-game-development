using Pig.SceneBuild;
using UnityEditor;
using UnityEngine;

namespace Pig.Probes.Hello
{
    /// <summary>
    /// Привет-проба (C3, роадмап 1.6): сцена со свиньёй-капсулой, камерой, светом и полом.
    /// Выход: <c>Assets/Probes/hello/HelloPig.prefab</c>, <c>Assets/Probes/hello/Hello.unity</c>.
    /// Снимок команды движка: <c>unity command capture game_view ... --source camera</c>.
    /// </summary>
    public sealed class HelloProbeRecipe : ISceneRecipe
    {
        public const string Folder = "Assets/Probes/hello";
        public const string PrefabPath = Folder + "/HelloPig.prefab";
        public const string ScenePath = Folder + "/Hello.unity";

        public string Name => "HelloProbe";

        public void Build(SceneBuildContext context)
        {
            context.EnsureFolder(Folder);
            var skin = Mat("PigSkin", new Color(1f, 0.62f, 0.7f));
            var dark = Mat("PigDark", new Color(0.95f, 0.45f, 0.55f));
            var pig = context.SavePrefab(BuildPig(skin, dark), PrefabPath);

            var scene = context.NewScene();

            var cameraGo = SceneBuildContext.Node("Main Camera", null, new Vector3(0f, 1.6f, -4f));
            cameraGo.tag = "MainCamera";
            cameraGo.transform.localRotation = Quaternion.Euler(14f, 0f, 0f);
            var camera = cameraGo.AddComponent<Camera>();
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(0.55f, 0.75f, 0.9f, 1f);
            camera.fieldOfView = 50f;

            var lightGo = SceneBuildContext.Node("Directional Light", null, new Vector3(0f, 3f, 0f));
            lightGo.transform.localRotation = Quaternion.Euler(50f, -30f, 0f);
            var light = lightGo.AddComponent<Light>();
            light.type = LightType.Directional;
            light.color = new Color(1f, 0.956f, 0.839f, 1f);
            light.intensity = 1.2f;
            light.shadows = LightShadows.Soft;

            var ground = GameObject.CreatePrimitive(PrimitiveType.Plane);
            ground.name = "Ground";
            ground.transform.localScale = new Vector3(2f, 1f, 2f);

            context.InstantiatePrefab(pig, "HelloPig", null, Vector3.zero, Quaternion.Euler(0f, -25f, 0f));

            context.SaveScene(scene, ScenePath);
        }

        // Свинья-капсула: тело (капсула на боку), пятачок и два уха из примитивов.
        private static GameObject BuildPig(Material skin, Material dark)
        {
            var root = new GameObject("HelloPig");

            Part(PrimitiveType.Capsule, "Body", root.transform,
                new Vector3(0f, 0.55f, 0f), new Vector3(0.8f, 0.7f, 0.8f), Quaternion.Euler(0f, 0f, 90f),
                skin);
            Part(PrimitiveType.Cylinder, "Snout", root.transform,
                new Vector3(0.78f, 0.5f, 0f), new Vector3(0.3f, 0.06f, 0.3f), Quaternion.Euler(0f, 0f, 90f),
                dark);
            Part(PrimitiveType.Sphere, "EarL", root.transform,
                new Vector3(0.5f, 0.9f, 0.22f), new Vector3(0.15f, 0.25f, 0.1f), Quaternion.identity,
                dark);
            Part(PrimitiveType.Sphere, "EarR", root.transform,
                new Vector3(0.5f, 0.9f, -0.22f), new Vector3(0.15f, 0.25f, 0.1f), Quaternion.identity,
                dark);
            return root;
        }

        private static GameObject Part(PrimitiveType type, string name, Transform parent, Vector3 pos,
            Vector3 scale, Quaternion rot, Material material)
        {
            var go = GameObject.CreatePrimitive(type);
            go.name = name;
            go.transform.SetParent(parent, false);
            go.transform.localPosition = pos;
            go.transform.localRotation = rot;
            go.transform.localScale = scale;
            Object.DestroyImmediate(go.GetComponent<Collider>());
            go.GetComponent<Renderer>().sharedMaterial = material;
            return go;
        }

        private static Material Mat(string name, Color color)
        {
            var path = Folder + "/" + name + ".mat";
            var shader = Shader.Find("Universal Render Pipeline/Lit");
            if (shader == null)
            {
                throw new System.InvalidOperationException("HelloProbe: shader 'Universal Render Pipeline/Lit' not found");
            }
            var existing = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (existing != null)
            {
                bool dirty = false;
                if (existing.shader != shader)
                {
                    existing.shader = shader;
                    dirty = true;
                }
                if (existing.name != name)
                {
                    existing.name = name;
                    dirty = true;
                }
                if (existing.GetColor("_BaseColor") != color)
                {
                    existing.SetColor("_BaseColor", color);
                    dirty = true;
                }
                if (dirty)
                {
                    EditorUtility.SetDirty(existing);
                }
                return existing;
            }
            var mat = new Material(shader) { name = name };
            mat.SetColor("_BaseColor", color);
            AssetDatabase.CreateAsset(mat, path);
            return AssetDatabase.LoadAssetAtPath<Material>(path);
        }
    }
}
