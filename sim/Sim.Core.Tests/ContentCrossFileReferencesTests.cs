using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class ContentCrossFileReferencesTests
{
    private const string Schema = """
        {
          "$schema": "https://json-schema.org/draft/2020-12/schema",
          "type": "object",
          "required": ["$schema", "items"],
          "properties": {
            "$schema": { "const": "../schemas/references.schema.json" },
            "items": {
              "type": "array",
              "minItems": 1,
              "items": {
                "type": "object",
                "required": ["id"],
                "properties": {
                  "id": { "type": "string" },
                  "nameKey": { "type": "string" },
                  "breedIds": { "$ref": "#/$defs/idList" },
                  "eventIds": { "$ref": "#/$defs/idList" },
                  "moduleIds": { "$ref": "#/$defs/idList" },
                  "text": {
                    "type": "object",
                    "required": ["nameKey"],
                    "properties": { "nameKey": { "type": "string" } }
                  }
                }
              }
            }
          },
          "$defs": {
            "idList": { "type": "array", "items": { "type": "string" } }
          }
        }
        """;

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void CrossFileReferences_ResolveInEitherPathOrder(bool descending)
    {
        var files = CreateFiles().OrderBy(file => file.Path, StringComparer.Ordinal);
        var input = descending ? files.Reverse() : files;

        Assert.Empty(Validate(input.ToArray()));
    }

    [Fact]
    public void MissingIdInArray_ReportsDataFileAndProperty()
    {
        var errors = Validate(CreateFiles(moduleBreedId: "breed.mangalitsa"));

        Assert.Equal(
            "data/modules.json#/items/0/breedIds: reference to missing id 'breed.mangalitsa'",
            Assert.Single(errors));
    }

    [Fact]
    public void MissingNestedLocKey_ReportsDataFileAndProperty()
    {
        var errors = Validate(CreateFiles(eventNameKey: "event.ration_mix.nam"));

        Assert.Equal(
            "data/events.json#/items/0/text/nameKey: missing loc key 'event.ration_mix.nam' in loc/strings.csv",
            Assert.Single(errors));
    }

    private static ContentValidator.DataFile[] CreateFiles(
        string moduleBreedId = "breed.mangalica", string eventNameKey = "event.ration_mix.name") =>
        // Compact forms of the cross-file examples in issue #441.
        new ContentValidator.DataFile[]
        {
            new("data/modules.json", $$"""
                {
                  "$schema": "../schemas/references.schema.json",
                  "items": [{
                    "id": "module.gate_probe",
                    "nameKey": "module.gate_probe.name",
                    "breedIds": ["breed.landrace", "{{moduleBreedId}}"],
                    "eventIds": ["event.ration_mix"]
                  }]
                }
                """),
            new("data/events.json", $$"""
                {
                  "$schema": "../schemas/references.schema.json",
                  "items": [{
                    "id": "event.ration_mix",
                    "moduleIds": ["module.gate_probe"],
                    "text": { "nameKey": "{{eventNameKey}}" }
                  }]
                }
                """),
            new("data/breeds.json", """
                {
                  "$schema": "../schemas/references.schema.json",
                  "items": [{ "id": "breed.landrace" }, { "id": "breed.mangalica" }]
                }
                """),
        };

    private static List<string> Validate(IReadOnlyList<ContentValidator.DataFile> files) =>
        new ContentValidator(
            new Dictionary<string, string> { ["schemas/references.schema.json"] = Schema },
            files,
            new[] { "module.gate_probe.name", "event.ration_mix.name" }).Validate();
}
