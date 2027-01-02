using System;
using System.Collections.Generic;
using System.Reflection;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace Pig.SceneBuild
{
    /// <summary>
    /// Переносит свежесобранную сцену в существующий файл сцены, сохраняя fileID совпавших объектов.
    ///
    /// Зачем: Unity выдаёт новым объектам сцены fileID, которые меняются от сборки к сборке.
    /// Поэтому «собрать с нуля и сохранить поверх» каждый раз переписывает весь YAML.
    /// Вместо этого сборщик открывает прежний файл и приводит его объекты к свежей сборке:
    /// значения, компоненты, порядок и состав детей, экземпляры префабов и настройки сцены.
    /// Итог: повторная сборка без изменений рецепта даёт байт-в-байт тот же файл, а ручная правка
    /// значений, добавленные объекты и компоненты исчезают.
    ///
    /// Сопоставление: объект — по имени среди детей того же родителя (по порядку, первый свободный)
    /// и по виду (обычный объект или корень экземпляра того же префаба); компонент — по точному типу по порядку.
    /// Объект или компонент, удалённый вручную, создаётся заново и получает новый fileID
    /// (исходный fileID в файле уже не записан); такую правку откатывает <c>git checkout</c> файла.
    /// </summary>
    internal static class SceneReconciler
    {
        // Ссылки на иерархию и связь с префабом задаются сопоставлением, а не копированием значений.
        private static readonly HashSet<string> SkippedProperties = new HashSet<string>(StringComparer.Ordinal)
        {
            "m_GameObject",
            "m_Component",
            "m_Father",
            "m_Children",
            "m_CorrespondingSourceObject",
            "m_PrefabInstance",
            "m_PrefabAsset",
        };

        private sealed class Pair
        {
            public GameObject Fresh;
            public GameObject Existing; // null: свежий объект переносится как есть
        }

        public static void Reconcile(Scene fresh, Scene existing)
        {
            var remap = new Dictionary<Object, Object>();
            var pairs = new List<Pair>();
            var toDestroy = new List<Object>();

            // 1. Сопоставление корней и всего дерева.
            var freshRoots = fresh.GetRootGameObjects();
            var existingRoots = new List<GameObject>(existing.GetRootGameObjects());
            var orderedRoots = new List<GameObject>();
            foreach (var root in freshRoots)
            {
                var match = TakeMatch(root, existingRoots);
                Match(root, match, pairs, remap, toDestroy);
                orderedRoots.Add(match != null ? match : root);
            }
            toDestroy.AddRange(existingRoots);

            // 2. Перенос несопоставленных свежих корней в существующую сцену.
            foreach (var root in freshRoots)
            {
                if (!remap.TryGetValue(root, out var target) || target == root)
                {
                    SceneManager.MoveGameObjectToScene(root, existing);
                }
            }

            // 3. Значения: копируем из свежих объектов в сопоставленные, ссылки переводим через remap.
            foreach (var pair in pairs)
            {
                if (pair.Existing == null)
                {
                    RemapSubtree(pair.Fresh, remap);
                }
                else if (PrefabUtility.IsAnyPrefabInstanceRoot(pair.Fresh))
                {
                    CopyPrefabInstance(pair.Fresh, pair.Existing, remap);
                }
                else
                {
                    CopyGameObject(pair.Fresh, pair.Existing, remap, toDestroy);
                }
            }

            // 4. Лишнее удаляем (компоненты — с конца, чтобы не мешал RequireComponent).
            for (int i = toDestroy.Count - 1; i >= 0; i--)
            {
                if (toDestroy[i] != null)
                {
                    Object.DestroyImmediate(toDestroy[i]);
                }
            }

            // 5. Порядок корней как в свежей сборке.
            for (int i = 0; i < orderedRoots.Count; i++)
            {
                orderedRoots[i].transform.SetSiblingIndex(i);
            }

            CopySceneSettings(fresh, existing);
        }

        private static GameObject TakeMatch(GameObject fresh, List<GameObject> candidates)
        {
            bool freshIsInstance = PrefabUtility.IsAnyPrefabInstanceRoot(fresh);
            var freshSource = freshIsInstance ? PrefabUtility.GetCorrespondingObjectFromSource(fresh) : null;
            for (int i = 0; i < candidates.Count; i++)
            {
                var candidate = candidates[i];
                if (candidate.name != fresh.name)
                {
                    continue;
                }
                bool candidateIsInstance = PrefabUtility.IsAnyPrefabInstanceRoot(candidate);
                if (candidateIsInstance != freshIsInstance)
                {
                    continue;
                }
                if (!candidateIsInstance && PrefabUtility.IsPartOfPrefabInstance(candidate))
                {
                    continue;
                }
                if (freshIsInstance && PrefabUtility.GetCorrespondingObjectFromSource(candidate) != freshSource)
                {
                    continue;
                }
                candidates.RemoveAt(i);
                return candidate;
            }
            return null;
        }

        private static void Match(GameObject fresh, GameObject existing, List<Pair> pairs,
            Dictionary<Object, Object> remap, List<Object> toDestroy)
        {
            pairs.Add(new Pair { Fresh = fresh, Existing = existing });
            if (existing == null)
            {
                MapSubtreeToItself(fresh, remap);
                return;
            }

            if (PrefabUtility.IsAnyPrefabInstanceRoot(fresh))
            {
                MapInstance(fresh, existing, remap);
                return;
            }

            remap[fresh] = existing;
            var freshComponents = fresh.GetComponents<Component>();
            var existingComponents = new List<Component>(existing.GetComponents<Component>());
            foreach (var component in freshComponents)
            {
                var match = existingComponents.Find(c => c != null && c.GetType() == component.GetType());
                if (match != null)
                {
                    existingComponents.Remove(match);
                    remap[component] = match;
                }
            }
            foreach (var extra in existingComponents)
            {
                if (extra == null)
                {
                    // Отсутствующий скрипт: удаляем как лишний компонент.
                    GameObjectUtility.RemoveMonoBehavioursWithMissingScript(existing);
                }
                else if (!(extra is Transform))
                {
                    toDestroy.Add(extra);
                }
            }

            var existingChildren = Children(existing.transform);
            foreach (var child in Children(fresh.transform))
            {
                var match = TakeMatch(child, existingChildren);
                Match(child, match, pairs, remap, toDestroy);
            }
            toDestroy.AddRange(existingChildren);
        }

        private static List<GameObject> Children(Transform parent)
        {
            var list = new List<GameObject>(parent.childCount);
            for (int i = 0; i < parent.childCount; i++)
            {
                list.Add(parent.GetChild(i).gameObject);
            }
            return list;
        }

        private static void MapSubtreeToItself(GameObject fresh, Dictionary<Object, Object> remap)
        {
            remap[fresh] = fresh;
            foreach (var component in fresh.GetComponents<Component>())
            {
                if (component != null)
                {
                    remap[component] = component;
                }
            }
            foreach (Transform child in fresh.transform)
            {
                MapSubtreeToItself(child.gameObject, remap);
            }
        }

        private static void MapInstance(GameObject fresh, GameObject existing, Dictionary<Object, Object> remap)
        {
            var bySource = new Dictionary<Object, Object>();
            foreach (var obj in InstanceObjects(existing))
            {
                var source = PrefabUtility.GetCorrespondingObjectFromSource(obj);
                if (source != null)
                {
                    bySource[source] = obj;
                }
            }
            foreach (var obj in InstanceObjects(fresh))
            {
                var source = PrefabUtility.GetCorrespondingObjectFromSource(obj);
                if (source != null && bySource.TryGetValue(source, out var target))
                {
                    remap[obj] = target;
                }
            }
        }

        private static IEnumerable<Object> InstanceObjects(GameObject root)
        {
            foreach (var transform in root.GetComponentsInChildren<Transform>(true))
            {
                yield return transform.gameObject;
                foreach (var component in transform.GetComponents<Component>())
                {
                    if (component != null)
                    {
                        yield return component;
                    }
                }
            }
        }

        private static void CopyGameObject(GameObject fresh, GameObject existing,
            Dictionary<Object, Object> remap, List<Object> toDestroy)
        {
            CopySerialized(fresh, existing, remap);

            foreach (var component in fresh.GetComponents<Component>())
            {
                if (component == null)
                {
                    continue;
                }
                if (remap.TryGetValue(component, out var target))
                {
                    CopySerialized(component, target, remap);
                }
                else
                {
                    var added = existing.AddComponent(component.GetType());
                    remap[component] = added;
                    CopySerialized(component, added, remap);
                }
            }

            // Дети: сопоставленные остаются, новые переезжают из свежей сцены, порядок как в рецепте.
            var ordered = new List<Transform>();
            foreach (var child in Children(fresh.transform))
            {
                ordered.Add(((GameObject)remap[child]).transform);
            }
            foreach (var child in ordered)
            {
                if (child.parent != existing.transform)
                {
                    child.SetParent(existing.transform, false);
                }
            }
            for (int i = 0; i < ordered.Count; i++)
            {
                ordered[i].SetSiblingIndex(i);
            }
        }

        private static void CopyPrefabInstance(GameObject fresh, GameObject existing, Dictionary<Object, Object> remap)
        {
            // Снимаем все ручные переопределения (значения, добавленные и удалённые объекты и компоненты),
            // затем ставим переопределения свежего экземпляра.
            if (PrefabUtility.GetAddedGameObjects(fresh).Count > 0 || PrefabUtility.GetAddedComponents(fresh).Count > 0 ||
                PrefabUtility.GetRemovedComponents(fresh).Count > 0 || PrefabUtility.GetRemovedGameObjects(fresh).Count > 0)
            {
                throw new NotSupportedException(
                    $"SceneBuild: экземпляр '{fresh.name}' с добавленными или удалёнными объектами не поддерживается; " +
                    "сделайте отдельный префаб");
            }
            // Правки рецепта, сделанные через API после InstantiatePrefab, попадают в переопределения
            // только после записи; без неё GetPropertyModifications вернёт устаревший список.
            foreach (var obj in InstanceObjects(fresh))
            {
                PrefabUtility.RecordPrefabInstancePropertyModifications(obj);
            }
            PrefabUtility.RevertPrefabInstance(existing, InteractionMode.AutomatedAction);
            var modifications = PrefabUtility.GetPropertyModifications(fresh) ?? Array.Empty<PropertyModification>();
            foreach (var modification in modifications)
            {
                if (modification.objectReference != null &&
                    remap.TryGetValue(modification.objectReference, out var target))
                {
                    modification.objectReference = target;
                }
            }
            PrefabUtility.SetPropertyModifications(existing, modifications);
        }

        private static void CopySerialized(Object source, Object target, Dictionary<Object, Object> remap)
        {
            using var from = new SerializedObject(source);
            using var to = new SerializedObject(target);
            var it = from.GetIterator();
            bool enter = true;
            while (it.Next(enter))
            {
                enter = false;
                if (!SkippedProperties.Contains(it.name))
                {
                    to.CopyFromSerializedProperty(it);
                }
            }
            to.ApplyModifiedPropertiesWithoutUndo();
            RemapReferences(to, remap);
        }

        private static void RemapSubtree(GameObject root, Dictionary<Object, Object> remap)
        {
            foreach (var transform in root.GetComponentsInChildren<Transform>(true))
            {
                foreach (var component in transform.GetComponents<Component>())
                {
                    if (component != null && !(component is Transform))
                    {
                        using var serialized = new SerializedObject(component);
                        RemapReferences(serialized, remap);
                    }
                }
            }
        }

        private static void RemapReferences(SerializedObject target, Dictionary<Object, Object> remap)
        {
            var it = target.GetIterator();
            bool changed = false;
            while (it.Next(true))
            {
                if (it.propertyType != SerializedPropertyType.ObjectReference || SkippedProperties.Contains(it.name))
                {
                    continue;
                }
                var value = it.objectReferenceValue;
                if (value != null && remap.TryGetValue(value, out var mapped) && mapped != value)
                {
                    it.objectReferenceValue = mapped;
                    changed = true;
                }
            }
            if (changed)
            {
                target.ApplyModifiedPropertiesWithoutUndo();
            }
        }

        /// <summary>RenderSettings, LightmapSettings, NavMeshSettings и OcclusionCullingSettings берутся из свежей сцены.</summary>
        private static void CopySceneSettings(Scene fresh, Scene existing)
        {
            var active = SceneManager.GetActiveScene();
            var getters = new Func<Object>[]
            {
                () => Invoke(typeof(RenderSettings), "GetRenderSettings"),
                () => Invoke(EditorType("UnityEditor.LightmapEditorSettings"), "GetLightmapSettings"),
                () => Invoke(EditorType("UnityEditor.AI.NavMeshBuilder"), "get_navMeshSettingsObject"),
                GetOcclusionCullingSettings,
            };
            foreach (var getter in getters)
            {
                SceneManager.SetActiveScene(fresh);
                var source = getter();
                SceneManager.SetActiveScene(existing);
                var target = getter();
                if (source == null || target == null || source == target)
                {
                    throw new InvalidOperationException("SceneBuild: не удалось получить настройки сцены");
                }
                CopySerialized(source, target, new Dictionary<Object, Object>());
            }
            SceneManager.SetActiveScene(active.IsValid() ? active : existing);
        }

        // Объект настроек occlusion culling активной сцены. Тип и метод ищем по имени: публичного API нет.
        private static Object GetOcclusionCullingSettings()
        {
            const BindingFlags flags = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
            var assemblies = new[] { typeof(Editor).Assembly, typeof(RenderSettings).Assembly };
            foreach (var assembly in assemblies)
            {
                foreach (var typeName in new[] { "UnityEngine.OcclusionCullingSettings", "UnityEditor.OcclusionCullingSettings", "UnityEditor.StaticOcclusionCulling" })
                {
                    var type = assembly.GetType(typeName, false);
                    if (type == null)
                    {
                        continue;
                    }
                    foreach (var name in new[] { "GetOcclusionCullingSettings", "GetSettings", "get_occlusionCullingSettings" })
                    {
                        var info = type.GetMethod(name, flags, null, Type.EmptyTypes, null);
                        if (info != null && typeof(Object).IsAssignableFrom(info.ReturnType))
                        {
                            return info.Invoke(null, null) as Object;
                        }
                    }
                }
            }
            throw new MissingMethodException("SceneBuild: не найден доступ к OcclusionCullingSettings");
        }

        // Типы ищем по имени: часть их членов помечена устаревшей, а CS0618 у нас считается ошибкой.
        private static Type EditorType(string fullName)
        {
            return typeof(Editor).Assembly.GetType(fullName, true);
        }

        private static Object Invoke(Type type, string method)
        {
            var info = type.GetMethod(method, BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
            if (info == null)
            {
                throw new MissingMethodException(type.FullName, method);
            }
            return info.Invoke(null, null) as Object;
        }
    }
}
