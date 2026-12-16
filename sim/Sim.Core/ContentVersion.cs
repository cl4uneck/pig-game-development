using System;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text;

namespace Sim.Core
{
    /// <summary>
    /// contentVersion = SHA-256 over the canonicalised content files.
    /// Canonical form per file: path relative to content/ with '/' separators; bytes without a UTF-8 BOM
    /// and with CRLF/CR turned into LF. The manifest is "sha256hex path\n" per file sorted by ordinal path,
    /// and contentVersion is the lowercase hex SHA-256 of that manifest.
    /// </summary>
    public static class ContentVersion
    {
        public static string Compute(IEnumerable<KeyValuePair<string, byte[]>> files)
        {
            var lines = new List<KeyValuePair<string, string>>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            using (SHA256 sha = SHA256.Create())
            {
                foreach (KeyValuePair<string, byte[]> file in files)
                {
                    string path = NormalizePath(file.Key);
                    if (!seen.Add(path)) throw new ArgumentException("Duplicate content path: " + path);
                    lines.Add(new KeyValuePair<string, string>(path, Hex(sha.ComputeHash(Canonicalize(file.Value)))));
                }
                lines.Sort((a, b) => string.CompareOrdinal(a.Key, b.Key));
                var manifest = new StringBuilder();
                foreach (KeyValuePair<string, string> line in lines)
                {
                    manifest.Append(line.Value).Append(' ').Append(line.Key).Append('\n');
                }
                return Hex(sha.ComputeHash(Encoding.UTF8.GetBytes(manifest.ToString())));
            }
        }

        public static string NormalizePath(string path)
        {
            string p = path.Replace('\\', '/');
            while (p.StartsWith("./", StringComparison.Ordinal)) p = p.Substring(2);
            if (p.Length == 0 || p.StartsWith("/", StringComparison.Ordinal) || p.Contains(":"))
            {
                throw new ArgumentException("Content path must be relative: " + path);
            }
            return p;
        }

        public static byte[] Canonicalize(byte[] bytes)
        {
            int start = bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF ? 3 : 0;
            var output = new List<byte>(bytes.Length);
            for (int i = start; i < bytes.Length; i++)
            {
                byte b = bytes[i];
                if (b == (byte)'\r')
                {
                    output.Add((byte)'\n');
                    if (i + 1 < bytes.Length && bytes[i + 1] == (byte)'\n') i++;
                }
                else
                {
                    output.Add(b);
                }
            }
            return output.ToArray();
        }

        private static string Hex(byte[] bytes)
        {
            var sb = new StringBuilder(bytes.Length * 2);
            foreach (byte b in bytes) sb.Append(b.ToString("x2", System.Globalization.CultureInfo.InvariantCulture));
            return sb.ToString();
        }
    }
}
