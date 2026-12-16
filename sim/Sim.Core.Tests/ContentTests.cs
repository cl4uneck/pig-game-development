using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Xunit;

namespace Sim.Core.Tests;

public class ContentTests
{
    private static string BreedSchema => File.ReadAllText(Path.Combine(RepoPaths.Content, "schemas", "breed.schema.json"));

    private static List<string> Run(string dataJson, params string[] locKeys) =>
        new ContentValidator(
            new Dictionary<string, string> { ["schemas/breed.schema.json"] = BreedSchema },
            new[] { new ContentValidator.DataFile("data/test.json", dataJson) },
            locKeys).Validate();

    private static string Breed(string id, string extra = "", string permissionTags = "[]") =>
        "{\"id\":\"" + id + "\",\"nameKey\":\"n.k\",\"sizeClass\":\"small\"," +
        "\"baseStats\":{\"speed\":1,\"stamina\":1,\"strength\":1,\"stealth\":1},\"permissionTags\":" + permissionTags +
        ",\"scoreMult\":1" + extra + "}";

    private static string File_(params string[] items) =>
        "{\"$schema\":\"../schemas/breed.schema.json\",\"items\":[" + string.Join(",", items) + "]}";

    [Fact]
    public void RepoContent_IsValid()
    {
        var validator = ContentValidator.FromDirectory(RepoPaths.Content);
        Assert.NotEmpty(validator.Data);
        var errors = validator.Validate();
        Assert.True(errors.Count == 0, "Content errors:\n" + string.Join("\n", errors));

        foreach (var file in validator.Data)
        {
            using var doc = JsonDocument.Parse(file.Json);
            AssertNoGoreLevel(doc.RootElement, file.Path + "#");
        }
    }

    private static void AssertNoGoreLevel(JsonElement element, string path)
    {
        if (element.ValueKind == JsonValueKind.Object)
        {
            foreach (var property in element.EnumerateObject())
            {
                string propertyPath = $"{path}/{property.Name}";
                Assert.False(property.Name == "gore_level", $"{propertyPath} is outside the v1 content contract");
                AssertNoGoreLevel(property.Value, propertyPath);
            }
        }
        else if (element.ValueKind == JsonValueKind.Array)
        {
            int index = 0;
            foreach (var item in element.EnumerateArray())
            {
                AssertNoGoreLevel(item, $"{path}/{index++}");
            }
        }
    }

    [Fact]
    public void PassageTagRegistry_MatchesAdr004()
    {
        string[] expected =
        {
            "tag.passage.crowd",
            "tag.passage.electric_fence",
            "tag.passage.high_threshold",
            "tag.passage.latch",
            "tag.passage.narrow_gap",
            "tag.passage.soft_ground",
        };

        using var schema = JsonDocument.Parse(BreedSchema);
        var actual = schema.RootElement.GetProperty("$defs").GetProperty("passageTagId").GetProperty("enum")
            .EnumerateArray().Select(tag => tag.GetString()!).OrderBy(tag => tag, StringComparer.Ordinal).ToArray();
        Assert.Equal(expected, actual);
        Assert.All(expected, tag => Assert.Matches(ContentValidator.IdPattern, tag));
        Assert.Empty(Run(File_(Breed("breed.a", permissionTags: JsonSerializer.Serialize(expected))), "n.k"));
    }

    [Theory]
    [InlineData("tag.passage.gap_medium")]
    [InlineData("unknown_tag")]
    public void UnregisteredPassageTag_Fails(string tag)
    {
        string tags = JsonSerializer.Serialize(new[] { tag });
        var errors = Run(File_(Breed("breed.a", permissionTags: tags)), "n.k");
        Assert.Contains(errors, error => error.Contains("/permissionTags/0: enum:"));
    }

    [Fact]
    public void ContentVersion_IsStableUntilBreedContentChanges()
    {
        const string breedsPath = "data/breeds.json";
        var files = Directory.EnumerateFiles(RepoPaths.Content, "*", SearchOption.AllDirectories)
            .ToDictionary(path => ContentVersion.NormalizePath(Path.GetRelativePath(RepoPaths.Content, path)), File.ReadAllBytes);

        string repoVersion = ContentVersion.Compute(files);
        Assert.Equal(repoVersion, ContentVersion.Compute(files.AsEnumerable().Reverse()));

        // Serialize both variants the same way to isolate a change to one gameplay value.
        var breeds = JsonNode.Parse(ContentVersion.Canonicalize(files[breedsPath]))!;
        files[breedsPath] = Encoding.UTF8.GetBytes(breeds.ToJsonString());
        string version = ContentVersion.Compute(files);
        var firstBreed = breeds["items"]![0]!;
        firstBreed["scoreMult"] = firstBreed["scoreMult"]!.GetValue<double>() == 1.5 ? 2.0 : 1.5;
        files[breedsPath] = Encoding.UTF8.GetBytes(breeds.ToJsonString());
        Assert.NotEqual(version, ContentVersion.Compute(files));
    }

