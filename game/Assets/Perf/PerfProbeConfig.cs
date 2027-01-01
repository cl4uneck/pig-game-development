using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Numerics;
using System.Text;

namespace Pig.Perf
{
    public enum PerfProbeParseStatus
    {
        Disabled = 0,
        Enabled = 1,
        Error = 2
    }

    /// <summary>Parsed command-line configuration for the player PerfProbe.</summary>
    public sealed class PerfProbeOptions
    {
        public const int RequiredRuns = 3;
        public const string DefaultScenario = "player-perf-probe";
        public const double DefaultWarmupSeconds = 60.0;
        public const double DefaultWindowSeconds = 900.0;
        public const double DefaultTailSeconds = 1.0;

        private static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;

        public string OutputPath { get; private set; }
        public string WorkDir { get; private set; }
        public string TelemetryOutputPath { get; private set; }
        public string BuildSha { get; private set; }
        public bool HasExplicitBuildSha { get; private set; }
        public string Scenario { get; private set; }
        public long Seed { get; private set; }
        public string DeviceOverride { get; private set; }
        public double WarmupSeconds { get; private set; }
        public double WindowSeconds { get; private set; }
        public double TailSeconds { get; private set; }
        public int RunIndex { get; private set; }
        public int TotalRuns { get; private set; }
        public bool DisableVSync { get; private set; }
        public double InjectDelayMs { get; private set; }
        public bool QuitOnComplete { get; private set; }

        public double StartSeconds => WarmupSeconds;
        public double EndSeconds => WarmupSeconds + WindowSeconds;
        public double TargetEndSeconds => WarmupSeconds + WindowSeconds + TailSeconds;

        public static bool IsValidBuildSha(string value) =>
            PerfCapture.IsValidBuildSha(value);

        /// <summary>
        /// Parses PerfProbe CLI flags (accepting both <c>-perf-*</c> and <c>--perf-*</c>).
        /// Returns <see cref="PerfProbeParseStatus.Disabled"/> when the enable flag is absent.
        /// Unrelated flags (Unity or other game flags) are ignored.
        /// </summary>
        public static PerfProbeParseStatus TryParse(
            string[] args, out PerfProbeOptions options, out string error)
        {
            options = null;
            error = null;
            if (args == null || args.Length == 0)
            {
                return PerfProbeParseStatus.Disabled;
            }

            bool enabled = false;
            for (int i = 0; i < args.Length; i++)
            {
                if (NormalizeFlag(args[i]) == "perf-probe")
                {
                    enabled = true;
                    break;
                }
            }
            if (!enabled)
            {
                return PerfProbeParseStatus.Disabled;
            }

            var seen = new HashSet<string>(StringComparer.Ordinal);
            var parsed = new PerfProbeOptions
            {
                BuildSha = null,
                HasExplicitBuildSha = false,
                Scenario = DefaultScenario,
                Seed = 0,
                WarmupSeconds = DefaultWarmupSeconds,
                WindowSeconds = DefaultWindowSeconds,
                TailSeconds = DefaultTailSeconds,
                RunIndex = 0, // 0 = auto-select first missing slot in 1..TotalRuns
                TotalRuns = RequiredRuns,
                DisableVSync = true,
                InjectDelayMs = 0.0,
                QuitOnComplete = true
            };

            try
            {
                for (int i = 0; i < args.Length; i++)
                {
                    string flag = NormalizeFlag(args[i]);
                    if (flag == null)
                    {
                        continue;
                    }

                    switch (flag)
                    {
                        case "perf-probe":
                            if (!seen.Add(flag))
                                throw new ArgumentException("Duplicate flag: perf-probe.");
                            break;
                        case "perf-keep-vsync":
                            if (!seen.Add(flag))
                                throw new ArgumentException("Duplicate flag: perf-keep-vsync.");
                            parsed.DisableVSync = false;
                            break;
                        case "perf-no-quit":
                            if (!seen.Add(flag))
                                throw new ArgumentException("Duplicate flag: perf-no-quit.");
                            parsed.QuitOnComplete = false;
                            break;
                        case "perf-out":
                            parsed.OutputPath = ReadRequiredValue(args, ref i, seen, flag);
                            break;
                        case "perf-work-dir":
                            parsed.WorkDir = ReadRequiredValue(args, ref i, seen, flag);
                            break;
                        case "perf-telemetry-out":
                            parsed.TelemetryOutputPath = ReadRequiredValue(args, ref i, seen, flag);
                            break;
                        case "perf-build-sha":
                            parsed.BuildSha = ReadRequiredValue(args, ref i, seen, flag);
                            parsed.HasExplicitBuildSha = true;
                            break;
                        case "perf-scenario":
                            parsed.Scenario = ReadRequiredValue(args, ref i, seen, flag);
                            break;
                        case "perf-device":
                            parsed.DeviceOverride = ReadRequiredValue(args, ref i, seen, flag);
                            break;
                        case "perf-seed":
                            parsed.Seed = ParseLong(ReadRequiredValue(args, ref i, seen, flag), flag);
                            break;
                        case "perf-warmup-s":
                            parsed.WarmupSeconds = ParseNonNegativeDouble(ReadRequiredValue(args, ref i, seen, flag), flag);
                            break;
                        case "perf-window-s":
                            parsed.WindowSeconds = ParsePositiveDouble(ReadRequiredValue(args, ref i, seen, flag), flag);
                            break;
                        case "perf-tail-s":
                            parsed.TailSeconds = ParseNonNegativeDouble(ReadRequiredValue(args, ref i, seen, flag), flag);
                            break;
                        case "perf-run-index":
                            parsed.RunIndex = ParseInt(ReadRequiredValue(args, ref i, seen, flag), flag);
                            break;
                        case "perf-runs":
                            parsed.TotalRuns = ParseInt(ReadRequiredValue(args, ref i, seen, flag), flag);
                            break;
                        case "perf-inject-delay-ms":
                            parsed.InjectDelayMs = ParseNonNegativeDouble(ReadRequiredValue(args, ref i, seen, flag), flag);
                            break;
                        default:
                            // Reject unknown perf-* flags so typos do not silently alter measurements.
                            throw new ArgumentException($"Unknown PerfProbe flag: {args[i]}.");
                    }
                }

                if (string.IsNullOrWhiteSpace(parsed.OutputPath))
                    throw new ArgumentException("Missing required flag: -perf-out <path>.");
                if (parsed.HasExplicitBuildSha && !IsValidBuildSha(parsed.BuildSha))
                    throw new ArgumentException($"Invalid -perf-build-sha '{parsed.BuildSha}': expected 7 to 64 lowercase hex characters (not all zeros).");
                if (string.IsNullOrWhiteSpace(parsed.Scenario))
                    throw new ArgumentException("-perf-scenario must not be empty.");
                if (parsed.DeviceOverride != null && string.IsNullOrWhiteSpace(parsed.DeviceOverride))
                    throw new ArgumentException("-perf-device must not be empty.");
                if (parsed.TotalRuns != RequiredRuns)
                    throw new ArgumentException($"-perf-runs must be {RequiredRuns} for perf.json v1.");
                if (parsed.RunIndex < 0 || parsed.RunIndex > parsed.TotalRuns)
                    throw new ArgumentException($"-perf-run-index must be between 1 and {parsed.TotalRuns}.");
                if (!double.IsFinite(parsed.EndSeconds) || parsed.EndSeconds <= parsed.StartSeconds)
                    throw new ArgumentException("Measurement window end must be finite and greater than start.");
                if (!double.IsFinite(parsed.TargetEndSeconds) || parsed.TargetEndSeconds < parsed.EndSeconds)
                    throw new ArgumentException("Capture target end must be finite and >= window end.");

                parsed.OutputPath = Path.GetFullPath(parsed.OutputPath);
                if (string.IsNullOrWhiteSpace(parsed.WorkDir))
                {
                    string outDir = Path.GetDirectoryName(parsed.OutputPath) ?? ".";
                    string stem = Path.GetFileNameWithoutExtension(parsed.OutputPath);
                    if (string.IsNullOrWhiteSpace(stem))
                        stem = "perf";
                    parsed.WorkDir = Path.Combine(outDir, stem + ".runs");
                }
                else
                {
                    parsed.WorkDir = Path.GetFullPath(parsed.WorkDir);
                }

                if (!string.IsNullOrWhiteSpace(parsed.TelemetryOutputPath))
                {
                    parsed.TelemetryOutputPath = Path.GetFullPath(parsed.TelemetryOutputPath);
                }

                options = parsed;
                return PerfProbeParseStatus.Enabled;
            }
            catch (ArgumentException ex)
            {
                error = ex.Message;
                return PerfProbeParseStatus.Error;
            }
        }

