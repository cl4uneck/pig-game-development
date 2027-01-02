using System;
using System.Globalization;
using System.Linq;
using System.Text;
using Newtonsoft.Json.Linq;
using Sim.Core.LevelGen;
using Unity.Collections;
using Unity.Netcode;

namespace Pig.Net
{
    // One receiver per guest. Send the same descriptor to a late joiner.
    public sealed class LayoutChannel : IDisposable
    {
        private const string Message = "Pig.Layout.v1";
        private const int Limit = 32768;
        private readonly CustomMessagingManager messages;
        private readonly Action<LayoutDescriptor> accept;

        public LayoutChannel(NetworkManager guest, Action<LayoutDescriptor> accept)
        {
            if (!guest.IsClient || guest.IsServer) throw new ArgumentException("Guest required");
            this.accept = accept ?? throw new ArgumentNullException(nameof(accept));
            messages = guest.CustomMessagingManager;
            messages.RegisterNamedMessageHandler(Message, Receive);
        }

        public void Dispose() => messages.UnregisterNamedMessageHandler(Message);

        public static void Send(NetworkManager host, ulong peer, LayoutDescriptor layout)
        {
            if (!host.IsServer) throw new InvalidOperationException("Server required");
            var bytes = layout.CanonicalBytes();
            if (bytes.Length > Limit) throw new ArgumentException("Oversized layout");
            using var writer = new FastBufferWriter(bytes.Length, Allocator.Temp);
            writer.WriteBytesSafe(bytes);
            host.CustomMessagingManager.SendNamedMessage(Message, peer, writer, NetworkDelivery.ReliableFragmentedSequenced);
        }

        private void Receive(ulong sender, FastBufferReader reader)
        {
            int length = reader.Length - reader.Position;
            if (sender != NetworkManager.ServerClientId || length <= 0 || length > Limit) return;
            var bytes = new byte[length];
            reader.ReadBytesSafe(ref bytes, length);
            LayoutDescriptor layout;
            try
            {
                var root = JObject.Parse(Encoding.UTF8.GetString(bytes));
                if (!(root["slots"] is JArray slots) || !(root["conditions"] is JArray conditions)) return;
                var placements = slots.Select(s => new SlotPlacement((string)s["slotId"], (string)s["moduleId"],
                    (string)s["variationId"], (int)s["rotation"])).ToArray();
                // Pig.Layout.v1 follows layout.schema.json, even when the simulation catalog grows.
                var decoded = new LayoutCondition[conditions.Count];
                for (int i = 0; i < conditions.Count; i++)
                {
                    if (!(conditions[i] is JObject condition) || !(condition["params"] is JObject args)) return;
                    string id = (string)condition["id"];
                    if (id == LayoutCondition.WeatherRainId && args["intensity"]?.Type == JTokenType.Integer)
                        decoded[i] = LayoutCondition.WeatherRain((int)args["intensity"]);
                    else if (id == "countermeasure.welded_gap_v1" && args["slotId"]?.Type == JTokenType.String)
                        decoded[i] = LayoutCondition.Countermeasure(id, (string)args["slotId"]);
                    else
                        return;
                }
                layout = LayoutDescriptor.FromPlacements(ulong.Parse((string)root["runSeed"], CultureInfo.InvariantCulture),
                    (string)root["stageId"], (string)root["contentVersion"], (string)root["generationContextHash"],
                    placements, null, decoded);
                // Reject unknown versions, extra fields and non-canonical encodings.
                if (!bytes.SequenceEqual(layout.CanonicalBytes())) return;
            }
            catch (Exception e) when (e is Newtonsoft.Json.JsonException || e is ArgumentException ||
                e is FormatException || e is InvalidOperationException || e is OverflowException || e is InvalidCastException)
            {
                return;
            }
            accept(layout);
        }
    }
}
