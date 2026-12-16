using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Xunit;

namespace Sim.Core.Tests;

// B11 (killtest-spec §7): the run score tag must equal the R29 formula for both M3 breeds
// (breed.large_white, breed.pot_bellied) and both Stage-1 outcomes (escape, death) with
// generation_mult = trait_mult = 1.0. The breed is read from the loaded breeds.json record
// (breed-preset.md, Q3 p. 3, variant (a): scoreMult 1.0 for both). Q10: this checks formula
// accuracy only, not early-escape balance.
public class B11BreedScoreTagTests
{
    private const int Stage1 = 1;
    private const double GenerationMult = 1.0;
    private const double TraitMult = 1.0;

    private static byte[] BreedsJson() =>
        File.ReadAllBytes(Path.Combine(RepoPaths.Content, "data", "breeds.json"));

    private static JsonElement BreedRecord(byte[] breedsJson, string id) =>
        JsonSerializer.Deserialize<JsonElement>(breedsJson)
            .GetProperty("items")
            .EnumerateArray()
            .Single(b => b.GetProperty("id").GetString() == id);

    private static string BreedId(JsonElement breed) => breed.GetProperty("id").GetString()!;

    private static string BreedSizeClass(JsonElement breed) => breed.GetProperty("sizeClass").GetString()!;

    private static double BreedScoreMult(JsonElement breed) =>
        (double)breed.GetProperty("scoreMult").GetDecimal();

    // The wiring under test: breed_mult is taken from the loaded breeds.json record,
    // generation_mult and trait_mult stay at the R29 neutral value 1.0.
    private static RunScoreBreakdown TagFromRecord(RunScoringCalculator calculator, JsonElement breed, RunOutcome outcome) =>
        calculator.CalculateScore(outcome, Stage1, BreedScoreMult(breed), GenerationMult, TraitMult);

    private static void AssertTagMatchesR29(JsonElement breed, RunOutcome outcome, RunScoreBreakdown tag)
    {
        // Independent R29 expectation (breed-preset.md Q3 p. 3):
        // escape: (140 + 25 * (stage - 1) + 100 * 0) * stageMult * 1.0 * M
        // death:   140 * stageMult * 0.45 * M
        double breedMult = BreedScoreMult(breed);
        double stageClearBonus = outcome == RunOutcome.Escape ? 25.0 * (Stage1 - 1) : 0.0;
        double fullPathBonus = outcome == RunOutcome.Escape && Stage1 == RunScoringCalculator.MaxStage ? 100.0 : 0.0;
        double outcomeFactor = outcome == RunOutcome.Escape ? 1.0 : 0.45;
        double expectedRaw = (140.0 + stageClearBonus + fullPathBonus) * 1.0 * outcomeFactor * breedMult;
        int expectedRounded = (int)Math.Round(expectedRaw, MidpointRounding.AwayFromZero);

        Assert.Equal(BreedId(breed), breed.GetProperty("id").GetString());
        Assert.Equal(expectedRaw, tag.RawScore, precision: 6);
        Assert.Equal(expectedRounded, tag.RoundedScore);
        Assert.Equal(outcome, tag.Outcome);
        Assert.Equal(Stage1, tag.Stage);
        Assert.Equal(140.0, tag.BaseScore, precision: 6);
        Assert.Equal(stageClearBonus, tag.StageClearBonus, precision: 6);
        Assert.Equal(fullPathBonus, tag.FullPathBonus, precision: 6);
        Assert.Equal(1.0, tag.StageMultiplier, precision: 6);
        Assert.Equal(outcomeFactor, tag.OutcomeFactor, precision: 6);
        Assert.Equal(breedMult, tag.BreedMultiplier, precision: 6);
        Assert.Equal(GenerationMult, tag.GenerationMultiplier, precision: 6);
        Assert.Equal(TraitMult, tag.TraitMultiplier, precision: 6);
        Assert.Equal(breedMult * GenerationMult * TraitMult, tag.TotalPlayerMultiplier, precision: 6);
    }

