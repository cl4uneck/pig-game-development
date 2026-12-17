#nullable enable

using System;

namespace Sim.Core
{
    /// <summary>
    /// Binds a <see cref="PigResourceState"/> view to a canonical <see cref="BodyResources"/> instance
    /// and a stamina cost multiplier (R10-R12, R32), so <see cref="BreedLoadoutEvaluator.TryActivateAbility"/>
    /// shares one weight, stamina and cooldown state with feeding and body ticks without double-charging.
    /// </summary>
    public sealed class AbilityResourceBinding
    {
        public BodyResources Body { get; }
        public PigResourceState Resources { get; }
        public double CostMultiplier { get; private set; }

        public AbilityResourceBinding(BodyResources body, double costMultiplier = 1.0)
        {
            Body = body ?? throw new ArgumentNullException(nameof(body));
            body.ValidateCostMultiplier(costMultiplier);
            CostMultiplier = costMultiplier;
            Resources = new PigResourceState(this);
        }

        public void SetCostMultiplier(double costMultiplier)
        {
            Body.ValidateCostMultiplier(costMultiplier);
            CostMultiplier = costMultiplier;
        }

        public void Tick(double regenMultiplier) => Body.Tick(regenMultiplier);

        public void Tick(StaminaMultipliers multipliers)
        {
            Body.ValidateCostMultiplier(multipliers.Cost);
            if (double.IsNaN(multipliers.Regen) || double.IsInfinity(multipliers.Regen) || multipliers.Regen < 0.0)
                throw new ArgumentOutOfRangeException(nameof(multipliers), multipliers.Regen, "Regen multiplier must be finite and non-negative.");

            CostMultiplier = multipliers.Cost;
            Body.Tick(multipliers.Regen);
        }

        public AbilityActivationResult TryActivateAbility(ResolvedLoadout loadout) =>
            BreedLoadoutEvaluator.TryActivateAbility(loadout, Resources);

        public AbilityActivationResult TryActivateAbility(ResolvedLoadout loadout, double costMultiplier) =>
            BreedLoadoutEvaluator.TryActivateAbility(loadout, Resources, costMultiplier);
    }
}
