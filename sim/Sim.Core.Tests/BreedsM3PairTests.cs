using System.IO;
using System.Linq;
using System.Text.Json;
using Xunit;

namespace Sim.Core.Tests;

// Q3 variant (a): M3 breeds of ZR-12 (large_white large, pot_bellied small), scoreMult 1.0 / 1.0.
public class BreedsM3PairTests
{
    private static JsonElement Load(string relative) =>
        JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(Path.Combine(RepoPaths.Content, relative)));

    private static JsonElement Breed(string id) =>
        Load("data/breeds.json").GetProperty("items").EnumerateArray().Single(b => b.GetProperty("id").GetString() == id);

    private static decimal Tunable(string relative) => Load("tunables/" + relative).GetProperty("value").GetDecimal();

    [Theory]
    [InlineData("breed.large_white", "large", "breed/large_white_capsule_width_m.json", 0.60)]
    [InlineData("breed.pot_bellied", "small", "breed/pot_bellied_capsule_width_m.json", 0.30)]
    public void Breed_LoadsWithSizeClassMatchingCapsuleR7(string id, string sizeClass, string capsule, double width)
    {
        var breed = Breed(id);
        Assert.Equal(sizeClass, breed.GetProperty("sizeClass").GetString());
        Assert.Equal((decimal)width, Tunable(capsule));
        Assert.Equal(id + ".name", breed.GetProperty("nameKey").GetString());
    }

    [Theory]
    [InlineData("breed.large_white", "scoring/breed_mult_large_white.json", "scoring.breed_mult.breed_large_white")]
    [InlineData("breed.pot_bellied", "scoring/breed_mult_pot_bellied.json", "scoring.breed_mult.breed_pot_bellied")]
    public void BreedMult_EqualsScoreMultOfEntry(string id, string tunable, string key)
    {
        Assert.Equal(1.0m, Breed(id).GetProperty("scoreMult").GetDecimal());
        Assert.Equal(Breed(id).GetProperty("scoreMult").GetDecimal(), Tunable(tunable));
        Assert.Equal(key, Load("tunables/" + tunable).GetProperty("key").GetString());
        Assert.Contains("Q3", Load("tunables/" + tunable).GetProperty("source").GetString());
    }

    [Fact]
    public void ExistingBreeds_AreKept()
    {
        var ids = Load("data/breeds.json").GetProperty("items").EnumerateArray().Select(b => b.GetProperty("id").GetString()).ToList();
        Assert.Contains("breed.landrace", ids);
        Assert.Contains("breed.mangalica", ids);
        Assert.Equal(ids.Count, ids.Distinct().Count());
    }

    [Fact]
    public void NameStrings_ExistInEnAndRu()
    {
        var lines = File.ReadAllLines(Path.Combine(RepoPaths.Content, "loc", "strings.csv"));
        foreach (var key in new[] { "breed.large_white.name", "breed.pot_bellied.name" })
        {
            var cols = lines.Single(l => l.StartsWith(key + ",")).Split(',');
            Assert.False(string.IsNullOrWhiteSpace(cols[2]));
            Assert.False(string.IsNullOrWhiteSpace(cols[3]));
        }
    }
}
