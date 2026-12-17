// Red fixture for tools/checks/unity_gate.py: copied into a temporary copy of game/, never into game/.
// One EditMode test that fails on purpose; the gate must report it and exit 1.
using NUnit.Framework;

namespace Pig.GateFixtures.EditMode
{
    public class GateRedFixture
    {
        [Test]
        public void FailsOnPurpose()
        {
            Assert.Fail("unity-gate fixture: a failing EditMode test must make the gate red");
        }

        [Test]
        public void PassesAlongside()
        {
            Assert.AreEqual(2, 1 + 1);
        }
    }
}
