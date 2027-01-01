using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;

namespace Sim.Core
{
    public enum RunOutcome
    {
        Escape = 0,
        Death = 1,
        Slaughter = 2
    }

    public enum EscapeAttemptOutcome
    {
        Escaped = 0,
        Returned = 1,
        Died = 2
    }

    public readonly struct StageDayWindow
    {
        public int Stage { get; }
        public int StartDayInclusive { get; }
        public int EndDayExclusive { get; }

        public StageDayWindow(int stage, int startDayInclusive, int endDayExclusive)
        {
            Stage = stage;
            StartDayInclusive = startDayInclusive;
            EndDayExclusive = endDayExclusive;
        }

        public bool ContainsDay(int day) => day >= StartDayInclusive && day < EndDayExclusive;
    }

    public readonly struct RunScoreBreakdown
    {
        public RunOutcome Outcome { get; }
        public int Stage { get; }
        public double BaseScore { get; }
        public double StageClearBonus { get; }
        public double FullPathBonus { get; }
        public double StageMultiplier { get; }
        public double OutcomeFactor { get; }
        public double BreedMultiplier { get; }
        public double GenerationMultiplier { get; }
        public double TraitMultiplier { get; }
        public double TotalPlayerMultiplier { get; }
        public double RawScore { get; }
        public int RoundedScore { get; }

        public RunScoreBreakdown(
            RunOutcome outcome,
            int stage,
            double baseScore,
            double stageClearBonus,
            double fullPathBonus,
            double stageMultiplier,
            double outcomeFactor,
            double breedMultiplier,
            double generationMultiplier,
            double traitMultiplier,
            double totalPlayerMultiplier,
            double rawScore,
            int roundedScore)
        {
            Outcome = outcome;
            Stage = stage;
            BaseScore = baseScore;
            StageClearBonus = stageClearBonus;
            FullPathBonus = fullPathBonus;
            StageMultiplier = stageMultiplier;
            OutcomeFactor = outcomeFactor;
            BreedMultiplier = breedMultiplier;
            GenerationMultiplier = generationMultiplier;
            TraitMultiplier = traitMultiplier;
            TotalPlayerMultiplier = totalPlayerMultiplier;
            RawScore = rawScore;
            RoundedScore = roundedScore;
        }
    }

    /// <summary>Immutable inputs for one final event. Replay never reads the live catalog.</summary>
    public sealed class RunScoreSnapshot
    {
        public int FormulaVersion { get; } = 1;
        public string EventId { get; }
        public string CatalogVersion { get; }
        public string BreedId { get; }
        public MetaProgressionMode Mode { get; }
        public RunOutcome Outcome { get; }
        public int Stage { get; }
        public IReadOnlyDictionary<string, int> Traits { get; }
        public int BreedMultCenti { get; }
        public int GenerationMultCenti { get; }
        public int TraitMultCenti { get; }
        public int StageMultCenti { get; }
        public int DeathScoreFactorCenti { get; }
        public double BaseScore { get; }
        public double StageClearBonus { get; }
        public double FullPathBonus { get; }
        public int Score { get; }

        internal RunScoreSnapshot(string eventId, string catalogVersion, RunOutcome outcome, int stage,
            ResolvedLoadout loadout, int breedMultCenti, int generationMultCenti, ScoringConfig config)
        {
            if (string.IsNullOrWhiteSpace(eventId)) throw new ArgumentException(nameof(eventId));
            if (string.IsNullOrWhiteSpace(catalogVersion)) throw new ArgumentException(nameof(catalogVersion));
            if (loadout == null) throw new ArgumentNullException(nameof(loadout));
            if (breedMultCenti < 100) throw new ArgumentOutOfRangeException(nameof(breedMultCenti));
            if (generationMultCenti < 100) throw new ArgumentOutOfRangeException(nameof(generationMultCenti));

            EventId = eventId;
            CatalogVersion = catalogVersion;
            BreedId = loadout.BreedId;
            Mode = loadout.Mode;
            Outcome = outcome;
            Stage = stage;
            var bonuses = loadout.CaptureTraits();
            Traits = new ReadOnlyDictionary<string, int>(bonuses);
            TraitMultCenti = ResolvedLoadout.ComputeTraitMult(bonuses);
            BreedMultCenti = breedMultCenti;
            GenerationMultCenti = generationMultCenti;
            StageMultCenti = ToCenti(config.GetStageMultiplier(stage));
            DeathScoreFactorCenti = ToCenti(config.DeathScoreFactor);
            BaseScore = config.BaseEscapeScore;
            StageClearBonus = outcome == RunOutcome.Escape ? config.StageClearBonus * (stage - 1) : 0;
            FullPathBonus = outcome == RunOutcome.Escape && stage == RunScoringCalculator.MaxStage
                ? config.FullPathBonus : 0;
            Score = Replay().RoundedScore;
        }

