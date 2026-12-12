using System;
using System.IO;

namespace Sim.Core.Tests;

internal static class RepoPaths
{
    /// <summary>Repo root: the nearest ancestor of the test binaries that holds sim/Sim.sln.</summary>
    public static string Root { get; } = FindRoot();

    public static string Content => Path.Combine(Root, "content");

    private static string FindRoot()
    {
        for (var dir = new DirectoryInfo(AppContext.BaseDirectory); dir != null; dir = dir.Parent)
        {
            if (File.Exists(Path.Combine(dir.FullName, "sim", "Sim.sln"))) return dir.FullName;
        }
        throw new InvalidOperationException("Repo root with sim/Sim.sln not found above " + AppContext.BaseDirectory);
    }
}
