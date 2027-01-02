using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Numerics;

namespace Sim.Core
{
    /// <summary>
    /// Thresholds and geometry of one worker's runtime step. The numbers are tunables that wait for
    /// worker-perception Q1 (2.12 §12); the caller supplies them, nothing is hard-coded here.
    /// </summary>
    public readonly struct WorkerRuntimeSettings
    {
        /// <param name="suspicionTicks">Quiet ticks after the last stimulus in Suspicion before Reset (same rule as <see cref="WorkerAlertState"/>).</param>
        /// <param name="alertTicks">Quiet ticks after the last stimulus in Alert before Reset.</param>
        /// <param name="sightDistance">Inclusive 3D sight distance from the eye (<see cref="WorkerSight"/>).</param>
        /// <param name="sightHalfAngleDegrees">Horizontal half-angle of the sight sector, 0 to 180.</param>
        /// <param name="hearingRadius">Inclusive horizontal distance from the worker to the centre of a noise source cell.</param>
        /// <param name="minAudibleNoise">Smallest applied noise of one receipt that the worker hears; must be positive.</param>
        /// <param name="catchRadius">Inclusive 3D distance from the worker to a seen pig at which an alerted worker catches it.</param>
        /// <param name="cellSize">World size of one noise source cell on XZ (GridWorldQuery uses 1).</param>
        public WorkerRuntimeSettings(int suspicionTicks, int alertTicks, float sightDistance, float sightHalfAngleDegrees,
            float hearingRadius, decimal minAudibleNoise, float catchRadius, float cellSize = 1f)
        {
            if (suspicionTicks <= 0) throw new ArgumentOutOfRangeException(nameof(suspicionTicks));
            if (alertTicks <= 0) throw new ArgumentOutOfRangeException(nameof(alertTicks));
            if (!float.IsFinite(sightDistance) || sightDistance < 0)
                throw new ArgumentOutOfRangeException(nameof(sightDistance));
            if (!(sightHalfAngleDegrees >= 0 && sightHalfAngleDegrees <= 180))
                throw new ArgumentOutOfRangeException(nameof(sightHalfAngleDegrees));
            if (!float.IsFinite(hearingRadius) || hearingRadius < 0)
                throw new ArgumentOutOfRangeException(nameof(hearingRadius));
            if (minAudibleNoise <= 0m) throw new ArgumentOutOfRangeException(nameof(minAudibleNoise));
            if (!float.IsFinite(catchRadius) || catchRadius < 0)
                throw new ArgumentOutOfRangeException(nameof(catchRadius));
            if (!float.IsFinite(cellSize) || cellSize <= 0)
                throw new ArgumentOutOfRangeException(nameof(cellSize));

            SuspicionTicks = suspicionTicks;
            AlertTicks = alertTicks;
            SightDistance = sightDistance;
            SightHalfAngleDegrees = sightHalfAngleDegrees;
            HearingRadius = hearingRadius;
            MinAudibleNoise = minAudibleNoise;
            CatchRadius = catchRadius;
            CellSize = cellSize;
        }

        public int SuspicionTicks { get; }
        public int AlertTicks { get; }
        public float SightDistance { get; }
        public float SightHalfAngleDegrees { get; }
        public float HearingRadius { get; }
        public decimal MinAudibleNoise { get; }
        public float CatchRadius { get; }
        public float CellSize { get; }
    }

