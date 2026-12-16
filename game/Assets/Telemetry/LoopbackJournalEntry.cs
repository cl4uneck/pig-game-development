#if UNITY_EDITOR || DEVELOPMENT_BUILD
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security;
using Pig.Net;
using Unity.Netcode;
using UnityEngine;
using Debug = UnityEngine.Debug;

namespace Pig.Game.Telemetry
{
    /// <summary>Opt-in T1 entry point. The player can use the same connection without recording.</summary>
    public sealed class LoopbackJournalEntry : MonoBehaviour
    {
        private const string Mode = "direct";
        private const string Method = "ip";
        private const string Loopback = "127.0.0.1:";
        private readonly Dictionary<string, string> _labels = new Dictionary<string, string>();
        private string _directory;
        private Guid _key;
        private ushort _port;
        private bool _host;
        private string _session;
        private string _slot;
        private bool _record;
        private Stream _file;
        private SessionJournal _journal;
        private string _attempt;
        private readonly Stopwatch _elapsed = new Stopwatch();
        private bool _hasResult;
        private bool _connected;
        private bool _started;
        private bool _stopped;

        public LoopbackPeer Peer { get; private set; }
        public bool Recording => _journal != null;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        private static void Bootstrap()
        {
            Create(Environment.GetCommandLineArgs(), Application.persistentDataPath);
        }

        public static LoopbackJournalEntry Create(string[] args, string dataPath)
        {
            if (!Array.Exists(args, arg => arg == "--test-session")) return null;
            try
            {
                string session = Option(args, "--test-session");
                string role = Option(args, "--role");
                bool host = role == "host";
                string slot = Option(args, "--tester-slot") ?? (host ? "host" : "tester-01");
                string endpoint = Option(args, "--connect");
                ushort port = 0;
                if ((!host && role != "client") || host != (slot == "host") ||
                    !Guid.TryParse(Option(args, "--lobby-key"), out Guid key) || key == Guid.Empty ||
                    (Option(args, "--transport") ?? Mode) != Mode || Option(args, "--join-code") != null ||
                    (host && (endpoint != null || (Option(args, "--port") ?? "0") != "0")) ||
                    (!host && (endpoint == null || !endpoint.StartsWith(Loopback, StringComparison.Ordinal) ||
                        !ushort.TryParse(endpoint.Substring(Loopback.Length), NumberStyles.None,
                            CultureInfo.InvariantCulture, out port) || port == 0)))
                    throw new ArgumentException();

                // Apply the writer's allowlists before using either identifier in a filename.
                _ = new SessionJournal(Stream.Null, session, slot, Application.version);
                var entry = new GameObject("T1 Session").AddComponent<LoopbackJournalEntry>();
                entry._directory = Path.Combine(dataPath, "SessionJournals");
                entry._host = host;
                entry._key = key;
                entry._port = port;
                entry._session = session;
                entry._slot = slot;
                DontDestroyOnLoad(entry.gameObject);
                return entry;
            }
            catch (ArgumentException)
            {
                Debug.LogWarning("T1: invalid test session arguments.");
                return null;
            }
        }

        private static string Option(string[] args, string name)
        {
            int index = Array.IndexOf(args, name);
            if (index < 0) return null;
            if (index != Array.LastIndexOf(args, name) || index + 1 >= args.Length ||
                string.IsNullOrEmpty(args[index + 1]) || args[index + 1].StartsWith("--", StringComparison.Ordinal))
                throw new ArgumentException();
            return args[index + 1];
        }

        private void Awake()
        {
            // This internal T1 table uses plain fields only. Keep QA labels out of the release UI.
            int column = Application.systemLanguage == SystemLanguage.Russian ? 2 : 1;
            using var rows = new StringReader(Resources.Load<TextAsset>("t1_journal").text);
            rows.ReadLine();
            while (rows.ReadLine() is string row)
            {
                if (string.IsNullOrWhiteSpace(row)) continue;
                var cells = row.Split(',');
                if (cells.Length != 9 || row.Contains('"')) throw new FormatException("Invalid T1 label row.");
                _labels.Add(cells[0], cells[column]);
            }
        }

        private void OnGUI()
        {
            GUILayout.BeginArea(new Rect(12, 12, 320, 110), GUI.skin.box);
            if (Peer == null)
            {
                var record = _labels["t1_journal.action.record"];
                var enter = _labels[_host ? "t1_journal.action.host" : "t1_journal.action.connect"];
                _record = GUILayout.Toggle(_record, record);
                if (GUILayout.Button(enter))
                    Enter(_record);
            }
            else
            {
                var state = _host ? _labels["t1_journal.status.port"].Replace("{port}", Peer.Port.ToString()) :
                    _labels[_started ? "t1_journal.status.playing" : "t1_journal.status.waiting"];
                var stop = _labels["t1_journal.action.stop"];
                GUILayout.Label(state);
                if (Recording && GUILayout.Button(stop)) StopRecording();
            }
            GUILayout.EndArea();
        }

