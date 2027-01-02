#nullable enable

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text.RegularExpressions;

namespace Pig.Game.Telemetry
{
    public enum RunOutcome { Escape, Death }
    public enum ForkBranch { Service, Yard }
    public enum ForkOutcome { Pass, Fail, Timeout, Error }

    /// <summary>The displayed breakdown is independent of the run result checked against it.</summary>
    public readonly struct RunScoreTag
    {
        public readonly int Stage;
        public readonly RunOutcome Outcome;
        public readonly double BaseEscapeScore, StageMult, OutcomeFactor, BreedMult, GenerationMult,
            TraitMult, TotalPlayerMult, StageClearBonus, FullPathBonus, RawScore;

        public RunScoreTag(int stage, RunOutcome outcome, double baseEscapeScore, double stageMult,
            double outcomeFactor, double breedMult, double generationMult, double traitMult,
            double totalPlayerMult, double stageClearBonus, double fullPathBonus, double rawScore)
        {
            Stage = stage;
            Outcome = outcome;
            BaseEscapeScore = baseEscapeScore;
            StageMult = stageMult;
            OutcomeFactor = outcomeFactor;
            BreedMult = breedMult;
            GenerationMult = generationMult;
            TraitMult = traitMult;
            TotalPlayerMult = totalPlayerMult;
            StageClearBonus = stageClearBonus;
            FullPathBonus = fullPathBonus;
            RawScore = rawScore;
        }
    }

    public readonly struct CountermeasureSlot
    {
        public readonly string SlotId;
        public readonly string VariationId;

        public CountermeasureSlot(string slotId, string variationId)
        {
            SlotId = slotId;
            VariationId = variationId;
        }
    }

    public readonly struct CountermeasureCondition
    {
        public readonly string Id;
        public readonly string SlotId;

        public CountermeasureCondition(string id, string slotId)
        {
            Id = id;
            SlotId = slotId;
        }
    }

    public sealed partial class SessionJournal
    {
        private static readonly Regex IdentifierPattern = new Regex(@"\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\z");
        private static readonly Regex MemoryTagPattern = new Regex(@"\Atag\.[a-z0-9_]+(\.[a-z0-9_]+){0,3}\z");

        public void RecordRunStarted(DateTimeOffset timestamp, int runNumber) =>
            Write("run_started", timestamp, $",\"runNumber\":{Positive(runNumber)}");

        public void RecordControlGranted(DateTimeOffset timestamp, int runNumber) =>
            Write("control_granted", timestamp, $",\"runNumber\":{Positive(runNumber)}");

        public void RecordMemoryObserved(DateTimeOffset timestamp, int runNumber, string escapeTag)
        {
            if (escapeTag == null || !MemoryTagPattern.IsMatch(escapeTag))
                throw new ArgumentException("Invalid memory tag.", nameof(escapeTag));

            Write("memory_observed", timestamp, $",\"runNumber\":{Positive(runNumber)},\"escape_tag\":\"{escapeTag}\"");
        }

        public void RecordPigDied(DateTimeOffset timestamp, int runNumber, string deathReason, int stage, double deathScore)
        {
            Write("pig_died", timestamp,
                $",\"runNumber\":{Positive(runNumber)},\"deathReason\":{Identifier(deathReason)}" +
                $",\"stage\":{Positive(stage)},\"deathScore\":{Metric(deathScore)}");
        }

        public void RecordRunScoreTag(DateTimeOffset timestamp, long seed, string breed, RunOutcome outcome,
            int stage, double rawScore, RunScoreTag tag)
        {
            Write("run_score_tag", timestamp,
                $",\"seed\":{Seed(seed)},\"breed\":{Identifier(breed)},\"outcome\":{Outcome(outcome)}" +
                $",\"stage\":{Positive(stage)},\"raw_score\":{Metric(rawScore)}" +
                $",\"tag\":{{\"stage\":{Positive(tag.Stage)},\"outcome\":{Outcome(tag.Outcome)}" +
                $",\"base_escape_score\":{Metric(tag.BaseEscapeScore)},\"stage_mult\":{Metric(tag.StageMult)}" +
                $",\"outcome_factor\":{Metric(tag.OutcomeFactor)},\"breed_mult\":{Metric(tag.BreedMult)}" +
                $",\"generation_mult\":{Metric(tag.GenerationMult)},\"trait_mult\":{Metric(tag.TraitMult)}" +
                $",\"total_player_mult\":{Metric(tag.TotalPlayerMult)},\"stage_clear_bonus\":{Metric(tag.StageClearBonus)}" +
                $",\"full_path_bonus\":{Metric(tag.FullPathBonus)},\"raw_score\":{Metric(tag.RawScore)}}}");
        }

