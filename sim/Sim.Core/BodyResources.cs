using System;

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

        public double Weight { get; private set; }
        public double Stamina { get; private set; }
        public int ActionTicksRemaining { get; private set; }
        public int CooldownTicksRemaining { get; private set; }

        public bool IsActing => ActionTicksRemaining > 0;

        public BodyResources(
            double initialWeightKg,
            double staminaRegenPerSecond,
            double staminaMax = DefaultStaminaMax,
            double feedWeightGainKg = DefaultFeedWeightGainKg,
            double abilityWeightCostKg = DefaultAbilityWeightCostKg,
            double abilityStaminaCost = DefaultAbilityStaminaCost,
            double abilityCooldownSeconds = DefaultAbilityCooldownSeconds)
        {
            RequireNonNegative(initialWeightKg, nameof(initialWeightKg));
            RequireNonNegative(staminaRegenPerSecond, nameof(staminaRegenPerSecond));
            RequireNonNegative(staminaMax, nameof(staminaMax));
            RequireNonNegative(feedWeightGainKg, nameof(feedWeightGainKg));
            RequireNonNegative(abilityWeightCostKg, nameof(abilityWeightCostKg));
            RequireNonNegative(abilityStaminaCost, nameof(abilityStaminaCost));
            RequireNonNegative(abilityCooldownSeconds, nameof(abilityCooldownSeconds));

            Weight = initialWeightKg;
            StaminaRegenPerSecond = staminaRegenPerSecond;
            StaminaMax = staminaMax;
            Stamina = staminaMax;
            FeedWeightGainKg = feedWeightGainKg;
            AbilityWeightCostKg = abilityWeightCostKg;
            AbilityStaminaCost = abilityStaminaCost;
            AbilityCooldownTicks = checked((int)Math.Round(abilityCooldownSeconds * SimTick.Hz));
        }

        /// <summary>Feeding adds <see cref="FeedWeightGainKg"/> to weight.</summary>
        public void Feed() => Weight += FeedWeightGainKg;

        /// <summary>
        /// Uses the ability: spends weight and stamina (stamina cost scaled by <paramref name="costMultiplier"/>),
        /// starts the cooldown and an action of <paramref name="actionTicks"/> ticks.
        /// </summary>
        public BodyActionResult TryUseAbility(double costMultiplier, int actionTicks)
        {
            RequireNonNegative(costMultiplier, nameof(costMultiplier));
            if (actionTicks < 0) throw new ArgumentOutOfRangeException(nameof(actionTicks));

            if (IsActing) return BodyActionResult.Busy;
            if (CooldownTicksRemaining > 0) return BodyActionResult.OnCooldown;
            double staminaCost = AbilityStaminaCost * costMultiplier;
            if (Weight < AbilityWeightCostKg) return BodyActionResult.NotEnoughWeight;
            if (Stamina < staminaCost) return BodyActionResult.NotEnoughStamina;

            Weight = Math.Max(0.0, Weight - AbilityWeightCostKg);
            Stamina = Math.Max(0.0, Stamina - staminaCost);
            CooldownTicksRemaining = AbilityCooldownTicks;
            ActionTicksRemaining = actionTicks;
            return BodyActionResult.Started;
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
    }
}
