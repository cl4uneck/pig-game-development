using System;
using System.Diagnostics;
using System.Globalization;
using System.Linq;
using Unity.Profiling;
using UnityEngine;
using Debug = UnityEngine.Debug;

namespace Pig.Perf
{
    /// <summary>
    /// Opt-in player PerfProbe (ADR-011 / task 2.16). Complete no-op unless launched with
    /// <c>-perf-probe</c> or <c>--perf-probe</c>. Measures gap-free host whole-frame duration
    /// via monotonic <see cref="Stopwatch"/> at <c>[DefaultExecutionOrder(-32000)]</c>, while
    /// also sampling <see cref="FrameTimingManager"/> and <see cref="ProfilerRecorder"/> metrics
    /// into telemetry summaries. Stages each run and emits <c>perf.json</c> v1 through
    /// <see cref="PerfCapture.Write"/> once all 3 runs complete.
    /// </summary>
    [DefaultExecutionOrder(-32000)]
    public sealed class PerfProbe : MonoBehaviour
    {
        public const string EmbeddedBuildShaResource = "perf_build_sha";

        private static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;

        private PerfProbeOptions _options;
        private PerfProbeAccumulator _accumulator;
        private FrameTiming[] _frameTimings;
        private ProfilerRecorder _mainThreadRecorder;
        private ProfilerRecorder _systemUsedMemoryRecorder;
        private ProfilerRecorder _gcReservedMemoryRecorder;
        private ProfilerRecorder _gcUsedMemoryRecorder;
        private long _previousTimestamp;
        private bool _completed;
        private bool _recordersStarted;
        private string _resolvedBuildSha;

        public bool Completed { get; private set; }
        public int ExitCode { get; private set; }
        public string LastRunPath { get; private set; }
        public string LastTelemetryPath { get; private set; }
        public string LastError { get; private set; }
        public PerfProbeAggregateResult LastAggregateResult { get; private set; }
        public PerfProbeTelemetrySummary LastTelemetrySummary { get; private set; }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        private static void Bootstrap()
        {
            Create(Environment.GetCommandLineArgs());
        }

        /// <summary>
        /// Parses CLI args and spawns a <see cref="PerfProbe"/> GameObject only when enabled.
        /// Returns <c>null</c> when disabled (zero overhead) or on invalid arguments.
        /// </summary>
        public static PerfProbe Create(string[] args)
        {
            var status = PerfProbeOptions.TryParse(args, out PerfProbeOptions options, out string error);
            if (status == PerfProbeParseStatus.Disabled)
            {
                return null;
            }
            if (status == PerfProbeParseStatus.Error)
            {
                Debug.LogError($"[PerfProbe] Invalid arguments: {error}");
                if (!Application.isEditor && !HasFlag(args, "perf-no-quit"))
                {
                    Application.Quit(2);
                }
                return null;
            }

            string resolvedBuildSha = ResolveBuildSha(options);
            if (!PerfProbeOptions.IsValidBuildSha(resolvedBuildSha))
            {
                Debug.LogError(
                    $"[PerfProbe] Missing or invalid build SHA: pass -perf-build-sha <hex> or embed non-zero '{EmbeddedBuildShaResource}' resource (ADR-011).");
                if (!Application.isEditor && !HasFlag(args, "perf-no-quit"))
                {
                    Application.Quit(2);
                }
                return null;
            }

            var go = new GameObject("PerfProbe");
            DontDestroyOnLoad(go);
            var probe = go.AddComponent<PerfProbe>();
            probe.Initialize(options, resolvedBuildSha);
            return probe;
        }

        public void Initialize(PerfProbeOptions options)
        {
            _options = options ?? throw new ArgumentNullException(nameof(options));
            string resolvedBuildSha = ResolveBuildSha(options);
            if (!PerfProbeOptions.IsValidBuildSha(resolvedBuildSha))
            {
                LastError = $"Missing or invalid build SHA: pass -perf-build-sha <hex> or embed non-zero '{EmbeddedBuildShaResource}' resource (ADR-011).";
                ExitCode = 2;
                Completed = true;
                _completed = true;
                throw new InvalidOperationException(LastError);
            }
            Initialize(options, resolvedBuildSha);
        }

        private void Initialize(PerfProbeOptions options, string resolvedBuildSha)
        {
            _options = options;
            _resolvedBuildSha = resolvedBuildSha;
            _accumulator = new PerfProbeAccumulator();
            _accumulator.SetFrameTimingEnabled(FrameTimingManager.IsFeatureEnabled());
            _frameTimings = new FrameTiming[4];
            _previousTimestamp = 0;
            _completed = false;
            Completed = false;
            ExitCode = 0;
            LastRunPath = null;
            LastTelemetryPath = null;
            LastError = null;
            LastAggregateResult = null;
            LastTelemetrySummary = null;

            // Ensure automated/unfocused player runs keep ticking frames (project default is runInBackground: 0).
            Application.runInBackground = true;

            if (_options.DisableVSync)
            {
                QualitySettings.vSyncCount = 0;
                Application.targetFrameRate = -1;
            }

            StartRecorders();
            Debug.Log(
                $"[PerfProbe] Enabled scenario={_options.Scenario} sha={_resolvedBuildSha} " +
                $"seed={_options.Seed} window=[{_options.StartSeconds.ToString("R", Invariant)}, {_options.EndSeconds.ToString("R", Invariant)}]s " +
                $"tail={_options.TailSeconds.ToString("R", Invariant)}s injectDelayMs={_options.InjectDelayMs.ToString("R", Invariant)} " +
                $"frameTimingEnabled={FrameTimingManager.IsFeatureEnabled()} out={_options.OutputPath}");
        }

