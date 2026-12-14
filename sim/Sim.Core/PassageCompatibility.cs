using System;
using System.Collections.Generic;
using System.Text;

namespace Sim.Core
{
    /// <summary>
    /// Canonical passage tag identifiers from content/schemas/breed.schema.json ($defs.passageTagId, ADR-004).
    /// </summary>
    public static class PassageTags
    {
        public const string NarrowGap = "tag.passage.narrow_gap";
        public const string SoftGround = "tag.passage.soft_ground";
        public const string Latch = "tag.passage.latch";
        public const string HighThreshold = "tag.passage.high_threshold";
        public const string Crowd = "tag.passage.crowd";
        public const string ElectricFence = "tag.passage.electric_fence";

        public static readonly IReadOnlyList<string> All = new[]
        {
            NarrowGap,
            SoftGround,
            Latch,
            HighThreshold,
            Crowd,
            ElectricFence
        };

        public static bool IsKnownTag(string? tagId)
        {
            if (string.IsNullOrEmpty(tagId))
            {
                return false;
            }

            return string.Equals(tagId, NarrowGap, StringComparison.Ordinal)
                || string.Equals(tagId, SoftGround, StringComparison.Ordinal)
                || string.Equals(tagId, Latch, StringComparison.Ordinal)
                || string.Equals(tagId, HighThreshold, StringComparison.Ordinal)
                || string.Equals(tagId, Crowd, StringComparison.Ordinal)
                || string.Equals(tagId, ElectricFence, StringComparison.Ordinal);
        }
    }

    public enum SocketDirection
    {
        East = 0,
        South = 1,
        West = 2,
        North = 3
    }

    public readonly struct IntVector3Mm : IEquatable<IntVector3Mm>
    {
        public int X { get; }
        public int Y { get; }
        public int Z { get; }

        public IntVector3Mm(int x, int y, int z)
        {
            X = x;
            Y = y;
            Z = z;
        }

        public static IntVector3Mm operator +(IntVector3Mm a, IntVector3Mm b) =>
            new IntVector3Mm(a.X + b.X, a.Y + b.Y, a.Z + b.Z);

        public static IntVector3Mm operator -(IntVector3Mm a, IntVector3Mm b) =>
            new IntVector3Mm(a.X - b.X, a.Y - b.Y, a.Z - b.Z);

        public bool Equals(IntVector3Mm other) =>
            X == other.X && Y == other.Y && Z == other.Z;

        public override bool Equals(object? obj) =>
            obj is IntVector3Mm other && Equals(other);

        public override int GetHashCode() =>
            unchecked(((X * 397) ^ Y) * 397 ^ Z);

        public static bool operator ==(IntVector3Mm left, IntVector3Mm right) => left.Equals(right);
        public static bool operator !=(IntVector3Mm left, IntVector3Mm right) => !left.Equals(right);

        public override string ToString() => $"({X}, {Y}, {Z})";
    }

    public readonly struct FootprintBoundsMm : IEquatable<FootprintBoundsMm>
    {
        public IntVector3Mm MinMm { get; }
        public IntVector3Mm MaxMm { get; }

        public FootprintBoundsMm(IntVector3Mm minMm, IntVector3Mm maxMm)
        {
            if (minMm.X > maxMm.X || minMm.Y > maxMm.Y || minMm.Z > maxMm.Z)
            {
                throw new ArgumentException("Footprint minMm must not exceed maxMm on any axis.");
            }

            MinMm = minMm;
            MaxMm = maxMm;
        }

        public bool Equals(FootprintBoundsMm other) =>
            MinMm.Equals(other.MinMm) && MaxMm.Equals(other.MaxMm);

        public override bool Equals(object? obj) =>
            obj is FootprintBoundsMm other && Equals(other);

        public override int GetHashCode() =>
            unchecked((((((MinMm.X * 397) ^ MinMm.Y) * 397 ^ MinMm.Z) * 397 ^ MaxMm.X) * 397 ^ MaxMm.Y) * 397 ^ MaxMm.Z);

        public static bool operator ==(FootprintBoundsMm left, FootprintBoundsMm right) => left.Equals(right);
        public static bool operator !=(FootprintBoundsMm left, FootprintBoundsMm right) => !left.Equals(right);
    }

