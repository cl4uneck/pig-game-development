using System.Linq;
using Xunit;

namespace Sim.Core.Tests;

public class BoundaryTests
{
    [Fact]
    public void SimCore_ReferencesOnlyNetStandard()
    {
        var references = typeof(SimTick).Assembly.GetReferencedAssemblies().Select(a => a.Name).ToArray();
        Assert.Equal(new[] { "netstandard" }, references);
    }
}
