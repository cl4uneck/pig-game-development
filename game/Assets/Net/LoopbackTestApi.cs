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
            var connect = Value("--connect", null);
            if (connect != null)
            {
                const string prefix = LoopbackPeer.Address + ":";
                if (!connect.StartsWith(prefix, StringComparison.Ordinal) ||
                    !ushort.TryParse(connect.Substring(prefix.Length), NumberStyles.None,
                        CultureInfo.InvariantCulture, out var remotePort) || remotePort == 0)
                    throw new ArgumentException("Expected --connect 127.0.0.1:<port>");
                if (port != 0 && port != remotePort) throw new ArgumentException("Conflicting --connect and --port");
                port = remotePort;
            }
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
            LoopbackPeer.StartClient(_admission, boundPort, Profile, mode, preferredSibling: LoopbackPeer.GuestPigId);

        public static LoopbackPeer StartFromArguments(params string[] args)
        {
            // LoopbackJournalEntry owns startup and validation for test sessions.
            if (Array.IndexOf(args, "--test-session") >= 0) return null;
            int role = Array.IndexOf(args, "--role");
            if (role < 0 || Array.IndexOf(args, "--lobby-key") < 0) return null;
            var api = new LoopbackTestApi(args);
            return (role + 1 < args.Length ? args[role + 1] : null) switch
            {
                "host" when Array.IndexOf(args, "--connect") >= 0 => throw new ArgumentException("--connect requires client role"),
                "host" => api.StartHost(),
                "client" when api.Port == 0 => throw new ArgumentException("Missing client endpoint"),
                "client" => api.StartClient(api.Port),
                _ => throw new ArgumentException("Invalid --role")
            };
        }

#if !UNITY_EDITOR
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        private static void StartFromCommandLine()
        {
            var peer = StartFromArguments(Environment.GetCommandLineArgs());
            if (peer != null) Application.quitting += peer.Dispose;
        }
#endif
    }
}
#endif
