using System;

namespace Sim.Core
{
    /// <summary>Day cycle phases for fatigue accumulation (ZR-11).</summary>
    public enum FatigueDayPhase
    {
        Feeding = 0,
        Inspection = 1,
        Freedom = 2,
        Cleaning = 3,
        AfterCleaning = 4
    }

    /// <summary>Pig weight classification relative to breed/stage reference weight (ZR-11).</summary>
    public enum PigWeightClass
    {
        Light = 0,
        Normal = 1,
        Heavy = 2
    }

    /// <summary>Pig satiety classification on [0..100] scale (ZR-11).</summary>
    public enum PigSatietyClass
    {
        Hungry = 0,
        Normal = 1,
        Overeaten = 2
    }

    /// <summary>Combined stamina regeneration and cost multipliers.</summary>
    public readonly struct StaminaMultipliers
    {
        public double Regen { get; }
        public double Cost { get; }

        public StaminaMultipliers(double regen, double cost)
        {
            Regen = regen;
            Cost = cost;
        }
    }

    /// <summary>
    /// Pure deterministic model for day fatigue accumulation, weight/satiety classification,
    /// stamina multipliers, and sleep gating/recovery (ZR-11).
    /// </summary>
    public static class PigFatigueModel
    {
        public const double FeedingDurationSeconds = 90.0;
        public const double InspectionDurationSeconds = 90.0;
        public const double FreedomDurationSeconds = 240.0;
        public const double CleaningDurationSeconds = 90.0;
        public const double SleepUnlockSeconds =
            FeedingDurationSeconds + InspectionDurationSeconds + FreedomDurationSeconds + CleaningDurationSeconds;

        public const double FeedingFatiguePerMinute = 2.0;
        public const double InspectionFatiguePerMinute = 4.0;
        public const double FreedomFatiguePerMinute = 5.0;
        public const double CleaningFatiguePerMinute = 4.0;
        public const double AfterCleaningFatiguePerMinute = 5.0;
        public const double SprintExtraFatiguePerMinute = 0.5;

        public const double MinFatigue = 0.0;
        public const double MaxFatigue = 100.0;
        public const double SleepRecovery = 60.0;

        public const double ModerateFatigueThreshold = 40.0;
        public const double SevereFatigueThreshold = 70.0;

        public const double LightWeightUpperRatio = 0.8;
        public const double HeavyWeightLowerRatio = 1.2;

        public const double HungrySatietyUpperBound = 30.0;
        public const double OvereatenSatietyLowerBound = 80.0;
        public const double MaxSatiety = 100.0;

        public static PigWeightClass ClassifyWeight(double weight, double referenceWeight)
        {
            ValidateNonNegativeFinite(weight, nameof(weight));
            if (double.IsNaN(referenceWeight) || double.IsInfinity(referenceWeight) || referenceWeight <= 0.0)
                throw new ArgumentOutOfRangeException(nameof(referenceWeight), referenceWeight, "Reference weight must be finite and positive.");

            double ratio = weight / referenceWeight;
            if (ratio < LightWeightUpperRatio)
                return PigWeightClass.Light;
            if (ratio > HeavyWeightLowerRatio)
                return PigWeightClass.Heavy;
            return PigWeightClass.Normal;
        }

        public static PigSatietyClass ClassifySatiety(double satiety)
        {
            ValidateRangeFinite(satiety, 0.0, MaxSatiety, nameof(satiety));

            if (satiety < HungrySatietyUpperBound)
                return PigSatietyClass.Hungry;
            if (satiety >= OvereatenSatietyLowerBound)
                return PigSatietyClass.Overeaten;
            return PigSatietyClass.Normal;
        }

        public static FatigueDayPhase GetPhaseAtElapsedSeconds(double elapsedDaySeconds)
        {
            ValidateNonNegativeFinite(elapsedDaySeconds, nameof(elapsedDaySeconds));

            double inspectionStart = FeedingDurationSeconds;
            double freedomStart = inspectionStart + InspectionDurationSeconds;
            double cleaningStart = freedomStart + FreedomDurationSeconds;

            if (elapsedDaySeconds < inspectionStart)
                return FatigueDayPhase.Feeding;
            if (elapsedDaySeconds < freedomStart)
                return FatigueDayPhase.Inspection;
            if (elapsedDaySeconds < cleaningStart)
                return FatigueDayPhase.Freedom;
            if (elapsedDaySeconds < SleepUnlockSeconds)
                return FatigueDayPhase.Cleaning;
            return FatigueDayPhase.AfterCleaning;
        }

