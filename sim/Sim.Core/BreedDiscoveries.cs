using System;
using System.Collections.Generic;

namespace Sim.Core
{
    /// <summary>
    /// Итог забега для учёта открытий породы. Очки и смерть опыта не дают:
    /// значение имеют только завершённые маршрут и концовка (design/breed-progression).
    /// </summary>
    public readonly struct BreedRunOutcome
    {
        public string BreedId { get; }
        public string? CompletedRouteId { get; }
        public string? EndingId { get; }
        public bool Died { get; }
        public int Score { get; }

        public BreedRunOutcome(string breedId, string? completedRouteId, string? endingId, bool died, int score = 0)
        {
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));

            BreedId = breedId;
            CompletedRouteId = string.IsNullOrWhiteSpace(completedRouteId) ? null : completedRouteId;
            EndingId = string.IsNullOrWhiteSpace(endingId) ? null : endingId;
            Died = died;
            Score = score;
        }
    }

    /// <summary>Результат финализации одного забега: какие открытия оказались новыми.</summary>
    public readonly struct BreedFinalizeResult
    {
        public IReadOnlyList<DiscoveryKey> NewDiscoveries { get; }
        public BreedCatalogCapacity Capacity { get; }
        public int UniqueDiscoveries { get; }

        public BreedFinalizeResult(IReadOnlyList<DiscoveryKey> newDiscoveries, BreedCatalogCapacity capacity, int uniqueDiscoveries)
        {
            NewDiscoveries = newDiscoveries;
            Capacity = capacity;
            UniqueDiscoveries = uniqueDiscoveries;
        }
    }

    /// <summary>
    /// Множество завершённых открытий по породе, типу (маршрут/концовка) и ID.
    /// Чистая логика в памяти: запись сейва не делается. Вместимость каталога
    /// считает <see cref="BreedLoadoutEvaluator.GetCatalogCapacity(int)"/>.
    /// </summary>
    public sealed class BreedDiscoveries
    {
        /// <summary>Число открытий, после которого каталог достигает потолка (1 -> 2 -> 4/3).</summary>
        public const int CeilingDiscoveries = 2;

        private readonly HashSet<DiscoveryKey> _keys = new HashSet<DiscoveryKey>();

        public int Total => _keys.Count;

        public BreedFinalizeResult FinalizeRun(BreedRunOutcome outcome)
        {
            var added = new List<DiscoveryKey>(2);
            if (outcome.CompletedRouteId != null)
                TryAdd(DiscoveryKind.Route, outcome.BreedId, outcome.CompletedRouteId, added);
            if (outcome.EndingId != null)
                TryAdd(DiscoveryKind.Ending, outcome.BreedId, outcome.EndingId, added);

            return new BreedFinalizeResult(added, GetCatalogCapacity(outcome.BreedId), GetUniqueCount(outcome.BreedId));
        }

        public bool Has(DiscoveryKind kind, string breedId, string targetId) =>
            _keys.Contains(new DiscoveryKey(kind, breedId, targetId));

        public int GetUniqueCount(string breedId)
        {
            if (string.IsNullOrWhiteSpace(breedId))
                throw new ArgumentException("BreedId must not be empty.", nameof(breedId));

            int count = 0;
            foreach (DiscoveryKey key in _keys)
            {
                if (string.Equals(key.BreedId, breedId, StringComparison.Ordinal))
                    count++;
            }
            return count;
        }

        public BreedCatalogCapacity GetCatalogCapacity(string breedId) =>
            BreedLoadoutEvaluator.GetCatalogCapacity(GetUniqueCount(breedId));

        /// <summary>Открытия сверх потолка каталога: только статистика, вместимость не растёт.</summary>
        public int GetOverCeilingCount(string breedId) =>
            Math.Max(0, GetUniqueCount(breedId) - CeilingDiscoveries);

        /// <summary>Снимок в каноническом порядке (порода, тип, ID, ordinal); не зависит от порядка входов.</summary>
        public DiscoveryKey[] Snapshot()
        {
            var list = new List<DiscoveryKey>(_keys);
            list.Sort(CompareKeys);
            return list.ToArray();
        }

        /// <summary>Стабильный хэш снимка для детерминированных сверок.</summary>
        public ulong SnapshotHash()
        {
            ulong h = StableHash.FnvOffsetBasis;
            foreach (DiscoveryKey key in Snapshot())
            {
                h = StableHash.Mix64(h ^ StableHash.Fnv1a64(key.BreedId));
                h = StableHash.Mix64(h ^ (ulong)key.Kind);
                h = StableHash.Mix64(h ^ StableHash.Fnv1a64(key.TargetId));
            }
            return h;
        }

        private void TryAdd(DiscoveryKind kind, string breedId, string targetId, List<DiscoveryKey> added)
        {
            var key = new DiscoveryKey(kind, breedId, targetId);
            if (_keys.Add(key))
                added.Add(key);
        }

        private static int CompareKeys(DiscoveryKey a, DiscoveryKey b)
        {
            int c = string.CompareOrdinal(a.BreedId, b.BreedId);
            if (c != 0) return c;
            c = ((int)a.Kind).CompareTo((int)b.Kind);
            if (c != 0) return c;
            return string.CompareOrdinal(a.TargetId, b.TargetId);
        }
    }
}
