using System;
using System.Collections.Generic;
using System.Linq;
using Pig.SceneBuild;
using UnityEditor;
using UnityEngine;

namespace Pig.Probes.GreyPigs.Building
{
    /// <summary>
    /// Проба 2.3.2 «Серые свиньи с анимацией в Unity»: свинья D2 (копия <c>assets/source/pig/pig.fbx</c>)
    /// с серым материалом URP Lit, клипы idle/walk/trot/eat/sniff и сцена со стадом и записью кадров.
    /// Выход: <c>GreyPig.mat</c>, <c>GreyPig.prefab</c>, <c>GreyPigs.unity</c> в <see cref="Folder"/>.
    /// Сборка: <c>unity command script eval 'return SceneBuild.BuildOne("GreyPigsProbe");' --project-path &lt;абс&gt;/game</c>.
    /// </summary>
    public sealed class GreyPigsProbeRecipe : ISceneRecipe
    {
        public const string Folder = "Assets/Probes/GreyPigs";
        public const string ModelPath = Folder + "/pig.fbx";
        public const string MaterialPath = Folder + "/GreyPig.mat";
        public const string PrefabPath = Folder + "/GreyPig.prefab";
        public const string ScenePath = Folder + "/GreyPigs.unity";

        /// <summary>
        /// Кость корня Generic-аватара (поле Rig &gt; Root node). Из неё Unity извлекает движение вперёд в root motion;
        /// в позе остаются подъём и поворот. Имя кости, не путь: с путём <c>rig/root</c> аватар остаётся без root motion.
        /// </summary>
        public const string RootMotionBone = "root";

        /// <summary>Клипы стада в порядке <see cref="GreyPigClip"/>.</summary>
        public static readonly string[] HerdClipIds = { "idle", "walk", "trot", "eat", "sniff" };

        // Клипы, которые не зацикливаются (clips.json: переход downed -> стоя).
        private static readonly HashSet<string> OneShotClips = new HashSet<string> { "getup" };

        public static readonly Color Grey = new Color(0.55f, 0.55f, 0.55f, 1f);

        public string Name => "GreyPigsProbe";

        public void Build(SceneBuildContext context)
        {
            context.EnsureFolder(Folder);
            ConfigureModel();
            var material = GreyMaterial();
            var prefab = context.SavePrefab(BuildPig(material), PrefabPath);
            var clips = LoadHerdClips();

            var scene = context.NewScene();

            var cameraGo = SceneBuildContext.Node("Main Camera", null, new Vector3(0f, 7f, -9f));
            cameraGo.tag = "MainCamera";
            cameraGo.transform.localRotation = Quaternion.Euler(40f, 0f, 0f);
            var camera = cameraGo.AddComponent<Camera>();
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(0.62f, 0.66f, 0.7f, 1f);
            camera.fieldOfView = 50f;
            camera.nearClipPlane = 0.3f;
            camera.farClipPlane = 100f;

            var lightGo = SceneBuildContext.Node("Directional Light", null, new Vector3(0f, 6f, 0f));
            lightGo.transform.localRotation = Quaternion.Euler(50f, -30f, 0f);
            var light = lightGo.AddComponent<Light>();
            light.type = LightType.Directional;
            light.color = new Color(1f, 0.956f, 0.839f, 1f);
            light.intensity = 1.2f;
            light.shadows = LightShadows.Soft;

            var ground = GameObject.CreatePrimitive(PrimitiveType.Plane);
            ground.name = "Ground";
            ground.transform.localScale = new Vector3(2.4f, 1f, 1.6f);

            var herdGo = SceneBuildContext.Node("Herd", null, Vector3.zero);
            herdGo.AddComponent<GreyPigHerd>().Configure(prefab, clips, GreyPigLayout.DefaultCount,
                GreyPigLayout.DefaultSeed);

            var recorderGo = SceneBuildContext.Node("FrameRecorder", null, Vector3.zero);
            recorderGo.AddComponent<GreyPigsFrameRecorder>().Configure(10f, 60f, 1f, true);

            context.SaveScene(scene, ScenePath);
        }

