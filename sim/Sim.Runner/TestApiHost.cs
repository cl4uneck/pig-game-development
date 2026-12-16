using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using Sim.Core.Bots;
using Sim.Core.LevelGen;

namespace Sim.Runner;

/// <summary>
/// Interactive Game Test API T0 (ADR-008): one JSON object per line on stdin, one JSON reply per line on stdout.
/// Commands: seed, load, state, step, input, bot, validate, metrics, quit. Every reply carries "ok"; failures
/// carry "error" and leave the session unchanged. save, load of saves, setCondition and screenshot are not in T0.
/// </summary>
internal static class TestApiHost
{
    private static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };

    public static int Run(RunnerOptions options, TextReader input, TextWriter output)
    {
        if (options.ReportPath is not null || options.SummaryPath is not null)
            throw new ArgumentException("--mode api answers on stdout; --report and --summary are not used");
        StageCatalog catalog = StageCatalog.Load(options.ContentDir, options.StageId, options.Players,
            options.SiblingCounts[0], options.SiblingModel);
        var host = new Host(catalog);
        if (options.Seeds.Length == 1) host.Session.SetSeed(options.Seeds[0]);

        string? line;
        while ((line = input.ReadLine()) != null)
        {
            if (line.Trim().Length == 0) continue;
            object reply;
            int? exit = null;
            try
            {
                using JsonDocument document = JsonDocument.Parse(line);
                reply = host.Handle(document.RootElement, out exit);
            }
            catch (Exception error) when (error is JsonException or ArgumentException or InvalidOperationException
                                              or KeyNotFoundException or FormatException or OverflowException or LayoutGenerationException)
            {
                reply = new { Ok = false, Error = error.Message };
            }
            output.WriteLine(JsonSerializer.Serialize(reply, Json));
            output.Flush();
            if (exit.HasValue) return exit.Value;
        }
        return 0;
    }

    internal sealed class Host(StageCatalog catalog)
    {
        public T0Session Session { get; } = new([catalog.Stage], catalog.Config);

        public object Handle(JsonElement request, out int? exit)
        {
            exit = null;
            string command = request.GetProperty("cmd").GetString() ?? "";
            switch (command)
            {
                case "seed":
                    Session.SetSeed(ParseSeed(request.GetProperty("seed")));
                    return new { Ok = true, Session.Seed };

                case "load":
                {
                    T0Config config = Session.Config.With(
                        players: Optional(request, "players"), siblings: Optional(request, "siblings"),
                        model: request.TryGetProperty("sibling_model", out JsonElement m) ? ParseModel(m.GetString()) : null);
                    T0World world = request.TryGetProperty("layout", out JsonElement layout)
                        ? Session.Load(StageCatalog.ParseLayout(layout), config)
                        : Session.Load(request.TryGetProperty("stage", out JsonElement s) ? s.GetString()! : catalog.Stage.StageId, config);
                    return new
                    {
                        Ok = true, Session.Seed, world.Tick, StateHash = Hex(world.StateHash()),
                        LayoutHash = Hex(world.Map.LayoutHash), Layout = JsonSerializer.Deserialize<JsonElement>(Session.Layout!.CanonicalBytes()),
                        Map = new { world.Map.Width, world.Map.Depth, world.Map.WalkableCells, KeyPoints = world.Map.KeyPoints.Select(KeyPoint) },
                    };
                }

                case "state":
                    return State(World(), request.TryGetProperty("filter", out JsonElement f) ? f.GetString() ?? "all" : "all");

                case "step":
                {
                    int n = request.TryGetProperty("n", out JsonElement value) ? value.GetInt32() : 1;
                    if (n < 0 || n > 10_000_000) throw new ArgumentException("step n must be from 0 to 10000000");
                    long tick = Session.Step(n);
                    return new { Ok = true, Tick = tick, StateHash = Hex(World().StateHash()) };
                }

                case "input":
                {
                    T0World world = World();
                    int controller = request.GetProperty("controller").GetInt32();
                    long atTick = request.TryGetProperty("at_tick", out JsonElement at) ? at.GetInt64() : world.Tick + 1;
                    var commands = request.GetProperty("commands").EnumerateArray().Select(c => ParseCommand(world, c)).ToArray();
                    bool accepted = Session.Input(controller, atTick, commands);
                    return new { Ok = accepted, Controller = controller, AtTick = atTick, Accepted = accepted,
                        Error = accepted ? null : "command rejected: unknown controller, off-screen accumulator sibling, past tick or duplicate" };
                }

                case "bot":
                {
                    int controller = request.GetProperty("controller").GetInt32();
                    string policy = request.GetProperty("policy").GetString()!;
                    Dictionary<string, string>? parameters = request.TryGetProperty("params", out JsonElement p)
                        ? p.EnumerateObject().ToDictionary(x => x.Name, x => x.Value.ValueKind == JsonValueKind.String
                            ? x.Value.GetString()! : x.Value.GetRawText(), StringComparer.Ordinal)
                        : null;
                    Session.Bot(controller, policy, parameters);
                    return new { Ok = true, Controller = controller, Policy = policy };
                }

                case "validate":
                {
                    LayoutDescriptor? layout = request.TryGetProperty("layout", out JsonElement l) ? StageCatalog.ParseLayout(l) : null;
                    (string validator, LayoutRejection? rejection) = Session.Validate(layout);
                    return new { Ok = true, Validator = validator, Valid = rejection is null, Reason = rejection?.Reason, Slot = rejection?.SlotId };
                }

                case "metrics":
                {
                    T0World world = World();
                    return new
                    {
                        Ok = true, world.Tick, world.CommandsApplied, world.RejectedCommands, world.UnreachableGoals,
                        world.Escaped, Route = world.Route, StateBytes = world.ExportState().Length,
                    };
                }

                case "quit":
                    exit = request.TryGetProperty("code", out JsonElement code) ? code.GetInt32() : 0;
                    return new { Ok = true, Code = exit };

                case "save" or "setCondition" or "screenshot":
                    return new { Ok = false, Error = $"{command} is not part of Test API T0" };

                default:
                    return new { Ok = false, Error = "unknown command " + command };
            }
        }

        private T0World World() => Session.World ?? throw new InvalidOperationException("No world loaded; send load first");

        private static object State(T0World world, string filter)
        {
            IEnumerable<T0Pig> pigs = filter switch
            {
                "all" or "pigs" => world.Pigs,
                "players" => world.Pigs.Where(p => p.IsPlayer),
                "siblings" => world.Pigs.Where(p => !p.IsPlayer),
                "summary" => [],
                _ => throw new ArgumentException("state filter must be all, pigs, players, siblings or summary"),
            };
            return new
            {
                Ok = true, world.Tick, StateHash = Hex(world.StateHash()), world.Seed,
                SiblingModel = T0Modes.ModelName(world.Config.Model), world.Escaped, Route = world.Route,
                Pigs = pigs.Select(p => new
                {
                    p.Id, p.Slot, p.IsPlayer, p.X, p.Z, p.WeightKg, p.Meals, p.NextEatTick, p.IsMoving, p.PathRemaining,
                    Controller = world.GetController(p.Slot) is { } c ? c.Kind.ToString().ToLowerInvariant() : null,
                    KeyPoint = world.Map.KeyPointAt(p.X, p.Z)?.Id,
                }),
            };
        }

        private static (int Kind, int Arg0, int Arg1) ParseCommand(T0World world, JsonElement command)
        {
            string kind = command.GetProperty("kind").GetString()!;
            switch (kind)
            {
                case "move_to":
                    if (command.TryGetProperty("key_point", out JsonElement kp))
                    {
                        T0KeyPoint point = world.Map.FindKeyPoint(kp.GetString()!)
                            ?? throw new ArgumentException("Unknown key point " + kp.GetString());
                        return (T0CommandKind.MoveTo, point.X, point.Z);
                    }
                    return (T0CommandKind.MoveTo, command.GetProperty("x").GetInt32(), command.GetProperty("z").GetInt32());
                case "eat": return (T0CommandKind.Eat, 0, 0);
                case "stop": return (T0CommandKind.Stop, 0, 0);
                default: throw new ArgumentException("command kind must be move_to, eat or stop");
            }
        }

        private static object KeyPoint(T0KeyPoint kp) => new { kp.Id, kp.Type, kp.X, kp.Z };

        private static int? Optional(JsonElement request, string name) =>
            request.TryGetProperty(name, out JsonElement value) ? value.GetInt32() : null;

        private static SiblingModel ParseModel(string? value) => value switch
        {
            "accumulator" => SiblingModel.Accumulator,
            "full" => SiblingModel.FullSimulation,
            _ => throw new ArgumentException("sibling_model must be accumulator or full"),
        };

        private static ulong ParseSeed(JsonElement value) => value.ValueKind == JsonValueKind.String
            ? ulong.Parse(value.GetString()!, NumberStyles.None, CultureInfo.InvariantCulture)
            : value.GetUInt64();

        private static string Hex(ulong value) => value.ToString("x16", CultureInfo.InvariantCulture);
    }
}