        public static double GetPhaseRatePerMinute(FatigueDayPhase phase)
        {
            switch (phase)
            {
                case FatigueDayPhase.Feeding:
                    return FeedingFatiguePerMinute;
                case FatigueDayPhase.Inspection:
                    return InspectionFatiguePerMinute;
                case FatigueDayPhase.Freedom:
                    return FreedomFatiguePerMinute;
                case FatigueDayPhase.Cleaning:
                    return CleaningFatiguePerMinute;
                case FatigueDayPhase.AfterCleaning:
                    return AfterCleaningFatiguePerMinute;
                default:
                    throw new ArgumentOutOfRangeException(nameof(phase), phase, "Unknown day phase.");
            }
        }

        public static double GetWeightFatigueMultiplier(PigWeightClass weightClass)
        {
            switch (weightClass)
            {
                case PigWeightClass.Light:
                    return 0.9;
                case PigWeightClass.Normal:
                    return 1.0;
                case PigWeightClass.Heavy:
                    return 1.2;
                default:
                    throw new ArgumentOutOfRangeException(nameof(weightClass), weightClass, "Unknown weight class.");
            }
        }

        public static double GetSatietyFatigueMultiplier(PigSatietyClass satietyClass)
        {
            switch (satietyClass)
            {
                case PigSatietyClass.Hungry:
                    return 1.2;
                case PigSatietyClass.Normal:
                    return 1.0;
                case PigSatietyClass.Overeaten:
                    return 1.1;
                default:
                    throw new ArgumentOutOfRangeException(nameof(satietyClass), satietyClass, "Unknown satiety class.");
            }
        }

        public static StaminaMultipliers GetWeightStaminaMultipliers(PigWeightClass weightClass)
        {
            switch (weightClass)
            {
                case PigWeightClass.Light:
                    return new StaminaMultipliers(1.1, 0.9);
                case PigWeightClass.Normal:
                    return new StaminaMultipliers(1.0, 1.0);
                case PigWeightClass.Heavy:
                    return new StaminaMultipliers(0.85, 1.2);
                default:
                    throw new ArgumentOutOfRangeException(nameof(weightClass), weightClass, "Unknown weight class.");
            }
        }

        public static StaminaMultipliers GetSatietyStaminaMultipliers(PigSatietyClass satietyClass)
        {
            switch (satietyClass)
            {
                case PigSatietyClass.Hungry:
                    return new StaminaMultipliers(0.7, 1.1);
                case PigSatietyClass.Normal:
                    return new StaminaMultipliers(1.0, 1.0);
                case PigSatietyClass.Overeaten:
                    return new StaminaMultipliers(0.85, 1.1);
                default:
                    throw new ArgumentOutOfRangeException(nameof(satietyClass), satietyClass, "Unknown satiety class.");
            }
        }

        public static StaminaMultipliers GetFatigueTierMultipliers(double fatigue)
        {
            ValidateRangeFinite(fatigue, MinFatigue, MaxFatigue, nameof(fatigue));

            if (fatigue >= SevereFatigueThreshold)
                return new StaminaMultipliers(0.65, 1.25);
            if (fatigue >= ModerateFatigueThreshold)
                return new StaminaMultipliers(0.85, 1.1);
            return new StaminaMultipliers(1.0, 1.0);
        }

        public static StaminaMultipliers GetStaminaMultipliers(
            double fatigue,
            PigWeightClass weightClass,
            PigSatietyClass satietyClass)
        {
            StaminaMultipliers tier = GetFatigueTierMultipliers(fatigue);
            StaminaMultipliers weight = GetWeightStaminaMultipliers(weightClass);
            StaminaMultipliers satiety = GetSatietyStaminaMultipliers(satietyClass);

            return new StaminaMultipliers(
                weight.Regen * satiety.Regen * tier.Regen,
                weight.Cost * satiety.Cost * tier.Cost);
        }

