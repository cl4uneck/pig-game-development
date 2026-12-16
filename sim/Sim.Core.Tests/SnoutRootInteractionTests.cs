using Xunit;

namespace Sim.Core.Tests;

public class SnoutRootInteractionTests
{
    [Theory]
    [InlineData(RootSubstrate.Straw)]
    [InlineData(RootSubstrate.Soil)]
    public void LooseSubstrate_KeepsTraceAfterReleaseAndContactLoss(RootSubstrate material)
    {
        var target = new SnoutRootInteraction();
        Assert.False(target.HasTrace);

        target.Step(material, hasContact: true, isHeld: true);
        Assert.True(target.HasTrace);
        target.Step(material, hasContact: true, isHeld: false);
        Assert.True(target.HasTrace);
        target.Step(material, hasContact: false, isHeld: true);
        Assert.True(target.HasTrace);
    }

    [Theory]
    [InlineData(RootSubstrate.Soil, false, true)]
    [InlineData(RootSubstrate.Straw, true, false)]
    [InlineData(RootSubstrate.Concrete, true, true)]
    [InlineData(RootSubstrate.Unknown, true, true)]
    public void InvalidInput_LeavesTargetUntouched(RootSubstrate material, bool contact, bool held)
    {
        var target = new SnoutRootInteraction();
        target.Step(material, contact, held);
        Assert.False(target.HasTrace);
    }

    [Fact]
    public void Replay_MatchesEveryTickAndPreservesPassageRequirements()
    {
        static bool[] Replay()
        {
            var target = (Root: new SnoutRootInteraction(), Passage: new PassageEdgeSpec(
                default, default, new[] { new PassageRequirement(PassageTags.SoftGround) }));
            var inputs = new[] { (false, true), (true, false), (true, true), (true, true), (false, false) };
            var traces = new bool[inputs.Length];
            for (int i = 0; i < inputs.Length; i++)
            {
                var (contact, held) = inputs[i];
                target.Root.Step(RootSubstrate.Soil, contact, held);
                traces[i] = target.Root.HasTrace;
                Assert.Equal(PassageTags.SoftGround, Assert.Single(target.Passage.Requirements).TagId);
            }

            return traces;
        }

        var first = Replay();
        Assert.Equal(new[] { false, false, true, true, true }, first);
        Assert.Equal(first, Replay());
    }
}
