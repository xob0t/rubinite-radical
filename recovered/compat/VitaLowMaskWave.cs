// "mask-wave" part of the Vita Low preset: the light masks' lights without their wave.
//
// GhostLevel's lights are drawn a second time, as soft white shapes, into the light masks that Amplify Color grades the
// screen by: LightMaskCamera's 240x136 LightingMap every second frame, and the slice screen's LightMaskRendererCamera.
// Those mask sprites (light_mask, material Distortion_ForAirTwist) use 2DxFX_Extra_Shaders/Distortion, which bends each
// light's UVs by a sin/cos wave every pixel before reading the texture: a dependent read plus the trigonometry, for
// a wobble of a few mask texels at the edge of a blurred glow. On the console the LightMaskCamera scene costs 4.4 ms of
// GPU each time it draws (about 4,200 triangles into 240x136) and the slice's light mask 26 ms.
//
// A 2DxFX_Extra_Shaders/Distortion material that the scene scan finds only on renderers no main camera draws (layers
// outside Camera.main's culling mask) gets _Effect_Fade 0, the shader's own "no distortion" value: the lights keep
// their shape, colour, place and fade, without the wobble. The port's distortion program (distortion-2dxfx.frag.cg)
// skips the wave and the dependent read when _Effect_Fade is 0, with the same result as the lerp it replaces. The
// material is changed in place, so the lights the fight's later phases turn on (inactive at the scan) follow; a
// material that any main-camera renderer uses is left alone. Leaving the scene (or TitleMenu) puts the values back.

using System.Collections.Generic;
using UnityEngine;

namespace RubCompat
{
    public static partial class VitaLowCuts
    {
        const string MaskWaveProperty = "_Effect_Fade";

        struct MaskWave
        {
            public Material Material;
            public float Fade;
        }

        static readonly List<MaskWave> s_MaskWave = new List<MaskWave>();
        // Materials of the shader seen on a renderer the main camera draws: never changed.
        static readonly HashSet<int> s_MaskWaveMainIds = new HashSet<int>();
        static readonly HashSet<int> s_MaskWaveIds = new HashSet<int>();
        static int s_MaskWaveCamMask;
        static bool s_MaskWaveCamKnown;
        static int s_MaskWaveFadeId;

        static void PrepareMaskWaveScan()
        {
            Camera main = Camera.main;
            s_MaskWaveCamKnown = main != null;
            s_MaskWaveCamMask = main != null ? main.cullingMask : 0;
            if (s_MaskWaveFadeId == 0) s_MaskWaveFadeId = Shader.PropertyToID(MaskWaveProperty);
            s_MaskWaveMainIds.Clear();  // this scene's main camera and renderers decide
        }

        static void TrackMaskWave(Renderer r, Material m, string shader)
        {
            if (m == null || shader != MaskWaveShaderName || !s_MaskWaveCamKnown) return;
            int mid = m.GetInstanceID();
            bool mainDraws = (s_MaskWaveCamMask & (1 << r.gameObject.layer)) != 0;
            if (mainDraws)
            {
                // A main-camera user found after the material was cut: put it back.
                if (s_MaskWaveMainIds.Add(mid) && s_MaskWaveIds.Contains(mid)) RestoreMaskWave(mid);
                return;
            }
            if (s_MaskWaveIds.Contains(mid) || !m.HasProperty(s_MaskWaveFadeId)) return;
            float fade = m.GetFloat(s_MaskWaveFadeId);
            if (!ShouldCutMaskWave(shader, true, false, fade, s_MaskWaveMainIds.Contains(mid))) return;
            s_MaskWaveIds.Add(mid);
            s_MaskWave.Add(new MaskWave { Material = m, Fade = fade });
            m.SetFloat(s_MaskWaveFadeId, 0f);
            if (s_DumpGlow)
                Debug.Log("RUB_LOW_MASKWAVE " + r.gameObject.scene.name + " | " + r.name + " | " + m.name +
                          " | layer=" + r.gameObject.layer + " fade=" + fade);
        }

        static void RestoreMaskWave(int mid)
        {
            for (int i = s_MaskWave.Count - 1; i >= 0; i--)
            {
                MaskWave w = s_MaskWave[i];
                if (w.Material == null || w.Material.GetInstanceID() != mid) continue;
                w.Material.SetFloat(s_MaskWaveFadeId, w.Fade);
                s_MaskWave.RemoveAt(i);
            }
            s_MaskWaveIds.Remove(mid);
        }

        static void PruneMaskWave()
        {
            for (int i = s_MaskWave.Count - 1; i >= 0; i--)
                if (s_MaskWave[i].Material == null) s_MaskWave.RemoveAt(i);
            s_MaskWaveIds.Clear();
            for (int i = 0; i < s_MaskWave.Count; i++) s_MaskWaveIds.Add(s_MaskWave[i].Material.GetInstanceID());
        }

        static void RevertMaskWave()
        {
            for (int i = 0; i < s_MaskWave.Count; i++)
            {
                MaskWave w = s_MaskWave[i];
                if (w.Material != null) w.Material.SetFloat(s_MaskWaveFadeId, w.Fade);
            }
            s_MaskWave.Clear();
            s_MaskWaveIds.Clear();
            s_MaskWaveMainIds.Clear();
        }

        static int MaskWaveCount()
        {
            return s_MaskWave.Count;
        }
    }
}
