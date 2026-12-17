using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>Result of trying to start an action that spends body resources (R10).</summary>
    public enum BodyActionResult
    {
        Started = 0,
        Busy = 1,
        OnCooldown = 2,
        NotEnoughWeight = 3,
        NotEnoughStamina = 4
    }

    /// <summary>
    /// Deterministic body resources of one pig (killtest-spec R10, ZR-12): weight, stamina,
    /// ability cost and cooldown. All times are sim ticks (<see cref="SimTick.Hz"/>).
    /// Fatigue-tier / weight / satiety multipliers come from <see cref="PigFatigueModel"/>
    /// as <see cref="StaminaMultipliers"/> arguments; this class never reads them itself.
    /// A rejected call never changes state.
    /// </summary>
    public sealed class BodyResources
    {
        public const double DefaultStaminaMax = 100.0;
        public const double DefaultFeedWeightGainKg = 1.0;
        public const double DefaultAbilityWeightCostKg = 0.5;
        public const double DefaultAbilityStaminaCost = 20.0;
        public const double DefaultAbilityCooldownSeconds = 30.0;

        public double StaminaMax { get; }
        public double FeedWeightGainKg { get; }
        public double AbilityWeightCostKg { get; }
        public double AbilityStaminaCost { get; }
        public int AbilityCooldownTicks { get; }
        /// <summary>Base stamina regeneration per second (value not fixed by the spec, set by caller).</summary>
        public double StaminaRegenPerSecond { get; }
        public bool StrictPaidAbility { get; }

        public double Weight { get; private set; }
        public double Stamina { get; private set; }
        public int ActionTicksRemaining { get; private set; }
        public int CooldownTicksRemaining { get; private set; }

        public bool IsActing => ActionTicksRemaining > 0;

        private readonly HashSet<string> _processedFeedEventIds = new HashSet<string>(StringComparer.Ordinal);
        private readonly HashSet<string> _processedRecoveryEventIds = new HashSet<string>(StringComparer.Ordinal);
        private readonly HashSet<int> _fedCalendarDays = new HashSet<int>();

        public BodyResources(
            double initialWeightKg,
            double staminaRegenPerSecond,
            double staminaMax = DefaultStaminaMax,
            double feedWeightGainKg = DefaultFeedWeightGainKg,
            double abilityWeightCostKg = DefaultAbilityWeightCostKg,
            double abilityStaminaCost = DefaultAbilityStaminaCost,
            double abilityCooldownSeconds = DefaultAbilityCooldownSeconds,
            bool strictPaidAbility = false)
        {
            RequireNonNegative(initialWeightKg, nameof(initialWeightKg));
            RequireNonNegative(staminaRegenPerSecond, nameof(staminaRegenPerSecond));
            RequireNonNegative(staminaMax, nameof(staminaMax));
            RequireNonNegative(feedWeightGainKg, nameof(feedWeightGainKg));
            if (strictPaidAbility)
            {
                RequirePositive(abilityWeightCostKg, nameof(abilityWeightCostKg));
                RequirePositive(abilityStaminaCost, nameof(abilityStaminaCost));
            }
            else
            {
                RequireNonNegative(abilityWeightCostKg, nameof(abilityWeightCostKg));
                RequireNonNegative(abilityStaminaCost, nameof(abilityStaminaCost));
            }
            RequireNonNegative(abilityCooldownSeconds, nameof(abilityCooldownSeconds));

            Weight = initialWeightKg;
            StaminaRegenPerSecond = staminaRegenPerSecond;
            StaminaMax = staminaMax;
            Stamina = staminaMax;
            FeedWeightGainKg = feedWeightGainKg;
            AbilityWeightCostKg = abilityWeightCostKg;
            AbilityStaminaCost = abilityStaminaCost;
            AbilityCooldownTicks = checked((int)Math.Round(abilityCooldownSeconds * SimTick.Hz));
            StrictPaidAbility = strictPaidAbility;
        }

        /// <summary>
        /// Creates a <see cref="BodyResources"/> instance enforcing strictly positive paid-ability
        /// weight and stamina costs (R1).
        /// </summary>
        public static BodyResources CreateWithPaidAbility(
            double initialWeightKg,
            double staminaRegenPerSecond,
            double staminaMax = DefaultStaminaMax,
            double feedWeightGainKg = DefaultFeedWeightGainKg,
            double abilityWeightCostKg = DefaultAbilityWeightCostKg,
            double abilityStaminaCost = DefaultAbilityStaminaCost,
            double abilityCooldownSeconds = DefaultAbilityCooldownSeconds)
            => new BodyResources(
                initialWeightKg,
                staminaRegenPerSecond,
                staminaMax,
                feedWeightGainKg,
                abilityWeightCostKg,
                abilityStaminaCost,
                abilityCooldownSeconds,
                strictPaidAbility: true);

        /// <summary>Feeding adds <see cref="FeedWeightGainKg"/> to weight.</summary>
        public void Feed() => Weight += FeedWeightGainKg;

        /// <summary>
        /// Idempotent feeding event (R3): deduplicates by <paramref name="eventId"/> and allows at most
        /// one feeding per <paramref name="calendarDay"/>. Returns <see langword="false"/> without
        /// changing state on duplicate delivery or same-day repeat.
        /// </summary>
        public bool TryFeed(string eventId, int calendarDay)
        {
            RequireEventId(eventId, nameof(eventId));
            if (calendarDay < 0)
                throw new ArgumentOutOfRangeException(nameof(calendarDay), calendarDay, "Calendar day must be non-negative.");

            if (_processedFeedEventIds.Contains(eventId) || _fedCalendarDays.Contains(calendarDay))
                return false;

            _processedFeedEventIds.Add(eventId);
            _fedCalendarDays.Add(calendarDay);
            Weight += FeedWeightGainKg;
            return true;
        }

        /// <summary>
        /// Idempotent stamina recovery event (R3): deduplicates by <paramref name="eventId"/> and clamps
        /// stamina to <see cref="StaminaMax"/>. Returns <see langword="false"/> without changing state
        /// on duplicate delivery.
        /// </summary>
        public bool TryRecoverStamina(string eventId, double amount)
        {
            RequireEventId(eventId, nameof(eventId));
            RequireNonNegative(amount, nameof(amount));

            if (!_processedRecoveryEventIds.Add(eventId))
                return false;

            Stamina = Math.Min(StaminaMax, Stamina + amount);
            return true;
        }

        /// <summary>
        /// Uses the ability: spends weight and stamina (stamina cost scaled by <paramref name="costMultiplier"/>),
        /// starts the cooldown and an action of <paramref name="actionTicks"/> ticks.
        /// </summary>
        public BodyActionResult TryUseAbility(double costMultiplier, int actionTicks)
        {
            ValidateCostMultiplier(costMultiplier);
            if (actionTicks < 0) throw new ArgumentOutOfRangeException(nameof(actionTicks));

            double staminaCost = AbilityStaminaCost * costMultiplier;
            return TryApplyAbilityCost(AbilityWeightCostKg, staminaCost, AbilityCooldownTicks, actionTicks);
        }

        internal void ValidateCostMultiplier(double costMultiplier)
        {
            if (StrictPaidAbility)
                RequirePositive(costMultiplier, nameof(costMultiplier));
            else
                RequireNonNegative(costMultiplier, nameof(costMultiplier));
        }

        internal BodyActionResult TryApplyAbilityCost(
            double weightCostKg,
            double staminaCost,
            int cooldownTicks,
            int actionTicks = 0)
        {
            if (StrictPaidAbility)
            {
                RequirePositive(weightCostKg, nameof(weightCostKg));
                RequirePositive(staminaCost, nameof(staminaCost));
            }
            else
            {
                RequireNonNegative(weightCostKg, nameof(weightCostKg));
                RequireNonNegative(staminaCost, nameof(staminaCost));
            }
            if (cooldownTicks < 0) throw new ArgumentOutOfRangeException(nameof(cooldownTicks));
            if (actionTicks < 0) throw new ArgumentOutOfRangeException(nameof(actionTicks));

            if (IsActing) return BodyActionResult.Busy;
            if (CooldownTicksRemaining > 0) return BodyActionResult.OnCooldown;
            if (Weight < weightCostKg) return BodyActionResult.NotEnoughWeight;
            if (Stamina < staminaCost) return BodyActionResult.NotEnoughStamina;

            Weight = Math.Max(0.0, Weight - weightCostKg);
            Stamina = Math.Max(0.0, Stamina - staminaCost);
            CooldownTicksRemaining = cooldownTicks;
            ActionTicksRemaining = actionTicks;
            return BodyActionResult.Started;
        }

        internal void AdvanceCooldownTicks(int ticks)
        {
            if (ticks < 0)
                throw new ArgumentOutOfRangeException(nameof(ticks), ticks, "Ticks must be non-negative.");

            CooldownTicksRemaining = Math.Max(0, CooldownTicksRemaining - ticks);
        }

        /// <summary>Starts an ordinary action: spends stamina only, never weight.</summary>
        public BodyActionResult TryBeginAction(double staminaCost, double costMultiplier, int actionTicks)
        {
            RequireNonNegative(staminaCost, nameof(staminaCost));
            RequireNonNegative(costMultiplier, nameof(costMultiplier));
            if (actionTicks < 0) throw new ArgumentOutOfRangeException(nameof(actionTicks));

            if (IsActing) return BodyActionResult.Busy;
            double cost = staminaCost * costMultiplier;
            if (Stamina < cost) return BodyActionResult.NotEnoughStamina;

            Stamina = Math.Max(0.0, Stamina - cost);
            ActionTicksRemaining = actionTicks;
            return BodyActionResult.Started;
        }

        /// <summary>
        /// Advances one sim tick. Stamina regenerates (scaled by <paramref name="regenMultiplier"/>)
        /// only when no action is in progress.
        /// </summary>
        public void Tick(double regenMultiplier)
        {
            RequireNonNegative(regenMultiplier, nameof(regenMultiplier));

            if (CooldownTicksRemaining > 0) CooldownTicksRemaining--;
            if (ActionTicksRemaining > 0)
            {
                ActionTicksRemaining--;
                return;
            }

            Stamina = Math.Min(StaminaMax, Stamina + StaminaRegenPerSecond * regenMultiplier * SimTick.SecondsPerTick);
        }

        /// <summary>Stable FNV-1a hash of the full state (bit patterns of doubles, fixed order).</summary>
        public ulong ComputeStateHash()
        {
            ulong h = StableHash.FnvOffsetBasis;
            h = Fold(h, (ulong)BitConverter.DoubleToInt64Bits(Weight));
            h = Fold(h, (ulong)BitConverter.DoubleToInt64Bits(Stamina));
            h = Fold(h, (ulong)ActionTicksRemaining);
            h = Fold(h, (ulong)CooldownTicksRemaining);
            h = Fold(h, (ulong)_processedFeedEventIds.Count);
            h = Fold(h, (ulong)_processedRecoveryEventIds.Count);
            h = Fold(h, (ulong)_fedCalendarDays.Count);
            return h;
        }

        private static ulong Fold(ulong hash, ulong value)
        {
            Span<byte> buf = stackalloc byte[8];
            for (int i = 0; i < 8; i++) buf[i] = (byte)(value >> (8 * i));
            return StableHash.Fnv1a64(buf, hash);
        }

        private static void RequireNonNegative(double v, string name)
        {
            if (double.IsNaN(v) || double.IsInfinity(v) || v < 0.0)
                throw new ArgumentOutOfRangeException(name, v, "Value must be finite and non-negative.");
        }

        private static void RequirePositive(double v, string name)
        {
            if (double.IsNaN(v) || double.IsInfinity(v) || v <= 0.0)
                throw new ArgumentOutOfRangeException(name, v, "Paid ability cost must be finite and strictly positive.");
        }

        private static void RequireEventId(string eventId, string name)
        {
            if (string.IsNullOrWhiteSpace(eventId))
                throw new ArgumentException("Event id must be non-empty.", name);
        }
    }
}
