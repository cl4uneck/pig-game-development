using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using Sim.Core;
using Xunit;

namespace Sim.Core.Tests;

public sealed class AbilityResourceBindingTests
{
    private const int StartTick = 10;
    private static readonly IntVector3Mm Entry = new(500, 0, 1000);
    private static readonly IntVector3Mm Exit = new(1500, 0, 1000);
    private static readonly NoiseSourceCell Source = new(1, 1);
    private static readonly PassageEdgeSpec Gap = new(
        new PassageAddress("yard", "gap"),
        new ClearanceMm(Millimetres("route/small_gap_width_m"), 500),
        new[] { new PassageRequirement(PassageTags.NarrowGap) });

    private static decimal Tunable(string key) => JsonSerializer.Deserialize<JsonElement>(
        File.ReadAllBytes(Path.Combine(RepoPaths.Content, "tunables", key + ".json")))
        .GetProperty("value").GetDecimal();

    private static int Millimetres(string key) => (int)(1000m * Tunable(key));

    private static PigPassageProfile SmallPigProfile() => new(
        "pot_bellied",
        Millimetres("breed/pot_bellied_capsule_width_m"),
        400,
        new EffectivePigPermissions(new[] { PassageTags.NarrowGap }));

    private static AbilityDefinition SqueezeAbility(float? weightCost = null, float? staminaCost = null) => new(
        "squeeze",
        weightCostKg: weightCost ?? (float)Tunable("ability/weight_cost_kg"),
        staminaCost: staminaCost ?? (float)Tunable("ability/stamina_cost"),
        fullCooldownSeconds: (float)Tunable("ability/cooldown_s"),
        overrideDurationSeconds: (float)Tunable("ability/squeeze_time_s"),
        overrideNoise: (float)Tunable("ability/squeeze_noise"));

    private static AbilityDefinition LeverAbility(float? weightCost = null, float? staminaCost = null) => new(
        "lever",
        weightCostKg: weightCost ?? (float)Tunable("ability/weight_cost_kg"),
        staminaCost: staminaCost ?? (float)Tunable("ability/stamina_cost"),
        fullCooldownSeconds: (float)Tunable("ability/cooldown_s"),
        overrideDurationSeconds: (float)Tunable("ability/lever_time_s"),
        overrideNoise: (float)Tunable("ability/lever_noise"));

    private static ResolvedLoadout SqueezeLoadout(int generation = 2, AbilityDefinition? ability = null) =>
        BreedLoadoutEvaluator.ResolveLoadout(
            "pot_bellied",
            generation,
            MetaProgressionMode.Full,
            new TraitDefinition("low_profile", durationMultiplier: (float)Tunable("trait/low_profile_small_gap_time_mult")),
            null,
            ability ?? SqueezeAbility(),
            RngStreams.Create(7, "ability-binding-squeeze"));

    private static ResolvedLoadout LeverLoadout(
        bool broadSnout = false,
        int generation = 2,
        AbilityDefinition? ability = null) =>
        new(
            "large_white",
            generation,
            MetaProgressionMode.Full,
            new[]
            {
                broadSnout
                    ? new TraitDefinition("broad_snout", durationMultiplier: 0.8f, noiseMultiplier: 1.25f)
                    : TraitDefinition.Neutral()
            },
            generation >= 2 ? (ability ?? LeverAbility()) : null,
            null);

    private static BodyResources MakeBody(double initialWeightKg = 10.0, double regenPerSecond = 10.0) =>
        new(
            initialWeightKg,
            staminaRegenPerSecond: regenPerSecond,
            staminaMax: (double)Tunable("body/stamina_max"),
            feedWeightGainKg: (double)Tunable("body/feed_weight_gain_kg"),
            abilityWeightCostKg: (double)Tunable("ability/weight_cost_kg"),
            abilityStaminaCost: (double)Tunable("ability/stamina_cost"),
            abilityCooldownSeconds: (double)Tunable("ability/cooldown_s"));

