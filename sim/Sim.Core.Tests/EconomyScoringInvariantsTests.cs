using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// M4 economy invariants E11 (R12-R14): scoring formula, one tag per final event, no bonus from
/// inactive traits. Rounding policy and upper bounds of M4 multipliers (Q1) are deliberately not checked.
/// </summary>
public class EconomyScoringInvariantsTests
{
    private readonly RunScoringCalculator _calc = new RunScoringCalculator();
    private const double Eps = 1e-9;

    public static IEnumerable<object[]> StagesAndMultipliers()
    {
        double[][] mults =
        {
            new[] { 1.0, 1.0, 1.0 },
            new[] { 1.2, 1.0, 1.0 },
            new[] { 1.2, 1.5, 1.1 },
            new[] { 2.0, 1.0, 3.0 },
        };
        for (int stage = 1; stage <= 4; stage++)
        {
            foreach (var m in mults)
            {
                yield return new object[] { stage, m[0], m[1], m[2] };
            }
        }
    }

    // ---- R13: every outcome and stage ----

    [Theory]
    [MemberData(nameof(StagesAndMultipliers))]
    public void E11_Death_RawScore_IsBaseTimesStageTimesDeathFactorTimesM(int stage, double b, double g, double t)
    {
        foreach (var outcome in new[] { RunOutcome.Death, RunOutcome.Slaughter })
        {
            var s = _calc.CalculateScore(outcome, stage, b, g, t);
            double m = b * g * t;
            double expected = _calc.Config.BaseEscapeScore * _calc.Config.GetStageMultiplier(stage)
                * _calc.Config.DeathScoreFactor * m;
            Assert.Equal(expected, s.RawScore, 9);
            Assert.Equal(0.0, s.StageClearBonus);
            Assert.Equal(0.0, s.FullPathBonus);
        }
    }

    [Theory]
    [MemberData(nameof(StagesAndMultipliers))]
    public void E11_Escape_RawScore_FollowsR13(int stage, double b, double g, double t)
    {
        var s = _calc.CalculateScore(RunOutcome.Escape, stage, b, g, t);
        var c = _calc.Config;
        double expected = (c.BaseEscapeScore + c.StageClearBonus * (stage - 1) + (stage == 4 ? c.FullPathBonus : 0.0))
            * c.GetStageMultiplier(stage) * (b * g * t);
        Assert.Equal(expected, s.RawScore, 9);
        Assert.Equal(1.0, s.OutcomeFactor);
        Assert.Equal(stage == 4 ? c.FullPathBonus : 0.0, s.FullPathBonus);
    }

    [Fact]
    public void E11_Escape_ReferenceValues_AreDeterministic()
    {
        // 140*1 ; (140+25)*1.25 ; (140+50)*1.55 ; (140+75+100)*2.0
        Assert.Equal(140.0, _calc.CalculateScore(RunOutcome.Escape, 1).RawScore, 9);
        Assert.Equal(206.25, _calc.CalculateScore(RunOutcome.Escape, 2).RawScore, 9);
        Assert.Equal(294.5, _calc.CalculateScore(RunOutcome.Escape, 3).RawScore, 9);
        Assert.Equal(630.0, _calc.CalculateScore(RunOutcome.Escape, 4).RawScore, 9);
        Assert.Equal(140.0 * 1.25 * 0.45, _calc.CalculateScore(RunOutcome.Death, 2).RawScore, 9);
    }

    // ---- R12: M finite and >= 1; breakdown equals the formula term by term ----

    [Theory]
    [MemberData(nameof(StagesAndMultipliers))]
    public void E11_M_IsFiniteAtLeastOne_AndBreakdownMatchesTermByTerm(int stage, double b, double g, double t)
    {
        foreach (RunOutcome outcome in Enum.GetValues(typeof(RunOutcome)))
        {
            var s = _calc.CalculateScore(outcome, stage, b, g, t);
            Assert.True(double.IsFinite(s.TotalPlayerMultiplier));
            Assert.True(s.TotalPlayerMultiplier >= 1.0);
            Assert.Equal(b * g * t, s.TotalPlayerMultiplier, 12);
            Assert.Equal(b, s.BreedMultiplier);
            Assert.Equal(g, s.GenerationMultiplier);
            Assert.Equal(t, s.TraitMultiplier);
            Assert.Equal(outcome, s.Outcome);
            Assert.Equal(stage, s.Stage);
            Assert.Equal(_calc.Config.BaseEscapeScore, s.BaseScore);
            Assert.Equal(_calc.Config.GetStageMultiplier(stage), s.StageMultiplier);
            double rebuilt = (s.BaseScore + s.StageClearBonus + s.FullPathBonus) * s.StageMultiplier
                * s.OutcomeFactor * s.TotalPlayerMultiplier;
            Assert.Equal(rebuilt, s.RawScore, 9);
            Assert.Equal((int)Math.Round(s.RawScore, 0, MidpointRounding.AwayFromZero), s.RoundedScore);
        }
    }

