using System.IO;
using Xunit;

namespace Sim.Core.Tests;

public class ContentValidatorTests
{
    [Theory]
    [InlineData("greeting,\"Hello, piglet\"")]
    [InlineData("greeting,\"Hello\r\npiglet\"")]
    [InlineData("\"greeting,short\",Hello")]
    public void ReadLocKeys_RejectsQuotedFieldsWithFileAndLine(string record)
    {
        string csvPath = Path.GetTempFileName();
        try
        {
            File.WriteAllText(csvPath, $"key,en\r\n{record}\r\n");

            var error = Assert.Throws<InvalidDataException>(() => ContentValidator.ReadLocKeys(csvPath));

            Assert.StartsWith($"{csvPath}:2:", error.Message);
            Assert.Contains("quoted fields and multiline records are not supported", error.Message);
        }
        finally
        {
            File.Delete(csvPath);
        }
    }
}