        private static int ToCenti(double value)
        {
            int centi = checked((int)((decimal)value * 100));
            if (centi / 100.0 != value) throw new ArgumentOutOfRangeException(nameof(value));
            return centi;
        }

        public RunScoreBreakdown Replay() => FormulaVersion switch
        {
            1 => RunScoringCalculator.CalculateV1(Outcome, Stage, BaseScore, StageClearBonus, FullPathBonus,
                StageMultCenti / 100m, Outcome == RunOutcome.Escape ? 1m : DeathScoreFactorCenti / 100m,
                BreedMultCenti / 100m, GenerationMultCenti / 100m, TraitMultCenti / 100m),
            _ => throw new NotSupportedException("Unknown scoring formula.")
        };
    }

    public readonly struct EscapeAttemptResult
    {
        public EscapeAttemptOutcome Outcome { get; }
        public int Stage { get; }
        public int PreviousAlertLevel { get; }
        public int NextAlertLevel { get; }
        public double SuccessProbability { get; }
        public double FailDeathProbability { get; }
        public float EscapeRoll { get; }
        public float? FailRoll { get; }

        public EscapeAttemptResult(
            EscapeAttemptOutcome outcome,
            int stage,
            int previousAlertLevel,
            int nextAlertLevel,
            double successProbability,
            double failDeathProbability,
            float escapeRoll,
            float? failRoll)
        {
            Outcome = outcome;
            Stage = stage;
            PreviousAlertLevel = previousAlertLevel;
            NextAlertLevel = nextAlertLevel;
            SuccessProbability = successProbability;
            FailDeathProbability = failDeathProbability;
            EscapeRoll = escapeRoll;
            FailRoll = failRoll;
        }
    }

    public sealed class ScoringConfig
    {
        public static ScoringConfig Default { get; } = new ScoringConfig();

        public int MaxFarmDays { get; }
        public double BaseEscapeScore { get; }
        public double DeathScoreFactor { get; }
        public double StageClearBonus { get; }
        public double FullPathBonus { get; }
        public double AlertFailPenalty { get; }
        public double AlertDeathPenalty { get; }
        public double SlaughterWeightKg { get; }
        public double MinEscapeSuccessProb { get; }
        public double MaxEscapeSuccessProb { get; }

        private readonly double[] _stageMultipliers;
        private readonly double[] _escapeSuccessProbs;
        private readonly double[] _failDeathProbs;
        private readonly double[] _baseDeathProbs;