    private static SmallGapTraversal MakeTraversal(out StageNoiseCounter counter, out StageNoiseReceipt receipt, string eventId = "gap:1")
    {
        counter = new StageNoiseCounter(10m);
        receipt = new StageNoiseReceipt(counter);
        return new SmallGapTraversal(Entry, Exit, receipt, eventId, Source);
    }

    [Fact]
    public void Squeeze_TryStart_DebitsBoundBodyOnce_WithFatigueMultiplier()
    {
        var body = MakeBody(initialWeightKg: 5.0, regenPerSecond: 10.0);
        StaminaMultipliers mult = PigFatigueModel.GetStaminaMultipliers(
            70.0, PigWeightClass.Normal, PigSatietyClass.Normal);
        Assert.Equal(1.25, mult.Cost, 12);

        var binding = new AbilityResourceBinding(body, mult.Cost);
        var traversal = MakeTraversal(out var counter, out var receipt);
        var loadout = SqueezeLoadout();
        float baseS = (float)Tunable("action/small_gap_base_s");
        float baseNoise = (float)Tunable("action/base_noise");

        Assert.True(traversal.TryStart(
            StartTick, Gap, SmallPigProfile(), new PassageWorldContext(),
            loadout, binding.Resources, useSqueeze: true, baseS, baseNoise));

        Assert.Equal(4.5, body.Weight, 12);
        Assert.Equal(75.0, body.Stamina, 12); // 100 - 20 * 1.25, paid once
        Assert.Equal(900, body.CooldownTicksRemaining);
        Assert.Equal(4.5f, binding.Resources.WeightKg);
        Assert.Equal(75f, binding.Resources.Stamina);
        Assert.Equal(30f, binding.Resources.CooldownRemainingSeconds);

        for (int elapsed = 1; elapsed < 240; elapsed++)
            Assert.False(traversal.Tick(StartTick + elapsed));

        Assert.True(traversal.Tick(StartTick + 240));
        Assert.True(traversal.IsComplete);
        Assert.Equal(Exit, traversal.PositionMm);
        Assert.Equal(10m, counter.Noise);
        Assert.Single(receipt.Stimuli);
        Assert.Equal(4.5, body.Weight, 12);
        Assert.Equal(75.0, body.Stamina, 12);
    }

    [Fact]
    public void Lever_Tick_DebitsBoundBodyOnce_AcrossFullHold()
    {
        var body = MakeBody(initialWeightKg: 10.0, regenPerSecond: 10.0);
        StaminaMultipliers mult = PigFatigueModel.GetStaminaMultipliers(
            40.0, PigWeightClass.Normal, PigSatietyClass.Normal);
        Assert.Equal(1.1, mult.Cost, 12);

        var binding = new AbilityResourceBinding(body, mult.Cost);
        var latch = new SnoutLatchInteraction();
        var loadout = LeverLoadout(broadSnout: true);

        int requiredTicks = (int)Math.Ceiling((double)Tunable("ability/lever_time_s") * SimTick.Hz);
        Assert.Equal(240, requiredTicks);

        Assert.Null(latch.Tick(true, true, true, loadout, binding.Resources, useLever: true));
        Assert.Equal(1, latch.HeldTicks);
        Assert.Equal(10.0, body.Weight, 12);
        Assert.Equal(100.0, body.Stamina, 12);
        Assert.Equal(0, body.CooldownTicksRemaining);

        for (int tick = 2; tick < requiredTicks; tick++)
            Assert.Null(latch.Tick(true, true, true, loadout, binding.Resources, useLever: true));

        var opening = latch.Tick(true, true, true, loadout, binding.Resources, useLever: true);
        Assert.True(latch.IsOpen);
        Assert.Equal(31.25f, Assert.IsType<SnoutLatchOpening>(opening).Noise);
        Assert.Equal(9.5, body.Weight, 12);
        Assert.Equal(78.0, body.Stamina, 12); // 100 - 20 * 1.1
        Assert.Equal(900, body.CooldownTicksRemaining);
    }