        private static string NormalizeFlag(string arg)
        {
            if (string.IsNullOrEmpty(arg))
                return null;
            if (arg.StartsWith("--perf-", StringComparison.Ordinal))
                return arg.Substring(2);
            if (arg.StartsWith("-perf-", StringComparison.Ordinal))
                return arg.Substring(1);
            return null;
        }

        private static string ReadRequiredValue(string[] args, ref int index, HashSet<string> seen, string flag)
        {
            if (!seen.Add(flag))
                throw new ArgumentException($"Duplicate flag: {flag}.");
            if (index + 1 >= args.Length)
                throw new ArgumentException($"Missing value for flag: {flag}.");
            string value = args[++index];
            if (string.IsNullOrEmpty(value))
                throw new ArgumentException($"Empty value for flag: {flag}.");
            if (NormalizeFlag(value) != null)
                throw new ArgumentException($"Missing value for flag: {flag}.");
            return value;
        }

        private static long ParseLong(string text, string flag)
        {
            if (!long.TryParse(text, NumberStyles.Integer, Invariant, out long value))
                throw new ArgumentException($"Invalid integer for {flag}: '{text}'.");
            return value;
        }

        private static int ParseInt(string text, string flag)
        {
            if (!int.TryParse(text, NumberStyles.Integer, Invariant, out int value))
                throw new ArgumentException($"Invalid integer for {flag}: '{text}'.");
            return value;
        }

        private static double ParseNonNegativeDouble(string text, string flag)
        {
            if (!double.TryParse(text, NumberStyles.Float, Invariant, out double value) ||
                !double.IsFinite(value) || value < 0.0)
            {
                throw new ArgumentException($"Invalid finite number >= 0 for {flag}: '{text}'.");
            }
            return value;
        }

        private static double ParsePositiveDouble(string text, string flag)
        {
            if (!double.TryParse(text, NumberStyles.Float, Invariant, out double value) ||
                !double.IsFinite(value) || value <= 0.0)
            {
                throw new ArgumentException($"Invalid finite number > 0 for {flag}: '{text}'.");
            }
            return value;
        }
    }

    /// <summary>Deterministic host-thread busy-wait delay used for red-run verification (+10 ms).</summary>
    public static class PerfProbeDelay
    {
        public static long SpinWaitMs(double delayMs)
        {
            if (!double.IsFinite(delayMs) || delayMs <= 0.0)
                return 0;

            long start = Stopwatch.GetTimestamp();
            long waitTicks = (long)Math.Round(delayMs * Stopwatch.Frequency / 1000.0);
            if (waitTicks <= 0)
                waitTicks = 1;
            long target = start + waitTicks;
            while (Stopwatch.GetTimestamp() < target)
            {
            }
            return Stopwatch.GetTimestamp() - start;
        }
    }

    /// <summary>Aggregated statistics recorded alongside raw whole-frame durations.</summary>
    public sealed class PerfProbeTelemetrySummary
    {
        public int FramesTotal;
        public int FramesInWindow;
        public int FramesDroppedCrossingWindow;
        public double? WindowP95Ms;
        public double? WindowMeanMs;
        public double? WindowMinMs;
        public double? WindowMaxMs;