    [Theory]
    [InlineData("breed.large_white", "large", RunOutcome.Escape, 140.0, 140)]
    [InlineData("breed.large_white", "large", RunOutcome.Death, 63.0, 63)]
    [InlineData("breed.pot_bellied", "small", RunOutcome.Escape, 140.0, 140)]
    [InlineData("breed.pot_bellied", "small", RunOutcome.Death, 63.0, 63)]
    public void Stage1Tag_MatchesR29ForBothM3BreedsAndBothOutcomes(
        string id,
        string sizeClass,
        RunOutcome outcome,
        double expectedRaw,
        int expectedRounded)
    {
        var calculator = new RunScoringCalculator();
        JsonElement breed = BreedRecord(BreedsJson(), id);

        Assert.Equal(id, BreedId(breed));
        Assert.Equal(sizeClass, BreedSizeClass(breed));
        Assert.Equal(1.0, BreedScoreMult(breed), precision: 6);

        RunScoreBreakdown tag = TagFromRecord(calculator, breed, outcome);
        AssertTagMatchesR29(breed, outcome, tag);

        Assert.Equal(expectedRaw, tag.RawScore, precision: 6);
        Assert.Equal(expectedRounded, tag.RoundedScore);
    }

    [Fact]
    public void Stage1Tag_IsDeterministicAcrossRepeatedCalls()
    {
        var calculator = new RunScoringCalculator();
        JsonElement breed = BreedRecord(BreedsJson(), "breed.pot_bellied");

        Assert.Equal(
            TagFromRecord(calculator, breed, RunOutcome.Escape),
            TagFromRecord(calculator, breed, RunOutcome.Escape));
        Assert.Equal(
            TagFromRecord(calculator, breed, RunOutcome.Death),
            TagFromRecord(calculator, breed, RunOutcome.Death));
    }

    // Negative control: with only pot_bellied scoreMult changed to 2.0 in a copy of the test
    // data, that breed's tags move to 280 / 126 while large_white stays at 140 / 63 — and a
    // constant 1.0 instead of the record scoreMult would produce the unmodified tag, which
    // the divergence assertion below catches.
    [Fact]
    public void NegativeControl_ModifiedScoreMultInDataCopy_IsReflectedAndCaught()
    {
        byte[] modified = CopyWithScoreMult(BreedsJson(), "breed.pot_bellied", 2.0m);
        var calculator = new RunScoringCalculator();

        JsonElement potBellied = BreedRecord(modified, "breed.pot_bellied");
        JsonElement largeWhite = BreedRecord(modified, "breed.large_white");

        Assert.Equal(2.0, BreedScoreMult(potBellied), precision: 6);
        Assert.Equal(280.0, TagFromRecord(calculator, potBellied, RunOutcome.Escape).RawScore, precision: 6);
        Assert.Equal(280, TagFromRecord(calculator, potBellied, RunOutcome.Escape).RoundedScore);
        Assert.Equal(126.0, TagFromRecord(calculator, potBellied, RunOutcome.Death).RawScore, precision: 6);
        Assert.Equal(126, TagFromRecord(calculator, potBellied, RunOutcome.Death).RoundedScore);
        Assert.Equal(140.0, TagFromRecord(calculator, largeWhite, RunOutcome.Escape).RawScore, precision: 6);
        Assert.Equal(63.0, TagFromRecord(calculator, largeWhite, RunOutcome.Death).RawScore, precision: 6);

        // A wiring that feeds a constant instead of the record scoreMult would give the
        // unmodified 140 / 63 tag for the modified breed: the tags must diverge.
        RunScoreBreakdown constantWiredEscape = calculator.CalculateScore(
            RunOutcome.Escape, Stage1, 1.0, GenerationMult, TraitMult);
        Assert.Equal(140.0, constantWiredEscape.RawScore, precision: 6);
        Assert.NotEqual(
            TagFromRecord(calculator, potBellied, RunOutcome.Escape).RawScore,
            constantWiredEscape.RawScore);
    }

    private static byte[] CopyWithScoreMult(byte[] breedsJson, string id, decimal scoreMult)
    {
        JsonNode root = JsonNode.Parse(Encoding.UTF8.GetString(breedsJson))!;
        foreach (JsonNode? item in root["items"]!.AsArray())
        {
            if (item!["id"]!.GetValue<string>() == id)
            {
                item["scoreMult"] = scoreMult;
            }
        }
        return JsonSerializer.SerializeToUtf8Bytes(root);
    }
}