        public void RecordForkBranchChosen(DateTimeOffset timestamp, long seed, string layoutId, string profileId,
            string farmMemoryId, string contentVersion, ForkBranch branchId, IReadOnlyList<string> routeIds,
            double distanceMeters, double guardExposureSeconds, ForkOutcome outcome, IReadOnlyList<string> errors)
        {
            string branch = branchId switch
            {
                ForkBranch.Service => "service",
                ForkBranch.Yard => "yard",
                _ => throw new ArgumentException("Invalid fork branch.", nameof(branchId))
            };
            string result = outcome switch
            {
                ForkOutcome.Pass => "pass",
                ForkOutcome.Fail => "fail",
                ForkOutcome.Timeout => "timeout",
                ForkOutcome.Error => "error",
                _ => throw new ArgumentException("Invalid fork outcome.", nameof(outcome))
            };
            Write("fork_branch_chosen", timestamp,
                $",\"seed\":{Seed(seed)},\"layoutId\":{Identifier(layoutId)},\"profileId\":{Identifier(profileId)}" +
                $",\"farmMemoryId\":{Identifier(farmMemoryId)},\"contentVersion\":{Identifier(contentVersion)}" +
                $",\"branchId\":\"{branch}\",\"routeIds\":{Items(routeIds, 1, 16, Identifier)}" +
                $",\"distanceMeters\":{Metric(distanceMeters)},\"guardExposureSeconds\":{Metric(guardExposureSeconds)}" +
                $",\"outcome\":\"{result}\",\"errors\":{Items(errors, 0, 32, Identifier)}");
        }

        public void RecordCountermeasureApplied(DateTimeOffset timestamp, long runSeed, string contentVersion,
            string stageId, IReadOnlyList<CountermeasureSlot> slots, IReadOnlyList<CountermeasureCondition> conditions)
        {
            string slotRows = Items(slots, 1, 64, slot =>
                $"{{\"slotId\":{Identifier(slot.SlotId)},\"variationId\":{Identifier(slot.VariationId)}}}");
            string conditionRows = Items(conditions, 0, 8, condition =>
                $"{{\"id\":{Identifier(condition.Id)},\"params\":{{\"slotId\":{Identifier(condition.SlotId)}}}}}");
            Write("countermeasure_applied", timestamp,
                $",\"runSeed\":{Seed(runSeed)},\"contentVersion\":{Identifier(contentVersion)}" +
                $",\"stageId\":{Identifier(stageId)},\"slots\":{slotRows},\"conditions\":{conditionRows}");
        }

        public void RecordGenerationCompared(DateTimeOffset timestamp, long seed, string breed, int generation,
            string unlock, string traitSource, string ability, double weightBefore, double weightAfter,
            double staminaBefore, double staminaAfter, string countermeasure, string route, double time, double noise)
        {
            Write("generation_compared", timestamp,
                $",\"seed\":{Seed(seed)},\"breed\":{Identifier(breed)},\"generation\":{Positive(generation)}" +
                $",\"unlock\":{Identifier(unlock)},\"trait_source\":{Identifier(traitSource)}" +
                $",\"ability\":{Identifier(ability)},\"weight_before\":{Metric(weightBefore)}" +
                $",\"weight_after\":{Metric(weightAfter)},\"stamina_before\":{Metric(staminaBefore)}" +
                $",\"stamina_after\":{Metric(staminaAfter)},\"countermeasure\":{Identifier(countermeasure)}" +
                $",\"route\":{Identifier(route)},\"time\":{Metric(time)},\"noise\":{Metric(noise)}");
        }

        private static string Identifier(string value)
        {
            if (value == null || !IdentifierPattern.IsMatch(value))
                throw new ArgumentException("Invalid gameplay identifier.");
            return $"\"{value}\"";
        }

        private static string Outcome(RunOutcome outcome) => outcome switch
        {
            RunOutcome.Escape => "\"escape\"",
            RunOutcome.Death => "\"death\"",
            _ => throw new ArgumentException("Invalid run outcome.", nameof(outcome))
        };

        private static string Positive(int value)
        {
            if (value < 1)
                throw new ArgumentOutOfRangeException(nameof(value), "Expected a positive integer.");
            return value.ToString(CultureInfo.InvariantCulture);
        }

        private static string Seed(long seed)
        {
            if (seed < 0)
                throw new ArgumentOutOfRangeException(nameof(seed), "Expected a non-negative seed.");
            return seed.ToString(CultureInfo.InvariantCulture);
        }

        private static string Metric(double value)
        {
            if (value < 0 || double.IsNaN(value) || double.IsInfinity(value))
                throw new ArgumentOutOfRangeException(nameof(value), "Expected a finite non-negative metric.");
            return value.ToString("R", CultureInfo.InvariantCulture);
        }

        private static string Items<T>(IReadOnlyList<T> values, int min, int max, Func<T, string> format)
        {
            if (values == null)
                throw new ArgumentNullException(nameof(values));
            int count = values.Count;
            if (count < min || count > max)
                throw new ArgumentException("Invalid gameplay array size.");

            // Read each item once so the bytes written always come from the validated values.
            var items = new string[count];
            for (int i = 0; i < count; i++)
                items[i] = format(values[i]);
            return "[" + string.Join(",", items) + "]";
        }
    }
}