        public bool FrameTimingEnabled;
        public int FrameTimingSamples;
        public int FrameTimingZeroReturns;
        public int FrameTimingDuplicateReturns;
        public double? FrameTimingCpuP95Ms;
        public double? FrameTimingCpuMeanMs;
        public double? FrameTimingCpuMaxMs;
        public double? FrameTimingMainThreadMeanMs;
        public double? FrameTimingRenderThreadMeanMs;
        public double? FrameTimingGpuMeanMs;
        public double? FrameTimingGpuMaxMs;

        public bool MainThreadRecorderValid;
        public double? MainThreadRecorderMeanMs;
        public double? MainThreadRecorderMaxMs;
        public long? SystemUsedMemoryPeakBytes;
        public long? GcReservedMemoryStartBytes;
        public long? GcReservedMemoryEndBytes;
        public long? GcReservedMemoryPeakBytes;
        public long? GcUsedMemoryPeakBytes;
    }

    /// <summary>Complete captured data and conditions for one player run.</summary>
    public sealed class PerfProbeRunData
    {
        public const string DefaultFrameSource = "stopwatch_monotonic_wall_ms";

        public int RunIndex { get; set; }
        public int TotalRuns { get; set; } = PerfProbeOptions.RequiredRuns;
        public string BuildSha { get; set; }
        public string Scenario { get; set; }
        public long Seed { get; set; }
        public string Device { get; set; }
        public int Width { get; set; }
        public int Height { get; set; }
        public double WarmupSeconds { get; set; }
        public double WindowSeconds { get; set; }
        public double TailSeconds { get; set; }
        public int VSyncCount { get; set; }
        public int TargetFrameRate { get; set; }
        public string QualityLevel { get; set; } = "";
        public string FullScreenMode { get; set; } = "";
        public bool DisableVSync { get; set; }
        public double InjectDelayMs { get; set; }
        public string FrameSource { get; set; } = DefaultFrameSource;
        public bool FrameTimingEnabled { get; set; }
        public string MeasuredUtc { get; set; } = "";
        public List<double> FramesMs { get; set; } = new List<double>();
        public PerfProbeTelemetrySummary Telemetry { get; set; }

        public double StartSeconds => WarmupSeconds;
        public double EndSeconds => WarmupSeconds + WindowSeconds;
    }

    public sealed class PerfProbeAggregateResult
    {
        public bool Complete { get; set; }
        public int RunsPresent { get; set; }
        public int TotalRuns { get; set; }
        public string OutputPath { get; set; }
        public double[] RunP95Ms { get; set; } = Array.Empty<double>();
        public double SpreadFraction { get; set; }
    }

    /// <summary>
    /// Accumulates gap-free host frame durations plus optional FrameTimingManager and
    /// ProfilerRecorder telemetry samples. Thread-single (Unity main thread).
    /// </summary>
    public sealed class PerfProbeAccumulator
    {
        private readonly List<double> _frames = new List<double>(8192);
        private readonly List<double> _ftCpuMs = new List<double>(4096);
        private double _elapsedMs;

        private bool _frameTimingEnabled;
        private int _ftZeroReturns;
        private int _ftDuplicateReturns;
        private ulong _lastFtTimestamp;
        private double _ftCpuSum;
        private double _ftCpuMax;
        private int _ftMainCount;
        private double _ftMainSum;
        private int _ftRenderCount;
        private double _ftRenderSum;
        private int _ftGpuCount;
        private double _ftGpuSum;
        private double _ftGpuMax;

        private bool _mainRecorderValid;
        private int _mainRecorderCount;
        private double _mainRecorderSum;
        private double _mainRecorderMax;
        private long? _systemMemPeak;
        private long? _gcReservedStart;
        private long? _gcReservedEnd;
        private long? _gcReservedPeak;
        private long? _gcUsedPeak;

        public IReadOnlyList<double> FramesMs => _frames;
        public int FrameCount => _frames.Count;
        public double ElapsedMs => _elapsedMs;

        public void SetFrameTimingEnabled(bool enabled) => _frameTimingEnabled = enabled;

        public void RecordFrame(double durationMs)
        {
            if (!double.IsFinite(durationMs))
                throw new ArgumentException("Frame duration must be finite.", nameof(durationMs));
            if (durationMs <= 0.0)
                durationMs = 0.001;

            _frames.Add(durationMs);
            _elapsedMs += durationMs;
        }

        public bool HasReachedEnd(double targetSeconds) => _elapsedMs >= targetSeconds * 1000.0;

        public void RecordFrameTimingZero() => _ftZeroReturns++;

        public void RecordFrameTimingSample(
            ulong frameStartTimestamp, double cpuFrameMs, double mainThreadMs, double renderThreadMs, double gpuFrameMs)
        {
            if (frameStartTimestamp != 0 && frameStartTimestamp == _lastFtTimestamp)
            {
                _ftDuplicateReturns++;
                return;
            }
            if (frameStartTimestamp != 0)
            {
                _lastFtTimestamp = frameStartTimestamp;
            }

            if (double.IsFinite(cpuFrameMs) && cpuFrameMs > 0.0)
            {
                _ftCpuMs.Add(cpuFrameMs);
                _ftCpuSum += cpuFrameMs;
                if (cpuFrameMs > _ftCpuMax)
                    _ftCpuMax = cpuFrameMs;
            }
            if (double.IsFinite(mainThreadMs) && mainThreadMs > 0.0)
            {
                _ftMainCount++;
                _ftMainSum += mainThreadMs;
            }
            if (double.IsFinite(renderThreadMs) && renderThreadMs > 0.0)
            {
                _ftRenderCount++;
                _ftRenderSum += renderThreadMs;
            }
            if (double.IsFinite(gpuFrameMs) && gpuFrameMs > 0.0)
            {
                _ftGpuCount++;
                _ftGpuSum += gpuFrameMs;
                if (gpuFrameMs > _ftGpuMax)
                    _ftGpuMax = gpuFrameMs;
            }
        }