        public ScoringConfig(
            int maxFarmDays = 180,
            double baseEscapeScore = 140.0,
            double deathScoreFactor = 0.45,
            double stageClearBonus = 25.0,
            double fullPathBonus = 100.0,
            double alertFailPenalty = 0.045,
            double alertDeathPenalty = 0.04,
            double slaughterWeightKg = 115.0,
            double minEscapeSuccessProb = 0.05,
            double maxEscapeSuccessProb = 0.98,
            double[]? stageMultipliers = null,
            double[]? escapeSuccessProbs = null,
            double[]? failDeathProbs = null,
            double[]? baseDeathProbs = null)
        {
            if (maxFarmDays <= 0) throw new ArgumentOutOfRangeException(nameof(maxFarmDays));
            MaxFarmDays = maxFarmDays;
            BaseEscapeScore = baseEscapeScore;
            DeathScoreFactor = deathScoreFactor;
            StageClearBonus = stageClearBonus;
            FullPathBonus = fullPathBonus;
            AlertFailPenalty = alertFailPenalty;
            AlertDeathPenalty = alertDeathPenalty;
            SlaughterWeightKg = slaughterWeightKg;
            MinEscapeSuccessProb = minEscapeSuccessProb;
            MaxEscapeSuccessProb = maxEscapeSuccessProb;

            _stageMultipliers = CloneStageArray(stageMultipliers ?? new[] { 1.0, 1.25, 1.55, 2.0 }, nameof(stageMultipliers));
            _escapeSuccessProbs = CloneStageArray(escapeSuccessProbs ?? new[] { 0.55, 0.65, 0.75, 0.85 }, nameof(escapeSuccessProbs));
            _failDeathProbs = CloneStageArray(failDeathProbs ?? new[] { 0.80, 0.75, 0.70, 1.0 }, nameof(failDeathProbs));
            _baseDeathProbs = CloneStageArray(baseDeathProbs ?? new[] { 0.08, 0.11, 0.14, 0.17 }, nameof(baseDeathProbs));
        }

        public double GetStageMultiplier(int stage) => _stageMultipliers[ValidateStageIndex(stage)];
        public double GetEscapeSuccessProb(int stage) => _escapeSuccessProbs[ValidateStageIndex(stage)];
        public double GetFailDeathProb(int stage) => _failDeathProbs[ValidateStageIndex(stage)];
        public double GetBaseDeathProb(int stage) => _baseDeathProbs[ValidateStageIndex(stage)];

        private static int ValidateStageIndex(int stage)
        {
            if (stage < 1 || stage > 4)
            {
                throw new ArgumentOutOfRangeException(nameof(stage), stage, "Stage must be between 1 and 4.");
            }
            return stage - 1;
        }

        private static double[] CloneStageArray(double[] values, string paramName)
        {
            if (values.Length != 4)
            {
                throw new ArgumentException("Stage array must contain exactly 4 elements.", paramName);
            }
            var copy = new double[4];
            Array.Copy(values, copy, 4);
            return copy;
        }
    }

    /// <summary>
    /// Pure deterministic scoring, 180-day stage windows, slaughter weight threshold,
    /// and PCG32-backed escape resolution per ZR-10 and cycle_model.py.
    /// </summary>
    public sealed class RunScoringCalculator
    {
        public const int MinStage = 1;
        public const int MaxStage = 4;
        public const int MaxFarmDays = 180;
        public const string DefaultEscapeStreamName = "escape";

        private static readonly StageDayWindow[] DefaultStageWindows =
        {
            new StageDayWindow(1, 0, 28),
            new StageDayWindow(2, 28, 70),
            new StageDayWindow(3, 70, 110),
            new StageDayWindow(4, 110, 180)
        };

        public ScoringConfig Config { get; }

        public RunScoringCalculator(ScoringConfig? config = null)
        {
            Config = config ?? ScoringConfig.Default;
        }

        public static StageDayWindow GetStageWindow(int stage)
        {
            if (stage < MinStage || stage > MaxStage)
            {
                throw new ArgumentOutOfRangeException(nameof(stage), stage, "Stage must be between 1 and 4.");
            }
            return DefaultStageWindows[stage - 1];
        }

        public static int GetStageForDay(int day)
        {
            if (day < 0 || day >= MaxFarmDays)
            {
                throw new ArgumentOutOfRangeException(nameof(day), day, "Day must be in [0, 180).");
            }
            for (int i = 0; i < DefaultStageWindows.Length; i++)
            {
                if (DefaultStageWindows[i].ContainsDay(day))
                {
                    return DefaultStageWindows[i].Stage;
                }
            }
            throw new ArgumentOutOfRangeException(nameof(day), day, "Day must be in [0, 180).");
        }

        public static bool IsDayLimitReached(int day) => day >= MaxFarmDays;

