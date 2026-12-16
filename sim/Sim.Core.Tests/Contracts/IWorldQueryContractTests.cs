using Sim.Core.Validator;
using Xunit;
using static Sim.Core.Validator.WorldQueryContract;

namespace Sim.Core.Tests.Contracts
{
    public abstract class IWorldQueryContractTests
    {
        protected abstract IWorldQuery CreateWorld(Passage passage);

        public static TheoryData<Case> Cases
        {
            get
            {
                var data = new TheoryData<Case>();
                foreach (var test in System.Enum.GetValues<Case>()) data.Add(test);
                return data;
            }
        }

        [Theory]
        [MemberData(nameof(Cases))]
        public void Contract(Case test) => Assert.True(WorldQueryContract.Check(test, CreateWorld), test.ToString());
    }
}