    [Fact]
    public void ValidSample_Passes() => Assert.Empty(Run(File_(Breed("breed.a"), Breed("breed.b")), "n.k"));

    [Fact]
    public void SchemaViolation_Fails()
    {
        var errors = Run(File_(Breed("breed.a", ",\"sizeClass2\":1")), "n.k");
        Assert.Contains(errors, e => e.Contains("additionalProperties") || e.Contains("sizeClass2"));
    }

    [Fact]
    public void MissingSchemaReference_Fails() =>
        Assert.Contains(Run("{\"items\":[]}"), e => e.Contains("$schema"));

    [Theory]
    [InlineData("Breed.Upper")]
    [InlineData("breed")]
    [InlineData("breed.with-dash")]
    public void BadIdFormat_Fails(string id) =>
        Assert.Contains(Run(File_(Breed(id)), "n.k"), e => e.Contains("does not match"));

    [Fact]
    public void DuplicateId_Fails() =>
        Assert.Contains(Run(File_(Breed("breed.a"), Breed("breed.a")), "n.k"), e => e.Contains("duplicate id 'breed.a'"));

    [Fact]
    public void DanglingIdReference_Fails() =>
        Assert.Contains(Run(File_(Breed("breed.a", ",\"skillTreeId\":\"skilltree.missing\"")), "n.k"),
            e => e.Contains("missing id 'skilltree.missing'"));

    [Fact]
    public void NestedReferences_AreChecked()
    {
        var errors = Run(File_(Breed("breed.a", ",\"extra\":{\"drops\":[{\"itemId\":\"item.nope\",\"labelKey\":\"no.such.key\"}]}")), "n.k");
        Assert.Contains(errors, e => e.Contains("missing id 'item.nope'") && e.Contains("/extra/drops/0/itemId"));
        Assert.Contains(errors, e => e.Contains("missing loc key 'no.such.key'"));
    }

    [Fact]
    public void DuplicateLocKey_Fails() =>
        Assert.Contains(Run(File_(Breed("breed.a")), "n.k", "n.k"), e => e.Contains("duplicate key 'n.k'"));

    [Theory]
    [InlineData("data/breeds.json", "../schemas/x.schema.json", "schemas/x.schema.json")]
    [InlineData("data/levels/rooms.json", "../../schemas/x.schema.json", "schemas/x.schema.json")]
    [InlineData("data/levels/rooms.json", "../schemas/x.schema.json", "data/schemas/x.schema.json")]
    public void SchemaReference_ResolvesRelativeToTheDataFile(string file, string reference, string expected) =>
        Assert.Equal(expected, ContentValidator.ResolveRelative(file, reference));

    [Fact]
    public void Subfolders_AreValidated_AndStrayFilesFail()
    {
        string root = Path.Combine(Path.GetTempPath(), "pig-content-" + System.Guid.NewGuid().ToString("N"));
        try
        {
            Directory.CreateDirectory(Path.Combine(root, "schemas"));
            Directory.CreateDirectory(Path.Combine(root, "data", "levels"));
            Directory.CreateDirectory(Path.Combine(root, "loc"));
            File.WriteAllText(Path.Combine(root, "schemas", "breed.schema.json"), BreedSchema);
            File.WriteAllText(Path.Combine(root, "loc", "strings.csv"), "key,context,en,ru,ru_few,ru_many\nn.k,,a,b,,\n");
            File.WriteAllText(Path.Combine(root, "data", "levels", "rooms.json"),
                "{\"$schema\":\"../../schemas/breed.schema.json\",\"items\":[" + Breed("BAD ID") + "]}");
            File.WriteAllText(Path.Combine(root, "data", "levels", "extra.JSON"), "{}");
            File.WriteAllText(Path.Combine(root, "data", "notes.txt"), "x");

            var errors = ContentValidator.FromDirectory(root).Validate();
            Assert.Contains(errors, e => e.StartsWith("data/levels/rooms.json") && e.Contains("'BAD ID' does not match"));
            Assert.Contains(errors, e => e.StartsWith("data/levels/extra.JSON: only .json"));
            Assert.Contains(errors, e => e.StartsWith("data/notes.txt: only .json"));
        }
        finally
        {
            Directory.Delete(root, true);
        }
    }

    [Fact]
    public void MissingLocKey_Fails() =>
        Assert.Contains(Run(File_(Breed("breed.a"))), e => e.Contains("missing loc key 'n.k'"));
}
