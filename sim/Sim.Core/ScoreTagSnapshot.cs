using System;
using System.Collections.Generic;
using System.Globalization;
using System.Numerics;
using System.Text;

namespace Sim.Core
{
    /// <summary>Исход финального события бирки (M4 §13.5).</summary>
    public enum ScoreTagOutcome
    {
        Escape = 0,
        Death = 1,
        Slaughter = 2,
    }

    /// <summary>Режим наследования черт на момент события (§13.1).</summary>
    public enum ScoreTagMode
    {
        Full = 0,
        Reduced = 1,
        Off = 2,
    }

    /// <summary>Действующий пакет черты и его надбавка в сотых (§13.3).</summary>
    public readonly struct ScoreTagTrait
    {
        public string? TraitId { get; }
        public int BonusCenti { get; }

        public ScoreTagTrait(string? traitId, int bonusCenti)
        {
            TraitId = traitId;
            BonusCenti = bonusCenti;
        }
    }

    /// <summary>Входные данные снимка. Значений по умолчанию нет: всё задаёт вызывающий.</summary>
    public sealed class ScoreTagInputs
    {
        public string? CatalogVersion { get; set; }
        public string? EventId { get; set; }
        public string? LitterId { get; set; }
        public string? PigId { get; set; }
        public ScoreTagOutcome Outcome { get; set; }
        public int Stage { get; set; }
        public int LastStage { get; set; }
        public ScoreTagMode Mode { get; set; }
        public string? BreedId { get; set; }
        public int BestEscapeStage { get; set; }
        public IReadOnlyList<ScoreTagTrait>? Traits { get; set; }
        public int TraitCapCenti { get; set; }
        public int BaseEscapeScore { get; set; }
        public int StageClearBonus { get; set; }
        public int FullPathBonus { get; set; }
        public int StageMultCenti { get; set; }
        /// <summary>Для Escape обязан быть 100; для Death/Slaughter — death_score_factor_centi (1..99).</summary>
        public int OutcomeFactorCenti { get; set; }
        public int BreedMultCenti { get; set; }
        public int GenerationMultCenti { get; set; }
    }

    /// <summary>Ошибка входных данных: недопустимая точность, нефинитное, неполное значение.</summary>
    public sealed class ScoreTagValidationException : ArgumentException
    {
        public string Field { get; }

        public ScoreTagValidationException(string field, string message)
            : base(field + ": " + message, field)
        {
            Field = field;
        }
    }

    /// <summary>Ошибка воспроизведения: неизвестная версия, нехватка данных или несходящийся разбор.</summary>
    public sealed class ScoreTagReplayException : Exception
    {
        public ScoreTagReplayException(string message) : base(message) { }
    }

    /// <summary>
    /// Неизменяемый версионированный снимок бирки очков (M4 §13.5–§13.6, R13–R14).
    /// Все коэффициенты — целые сотые; единственное округление:
    /// score = (N + 5 000 000 000) div 10^10, N считается точно в BigInteger.
    /// </summary>
    public sealed class ScoreTagSnapshot
    {
        public const int CurrentSnapshotVersion = 1;
        public const int CurrentFormulaVersion = 1;
        public const int MultMinCenti = 100;
        public const int OutcomeFactorFullCenti = 100;

        private const long ScaleDivisor = 10_000_000_000L;
        private const long HalfScale = 5_000_000_000L;

        public int SnapshotVersion { get; }
        public int FormulaVersion { get; }
        public string CatalogVersion { get; }
        public string EventId { get; }
        public string LitterId { get; }
        public string PigId { get; }
        public ScoreTagOutcome Outcome { get; }
        public int Stage { get; }
        public int LastStage { get; }
        public ScoreTagMode Mode { get; }
        public string BreedId { get; }
        public int BestEscapeStage { get; }
        public IReadOnlyList<ScoreTagTrait> Traits { get; }
        public int TraitCapCenti { get; }
        public int BaseEscapeScore { get; }
        public int StageClearBonusRate { get; }
        public int FullPathBonusRate { get; }
        public int StageClearBonusAwarded { get; }
        public int FullPathBonusAwarded { get; }
        public int StageMultCenti { get; }
        public int OutcomeFactorCenti { get; }
        public int BreedMultCenti { get; }
        public int GenerationMultCenti { get; }
        public int TraitMultCenti { get; }
        /// <summary>true, если сумма надбавок ограничена пределом (диагностика §13.3).</summary>
        public bool TraitCapApplied { get; }
        /// <summary>Сумма слагаемых до умножения (целые очки).</summary>
        public int PreMultiplierSum { get; }
        /// <summary>Числитель N в масштабе 10^10.</summary>
        public BigInteger Numerator { get; }
        public long Score { get; }

