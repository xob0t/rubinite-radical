// "slice-water" part of the Vita Low preset: the slice screen's water without caustics.
//
// After a slice, SliceScreenCore's EnemyRendererCamera or PlayerRendererCamera renders the arena a second time into
// SliceScreenTexture for about a second, with a view twice as wide as the main camera's. Most of that pass is
// Shader Graphs/WaterShader: in DarkRubyLevel its caustics (two dependent reads of 512x512 DXT5 textures and the wave
// arithmetic, per pixel) cost the pass about 5 ms of the console's GPU, and they are a 4-18% brightening of grey water
// that the split screen shows for a second. While a camera draws into SliceScreenTexture, every WaterShader material
// the scene scan found has its caustic colours' alpha at 0, which the port's water program (water.frag.cg) skips as a
// no-op; the main camera's water keeps its caustics. Nothing else changes: the foam, the water's colour and every
// other renderer draw as before, and the values are put back after that camera.

using System.Collections.Generic;
using UnityEngine;

namespace RubCompat
{
    public static partial class VitaLowCuts
    {
        const string WaterShaderName = "Shader Graphs/WaterShader";
        const string SliceTextureName = "SliceScreenTexture";

        struct SliceWater
        {
            public Material Material;
            public Color Caustic;
            public Color Highlight;
        }

        static readonly List<SliceWater> s_SliceWater = new List<SliceWater>();
        static readonly HashSet<int> s_SliceWaterIds = new HashSet<int>();
        static bool s_SliceHooked;
        static bool s_SliceActive;
        static int s_CausticColourId;
        static int s_CausticHighlightId;

        static void TrackSliceWater(Material m, string shader)
        {
            if (m == null || shader != WaterShaderName) return;
            if (!s_SliceWaterIds.Add(m.GetInstanceID())) return;
            s_SliceWater.Add(new SliceWater { Material = m });
            if (!s_SliceHooked)
            {
                s_CausticColourId = Shader.PropertyToID("_CausticColour");
                s_CausticHighlightId = Shader.PropertyToID("_CausticHighlightColour");
                Camera.onPreRender += OnSlicePreRender;
                Camera.onPostRender += OnSlicePostRender;
                s_SliceHooked = true;
            }
        }

        static bool IsSliceCamera(Camera cam)
        {
            if (cam == null) return false;
            RenderTexture rt = cam.targetTexture;
            return rt != null && rt.name == SliceTextureName;
        }

        static void OnSlicePreRender(Camera cam)
        {
            if (s_SliceActive || s_SliceWater.Count == 0 || !IsSliceCamera(cam)) return;
            for (int i = 0; i < s_SliceWater.Count; i++)
            {
                SliceWater w = s_SliceWater[i];
                if (w.Material == null) continue;
                w.Caustic = w.Material.GetColor(s_CausticColourId);
                w.Highlight = w.Material.GetColor(s_CausticHighlightId);
                s_SliceWater[i] = w;
                w.Material.SetColor(s_CausticColourId, new Color(w.Caustic.r, w.Caustic.g, w.Caustic.b, 0f));
                w.Material.SetColor(s_CausticHighlightId, new Color(w.Highlight.r, w.Highlight.g, w.Highlight.b, 0f));
            }
            s_SliceActive = true;
        }

        static void OnSlicePostRender(Camera cam)
        {
            if (!s_SliceActive || !IsSliceCamera(cam)) return;
            RestoreSliceWater();
        }

        static void RestoreSliceWater()
        {
            for (int i = 0; i < s_SliceWater.Count; i++)
            {
                SliceWater w = s_SliceWater[i];
                if (w.Material == null) continue;
                w.Material.SetColor(s_CausticColourId, w.Caustic);
                w.Material.SetColor(s_CausticHighlightId, w.Highlight);
            }
            s_SliceActive = false;
        }

        static void PruneSliceWater()
        {
            if (s_SliceActive) return;
            for (int i = s_SliceWater.Count - 1; i >= 0; i--)
            {
                if (s_SliceWater[i].Material == null)
                {
                    s_SliceWater.RemoveAt(i);
                }
            }
            s_SliceWaterIds.Clear();
            for (int i = 0; i < s_SliceWater.Count; i++) s_SliceWaterIds.Add(s_SliceWater[i].Material.GetInstanceID());
        }

        static void RevertSliceWater()
        {
            if (s_SliceActive) RestoreSliceWater();
            s_SliceWater.Clear();
            s_SliceWaterIds.Clear();
        }
    }
}