        private void Update()
        {
            if (_options == null || _completed)
            {
                return;
            }

            long now = Stopwatch.GetTimestamp();
            if (_previousTimestamp == 0)
            {
                // t = 0: start of the first scenario frame.
                _previousTimestamp = now;
                FrameTimingManager.CaptureFrameTimings();
                if (_options.InjectDelayMs > 0.0)
                {
                    PerfProbeDelay.SpinWaitMs(_options.InjectDelayMs);
                }
                return;
            }

            double ms = Math.Round((now - _previousTimestamp) * 1000.0 / Stopwatch.Frequency, 3);
            _previousTimestamp = now;
            if (ms <= 0.0)
            {
                ms = 0.001;
            }

            _accumulator.RecordFrame(ms);
            SampleFrameTimingManager();
            SampleProfilerRecorders();

            if (_accumulator.HasReachedEnd(_options.TargetEndSeconds))
            {
                CompleteRun();
                return;
            }

            if (_options.InjectDelayMs > 0.0)
            {
                PerfProbeDelay.SpinWaitMs(_options.InjectDelayMs);
            }
        }

        private void SampleFrameTimingManager()
        {
            FrameTimingManager.CaptureFrameTimings();
            uint count = FrameTimingManager.GetLatestTimings((uint)_frameTimings.Length, _frameTimings);
            if (count == 0)
            {
                _accumulator.RecordFrameTimingZero();
                return;
            }

            var latest = _frameTimings[0];
            _accumulator.RecordFrameTimingSample(
                latest.frameStartTimestamp,
                latest.cpuFrameTime,
                latest.cpuMainThreadFrameTime,
                latest.cpuRenderThreadFrameTime,
                latest.gpuFrameTime);
        }

        private void SampleProfilerRecorders()
        {
            if (_mainThreadRecorder.Valid && _mainThreadRecorder.Count > 0)
            {
                _accumulator.RecordMainThreadMs(_mainThreadRecorder.LastValue / 1_000_000.0);
            }
            if (_systemUsedMemoryRecorder.Valid && _systemUsedMemoryRecorder.Count > 0)
            {
                _accumulator.RecordSystemUsedMemory(_systemUsedMemoryRecorder.LastValue);
            }
            if (_gcReservedMemoryRecorder.Valid && _gcReservedMemoryRecorder.Count > 0)
            {
                _accumulator.RecordGcReservedMemory(_gcReservedMemoryRecorder.LastValue);
            }
            if (_gcUsedMemoryRecorder.Valid && _gcUsedMemoryRecorder.Count > 0)
            {
                _accumulator.RecordGcUsedMemory(_gcUsedMemoryRecorder.LastValue);
            }
        }

