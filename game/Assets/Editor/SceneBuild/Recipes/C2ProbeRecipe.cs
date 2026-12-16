using UnityEngine;

namespace Pig.SceneBuild.Recipes
{
    /// <summary>
    /// Проба сборщика (C2): префаб-маркер и сцена с камерой, светом, полом и тремя экземплярами маркера.
    /// Выход: <c>Assets/Probes/C2/C2_Marker.prefab</c>, <c>Assets/Probes/C2/C2_Probe.unity</c>.
    /// </summary>
    public sealed class C2ProbeRecipe : ISceneRecipe
    {
        public const string Folder = "Assets/Probes/C2";
        public const string PrefabPath = Folder + "/C2_Marker.prefab";
        public const string ScenePath = Folder + "/C2_Probe.unity";

        public string Name => "C2Probe";

        public void Build(SceneBuildContext context)
        {
            context.EnsureFolder(Folder);
            var marker = context.SavePrefab(BuildMarker(), PrefabPath);

            var scene = context.NewScene();

            var cameraGo = SceneBuildContext.Node("Main Camera", null, new Vector3(0f, 6f, -10f));
            cameraGo.tag = "MainCamera";
            cameraGo.transform.localRotation = Quaternion.Euler(30f, 0f, 0f);
            var camera = cameraGo.AddComponent<Camera>();
            camera.clearFlags = CameraClearFlags.Skybox;
            camera.fieldOfView = 60f;
            camera.nearClipPlane = 0.3f;
            camera.farClipPlane = 200f;

            var lightGo = SceneBuildContext.Node("Directional Light", null, new Vector3(0f, 3f, 0f));
            lightGo.transform.localRotation = Quaternion.Euler(50f, -30f, 0f);
            var light = lightGo.AddComponent<Light>();
            light.type = LightType.Directional;
            light.color = new Color(1f, 0.956f, 0.839f, 1f);
            light.intensity = 1f;
            light.shadows = LightShadows.Soft;

            var ground = GameObject.CreatePrimitive(PrimitiveType.Plane);
            ground.name = "Ground";
            ground.transform.localScale = new Vector3(2f, 1f, 2f);

            var markers = SceneBuildContext.Node("Markers", null, Vector3.zero);
            for (int i = 0; i < 3; i++)
            {
                context.InstantiatePrefab(marker, $"Marker_{i}", markers.transform,
                    new Vector3((i - 1) * 3f, 0f, 0f), Quaternion.Euler(0f, i * 45f, 0f));
            }

            context.SaveScene(scene, ScenePath);
        }

        private static GameObject BuildMarker()
        {
            var root = new GameObject("C2_Marker");

            var body = GameObject.CreatePrimitive(PrimitiveType.Cube);
            body.name = "Body";
            body.transform.SetParent(root.transform, false);
            body.transform.localPosition = new Vector3(0f, 0.5f, 0f);

            var cap = GameObject.CreatePrimitive(PrimitiveType.Sphere);
            cap.name = "Cap";
            cap.transform.SetParent(root.transform, false);
            cap.transform.localPosition = new Vector3(0f, 1.25f, 0f);
            cap.transform.localScale = new Vector3(0.5f, 0.5f, 0.5f);
            Object.DestroyImmediate(cap.GetComponent<SphereCollider>());

            return root;
        }
    }
}
