using System;
using Xunit;

namespace Sim.Core.Tests;

public class RunScoringCalculatorTests
{
    private readonly RunScoringCalculator _calculator = new RunScoringCalculator();

    [Theory]
    [InlineData(RunOutcome.Escape, 1, 1.0, 140.0, 140)]
    [InlineData(RunOutcome.Death, 1, 1.0, 63.0, 63)]
    [InlineData(RunOutcome.Escape, 2, 1.0, 206.25, 206)]
    [InlineData(RunOutcome.Death, 3, 1.0, 97.65, 98)]
    [InlineData(RunOutcome.Escape, 4, 1.0, 630.0, 630)]
    [InlineData(RunOutcome.Escape, 4, 1.2, 756.0, 756)]
    [InlineData(RunOutcome.Escape, 1, 1.2, 168.0, 168)]
    public void CalculateScore_MatchesZr10ReferenceTable(
        RunOutcome outcome,
        int stage,
        double breedMult,
        double expectedRaw,
        int expectedRounded)
    {
        RunScoreBreakdown breakdown = _calculator.CalculateScore(outcome, stage, breedMult);

        Assert.Equal(expectedRaw, breakdown.RawScore, precision: 6);
        Assert.Equal(expectedRounded, breakdown.RoundedScore);
        Assert.Equal(outcome, breakdown.Outcome);
        Assert.Equal(stage, breakdown.Stage);
        Assert.Equal(breedMult, breakdown.BreedMultiplier, precision: 6);
        Assert.Equal(1.0, breakdown.GenerationMultiplier, precision: 6);
        Assert.Equal(1.0, breakdown.TraitMultiplier, precision: 6);
        Assert.Equal(breedMult, breakdown.TotalPlayerMultiplier, precision: 6);
    }

    [Fact]
    public void CalculateScore_IncludesBreakdownComponentsForTagDisplay()
    {
        RunScoreBreakdown fullPath = _calculator.CalculateScore(
            RunOutcome.Escape,
            stage: 4,
            breedMult: 1.2,
            generationMult: 1.1,
            traitMult: 1.15);

        Assert.Equal(140.0, fullPath.BaseScore, precision: 6);
        Assert.Equal(75.0, fullPath.StageClearBonus, precision: 6);
        Assert.Equal(100.0, fullPath.FullPathBonus, precision: 6);
        Assert.Equal(2.0, fullPath.StageMultiplier, precision: 6);
        Assert.Equal(1.0, fullPath.OutcomeFactor, precision: 6);
        Assert.Equal(1.2 * 1.1 * 1.15, fullPath.TotalPlayerMultiplier, precision: 6);
        Assert.Equal(315.0 * 2.0 * (1.2 * 1.1 * 1.15), fullPath.RawScore, precision: 6);

        RunScoreBreakdown slaughter = _calculator.CalculateScore(RunOutcome.Slaughter, stage: 2, breedMult: 1.0);
        Assert.Equal(0.0, slaughter.StageClearBonus, precision: 6);
        Assert.Equal(0.0, slaughter.FullPathBonus, precision: 6);
        Assert.Equal(0.45, slaughter.OutcomeFactor, precision: 6);
        Assert.Equal(140.0 * 1.25 * 0.45, slaughter.RawScore, precision: 6);
    }

    [Fact]
    public void CalculateScore_IsIdempotentAcrossRepeatedCalls()
    {
        RunScoreBreakdown first = _calculator.CalculateScore(RunOutcome.Escape, 3, 1.2, 1.05, 1.1);
        RunScoreBreakdown second = _calculator.CalculateScore(RunOutcome.Escape, 3, 1.2, 1.05, 1.1);

        Assert.Equal(first, second);
    }

    [Theory]
    [InlineData(0, 1)]
    [InlineData(27, 1)]
    [InlineData(28, 2)]
    [InlineData(69, 2)]
    [InlineData(70, 3)]
    [InlineData(109, 3)]
    [InlineData(110, 4)]
    [InlineData(179, 4)]
    public void GetStageForDay_Matches180DayCycleWindows(int day, int expectedStage)
    {
        Assert.Equal(expectedStage, RunScoringCalculator.GetStageForDay(day));
        Assert.False(RunScoringCalculator.IsDayLimitReached(day));
    }