        private ScoreTagSnapshot(ScoreTagInputs i, ScoreTagTrait[] traits)
        {
            SnapshotVersion = CurrentSnapshotVersion;
            FormulaVersion = CurrentFormulaVersion;
            CatalogVersion = i.CatalogVersion!;
            EventId = i.EventId!;
            LitterId = i.LitterId!;
            PigId = i.PigId!;
            Outcome = i.Outcome;
            Stage = i.Stage;
            LastStage = i.LastStage;
            Mode = i.Mode;
            BreedId = i.BreedId!;
            BestEscapeStage = i.BestEscapeStage;
            Traits = Array.AsReadOnly(traits);
            TraitCapCenti = i.TraitCapCenti;
            BaseEscapeScore = i.BaseEscapeScore;
            StageClearBonusRate = i.StageClearBonus;
            FullPathBonusRate = i.FullPathBonus;
            StageMultCenti = i.StageMultCenti;
            OutcomeFactorCenti = i.OutcomeFactorCenti;
            BreedMultCenti = i.BreedMultCenti;
            GenerationMultCenti = i.GenerationMultCenti;

            if (Outcome == ScoreTagOutcome.Escape)
            {
                StageClearBonusAwarded = checked(StageClearBonusRate * (Stage - 1));
                FullPathBonusAwarded = Stage == LastStage ? FullPathBonusRate : 0;
            }

            long bonusSum = 0;
            foreach (var t in traits) bonusSum += t.BonusCenti;
            long uncapped = MultMinCenti + bonusSum;
            TraitCapApplied = uncapped > TraitCapCenti;
            TraitMultCenti = (int)Math.Min(uncapped, TraitCapCenti);

            PreMultiplierSum = checked(BaseEscapeScore + StageClearBonusAwarded + FullPathBonusAwarded);
            BigInteger n = PreMultiplierSum;
            n *= StageMultCenti;
            n *= OutcomeFactorCenti;
            n *= BreedMultCenti;
            n *= GenerationMultCenti;
            n *= TraitMultCenti;
            Numerator = n;
            Score = ComputeScore(n);
        }

        /// <summary>Единственное округление: (N + 5·10^9) div 10^10.</summary>
        public static long ComputeScore(BigInteger numerator)
        {
            if (numerator.Sign < 0)
                throw new ScoreTagValidationException("numerator", "must be non-negative.");
            BigInteger q = (numerator + HalfScale) / ScaleDivisor;
            if (q > long.MaxValue)
                throw new ScoreTagValidationException("score", "does not fit into 64 bits.");
            return (long)q;
        }

        /// <summary>
        /// Переводит вещественный коэффициент (например 1,55) в целые сотые.
        /// Нефинитные значения и точность тоньше сотых отклоняются.
        /// </summary>
        public static int ToCenti(double value, string field)
        {
            if (double.IsNaN(value) || double.IsInfinity(value))
                throw new ScoreTagValidationException(field, "value must be finite.");
            double scaled = value * 100.0;
            double rounded = Math.Round(scaled);
            if (Math.Abs(scaled - rounded) > 1e-6 || Math.Abs(rounded) > int.MaxValue)
                throw new ScoreTagValidationException(field, "value must be a whole number of hundredths.");
            return (int)rounded;
        }

        public static ScoreTagSnapshot Create(ScoreTagInputs inputs)
        {
            if (inputs == null) throw new ArgumentNullException(nameof(inputs));
            var traits = Validate(inputs);
            return new ScoreTagSnapshot(inputs, traits);
        }

