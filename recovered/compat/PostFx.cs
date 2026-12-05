// Rubinite's side of the post-processing replacement (recovered/postprocessing): which platforms draw it, and the
// game's own after-stack effects. PostFx.Install runs once at start (the RubiniteFixes pass calls it from
// ApplicationCore.Awake).
//   - On only on the PC (Radical.Runtime.Target() "pc"); off anywhere else, the PS Vita included, until measured there.
//     RUBINITE_POSTFX=1 or 0 overrides it (RUBINITE_POSTFX_ONLY, RUBINITE_POSTFX_TIMING=1 and RUBINITE_POSTFX_TEST
//     are diagnostics). Off, the layers add no image effect and the game's PPv2 drivers skip their work (the platform
//     pass guards them).
//   - The X-PostProcessing effects (PostFxX.cs).
//   - EdgeDetectionRoberts (PugPostProcessing): the outline pass of the game over screen, of aiming and of the memory
//     transitions, drawn with the game's Hidden/Pug-PostProcessing/EdgeDetectionRoberts shader.
using System;
using PugPostProcessing;
using UnityEngine;
using UnityEngine.Rendering.PostProcessing;

namespace RubCompat
{
    public static class PostFx
    {
        static bool s_Installed;

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            // Fail closed: on only where Radical says it is the PC; any other target, or no answer, leaves it off.
            bool on = false;
            try { on = string.Equals(Radical.Runtime.Target(), "pc", StringComparison.OrdinalIgnoreCase); }
            catch { on = false; }
            string env = Environment.GetEnvironmentVariable("RUBINITE_POSTFX");
            if (env == "0") on = false;
            else if (env == "1") on = true;
            PostFxEffects.only = Environment.GetEnvironmentVariable("RUBINITE_POSTFX_ONLY");
            PostFxEffects.timing = Environment.GetEnvironmentVariable("RUBINITE_POSTFX_TIMING") == "1";
            PostFxEffects.test = Environment.GetEnvironmentVariable("RUBINITE_POSTFX_TEST");
            if (on)
            {
                PostFxEffects.Register(new EdgeDetectionRobertsEffect());
                PostFxX.Register();  // X-PostProcessing: RapidVignetteV2, ColorReplace, the glitches
                PostFxEffects.Enable();  // also catches up layers and volumes enabled before this ran
            }
            Debug.Log("RubCompat.PostFx: post-processing " + (on ? "on" : "off"));
        }
    }

    sealed class EdgeDetectionRobertsEffect : PostFxEffect
    {
        Material m_Material;

        public override Type SettingsType { get { return typeof(EdgeDetectionRoberts); } }

        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<EdgeDetectionRoberts>(); }

        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings)
        {
            EdgeDetectionRoberts e = (EdgeDetectionRoberts)settings;
            return new ParameterOverride[] { e.enabled, e.edgeWidth, e.edgeColor, e.backgroundFade, e.backgroundColor, e.maskTexture,
                                             e.threshold1, e.threshold2, e.intensity1, e.intensity2 };
        }

        public override bool IsActive(PostProcessEffectSettings blended) { return blended.enabled.value; }

        public override void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst)
        {
            if (m_Material == null)
            {
                Shader shader = Shader.Find("Hidden/Pug-PostProcessing/EdgeDetectionRoberts");
                if (shader == null) return;
                m_Material = new Material(shader);
            }
            EdgeDetectionRoberts e = (EdgeDetectionRoberts)blended;
            m_Material.SetVector("_Params", new Vector4(e.edgeWidth.value, e.backgroundFade.value, 0f, 0f));
            m_Material.SetColor("_EdgeColor", e.edgeColor.value);
            m_Material.SetColor("_BackgroundColor", e.backgroundColor.value);
            m_Material.SetTexture("_MaskTex", e.maskTexture.value != null ? e.maskTexture.value : Texture2D.whiteTexture);
            m_Material.SetFloat("_Threshold1", e.threshold1.value);
            m_Material.SetFloat("_Threshold2", e.threshold2.value);
            m_Material.SetFloat("_Intensity1", e.intensity1.value);
            m_Material.SetFloat("_Intensity2", e.intensity2.value);
            m_Material.SetFloat("_FocusEdgeSkipOutsideMask", 0f);
            m_Material.SetFloat("_FocusAimShareMask", 0f);
            m_Material.SetFloat("_FocusSkipAimLutOutsideMask", 0f);
            PostFxEffects.BlitFullscreenTriangle(src, dst, m_Material, 0);
        }
    }
}
