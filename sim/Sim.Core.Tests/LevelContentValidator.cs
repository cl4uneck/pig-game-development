using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json;

namespace Sim.Core.Tests;

/// <summary>Checks relationships that the v1 level schemas cannot express.</summary>
internal sealed class LevelContentValidator
{
    private readonly List<(string Path, JsonElement Module)> _modules = new();
    private readonly List<(string Path, JsonElement Layout)> _layouts = new();

    public void Add(string schemaPath, string path, JsonElement data)
    {
        if (schemaPath == "schemas/module.schema.json") _modules.Add((path, data));
        else _layouts.Add((path, data));
    }

    public void Validate(List<string> errors)
    {
        var catalog = new Dictionary<string, Dictionary<string, JsonElement>>(StringComparer.Ordinal);
        foreach (var (path, module) in _modules)
        {
            string id = String(module, "id");
            var sockets = Index(module.GetProperty("sockets"), "id", $"{path}#/sockets", errors);
            var variations = Index(module.GetProperty("variations"), "variationId", $"{path}#/variations", errors);
            if (!catalog.TryAdd(id, variations)) errors.Add($"{path}#/id: duplicate module '{id}'");

            foreach (var (variationId, variation) in variations)
            {
                ValidateVariation(variation, $"{path}#/variations/{variationId}", sockets, errors);
            }
        }

        foreach (var (path, layout) in _layouts)
        {
            ValidateLayout(layout, path, catalog, errors);
        }
    }

    private static void ValidateVariation(JsonElement variation, string path, Dictionary<string, JsonElement> sockets,
        List<string> errors)
    {
        var graph = variation.GetProperty("graph");
        var nodes = Index(graph.GetProperty("nodes"), "id", $"{path}/graph/nodes", errors);
        var edges = Index(graph.GetProperty("edges"), "id", $"{path}/graph/edges", errors);
        var points = Index(variation.GetProperty("keyPoints"), "id", $"{path}/keyPoints", errors);
        var guards = Index(variation.GetProperty("guardVisibility"), "guardId", $"{path}/guardVisibility", errors);
        var attached = new HashSet<string>(StringComparer.Ordinal);

        foreach (var (id, node) in nodes)
        {
            if (!node.TryGetProperty("socketId", out var socketId)) continue;
            string target = socketId.GetString()!;
            string location = $"{path}/graph/nodes/{id}";
            if (!sockets.TryGetValue(target, out var socket))
                errors.Add($"{location}/socketId: unknown socket '{target}'");
            else if (!attached.Add(target))
                errors.Add($"{location}/socketId: multiple graph nodes for socket '{target}'");
            else if (!JsonElement.DeepEquals(node.GetProperty("positionMm"), socket.GetProperty("positionMm")))
                errors.Add($"{location}/positionMm: differs from socket '{target}'");
        }

        foreach (string socket in sockets.Keys.Where(id => !attached.Contains(id)))
            errors.Add($"{path}/graph/nodes: missing graph node for socket '{socket}'");

        foreach (var (id, edge) in edges)
        {
            Require(nodes, String(edge, "from"), "node", $"{path}/graph/edges/{id}/from", errors);
            Require(nodes, String(edge, "to"), "node", $"{path}/graph/edges/{id}/to", errors);
        }

        foreach (var (id, point) in points)
            Require(nodes, String(point, "nodeId"), "node", $"{path}/keyPoints/{id}/nodeId", errors);

        foreach (var (id, guard) in guards)
        {
            string location = $"{path}/guardVisibility/{id}";
            if (!points.TryGetValue(id, out var point) || String(point, "type") != "guard_post")
                errors.Add($"{location}/guardId: unknown guard post '{id}'");
            foreach (var visible in guard.GetProperty("visiblePointIds").EnumerateArray())
                Require(points, visible.GetString()!, "key point", $"{location}/visiblePointIds", errors);
        }
    }

    private static void ValidateLayout(JsonElement layout, string path,
        Dictionary<string, Dictionary<string, JsonElement>> catalog, List<string> errors)
    {
        if (!ulong.TryParse(String(layout, "runSeed"), NumberStyles.None, CultureInfo.InvariantCulture, out _))
            errors.Add($"{path}#/runSeed: exceeds uint64");

        var slots = Index(layout.GetProperty("slots"), "slotId", $"{path}#/slots", errors);
        var conditions = Index(layout.GetProperty("conditions"), "id", $"{path}#/conditions", errors);
        foreach (var (id, slot) in slots)
        {
            string location = $"{path}#/slots/{id}";
            string moduleId = String(slot, "moduleId");
            string variationId = String(slot, "variationId");
            double rotation = slot.GetProperty("rotation").GetDouble();
            if (!catalog.TryGetValue(moduleId, out var variations))
                errors.Add($"{location}/moduleId: unknown module '{moduleId}'");
            else if (!variations.TryGetValue(variationId, out var variation))
                errors.Add($"{location}/variationId: unknown variation '{variationId}' in '{moduleId}'");
            else if (!variation.GetProperty("allowedRotations").EnumerateArray().Any(value => value.GetDouble() == rotation))
                errors.Add($"{location}/rotation: {rotation} is not allowed by '{moduleId}/{variationId}'");
        }

        foreach (var (id, condition) in conditions)
            Require(slots, String(condition.GetProperty("params"), "slotId"), "slot",
                $"{path}#/conditions/{id}/params/slotId", errors);
    }

    private static Dictionary<string, JsonElement> Index(JsonElement array, string key, string path, List<string> errors)
    {
        var indexed = new Dictionary<string, JsonElement>(StringComparer.Ordinal);
        int index = 0;
        foreach (var entry in array.EnumerateArray())
        {
            string id = String(entry, key);
            if (!indexed.TryAdd(id, entry)) errors.Add($"{path}/{index}/{key}: duplicate id '{id}'");
            index++;
        }
        return indexed;
    }

    private static void Require(Dictionary<string, JsonElement> index, string id, string kind, string path,
        List<string> errors)
    {
        if (!index.ContainsKey(id)) errors.Add($"{path}: unknown {kind} '{id}'");
    }

    private static string String(JsonElement value, string key) => value.GetProperty(key).GetString()!;
}
