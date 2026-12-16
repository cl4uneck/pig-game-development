using System;
using System.Numerics;
using Xunit;
using Xunit.Abstractions;

namespace Sim.Core.Tests;

public class ScoreTagSnapshotTests
{
    private readonly ITestOutputHelper _out;

    public ScoreTagSnapshotTests(ITestOutputHelper output) => _out = output;

    private static readonly int[] StageMult = { 100, 125, 155, 200 };

    private static ScoreTagInputs Escape(int stage, string eventId = "e-esc")
        => new ScoreTagInputs
        {
            CatalogVersion = "catA",
            EventId = eventId,
            LitterId = "litter1",
            PigId = "pig1",
            Outcome = ScoreTagOutcome.Escape,
            Stage = stage,
            LastStage = 4,
            Mode = ScoreTagMode.Off,
            BreedId = "breed.landrace",
            BestEscapeStage = 0,
            Traits = new ScoreTagTrait[0],
            TraitCapCenti = 120,
            BaseEscapeScore = 140,
            StageClearBonus = 25,
            FullPathBonus = 100,
            StageMultCenti = StageMult[stage - 1],
            OutcomeFactorCenti = 100,
            BreedMultCenti = 100,
            GenerationMultCenti = 100,
        };

    private static ScoreTagInputs MangalicaDeath(string eventId = "e1", int t3Bonus = 5, string catalog = "catA")
        => new ScoreTagInputs
        {
            CatalogVersion = catalog,
            EventId = eventId,
            LitterId = "litter1",
            PigId = "pig2",
            Outcome = ScoreTagOutcome.Death,
            Stage = 3,
            LastStage = 4,
            Mode = ScoreTagMode.Reduced,
            BreedId = "breed.mangalica",
            BestEscapeStage = 1,
            Traits = new[] { new ScoreTagTrait("trait.t3", t3Bonus) },
            TraitCapCenti = 120,
            BaseEscapeScore = 140,
            StageClearBonus = 25,
            FullPathBonus = 100,
            StageMultCenti = 155,
            OutcomeFactorCenti = 45,
            BreedMultCenti = 120,
            GenerationMultCenti = 102,
        };

    private static ScoreTagInputs Slaughter()
    {
        var i = MangalicaDeath("e-slaughter");
        i.Outcome = ScoreTagOutcome.Slaughter;
        i.Mode = ScoreTagMode.Off;
        i.BreedId = "breed.landrace";
        i.BestEscapeStage = 3;
        i.Traits = new ScoreTagTrait[0];
        i.BreedMultCenti = 100;
        i.GenerationMultCenti = 106;
        return i;
    }

    [Theory]
    [InlineData(1, 140L, "140")]
    [InlineData(2, 206L, "206.25")]
    [InlineData(3, 295L, "294.5")]
    [InlineData(4, 630L, "630")]
    public void Section137_EscapeStages(int stage, long expectedScore, string rawExpected)
    {
        var s = ScoreTagSnapshot.Create(Escape(stage));
        _out.WriteLine($"escape stage {stage}: raw={rawExpected} expected={expectedScore} actual={s.Score} N={s.Numerator}");
        Assert.Equal(expectedScore, s.Score);
        Assert.Equal(100, s.OutcomeFactorCenti);
        Assert.Equal(100, s.TraitMultCenti);
    }

    [Fact]
    public void Section137_EscapeAddends()
    {
        var s = ScoreTagSnapshot.Create(Escape(4));
        Assert.Equal(75, s.StageClearBonusAwarded);
        Assert.Equal(100, s.FullPathBonusAwarded);
        Assert.Equal(315, s.PreMultiplierSum);
        var s3 = ScoreTagSnapshot.Create(Escape(3));
        Assert.Equal(0, s3.FullPathBonusAwarded);
        Assert.Equal(50, s3.StageClearBonusAwarded);
    }

