using System;

namespace Sim.Core
{
    /// <summary>
    /// Couples day fatigue (<see cref="FatigueSpan"/>, <see cref="PigFatigueModel"/>) with
    /// <see cref="BodyResources"/> at the 30 Hz simulation tick (killtest-spec R10-R12, ZR-11).
    /// Classifies weight and satiety from current state, feeds the resulting cost and regen
    /// multipliers into actions, abilities and ticks, and never invents stamina or satiety rates.
    /// </summary>
    public sealed class PigExertion
    {
        public BodyResources Resources { get; }
        public DayPhaseClock Clock { get; }
        public double ReferenceWeightKg { get; }

        public double Fatigue { get; private set; }
        public double Satiety { get; private set; }
        public long ElapsedDayTicks { get; private set; }

        public double Weight => Resources.Weight;
        public double Stamina => Resources.Stamina;
        public double StaminaMax => Resources.StaminaMax;
        public int ActionTicksRemaining => Resources.ActionTicksRemaining;
        public int CooldownTicksRemaining => Resources.CooldownTicksRemaining;
        public bool IsActing => Resources.IsActing;

        public PigWeightClass WeightClass => PigFatigueModel.ClassifyWeight(Resources.Weight, ReferenceWeightKg);
        public PigSatietyClass SatietyClass => PigFatigueModel.ClassifySatiety(Satiety);
        public DayPhaseState DayPhaseState => Clock.GetState(ElapsedDayTicks);
        public bool CanSleep => DayPhaseState.CanSleep;
        public StaminaMultipliers CurrentMultipliers =>
            PigFatigueModel.GetStaminaMultipliers(Fatigue, WeightClass, SatietyClass);

        public PigExertion(
            BodyResources resources,
            double referenceWeightKg,
            double initialSatiety,
            DayPhaseClock? clock = null,
            double initialFatigue = PigFatigueModel.MinFatigue,
            long elapsedDayTicks = 0)
        {
            if (resources == null) throw new ArgumentNullException(nameof(resources));
            PigFatigueModel.ClassifyWeight(resources.Weight, referenceWeightKg);
            PigFatigueModel.ClassifySatiety(initialSatiety);
            PigFatigueModel.GetFatigueTierMultipliers(initialFatigue);

            DayPhaseClock resolvedClock = clock ?? CreateDefaultDayClock();
            resolvedClock.GetState(elapsedDayTicks);

            Resources = resources;
            Clock = resolvedClock;
            ReferenceWeightKg = referenceWeightKg;
            Satiety = NormalizeZero(initialSatiety);
            Fatigue = NormalizeZero(initialFatigue);
            ElapsedDayTicks = elapsedDayTicks;
        }

        /// <summary>Creates the standard ZR-11 30 Hz day-phase clock (90s / 90s / 240s / 90s).</summary>
        public static DayPhaseClock CreateDefaultDayClock()
            => new DayPhaseClock(
                SimTick.FromSeconds(PigFatigueModel.FeedingDurationSeconds),
                SimTick.FromSeconds(PigFatigueModel.InspectionDurationSeconds),
                SimTick.FromSeconds(PigFatigueModel.FreedomDurationSeconds),
                SimTick.FromSeconds(PigFatigueModel.CleaningDurationSeconds));

        /// <summary>Updates satiety on [0, 100] without assuming any growth or decay rate.</summary>
        public void SetSatiety(double satiety)
        {
            PigFatigueModel.ClassifySatiety(satiety);
            Satiety = NormalizeZero(satiety);
        }

        /// <summary>Returns the stamina cost of an ordinary action scaled by the current cost multiplier.</summary>
        public double GetEffectiveActionCost(double baseStaminaCost)
        {
            if (double.IsNaN(baseStaminaCost) || double.IsInfinity(baseStaminaCost) || baseStaminaCost < 0.0)
                throw new ArgumentOutOfRangeException(nameof(baseStaminaCost), baseStaminaCost, "Value must be finite and non-negative.");

            return baseStaminaCost * CurrentMultipliers.Cost;
        }

        /// <summary>Returns the stamina cost of the body ability scaled by the current cost multiplier.</summary>
        public double GetEffectiveAbilityStaminaCost()
            => Resources.AbilityStaminaCost * CurrentMultipliers.Cost;

        /// <summary>
        /// Attempts an ordinary action using the current weight, satiety and fatigue cost multiplier.
        /// Cost is checked before deduction; rejection leaves all state unchanged.
        /// </summary>
        public BodyActionResult TryBeginAction(double staminaCost, int actionTicks)
            => Resources.TryBeginAction(staminaCost, CurrentMultipliers.Cost, actionTicks);

        /// <summary>
        /// Attempts the paid ability using the current weight, satiety and fatigue cost multiplier.
        /// Cost and weight are checked before deduction; rejection leaves all state unchanged.
        /// </summary>
        public BodyActionResult TryUseAbility(int actionTicks)
            => Resources.TryUseAbility(CurrentMultipliers.Cost, actionTicks);