        public void RecordMainThreadMs(double durationMs)
        {
            _mainRecorderValid = true;
            if (!double.IsFinite(durationMs) || durationMs <= 0.0)
                return;
            _mainRecorderCount++;
            _mainRecorderSum += durationMs;
            if (durationMs > _mainRecorderMax)
                _mainRecorderMax = durationMs;
        }

        public void RecordSystemUsedMemory(long bytes)
        {
            if (bytes < 0)
                return;
            if (!_systemMemPeak.HasValue || bytes > _systemMemPeak.Value)
                _systemMemPeak = bytes;
        }

        public void RecordGcReservedMemory(long bytes)
        {
            if (bytes < 0)
                return;
            if (!_gcReservedStart.HasValue)
                _gcReservedStart = bytes;
            _gcReservedEnd = bytes;
            if (!_gcReservedPeak.HasValue || bytes > _gcReservedPeak.Value)
                _gcReservedPeak = bytes;
        }

        public void RecordGcUsedMemory(long bytes)
        {
            if (bytes < 0)
                return;
            if (!_gcUsedPeak.HasValue || bytes > _gcUsedPeak.Value)
                _gcUsedPeak = bytes;
        }

        public PerfProbeTelemetrySummary BuildSummary(double startSeconds, double endSeconds)
        {
            var (inWindow, dropped) = PerfProbeMath.FilterWindow(_frames, startSeconds, endSeconds);
            var summary = new PerfProbeTelemetrySummary
            {
                FramesTotal = _frames.Count,
                FramesInWindow = inWindow.Count,
                FramesDroppedCrossingWindow = dropped,
                FrameTimingEnabled = _frameTimingEnabled,
                FrameTimingSamples = _ftCpuMs.Count,
                FrameTimingZeroReturns = _ftZeroReturns,
                FrameTimingDuplicateReturns = _ftDuplicateReturns,
                MainThreadRecorderValid = _mainRecorderValid,
                SystemUsedMemoryPeakBytes = _systemMemPeak,
                GcReservedMemoryStartBytes = _gcReservedStart,
                GcReservedMemoryEndBytes = _gcReservedEnd,
                GcReservedMemoryPeakBytes = _gcReservedPeak,
                GcUsedMemoryPeakBytes = _gcUsedPeak
            };

            if (inWindow.Count > 0)
            {
                summary.WindowP95Ms = PerfProbeMath.P95NearestRank(inWindow);
                double sum = 0.0;
                double min = inWindow[0];
                double max = inWindow[0];
                for (int i = 0; i < inWindow.Count; i++)
                {
                    double v = inWindow[i];
                    sum += v;
                    if (v < min) min = v;
                    if (v > max) max = v;
                }
                summary.WindowMeanMs = sum / inWindow.Count;
                summary.WindowMinMs = min;
                summary.WindowMaxMs = max;
            }

            if (_ftCpuMs.Count > 0)
            {
                summary.FrameTimingCpuP95Ms = PerfProbeMath.P95NearestRank(_ftCpuMs);
                summary.FrameTimingCpuMeanMs = _ftCpuSum / _ftCpuMs.Count;
                summary.FrameTimingCpuMaxMs = _ftCpuMax;
            }
            if (_ftMainCount > 0)
                summary.FrameTimingMainThreadMeanMs = _ftMainSum / _ftMainCount;
            if (_ftRenderCount > 0)
                summary.FrameTimingRenderThreadMeanMs = _ftRenderSum / _ftRenderCount;
            if (_ftGpuCount > 0)
            {
                summary.FrameTimingGpuMeanMs = _ftGpuSum / _ftGpuCount;
                summary.FrameTimingGpuMaxMs = _ftGpuMax;
            }
            if (_mainRecorderCount > 0)
            {
                summary.MainThreadRecorderMeanMs = _mainRecorderSum / _mainRecorderCount;
                summary.MainThreadRecorderMaxMs = _mainRecorderMax;
            }

            return summary;
        }
    }

    /// <summary>Exact decimal windowing and nearest-rank p95 matching PerfCapture.cs and tools/perf/compare.py.</summary>
    public static class PerfProbeMath
    {
        private static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;

        public static double P95NearestRank(IReadOnlyList<double> values)
        {
            if (values == null || values.Count == 0)
                throw new ArgumentException("At least one sample is required.", nameof(values));
            var sorted = new double[values.Count];
            for (int i = 0; i < values.Count; i++)
                sorted[i] = values[i];
            Array.Sort(sorted);
            int k = (95 * sorted.Length + 99) / 100;
            return sorted[k - 1];
        }

        public static (List<double> InWindow, int CrossingBoundary) FilterWindow(
            IReadOnlyList<double> frames, double startSeconds, double? endSeconds)
        {
            if (frames == null)
                throw new ArgumentNullException(nameof(frames));
            if (!double.IsFinite(startSeconds) || startSeconds < 0.0)
                throw new ArgumentOutOfRangeException(nameof(startSeconds));
            if (endSeconds is double end && (!double.IsFinite(end) || end <= startSeconds))
                throw new ArgumentOutOfRangeException(nameof(endSeconds));

            BigInteger lo = DecimalUnits(JsonNumber(startSeconds), 3);
            BigInteger? hi = endSeconds.HasValue ? DecimalUnits(JsonNumber(endSeconds.Value), 3) : (BigInteger?)null;
            BigInteger elapsed = BigInteger.Zero;
            var inside = new List<double>();
            int crossing = 0;

            for (int i = 0; i < frames.Count; i++)
            {
                double duration = frames[i];
                if (!double.IsFinite(duration) || duration <= 0.0)
                    throw new ArgumentException($"Frame {i + 1}: expected a finite duration > 0 ms.", nameof(frames));
                BigInteger start = elapsed;
                elapsed += DecimalUnits(JsonNumber(duration), 0);
                bool startOk = start >= lo;
                bool endOk = !hi.HasValue || elapsed <= hi.Value;
                if (startOk && endOk)
                {
                    inside.Add(duration);
                }
                else if ((start < lo && elapsed > lo) || (hi.HasValue && start < hi.Value && elapsed > hi.Value))
                {
                    crossing++;
                }
            }
            return (inside, crossing);
        }