        private void CompleteRun()
        {
            _completed = true;
            DisposeRecorders();

            try
            {
                int runIndex = PerfProbeRunStore.ResolveRunIndex(
                    _options.WorkDir, _options.RunIndex, _options.TotalRuns);
                string qualityName = "";
                string[] qualityNames = QualitySettings.names;
                int level = QualitySettings.GetQualityLevel();
                if (qualityNames != null && level >= 0 && level < qualityNames.Length)
                {
                    qualityName = qualityNames[level];
                }

                var summary = _accumulator.BuildSummary(_options.StartSeconds, _options.EndSeconds);
                LastTelemetrySummary = summary;

                var runData = new PerfProbeRunData
                {
                    RunIndex = runIndex,
                    TotalRuns = _options.TotalRuns,
                    BuildSha = _resolvedBuildSha,
                    Scenario = _options.Scenario,
                    Seed = _options.Seed,
                    Device = _options.DeviceOverride ?? BuildDeviceString(),
                    Width = Screen.width,
                    Height = Screen.height,
                    WarmupSeconds = _options.WarmupSeconds,
                    WindowSeconds = _options.WindowSeconds,
                    TailSeconds = _options.TailSeconds,
                    VSyncCount = QualitySettings.vSyncCount,
                    TargetFrameRate = Application.targetFrameRate,
                    QualityLevel = qualityName,
                    FullScreenMode = Screen.fullScreenMode.ToString(),
                    DisableVSync = _options.DisableVSync,
                    InjectDelayMs = _options.InjectDelayMs,
                    FrameSource = PerfProbeRunData.DefaultFrameSource,
                    FrameTimingEnabled = summary.FrameTimingEnabled,
                    MeasuredUtc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ", Invariant),
                    FramesMs = _accumulator.FramesMs.ToList(),
                    Telemetry = summary
                };

                LastRunPath = PerfProbeRunStore.SaveRun(_options.WorkDir, runData);
                if (!string.IsNullOrEmpty(_options.TelemetryOutputPath))
                {
                    LastTelemetryPath = PerfProbeRunStore.WriteTelemetryJson(_options.TelemetryOutputPath, runData);
                }

                if (!PerfProbeRunStore.TryAggregateAndWrite(
                    _options.WorkDir, _options.OutputPath, _options.TotalRuns,
                    out PerfProbeAggregateResult aggregate, out string error))
                {
                    LastError = error;
                    ExitCode = 1;
                    Completed = true;
                    Debug.LogError($"[PerfProbe] Aggregation failed: {error}");
                    QuitIfRequested(1);
                    return;
                }

                LastAggregateResult = aggregate;
                ExitCode = 0;
                Completed = true;
                if (aggregate.Complete)
                {
                    string p95Text = string.Join(", ", aggregate.RunP95Ms.Select(v => v.ToString("F3", Invariant)));
                    Debug.Log(
                        $"[PerfProbe] Run {runIndex}/{_options.TotalRuns} saved -> {LastRunPath}. " +
                        $"Aggregated perf.json -> {aggregate.OutputPath} p95_ms=[{p95Text}] " +
                        $"spread={aggregate.SpreadFraction.ToString("F6", Invariant)}");
                }
                else
                {
                    string p95Text = summary.WindowP95Ms.HasValue
                        ? summary.WindowP95Ms.Value.ToString("F3", Invariant)
                        : "n/a";
                    Debug.Log(
                        $"[PerfProbe] Run {runIndex}/{_options.TotalRuns} saved -> {LastRunPath} " +
                        $"(frames={summary.FramesTotal}, inWindow={summary.FramesInWindow}, p95_ms={p95Text}, " +
                        $"pending {aggregate.RunsPresent}/{aggregate.TotalRuns}).");
                }
                QuitIfRequested(0);
            }
            catch (Exception ex)
            {
                LastError = ex.Message;
                ExitCode = 1;
                Completed = true;
                Debug.LogError($"[PerfProbe] Failed: {ex}");
                QuitIfRequested(1);
            }
        }

        private void StartRecorders()
        {
            DisposeRecorders();
            _mainThreadRecorder = ProfilerRecorder.StartNew(ProfilerCategory.Internal, "Main Thread");
            _systemUsedMemoryRecorder = ProfilerRecorder.StartNew(ProfilerCategory.Memory, "System Used Memory");
            _gcReservedMemoryRecorder = ProfilerRecorder.StartNew(ProfilerCategory.Memory, "GC Reserved Memory");
            _gcUsedMemoryRecorder = ProfilerRecorder.StartNew(ProfilerCategory.Memory, "GC Used Memory");
            _recordersStarted = true;
        }

        private void DisposeRecorders()
        {
            if (!_recordersStarted)
            {
                return;
            }
            if (_mainThreadRecorder.Valid) _mainThreadRecorder.Dispose();
            if (_systemUsedMemoryRecorder.Valid) _systemUsedMemoryRecorder.Dispose();
            if (_gcReservedMemoryRecorder.Valid) _gcReservedMemoryRecorder.Dispose();
            if (_gcUsedMemoryRecorder.Valid) _gcUsedMemoryRecorder.Dispose();
            _recordersStarted = false;
        }

        private void OnDestroy()
        {
            DisposeRecorders();
        }

        private void QuitIfRequested(int exitCode)
        {
            if (_options.QuitOnComplete && !Application.isEditor)
            {
                Application.Quit(exitCode);
            }
        }

        private static string ResolveBuildSha(PerfProbeOptions options)
        {
            if (options == null)
            {
                return null;
            }
            if (options.HasExplicitBuildSha)
            {
                return PerfProbeOptions.IsValidBuildSha(options.BuildSha) ? options.BuildSha : null;
            }
            var embedded = Resources.Load<TextAsset>(EmbeddedBuildShaResource);
            if (embedded != null)
            {
                string candidate = embedded.text?.Trim();
                if (PerfProbeOptions.IsValidBuildSha(candidate))
                {
                    return candidate;
                }
            }
            return null;
        }

        private static string BuildDeviceString() =>
            $"{SystemInfo.deviceModel} | {SystemInfo.processorType} | " +
            $"{SystemInfo.graphicsDeviceName} ({SystemInfo.graphicsDeviceType}) | " +
            $"{SystemInfo.systemMemorySize.ToString(Invariant)} MB | {SystemInfo.operatingSystem}";

        private static bool HasFlag(string[] args, string flagName)
        {
            if (args == null)
                return false;
            string single = "-" + flagName;
            string dbl = "--" + flagName;
            foreach (string arg in args)
            {
                if (arg == single || arg == dbl)
                    return true;
            }
            return false;
        }
    }
}