    /// <summary>
    /// Everything a worker carries between ticks. The host stores it and passes it back into the next
    /// step; <see cref="WorkerRuntimeStep"/> itself keeps no state. <c>default</c> is a patrolling worker
    /// without contact history.
    /// </summary>
    public readonly struct WorkerRuntimeState : IEquatable<WorkerRuntimeState>
    {
        public WorkerRuntimeState(WorkerAlertPhase phase, Vector3? target, int remainingTicks, bool inContact,
            int contactEpisodes)
        {
            if (phase < WorkerAlertPhase.Patrol || phase > WorkerAlertPhase.Reset)
                throw new ArgumentOutOfRangeException(nameof(phase));
            if (remainingTicks < 0) throw new ArgumentOutOfRangeException(nameof(remainingTicks));
            if (contactEpisodes < 0) throw new ArgumentOutOfRangeException(nameof(contactEpisodes));

            Phase = phase;
            Target = target;
            RemainingTicks = remainingTicks;
            InContact = inContact;
            ContactEpisodes = contactEpisodes;
        }

        public WorkerAlertPhase Phase { get; }

        /// <summary>Local reaction target; null in Patrol and Reset.</summary>
        public Vector3? Target { get; }

        /// <summary>Quiet ticks still required to enter Reset, or zero outside a reaction.</summary>
        public int RemainingTicks { get; }

        /// <summary>The previous tick had visual contact.</summary>
        public bool InContact { get; }

        /// <summary>Separate uninterrupted visual contacts so far; one continuous contact is one episode.</summary>
        public int ContactEpisodes { get; }

        public bool Equals(WorkerRuntimeState other) => Phase == other.Phase && Nullable.Equals(Target, other.Target)
            && RemainingTicks == other.RemainingTicks && InContact == other.InContact
            && ContactEpisodes == other.ContactEpisodes;

        public override bool Equals(object? obj) => obj is WorkerRuntimeState other && Equals(other);

        public override int GetHashCode() => unchecked((int)WorkerRuntimeStep.HashState(StableHash.FnvOffsetBasis, this));

        public static bool operator ==(WorkerRuntimeState a, WorkerRuntimeState b) => a.Equals(b);
        public static bool operator !=(WorkerRuntimeState a, WorkerRuntimeState b) => !a.Equals(b);
    }

    /// <summary>Worker body this tick. Movement is owned by the caller.</summary>
    public readonly struct WorkerPose
    {
        /// <param name="position">Worker's position, used for hearing and catching.</param>
        /// <param name="eye">Eye position for line-of-sight queries.</param>
        /// <param name="forward">Facing direction with a finite, nonzero XZ projection.</param>
        public WorkerPose(Vector3 position, Vector3 eye, Vector3 forward)
        {
            Position = position;
            Eye = eye;
            Forward = forward;
        }

        public Vector3 Position { get; }
        public Vector3 Eye { get; }
        public Vector3 Forward { get; }
    }

    /// <summary>One pig as the host sees it this tick.</summary>
    public readonly struct WorkerPigSample
    {
        /// <param name="pigId">Host-unique pig identifier.</param>
        /// <param name="position">Pig position; the reaction target and catch distance use it.</param>
        /// <param name="bodyPoints">World-space points sampling the visible body; null or empty uses the position.</param>
        public WorkerPigSample(int pigId, Vector3 position, IReadOnlyList<Vector3>? bodyPoints = null)
        {
            PigId = pigId;
            Position = position;
            BodyPoints = bodyPoints;
        }

        public int PigId { get; }
        public Vector3 Position { get; }
        public IReadOnlyList<Vector3>? BodyPoints { get; }
    }

    /// <summary>What drove the reaction of this tick (worker-perception §9 telemetry).</summary>
    public enum WorkerStimulusCause
    {
        None,
        Sight,
        Noise,
        Both,
    }

    /// <summary>Host tick values the step reads; the step never advances them.</summary>
    public readonly struct WorkerRuntimeTick
    {
        /// <param name="tick">Host simulation tick; noise receipts with this <see cref="NoiseStimulus.Tick"/> are this tick's sounds.</param>
        /// <param name="elapsedDayTicks">Zero-based ticks since the current day began.</param>
        /// <param name="dayPhase">Day phase the host clock reports at <paramref name="elapsedDayTicks"/>.</param>
        public WorkerRuntimeTick(long tick, long elapsedDayTicks, DayPhase dayPhase)
        {
            if (tick < 0) throw new ArgumentOutOfRangeException(nameof(tick));
            if (elapsedDayTicks < 0) throw new ArgumentOutOfRangeException(nameof(elapsedDayTicks));
            if (dayPhase < DayPhase.Feeding || dayPhase > DayPhase.FreeTime)
                throw new ArgumentOutOfRangeException(nameof(dayPhase));
            Tick = tick;
            ElapsedDayTicks = elapsedDayTicks;
            DayPhase = dayPhase;
        }

        public long Tick { get; }
        public long ElapsedDayTicks { get; }
        public DayPhase DayPhase { get; }
    }