        internal static string JsonNumber(double value) => value.ToString("R", Invariant);

        // Exact decimal scaling in units of 10^-340 ms (matches PerfCapture.DecimalUnits).
        private static BigInteger DecimalUnits(string number, int exponentShift)
        {
            int scale = 340 + exponentShift;
            int exponentIndex = number.IndexOf('E');
            if (exponentIndex >= 0)
            {
                scale += int.Parse(number.Substring(exponentIndex + 1), Invariant);
                number = number.Substring(0, exponentIndex);
            }

            int pointIndex = number.IndexOf('.');
            if (pointIndex >= 0)
            {
                scale -= number.Length - pointIndex - 1;
                number = number.Remove(pointIndex, 1);
            }

            return BigInteger.Parse(number, Invariant) * BigInteger.Pow(10, scale);
        }
    }

    /// <summary>Persists per-run staging files and aggregates three consistent runs via <see cref="PerfCapture.Write"/>.</summary>
    public static class PerfProbeRunStore
    {
        private static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;

        public static string RunFilePath(string workDir, int runIndex) =>
            Path.Combine(workDir, $"run-{runIndex}.perfdata");

        public static int ResolveRunIndex(string workDir, int requestedIndex, int totalRuns = PerfProbeOptions.RequiredRuns)
        {
            if (requestedIndex < 0 || requestedIndex > totalRuns)
                throw new ArgumentOutOfRangeException(nameof(requestedIndex));
            if (requestedIndex > 0)
                return requestedIndex;
            for (int i = 1; i <= totalRuns; i++)
            {
                if (!File.Exists(RunFilePath(workDir, i)))
                    return i;
            }
            throw new InvalidOperationException(
                $"All {totalRuns} run files already exist in '{workDir}'. Pass -perf-run-index 1..{totalRuns} or use a clean -perf-work-dir.");
        }

        public static string SaveRun(string workDir, PerfProbeRunData run)
        {
            if (string.IsNullOrWhiteSpace(workDir))
                throw new ArgumentException("Work directory is required.", nameof(workDir));
            if (run == null)
                throw new ArgumentNullException(nameof(run));
            if (run.RunIndex < 1 || run.RunIndex > run.TotalRuns)
                throw new ArgumentOutOfRangeException(nameof(run), "RunIndex must be between 1 and TotalRuns.");
            if (!PerfProbeOptions.IsValidBuildSha(run.BuildSha))
                throw new ArgumentException($"Invalid build SHA '{run.BuildSha}'.", nameof(run));
            if (string.IsNullOrWhiteSpace(run.Scenario))
                throw new ArgumentException("Scenario is required.", nameof(run));
            if (string.IsNullOrWhiteSpace(run.Device))
                throw new ArgumentException("Device is required.", nameof(run));
            if (run.FramesMs == null || run.FramesMs.Count == 0)
                throw new ArgumentException("Run must contain at least one frame.", nameof(run));

            Directory.CreateDirectory(workDir);
            var sb = new StringBuilder();
            WriteKv(sb, "schema_version", "1");
            WriteKv(sb, "run_index", run.RunIndex.ToString(Invariant));
            WriteKv(sb, "total_runs", run.TotalRuns.ToString(Invariant));
            WriteKv(sb, "build_sha", run.BuildSha);
            WriteKv(sb, "scenario", run.Scenario);
            WriteKv(sb, "seed", run.Seed.ToString(Invariant));
            WriteKv(sb, "device", run.Device);
            WriteKv(sb, "width", run.Width.ToString(Invariant));
            WriteKv(sb, "height", run.Height.ToString(Invariant));
            WriteKv(sb, "warmup_s", run.WarmupSeconds.ToString("R", Invariant));
            WriteKv(sb, "window_s", run.WindowSeconds.ToString("R", Invariant));
            WriteKv(sb, "tail_s", run.TailSeconds.ToString("R", Invariant));
            WriteKv(sb, "vsync", run.VSyncCount.ToString(Invariant));
            WriteKv(sb, "target_fps", run.TargetFrameRate.ToString(Invariant));
            WriteKv(sb, "quality", run.QualityLevel ?? "");
            WriteKv(sb, "fullscreen", run.FullScreenMode ?? "");
            WriteKv(sb, "disable_vsync", run.DisableVSync ? "true" : "false");
            WriteKv(sb, "inject_delay_ms", run.InjectDelayMs.ToString("R", Invariant));
            WriteKv(sb, "frame_source", run.FrameSource ?? PerfProbeRunData.DefaultFrameSource);
            WriteKv(sb, "frame_timing_enabled", run.FrameTimingEnabled ? "true" : "false");
            WriteKv(sb, "measured_utc", run.MeasuredUtc ?? "");
            sb.Append("frames_ms\n");
            for (int i = 0; i < run.FramesMs.Count; i++)
            {
                double ms = run.FramesMs[i];
                if (!double.IsFinite(ms) || ms <= 0.0)
                    throw new ArgumentException($"Frame {i + 1}: expected finite > 0 ms.", nameof(run));
                sb.Append(ms.ToString("R", Invariant)).Append('\n');
            }

            string path = RunFilePath(workDir, run.RunIndex);
            AtomicWriteAllText(path, sb.ToString());
            return path;
        }