        /// <summary>
        /// Feeds the pig by <see cref="BodyResources.FeedWeightGainKg"/>, immediately updating
        /// <see cref="WeightClass"/> while preserving accumulated <see cref="Fatigue"/> (R10, R12).
        /// </summary>
        public void Feed() => Resources.Feed();

        /// <summary>
        /// Idempotent feeding (R3): adds <see cref="BodyResources.FeedWeightGainKg"/> on first delivery
        /// for the event/day, updating <see cref="WeightClass"/> while preserving <see cref="Fatigue"/>.
        /// </summary>
        public bool TryFeed(string eventId, int calendarDay)
            => Resources.TryFeed(eventId, calendarDay);

        /// <summary>Idempotent stamina recovery event forwarded to <see cref="BodyResources"/>.</summary>
        public bool TryRecoverStamina(string eventId, double amount)
            => Resources.TryRecoverStamina(eventId, amount);

        /// <summary>
        /// Advances one simulation tick using the currently stored <see cref="Satiety"/>.
        /// </summary>
        public void Tick(bool isSprinting = false, bool paused = false)
            => Tick(Satiety, isSprinting, paused);

        /// <summary>
        /// Advances one simulation tick with <paramref name="satiety"/>: classifies weight and satiety,
        /// advances day fatigue via <see cref="FatigueSpan"/> (including sprint and phase rate),
        /// and advances <see cref="BodyResources.Tick"/> with the resulting regen multiplier.
        /// When <paramref name="paused"/> is true, inputs are validated and state remains unchanged.
        /// </summary>
        public void Tick(double satiety, bool isSprinting = false, bool paused = false)
        {
            PigSatietyClass satietyClass = PigFatigueModel.ClassifySatiety(satiety);
            if (paused)
                return;

            PigWeightClass weightClass = PigFatigueModel.ClassifyWeight(Resources.Weight, ReferenceWeightKg);
            long nextElapsedTicks = checked(ElapsedDayTicks + 1);
            double nextFatigue = FatigueSpan.Advance(
                Clock,
                ElapsedDayTicks,
                1,
                Fatigue,
                weightClass,
                satietyClass,
                isSprinting,
                paused: false);

            StaminaMultipliers multipliers = PigFatigueModel.GetStaminaMultipliers(
                nextFatigue,
                weightClass,
                satietyClass);

            Resources.Tick(multipliers.Regen);

            Satiety = NormalizeZero(satiety);
            Fatigue = NormalizeZero(nextFatigue);
            ElapsedDayTicks = nextElapsedTicks;
        }

        /// <summary>
        /// Attempts sleep recovery when the day clock has reached free time (R14, R15).
        /// Reduces <see cref="Fatigue"/> by <see cref="PigFatigueModel.SleepRecovery"/> (clamped to 0)
        /// and resets <see cref="ElapsedDayTicks"/> to 0 for the new day.
        /// </summary>
        public bool TrySleep()
        {
            if (!CanSleep)
                return false;

            Fatigue = NormalizeZero(PigFatigueModel.ApplySleepRecovery(Fatigue));
            ElapsedDayTicks = 0;
            return true;
        }

        /// <summary>
        /// Applies an externally authorised sleep recovery (e.g. from <see cref="SleepSession"/>)
        /// and resets <see cref="ElapsedDayTicks"/> to 0 for the new day.
        /// </summary>
        public void ApplySleep(double recovery = PigFatigueModel.SleepRecovery)
        {
            if (double.IsNaN(recovery) || double.IsInfinity(recovery) || recovery < 0.0)
                throw new ArgumentOutOfRangeException(nameof(recovery), recovery, "Sleep recovery must be finite and non-negative.");

            Fatigue = NormalizeZero(Math.Max(PigFatigueModel.MinFatigue, Fatigue - recovery));
            ElapsedDayTicks = 0;
        }

        /// <summary>Stable FNV-1a hash of full exertion and body-resource state.</summary>
        public ulong ComputeStateHash()
        {
            ulong h = StableHash.FnvOffsetBasis;
            h = Fold(h, Resources.ComputeStateHash());
            h = Fold(h, (ulong)BitConverter.DoubleToInt64Bits(ReferenceWeightKg));
            h = Fold(h, (ulong)BitConverter.DoubleToInt64Bits(Fatigue));
            h = Fold(h, (ulong)BitConverter.DoubleToInt64Bits(Satiety));
            h = Fold(h, (ulong)ElapsedDayTicks);
            return h;
        }

        private static double NormalizeZero(double value) => value == 0.0 ? 0.0 : value;

        private static ulong Fold(ulong hash, ulong value)
        {
            Span<byte> buf = stackalloc byte[8];
            for (int i = 0; i < 8; i++) buf[i] = (byte)(value >> (8 * i));
            return StableHash.Fnv1a64(buf, hash);
        }
    }
}