    /// <summary>Result of one <see cref="WorkerRuntimeStep.Step"/>; carries the next state.</summary>
    public readonly struct WorkerRuntimeStepResult
    {
        internal WorkerRuntimeStepResult(WorkerRuntimeTick time, WorkerRuntimeState state, string scheduleGoalId,
            bool seesPig, int? seenPigId, string? heardEventId, Vector3? heardPosition, WorkerStimulusCause cause,
            int? caughtPigId, ulong hash)
        {
            Time = time;
            State = state;
            ScheduleGoalId = scheduleGoalId;
            SeesPig = seesPig;
            SeenPigId = seenPigId;
            HeardEventId = heardEventId;
            HeardPosition = heardPosition;
            Cause = cause;
            CaughtPigId = caughtPigId;
            Hash = hash;
        }

        public WorkerRuntimeTick Time { get; }

        /// <summary>State to pass into the next step.</summary>
        public WorkerRuntimeState State { get; }

        /// <summary>Goal of the current day phase from <see cref="WorkerDutySchedule"/>.</summary>
        public string ScheduleGoalId { get; }

        /// <summary>Visibility result: at least one pig was seen this tick.</summary>
        public bool SeesPig { get; }

        /// <summary>The seen pig the worker reacts to; null without sight.</summary>
        public int? SeenPigId { get; }

        /// <summary>Event ID of the heard noise receipt; null when nothing was audible.</summary>
        public string? HeardEventId { get; }

        /// <summary>Centre of the heard source cell at floor height; null when nothing was audible.</summary>
        public Vector3? HeardPosition { get; }

        public WorkerStimulusCause Cause { get; }

        /// <summary>Pig caught this tick, or null.</summary>
        public int? CaughtPigId { get; }

        public bool IsCaught => CaughtPigId.HasValue;

        public WorkerAlertPhase Phase => State.Phase;

        /// <summary>Position to move to during Suspicion and Alert; null otherwise.</summary>
        public Vector3? ReactionTarget => State.Target;

        /// <summary>True when the worker follows the schedule rather than reacting.</summary>
        public bool FollowsSchedule => State.Target == null;

        /// <summary>Platform-stable FNV-1a 64-bit hash of the tick, goal, perception, state and catch.</summary>
        public ulong Hash { get; }
    }

    /// <summary>
    /// Deterministic host step of one worker (R13, R36): <see cref="WorkerSight"/> over the pig samples,
    /// this tick's noise receipts from <see cref="StageNoiseReceipt"/> and the
    /// <see cref="WorkerAlertState"/> rules give the next alert state, while <see cref="WorkerDutySchedule"/>
    /// gives the goal of the day phase. All state goes in and out through <see cref="WorkerRuntimeState"/>;
    /// the step owns no mutable fields, does not touch the day clock, votes, the stage noise counter or
    /// its alertness, and has no RNG.
    /// </summary>
    /// <remarks>
    /// Rules taken from the worker-perception card (Р8, 2.12): confirmed sight raises Alert and moves the
    /// target; an audible receipt without sight raises Suspicion at the sound place and only sustains an
    /// existing Alert; without stimuli the reaction window runs out into Reset and arrival on the route
    /// returns to Patrol. The stage total does not drive the reaction (Q3 open). Until Q4 settles priority,
    /// several visible pigs resolve to the nearest (then the lower ID) and several audible receipts to the
    /// loudest, then the nearest, then the ordinal event ID. A catch is a pig seen this tick by an alerted
    /// worker within the catch radius.
    /// </remarks>
    public sealed class WorkerRuntimeStep
    {
        private readonly WorkerRuntimeSettings _settings;
        private readonly DayPhaseClock _clock;
        private readonly WorkerDutySchedule _schedule;