        public void Enter(bool record)
        {
            if (Peer != null) return;
            var press = DateTimeOffset.UtcNow;
            _elapsed.Restart();
            // Keep the random id below the export scanner’s 32-character token threshold.
            _attempt = "a" + Guid.NewGuid().ToString("N").Substring(0, 24);
            _hasResult = _connected = _started = _stopped = false;
            _record = record;
            if (record)
            {
                try
                {
                    Directory.CreateDirectory(_directory);
                    var path = Path.Combine(_directory, $"{_session}-{_slot}.jsonl");
                    _file = new FileStream(path, FileMode.Append, FileAccess.Write, FileShare.Read);
                    _journal = new SessionJournal(_file, _session, _slot, Application.version);
                }
                catch (Exception e) when (IsFileError(e))
                {
                    RecordingFailed();
                }
            }

            if (!_host) Write(j => j.RecordConnectAttempt(press, Mode, Method, _attempt, press));
            try
            {
                Peer = _host ? LoopbackPeer.StartHost(_key) : LoopbackPeer.StartClient(_key, _port,
                    preferredSibling: LoopbackPeer.GuestPigId);
            }
            catch (InvalidOperationException)
            {
                StopRecording();
                Debug.LogWarning("T1: transport did not start.");
                return;
            }
            Peer.Manager.OnClientConnectedCallback += Connected;
            if (_host)
            {
                Write(j => j.RecordSessionCreated(DateTimeOffset.UtcNow, Mode, Method));
                // Registered after C5.2's PublishSnapshot. Pre-join AI ticks are never network starts.
                Peer.Manager.NetworkTickSystem.Tick += HostTick;
            }
            else
            {
                Peer.SnapshotAccepted += FirstSnapshot;
                Peer.Manager.OnClientDisconnectCallback += Disconnected;
                Peer.Manager.OnClientStopped += Stopped;
            }
        }

        private void Connected(ulong client)
        {
            if (_host)
            {
                if (client == NetworkManager.ServerClientId) return;
                Write(j => j.RecordPlayersJoined(DateTimeOffset.UtcNow, Mode, Method,
                    Peer.Manager.ConnectedClientsIds.Count));
            }
            else
            {
                if (_connected || client != Peer.Manager.LocalClientId) return;
                _connected = true;
                Result("ok", "connected");
            }
        }

        private void Result(string outcome, string reason)
        {
            if (_hasResult) return;
            _hasResult = true;
            long ms = _elapsed.ElapsedMilliseconds;
            Write(j => j.RecordConnectResult(DateTimeOffset.UtcNow, Mode, Method, _attempt, outcome, reason, ms));
        }

        private void Disconnected(ulong client)
        {
            if (!_connected && Peer.Manager.DisconnectEvent is NetworkTransport.DisconnectEvents.ProtocolTimeout
                or NetworkTransport.DisconnectEvents.MaxConnectionAttempts)
                Result("timeout", "transport_timeout");
            // No closed reason for refusal/cancellation in v0. Keep the attempt, never invent a timeout.
            _connected = false;
        }

        private void Stopped(bool wasHost) => _stopped = true;

        private void HostTick()
        {
            if (!_started && Peer.ControllerPeerId != 0 &&
                Peer.Manager.ConnectedClients.ContainsKey(Peer.ControllerPeerId))
                FirstSnapshot(Peer.LatestSnapshot?.Tick ?? 0);
        }

        private void Update()
        {
            if (_stopped && Peer != null) Leave();
        }

        private void FirstSnapshot(long tick)
        {
            if (_started || tick < 1 || (!_host && !_connected)) return;
            // NGO can accept several snapshots before Update. Timestamp the first one here.
            var received = DateTimeOffset.UtcNow;
            _started = true;
            Write(j => j.RecordNetPlayStarted(received, Mode, Method, _attempt, tick));
        }

        private static bool IsFileError(Exception error) =>
            error is IOException or UnauthorizedAccessException or SecurityException;

        private void Write(Action<SessionJournal> write)
        {
            if (!Recording) return;
            try { write(_journal); }
            catch (Exception e) when (IsFileError(e)) { RecordingFailed(); }
        }

        private void RecordingFailed()
        {
            StopRecording();
            Debug.LogWarning("T1: local session journal unavailable.");
        }

        public void StopRecording()
        {
            _record = false;
            _journal = null;
            try { _file?.Dispose(); }
            catch (Exception e) when (IsFileError(e)) { Debug.LogWarning("T1: journal close failed."); }
            _file = null;
        }

        private void OnDestroy() => Leave();

        private void Leave()
        {
            StopRecording();
            if (Peer == null) return;
            if (Peer.Manager != null)
            {
                Peer.Manager.OnClientConnectedCallback -= Connected;
                if (_host)
                {
                    if (Peer.Manager.NetworkTickSystem != null)
                        Peer.Manager.NetworkTickSystem.Tick -= HostTick;
                }
                else
                {
                    Peer.SnapshotAccepted -= FirstSnapshot;
                    Peer.Manager.OnClientDisconnectCallback -= Disconnected;
                    Peer.Manager.OnClientStopped -= Stopped;
                }
                Peer.Dispose();
            }
            Peer = null;
        }
    }
}
#endif
