using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;
using Xunit;

namespace Sim.Core.Tests;

public class VoteEventCatalogContentTests
{
    // R25 / RA-9 / ZR-15: first matching category wins; the catch-all is last.
    private static readonly (string Id, VoteCategory Category)[] Expected =
    {
        ("stage_transition", VoteCategory.StageTransition),
        ("irreversible_fork", VoteCategory.IrreversibleFork),
        ("group_ending", VoteCategory.GroupEnding),
        ("abandon_run", VoteCategory.AbandonRun),
        ("irreversible_shared_action", VoteCategory.IrreversibleSharedAction),
    };

    private static JsonNode ReadCatalog() => JsonNode.Parse(File.ReadAllText(
        Path.Combine(RepoPaths.Content, "sim", "vote.events.json")))!;

    [Fact]
    public void ProductionCatalog_MatchesR25AndVoteCategoryPriority()
    {
        Assert.Equal(Expected.Select(entry => entry.Category), Enum.GetValues<VoteCategory>());
        Assert.Empty(Validate(ReadCatalog()));
    }

    [Theory]
    [InlineData("duplicate", "duplicate ID")]
    [InlineData("missing", "expected exactly five events")]
    [InlineData("unknown", "unknown ID")]
    [InlineData("reordered", "priority mismatch")]
    [InlineData("sleep", "unknown ID")]
    public void CorruptedProductionCopy_FailsContract(string fault, string diagnostic)
    {
        var catalog = ReadCatalog();
        var events = catalog["vote"]!["events"]!.AsArray();
        switch (fault)
        {
            case "duplicate":
                events[1]!["id"] = events[0]!["id"]!.GetValue<string>();
                break;
            case "missing":
                events.RemoveAt(2);
                break;
            case "unknown":
                events[2]!["id"] = "unknown_event";
                break;
            case "reordered":
                var first = events[0]!.DeepClone();
                events[0] = events[4]!.DeepClone();
                events[4] = first;
                break;
            case "sleep":
                events.Add(new JsonObject { ["id"] = "sleep" });
                break;
        }

        Assert.Contains(Validate(catalog), error => error.Contains(diagnostic, StringComparison.Ordinal));
        Assert.Empty(Validate(ReadCatalog()));
    }

    private static List<string> Validate(JsonNode catalog)
    {
        var errors = new List<string>();
        var events = catalog["vote"]?["events"]?.AsArray();
        if (events == null)
        {
            errors.Add("missing vote.events array");
            return errors;
        }

        if (events.Count != Expected.Length) errors.Add("expected exactly five events");
        var seen = new HashSet<string>(StringComparer.Ordinal);
        for (int index = 0; index < events.Count; index++)
        {
            string id = events[index]?["id"]?.GetValue<string>() ?? string.Empty;
            if (!seen.Add(id)) errors.Add($"duplicate ID: {id}");
            int priority = Array.FindIndex(Expected, entry => entry.Id == id);
            if (priority < 0) errors.Add($"unknown ID: {id}");
            else if (index != (int)Expected[priority].Category)
                errors.Add($"priority mismatch at {index}: {id}");
        }

        foreach (var entry in Expected)
            if (!seen.Contains(entry.Id)) errors.Add($"missing ID: {entry.Id}");
        return errors;
    }
}