    public readonly struct ClearanceMm : IEquatable<ClearanceMm>
    {
        public int WidthMm { get; }
        public int HeightMm { get; }

        public ClearanceMm(int widthMm, int heightMm)
        {
            WidthMm = widthMm;
            HeightMm = heightMm;
        }

        public bool IsValid => WidthMm > 0 && HeightMm > 0;

        public bool Equals(ClearanceMm other) =>
            WidthMm == other.WidthMm && HeightMm == other.HeightMm;

        public override bool Equals(object? obj) =>
            obj is ClearanceMm other && Equals(other);

        public override int GetHashCode() =>
            unchecked((WidthMm * 397) ^ HeightMm);

        public static bool operator ==(ClearanceMm left, ClearanceMm right) => left.Equals(right);
        public static bool operator !=(ClearanceMm left, ClearanceMm right) => !left.Equals(right);
    }

    public readonly struct SocketEndpoint
    {
        public string SlotId { get; }
        public string SocketId { get; }
        public string SocketType { get; }
        public IntVector3Mm LocalPositionMm { get; }
        public SocketDirection LocalDirection { get; }
        public IntVector3Mm SlotAnchorMm { get; }
        public int Rotation { get; }

        public SocketEndpoint(
            string slotId,
            string socketId,
            string socketType,
            IntVector3Mm localPositionMm,
            SocketDirection localDirection,
            IntVector3Mm slotAnchorMm,
            int rotation)
        {
            SlotId = slotId ?? throw new ArgumentNullException(nameof(slotId));
            SocketId = socketId ?? throw new ArgumentNullException(nameof(socketId));
            SocketType = socketType ?? throw new ArgumentNullException(nameof(socketType));
            LocalPositionMm = localPositionMm;
            LocalDirection = localDirection;
            SlotAnchorMm = slotAnchorMm;
            Rotation = rotation;
        }
    }

    public enum SocketCompatibilityFailure
    {
        None = 0,
        SameSlot = 1,
        TypeMismatch = 2,
        PositionMismatch = 3,
        DirectionNotOpposite = 4
    }

    public readonly struct SocketCompatibilityResult
    {
        public bool IsCompatible => Failure == SocketCompatibilityFailure.None;
        public SocketCompatibilityFailure Failure { get; }

        public SocketCompatibilityResult(SocketCompatibilityFailure failure)
        {
            Failure = failure;
        }

        public static SocketCompatibilityResult Compatible() =>
            new SocketCompatibilityResult(SocketCompatibilityFailure.None);

        public static SocketCompatibilityResult Incompatible(SocketCompatibilityFailure failure) =>
            new SocketCompatibilityResult(failure);
    }

    public readonly struct PassageAddress : IEquatable<PassageAddress>
    {
        public string SlotId { get; }
        public string EdgeId { get; }

        public PassageAddress(string slotId, string edgeId)
        {
            SlotId = slotId ?? throw new ArgumentNullException(nameof(slotId));
            EdgeId = edgeId ?? throw new ArgumentNullException(nameof(edgeId));
        }

        public bool Equals(PassageAddress other) =>
            string.Equals(SlotId, other.SlotId, StringComparison.Ordinal)
            && string.Equals(EdgeId, other.EdgeId, StringComparison.Ordinal);

        public override bool Equals(object? obj) =>
            obj is PassageAddress other && Equals(other);

        public override int GetHashCode()
        {
            ulong h = StableHash.Fnv1a64(SlotId);
            h = StableHash.Fnv1a64(new byte[] { 0x1F }, h);
            h = StableHash.Fnv1a64(Encoding.UTF8.GetBytes(EdgeId), h);
            return unchecked((int)(h ^ (h >> 32)));
        }

        public static bool operator ==(PassageAddress left, PassageAddress right) => left.Equals(right);
        public static bool operator !=(PassageAddress left, PassageAddress right) => !left.Equals(right);

        public override string ToString() => $"{SlotId}/{EdgeId}";
    }