        /// <exception cref="ArgumentNullException">The clock is null.</exception>
        /// <exception cref="ArgumentException">A goal identifier is null, empty or whitespace.</exception>
        public WorkerRuntimeStep(WorkerRuntimeSettings settings, DayPhaseClock clock, string feedingGoalId,
            string inspectionGoalId, string freedomGoalId, string cleaningGoalId, string freeTimeGoalId)
        {
            if (settings.SuspicionTicks <= 0)
                throw new ArgumentException("Settings must be constructed with their constructor.", nameof(settings));
            _settings = settings;
            _clock = clock ?? throw new ArgumentNullException(nameof(clock));
            _schedule = new WorkerDutySchedule(clock, feedingGoalId, inspectionGoalId, freedomGoalId,
                cleaningGoalId, freeTimeGoalId);
        }

        public WorkerRuntimeSettings Settings => _settings;

        /// <summary>Computes the worker's next state. Inputs are read only; equal inputs give equal results and hashes.</summary>
        /// <param name="previous">State returned by the previous step, or <c>default</c> at the start.</param>
        /// <param name="time">Host tick and day phase.</param>
        /// <param name="world">Geometry for line-of-sight queries.</param>
        /// <param name="pose">Worker's position, eye and facing this tick.</param>
        /// <param name="pigs">Pigs on the stage; IDs must be unique.</param>
        /// <param name="noiseReceipts">Applied noise receipts, e.g. <see cref="StageNoiseReceipt.Stimuli"/>; only this tick's count.</param>
        /// <param name="reachedPatrolRoute">The worker has rejoined the route of the current phase.</param>
        /// <exception cref="ArgumentException">The day phase does not match the clock at the elapsed ticks, or pig IDs repeat.</exception>
        public WorkerRuntimeStepResult Step(WorkerRuntimeState previous, WorkerRuntimeTick time, IWorldQuery world,
            WorkerPose pose, IReadOnlyList<WorkerPigSample> pigs, IReadOnlyList<NoiseStimulus> noiseReceipts,
            bool reachedPatrolRoute = false)
        {
            if (world == null) throw new ArgumentNullException(nameof(world));
            if (pigs == null) throw new ArgumentNullException(nameof(pigs));
            if (noiseReceipts == null) throw new ArgumentNullException(nameof(noiseReceipts));

            DayPhase clockPhase = _clock.GetState(time.ElapsedDayTicks).Phase;
            if (clockPhase != time.DayPhase)
                throw new ArgumentException(
                    $"Day phase {time.DayPhase} does not match {clockPhase} at elapsed day tick {time.ElapsedDayTicks}.",
                    nameof(time));
            string goal = _schedule.GetGoal(time.ElapsedDayTicks);

            int seenIndex = FindSeenPig(world, pose, pigs);
            bool sees = seenIndex >= 0;
            int heardIndex = FindHeardReceipt(time.Tick, pose.Position, noiseReceipts);
            Vector3? heardPosition = heardIndex >= 0 ? CellCentre(noiseReceipts[heardIndex].Source) : (Vector3?)null;

            WorkerStimulus stimulus = sees
                ? new WorkerStimulus(WorkerStimulusKind.ConfirmedSight, pigs[seenIndex].Position)
                : heardPosition.HasValue
                    ? new WorkerStimulus(WorkerStimulusKind.Heard, heardPosition.Value)
                    : default;

            WorkerRuntimeState next = Advance(previous, stimulus, reachedPatrolRoute, sees);

            int? caught = null;
            if (sees && next.Phase == WorkerAlertPhase.Alert &&
                DistanceSquared(pose.Position, pigs[seenIndex].Position) <= (double)_settings.CatchRadius * _settings.CatchRadius)
                caught = pigs[seenIndex].PigId;

            WorkerStimulusCause cause = sees
                ? heardPosition.HasValue ? WorkerStimulusCause.Both : WorkerStimulusCause.Sight
                : heardPosition.HasValue ? WorkerStimulusCause.Noise : WorkerStimulusCause.None;
            int? seenId = sees ? pigs[seenIndex].PigId : (int?)null;
            string? heardId = heardIndex >= 0 ? noiseReceipts[heardIndex].EventId : null;

            ulong hash = ComputeHash(time, goal, next, sees, seenId, heardId, heardPosition, cause, caught);
            return new WorkerRuntimeStepResult(time, next, goal, sees, seenId, heardId, heardPosition, cause, caught, hash);
        }