        public static PerfProbeRunData LoadRun(string path)
        {
            var header = new Dictionary<string, string>(StringComparer.Ordinal);
            var frames = new List<double>();
            bool inFrames = false;

            foreach (string rawLine in File.ReadAllLines(path, Encoding.UTF8))
            {
                if (rawLine.Length == 0)
                    continue;
                if (inFrames)
                {
                    double ms = double.Parse(rawLine, NumberStyles.Float, Invariant);
                    if (!double.IsFinite(ms) || ms <= 0.0)
                        throw new InvalidDataException($"Invalid frame duration '{rawLine}' in {path}.");
                    frames.Add(ms);
                    continue;
                }
                if (rawLine == "frames_ms")
                {
                    inFrames = true;
                    continue;
                }
                int eq = rawLine.IndexOf('=');
                if (eq <= 0)
                    throw new InvalidDataException($"Malformed header line '{rawLine}' in {path}.");
                string key = rawLine.Substring(0, eq);
                string value = UnescapeLine(rawLine.Substring(eq + 1));
                header[key] = value;
            }

            if (!inFrames)
                throw new InvalidDataException($"Missing frames_ms section in {path}.");
            if (GetRequired(header, "schema_version", path) != "1")
                throw new InvalidDataException($"Unsupported staging schema_version in {path}.");
            string buildSha = GetRequired(header, "build_sha", path);
            if (!PerfProbeOptions.IsValidBuildSha(buildSha))
                throw new InvalidDataException($"Invalid build_sha '{buildSha}' in {path}.");

            return new PerfProbeRunData
            {
                RunIndex = int.Parse(GetRequired(header, "run_index", path), NumberStyles.Integer, Invariant),
                TotalRuns = int.Parse(GetRequired(header, "total_runs", path), NumberStyles.Integer, Invariant),
                BuildSha = buildSha,
                Scenario = GetRequired(header, "scenario", path),
                Seed = long.Parse(GetRequired(header, "seed", path), NumberStyles.Integer, Invariant),
                Device = GetRequired(header, "device", path),
                Width = int.Parse(GetRequired(header, "width", path), NumberStyles.Integer, Invariant),
                Height = int.Parse(GetRequired(header, "height", path), NumberStyles.Integer, Invariant),
                WarmupSeconds = double.Parse(GetRequired(header, "warmup_s", path), NumberStyles.Float, Invariant),
                WindowSeconds = double.Parse(GetRequired(header, "window_s", path), NumberStyles.Float, Invariant),
                TailSeconds = double.Parse(GetRequired(header, "tail_s", path), NumberStyles.Float, Invariant),
                VSyncCount = int.Parse(GetRequired(header, "vsync", path), NumberStyles.Integer, Invariant),
                TargetFrameRate = int.Parse(GetRequired(header, "target_fps", path), NumberStyles.Integer, Invariant),
                QualityLevel = header.TryGetValue("quality", out string quality) ? quality : "",
                FullScreenMode = header.TryGetValue("fullscreen", out string fs) ? fs : "",
                DisableVSync = bool.Parse(GetRequired(header, "disable_vsync", path)),
                InjectDelayMs = double.Parse(GetRequired(header, "inject_delay_ms", path), NumberStyles.Float, Invariant),
                FrameSource = header.TryGetValue("frame_source", out string src) ? src : PerfProbeRunData.DefaultFrameSource,
                FrameTimingEnabled = header.TryGetValue("frame_timing_enabled", out string fte) && bool.Parse(fte),
                MeasuredUtc = header.TryGetValue("measured_utc", out string utc) ? utc : "",
                FramesMs = frames
            };
        }

        public static bool TryAggregateAndWrite(
            string workDir, string outputPath, int expectedRuns,
            out PerfProbeAggregateResult result, out string error)
        {
            result = null;
            error = null;
            if (expectedRuns != PerfProbeOptions.RequiredRuns)
            {
                error = $"Expected exactly {PerfProbeOptions.RequiredRuns} runs for perf.json v1.";
                return false;
            }

            try
            {
                var runs = new List<PerfProbeRunData>(expectedRuns);
                int present = 0;
                for (int i = 1; i <= expectedRuns; i++)
                {
                    string path = RunFilePath(workDir, i);
                    if (!File.Exists(path))
                        continue;
                    present++;
                    var run = LoadRun(path);
                    if (run.RunIndex != i || run.TotalRuns != expectedRuns)
                    {
                        error = $"Run file '{path}' has mismatched index metadata (run_index={run.RunIndex}, total_runs={run.TotalRuns}).";
                        return false;
                    }
                    runs.Add(run);
                }

                if (present < expectedRuns)
                {
                    result = new PerfProbeAggregateResult
                    {
                        Complete = false,
                        RunsPresent = present,
                        TotalRuns = expectedRuns,
                        OutputPath = outputPath
                    };
                    return true;
                }

                var first = runs[0];
                for (int i = 1; i < runs.Count; i++)
                {
                    var r = runs[i];
                    if (r.BuildSha != first.BuildSha ||
                        r.Scenario != first.Scenario ||
                        r.Seed != first.Seed ||
                        r.Device != first.Device ||
                        r.Width != first.Width ||
                        r.Height != first.Height ||
                        r.StartSeconds != first.StartSeconds ||
                        r.EndSeconds != first.EndSeconds ||
                        r.VSyncCount != first.VSyncCount ||
                        r.TargetFrameRate != first.TargetFrameRate ||
                        r.QualityLevel != first.QualityLevel ||
                        r.FullScreenMode != first.FullScreenMode)
                    {
                        error = $"Run {r.RunIndex} conditions do not match run 1 conditions.";
                        return false;
                    }
                }

                var framesByRun = new List<IReadOnlyList<double>>(expectedRuns);
                var p95s = new double[expectedRuns];
                for (int i = 0; i < runs.Count; i++)
                {
                    var (inWindow, _) = PerfProbeMath.FilterWindow(runs[i].FramesMs, first.StartSeconds, first.EndSeconds);
                    if (inWindow.Count == 0)
                    {
                        error = $"Run {runs[i].RunIndex} has no complete frame inside [{first.StartSeconds}, {first.EndSeconds}] s.";
                        return false;
                    }
                    p95s[i] = PerfProbeMath.P95NearestRank(inWindow);
                    framesByRun.Add(runs[i].FramesMs);
                }

                string fullOut = Path.GetFullPath(outputPath);
                string outDir = Path.GetDirectoryName(fullOut);
                if (!string.IsNullOrEmpty(outDir))
                    Directory.CreateDirectory(outDir);

                PerfCapture.Write(
                    fullOut, framesByRun, first.BuildSha, first.Scenario, first.Seed,
                    first.Device, first.Width, first.Height, first.StartSeconds, first.EndSeconds);

                double minP95 = p95s[0];
                double maxP95 = p95s[0];
                for (int i = 1; i < p95s.Length; i++)
                {
                    if (p95s[i] < minP95) minP95 = p95s[i];
                    if (p95s[i] > maxP95) maxP95 = p95s[i];
                }

                result = new PerfProbeAggregateResult
                {
                    Complete = true,
                    RunsPresent = expectedRuns,
                    TotalRuns = expectedRuns,
                    OutputPath = fullOut,
                    RunP95Ms = p95s,
                    SpreadFraction = (maxP95 - minP95) / minP95
                };
                return true;
            }
            catch (Exception ex) when (
                ex is ArgumentException || ex is IOException || ex is InvalidDataException || ex is FormatException)
            {
                error = ex.Message;
                return false;
            }
        }