    [Theory]
    [InlineData(0.99)]
    [InlineData(0.0)]
    [InlineData(-1.0)]
    [InlineData(double.NaN)]
    [InlineData(double.PositiveInfinity)]
    public void E11_InvalidMultiplier_IsRejected_InEachSlot(double bad)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => _calc.CalculateScore(RunOutcome.Escape, 1, bad));
        Assert.Throws<ArgumentOutOfRangeException>(() => _calc.CalculateScore(RunOutcome.Escape, 1, 1.0, bad));
        Assert.Throws<ArgumentOutOfRangeException>(() => _calc.CalculateScore(RunOutcome.Escape, 1, 1.0, 1.0, bad));
    }

    // ---- R12: off / replaced / removed trait gives no bonus (calculator is stateless: only the passed active mult counts) ----

    [Fact]
    public void E11_OffTraitMult1_AddsNoMultiplier_AndActiveTraitOnlyScalesByItself()
    {
        var off = _calc.CalculateScore(RunOutcome.Escape, 3, 1.2, 1.0, 1.0);
        var withTrait = _calc.CalculateScore(RunOutcome.Escape, 3, 1.2, 1.0, 1.25);
        Assert.Equal(1.2, off.TotalPlayerMultiplier, 12);
        Assert.Equal(off.RawScore * 1.25, withTrait.RawScore, 9);
        // Dropping the trait again returns exactly the no-trait score (no residue).
        var after = _calc.CalculateScore(RunOutcome.Escape, 3, 1.2, 1.0, 1.0);
        Assert.Equal(off, after);
    }

    [Fact]
    public void E11_ReplacedTrait_UsesOnlyNewMultiplier_NotProductOfBoth()
    {
        const double oldTrait = 1.3, newTrait = 1.1;
        var replaced = _calc.CalculateScore(RunOutcome.Death, 2, 1.0, 1.0, newTrait);
        var wrongProduct = _calc.CalculateScore(RunOutcome.Death, 2, 1.0, 1.0, oldTrait * newTrait);
        Assert.Equal(newTrait, replaced.TotalPlayerMultiplier, 12);
        Assert.NotEqual(wrongProduct.RawScore, replaced.RawScore);
    }

    [Fact(Skip = "No API: the sim has no score multiplier on traits, no off/reduced/full mode and no trait replacement hook in RunScoringCalculator; " +
                 "TraitDefinition (BreedLoadoutEvaluator) carries no scoreMult. Blocked until M4 trait_mult derivation (Q1) exists.")]
    public void E11_Off_Mode_DoesNotAddMultiplierForInactiveBadTrait_FromLoadout() { }

    [Fact(Skip = "No API: removing/replacing a trait on a live loadout and re-deriving trait_mult from the loadout is not in Sim.Core (Q1).")]
    public void E11_RemovedTraitFromLoadout_GivesNoBonus() { }

    [Fact(Skip = "No API: breakdown snapshot is not persisted/replayed from a stored formula version and input snapshot; the catalog-changed-later case cannot be expressed.")]
    public void E11_TagReproducedFromStoredInputsAfterCatalogChange() { }

    // ---- R13/R14: returned attempt makes no tag; replay of the final event does not score twice ----

    [Fact]
    public void E11_ReturnedAfterFailedEscape_CreatesNoTag()
    {
        var streams = new RngStreams(4UL); // seed 4: Returned on stage 1 (see EscapeAttemptCommitTests)
        var result = new EscapeAttemptCommit(streams, _calc).Commit(StartDay(), attemptId: 1);

        Assert.Equal(EscapeAttemptOutcome.Returned, result.Attempt!.Value.Outcome);
        Assert.Equal(RunFlowState.StageDay, result.Snapshot.State);
        var ledger = new TagLedger(_calc);
        Assert.False(ledger.Accrue(result, buggyIgnoreDuplicates: false));
        Assert.Empty(ledger.Tags);
    }

    [Theory]
    [InlineData(2UL, RunOutcome.Escape)]
    [InlineData(1UL, RunOutcome.Death)]
    public void E11_ReplayOfFinalEvent_DoesNotScoreTwice(ulong seed, RunOutcome expected)
    {
        var streams = new RngStreams(seed);
        var commit = new EscapeAttemptCommit(streams, _calc);
        var first = commit.Commit(StartDay(), attemptId: 7);
        var ledger = new TagLedger(_calc);

        Assert.True(ledger.Accrue(first, buggyIgnoreDuplicates: false));
        var replay = commit.Commit(first.Snapshot, attemptId: 7);
        Assert.True(replay.IsDuplicate);
        Assert.False(ledger.Accrue(replay, buggyIgnoreDuplicates: false));

        var tag = Assert.Single(ledger.Tags);
        Assert.Equal(expected, tag.Outcome);
        Assert.Equal(_calc.CalculateScore(expected, 1).RoundedScore, ledger.TotalScore);
    }

    [Fact]
    public void E11_NegativeControl_DoubleAccrual_IsCaught_RedThenGreen()
    {
        var streams = new RngStreams(2UL);
        var commit = new EscapeAttemptCommit(streams, _calc);
        var first = commit.Commit(StartDay(), attemptId: 7);
        var replay = commit.Commit(first.Snapshot, attemptId: 7);

        // Red: the intentionally broken ledger counts the redelivered event; the invariant check fails.
        var buggy = new TagLedger(_calc);
        buggy.Accrue(first, buggyIgnoreDuplicates: true);
        buggy.Accrue(replay, buggyIgnoreDuplicates: true);
        Assert.ThrowsAny<Xunit.Sdk.XunitException>(() => Assert.Single(buggy.Tags));

        // Green: the correct ledger holds exactly one tag for the same input sequence.
        var good = new TagLedger(_calc);
        good.Accrue(first, buggyIgnoreDuplicates: false);
        good.Accrue(replay, buggyIgnoreDuplicates: false);
        Assert.Single(good.Tags);
    }

    [Fact]
    public void E11_DistinctSiblingDeaths_AreSeparateEvents()
    {
        // R14: different legal deaths stay different events, each scored once.
        var ledger = new TagLedger(_calc);
        var c1 = new EscapeAttemptCommit(new RngStreams(1UL), _calc).Commit(StartDay(), 1);
        var c2 = new EscapeAttemptCommit(new RngStreams(1UL), _calc).Commit(StartDay(), 1);
        Assert.True(ledger.Accrue(c1, false));
        Assert.True(ledger.Accrue(c2, false));
        Assert.Collection(ledger.Tags, _ => { }, _ => { });
    }

    [Fact]
    public void E11_ScoringIsDeterministic_RepeatedCall_IsEqual()
    {
        var a = _calc.CalculateScore(RunOutcome.Escape, 4, 1.2, 1.5, 1.1);
        var b = _calc.CalculateScore(RunOutcome.Escape, 4, 1.2, 1.5, 1.1);
        Assert.Equal(a, b);
    }

    private static RunFlowSnapshot StartDay()
    {
        var prologue = RunFlow.Apply(RunFlow.Start(), RunFlowInput.LayoutAccepted()).Snapshot;
        return RunFlow.Apply(prologue, RunFlowInput.PrologueCompleted()).Snapshot;
    }

    /// <summary>Test-local model of a host: one tag per non-duplicate final event (death or ending).</summary>
    private sealed class TagLedger
    {
        private readonly RunScoringCalculator _calc;
        public List<RunScoreBreakdown> Tags { get; } = new List<RunScoreBreakdown>();
        public int TotalScore { get; private set; }

        public TagLedger(RunScoringCalculator calc) { _calc = calc; }

        public bool Accrue(EscapeAttemptCommitResult result, bool buggyIgnoreDuplicates)
        {
            if (result.IsDuplicate && !buggyIgnoreDuplicates) return false;
            RunOutcome outcome;
            switch (result.Snapshot.State)
            {
                case RunFlowState.Ending: outcome = RunOutcome.Escape; break;
                case RunFlowState.DeathTag: outcome = RunOutcome.Death; break;
                default: return false; // Returned and everything else: no tag
            }
            var score = _calc.CalculateScore(outcome, result.Snapshot.Stage);
            Tags.Add(score);
            TotalScore += score.RoundedScore;
            return true;
        }
    }
}