        public double GetSlaughterWeightThresholdKg(double weightScale = 1.0)
        {
            if (double.IsNaN(weightScale) || double.IsInfinity(weightScale) || weightScale <= 0.0)
            {
                throw new ArgumentOutOfRangeException(nameof(weightScale), weightScale, "Weight scale must be positive and finite.");
            }
            return Config.SlaughterWeightKg * weightScale;
        }

        public bool IsSlaughterWeightReached(double weightKg, double weightScale = 1.0)
        {
            if (double.IsNaN(weightKg) || double.IsInfinity(weightKg) || weightKg < 0.0)
            {
                throw new ArgumentOutOfRangeException(nameof(weightKg), weightKg, "Weight must be non-negative and finite.");
            }
            return weightKg >= GetSlaughterWeightThresholdKg(weightScale);
        }

        public RunScoreSnapshot CaptureScore(string eventId, string catalogVersion, RunOutcome outcome,
            int stage, ResolvedLoadout loadout, int breedMultCenti = 100, int generationMultCenti = 100) =>
            new RunScoreSnapshot(eventId, catalogVersion, outcome, stage, loadout,
                breedMultCenti, generationMultCenti, Config);

        public RunScoreBreakdown CalculateScore(
            RunOutcome outcome,
            int stage,
            double breedMult = 1.0,
            double generationMult = 1.0,
            double traitMult = 1.0)
        {
            if (stage < MinStage || stage > MaxStage)
            {
                throw new ArgumentOutOfRangeException(nameof(stage), stage, "Stage must be between 1 and 4.");
            }
            ValidateMultiplier(breedMult, nameof(breedMult));
            ValidateMultiplier(generationMult, nameof(generationMult));
            ValidateMultiplier(traitMult, nameof(traitMult));

            double stageMult = Config.GetStageMultiplier(stage);

            double baseScore = Config.BaseEscapeScore;
            double stageClearBonus = outcome == RunOutcome.Escape ? Config.StageClearBonus * (stage - 1) : 0.0;
            double fullPathBonus = outcome == RunOutcome.Escape && stage == MaxStage ? Config.FullPathBonus : 0.0;
            double outcomeFactor = outcome == RunOutcome.Escape ? 1.0 : Config.DeathScoreFactor;

            return CalculateV1(outcome, stage, baseScore, stageClearBonus, fullPathBonus,
                (decimal)stageMult, (decimal)outcomeFactor, (decimal)breedMult, (decimal)generationMult, (decimal)traitMult);
        }

        internal static RunScoreBreakdown CalculateV1(RunOutcome outcome, int stage, double baseScore,
            double stageClearBonus, double fullPathBonus, decimal stageMult, decimal outcomeFactor,
            decimal breedMult, decimal generationMult, decimal traitMult)
        {
            decimal totalPlayerMult = breedMult * generationMult * traitMult;
            decimal points = (decimal)baseScore + (decimal)stageClearBonus + (decimal)fullPathBonus;
            decimal rawScore = points * stageMult * outcomeFactor * totalPlayerMult;
            int roundedScore = (int)Math.Round(rawScore, 0, MidpointRounding.AwayFromZero);

            return new RunScoreBreakdown(outcome, stage, baseScore, stageClearBonus, fullPathBonus,
                (double)stageMult, (double)outcomeFactor, (double)breedMult, (double)generationMult,
                (double)traitMult, (double)totalPlayerMult, (double)rawScore, roundedScore);
        }

        public double ComputeEscapeSuccessProbability(
            int stage,
            int alertLevel,
            double stealthBonus = 0.0,
            double fatiguePenalty = 0.0,
            double routeExposurePenalty = 0.0)
        {
            if (stage < MinStage || stage > MaxStage)
            {
                throw new ArgumentOutOfRangeException(nameof(stage), stage, "Stage must be between 1 and 4.");
            }
            if (alertLevel < 0)
            {
                throw new ArgumentOutOfRangeException(nameof(alertLevel), alertLevel, "Alert level must be non-negative.");
            }

            double raw = Config.GetEscapeSuccessProb(stage)
                - alertLevel * Config.AlertFailPenalty
                + stealthBonus
                - fatiguePenalty
                - routeExposurePenalty;

            return Clamp(raw, Config.MinEscapeSuccessProb, Config.MaxEscapeSuccessProb);
        }

