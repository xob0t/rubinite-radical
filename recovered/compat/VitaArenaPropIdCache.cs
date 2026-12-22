// Shader.PropertyToID caching helpers for hot Material string setters.
// Partial of VitaArenaScriptCuts kept decoupled from scene/game types so unit tests compile and exercise
// the exact production implementation directly (C# 5, zero reflection).

using System;
using System.Collections.Generic;
using UnityEngine;

namespace RubCompat
{
    public static partial class VitaArenaScriptCuts
    {
        public static bool s_PropIdCache;
        static readonly Dictionary<string, int> s_PropIdMap = new Dictionary<string, int>(64, StringComparer.Ordinal);

        public static int GetCachedPropertyId(string name)
        {
            if (name == null) return Shader.PropertyToID(null);
            int id;
            if (!s_PropIdMap.TryGetValue(name, out id))
            {
                id = Shader.PropertyToID(name);
                s_PropIdMap[name] = id;
            }
            return id;
        }

        public static void SetMaterialFloatCached(Material mat, string name, float value)
        {
            if (!s_PropIdCache) { mat.SetFloat(name, value); return; }
            mat.SetFloat(GetCachedPropertyId(name), value);
        }

        public static void SetMaterialTextureCached(Material mat, string name, Texture value)
        {
            if (!s_PropIdCache) { mat.SetTexture(name, value); return; }
            mat.SetTexture(GetCachedPropertyId(name), value);
        }

        public static void SetMaterialVectorCached(Material mat, string name, Vector4 value)
        {
            if (!s_PropIdCache) { mat.SetVector(name, value); return; }
            mat.SetVector(GetCachedPropertyId(name), value);
        }

        public static void SetMaterialMatrixCached(Material mat, string name, Matrix4x4 value)
        {
            if (!s_PropIdCache) { mat.SetMatrix(name, value); return; }
            mat.SetMatrix(GetCachedPropertyId(name), value);
        }
    }
}
