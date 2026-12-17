using System;
using UnityEngine;

namespace Pig.Probes.GreyPigs
{
    /// <summary>Клип, который играет свинья пробы. Порядок совпадает с массивом клипов в <see cref="GreyPigHerd"/>.</summary>
    public enum GreyPigClip
    {
        Idle = 0,
        Walk = 1,
        Trot = 2,
        Eat = 3,
        Sniff = 4,
    }

    /// <summary>Место и поведение одной свиньи пробы.</summary>
    public readonly struct GreyPigSlot
    {
        public GreyPigSlot(Vector3 anchor, float yawDegrees, GreyPigClip clip, float cycleOffset,
            float circleRadius, float fatWeight)
        {
            Anchor = anchor;
            YawDegrees = yawDegrees;
            Clip = clip;
            CycleOffset = cycleOffset;
            CircleRadius = circleRadius;
            FatWeight = fatWeight;
        }

        /// <summary>Центр клетки сетки; идущие свиньи ходят по кругу вокруг него.</summary>
        public Vector3 Anchor { get; }

        /// <summary>Начальный поворот (стоящие) или начальный угол на круге (идущие), градусы.</summary>
        public float YawDegrees { get; }

        public GreyPigClip Clip { get; }

        /// <summary>Фаза клипа в долях цикла [0, 1): свиньи не шагают в ногу.</summary>
        public float CycleOffset { get; }

        /// <summary>Радиус круга для идущих свиней, м; 0 у стоящих.</summary>
        public float CircleRadius { get; }

        /// <summary>Вес shape key <c>fat</c>, 0–100 (видимый вес свиньи).</summary>
        public float FatWeight { get; }

        public bool IsMoving => Clip == GreyPigClip.Walk || Clip == GreyPigClip.Trot;
    }

    /// <summary>
    /// Детерминированная раскладка стада пробы 2.3.2: сетка, клипы и фазы из сида без UnityEngine.Random,
    /// чтобы три повтора замера видели одну и ту же сцену.
    /// </summary>
    public static class GreyPigLayout
    {
        public const int DefaultCount = 60;
        public const uint DefaultSeed = 232u;
        public const int Columns = 10;
        public const float Spacing = 1.6f;

        /// <summary>Скорость корня клипа, м/с (assets/source/pig/clips.json: walk 0.22, trot 0.52).</summary>
        public static float ClipSpeed(GreyPigClip clip)
        {
            switch (clip)
            {
                case GreyPigClip.Walk: return 0.22f;
                case GreyPigClip.Trot: return 0.52f;
                default: return 0f;
            }
        }

        public static GreyPigSlot[] Build(int count, uint seed)
        {
            if (count <= 0)
            {
                throw new ArgumentOutOfRangeException(nameof(count));
            }

            var slots = new GreyPigSlot[count];
            uint state = seed == 0u ? 0x9E3779B9u : seed;
            int rows = (count + Columns - 1) / Columns;
            float originX = -(Columns - 1) * Spacing * 0.5f;
            float originZ = -(rows - 1) * Spacing * 0.5f;

            for (int i = 0; i < count; i++)
            {
                int column = i % Columns;
                int row = i / Columns;
                var anchor = new Vector3(originX + column * Spacing, 0f, originZ + row * Spacing);

                var clip = PickClip(Next01(ref state));
                float yaw = Next01(ref state) * 360f;
                float offset = Next01(ref state);
                float fat = Next01(ref state) * 100f;
                float radius = 0f;
                if (clip == GreyPigClip.Walk || clip == GreyPigClip.Trot)
                {
                    radius = 0.45f + Next01(ref state) * 0.2f;
                }

                slots[i] = new GreyPigSlot(anchor, yaw, clip, offset, radius, fat);
            }
            return slots;
        }

        // Доли стада: idle 25%, eat 25%, sniff 15%, walk 20%, trot 15%.
        private static GreyPigClip PickClip(float roll)
        {
            if (roll < 0.25f) return GreyPigClip.Idle;
            if (roll < 0.50f) return GreyPigClip.Eat;
            if (roll < 0.65f) return GreyPigClip.Sniff;
            if (roll < 0.85f) return GreyPigClip.Walk;
            return GreyPigClip.Trot;
        }

        // xorshift32: одинаковая последовательность на всех платформах.
        private static float Next01(ref uint state)
        {
            state ^= state << 13;
            state ^= state >> 17;
            state ^= state << 5;
            return (state >> 8) * (1f / 16777216f);
        }
    }
}
