using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Sim.Core.Validator;
using Xunit;

namespace Sim.Core.Tests;

public class ValidatorAgreementTests
{
    private static readonly string HashA = new('a', 64);
    private static readonly string HashB = new('b', 64);

    private static ValidationPairInput Input(ulong seed, string sizeClass = "small", string? layoutHash = null) =>
        new(seed, layoutHash ?? $"layout_{seed:D4}", sizeClass, 1, "levelgen_v1", HashA, HashB, "stage.farm_1");

    private static SideExecutionResult Completed(ValidationPairInput input, ValidatorVerdict verdict) =>
        new(input, ValidatorExecutionStatus.Completed, 0, verdict);

    private static ValidationPairRecord MakePair(ulong seed, string sizeClass, ValidatorVerdict l1, ValidatorVerdict l2)
    {
        var input = Input(seed, sizeClass);
        return ValidatorAgreementEvaluator.ComparePair($"seed-{seed}-{sizeClass}", input,
            Completed(input, l1), Completed(input, l2));
    }

    [Fact]
    public void FailedExecutionCannotCountAsMatchingRejection()
    {
        var input = Input(0);
        var pair = ValidatorAgreementEvaluator.ComparePair("failed-run", input,
            Completed(input, ValidatorVerdict.Fail),
            new SideExecutionResult(input, ValidatorExecutionStatus.Completed, 1, ValidatorVerdict.Fail));
        Assert.Equal(AgreementComparison.NotComparable, pair.Comparison);
    }

    [Fact]
    public void SizeClassesMustShareOneLayoutPerSeed()
    {
        var other = Input(0, "large", "different");
        var large = ValidatorAgreementEvaluator.ComparePair("large", other,
            Completed(other, ValidatorVerdict.Pass), Completed(other, ValidatorVerdict.Pass));
        var small = MakePair(0, "small", ValidatorVerdict.Pass, ValidatorVerdict.Pass);
        var report = ValidatorAgreementEvaluator.EvaluateBatch("mixed", [0], ["small", "large"], [small, large], 1);
        Assert.Equal(BatchOutcome.Incomplete, report.Outcome);
    }

    [Fact]
    public void RecountCanVerifyActualSideInputsAndMissingInput()
    {
        var pair = ValidatorAgreementEvaluator.ComparePair("missing", Input(0),
            Completed(Input(0), ValidatorVerdict.Pass),
            new SideExecutionResult(null, ValidatorExecutionStatus.MissingReport, null, null));
        var report = ValidatorAgreementEvaluator.EvaluateBatch("missing", [0], ["small"], [pair], 1);
        Assert.Equal(BatchOutcome.Incomplete, report.Outcome);
        using var doc = JsonDocument.Parse(report.CanonicalBytes());
        var row = doc.RootElement.GetProperty("pairs")[0];
        Assert.True(row.GetProperty("L1").GetProperty("checksComplete").GetBoolean());
        Assert.Equal(Input(0).LayoutHash, row.GetProperty("L1").GetProperty("input").GetProperty("layoutHash").GetString());
        Assert.Equal(JsonValueKind.Null, row.GetProperty("L2").GetProperty("input").ValueKind);
        Assert.False(row.GetProperty("L2").GetProperty("checksComplete").GetBoolean());
    }

    [Fact]
    public void Boundary198Of200PassesAnd197Of200FailsWithoutRounding()
    {
        var seeds = Enumerable.Range(0, 200).Select(i => (ulong)i).ToArray();
        var sizes = new[] { "small" };

        var passingPairs = new List<ValidationPairRecord>();
        for (int i = 0; i < 190; i++) passingPairs.Add(MakePair((ulong)i, "small", ValidatorVerdict.Pass, ValidatorVerdict.Pass));
        for (int i = 190; i < 198; i++) passingPairs.Add(MakePair((ulong)i, "small", ValidatorVerdict.Fail, ValidatorVerdict.Fail));
        passingPairs.Add(MakePair(198, "small", ValidatorVerdict.Pass, ValidatorVerdict.Fail));
        passingPairs.Add(MakePair(199, "small", ValidatorVerdict.Fail, ValidatorVerdict.Pass));

        var passReport = ValidatorAgreementEvaluator.EvaluateBatch("b-198", seeds, sizes, passingPairs);
        Assert.Equal(BatchOutcome.Pass, passReport.Outcome);
        Assert.Equal(198, passReport.AgreedSeeds);
        Assert.Equal(2, passReport.DisagreedSeeds);
        Assert.Equal(0, passReport.IncompleteSeeds);
        Assert.Equal(190, passReport.PassPassCount);
        Assert.Equal(8, passReport.FailFailCount);
        Assert.Equal(1, passReport.PassFailCount);
        Assert.Equal(1, passReport.FailPassCount);
        Assert.Equal(99.0, passReport.AgreementPercent);

        var failingPairs = new List<ValidationPairRecord>(passingPairs);
        failingPairs[197] = MakePair(197, "small", ValidatorVerdict.Pass, ValidatorVerdict.Fail);
        var failReport = ValidatorAgreementEvaluator.EvaluateBatch("b-197", seeds, sizes, failingPairs);
        Assert.Equal(BatchOutcome.Fail, failReport.Outcome);
        Assert.Equal(197, failReport.AgreedSeeds);
        Assert.Equal(3, failReport.DisagreedSeeds);
        Assert.Equal(98.5, failReport.AgreementPercent);
    }