    [Fact]
    public void Section137_DeathStage3_Is125_Not126()
    {
        var s = ScoreTagSnapshot.Create(MangalicaDeath());
        _out.WriteLine($"death s3: expected=125 actual={s.Score} N={s.Numerator} trait_mult={s.TraitMultCenti}");
        Assert.Equal(125L, s.Score);
        Assert.Equal(105, s.TraitMultCenti);
        Assert.Equal(0, s.StageClearBonusAwarded);
        Assert.Equal(0, s.FullPathBonusAwarded);
        Assert.Equal(new BigInteger(140) * 155 * 45 * 120 * 102 * 105, s.Numerator);
    }

    [Fact]
    public void Section137_Slaughter_Is104()
    {
        var s = ScoreTagSnapshot.Create(Slaughter());
        _out.WriteLine($"slaughter s3: expected=104 actual={s.Score} N={s.Numerator}");
        Assert.Equal(104L, s.Score);
        Assert.Equal(100, s.TraitMultCenti);
    }

    [Fact]
    public void RoundingHalfAwayFromZero_AtTheExactHalf()
    {
        Assert.Equal(1L, ScoreTagSnapshot.ComputeScore(new BigInteger(5_000_000_000L)));
        Assert.Equal(0L, ScoreTagSnapshot.ComputeScore(new BigInteger(4_999_999_999L)));
        Assert.Equal(2L, ScoreTagSnapshot.ComputeScore(new BigInteger(15_000_000_000L)));
        Assert.Equal(0L, ScoreTagSnapshot.ComputeScore(BigInteger.Zero));
        Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.ComputeScore(BigInteger.MinusOne));
    }

    [Fact]
    public void HugeInputs_DoNotOverflow()
    {
        var i = Escape(4);
        i.BaseEscapeScore = int.MaxValue / 2;
        i.StageMultCenti = int.MaxValue;
        i.BreedMultCenti = int.MaxValue;
        var ex = Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.Create(i));
        Assert.Equal("score", ex.Field);

        var j = Escape(4);
        j.BaseEscapeScore = 1_000_000;
        j.StageMultCenti = 10_000;
        j.BreedMultCenti = 10_000;
        var s = ScoreTagSnapshot.Create(j);
        Assert.Equal(new BigInteger(1_000_175) * 10_000 * 100 * 10_000 * 100 * 100, s.Numerator);
        Assert.Equal((long)((s.Numerator + 5_000_000_000L) / 10_000_000_000L), s.Score);
        Assert.True(s.Numerator > long.MaxValue);
    }

    [Fact]
    public void TraitMultiplier_SumCappedWithDiagnostic()
    {
        var i = MangalicaDeath();
        i.Traits = new[] { new ScoreTagTrait("trait.t1", 10), new ScoreTagTrait("trait.t3", 5) };
        var s = ScoreTagSnapshot.Create(i);
        Assert.Equal(115, s.TraitMultCenti);
        Assert.False(s.TraitCapApplied);

        i.Traits = new[] { new ScoreTagTrait("trait.t1", 10), new ScoreTagTrait("trait.t2", 10), new ScoreTagTrait("trait.t3", 5) };
        s = ScoreTagSnapshot.Create(i);
        Assert.Equal(120, s.TraitMultCenti);
        Assert.True(s.TraitCapApplied);

        i.Traits = new[] { new ScoreTagTrait("trait.x", 30) };
        s = ScoreTagSnapshot.Create(i);
        Assert.Equal(120, s.TraitMultCenti);
        Assert.True(s.TraitCapApplied);
    }

    [Fact]
    public void RepeatedTraitId_CountedOnce_ConflictRejected_OrderIndependent()
    {
        var i = MangalicaDeath();
        i.Traits = new[] { new ScoreTagTrait("trait.t3", 5), new ScoreTagTrait("trait.t3", 5) };
        Assert.Equal(105, ScoreTagSnapshot.Create(i).TraitMultCenti);

        i.Traits = new[] { new ScoreTagTrait("trait.t3", 5), new ScoreTagTrait("trait.t3", 10) };
        Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.Create(i));

        i.Traits = new[] { new ScoreTagTrait("b", 10), new ScoreTagTrait("a", 5) };
        var s1 = ScoreTagSnapshot.Create(i).Serialize();
        i.Traits = new[] { new ScoreTagTrait("a", 5), new ScoreTagTrait("b", 10) };
        Assert.Equal(s1, ScoreTagSnapshot.Create(i).Serialize());
    }

    [Fact]
    public void InvalidInputs_AreRejectedWithFieldDiagnostics()
    {
        void Bad(string field, Action<ScoreTagInputs> mutate, Func<ScoreTagInputs>? make = null)
        {
            var i = (make ?? (() => MangalicaDeath()))();
            mutate(i);
            var ex = Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.Create(i));
            Assert.Equal(field, ex.Field);
        }

        Bad("catalog_version", i => i.CatalogVersion = null);
        Bad("event_id", i => i.EventId = "");
        Bad("event_id", i => i.EventId = "a=b");
        Bad("event_id", i => i.EventId = "a\nb");
        Bad("litter_id", i => i.LitterId = null);
        Bad("pig_id", i => i.PigId = null);
        Bad("breed_id", i => i.BreedId = " ");
        Bad("outcome", i => i.Outcome = (ScoreTagOutcome)9);
        Bad("mode", i => i.Mode = (ScoreTagMode)9);
        Bad("last_stage", i => i.LastStage = 0);
        Bad("stage", i => i.Stage = 0);
        Bad("stage", i => i.Stage = 5);
        Bad("best_escape_stage", i => i.BestEscapeStage = -1);
        Bad("best_escape_stage", i => i.BestEscapeStage = 5);
        Bad("base_escape_score", i => i.BaseEscapeScore = -1);
        Bad("stage_clear_bonus", i => i.StageClearBonus = -1);
        Bad("full_path_bonus", i => i.FullPathBonus = -1);
        Bad("stage_mult_centi", i => i.StageMultCenti = 99);
        Bad("breed_mult_centi", i => i.BreedMultCenti = 0);
        Bad("generation_mult_centi", i => i.GenerationMultCenti = -5);
        Bad("trait_cap_centi", i => i.TraitCapCenti = 99);
        Bad("outcome_factor_centi", i => i.OutcomeFactorCenti = 0);
        Bad("outcome_factor_centi", i => i.OutcomeFactorCenti = 100);
        Bad("outcome_factor_centi", i => i.OutcomeFactorCenti = 99 + 1, () => MangalicaDeath());
        Bad("outcome_factor_centi", i => i.OutcomeFactorCenti = 45, () => Escape(2));
        Bad("traits", i => i.Traits = null);
        Bad("trait_bonus_centi", i => i.Traits = new[] { new ScoreTagTrait("t", -5) });
        Bad("trait_id", i => i.Traits = new[] { new ScoreTagTrait(null, 5) });
    }

    [Fact]
    public void ToCenti_AcceptsHundredths_RejectsPrecisionAndNonFinite()
    {
        Assert.Equal(155, ScoreTagSnapshot.ToCenti(1.55, "stage_mult"));
        Assert.Equal(105, ScoreTagSnapshot.ToCenti(1.05, "trait_mult"));
        Assert.Equal(45, ScoreTagSnapshot.ToCenti(0.45, "death"));
        Assert.Equal(102, ScoreTagSnapshot.ToCenti(1.02, "generation"));
        Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.ToCenti(1.555, "x"));
        Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.ToCenti(1.001, "x"));
        Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.ToCenti(double.NaN, "x"));
        Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.ToCenti(double.PositiveInfinity, "x"));
        Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.ToCenti(double.NegativeInfinity, "x"));
        var ex = Assert.Throws<ScoreTagValidationException>(() => ScoreTagSnapshot.ToCenti(1e300, "big"));
        Assert.Equal("big", ex.Field);
    }

    [Fact]
    public void Versions_AreStamped()
    {
        var s = ScoreTagSnapshot.Create(MangalicaDeath());
        Assert.Equal(1, s.SnapshotVersion);
        Assert.Equal(1, s.FormulaVersion);
        Assert.Equal("catA", s.CatalogVersion);
    }

    [Fact]
    public void Serialization_IsDeterministic_AndRoundTrips()
    {
        var s = ScoreTagSnapshot.Create(MangalicaDeath());
        string text = s.Serialize();
        Assert.Equal(text, ScoreTagSnapshot.Create(MangalicaDeath()).Serialize());
        _out.WriteLine(text);
        const string golden =
            "snapshot_version=1\nformula_version=1\ncatalog_version=catA\nevent_id=e1\nlitter_id=litter1\npig_id=pig2\n" +
            "outcome=Death\nstage=3\nlast_stage=4\nmode=Reduced\nbreed_id=breed.mangalica\nbest_escape_stage=1\n" +
            "traits=trait.t3:5\ntrait_cap_centi=120\nbase_escape_score=140\nstage_clear_bonus=25\nfull_path_bonus=100\n" +
            "stage_clear_bonus_awarded=0\nfull_path_bonus_awarded=0\nstage_mult_centi=155\noutcome_factor_centi=45\n" +
            "breed_mult_centi=120\ngeneration_mult_centi=102\ntrait_mult_centi=105\nnumerator=1254997800000\nscore=125\n";
        Assert.Equal(golden, text);

        var back = ScoreTagSnapshot.Parse(text);
        Assert.Equal(text, back.Serialize());
        Assert.Equal(125L, back.Score);
        Assert.Equal(s.Numerator, back.Numerator);
        Assert.Equal("trait.t3", back.Traits[0].TraitId);
    }

    [Fact]
    public void Serialization_EmptyTraits_RoundTrips()
    {
        var s = ScoreTagSnapshot.Create(Escape(4));
        var back = ScoreTagSnapshot.Parse(s.Serialize());
        Assert.Empty(back.Traits);
        Assert.Equal(630L, back.Score);
    }

    [Fact]
    public void Parse_UnknownVersions_AreReplayErrors()
    {
        string good = ScoreTagSnapshot.Create(MangalicaDeath()).Serialize();
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("snapshot_version=1", "snapshot_version=2")));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("formula_version=1", "formula_version=2")));
    }

    [Fact]
    public void Parse_MissingMalformedOrMismatched_AreReplayErrors()
    {
        string good = ScoreTagSnapshot.Create(MangalicaDeath()).Serialize();
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(null));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(""));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("event_id=e1\n", "")));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("score=125", "score=126")));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("numerator=1254997800000", "numerator=1")));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("trait_mult_centi=105", "trait_mult_centi=110")));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("stage=3\n", "stage=x\n")));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("outcome=Death", "outcome=Nope")));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("traits=trait.t3:5", "traits=trait.t3")));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good + "score=125\n"));
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good + "garbage\n"));
        // сохранённые значения нарушают инварианты — тоже ошибка воспроизведения, не валидации
        Assert.Throws<ScoreTagReplayException>(() => ScoreTagSnapshot.Parse(good.Replace("stage=3\n", "stage=9\n")));
    }

    [Fact]
    public void OldSnapshotReplay_Is125_UsingStoredValues_NotCatalogB()
    {
        // e1: схема 1, формула 1, каталог A, reduced, T3 +5. Каталог B дал бы +10.
        string stored = ScoreTagSnapshot.Create(MangalicaDeath("e1", 5, "catA")).Serialize();

        var ledger = new ScoreTagLedger();
        var first = ledger.Commit("e1", () => MangalicaDeath("e1", 5, "catA"), out bool credited1);
        Assert.True(credited1);
        Assert.Equal(125L, first.Score);

        bool factoryCalled = false;
        var again = ledger.Commit("e1", () => { factoryCalled = true; return MangalicaDeath("e1", 10, "catB"); }, out bool credited2);
        Assert.False(credited2);
        Assert.False(factoryCalled);
        Assert.Same(first, again);
        Assert.Equal(125L, again.Score);
        Assert.Equal(125L, ledger.TotalScore);

        // загрузка из сохранённого текста в чистый реестр: те же 125, каталог B не читается
        var fresh = new ScoreTagLedger();
        var restored = fresh.Restore(stored);
        Assert.Equal(125L, restored.Score);
        Assert.Equal("catA", restored.CatalogVersion);
        var replay = fresh.Commit("e1", () => throw new InvalidOperationException("catalog must not be read"), out bool c3);
        Assert.False(c3);
        Assert.Equal(125L, replay.Score);

        // подстановка +10 дала бы 131, округление сначала до сотых — 126
        Assert.Equal(131L, ScoreTagSnapshot.Create(MangalicaDeath("x", 10, "catB")).Score);
        Assert.Equal(126, (int)Math.Round(Math.Round(140 * 1.55 * 0.45 * 1.20 * 1.02 * 1.05, 2), MidpointRounding.AwayFromZero));
    }

    [Fact]
    public void NewEventId_IsPaidSeparately_EvenWithSameInputs()
    {
        var ledger = new ScoreTagLedger();
        ledger.Commit("e1", () => MangalicaDeath("e1"), out bool a);
        ledger.Commit("e2", () => MangalicaDeath("e2"), out bool b);
        Assert.True(a);
        Assert.True(b);
        Assert.Equal(250L, ledger.TotalScore);
        Assert.Equal(2, ledger.Count);
    }

    [Fact]
    public void Ledger_RejectsMismatchedEventIdAndKeepsTotal()
    {
        var ledger = new ScoreTagLedger();
        ledger.Commit("e1", () => MangalicaDeath("e1"), out _);
        Assert.Throws<ScoreTagValidationException>(() => ledger.Commit("e2", () => MangalicaDeath("other"), out _));
        Assert.Throws<ScoreTagValidationException>(() => ledger.Commit("", () => MangalicaDeath("e3"), out _));
        Assert.Throws<ScoreTagValidationException>(() => ledger.Commit("e4", () => { var i = MangalicaDeath("e4"); i.Stage = 0; return i; }, out _));
        Assert.Equal(125L, ledger.TotalScore);
        Assert.Equal(1, ledger.Count);
        Assert.False(ledger.TryGet("e2", out _));
        Assert.True(ledger.TryGet("e1", out var s));
        Assert.Equal(125L, s.Score);
    }

    [Fact]
    public void Ledger_ReplayError_LeavesTotalUnchanged()
    {
        var ledger = new ScoreTagLedger();
        ledger.Commit("e1", () => MangalicaDeath("e1"), out _);
        string tampered = ScoreTagSnapshot.Create(MangalicaDeath("e9")).Serialize().Replace("score=125", "score=200");
        Assert.Throws<ScoreTagReplayException>(() => ledger.Restore(tampered));
        string unknown = ScoreTagSnapshot.Create(MangalicaDeath("e9")).Serialize().Replace("snapshot_version=1", "snapshot_version=7");
        Assert.Throws<ScoreTagReplayException>(() => ledger.Restore(unknown));
        Assert.Equal(125L, ledger.TotalScore);
        Assert.Equal(1, ledger.Count);
    }

    [Fact]
    public void Ledger_Restore_ConflictingSnapshotForSameEvent_IsReplayError()
    {
        var ledger = new ScoreTagLedger();
        ledger.Commit("e1", () => MangalicaDeath("e1", 5), out _);
        string other = ScoreTagSnapshot.Create(MangalicaDeath("e1", 10)).Serialize();
        Assert.Throws<ScoreTagReplayException>(() => ledger.Restore(other));
        string same = ScoreTagSnapshot.Create(MangalicaDeath("e1", 5)).Serialize();
        Assert.Equal(125L, ledger.Restore(same).Score);
        Assert.Equal(125L, ledger.TotalScore);
    }

    [Fact]
    public void Snapshot_IsImmutable_TraitsListIsReadOnly()
    {
        var inputs = MangalicaDeath();
        var s = ScoreTagSnapshot.Create(inputs);
        inputs.Traits = new[] { new ScoreTagTrait("trait.t3", 99) };
        inputs.BaseEscapeScore = 1;
        Assert.Equal(125L, s.Score);
        Assert.Equal(5, s.Traits[0].BonusCenti);
        Assert.IsNotType<ScoreTagTrait[]>(s.Traits);
    }
}
