using System;
using System.Collections.Generic;
using NUnit.Framework;
using Sim.Core;
using Sim.Core.Validator;
using UnityEngine;
using UnityEngine.AI;
using V = System.Numerics.Vector3;
using static Sim.Core.Validator.WorldQueryContract;

namespace Pig.LevelValidation
{
    // One isolated bake per radius. Separate origins avoid changing global project agent settings.
    internal sealed class UnityWorldQuery : IWorldQuery, IDisposable
    {
        private readonly NavMeshData[] data = new NavMeshData[2];
        private readonly NavMeshDataInstance[] instances = new NavMeshDataInstance[2];
        private readonly BoxCollider wall;
        private static Vector3 Origin(int size) => new(0, 100 + 10 * size, 0);
        private static Vector3 At(V p, int size) => Origin(size) + new Vector3(p.X, p.Y, p.Z);
        private static V Local(Vector3 p, int size) => new(p.x, p.y - Origin(size).y, p.z);
        private static bool Valid(int size) => size == 0 || size == 1;

        public UnityWorldQuery(Passage passage)
        {
            var sources = new List<NavMeshBuildSource>();
            void Floor(float x, float width)
            {
                sources.Add(new NavMeshBuildSource
                {
                    shape = NavMeshBuildSourceShape.Box, size = new Vector3(1, .2f, width),
                    transform = Matrix4x4.Translate(new Vector3(x, -.1f, .5f))
                });
            }
            Floor(.5f, 1);
            Floor(2.5f, 1);
            if (passage != Passage.Wall) Floor(1.5f, passage == Passage.Open ? 1 : .3f);
            try
            {
                if (passage == Passage.Wall)
                {
                    wall = new GameObject("Probe wall") { hideFlags = HideFlags.HideAndDontSave }.AddComponent<BoxCollider>();
                    wall.transform.position = Origin(0) + new Vector3(1.5f, .5f, .5f);
                    Physics.SyncTransforms();
                }
                for (int i = 0; i < data.Length; ++i)
                {
                    var settings = NavMesh.GetSettingsByID(0);
                    settings.agentRadius = i == 0 ? .08f : .22f;
                    settings.minRegionArea = 0;
                    settings.overrideVoxelSize = true;
                    settings.voxelSize = .02f;
                    data[i] = NavMeshBuilder.BuildNavMeshData(settings, sources,
                        new Bounds(new Vector3(1.5f, 0, .5f), new Vector3(5, 6, 3)),
                        Vector3.zero, Quaternion.identity);
                    instances[i] = NavMesh.AddNavMeshData(data[i], Origin(i), Quaternion.identity);
                    if (!instances[i].valid) throw new InvalidOperationException("Failed to load size mesh " + i);
                }
            }
            catch { Dispose(); throw; }
        }

        public void Dispose()
        {
            for (int i = 0; i < data.Length; i++)
            {
                if (instances[i].valid) instances[i].Remove();
                if (data[i]) UnityEngine.Object.DestroyImmediate(data[i]);
            }
            if (wall) UnityEngine.Object.DestroyImmediate(wall.gameObject);
        }

        public bool TryGetNearestWalkable(V point, float radius, int size, out V nearest)
        {
            nearest = default;
            if (!Valid(size) || radius < 0 ||
                !NavMesh.SamplePosition(At(point, size), out var hit, radius, 1)) return false;
            nearest = Local(hit.position, size);
            return V.Distance(point, nearest) <= radius;
        }

        public bool TryFindPath(V start, V goal, int size, List<V> path)
        {
            path.Clear();
            if (!TryGetNearestWalkable(start, .05f, size, out var a) ||
                !TryGetNearestWalkable(goal, .05f, size, out var b)) return false;
            var route = new NavMeshPath();
            if (a != b && (!NavMesh.CalculatePath(At(a, size), At(b, size), 1, route) ||
                route.status != NavMeshPathStatus.PathComplete)) return false;
            if (a != b)
            {
                var corners = route.corners;
                for (int i = 1; i < corners.Length - 1; i++) path.Add(Local(corners[i], size));
            }
            path.Add(goal);
            return true;
        }

        public bool HasLineOfSight(V from, V to)
        {
            if (!wall) return true;
            var direction = At(to, 0) - At(from, 0);
            return !wall.Raycast(new Ray(At(from, 0) + Vector3.up * .5f, direction), out _, direction.magnitude);
        }

        public bool HasLineOfSight(V from, V to, int size) =>
            HasLineOfSight(from, to) && TryGetNearestWalkable(from, .05f, size, out var a) &&
            TryGetNearestWalkable(to, .05f, size, out var b) &&
            (a == b || !NavMesh.Raycast(At(a, size), At(b, size), out _, 1));
    }

    public sealed class WorldQueryTests
    {
        [Test]
        public void Contract([Values] Case test)
        {
            UnityWorldQuery active = null;
            IWorldQuery Create(Passage passage)
            {
                active?.Dispose();
                return active = new UnityWorldQuery(passage);
            }
            try { Assert.IsTrue(WorldQueryContract.Check(test, Create), test.ToString()); }
            finally { active?.Dispose(); }
        }
    }
}