        public static string WriteTelemetryJson(string path, PerfProbeRunData run)
        {
            if (string.IsNullOrWhiteSpace(path))
                throw new ArgumentException("Telemetry output path is required.", nameof(path));
            if (run == null)
                throw new ArgumentNullException(nameof(run));

            var summary = run.Telemetry ?? new PerfProbeTelemetrySummary();
            var sb = new StringBuilder("{\n");
            AppendJsonField(sb, "schema_version", 1);
            AppendJsonField(sb, "run_index", run.RunIndex);
            AppendJsonField(sb, "total_runs", run.TotalRuns);
            AppendJsonField(sb, "build_sha", run.BuildSha);
            AppendJsonField(sb, "scenario", run.Scenario);
            AppendJsonField(sb, "seed", run.Seed);
            AppendJsonField(sb, "device", run.Device);
            AppendJsonField(sb, "measured_utc", run.MeasuredUtc ?? "");
            AppendJsonField(sb, "frame_source", run.FrameSource ?? PerfProbeRunData.DefaultFrameSource);
            AppendJsonField(sb, "inject_delay_ms", run.InjectDelayMs);

            sb.Append("  \"resolution\": {\"width\": ").Append(run.Width.ToString(Invariant))
                .Append(", \"height\": ").Append(run.Height.ToString(Invariant)).Append("},\n");

            sb.Append("  \"settings\": {")
                .Append("\"vsync_count\": ").Append(run.VSyncCount.ToString(Invariant))
                .Append(", \"target_frame_rate\": ").Append(run.TargetFrameRate.ToString(Invariant))
                .Append(", \"disable_vsync\": ").Append(run.DisableVSync ? "true" : "false")
                .Append(", \"quality_level\": ").Append(QuoteJson(run.QualityLevel ?? ""))
                .Append(", \"fullscreen_mode\": ").Append(QuoteJson(run.FullScreenMode ?? ""))
                .Append("},\n");

            sb.Append("  \"window\": {")
                .Append("\"start_s\": ").Append(run.StartSeconds.ToString("R", Invariant))
                .Append(", \"end_s\": ").Append(run.EndSeconds.ToString("R", Invariant))
                .Append(", \"warmup_s\": ").Append(run.WarmupSeconds.ToString("R", Invariant))
                .Append(", \"window_s\": ").Append(run.WindowSeconds.ToString("R", Invariant))
                .Append(", \"tail_s\": ").Append(run.TailSeconds.ToString("R", Invariant))
                .Append("},\n");

            AppendJsonField(sb, "frames_total", summary.FramesTotal);
            AppendJsonField(sb, "frames_in_window", summary.FramesInWindow);
            AppendJsonField(sb, "frames_dropped_crossing_window", summary.FramesDroppedCrossingWindow);
            AppendJsonField(sb, "p95_ms", summary.WindowP95Ms);
            AppendJsonField(sb, "mean_ms", summary.WindowMeanMs);
            AppendJsonField(sb, "min_ms", summary.WindowMinMs);
            AppendJsonField(sb, "max_ms", summary.WindowMaxMs);

            sb.Append("  \"frame_timing_manager\": {\n")
                .Append("    \"enabled\": ").Append(summary.FrameTimingEnabled ? "true" : "false").Append(",\n")
                .Append("    \"samples\": ").Append(summary.FrameTimingSamples.ToString(Invariant)).Append(",\n")
                .Append("    \"zero_returns\": ").Append(summary.FrameTimingZeroReturns.ToString(Invariant)).Append(",\n")
                .Append("    \"duplicate_returns\": ").Append(summary.FrameTimingDuplicateReturns.ToString(Invariant)).Append(",\n")
                .Append("    \"cpu_p95_ms\": ").Append(FormatNullableDouble(summary.FrameTimingCpuP95Ms)).Append(",\n")
                .Append("    \"cpu_mean_ms\": ").Append(FormatNullableDouble(summary.FrameTimingCpuMeanMs)).Append(",\n")
                .Append("    \"cpu_max_ms\": ").Append(FormatNullableDouble(summary.FrameTimingCpuMaxMs)).Append(",\n")
                .Append("    \"main_thread_mean_ms\": ").Append(FormatNullableDouble(summary.FrameTimingMainThreadMeanMs)).Append(",\n")
                .Append("    \"render_thread_mean_ms\": ").Append(FormatNullableDouble(summary.FrameTimingRenderThreadMeanMs)).Append(",\n")
                .Append("    \"gpu_mean_ms\": ").Append(FormatNullableDouble(summary.FrameTimingGpuMeanMs)).Append(",\n")
                .Append("    \"gpu_max_ms\": ").Append(FormatNullableDouble(summary.FrameTimingGpuMaxMs)).Append("\n")
                .Append("  },\n");

            sb.Append("  \"profiler_recorders\": {\n")
                .Append("    \"main_thread_valid\": ").Append(summary.MainThreadRecorderValid ? "true" : "false").Append(",\n")
                .Append("    \"main_thread_mean_ms\": ").Append(FormatNullableDouble(summary.MainThreadRecorderMeanMs)).Append(",\n")
                .Append("    \"main_thread_max_ms\": ").Append(FormatNullableDouble(summary.MainThreadRecorderMaxMs)).Append(",\n")
                .Append("    \"system_used_memory_peak_bytes\": ").Append(FormatNullableLong(summary.SystemUsedMemoryPeakBytes)).Append(",\n")
                .Append("    \"gc_reserved_memory_start_bytes\": ").Append(FormatNullableLong(summary.GcReservedMemoryStartBytes)).Append(",\n")
                .Append("    \"gc_reserved_memory_end_bytes\": ").Append(FormatNullableLong(summary.GcReservedMemoryEndBytes)).Append(",\n")
                .Append("    \"gc_reserved_memory_peak_bytes\": ").Append(FormatNullableLong(summary.GcReservedMemoryPeakBytes)).Append(",\n")
                .Append("    \"gc_used_memory_peak_bytes\": ").Append(FormatNullableLong(summary.GcUsedMemoryPeakBytes)).Append("\n")
                .Append("  }\n");
            sb.Append("}\n");

            string fullPath = Path.GetFullPath(path);
            string dir = Path.GetDirectoryName(fullPath);
            if (!string.IsNullOrEmpty(dir))
                Directory.CreateDirectory(dir);
            AtomicWriteAllText(fullPath, sb.ToString());
            return fullPath;
        }