        /// <summary>The <see cref="WorkerAlertState.Advance"/> transition over an explicit state.</summary>
        private WorkerRuntimeState Advance(WorkerRuntimeState s, WorkerStimulus stimulus, bool reachedPatrolRoute,
            bool sees)
        {
            int episodes = sees && !s.InContact ? checked(s.ContactEpisodes + 1) : s.ContactEpisodes;
            WorkerAlertPhase phase = s.Phase;
            Vector3? target = s.Target;
            int remaining = s.RemainingTicks;

            if (stimulus.Kind != WorkerStimulusKind.None)
            {
                if (stimulus.Kind == WorkerStimulusKind.ConfirmedSight)
                    phase = WorkerAlertPhase.Alert;
                else if (phase != WorkerAlertPhase.Alert)
                    phase = WorkerAlertPhase.Suspicion;

                // Sound can sustain Alert, but only sight moves its last visible target.
                if (phase != WorkerAlertPhase.Alert || stimulus.Kind != WorkerStimulusKind.Heard)
                    target = stimulus.Position;

                remaining = phase == WorkerAlertPhase.Alert ? _settings.AlertTicks : _settings.SuspicionTicks;
            }
            else if (remaining > 0)
            {
                remaining--;
                if (remaining == 0)
                {
                    phase = WorkerAlertPhase.Reset;
                    target = null;
                }
            }
            else if (phase == WorkerAlertPhase.Reset && reachedPatrolRoute)
            {
                phase = WorkerAlertPhase.Patrol;
            }

            return new WorkerRuntimeState(phase, target, remaining, sees, episodes);
        }

        private int FindSeenPig(IWorldQuery world, WorkerPose pose, IReadOnlyList<WorkerPigSample> pigs)
        {
            int best = -1;
            double bestDistance = 0;
            var ids = new HashSet<int>();
            Span<Vector3> single = stackalloc Vector3[1];
            for (int i = 0; i < pigs.Count; i++)
            {
                WorkerPigSample pig = pigs[i];
                if (!ids.Add(pig.PigId))
                    throw new ArgumentException($"Pig ID {pig.PigId} repeats.", nameof(pigs));

                bool visible;
                IReadOnlyList<Vector3>? points = pig.BodyPoints;
                if (points == null || points.Count == 0)
                {
                    single[0] = pig.Position;
                    visible = WorkerSight.CanSee(world, pose.Eye, pose.Forward, _settings.SightDistance,
                        _settings.SightHalfAngleDegrees, single);
                }
                else
                {
                    Vector3[] buffer = points as Vector3[] ?? CopyPoints(points);
                    visible = WorkerSight.CanSee(world, pose.Eye, pose.Forward, _settings.SightDistance,
                        _settings.SightHalfAngleDegrees, buffer);
                }

                if (!visible) continue;
                double distance = DistanceSquared(pose.Position, pig.Position);
                if (best < 0 || distance < bestDistance || (distance == bestDistance && pig.PigId < pigs[best].PigId))
                {
                    best = i;
                    bestDistance = distance;
                }
            }

            return best;
        }

        private static Vector3[] CopyPoints(IReadOnlyList<Vector3> points)
        {
            var buffer = new Vector3[points.Count];
            for (int p = 0; p < buffer.Length; p++) buffer[p] = points[p];
            return buffer;
        }

        private int FindHeardReceipt(long tick, Vector3 listener, IReadOnlyList<NoiseStimulus> receipts)
        {
            int best = -1;
            double bestDistance = 0;
            double radiusSquared = (double)_settings.HearingRadius * _settings.HearingRadius;
            for (int i = 0; i < receipts.Count; i++)
            {
                NoiseStimulus r = receipts[i];
                if (r.Tick != tick || r.AppliedNoise < _settings.MinAudibleNoise)
                    continue;

                Vector3 source = CellCentre(r.Source);
                double dx = (double)source.X - listener.X;
                double dz = (double)source.Z - listener.Z;
                double distance = dx * dx + dz * dz;
                if (!(distance <= radiusSquared))
                    continue;

                if (best < 0) { best = i; bestDistance = distance; continue; }
                NoiseStimulus b = receipts[best];
                int order = r.AppliedNoise != b.AppliedNoise
                    ? (r.AppliedNoise > b.AppliedNoise ? -1 : 1)
                    : distance != bestDistance
                        ? (distance < bestDistance ? -1 : 1)
                        : string.CompareOrdinal(r.EventId, b.EventId);
                if (order < 0) { best = i; bestDistance = distance; }
            }

            return best;
        }

