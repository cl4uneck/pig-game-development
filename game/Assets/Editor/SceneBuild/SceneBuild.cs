using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Pig.SceneBuild;
using UnityEditor;
using UnityEditor.SceneManagement;

/// <summary>
/// Точка входа сборщика сцен (роадмап 1.6b, задача C2).
/// Сцены и префабы создаются только кодом рецептов <see cref="ISceneRecipe"/>; YAML руками не правим.
/// Каждая сборка пишет сцену с нуля, поэтому ручная правка сцены исчезает после пересборки,
/// а повторная сборка без изменений рецептов даёт нулевой git diff.
///
/// Вызов: <c>unity command script eval 'return SceneBuild.BuildAll();' --project-path &lt;абс&gt;/game --format json</c>
/// или меню <c>Pig/Scene Build/Build All</c>.
/// </summary>
public static class SceneBuild
{
    /// <summary>Собирает все рецепты проекта и возвращает отчёт: рецепт, путь, sha256 каждого записанного ассета.</summary>
    public static string BuildAll()
    {
        return Build(DiscoverRecipes());
    }

    /// <summary>Собирает один рецепт по имени (<see cref="ISceneRecipe.Name"/>).</summary>
    public static string BuildOne(string recipeName)
    {
        var recipe = DiscoverRecipes().FirstOrDefault(r => r.Name == recipeName);
        if (recipe == null)
        {
            throw new ArgumentException($"SceneBuild: рецепт '{recipeName}' не найден");
        }
        return Build(new[] { recipe });
    }

    /// <summary>Имена найденных рецептов в порядке сборки.</summary>
    public static string ListRecipes()
    {
        return string.Join("\n", DiscoverRecipes().Select(r => r.Name));
    }

    [MenuItem("Pig/Scene Build/Build All")]
    private static void BuildAllMenu()
    {
        UnityEngine.Debug.Log(BuildAll());
    }

    /// <summary>
    /// Рецепты находятся через TypeCache и сортируются по имени: новая дорожка добавляет свой файл-рецепт
    /// и не трогает общий список (П9: одна дорожка на сцену).
    /// </summary>
    internal static List<ISceneRecipe> DiscoverRecipes()
    {
        var recipes = new List<ISceneRecipe>();
        foreach (var type in TypeCache.GetTypesDerivedFrom<ISceneRecipe>())
        {
            if (type.IsAbstract || type.IsInterface || type.GetConstructor(Type.EmptyTypes) == null)
            {
                continue;
            }
            recipes.Add((ISceneRecipe)Activator.CreateInstance(type));
        }
        recipes.Sort((a, b) => string.CompareOrdinal(a.Name, b.Name));
        for (int i = 1; i < recipes.Count; i++)
        {
            if (recipes[i].Name == recipes[i - 1].Name)
            {
                throw new InvalidOperationException($"SceneBuild: два рецепта с именем '{recipes[i].Name}'");
            }
        }
        return recipes;
    }

    private static string Build(IReadOnlyList<ISceneRecipe> recipes)
    {
        if (EditorApplication.isPlayingOrWillChangePlaymode)
        {
            throw new InvalidOperationException("SceneBuild: выйдите из Play Mode перед сборкой");
        }

        // Несохранённые правки в открытых сценах не теряем и не спрашиваем про них модальным окном
        // (в batchmode такое окно блокирует редактор): просто отказываемся собирать.
        var setup = EditorSceneManager.GetSceneManagerSetup();
        for (int i = 0; i < EditorSceneManager.sceneCount; i++)
        {
            var open = EditorSceneManager.GetSceneAt(i);
            if (open.isDirty)
            {
                throw new InvalidOperationException(
                    $"SceneBuild: в открытой сцене '{open.path}' есть несохранённые изменения; сохраните или закройте её");
            }
        }

        // Файлы могли поменяться на диске мимо редактора (git checkout, ручная правка YAML):
        // сборщик должен видеть текущее содержимое, а не кэш импорта.
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);

        var report = new StringBuilder();
        var written = new List<string>();
        try
        {
            foreach (var recipe in recipes)
            {
                var context = new SceneBuildContext(recipe.Name);
                recipe.Build(context);
                written.AddRange(context.Written);
            }
            AssetDatabase.SaveAssets();
        }
        finally
        {
            RestoreSetup(setup);
        }

        report.Append("SceneBuild: ").Append(recipes.Count).Append(" recipe(s), ")
            .Append(written.Count).Append(" asset(s)");
        foreach (var line in written)
        {
            report.Append('\n').Append(line);
        }
        return report.ToString();
    }

    private static void RestoreSetup(SceneSetup[] setup)
    {
        var saved = setup.Where(s => !string.IsNullOrEmpty(s.path)).ToArray();
        if (saved.Length > 0)
        {
            if (!saved.Any(s => s.isActive))
            {
                saved[0].isActive = true;
            }
            EditorSceneManager.RestoreSceneManagerSetup(saved);
        }
        else
        {
            EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        }
    }
}
