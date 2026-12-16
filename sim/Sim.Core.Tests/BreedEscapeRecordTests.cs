using System;
using Xunit;

namespace Sim.Core.Tests;

public class BreedEscapeRecordTests
{
    private const string Landrace = "breed.landrace";
    private const string Mangalica = "breed.mangalica";

    [Fact]
    public void NoEscape_GivesCenti100()
    {
        var record = new BreedEscapeRecord();
        var snapshot = record.StartLitter(Landrace);
        Assert.Equal(0, snapshot.BestStage);
        Assert.Equal(100, snapshot.GenerationMultCenti);
        Assert.Equal(100, record.GetGenerationMultCenti(Landrace, MetaProgressionMode.Full));
    }

    [Fact]
    public void Table_MatchesDesignSection14()
    {
        Assert.Equal(100, BreedEscapeRecord.MultCentiForStage(0));
        Assert.Equal(102, BreedEscapeRecord.MultCentiForStage(1));
        Assert.Equal(104, BreedEscapeRecord.MultCentiForStage(2));
        Assert.Equal(106, BreedEscapeRecord.MultCentiForStage(3));
        Assert.Equal(110, BreedEscapeRecord.MultCentiForStage(4));
    }

    [Fact]
    public void StageOutside0To4_IsRejected_NotExtrapolated()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => BreedEscapeRecord.MultCentiForStage(-1));
        Assert.Throws<ArgumentOutOfRangeException>(() => BreedEscapeRecord.MultCentiForStage(5));
        var record = new BreedEscapeRecord();
        Assert.Throws<ArgumentOutOfRangeException>(() => record.Load(Landrace, 7));
        Assert.Throws<ArgumentOutOfRangeException>(() => record.CompleteLitter(record.StartLitter(Landrace), LitterEnding.Escape, 9));
    }

    [Fact]
    public void EscapeAtStage_UpdatesRecordOnlyForNextLitters()
    {
        var record = new BreedEscapeRecord();
        var first = record.StartLitter(Landrace);
        Assert.Equal(0, first.BestStage);

        record.CompleteLitter(first, LitterEnding.Escape, 2);

        // The fixed snapshot of the running litter is unchanged.
        Assert.Equal(0, first.BestStage);
        Assert.Equal(100, first.GenerationMultCenti);

        var second = record.StartLitter(Landrace);
        Assert.Equal(2, second.BestStage);
        Assert.Equal(104, second.GenerationMultCenti);
    }

    [Fact]
    public void Death_Slaughter_AndReturned_DoNotTouchRecord()
    {
        var record = new BreedEscapeRecord();
        var snapshot = record.StartLitter(Landrace);

        record.CompleteLitter(snapshot, LitterEnding.Death);
        Assert.Equal(0, record.GetBestStage(Landrace));
        record.CompleteLitter(snapshot, LitterEnding.Slaughter);
        Assert.Equal(0, record.GetBestStage(Landrace));
        record.CompleteLitter(snapshot, LitterEnding.Returned);
        Assert.Equal(0, record.GetBestStage(Landrace));

        // A stage value handed to a non-escape ending is ignored as well.
        record.CompleteLitter(snapshot, LitterEnding.Death, 4);
        Assert.Equal(0, record.GetBestStage(Landrace));
    }

    [Fact]
    public void RepeatedEscapeAtLowerOrSameStage_DoesNotLowerRecord()
    {
        var record = new BreedEscapeRecord();
        var first = record.StartLitter(Landrace);
        record.CompleteLitter(first, LitterEnding.Escape, 4);
        Assert.Equal(4, record.GetBestStage(Landrace));

        // §14 transition control: a repeated stage 4 (or an earlier escape) keeps the record at 4.
        var second = record.StartLitter(Landrace);
        Assert.Equal(4, second.BestStage);
        Assert.Equal(110, second.GenerationMultCenti);
        record.CompleteLitter(second, LitterEnding.Escape, 4);
        record.CompleteLitter(record.StartLitter(Landrace), LitterEnding.Escape, 1);
        Assert.Equal(4, record.GetBestStage(Landrace));
    }

    [Fact]
    public void Breeds_AreIndependent()
    {
        var record = new BreedEscapeRecord();
        var landrace = record.StartLitter(Landrace);
        record.CompleteLitter(landrace, LitterEnding.Escape, 3);

        Assert.Equal(3, record.GetBestStage(Landrace));
        Assert.Equal(0, record.GetBestStage(Mangalica));

        var mangalicaLitter = record.StartLitter(Mangalica);
        Assert.Equal(0, mangalicaLitter.BestStage);
        Assert.Equal(100, mangalicaLitter.GenerationMultCenti);
    }

    [Fact]
    public void Load_DoesNotChangeCurrentLitterChoice()
    {
        var record = new BreedEscapeRecord();
        var running = record.StartLitter(Landrace);
        Assert.Equal(0, running.BestStage);

        // A save arrives mid-litter with an earlier stage-4 record.
        record.Load(Landrace, 4);

        Assert.Equal(4, record.GetBestStage(Landrace));
        Assert.Equal(0, running.BestStage);
        Assert.Equal(100, running.GenerationMultCenti);

        // The next litter picks the loaded record up.
        Assert.Equal(4, record.StartLitter(Landrace).BestStage);
    }

    [Fact]
    public void OffMode_StillUsesRecord_Mangalica106()
    {
        var record = new BreedEscapeRecord();
        record.Load(Landrace, 3);

        Assert.Equal(106, record.GetGenerationMultCenti(Landrace, MetaProgressionMode.Off));
        Assert.Equal(106, record.GetGenerationMultCenti(Landrace, MetaProgressionMode.Full));
        Assert.Equal(106, record.GetGenerationMultCenti(Landrace, MetaProgressionMode.Reduced));

        // Reduced/Off switch off hereditary effects, not achievement accounting; a breed with
        // no record stays at 100 in every mode.
        Assert.Equal(100, record.GetGenerationMultCenti(Mangalica, MetaProgressionMode.Off));
    }

    [Fact]
    public void DeterministicReplay_SameSequenceSameResult()
    {
        int[] stages = { 1, 4, 2, 3 };

        Assert.All(new[] { MetaProgressionMode.Full, MetaProgressionMode.Reduced, MetaProgressionMode.Off }, mode =>
        {
            var a = Replay(stages, mode);
            var b = Replay(stages, mode);
            Assert.Equal(a, b);
        });
    }

    private static int Replay(int[] escapeStages, MetaProgressionMode mode)
    {
        var record = new BreedEscapeRecord();
        int lastCenti = 0;
        foreach (int stage in escapeStages)
        {
            var snapshot = record.StartLitter(Landrace);
            lastCenti = snapshot.GenerationMultCenti;
            record.CompleteLitter(snapshot, LitterEnding.Escape, stage);
        }
        return record.GetGenerationMultCenti(Landrace, mode) * 1000 + lastCenti;
    }
}