        public static double AdvanceFatigue(
            double currentFatigue,
            FatigueDayPhase phase,
            double deltaSeconds,
            PigWeightClass weightClass,
            PigSatietyClass satietyClass,
            bool isSprinting = false)
        {
            ValidateRangeFinite(currentFatigue, MinFatigue, MaxFatigue, nameof(currentFatigue));
            ValidateNonNegativeFinite(deltaSeconds, nameof(deltaSeconds));

            double ratePerMinute = GetPhaseRatePerMinute(phase) + (isSprinting ? SprintExtraFatiguePerMinute : 0.0);
            double multiplier = GetWeightFatigueMultiplier(weightClass) * GetSatietyFatigueMultiplier(satietyClass);
            double deltaFatigue = ratePerMinute * (deltaSeconds / 60.0) * multiplier;
            return ClampFatigue(currentFatigue + deltaFatigue);
        }

        public static double ComputeDayFatigue(
            double elapsedDaySeconds,
            PigWeightClass weightClass,
            PigSatietyClass satietyClass,
            double sprintSeconds = 0.0)
        {
            ValidateNonNegativeFinite(elapsedDaySeconds, nameof(elapsedDaySeconds));
            ValidateNonNegativeFinite(sprintSeconds, nameof(sprintSeconds));
            if (sprintSeconds > elapsedDaySeconds)
                throw new ArgumentOutOfRangeException(nameof(sprintSeconds), sprintSeconds, "Sprint seconds cannot exceed elapsed day seconds.");

            double remaining = elapsedDaySeconds;
            double baseFatigue = 0.0;

            baseFatigue += ConsumePhase(ref remaining, FeedingDurationSeconds, FeedingFatiguePerMinute);
            baseFatigue += ConsumePhase(ref remaining, InspectionDurationSeconds, InspectionFatiguePerMinute);
            baseFatigue += ConsumePhase(ref remaining, FreedomDurationSeconds, FreedomFatiguePerMinute);
            baseFatigue += ConsumePhase(ref remaining, CleaningDurationSeconds, CleaningFatiguePerMinute);
            baseFatigue += remaining * (AfterCleaningFatiguePerMinute / 60.0);
            baseFatigue += sprintSeconds * (SprintExtraFatiguePerMinute / 60.0);

            double multiplier = GetWeightFatigueMultiplier(weightClass) * GetSatietyFatigueMultiplier(satietyClass);
            return ClampFatigue(baseFatigue * multiplier);
        }

        public static bool CanSleep(double elapsedDaySeconds)
        {
            ValidateNonNegativeFinite(elapsedDaySeconds, nameof(elapsedDaySeconds));
            return elapsedDaySeconds >= SleepUnlockSeconds;
        }

        public static double ApplySleepRecovery(double fatigue)
        {
            ValidateRangeFinite(fatigue, MinFatigue, MaxFatigue, nameof(fatigue));
            return ClampFatigue(fatigue - SleepRecovery);
        }

        public static bool TrySleep(double fatigue, double elapsedDaySeconds, out double fatigueAfterSleep)
        {
            ValidateRangeFinite(fatigue, MinFatigue, MaxFatigue, nameof(fatigue));
            if (!CanSleep(elapsedDaySeconds))
            {
                fatigueAfterSleep = fatigue;
                return false;
            }

            fatigueAfterSleep = ApplySleepRecovery(fatigue);
            return true;
        }

        private static double ConsumePhase(ref double remainingSeconds, double phaseDurationSeconds, double ratePerMinute)
        {
            if (remainingSeconds <= 0.0)
                return 0.0;

            double used = remainingSeconds < phaseDurationSeconds ? remainingSeconds : phaseDurationSeconds;
            remainingSeconds -= used;
            return used * (ratePerMinute / 60.0);
        }

        private static double ClampFatigue(double value)
        {
            if (value <= MinFatigue)
                return MinFatigue;
            if (value >= MaxFatigue)
                return MaxFatigue;
            return value;
        }

        private static void ValidateNonNegativeFinite(double value, string paramName)
        {
            if (double.IsNaN(value) || double.IsInfinity(value) || value < 0.0)
                throw new ArgumentOutOfRangeException(paramName, value, "Value must be finite and non-negative.");
        }

        private static void ValidateRangeFinite(double value, double min, double max, string paramName)
        {
            if (double.IsNaN(value) || double.IsInfinity(value) || value < min || value > max)
                throw new ArgumentOutOfRangeException(paramName, value, $"Value must be finite and within [{min}, {max}].");
        }
    }
}