        public double ComputeDailyDeathProbability(int stage, int alertLevel, int stageDaysCount)
        {
            if (stage < MinStage || stage > MaxStage)
            {
                throw new ArgumentOutOfRangeException(nameof(stage), stage, "Stage must be between 1 and 4.");
            }
            if (alertLevel < 0)
            {
                throw new ArgumentOutOfRangeException(nameof(alertLevel), alertLevel, "Alert level must be non-negative.");
            }
            if (stageDaysCount <= 0)
            {
                throw new ArgumentOutOfRangeException(nameof(stageDaysCount), stageDaysCount, "Stage days count must be positive.");
            }

            double raw = Config.GetBaseDeathProb(stage) / stageDaysCount
                + alertLevel * Config.AlertDeathPenalty * 0.35;

            return Clamp(raw, 0.005, 0.95);
        }

        public EscapeAttemptResult ResolveEscapeAttempt(
            int stage,
            int alertLevel,
            RngStreams streams,
            string streamName = DefaultEscapeStreamName,
            double stealthBonus = 0.0,
            double fatiguePenalty = 0.0,
            double routeExposurePenalty = 0.0)
        {
            if (streams == null) throw new ArgumentNullException(nameof(streams));
            if (string.IsNullOrEmpty(streamName)) throw new ArgumentException("Stream name must not be empty.", nameof(streamName));

            return ResolveEscapeAttempt(
                stage,
                alertLevel,
                streams.Get(streamName),
                stealthBonus,
                fatiguePenalty,
                routeExposurePenalty);
        }

        public EscapeAttemptResult ResolveEscapeAttempt(
            int stage,
            int alertLevel,
            Pcg32 rng,
            double stealthBonus = 0.0,
            double fatiguePenalty = 0.0,
            double routeExposurePenalty = 0.0)
        {
            if (rng == null) throw new ArgumentNullException(nameof(rng));

            double successProb = ComputeEscapeSuccessProbability(
                stage,
                alertLevel,
                stealthBonus,
                fatiguePenalty,
                routeExposurePenalty);

            float escapeRoll = rng.NextFloat01();
            if (escapeRoll < successProb)
            {
                return new EscapeAttemptResult(
                    EscapeAttemptOutcome.Escaped,
                    stage,
                    alertLevel,
                    alertLevel,
                    successProb,
                    0.0,
                    escapeRoll,
                    null);
            }

            double failDeathProb = Clamp(Config.GetFailDeathProb(stage), 0.0, 1.0);
            if (IsDeathCertainOnFailure(stage, failDeathProb))
            {
                return new EscapeAttemptResult(
                    EscapeAttemptOutcome.Died,
                    stage,
                    alertLevel,
                    alertLevel,
                    successProb,
                    failDeathProb,
                    escapeRoll,
                    null);
            }

            float failRoll = rng.NextFloat01();
            int nextAlert = alertLevel + 1;
            if (failRoll < failDeathProb)
            {
                return new EscapeAttemptResult(
                    EscapeAttemptOutcome.Died,
                    stage,
                    alertLevel,
                    nextAlert,
                    successProb,
                    failDeathProb,
                    escapeRoll,
                    failRoll);
            }

            return new EscapeAttemptResult(
                EscapeAttemptOutcome.Returned,
                stage,
                alertLevel,
                nextAlert,
                successProb,
                failDeathProb,
                escapeRoll,
                failRoll);
        }

        internal static bool IsDeathCertainOnFailure(int stage, double failDeathProb) =>
            stage == MaxStage || failDeathProb >= 1.0;

        private static void ValidateMultiplier(double value, string paramName)
        {
            if (double.IsNaN(value) || double.IsInfinity(value) || value < 1.0)
            {
                throw new ArgumentOutOfRangeException(paramName, value, "Scoring multipliers must be finite and >= 1.0.");
            }
        }

        private static double Clamp(double value, double min, double max)
        {
            if (value < min) return min;
            if (value > max) return max;
            return value;
        }
    }
}