    public sealed class TraitPermissionDelta
    {
        public IReadOnlyList<string> GrantsTags { get; }
        public IReadOnlyList<string> RevokesTags { get; }

        public TraitPermissionDelta(
            IReadOnlyList<string>? grantsTags = null,
            IReadOnlyList<string>? revokesTags = null)
        {
            GrantsTags = grantsTags ?? Array.Empty<string>();
            RevokesTags = revokesTags ?? Array.Empty<string>();
        }
    }

    public sealed class EffectivePigPermissions
    {
        private readonly HashSet<string> _tagSet;
        public IReadOnlyList<string> OrderedTags { get; }

        public EffectivePigPermissions(IEnumerable<string> tags)
        {
            if (tags == null)
            {
                throw new ArgumentNullException(nameof(tags));
            }

            _tagSet = new HashSet<string>(StringComparer.Ordinal);
            foreach (string tag in tags)
            {
                if (!PassageTags.IsKnownTag(tag))
                {
                    throw new ArgumentException($"Unknown passage tag '{tag}'.", nameof(tags));
                }
                _tagSet.Add(tag);
            }

            var ordered = new List<string>(_tagSet);
            ordered.Sort(StringComparer.Ordinal);
            OrderedTags = ordered;
        }

        public bool HasTag(string tagId)
        {
            if (string.IsNullOrEmpty(tagId))
            {
                return false;
            }
            return _tagSet.Contains(tagId);
        }
    }

    public sealed class PigPassageProfile
    {
        public string ProfileId { get; }
        public int WidthMm { get; }
        public int HeightMm { get; }
        public EffectivePigPermissions Permissions { get; }

        public PigPassageProfile(
            string profileId,
            int widthMm,
            int heightMm,
            EffectivePigPermissions permissions)
        {
            ProfileId = profileId ?? throw new ArgumentNullException(nameof(profileId));
            WidthMm = widthMm;
            HeightMm = heightMm;
            Permissions = permissions ?? throw new ArgumentNullException(nameof(permissions));
        }
    }

    public sealed class PassageRequirement
    {
        public string TagId { get; }
        public bool CrowdVerified { get; }
        public bool CrowdGuarantee { get; }
        public int MaxPlayersSupported { get; }

        public PassageRequirement(
            string tagId,
            bool crowdVerified = false,
            bool crowdGuarantee = false,
            int maxPlayersSupported = 4)
        {
            TagId = tagId ?? throw new ArgumentNullException(nameof(tagId));
            CrowdVerified = crowdVerified;
            CrowdGuarantee = crowdGuarantee;
            MaxPlayersSupported = maxPlayersSupported;
        }
    }

    public sealed class PassageEdgeSpec
    {
        public PassageAddress Address { get; }
        public ClearanceMm ClearanceMm { get; }
        public IReadOnlyList<PassageRequirement> Requirements { get; }

        public PassageEdgeSpec(
            PassageAddress address,
            ClearanceMm clearanceMm,
            IReadOnlyList<PassageRequirement>? requirements = null)
        {
            Address = address;
            ClearanceMm = clearanceMm;
            Requirements = requirements ?? Array.Empty<PassageRequirement>();
        }
    }

    public sealed class PassageWorldContext
    {
        private readonly HashSet<PassageAddress> _closedEdges;

        public bool ElectricFenceActive { get; }
        public bool LatchesLocked { get; }
        public int PlayerCount { get; }
        public bool RequireMandatoryRouteGuarantee { get; }

        public PassageWorldContext(
            IEnumerable<PassageAddress>? closedEdges = null,
            bool electricFenceActive = false,
            bool latchesLocked = false,
            int playerCount = 1,
            bool requireMandatoryRouteGuarantee = false)
        {
            if (playerCount < 1)
            {
                throw new ArgumentOutOfRangeException(nameof(playerCount), "PlayerCount must be >= 1.");
            }

            _closedEdges = closedEdges != null
                ? new HashSet<PassageAddress>(closedEdges)
                : new HashSet<PassageAddress>();
            ElectricFenceActive = electricFenceActive;
            LatchesLocked = latchesLocked;
            PlayerCount = playerCount;
            RequireMandatoryRouteGuarantee = requireMandatoryRouteGuarantee;
        }

