#if UNITY_EDITOR || DEVELOPMENT_BUILD
using System;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using UnityEngine;

namespace Pig.Net
{
    /// <summary>Direct localhost Test API. The caller owns the returned peer.</summary>
    public sealed class LoopbackTestApi
    {
        private readonly Guid _admission;
        public string LobbyHash { get; }
        public ushort Port { get; }
        public LoopbackProfile Profile { get; }

        public LoopbackTestApi(params string[] args)
        {
            string Value(string flag, string fallback)
            {
                int index = Array.IndexOf(args, flag);
                if (index < 0) return fallback;
                if (index != Array.LastIndexOf(args, flag) || index + 1 == args.Length ||
                    string.IsNullOrWhiteSpace(args[index + 1]) || args[index + 1].StartsWith("--"))
                    throw new ArgumentException($"Expected one value for {flag}");
                return args[index + 1];
            }

            if (!ushort.TryParse(Value("--port", "0"), NumberStyles.None, CultureInfo.InvariantCulture, out var port))
                throw new ArgumentException("Invalid --port");
            Port = port;
            var name = Value("--netprofile", "P0");
            if (!Enum.TryParse<LoopbackProfile>(name, out var profile) || !Enum.IsDefined(typeof(LoopbackProfile), profile)
                || profile.ToString() != name)
                throw new ArgumentException("Invalid --netprofile");
            Profile = profile;
            var key = Value("--lobby-key", null) ?? throw new ArgumentException("Missing --lobby-key");
            using var sha = SHA256.Create();
            var digest = sha.ComputeHash(Encoding.UTF8.GetBytes(key));
            LobbyHash = BitConverter.ToString(digest).Replace("-", "").ToLowerInvariant();
            // Keep the 16-byte C5.1 admission payload separate from the digest exported in reports.
            _admission = new Guid(sha.ComputeHash(Encoding.UTF8.GetBytes("Pig.T1\0" + key)).AsSpan(0, 16));
        }

        public LoopbackPeer StartHost(MovementMode mode = MovementMode.Prediction) =>
            LoopbackPeer.StartHost(_admission, Port, Profile, mode);

        public LoopbackPeer StartClient(ushort boundPort, MovementMode mode = MovementMode.Prediction) =>
            LoopbackPeer.StartClient(_admission, boundPort, Profile, mode);

#if !UNITY_EDITOR
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        private static void StartFromCommandLine()
        {
            var args = Environment.GetCommandLineArgs();
            int role = Array.IndexOf(args, "--role");
            if (role < 0 || Array.IndexOf(args, "--lobby-key") < 0) return;
            var api = new LoopbackTestApi(args);
            var peer = (role + 1 < args.Length ? args[role + 1] : null) switch
            {
                "host" => api.StartHost(),
                "client" => api.StartClient(api.Port),
                _ => throw new ArgumentException("Invalid --role")
            };
            Application.quitting += peer.Dispose;
        }
#endif
    }
}
#endif