        private static ScoreTagTrait[] Validate(ScoreTagInputs i)
        {
            RequireId(i.CatalogVersion, "catalog_version");
            RequireId(i.EventId, "event_id");
            RequireId(i.LitterId, "litter_id");
            RequireId(i.PigId, "pig_id");
            RequireId(i.BreedId, "breed_id");
            if (!Enum.IsDefined(typeof(ScoreTagOutcome), i.Outcome))
                throw new ScoreTagValidationException("outcome", "unknown outcome.");
            if (!Enum.IsDefined(typeof(ScoreTagMode), i.Mode))
                throw new ScoreTagValidationException("mode", "unknown mode.");
            if (i.LastStage < 1)
                throw new ScoreTagValidationException("last_stage", "must be >= 1.");
            if (i.Stage < 1 || i.Stage > i.LastStage)
                throw new ScoreTagValidationException("stage", "must be within 1..last_stage.");
            if (i.BestEscapeStage < 0 || i.BestEscapeStage > i.LastStage)
                throw new ScoreTagValidationException("best_escape_stage", "must be within 0..last_stage.");
            if (i.BaseEscapeScore < 0)
                throw new ScoreTagValidationException("base_escape_score", "must be >= 0.");
            if (i.StageClearBonus < 0)
                throw new ScoreTagValidationException("stage_clear_bonus", "must be >= 0.");
            if (i.FullPathBonus < 0)
                throw new ScoreTagValidationException("full_path_bonus", "must be >= 0.");
            RequireMult(i.StageMultCenti, "stage_mult_centi");
            RequireMult(i.BreedMultCenti, "breed_mult_centi");
            RequireMult(i.GenerationMultCenti, "generation_mult_centi");
            if (i.TraitCapCenti < MultMinCenti)
                throw new ScoreTagValidationException("trait_cap_centi", "must be >= 100.");

            if (i.Outcome == ScoreTagOutcome.Escape)
            {
                if (i.OutcomeFactorCenti != OutcomeFactorFullCenti)
                    throw new ScoreTagValidationException("outcome_factor_centi", "must be 100 for Escape.");
            }
            else if (i.OutcomeFactorCenti < 1 || i.OutcomeFactorCenti >= OutcomeFactorFullCenti)
            {
                throw new ScoreTagValidationException("outcome_factor_centi", "death_score_factor_centi must be within 1..99.");
            }

            if (i.Traits == null)
                throw new ScoreTagValidationException("traits", "trait list is required (use an empty list for none).");

            var seen = new Dictionary<string, int>(StringComparer.Ordinal);
            var unique = new List<ScoreTagTrait>();
            foreach (var t in i.Traits!)
            {
                RequireId(t.TraitId, "trait_id");
                if (t.BonusCenti < 0)
                    throw new ScoreTagValidationException("trait_bonus_centi", "must be >= 0 for " + t.TraitId + ".");
                if (seen.TryGetValue(t.TraitId!, out int prev))
                {
                    if (prev != t.BonusCenti)
                        throw new ScoreTagValidationException("trait_bonus_centi", "conflicting bonus for repeated " + t.TraitId + ".");
                    continue; // повтор одного ID считается один раз
                }
                seen.Add(t.TraitId!, t.BonusCenti);
                unique.Add(t);
            }
            unique.Sort((a, b) => string.CompareOrdinal(a.TraitId!, b.TraitId!));
            return unique.ToArray();
        }

        private static void RequireMult(int value, string field)
        {
            if (value < MultMinCenti)
                throw new ScoreTagValidationException(field, "must be >= 100 (mult_min).");
        }

        private static void RequireId(string? value, string field)
        {
            if (string.IsNullOrEmpty(value))
                throw new ScoreTagValidationException(field, "is required.");
            foreach (char c in value)
            {
                bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')
                    || c == '.' || c == '_' || c == '-';
                if (!ok)
                    throw new ScoreTagValidationException(field, "contains characters outside [A-Za-z0-9._-].");
            }
        }

        // ---------------------------------------------------------------- serialization

        /// <summary>Каноническая сериализация: строки key=value в фиксированном порядке, LF.</summary>
        public string Serialize()
        {
            var sb = new StringBuilder();
            Line(sb, "snapshot_version", SnapshotVersion);
            Line(sb, "formula_version", FormulaVersion);
            Line(sb, "catalog_version", CatalogVersion);
            Line(sb, "event_id", EventId);
            Line(sb, "litter_id", LitterId);
            Line(sb, "pig_id", PigId);
            Line(sb, "outcome", Outcome.ToString());
            Line(sb, "stage", Stage);
            Line(sb, "last_stage", LastStage);
            Line(sb, "mode", Mode.ToString());
            Line(sb, "breed_id", BreedId);
            Line(sb, "best_escape_stage", BestEscapeStage);
            var tb = new StringBuilder();
            foreach (var t in Traits)
            {
                if (tb.Length > 0) tb.Append(',');
                tb.Append(t.TraitId).Append(':').Append(t.BonusCenti.ToString(CultureInfo.InvariantCulture));
            }
            Line(sb, "traits", tb.ToString());
            Line(sb, "trait_cap_centi", TraitCapCenti);
            Line(sb, "base_escape_score", BaseEscapeScore);
            Line(sb, "stage_clear_bonus", StageClearBonusRate);
            Line(sb, "full_path_bonus", FullPathBonusRate);
            Line(sb, "stage_clear_bonus_awarded", StageClearBonusAwarded);
            Line(sb, "full_path_bonus_awarded", FullPathBonusAwarded);
            Line(sb, "stage_mult_centi", StageMultCenti);
            Line(sb, "outcome_factor_centi", OutcomeFactorCenti);
            Line(sb, "breed_mult_centi", BreedMultCenti);
            Line(sb, "generation_mult_centi", GenerationMultCenti);
            Line(sb, "trait_mult_centi", TraitMultCenti);
            Line(sb, "numerator", Numerator.ToString(CultureInfo.InvariantCulture));
            Line(sb, "score", Score.ToString(CultureInfo.InvariantCulture));
            return sb.ToString();
        }

