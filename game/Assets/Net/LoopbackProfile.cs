using System;
using Unity.Netcode;
using Unity.Netcode.Transports.UTP;
using Unity.Networking.Transport;
using Unity.Networking.Transport.Utilities;

namespace Pig.Net
{
    public enum LoopbackProfile { P0, P1, P2, P3 }
    public enum MovementMode { Prediction, Owner }

    // NGO 2.14's SetDebugSimulatorParameters is obsolete and has no effect. Configure the
    // existing UTP simulator stage in the Editor and development player instead.
    internal sealed class LoopbackDriver : INetworkStreamDriverConstructor
    {
        private readonly LoopbackProfile _profile;
        private readonly bool _host;

        private LoopbackDriver(LoopbackProfile profile, bool host)
        {
            _profile = profile;
            _host = host;
        }

        public static bool Start(NetworkManager manager, bool host, LoopbackProfile profile)
        {
            if (profile == LoopbackProfile.P0) return host ? manager.StartHost() : manager.StartClient();
#if !UNITY_EDITOR && !DEVELOPMENT_BUILD
            throw new NotSupportedException("Network simulation requires a development build.");
#else
            // NGO exposes a global factory. Limit its lifetime to synchronous startup on the main thread.
            var previous = UnityTransport.s_DriverConstructor;
            try
            {
                UnityTransport.s_DriverConstructor = new LoopbackDriver(profile, host);
                return host ? manager.StartHost() : manager.StartClient();
            }
            finally
            {
                UnityTransport.s_DriverConstructor = previous;
            }
#endif
        }

        public void CreateDriver(UnityTransport transport, out NetworkDriver driver,
            out NetworkPipeline unreliable, out NetworkPipeline sequenced, out NetworkPipeline reliable)
        {
            var (delay, jitter, loss) = _profile switch
            {
                LoopbackProfile.P1 => (100, 10, 2),
                LoopbackProfile.P2 => (150, 20, 5),
                LoopbackProfile.P3 => (250, 0, 10),
                _ => throw new ArgumentOutOfRangeException(nameof(_profile))
            };
            var settings = transport.GetDefaultNetworkSettings();
            // Apply the contract once per direction. Separate seeds keep the two loss streams independent.
            settings.WithSimulatorStageParameters(128, mode: ApplyMode.SentPacketsOnly,
                packetDelayMs: delay, packetJitterMs: jitter, packetDropPercentage: loss,
                randomSeed: _host ? 61u : 62u);
            driver = NetworkDriver.Create(new UDPNetworkInterface(), settings);
            transport.GetDefaultPipelineConfigurations(ref driver, out var a, out var b, out var c);
            unreliable = driver.CreatePipeline(a);
            sequenced = driver.CreatePipeline(b);
            reliable = driver.CreatePipeline(c);
        }
    }
}
