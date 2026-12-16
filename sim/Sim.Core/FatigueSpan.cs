using System;

namespace Sim.Core
{
    /// <summary>
    /// Integrates day fatigue (ZR-11, R11) over a tick span with constant sprint, weight class and satiety class,
    /// walking the phases of a <see cref="DayPhaseClock"/> and delegating each piece to
    /// <see cref="PigFatigueModel.AdvanceFatigue"/>. Never applies sleep recovery.
    /// </summary>
    public static class FatigueSpan
    {
        /// <summary>Maps a clock phase to the fatigue-model phase. Free time uses the after-cleaning rate.</summary>
        public static FatigueDayPhase ToFatiguePhase(DayPhase phase)
        {
            switch (phase)
            {
                case DayPhase.Feeding: return FatigueDayPhase.Feeding;
                case DayPhase.Inspection: return FatigueDayPhase.Inspection;
                case DayPhase.Freedom: return FatigueDayPhase.Freedom;
                case DayPhase.Cleaning: return FatigueDayPhase.Cleaning;
                case DayPhase.FreeTime: return FatigueDayPhase.AfterCleaning;
                default: throw new ArgumentOutOfRangeException(nameof(phase), phase, "Unknown day phase.");
            }
        }

        /// <summary>
        /// Advances fatigue over <paramref name="spanTicks"/> ticks starting at <paramref name="startTick"/>
        /// (zero-based ticks since day start). While <paramref name="paused"/> the result equals the input.
        /// The result is clamped to the model maximum.
        /// </summary>
        public static double Advance(
            DayPhaseClock clock,
            long startTick,
            long spanTicks,
            double currentFatigue,
            PigWeightClass weightClass,
            PigSatietyClass satietyClass,
            bool isSprinting = false,
            bool paused = false)
        {
            if (clock == null) throw new ArgumentNullException(nameof(clock));
            if (startTick < 0) throw new ArgumentOutOfRangeException(nameof(startTick));
            if (spanTicks < 0) throw new ArgumentOutOfRangeException(nameof(spanTicks));
            if (double.IsNaN(currentFatigue) || currentFatigue < PigFatigueModel.MinFatigue || currentFatigue > PigFatigueModel.MaxFatigue)
                throw new ArgumentOutOfRangeException(nameof(currentFatigue), currentFatigue, "Fatigue must be within [0, 100].");

            if (paused || spanTicks == 0)
                return currentFatigue;

            long tick = startTick;
            long remaining = spanTicks;
            double fatigue = currentFatigue;
            while (remaining > 0)
            {
                DayPhaseState state = clock.GetState(tick);
                long piece = state.TicksUntilNextBoundary.HasValue
                    ? Math.Min(remaining, state.TicksUntilNextBoundary.Value)
                    : remaining;
                fatigue = PigFatigueModel.AdvanceFatigue(
                    fatigue,
                    ToFatiguePhase(state.Phase),
                    piece * SimTick.SecondsPerTick,
                    weightClass,
                    satietyClass,
                    isSprinting);
                tick = checked(tick + piece);
                remaining -= piece;
            }

            return fatigue;
        }
    }
}
