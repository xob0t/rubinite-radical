// Shared environment-variable, target-detection, and numeric parsing helpers for RubCompat (C# 5, zero reflection).
// Kept free of UnityEngine types so standalone C# unit tests (VitaFontAtlases, VitaQuality) compile cleanly with it.

using System;
using System.Globalization;

namespace RubCompat
{
    internal static class VitaEnv
    {
        public static string Get(string rubName, string radName)
        {
            if (!string.IsNullOrEmpty(rubName))
            {
                string v = Environment.GetEnvironmentVariable(rubName);
                if (!string.IsNullOrEmpty(v)) return v.Trim();
            }
            if (!string.IsNullOrEmpty(radName))
            {
                string v = Environment.GetEnvironmentVariable(radName);
                if (!string.IsNullOrEmpty(v)) return v.Trim();
            }
            return null;
        }

        public static bool GetBool(string rubName, string radName, bool fallback)
        {
            return ParseBool(Get(rubName, radName), fallback);
        }

        public static bool ParseBool(string raw, bool fallback)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            string s = raw.Trim().ToLowerInvariant();
            if (s == "1" || s == "on" || s == "true" || s == "yes") return true;
            if (s == "0" || s == "off" || s == "false" || s == "no") return false;
            return fallback;
        }

        public static int ParseInt(string raw, int fallback, int minVal, int maxVal)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            int n;
            if (!int.TryParse(raw.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out n))
                return fallback;
            if (n < minVal) return minVal;
            if (n > maxVal) return maxVal;
            return n;
        }

        public static int ParseIntMin(string raw, int fallback, int minVal)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            int n;
            if (!int.TryParse(raw.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out n))
                return fallback;
            return n < minVal ? minVal : n;
        }

        public static float ParseFloat(string raw, float fallback, float minVal, float maxVal)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            float f;
            if (!float.TryParse(raw.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out f))
                return fallback;
            if (f < minVal) return minVal;
            if (f > maxVal) return maxVal;
            return f;
        }

        public static string Target()
        {
            try
            {
                return Radical.Runtime.Target() ?? "";
            }
            catch
            {
                return "";
            }
        }

        public static bool IsVita()
        {
            return string.Equals(Target(), "vita", StringComparison.OrdinalIgnoreCase);
        }
    }
}