    [Fact]
    public void FeedingAndRecovery_RecalculateAvailability_WithUpdatedCostMultiplier()
    {
        var body = MakeBody(initialWeightKg: 0.4, regenPerSecond: 0.0);
        var binding = new AbilityResourceBinding(body, costMultiplier: 1.25); // stamina cost = 25
        var loadout = SqueezeLoadout();
        var traversal = MakeTraversal(out _, out _);
        float baseS = (float)Tunable("action/small_gap_base_s");
        float baseNoise = (float)Tunable("action/base_noise");

        ulong hashBeforeWeightFail = body.ComputeStateHash();
        Assert.False(traversal.TryStart(
            StartTick, Gap, SmallPigProfile(), new PassageWorldContext(),
            loadout, binding.Resources, useSqueeze: true, baseS, baseNoise));
        Assert.Equal(hashBeforeWeightFail, body.ComputeStateHash());

        Assert.True(body.TryFeed("feed-day-0", calendarDay: 0));
        Assert.False(body.TryFeed("feed-day-0", calendarDay: 0));
        Assert.Equal(1.4, body.Weight, 12);
        Assert.Equal(1.4f, binding.Resources.WeightKg);

        Assert.True(traversal.TryStart(
            StartTick + 1, Gap, SmallPigProfile(), new PassageWorldContext(),
            loadout, binding.Resources, useSqueeze: true, baseS, baseNoise));
        Assert.Equal(0.9, body.Weight, 12);
        Assert.Equal(75.0, body.Stamina, 12);

        // Drain stamina via ordinary action (spends no weight) and expire cooldown.
        Assert.Equal(BodyActionResult.Started, body.TryBeginAction(51.0, 1.0, 0));
        Assert.Equal(0.9, body.Weight, 12);
        Assert.Equal(24.0, body.Stamina, 12);
        for (int i = 0; i < 900; i++)
            binding.Tick(0.0);
        Assert.Equal(0, body.CooldownTicksRemaining);

        // With CostMultiplier 1.25, lever requires 25 stamina; 24 is rejected without hold or debit.
        var latch = new SnoutLatchInteraction();
        var leverLoadout = LeverLoadout();
        ulong hashBeforeStaminaFail = body.ComputeStateHash();
        Assert.Null(latch.Tick(true, true, true, leverLoadout, binding.Resources, useLever: true));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(hashBeforeStaminaFail, body.ComputeStateHash());

        // Recover 1.0 stamina via idempotent recovery -> 25.0 exact, lever now starts.
        Assert.True(body.TryRecoverStamina("recover-1", 1.0));
        Assert.False(body.TryRecoverStamina("recover-1", 1.0));
        Assert.Equal(25.0, body.Stamina, 12);

        Assert.Null(latch.Tick(true, true, true, leverLoadout, binding.Resources, useLever: true));
        Assert.Equal(1, latch.HeldTicks);
        Assert.Equal(0.9, body.Weight, 12);
        Assert.Equal(25.0, body.Stamina, 12);
        Assert.Equal(0, body.CooldownTicksRemaining);

        int leverTicks = (int)Math.Ceiling((double)Tunable("ability/lever_time_s") * SimTick.Hz);
        for (int tick = 2; tick < leverTicks; tick++)
            Assert.Null(latch.Tick(true, true, true, leverLoadout, binding.Resources, useLever: true));
        Assert.NotNull(latch.Tick(true, true, true, leverLoadout, binding.Resources, useLever: true));
        Assert.Equal(0.4, body.Weight, 12);
        Assert.Equal(0.0, body.Stamina, 12);
        Assert.Equal(900, body.CooldownTicksRemaining);
    }