        /// <summary>
        /// Разбор снимка по его версиям: используются сохранённые значения, а не текущий каталог.
        /// Неизвестная версия, нехватка данных или несходящийся разбор — ScoreTagReplayException.
        /// </summary>
        public static ScoreTagSnapshot Parse(string? text)
        {
            if (text == null) throw new ScoreTagReplayException("snapshot text is missing.");
            var map = new Dictionary<string, string>(StringComparer.Ordinal);
            foreach (var raw in text.Split('\n'))
            {
                if (raw.Length == 0) continue;
                int eq = raw.IndexOf('=');
                if (eq <= 0) throw new ScoreTagReplayException("malformed line: " + raw);
                string key = raw.Substring(0, eq);
                if (map.ContainsKey(key)) throw new ScoreTagReplayException("duplicate key: " + key);
                map[key] = raw.Substring(eq + 1);
            }

            int snapVer = ReadInt(map, "snapshot_version");
            if (snapVer != CurrentSnapshotVersion)
                throw new ScoreTagReplayException("unknown snapshot_version " + snapVer.ToString(CultureInfo.InvariantCulture));
            int formulaVer = ReadInt(map, "formula_version");
            if (formulaVer != CurrentFormulaVersion)
                throw new ScoreTagReplayException("unknown formula_version " + formulaVer.ToString(CultureInfo.InvariantCulture));

            var traits = new List<ScoreTagTrait>();
            string traitText = ReadStr(map, "traits", allowEmpty: true);
            if (traitText.Length > 0)
            {
                foreach (var part in traitText.Split(','))
                {
                    int colon = part.LastIndexOf(':');
                    if (colon <= 0 || !int.TryParse(part.Substring(colon + 1), NumberStyles.None, CultureInfo.InvariantCulture, out int bonus))
                        throw new ScoreTagReplayException("malformed trait entry: " + part);
                    traits.Add(new ScoreTagTrait(part.Substring(0, colon), bonus));
                }
            }

            ScoreTagOutcome outcome;
            ScoreTagMode mode;
            if (!Enum.TryParse(ReadStr(map, "outcome", false), false, out outcome) || !Enum.IsDefined(typeof(ScoreTagOutcome), outcome))
                throw new ScoreTagReplayException("unknown outcome.");
            if (!Enum.TryParse(ReadStr(map, "mode", false), false, out mode) || !Enum.IsDefined(typeof(ScoreTagMode), mode))
                throw new ScoreTagReplayException("unknown mode.");

            var inputs = new ScoreTagInputs
            {
                CatalogVersion = ReadStr(map, "catalog_version", false),
                EventId = ReadStr(map, "event_id", false),
                LitterId = ReadStr(map, "litter_id", false),
                PigId = ReadStr(map, "pig_id", false),
                Outcome = outcome,
                Stage = ReadInt(map, "stage"),
                LastStage = ReadInt(map, "last_stage"),
                Mode = mode,
                BreedId = ReadStr(map, "breed_id", false),
                BestEscapeStage = ReadInt(map, "best_escape_stage"),
                Traits = traits,
                TraitCapCenti = ReadInt(map, "trait_cap_centi"),
                BaseEscapeScore = ReadInt(map, "base_escape_score"),
                StageClearBonus = ReadInt(map, "stage_clear_bonus"),
                FullPathBonus = ReadInt(map, "full_path_bonus"),
                StageMultCenti = ReadInt(map, "stage_mult_centi"),
                OutcomeFactorCenti = ReadInt(map, "outcome_factor_centi"),
                BreedMultCenti = ReadInt(map, "breed_mult_centi"),
                GenerationMultCenti = ReadInt(map, "generation_mult_centi"),
            };

            ScoreTagSnapshot snap;
            try
            {
                snap = Create(inputs);
            }
            catch (ScoreTagValidationException ex)
            {
                throw new ScoreTagReplayException("stored snapshot is invalid: " + ex.Message);
            }

            if (ReadInt(map, "stage_clear_bonus_awarded") != snap.StageClearBonusAwarded
                || ReadInt(map, "full_path_bonus_awarded") != snap.FullPathBonusAwarded
                || ReadInt(map, "trait_mult_centi") != snap.TraitMultCenti)
                throw new ScoreTagReplayException("stored derived values do not match the formula.");
            if (ReadStr(map, "numerator", false) != snap.Numerator.ToString(CultureInfo.InvariantCulture))
                throw new ScoreTagReplayException("stored numerator does not match the formula.");
            if (ReadStr(map, "score", false) != snap.Score.ToString(CultureInfo.InvariantCulture))
                throw new ScoreTagReplayException("stored score does not match the formula.");
            return snap;
        }