    [Fact]
    public void MissingReportOrRunErrorIsNotComparableAndMakesBatchIncomplete()
    {
        var input = Input(17, "small");
        var missing = ValidatorAgreementEvaluator.ComparePair("missing-engine-report", input,
            Completed(input, ValidatorVerdict.Pass),
            new SideExecutionResult(input, ValidatorExecutionStatus.MissingReport, 0, null));
        Assert.Equal(AgreementComparison.NotComparable, missing.Comparison);
        Assert.Contains("missing", missing.Reason, StringComparison.OrdinalIgnoreCase);

        var runErr = ValidatorAgreementEvaluator.ComparePair("engine-run-error", input,
            Completed(input, ValidatorVerdict.Fail),
            new SideExecutionResult(input, ValidatorExecutionStatus.RunError, 1, null, ["timeout"]));
        Assert.Equal(AgreementComparison.NotComparable, runErr.Comparison);

        var seeds = Enumerable.Range(0, 200).Select(i => (ulong)i).ToArray();
        var pairs = Enumerable.Range(0, 199).Select(i => MakePair((ulong)i, "small", ValidatorVerdict.Pass, ValidatorVerdict.Pass)).ToList();
        pairs.Add(ValidatorAgreementEvaluator.ComparePair("seed-199-small", Input(199, "small"),
            Completed(Input(199, "small"), ValidatorVerdict.Pass),
            new SideExecutionResult(Input(199, "small"), ValidatorExecutionStatus.MissingReport, 0, null)));

        var report = ValidatorAgreementEvaluator.EvaluateBatch("b-missing", seeds, ["small"], pairs);
        Assert.Equal(BatchOutcome.Incomplete, report.Outcome);
        Assert.Equal(1, report.IncompleteSeeds);
        Assert.Equal(1, report.NotComparableCount);
        Assert.Equal(199, report.AgreedSeeds);
    }

    [Fact]
    public void InputMismatchIsNotComparableAndNotCountedAsDisagree()
    {
        var expected = Input(5, "large", "hash-a");
        var wrongHash = Input(5, "large", "hash-b");
        var record = ValidatorAgreementEvaluator.ComparePair("mismatch", expected,
            Completed(expected, ValidatorVerdict.Pass),
            Completed(wrongHash, ValidatorVerdict.Fail));

        Assert.Equal(AgreementComparison.NotComparable, record.Comparison);
        Assert.Equal("input_mismatch", record.Reason);
    }