    [Fact]
    public void ChangingCostMultiplier_RecalculatesLeverAvailabilityImmediately()
    {
        var body = MakeBody(initialWeightKg: 5.0, regenPerSecond: 0.0);
        Assert.Equal(BodyActionResult.Started, body.TryBeginAction(78.0, 1.0, 0)); // 22.0 stamina left
        var binding = new AbilityResourceBinding(body, costMultiplier: 1.25); // needs 25.0
        var latch = new SnoutLatchInteraction();
        var loadout = LeverLoadout();

        ulong before = body.ComputeStateHash();
        Assert.Null(latch.Tick(true, true, true, loadout, binding.Resources, useLever: true));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(before, body.ComputeStateHash());

        binding.SetCostMultiplier(1.1); // needs 22.0 exact
        Assert.Null(latch.Tick(true, true, true, loadout, binding.Resources, useLever: true));
        Assert.Equal(1, latch.HeldTicks);
        Assert.Equal(5.0, body.Weight, 12);
        Assert.Equal(22.0, body.Stamina, 12);
        Assert.Equal(0, body.CooldownTicksRemaining);

        int leverTicks = (int)Math.Ceiling((double)Tunable("ability/lever_time_s") * SimTick.Hz);
        for (int tick = 2; tick < leverTicks; tick++)
            Assert.Null(latch.Tick(true, true, true, loadout, binding.Resources, useLever: true));
        Assert.NotNull(latch.Tick(true, true, true, loadout, binding.Resources, useLever: true));
        Assert.Equal(4.5, body.Weight, 12);
        Assert.Equal(0.0, body.Stamina, 12);
        Assert.Equal(900, body.CooldownTicksRemaining);
    }

    [Fact]
    public void InterruptedLeverHold_SpendsNothing_AndCompletedLeverEnforcesCooldown()
    {
        var body = MakeBody(initialWeightKg: 5.0, regenPerSecond: 10.0);
        var binding = new AbilityResourceBinding(body, costMultiplier: 1.0);
        var latch = new SnoutLatchInteraction();
        var loadout = LeverLoadout();

        Assert.Null(latch.Tick(true, true, true, loadout, binding.Resources, useLever: true));
        Assert.Equal(1, latch.HeldTicks);
        Assert.Equal(5.0, body.Weight, 12);
        Assert.Equal(100.0, body.Stamina, 12);
        Assert.Equal(0, body.CooldownTicksRemaining);

        // Drop contact past grace window -> hold resets, latch stays closed, nothing spent.
        for (int i = 0; i <= SnoutLatchConfig.DefaultContactGraceTicks; i++)
            Assert.Null(latch.Tick(true, hasValidContact: false, true, loadout, binding.Resources, useLever: true));
        Assert.False(latch.IsOpen);
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(5.0, body.Weight, 12);
        Assert.Equal(100.0, body.Stamina, 12);
        Assert.Equal(0, body.CooldownTicksRemaining);

        // Complete the lever hold -> resources charged once and cooldown starts.
        int leverTicks = (int)Math.Ceiling((double)Tunable("ability/lever_time_s") * SimTick.Hz);
        for (int tick = 1; tick < leverTicks; tick++)
            Assert.Null(latch.Tick(true, true, true, loadout, binding.Resources, useLever: true));
        Assert.NotNull(latch.Tick(true, true, true, loadout, binding.Resources, useLever: true));
        Assert.True(latch.IsOpen);
        Assert.Equal(4.5, body.Weight, 12);
        Assert.Equal(80.0, body.Stamina, 12);
        Assert.Equal(900, body.CooldownTicksRemaining);

        binding.Tick(1.0);
        Assert.Equal(899, body.CooldownTicksRemaining);

        // Retrying on a brand-new latch on the next tick is rejected on cooldown.
        ulong hashOnCooldown = body.ComputeStateHash();
        var freshLatch = new SnoutLatchInteraction();
        Assert.Null(freshLatch.Tick(true, true, true, loadout, binding.Resources, useLever: true));
        Assert.Equal(0, freshLatch.HeldTicks);
        Assert.Equal(hashOnCooldown, body.ComputeStateHash());
    }

