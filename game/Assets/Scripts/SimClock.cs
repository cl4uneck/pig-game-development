using Sim.Core;
using UnityEngine;

namespace Pig.Game
{
    /// <summary>Drives a Sim.Core tick counter from Unity's fixed step. Proves the game assembly sees Sim.Core.</summary>
    public sealed class SimClock : MonoBehaviour
    {
        private readonly SimTick _tick = new SimTick();

        public long CurrentTick => _tick.Current;

        private void Awake()
        {
            Time.fixedDeltaTime = (float)SimTick.SecondsPerTick;
        }

        private void FixedUpdate()
        {
            _tick.Advance();
        }
    }
}