    [Theory]
    [InlineData(-1)]
    [InlineData(180)]
    [InlineData(250)]
    public void GetStageForDay_ThrowsOutside180DayCycle(int day)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => RunScoringCalculator.GetStageForDay(day));
        if (day >= 180)
        {
            Assert.True(RunScoringCalculator.IsDayLimitReached(day));
        }
    }

    [Fact]
    public void SlaughterWeightThreshold_RespectsBreedWeightScale()
    {
        Assert.Equal(115.0, _calculator.GetSlaughterWeightThresholdKg(), precision: 6);
        Assert.False(_calculator.IsSlaughterWeightReached(114.99));
        Assert.True(_calculator.IsSlaughterWeightReached(115.0));

        // Mangalica weight_scale = 1.15 -> 132.25 kg
        Assert.Equal(132.25, _calculator.GetSlaughterWeightThresholdKg(1.15), precision: 6);
        Assert.False(_calculator.IsSlaughterWeightReached(132.24, 1.15));
        Assert.True(_calculator.IsSlaughterWeightReached(132.25, 1.15));
    }

    [Fact]
    public void EscapeAndDeathProbabilities_AccumulateAlertPenalties()
    {
        double baseSuccess = _calculator.ComputeEscapeSuccessProbability(stage: 1, alertLevel: 0);
        double alert1Success = _calculator.ComputeEscapeSuccessProbability(stage: 1, alertLevel: 1);
        double alert2Success = _calculator.ComputeEscapeSuccessProbability(stage: 1, alertLevel: 2);

        Assert.Equal(0.55, baseSuccess, precision: 6);
        Assert.Equal(0.55 - _calculator.Config.AlertFailPenalty, alert1Success, precision: 6);
        Assert.Equal(0.55 - 2 * _calculator.Config.AlertFailPenalty, alert2Success, precision: 6);

        double baseDeath = _calculator.ComputeDailyDeathProbability(stage: 2, alertLevel: 0, stageDaysCount: 2);
        double alertDeath = _calculator.ComputeDailyDeathProbability(stage: 2, alertLevel: 2, stageDaysCount: 2);
        Assert.True(alertDeath > baseDeath);
    }

    [Fact]
    public void ResolveEscapeAttempt_Stage4FailDeathProb1_NeverReturns()
    {
        for (ulong seed = 1; seed <= 200; seed++)
        {
            var rng = RngStreams.Create(seed, RunScoringCalculator.DefaultEscapeStreamName);
            EscapeAttemptResult result = _calculator.ResolveEscapeAttempt(stage: 4, alertLevel: 0, rng);
            Assert.NotEqual(EscapeAttemptOutcome.Returned, result.Outcome);
            if (result.Outcome == EscapeAttemptOutcome.Died)
            {
                Assert.Equal(1.0, result.FailDeathProbability, precision: 6);
                Assert.Null(result.FailRoll);
            }
        }
    }

    [Fact]
    public void ResolveEscapeAttempt_IsDeterministicWithSameSeedAndIncrementsAlertOnFail()
    {
        var streamsA = new RngStreams(42UL);
        var streamsB = new RngStreams(42UL);

        EscapeAttemptResult firstA = _calculator.ResolveEscapeAttempt(stage: 1, alertLevel: 0, streamsA);
        EscapeAttemptResult firstB = _calculator.ResolveEscapeAttempt(stage: 1, alertLevel: 0, streamsB);

        Assert.Equal(firstA, firstB);

        // Verify that failed attempts on stages 1..3 increment alertLevel by 1.
        bool sawReturn = false;
        bool sawFailDeath = false;
        for (ulong seed = 1; seed <= 500 && (!sawReturn || !sawFailDeath); seed++)
        {
            EscapeAttemptResult res = _calculator.ResolveEscapeAttempt(stage: 1, alertLevel: 1, new RngStreams(seed));
            if (res.Outcome == EscapeAttemptOutcome.Returned)
            {
                sawReturn = true;
                Assert.Equal(2, res.NextAlertLevel);
                Assert.NotNull(res.FailRoll);
            }
            else if (res.Outcome == EscapeAttemptOutcome.Died)
            {
                sawFailDeath = true;
                Assert.Equal(2, res.NextAlertLevel);
                Assert.NotNull(res.FailRoll);
            }
        }

        Assert.True(sawReturn);
        Assert.True(sawFailDeath);
    }
}
