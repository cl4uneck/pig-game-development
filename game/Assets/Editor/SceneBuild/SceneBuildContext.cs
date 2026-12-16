using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace Pig.SceneBuild
{
    /// <summary>
    /// Рецепт сборки: код, который с нуля создаёт сцены и префабы одной пробы или дорожки.
    /// Требования к рецепту:
    /// 1. Писать только в свою папку (<c>Assets/Probes/&lt;задача&gt;/</c> для проб).
    /// 2. Создавать объекты в одном и том же порядке с одними и теми же значениями: без случайных чисел,
    ///    времени, перебора Dictionary/HashSet и поиска ассетов без сортировки.
    /// 3. Сначала сохранять префабы, затем сцены, которые на них ссылаются.
    /// </summary>
    public interface ISceneRecipe
    {
        /// <summary>Уникальное имя рецепта; задаёт порядок сборки (ordinal).</summary>
        string Name { get; }

        void Build(SceneBuildContext context);
    }

    /// <summary>Операции, через которые рецепт создаёт и сохраняет ассеты.</summary>
    public sealed class SceneBuildContext
    {
        private readonly string recipeName;
        private readonly List<string> written = new List<string>();

        internal SceneBuildContext(string recipeName)
        {
            this.recipeName = recipeName;
        }

        /// <summary>Строки отчёта «рецепт путь sha256» для записанных ассетов.</summary>
        internal IReadOnlyList<string> Written => written;

        /// <summary>Создаёт папку ассетов со всеми родителями, если её нет.</summary>
        public void EnsureFolder(string assetFolder)
        {
            assetFolder = Normalize(assetFolder);
            if (AssetDatabase.IsValidFolder(assetFolder))
            {
                return;
            }
            var parent = Path.GetDirectoryName(assetFolder)?.Replace('\\', '/');
            if (string.IsNullOrEmpty(parent))
            {
                throw new ArgumentException($"SceneBuild: папка '{assetFolder}' должна лежать внутри Assets/");
            }
            EnsureFolder(parent);
            AssetDatabase.CreateFolder(parent, Path.GetFileName(assetFolder));
        }

        /// <summary>
        /// Открывает новую пустую сцену (без камеры и света по умолчанию) в режиме Single.
        /// Рецепт строит сцену с нуля; прежний файл используется только в <see cref="SaveScene"/>
        /// как носитель fileID (см. <see cref="SceneReconciler"/>).
        /// </summary>
        public Scene NewScene()
        {
            return EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        }

        /// <summary>
        /// Сохраняет свежую сцену по пути. Если файл уже есть, его объекты приводятся к свежей сцене
        /// с сохранением fileID (<see cref="SceneReconciler"/>), GUID остаётся в прежнем .meta.
        /// После вызова обе сцены закрыты; следующая сцена рецепта начинается с <see cref="NewScene"/>.
        /// </summary>
        public void SaveScene(Scene scene, string assetPath)
        {
            assetPath = Normalize(assetPath);
            RequireExtension(assetPath, ".unity");
            EnsureFolder(Path.GetDirectoryName(assetPath).Replace('\\', '/'));
            if (!string.IsNullOrEmpty(scene.path))
            {
                throw new ArgumentException("SceneBuild: SaveScene принимает только сцену из NewScene()");
            }

            var target = scene;
            if (AssetDatabase.LoadAssetAtPath<SceneAsset>(assetPath) != null)
            {
                target = EditorSceneManager.OpenScene(assetPath, OpenSceneMode.Additive);
                SceneReconciler.Reconcile(scene, target);
            }
            if (!EditorSceneManager.SaveScene(target, assetPath))
            {
                throw new InvalidOperationException($"SceneBuild: не удалось сохранить сцену '{assetPath}'");
            }
            EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            Record(assetPath);
        }

        /// <summary>
        /// Сохраняет временный объект как префаб и уничтожает объект.
        /// Если префаб уже есть, Unity перезаписывает его содержимое целиком, сохраняя GUID и fileID
        /// объектов с совпадающим путём в иерархии; ручные правки значений, добавленные объекты и компоненты исчезают.
        /// </summary>
        public GameObject SavePrefab(GameObject root, string assetPath)
        {
            assetPath = Normalize(assetPath);
            RequireExtension(assetPath, ".prefab");
            EnsureFolder(Path.GetDirectoryName(assetPath).Replace('\\', '/'));
            try
            {
                var prefab = PrefabUtility.SaveAsPrefabAsset(root, assetPath, out bool success);
                if (!success || prefab == null)
                {
                    throw new InvalidOperationException($"SceneBuild: не удалось сохранить префаб '{assetPath}'");
                }
                Record(assetPath);
                return prefab;
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(root);
            }
        }

        /// <summary>Ставит экземпляр префаба в активную сцену.</summary>
        public GameObject InstantiatePrefab(GameObject prefab, string name, Transform parent,
            Vector3 localPosition, Quaternion localRotation)
        {
            var instance = (GameObject)PrefabUtility.InstantiatePrefab(prefab, parent);
            instance.name = name;
            instance.transform.SetLocalPositionAndRotation(localPosition, localRotation);
            PrefabUtility.RecordPrefabInstancePropertyModifications(instance);
            PrefabUtility.RecordPrefabInstancePropertyModifications(instance.transform);
            return instance;
        }

        /// <summary>Создаёт пустой объект с локальной позицией под родителем.</summary>
        public static GameObject Node(string name, Transform parent, Vector3 localPosition)
        {
            var go = new GameObject(name);
            if (parent != null)
            {
                go.transform.SetParent(parent, false);
            }
            go.transform.localPosition = localPosition;
            return go;
        }

        private void Record(string assetPath)
        {
            written.Add($"{recipeName} {assetPath} {Sha256(assetPath)}");
        }

        private static string Sha256(string assetPath)
        {
            var full = Path.Combine(Path.GetDirectoryName(Application.dataPath) ?? ".", assetPath);
            using var sha = SHA256.Create();
            using var stream = File.OpenRead(full);
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
        }

        private static string Normalize(string assetPath)
        {
            assetPath = assetPath.Replace('\\', '/').TrimEnd('/');
            if (assetPath != "Assets" && !assetPath.StartsWith("Assets/", StringComparison.Ordinal))
            {
                throw new ArgumentException($"SceneBuild: путь '{assetPath}' должен начинаться с Assets/");
            }
            return assetPath;
        }

        private static void RequireExtension(string assetPath, string extension)
        {
            if (!assetPath.EndsWith(extension, StringComparison.Ordinal))
            {
                throw new ArgumentException($"SceneBuild: путь '{assetPath}' должен оканчиваться на {extension}");
            }
        }
    }
}