        /// <summary>Generic-риг, свой аватар, клипы с короткими именами и зацикливанием, без материалов FBX.</summary>
        private static void ConfigureModel()
        {
            var importer = AssetImporter.GetAtPath(ModelPath) as ModelImporter;
            if (importer == null)
            {
                throw new InvalidOperationException($"GreyPigsProbe: нет модели '{ModelPath}'");
            }
            importer.animationType = ModelImporterAnimationType.Generic;
            importer.avatarSetup = ModelImporterAvatarSetup.CreateFromThisModel;
            importer.motionNodeName = string.Empty;
            // В ModelImporter.humanDescription поля нет, поэтому через сериализованное свойство.
            var serialized = new SerializedObject(importer);
            serialized.FindProperty("m_HumanDescription.m_RootMotionBoneName").stringValue = RootMotionBone;
            serialized.ApplyModifiedPropertiesWithoutUndo();
            importer.importBlendShapes = true;
            importer.importCameras = false;
            importer.importLights = false;
            importer.importAnimation = true;
            importer.materialImportMode = ModelImporterMaterialImportMode.None;

            var clips = importer.defaultClipAnimations
                .OrderBy(c => c.takeName, StringComparer.Ordinal)
                .Select(c =>
                {
                    string id = ClipId(c.takeName);
                    c.name = id;
                    c.loopTime = !OneShotClips.Contains(id);
                    c.loopPose = false;
                    // Подъём и поворот корня остаются в позе, вперёд-назад уходит в root motion:
                    // свинья идёт на месте, перемещает её GreyPigHerd со скоростью клипа.
                    c.lockRootRotation = true;
                    c.keepOriginalOrientation = true;
                    c.lockRootHeightY = true;
                    c.keepOriginalPositionY = true;
                    c.lockRootPositionXZ = false;
                    c.keepOriginalPositionXZ = true;
                    return c;
                })
                .ToArray();
            importer.clipAnimations = clips;
            importer.SaveAndReimport();
        }

        /// <summary>Имя дубля Blender <c>rig|walk</c> -&gt; <c>walk</c>.</summary>
        public static string ClipId(string takeName)
        {
            int bar = takeName.LastIndexOf('|');
            return bar >= 0 ? takeName.Substring(bar + 1) : takeName;
        }

        public static AnimationClip[] LoadHerdClips()
        {
            var all = AssetDatabase.LoadAllAssetsAtPath(ModelPath)
                .OfType<AnimationClip>()
                .Where(c => !c.name.StartsWith("__preview__", StringComparison.Ordinal))
                .ToDictionary(c => c.name, StringComparer.Ordinal);
            var result = new AnimationClip[HerdClipIds.Length];
            for (int i = 0; i < HerdClipIds.Length; i++)
            {
                if (!all.TryGetValue(HerdClipIds[i], out result[i]))
                {
                    throw new InvalidOperationException($"GreyPigsProbe: в '{ModelPath}' нет клипа '{HerdClipIds[i]}'");
                }
            }
            return result;
        }

        private static Material GreyMaterial()
        {
            var shader = Shader.Find("Universal Render Pipeline/Lit");
            var material = AssetDatabase.LoadAssetAtPath<Material>(MaterialPath);
            if (material == null)
            {
                material = new Material(shader) { name = "GreyPig" };
                AssetDatabase.CreateAsset(material, MaterialPath);
            }
            else if (material.shader != shader)
            {
                material.shader = shader;
            }
            material.SetColor("_BaseColor", Grey);
            material.SetFloat("_Smoothness", 0.2f);
            EditorUtility.SetDirty(material);
            AssetDatabase.SaveAssetIfDirty(material);
            return material;
        }

        private static GameObject BuildPig(Material material)
        {
            var model = AssetDatabase.LoadAssetAtPath<GameObject>(ModelPath);
            var avatar = AssetDatabase.LoadAllAssetsAtPath(ModelPath).OfType<Avatar>().FirstOrDefault();
            if (model == null || avatar == null)
            {
                throw new InvalidOperationException($"GreyPigsProbe: модель или аватар '{ModelPath}' не импортированы");
            }

            var root = UnityEngine.Object.Instantiate(model);
            root.name = "GreyPig";
            foreach (var renderer in root.GetComponentsInChildren<SkinnedMeshRenderer>())
            {
                renderer.sharedMaterials = Enumerable.Repeat(material, renderer.sharedMaterials.Length).ToArray();
                renderer.updateWhenOffscreen = false;
            }

            var animator = root.GetComponent<Animator>();
            if (animator == null)
            {
                animator = root.AddComponent<Animator>();
            }
            animator.avatar = avatar;
            animator.runtimeAnimatorController = null;
            animator.applyRootMotion = false;
            // Замер с запасом: кости считаются у всех свиней, даже вне кадра.
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            animator.updateMode = AnimatorUpdateMode.Normal;
            return root;
        }
    }
}