        public bool IsEdgeClosedByMemory(PassageAddress address) =>
            _closedEdges.Contains(address);
    }

    public enum PassageDenialReason
    {
        None = 0,
        ClosedByFarmMemory = 1,
        InsufficientClearance = 2,
        UnknownTag = 3,
        MissingPermissionTag = 4,
        ElectricFenceActive = 5,
        LatchLocked = 6,
        CrowdNotVerified = 7,
        CrowdNotGuaranteed = 8,
        InvalidProfileDimensions = 9
    }

    public readonly struct PassageCheckResult
    {
        public bool IsPassable => Reason == PassageDenialReason.None;
        public PassageDenialReason Reason { get; }
        public string? BlockingTagId { get; }

        public PassageCheckResult(PassageDenialReason reason, string? blockingTagId = null)
        {
            Reason = reason;
            BlockingTagId = blockingTagId;
        }

        public static PassageCheckResult Passable() =>
            new PassageCheckResult(PassageDenialReason.None, null);

        public static PassageCheckResult Denied(PassageDenialReason reason, string? blockingTagId = null) =>
            new PassageCheckResult(reason, blockingTagId);
    }

    /// <summary>
    /// Pure deterministic geometry, permission, and passage compatibility rules (ADR-004).
    /// </summary>
    public static class PassageCompatibility
    {
        public static void ValidateRotation(int rotation)
        {
            if (rotation < 0 || rotation > 3)
            {
                throw new ArgumentOutOfRangeException(nameof(rotation), rotation, "Rotation must be in [0, 3].");
            }
        }

        /// <summary>
        /// Rotates a local millimeter coordinate around +Y by 90-degree steps: (x, y, z) -> (z, y, -x).
        /// </summary>
        public static IntVector3Mm RotateLocalMm(IntVector3Mm local, int rotation)
        {
            ValidateRotation(rotation);

            int x = local.X;
            int y = local.Y;
            int z = local.Z;

            for (int i = 0; i < rotation; i++)
            {
                int nextX = z;
                int nextZ = -x;
                x = nextX;
                z = nextZ;
            }

            return new IntVector3Mm(x, y, z);
        }

        public static IntVector3Mm ToWorldMm(IntVector3Mm local, IntVector3Mm slotAnchorMm, int rotation) =>
            slotAnchorMm + RotateLocalMm(local, rotation);

        public static SocketDirection RotateDirection(SocketDirection direction, int rotation)
        {
            ValidateRotation(rotation);
            int dirIndex = (int)direction;
            return (SocketDirection)((dirIndex + rotation) & 3);
        }

        public static SocketDirection OppositeDirection(SocketDirection direction) =>
            (SocketDirection)(((int)direction + 2) & 3);

        public static bool AreDirectionsOpposite(SocketDirection a, SocketDirection b) =>
            OppositeDirection(a) == b;

        public static SocketDirection ParseSocketDirection(string direction)
        {
            if (string.Equals(direction, "east", StringComparison.Ordinal)) return SocketDirection.East;
            if (string.Equals(direction, "south", StringComparison.Ordinal)) return SocketDirection.South;
            if (string.Equals(direction, "west", StringComparison.Ordinal)) return SocketDirection.West;
            if (string.Equals(direction, "north", StringComparison.Ordinal)) return SocketDirection.North;
            throw new ArgumentException($"Unknown socket direction '{direction}'.", nameof(direction));
        }