    [Fact]
    public void SplintPreparation_AndOrdinaryActions_DoNotSpendWeightOrCooldown()
    {
        var body = MakeBody(initialWeightKg: 0.2, regenPerSecond: 10.0);
        var binding = new AbilityResourceBinding(body, costMultiplier: 1.0);
        var latch = new SnoutLatchInteraction(hasInstalledPin: true);
        var leverLoadout = LeverLoadout();
        var prepared = new List<float>();
        latch.PinPrepared += prepared.Add;

        // Even with weight < 0.5 and useLever: true, splint preparation runs 360 ticks without charging weight or cooldown.
        for (int tick = 1; tick < 12 * SimTick.Hz; tick++)
        {
            Assert.Null(latch.Tick(true, true, true, leverLoadout, binding.Resources, useLever: true));
            Assert.Equal(0.2, body.Weight, 12);
            Assert.Equal(100.0, body.Stamina, 12);
            Assert.Equal(0, body.CooldownTicksRemaining);
        }

        Assert.Null(latch.Tick(true, true, true, leverLoadout, binding.Resources, useLever: true));
        Assert.Equal(new[] { 20f }, prepared);
        Assert.False(latch.IsOpen);
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(0.2, body.Weight, 12);
        Assert.Equal(0, body.CooldownTicksRemaining);

        // Opening with lever after splint prep still requires weight >= 0.5; rejection does not start hold.
        ulong beforeOpenReject = body.ComputeStateHash();
        Assert.Null(latch.Tick(true, true, true, leverLoadout, binding.Resources, useLever: true));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(beforeOpenReject, body.ComputeStateHash());

        // Ordinary gap traversal (useSqueeze: false) does not spend weight or touch cooldown.
        var ordinaryGap = MakeTraversal(out _, out _, "gap:ordinary");
        Assert.True(ordinaryGap.TryStart(
            StartTick, Gap, SmallPigProfile(), new PassageWorldContext(),
            SqueezeLoadout(), binding.Resources, useSqueeze: false,
            (float)Tunable("action/small_gap_base_s"), (float)Tunable("action/base_noise")));
        Assert.Equal(0.2, body.Weight, 12);
        Assert.Equal(100.0, body.Stamina, 12);
        Assert.Equal(0, body.CooldownTicksRemaining);

        // Ordinary latch opening (useLever: false) spends no weight even when another ability is on cooldown.
        body.Feed(); // weight = 1.2
        Assert.True(binding.TryActivateAbility(SqueezeLoadout()).Succeeded); // puts body on 900-tick cooldown
        Assert.Equal(0.7, body.Weight, 12);
        Assert.Equal(900, body.CooldownTicksRemaining);

        for (int tick = 1; tick < 12 * SimTick.Hz; tick++)
            Assert.Null(latch.Tick(true, true, true, leverLoadout, binding.Resources, useLever: false));

        var opening = latch.Tick(true, true, true, leverLoadout, binding.Resources, useLever: false);
        Assert.True(latch.IsOpen);
        Assert.Equal(20f, Assert.IsType<SnoutLatchOpening>(opening).Noise);
        Assert.Equal(0.7, body.Weight, 12);
        Assert.Equal(900, body.CooldownTicksRemaining);
    }

