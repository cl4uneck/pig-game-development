using System;
using System.Collections.Generic;
using Xunit;

namespace Sim.Core.Tests;

/// <summary>
/// M4 economy invariants E11 (R12-R14): scoring formula, one tag per final event, no bonus from
/// inactive traits.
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

    private static ResolvedLoadout Resolve(MetaProgressionMode mode, TraitDefinition? boar,
        TraitDefinition? ancestor = null, int generation = 2)
    {
        // Pick a roll that would inherit the ancestor in full mode.
        for (ulong seed = 0; seed < 100; seed++)
        {
            if (RngStreams.Create(seed, "E11").NextFloat01() < BreedLoadoutEvaluator.AncestorTraitChance)
                return BreedLoadoutEvaluator.ResolveLoadout("white", generation, mode, boar,
                    ancestor == null ? null : new[] { ancestor }, null, RngStreams.Create(seed, "E11"));
        }
        throw new InvalidOperationException("No inheritance roll found.");
    }

    [Fact]
    public void E11_Off_Mode_DoesNotAddMultiplierForInactiveBadTrait_FromLoadout()
    {
        var bad = new TraitDefinition("T1", noiseMultiplier: 2f, bonusCenti: 10);
        var off = Resolve(MetaProgressionMode.Off, bad);
        var tag = _calc.CaptureScore("event", "v1", RunOutcome.Death, 3, off, 120);
        Assert.Empty(tag.Traits);
        Assert.Equal(100, tag.TraitMultCenti);
        Assert.Equal(117.18, tag.Replay().RawScore);
        Assert.Equal(117, tag.Score);
    }

    [Fact]
    public void E11_RemovedTraitFromLoadout_GivesNoBonus()
    {
        var old = new TraitDefinition("T1", "speed", bonusCenti: 10);
        var replacement = new TraitDefinition("T2", "speed", bonusCenti: 7);
        var full = MetaProgressionMode.Full;
        Assert.Equal(110, Resolve(full, old).TraitMultCenti);
        var replaced = Resolve(full, old, replacement);
        Assert.Equal("T2", Assert.Single(replaced.ActiveTraits).Id);
        Assert.Equal(107, replaced.TraitMultCenti);
        var removed = Resolve(full, null);
        Assert.Equal(100, removed.TraitMultCenti);
        Assert.Equal(140, _calc.CaptureScore("next", "v1", RunOutcome.Escape, 1, removed).Score);
    }

    [Fact]
    public void E11_TagReproducedFromStoredInputsAfterCatalogChange()
    {
        var catalog = new[] { new TraitDefinition("T1", bonusCenti: 10) };
        var loadout = new ResolvedLoadout("white", 2, MetaProgressionMode.Full, catalog, null, null);
        var tag = _calc.CaptureScore("escape", "v1", RunOutcome.Escape, 2, loadout);
        var original = tag.Replay();
        catalog[0] = new TraitDefinition("T1", bonusCenti: 5);
        Assert.NotEqual(tag.Score, _calc.CaptureScore("later", "v2", RunOutcome.Escape, 2, loadout).Score);
        Assert.Equal(10, tag.Traits["T1"]);
        Assert.Equal(226.875, original.RawScore);
        Assert.Equal(227, tag.Score);
        Assert.Equal(tag.Score, original.RoundedScore);
        Assert.Equal(original, tag.Replay());
    }

    [Fact]
    public void E11_DistinctActivePackagesOnly_AreAddedAndCapped()
    {
        var first = new TraitDefinition("T1", bonusCenti: 10);
        var second = new TraitDefinition("T3", bonusCenti: 5);
        var full = Resolve(MetaProgressionMode.Full, first, second);
        var tag = _calc.CaptureScore("full", "v1", RunOutcome.Escape, 4, full, 120);
        Assert.Equal(115, tag.TraitMultCenti);
        Assert.Equal(869.4, tag.Replay().RawScore);
        Assert.Equal(869, tag.Score);
        Assert.Equal(105, Resolve(MetaProgressionMode.Reduced, second, first).TraitMultCenti);
        Assert.Equal(100, Resolve(MetaProgressionMode.Full, first, second, 1).TraitMultCenti);
        var duplicate = new ResolvedLoadout("white", 2, MetaProgressionMode.Full,
            new[] { first, first }, null, first);
        Assert.Equal(110, duplicate.TraitMultCenti);
        var huge = new TraitDefinition("huge", bonusCenti: int.MaxValue);
        Assert.Equal(120, Resolve(MetaProgressionMode.Full, first, huge).TraitMultCenti);
        Assert.Throws<ArgumentOutOfRangeException>(() => new TraitDefinition("bad", bonusCenti: -1));
    }

    [Fact]
    public void E11_SnapshotRejectsFractionalCentiAndSubunitMultipliers()
    {
        var loadout = Resolve(MetaProgressionMode.Full, null);
        var invalid = new RunScoringCalculator(new ScoringConfig(deathScoreFactor: 0.455));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            invalid.CaptureScore("event", "v1", RunOutcome.Death, 1, loadout));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            _calc.CaptureScore("event", "v1", RunOutcome.Death, 1, loadout, 99));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            _calc.CaptureScore("event", "v1", RunOutcome.Death, 1, loadout, 100, 99));
    }

    [Theory]
    [InlineData(294.49, 294)]
    [InlineData(294.50, 295)]
    [InlineData(294.51, 295)]
    public void E11_OnlyFinalScoreIsRounded(double points, int expected)
    {
        var calc = new RunScoringCalculator(new ScoringConfig(baseEscapeScore: points));
        var tag = calc.CaptureScore("event", "v1", RunOutcome.Escape, 1, Resolve(MetaProgressionMode.Full, null));
        Assert.Equal(expected, tag.Score);
        Assert.Equal(calc.CalculateScore(RunOutcome.Escape, 1), tag.Replay());
    }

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