        public static FootprintBoundsMm TransformFootprintMm(
            FootprintBoundsMm localFootprint,
            IntVector3Mm slotAnchorMm,
            int rotation)
        {
            IntVector3Mm rMin = RotateLocalMm(localFootprint.MinMm, rotation);
            IntVector3Mm rMax = RotateLocalMm(localFootprint.MaxMm, rotation);

            IntVector3Mm rotatedMin = new IntVector3Mm(
                rMin.X < rMax.X ? rMin.X : rMax.X,
                rMin.Y < rMax.Y ? rMin.Y : rMax.Y,
                rMin.Z < rMax.Z ? rMin.Z : rMax.Z);

            IntVector3Mm rotatedMax = new IntVector3Mm(
                rMin.X > rMax.X ? rMin.X : rMax.X,
                rMin.Y > rMax.Y ? rMin.Y : rMax.Y,
                rMin.Z > rMax.Z ? rMin.Z : rMax.Z);

            return new FootprintBoundsMm(slotAnchorMm + rotatedMin, slotAnchorMm + rotatedMax);
        }

        /// <summary>
        /// Returns true when the interior volumes of two footprints strictly overlap.
        /// Touching faces/edges/corners do not overlap and return false.
        /// </summary>
        public static bool FootprintsOverlapInterior(FootprintBoundsMm a, FootprintBoundsMm b) =>
            a.MinMm.X < b.MaxMm.X && a.MaxMm.X > b.MinMm.X
            && a.MinMm.Y < b.MaxMm.Y && a.MaxMm.Y > b.MinMm.Y
            && a.MinMm.Z < b.MaxMm.Z && a.MaxMm.Z > b.MinMm.Z;

        public static bool AreFootprintsDisjoint(FootprintBoundsMm a, FootprintBoundsMm b) =>
            !FootprintsOverlapInterior(a, b);

        public static SocketCompatibilityResult CheckSocketConnection(SocketEndpoint a, SocketEndpoint b)
        {
            ValidateRotation(a.Rotation);
            ValidateRotation(b.Rotation);

            if (string.Equals(a.SlotId, b.SlotId, StringComparison.Ordinal))
            {
                return SocketCompatibilityResult.Incompatible(SocketCompatibilityFailure.SameSlot);
            }

            if (!string.Equals(a.SocketType, b.SocketType, StringComparison.Ordinal))
            {
                return SocketCompatibilityResult.Incompatible(SocketCompatibilityFailure.TypeMismatch);
            }

            IntVector3Mm worldA = ToWorldMm(a.LocalPositionMm, a.SlotAnchorMm, a.Rotation);
            IntVector3Mm worldB = ToWorldMm(b.LocalPositionMm, b.SlotAnchorMm, b.Rotation);
            if (worldA != worldB)
            {
                return SocketCompatibilityResult.Incompatible(SocketCompatibilityFailure.PositionMismatch);
            }

            SocketDirection dirA = RotateDirection(a.LocalDirection, a.Rotation);
            SocketDirection dirB = RotateDirection(b.LocalDirection, b.Rotation);
            if (!AreDirectionsOpposite(dirA, dirB))
            {
                return SocketCompatibilityResult.Incompatible(SocketCompatibilityFailure.DirectionNotOpposite);
            }

            return SocketCompatibilityResult.Compatible();
        }

        /// <summary>
        /// Computes effective pig permissions: breed + traits (grants - revokes) + abilities + temporary.
        /// </summary>
        public static EffectivePigPermissions ComputeEffectivePermissions(
            IEnumerable<string>? breedPermissionTags,
            IEnumerable<TraitPermissionDelta>? traitDeltas = null,
            IEnumerable<string>? abilityGrantedTags = null,
            IEnumerable<string>? temporaryGrantedTags = null,
            IEnumerable<string>? temporaryRevokedTags = null)
        {
            var effective = new HashSet<string>(StringComparer.Ordinal);

            if (breedPermissionTags != null)
            {
                AddValidatedTags(effective, breedPermissionTags);
            }

            if (traitDeltas != null)
            {
                foreach (TraitPermissionDelta delta in traitDeltas)
                {
                    if (delta == null)
                    {
                        continue;
                    }
                    AddValidatedTags(effective, delta.GrantsTags);
                }

                foreach (TraitPermissionDelta delta in traitDeltas)
                {
                    if (delta == null)
                    {
                        continue;
                    }
                    RemoveValidatedTags(effective, delta.RevokesTags);
                }
            }

            if (abilityGrantedTags != null)
            {
                AddValidatedTags(effective, abilityGrantedTags);
            }

            if (temporaryGrantedTags != null)
            {
                AddValidatedTags(effective, temporaryGrantedTags);
            }

            if (temporaryRevokedTags != null)
            {
                RemoveValidatedTags(effective, temporaryRevokedTags);
            }

            return new EffectivePigPermissions(effective);
        }