    [Fact]
    public void AdjacentTickAndRecreatedTraversalOrBinding_CannotBypassCooldown()
    {
        var body = MakeBody(initialWeightKg: 10.0, regenPerSecond: 10.0);
        var binding1 = new AbilityResourceBinding(body, costMultiplier: 1.0);
        var binding2 = new AbilityResourceBinding(body, costMultiplier: 1.0);
        var squeezeLoadout = SqueezeLoadout();
        var leverLoadout = LeverLoadout();
        float baseS = (float)Tunable("action/small_gap_base_s");
        float baseNoise = (float)Tunable("action/base_noise");

        var gap1 = MakeTraversal(out _, out _, "gap:first");
        Assert.True(gap1.TryStart(
            StartTick, Gap, SmallPigProfile(), new PassageWorldContext(),
            squeezeLoadout, binding1.Resources, useSqueeze: true, baseS, baseNoise));
        Assert.Equal(9.5, body.Weight, 12);
        Assert.Equal(80.0, body.Stamina, 12);
        Assert.Equal(900, body.CooldownTicksRemaining);

        // Same traversal on adjacent tick fails.
        Assert.False(gap1.TryStart(
            StartTick + 1, Gap, SmallPigProfile(), new PassageWorldContext(),
            squeezeLoadout, binding1.Resources, useSqueeze: true, baseS, baseNoise));

        // Recreated SmallGapTraversal with same or second binding on the same BodyResources fails on adjacent tick.
        ulong beforeRecreated = body.ComputeStateHash();
        var gap2 = MakeTraversal(out _, out _, "gap:second");
        Assert.False(gap2.TryStart(
            StartTick + 1, Gap, SmallPigProfile(), new PassageWorldContext(),
            squeezeLoadout, binding1.Resources, useSqueeze: true, baseS, baseNoise));
        Assert.False(gap2.TryStart(
            StartTick + 1, Gap, SmallPigProfile(), new PassageWorldContext(),
            squeezeLoadout, binding2.Resources, useSqueeze: true, baseS, baseNoise));

        // Cross-action on the same pig (SnoutLatchInteraction lever) is also blocked by shared cooldown.
        var latch = new SnoutLatchInteraction();
        Assert.Null(latch.Tick(true, true, true, leverLoadout, binding2.Resources, useLever: true));
        Assert.Equal(0, latch.HeldTicks);
        Assert.Equal(beforeRecreated, body.ComputeStateHash());

        // Advance 899 ticks: cooldown == 1 tick remaining -> still rejected.
        for (int i = 0; i < 899; i++)
            binding1.Tick(1.0);
        Assert.Equal(1, body.CooldownTicksRemaining);
        Assert.True(binding1.Resources.CooldownRemainingSeconds > 0f);
        Assert.False(gap2.TryStart(
            StartTick + 900, Gap, SmallPigProfile(), new PassageWorldContext(),
            squeezeLoadout, binding1.Resources, useSqueeze: true, baseS, baseNoise));
        Assert.Null(latch.Tick(true, true, true, leverLoadout, binding1.Resources, useLever: true));
        Assert.Equal(0, latch.HeldTicks);

        // 900th tick: cooldown expires -> both squeeze (on recreated traversal) or lever can now start.
        binding1.Tick(1.0);
        Assert.Equal(0, body.CooldownTicksRemaining);
        Assert.Equal(0f, binding1.Resources.CooldownRemainingSeconds);
        Assert.True(gap2.TryStart(
            StartTick + 901, Gap, SmallPigProfile(), new PassageWorldContext(),
            squeezeLoadout, binding2.Resources, useSqueeze: true, baseS, baseNoise));
        Assert.Equal(9.0, body.Weight, 12);
        Assert.Equal(80.0, body.Stamina, 12);
        Assert.Equal(900, body.CooldownTicksRemaining);
    }