        private static string GetRequired(Dictionary<string, string> header, string key, string path)
        {
            if (!header.TryGetValue(key, out string value))
                throw new InvalidDataException($"Missing header field '{key}' in {path}.");
            return value;
        }

        private static void WriteKv(StringBuilder sb, string key, string value)
        {
            sb.Append(key).Append('=').Append(EscapeLine(value)).Append('\n');
        }

        private static string EscapeLine(string value)
        {
            if (string.IsNullOrEmpty(value))
                return "";
            var sb = new StringBuilder(value.Length);
            foreach (char c in value)
            {
                switch (c)
                {
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    default: sb.Append(c); break;
                }
            }
            return sb.ToString();
        }

        private static string UnescapeLine(string value)
        {
            if (string.IsNullOrEmpty(value) || value.IndexOf('\\') < 0)
                return value;
            var sb = new StringBuilder(value.Length);
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (c == '\\' && i + 1 < value.Length)
                {
                    char next = value[++i];
                    switch (next)
                    {
                        case '\\': sb.Append('\\'); break;
                        case 'n': sb.Append('\n'); break;
                        case 'r': sb.Append('\r'); break;
                        default: sb.Append(next); break;
                    }
                }
                else
                {
                    sb.Append(c);
                }
            }
            return sb.ToString();
        }

        private static void AppendJsonField(StringBuilder sb, string key, string value) =>
            sb.Append("  ").Append(QuoteJson(key)).Append(": ").Append(QuoteJson(value ?? "")).Append(",\n");

        private static void AppendJsonField(StringBuilder sb, string key, int value) =>
            sb.Append("  ").Append(QuoteJson(key)).Append(": ").Append(value.ToString(Invariant)).Append(",\n");

        private static void AppendJsonField(StringBuilder sb, string key, long value) =>
            sb.Append("  ").Append(QuoteJson(key)).Append(": ").Append(value.ToString(Invariant)).Append(",\n");

        private static void AppendJsonField(StringBuilder sb, string key, double value) =>
            sb.Append("  ").Append(QuoteJson(key)).Append(": ").Append(FormatNullableDouble(value)).Append(",\n");

        private static void AppendJsonField(StringBuilder sb, string key, double? value) =>
            sb.Append("  ").Append(QuoteJson(key)).Append(": ").Append(FormatNullableDouble(value)).Append(",\n");

        private static string FormatNullableDouble(double? value) =>
            value.HasValue && double.IsFinite(value.Value) ? value.Value.ToString("R", Invariant) : "null";

        private static string FormatNullableLong(long? value) =>
            value.HasValue ? value.Value.ToString(Invariant) : "null";

        private static string QuoteJson(string value)
        {
            var sb = new StringBuilder(value.Length + 2);
            sb.Append('"');
            foreach (char c in value)
            {
                if (c == '"' || c == '\\')
                    sb.Append('\\').Append(c);
                else if (c < ' ' || char.IsSurrogate(c))
                    sb.Append("\\u").Append(((int)c).ToString("x4", Invariant));
                else
                    sb.Append(c);
            }
            sb.Append('"');
            return sb.ToString();
        }

        private static void AtomicWriteAllText(string path, string content)
        {
            string temporary = path + $".{Guid.NewGuid():N}.tmp";
            try
            {
                File.WriteAllText(temporary, content, new UTF8Encoding(false));
                try
                {
                    File.Move(temporary, path);
                }
                catch (IOException) when (File.Exists(path))
                {
                    File.Replace(temporary, path, null);
                }
            }
            finally
            {
                if (File.Exists(temporary))
                    File.Delete(temporary);
            }
        }
    }
}