    [Theory]
    [InlineData("seed")]
    [InlineData("hash")]
    [InlineData("stage")]
    public void FromReportRejectsMismatchedReportIdentityAsNotComparable(string mismatchField)
    {
        var baseSlots = new[] { new Sim.Core.LevelGen.SlotPlacement("lane_a", "module.lane", "greybox", 0) };
        var altSlots = new[] { new Sim.Core.LevelGen.SlotPlacement("lane_a", "module.lane", "alt", 0) };
        var expectedLayout = Sim.Core.LevelGen.LayoutDescriptor.FromPlacements(
            5, "stage.farm_1", HashA, HashB, baseSlots, null);
        var reportLayout = mismatchField switch
        {
            "seed" => Sim.Core.LevelGen.LayoutDescriptor.FromPlacements(6, "stage.farm_1", HashA, HashB, baseSlots, null),
            "stage" => Sim.Core.LevelGen.LayoutDescriptor.FromPlacements(5, "stage.farm_2", HashA, HashB, baseSlots, null),
            _ => Sim.Core.LevelGen.LayoutDescriptor.FromPlacements(5, "stage.farm_1", HashA, HashB, altSlots, null)
        };

        var expectedReport = new ValidationReport(expectedLayout, Array.Empty<ValidationIssue>(), Array.Empty<ProfileRoutes>());
        var foreignReport = new ValidationReport(reportLayout, Array.Empty<ValidationIssue>(), Array.Empty<ProfileRoutes>());

        var expectedInput = new ValidationPairInput(
            expectedLayout.RunSeed,
            expectedReport.LayoutHash,
            "large",
            1,
            Sim.Core.LevelGen.LayoutDescriptor.GeneratorVersion,
            expectedLayout.ContentVersion,
            expectedLayout.GenerationContextHash,
            expectedLayout.StageId);

        // Even when both reports have the same Pass verdict, a foreign report must not be recorded as Agree.
        var l1Side = SideExecutionResult.FromReport(expectedInput, expectedReport);
        var l2Side = SideExecutionResult.FromReport(expectedInput, foreignReport);
        var pair = ValidatorAgreementEvaluator.ComparePair("foreign-report-" + mismatchField, expectedInput, l1Side, l2Side);

        Assert.Equal(AgreementComparison.NotComparable, pair.Comparison);
        Assert.Equal("input_mismatch", pair.Reason);
    }

    [Fact]
    public void MissingSeedDuplicateSeedOrMissingSizeClassMakesBatchIncomplete()
    {
        var seeds = Enumerable.Range(0, 200).Select(i => (ulong)i).ToArray();
        var pairs = new List<ValidationPairRecord>();
        foreach (ulong s in seeds)
        {
            pairs.Add(MakePair(s, "small", ValidatorVerdict.Pass, ValidatorVerdict.Pass));
            if (s != 42)
                pairs.Add(MakePair(s, "large", ValidatorVerdict.Pass, ValidatorVerdict.Pass));
        }
        var missingSize = ValidatorAgreementEvaluator.EvaluateBatch("b-missing-size", seeds, ["small", "large"], pairs);
        Assert.Equal(BatchOutcome.Incomplete, missingSize.Outcome);
        Assert.Equal(1, missingSize.IncompleteSeeds);

        var dupSeeds = Enumerable.Range(0, 199).Select(i => (ulong)i).Append(0UL).ToArray();
        var dupPairs = Enumerable.Range(0, 199).Select(i => MakePair((ulong)i, "small", ValidatorVerdict.Pass, ValidatorVerdict.Pass)).ToArray();
        var dupReport = ValidatorAgreementEvaluator.EvaluateBatch("b-dup-seed", dupSeeds, ["small"], dupPairs);
        Assert.Equal(BatchOutcome.Incomplete, dupReport.Outcome);
    }

    [Fact]
    public void SingleSizeClassDisagreementMarksEntireSeedDisagreed()
    {
        var seeds = Enumerable.Range(0, 200).Select(i => (ulong)i).ToArray();
        var pairs = new List<ValidationPairRecord>();
        foreach (ulong s in seeds)
        {
            pairs.Add(MakePair(s, "small", ValidatorVerdict.Pass, ValidatorVerdict.Pass));
            var l2 = s < 3 ? ValidatorVerdict.Fail : ValidatorVerdict.Pass;
            pairs.Add(MakePair(s, "large", ValidatorVerdict.Pass, l2));
        }

        var report = ValidatorAgreementEvaluator.EvaluateBatch("b-size-matrix", seeds, ["small", "large"], pairs);
        Assert.Equal(BatchOutcome.Fail, report.Outcome);
        Assert.Equal(197, report.AgreedSeeds);
        Assert.Equal(3, report.DisagreedSeeds);
        Assert.Equal(397, report.PassPassCount);
        Assert.Equal(3, report.PassFailCount);

        using var doc = JsonDocument.Parse(report.CanonicalBytes());
        Assert.Equal("fail", doc.RootElement.GetProperty("outcome").GetString());
        Assert.Equal(197, doc.RootElement.GetProperty("agreedSeeds").GetInt32());
        Assert.Equal(400, doc.RootElement.GetProperty("pairCount").GetInt32());
    }
}