    [Fact]
    public void BoundaryPrecision_BusyAndStrictPaidAbility_RejectWithoutStateChange()
    {
        // Weight 0.49999999 rounds to 0.5f in single precision, but double BodyResources.Weight < 0.5 must reject.
        var nearWeightBody = MakeBody(initialWeightKg: 0.49999999, regenPerSecond: 10.0);
        var nearWeightBinding = new AbilityResourceBinding(nearWeightBody);
        var nearGap = MakeTraversal(out _, out _, "gap:near");
        ulong nearBefore = nearWeightBody.ComputeStateHash();
        Assert.False(nearGap.TryStart(
            StartTick, Gap, SmallPigProfile(), new PassageWorldContext(),
            SqueezeLoadout(), nearWeightBinding.Resources, useSqueeze: true,
            (float)Tunable("action/small_gap_base_s"), (float)Tunable("action/base_noise")));
        Assert.Equal(nearBefore, nearWeightBody.ComputeStateHash());

        // Busy body (ActionTicksRemaining > 0) rejects paid ability until action finishes.
        var busyBody = MakeBody(initialWeightKg: 5.0, regenPerSecond: 10.0);
        var busyBinding = new AbilityResourceBinding(busyBody);
        Assert.Equal(BodyActionResult.Started, busyBody.TryBeginAction(5.0, 1.0, actionTicks: 3));
        ulong busyBefore = busyBody.ComputeStateHash();
        var busyLatch = new SnoutLatchInteraction();
        Assert.Null(busyLatch.Tick(true, true, true, LeverLoadout(), busyBinding.Resources, useLever: true));
        Assert.Equal(0, busyLatch.HeldTicks);
        Assert.Equal(busyBefore, busyBody.ComputeStateHash());

        for (int i = 0; i < 3; i++)
            busyBinding.Tick(1.0);
        Assert.False(busyBody.IsActing);
        Assert.Null(busyLatch.Tick(true, true, true, LeverLoadout(), busyBinding.Resources, useLever: true));
        Assert.Equal(1, busyLatch.HeldTicks);

        // StrictPaidAbility rejects zero cost multiplier and zero-cost AbilityDefinition without state change.
        var strictBody = BodyResources.CreateWithPaidAbility(10.0, 10.0);
        Assert.ThrowsAny<ArgumentOutOfRangeException>(() => new AbilityResourceBinding(strictBody, costMultiplier: 0.0));
        var strictBinding = new AbilityResourceBinding(strictBody, costMultiplier: 1.0);
        Assert.ThrowsAny<ArgumentOutOfRangeException>(() => strictBinding.SetCostMultiplier(0.0));
        Assert.ThrowsAny<ArgumentOutOfRangeException>(() =>
            BreedLoadoutEvaluator.TryActivateAbility(LeverLoadout(), strictBinding.Resources, 0.0));

        ulong strictBefore = strictBody.ComputeStateHash();
        var zeroCostLever = LeverLoadout(ability: LeverAbility(weightCost: 0f));
        Assert.Null(busyLatch.Tick(true, true, true, zeroCostLever, strictBinding.Resources, useLever: true));
        Assert.Equal(strictBefore, strictBody.ComputeStateHash());
    }

    [Fact]
    public void IdenticalInputSequence_ProducesIdenticalBodyHashAndActionTraces()
    {
        static (ulong BodyHash, List<(double Weight, double Stamina, int Cooldown, bool GapDone, bool LatchOpen)> Trace) Replay()
        {
            var body = MakeBody(initialWeightKg: 0.4, regenPerSecond: 10.0);
            var fatigue = PigFatigueModel.GetStaminaMultipliers(40.0, PigWeightClass.Normal, PigSatietyClass.Normal);
            var binding = new AbilityResourceBinding(body, fatigue.Cost);
            var gap = MakeTraversal(out _, out _, "gap:replay");
            var latch = new SnoutLatchInteraction(hasInstalledPin: true);
            var squeeze = SqueezeLoadout();
            var lever = LeverLoadout(broadSnout: true);
            float baseS = (float)Tunable("action/small_gap_base_s");
            float baseNoise = (float)Tunable("action/base_noise");
            var trace = new List<(double, double, int, bool, bool)>();

            // Try before feeding (rejected), then feed, then squeeze traversal.
            Assert.False(gap.TryStart(0, Gap, SmallPigProfile(), new PassageWorldContext(), squeeze, binding.Resources, true, baseS, baseNoise));
            Assert.True(body.TryFeed("feed-replay", 0));
            Assert.True(gap.TryStart(1, Gap, SmallPigProfile(), new PassageWorldContext(), squeeze, binding.Resources, true, baseS, baseNoise));

            for (int t = 2; t <= 950; t++)
            {
                gap.Tick(t);
                binding.Tick(fatigue);
                if (t >= 250)
                    latch.Tick(true, true, true, lever, binding.Resources, useLever: t >= 700);
                if (t % 100 == 0 || t == 241 || t == 901 || t == 950)
                    trace.Add((body.Weight, body.Stamina, body.CooldownTicksRemaining, gap.IsComplete, latch.IsOpen));
            }

            return (body.ComputeStateHash(), trace);
        }

        var first = Replay();
        var second = Replay();
        Assert.Equal(first.BodyHash, second.BodyHash);
        Assert.Equal(first.Trace, second.Trace);
    }
}
