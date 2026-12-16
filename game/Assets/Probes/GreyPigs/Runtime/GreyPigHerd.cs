using System;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

namespace Pig.Probes.GreyPigs
{
    /// <summary>
    /// Стадо пробы 2.3.2: при старте ставит <see cref="Count"/> серых свиней по <see cref="GreyPigLayout"/>,
    /// каждой проигрывает свой клип через Playables (без AnimatorController: сборщик сцен должен давать нулевой diff).
    /// Идущие свиньи движутся root motion своего клипа (walk 0,22 м/с, trot 0,52 м/с), а стадо поворачивает их
    /// с угловой скоростью v / r, так что они ходят по кругу радиуса r вокруг своей клетки.
    /// </summary>
    public sealed class GreyPigHerd : MonoBehaviour
    {
        [SerializeField] private GameObject pigPrefab;

        [Tooltip("Клипы в порядке GreyPigClip: idle, walk, trot, eat, sniff.")]
        [SerializeField] private AnimationClip[] clips = new AnimationClip[5];

        [SerializeField] private int count = GreyPigLayout.DefaultCount;
        [SerializeField] private uint seed = GreyPigLayout.DefaultSeed;

        private GreyPigSlot[] slots;
        private Transform[] pigs;
        private PlayableGraph[] graphs;

        public GameObject PigPrefab => pigPrefab;
        public AnimationClip[] Clips => clips;
        public int Count => count;
        public uint Seed => seed;

        /// <summary>Число свиней, поставленных в текущем запуске (0 до Start).</summary>
        public int Spawned => pigs == null ? 0 : pigs.Length;

        /// <summary>Настройка из рецепта сцены.</summary>
        public void Configure(GameObject prefab, AnimationClip[] herdClips, int herdCount, uint herdSeed)
        {
            if (herdClips == null || herdClips.Length != Enum.GetValues(typeof(GreyPigClip)).Length)
            {
                throw new ArgumentException("GreyPigHerd: нужно по клипу на каждое значение GreyPigClip");
            }
            pigPrefab = prefab;
            clips = herdClips;
            count = herdCount;
            seed = herdSeed;
        }

        private void Start()
        {
            slots = GreyPigLayout.Build(count, seed);
            pigs = new Transform[slots.Length];
            graphs = new PlayableGraph[slots.Length];

            for (int i = 0; i < slots.Length; i++)
            {
                var slot = slots[i];
                var pig = Instantiate(pigPrefab, transform);
                pig.name = $"GreyPig_{i:00}_{slot.Clip}";
                pigs[i] = pig.transform;
                Place(pig.transform, slot);

                var skinned = pig.GetComponentInChildren<SkinnedMeshRenderer>();
                if (skinned != null && skinned.sharedMesh != null)
                {
                    int fat = skinned.sharedMesh.GetBlendShapeIndex("fat");
                    if (fat >= 0)
                    {
                        skinned.SetBlendShapeWeight(fat, slot.FatWeight);
                    }
                }

                var animator = pig.GetComponent<Animator>();
                // Root motion двигает только идущих; у стоящих клипы без хода вперёд.
                animator.applyRootMotion = slot.IsMoving;
                var clip = clips[(int)slot.Clip];
                var playable = AnimationPlayableUtilities.PlayClip(animator, clip, out graphs[i]);
                playable.SetTime(slot.CycleOffset * clip.length);
            }
        }

        private void Update()
        {
            if (slots == null)
            {
                return;
            }
            float dt = Time.deltaTime;
            for (int i = 0; i < slots.Length; i++)
            {
                var slot = slots[i];
                if (!slot.IsMoving)
                {
                    continue;
                }
                // Поворот налево (против часовой стрелки сверху) со скоростью v / r: ход root motion вперёд замыкается в круг радиуса r.
                float degrees = GreyPigLayout.ClipSpeed(slot.Clip) / slot.CircleRadius * Mathf.Rad2Deg * dt;
                pigs[i].Rotate(0f, -degrees, 0f, Space.World);
            }
        }

        /// <summary>Стоящая свинья — в центре клетки; идущая — на круге, мордой по касательной.</summary>
        private static void Place(Transform pig, GreyPigSlot slot)
        {
            if (!slot.IsMoving)
            {
                pig.SetLocalPositionAndRotation(slot.Anchor, Quaternion.Euler(0f, slot.YawDegrees, 0f));
                return;
            }
            float a = slot.YawDegrees * Mathf.Deg2Rad;
            var offset = new Vector3(Mathf.Cos(a), 0f, Mathf.Sin(a)) * slot.CircleRadius;
            // Касательная при росте угла a: курс (-sin a, cos a), то есть рыскание -a.
            var tangent = new Vector3(-Mathf.Sin(a), 0f, Mathf.Cos(a));
            pig.SetLocalPositionAndRotation(slot.Anchor + offset, Quaternion.LookRotation(tangent, Vector3.up));
        }

        private void OnDestroy()
        {
            if (graphs == null)
            {
                return;
            }
            foreach (var graph in graphs)
            {
                if (graph.IsValid())
                {
                    graph.Destroy();
                }
            }
        }
    }
}
