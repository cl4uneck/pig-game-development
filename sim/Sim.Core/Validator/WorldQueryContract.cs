#if UNITY_EDITOR || !UNITY_5_3_OR_NEWER
using System;
using System.Collections.Generic;
using System.Linq;
using System.Numerics;

namespace Sim.Core.Validator
{
    // Shared by the xUnit grid and EditMode NavMesh fixtures. Coordinates are metres.
    public static class WorldQueryContract
    {
        public enum Passage { Open, Wall, Narrow }
        public enum Case
        {
            OpenPath, WallPath, NarrowPath, WallSight, NarrowSight, Radius, NarrowProjection,
            ReplaceBuffer, ClearWall, ClearNarrow, OpenLegs, NarrowLegs, OwnPosition,
            SymmetricOpen, SymmetricWall, SymmetricNarrow, KeepWalkable, InvalidSize
        }

        public static bool Check(Case test, Func<Passage, IWorldQuery> create)
        {
            var start = new Vector3(.5f, 0, .5f);
            var middle = new Vector3(1.5f, 0, .5f);
            var goal = new Vector3(2.5f, 0, .5f);
            var stale = new Vector3(-100);
            var path = new List<Vector3> { stale, stale };
            bool Reaches(IWorldQuery world, Vector3 target) =>
                world.TryFindPath(start, target, 1, path) && path.Count > 0 &&
                Vector3.Distance(path[path.Count - 1], target) <= .01f;
            bool Legs(IWorldQuery world, int size)
            {
                if (!world.TryFindPath(start, goal, size, path) || path.Count == 0) return false;
                var previous = start;
                foreach (var point in path)
                {
                    if (!world.HasLineOfSight(previous, point, size)) return false;
                    previous = point;
                }
                return true;
            }
            bool Symmetric(IWorldQuery w) =>
                w.HasLineOfSight(start, goal) == w.HasLineOfSight(goal, start) &&
                w.HasLineOfSight(start, goal, 0) == w.HasLineOfSight(goal, start, 0) &&
                w.HasLineOfSight(start, goal, 1) == w.HasLineOfSight(goal, start, 1);
            bool Fails(IWorldQuery w, int size) =>
                !w.TryFindPath(start, goal, size, path) && path.Count == 0;

            IWorldQuery world;
            switch (test)
            {
                case Case.OpenPath: return Reaches(create(Passage.Open), goal);
                case Case.WallPath: return Fails(create(Passage.Wall), 0);
                case Case.NarrowPath:
                    world = create(Passage.Narrow);
                    return world.TryFindPath(start, goal, 0, path) && Fails(world, 1);
                case Case.WallSight:
                    world = create(Passage.Open);
                    if (!world.HasLineOfSight(start, goal) || !world.HasLineOfSight(start, goal, 1)) return false;
                    world = create(Passage.Wall);
                    return !world.HasLineOfSight(start, goal) && !world.HasLineOfSight(start, goal, 0);
                case Case.NarrowSight:
                    world = create(Passage.Narrow);
                    return world.HasLineOfSight(start, goal) && world.HasLineOfSight(start, goal, 0) &&
                        !world.HasLineOfSight(start, goal, 1);
                case Case.Radius:
                    world = create(Passage.Wall);
                    return !world.TryGetNearestWalkable(middle, .25f, 0, out _) &&
                        world.TryGetNearestWalkable(middle, .75f, 0, out var near) &&
                        Vector3.Distance(middle, near) >= .25f && Vector3.Distance(middle, near) <= .75f;
                case Case.NarrowProjection:
                    world = create(Passage.Narrow);
                    return world.TryGetNearestWalkable(middle, .25f, 0, out var small) &&
                        Vector3.Distance(middle, small) <= .25f && !world.TryGetNearestWalkable(middle, .25f, 1, out _);
                case Case.ReplaceBuffer:
                    world = create(Passage.Open);
                    if (!Reaches(world, goal) || path.Contains(stale)) return false;
                    var first = path.ToArray();
                    return Reaches(world, goal) && first.SequenceEqual(path);
                case Case.ClearWall: return Fails(create(Passage.Wall), 0);
                case Case.ClearNarrow: return Fails(create(Passage.Narrow), 1);
                case Case.OpenLegs: return Legs(create(Passage.Open), 1);
                case Case.NarrowLegs: return Legs(create(Passage.Narrow), 0);
                case Case.OwnPosition: return Reaches(create(Passage.Wall), start);
                case Case.SymmetricOpen: return Symmetric(create(Passage.Open));
                case Case.SymmetricWall: return Symmetric(create(Passage.Wall));
                case Case.SymmetricNarrow: return Symmetric(create(Passage.Narrow));
                case Case.KeepWalkable:
                    return create(Passage.Narrow).TryGetNearestWalkable(start, .25f, 1, out var point) &&
                        Vector3.Distance(start, point) <= .01f;
                case Case.InvalidSize:
                    world = create(Passage.Open);
                    return Fails(world, -1) && !world.HasLineOfSight(start, goal, -1) &&
                        !world.TryGetNearestWalkable(start, 1, -1, out _);
                default: throw new ArgumentOutOfRangeException(nameof(test));
            }
        }
    }
}
#endif