        /// <summary>
        /// Checks simultaneous passage compatibility: farm memory, capsule clearance, required tags, and world conditions.
        /// </summary>
        public static PassageCheckResult CheckPassage(
            PassageEdgeSpec edge,
            PigPassageProfile profile,
            PassageWorldContext world)
        {
            if (edge == null) throw new ArgumentNullException(nameof(edge));
            if (profile == null) throw new ArgumentNullException(nameof(profile));
            if (world == null) throw new ArgumentNullException(nameof(world));

            if (world.IsEdgeClosedByMemory(edge.Address))
            {
                return PassageCheckResult.Denied(PassageDenialReason.ClosedByFarmMemory);
            }

            if (profile.WidthMm <= 0 || profile.HeightMm <= 0)
            {
                return PassageCheckResult.Denied(PassageDenialReason.InvalidProfileDimensions);
            }

            if (!edge.ClearanceMm.IsValid
                || profile.WidthMm > edge.ClearanceMm.WidthMm
                || profile.HeightMm > edge.ClearanceMm.HeightMm)
            {
                return PassageCheckResult.Denied(PassageDenialReason.InsufficientClearance);
            }

            for (int i = 0; i < edge.Requirements.Count; i++)
            {
                PassageRequirement req = edge.Requirements[i];
                if (!PassageTags.IsKnownTag(req.TagId))
                {
                    return PassageCheckResult.Denied(PassageDenialReason.UnknownTag, req.TagId);
                }

                if (!profile.Permissions.HasTag(req.TagId))
                {
                    return PassageCheckResult.Denied(PassageDenialReason.MissingPermissionTag, req.TagId);
                }

                if (string.Equals(req.TagId, PassageTags.ElectricFence, StringComparison.Ordinal)
                    && world.ElectricFenceActive)
                {
                    return PassageCheckResult.Denied(PassageDenialReason.ElectricFenceActive, req.TagId);
                }

                if (string.Equals(req.TagId, PassageTags.Latch, StringComparison.Ordinal)
                    && world.LatchesLocked)
                {
                    return PassageCheckResult.Denied(PassageDenialReason.LatchLocked, req.TagId);
                }

                if (string.Equals(req.TagId, PassageTags.Crowd, StringComparison.Ordinal))
                {
                    if (!req.CrowdVerified)
                    {
                        return PassageCheckResult.Denied(PassageDenialReason.CrowdNotVerified, req.TagId);
                    }

                    if (world.RequireMandatoryRouteGuarantee
                        && (!req.CrowdGuarantee || req.MaxPlayersSupported < world.PlayerCount || req.MaxPlayersSupported < 4))
                    {
                        return PassageCheckResult.Denied(PassageDenialReason.CrowdNotGuaranteed, req.TagId);
                    }
                }
            }

            return PassageCheckResult.Passable();
        }

        private static void AddValidatedTags(HashSet<string> target, IEnumerable<string> tags)
        {
            foreach (string tag in tags)
            {
                if (!PassageTags.IsKnownTag(tag))
                {
                    throw new ArgumentException($"Unknown passage tag '{tag}'.");
                }
                target.Add(tag);
            }
        }

        private static void RemoveValidatedTags(HashSet<string> target, IEnumerable<string> tags)
        {
            foreach (string tag in tags)
            {
                if (!PassageTags.IsKnownTag(tag))
                {
                    throw new ArgumentException($"Unknown passage tag '{tag}'.");
                }
                target.Remove(tag);
            }
        }
    }
}