        private Vector3 CellCentre(NoiseSourceCell cell) =>
            new Vector3((cell.X + .5f) * _settings.CellSize, 0f, (cell.Y + .5f) * _settings.CellSize);

        private static double DistanceSquared(Vector3 a, Vector3 b)
        {
            double x = (double)a.X - b.X;
            double y = (double)a.Y - b.Y;
            double z = (double)a.Z - b.Z;
            return x * x + y * y + z * z;
        }

        private static ulong ComputeHash(WorkerRuntimeTick time, string goal, WorkerRuntimeState state, bool sees,
            int? seenId, string? heardId, Vector3? heardPosition, WorkerStimulusCause cause, int? caught)
        {
            Span<byte> buf = stackalloc byte[8];
            ulong hash = StableHash.FnvOffsetBasis;

            BinaryPrimitives.WriteInt64LittleEndian(buf, time.Tick);
            hash = StableHash.Fnv1a64(buf, hash);
            BinaryPrimitives.WriteInt64LittleEndian(buf, time.ElapsedDayTicks);
            hash = StableHash.Fnv1a64(buf, hash);
            BinaryPrimitives.WriteInt32LittleEndian(buf, (int)time.DayPhase);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), (int)cause);
            hash = StableHash.Fnv1a64(buf, hash);
            BinaryPrimitives.WriteUInt64LittleEndian(buf, StableHash.Fnv1a64(goal));
            hash = StableHash.Fnv1a64(buf, hash);

            hash = HashState(hash, state);

            hash = HashOptionalInt(hash, seenId, buf);
            BinaryPrimitives.WriteUInt64LittleEndian(buf, heardId == null ? 0UL : StableHash.Fnv1a64(heardId));
            hash = StableHash.Fnv1a64(buf, hash);
            hash = HashOptionalVector(hash, heardPosition, buf);
            hash = HashOptionalInt(hash, caught, buf);
            return StableHash.Mix64(hash);
        }

        internal static ulong HashState(ulong hash, WorkerRuntimeState state)
        {
            Span<byte> buf = stackalloc byte[8];
            BinaryPrimitives.WriteInt32LittleEndian(buf, (int)state.Phase);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), state.RemainingTicks);
            hash = StableHash.Fnv1a64(buf, hash);
            BinaryPrimitives.WriteInt32LittleEndian(buf, state.ContactEpisodes);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), state.InContact ? 1 : 0);
            hash = StableHash.Fnv1a64(buf, hash);
            return HashOptionalVector(hash, state.Target, buf);
        }

        private static ulong HashOptionalInt(ulong hash, int? value, Span<byte> buf)
        {
            BinaryPrimitives.WriteInt32LittleEndian(buf, value.HasValue ? 1 : 0);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), value ?? 0);
            return StableHash.Fnv1a64(buf, hash);
        }

        /// <summary>Bits of a float with -0 folded into +0, so values equal under == hash equally.</summary>
        private static int CanonicalBits(float f) => f == 0f ? 0 : BitConverter.SingleToInt32Bits(f);

        private static ulong HashOptionalVector(ulong hash, Vector3? value, Span<byte> buf)
        {
            Vector3 v = value ?? default;
            BinaryPrimitives.WriteInt32LittleEndian(buf, value.HasValue ? 1 : 0);
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), CanonicalBits(v.X));
            hash = StableHash.Fnv1a64(buf, hash);
            BinaryPrimitives.WriteInt32LittleEndian(buf, CanonicalBits(v.Y));
            BinaryPrimitives.WriteInt32LittleEndian(buf.Slice(4), CanonicalBits(v.Z));
            return StableHash.Fnv1a64(buf, hash);
        }
    }
}