        private static void Line(StringBuilder sb, string key, int v)
            => sb.Append(key).Append('=').Append(v.ToString(CultureInfo.InvariantCulture)).Append('\n');

        private static void Line(StringBuilder sb, string key, string v)
            => sb.Append(key).Append('=').Append(v).Append('\n');

        private static string ReadStr(Dictionary<string, string> map, string key, bool allowEmpty)
        {
            if (!map.TryGetValue(key, out string? v) || (!allowEmpty && v.Length == 0))
                throw new ScoreTagReplayException("missing field: " + key);
            return v!;
        }

        private static int ReadInt(Dictionary<string, string> map, string key)
        {
            string s = ReadStr(map, key, false);
            if (!int.TryParse(s, NumberStyles.None, CultureInfo.InvariantCulture, out int v))
                throw new ScoreTagReplayException("malformed integer in " + key + ": " + s);
            return v;
        }
    }

    /// <summary>
    /// Хранилище снимков по event_id. Повтор возвращает сохранённую бирку и не вызывает
    /// фабрику (то есть не читает текущий каталог/рекорд) и не начисляет очки второй раз.
    /// </summary>
    public sealed class ScoreTagLedger
    {
        private readonly Dictionary<string, ScoreTagSnapshot> _byEvent = new Dictionary<string, ScoreTagSnapshot>(StringComparer.Ordinal);
        private long _total;

        public long TotalScore => _total;
        public int Count => _byEvent.Count;

        public bool TryGet(string eventId, out ScoreTagSnapshot snapshot)
            => _byEvent.TryGetValue(eventId ?? string.Empty, out snapshot);

        /// <summary>Первый вызов: строит снимок через factory и начисляет score. Повтор: возвращает сохранённый.</summary>
        public ScoreTagSnapshot Commit(string eventId, Func<ScoreTagInputs> factory, out bool credited)
        {
            if (string.IsNullOrEmpty(eventId)) throw new ScoreTagValidationException("event_id", "is required.");
            if (factory == null) throw new ArgumentNullException(nameof(factory));
            if (_byEvent.TryGetValue(eventId, out var existing))
            {
                credited = false;
                return existing;
            }
            var inputs = factory();
            if (inputs == null || inputs.EventId != eventId)
                throw new ScoreTagValidationException("event_id", "factory inputs must carry the committed event_id.");
            var snap = ScoreTagSnapshot.Create(inputs);
            _byEvent.Add(eventId, snap);
            _total = checked(_total + snap.Score);
            credited = true;
            return snap;
        }

        /// <summary>Загрузка сохранённой бирки: разбор по версиям; при ошибке воспроизведения итог не меняется.</summary>
        public ScoreTagSnapshot Restore(string serialized)
        {
            var snap = ScoreTagSnapshot.Parse(serialized);
            if (_byEvent.TryGetValue(snap.EventId, out var existing))
            {
                if (existing.Serialize() != snap.Serialize())
                    throw new ScoreTagReplayException("stored snapshot conflicts with the recorded one for " + snap.EventId);
                return existing;
            }
            _byEvent.Add(snap.EventId, snap);
            _total = checked(_total + snap.Score);
            return snap;
        }
    }
}
