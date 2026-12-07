// Rubinite's side of the post-processing replacement (recovered/postprocessing): which platforms draw it, and the
// game's own after-stack effects. PostFx.Install runs once at start (the RubiniteFixes pass calls it from
// ApplicationCore.Awake).
//   - On PC (Radical.Runtime.Target() "pc"): full stack (Bloom, ColorGrading, Vignette, Grain, LensDistortion,
//     EdgeDetectionRoberts, X-PostProcessing, dithering).
//   - On non-PC targets (PS Vita): lightweight vignette-only subset (PPv2 Vignette via Radical's built-in
//     Hidden/PostProcessing/Uber Cg program + X-PostProcessing RapidVignetteV2), skipping expensive effects
//     (Bloom, ColorGrading, Grain, LensDistortion, EdgeDetectionRoberts, ColorReplace, Glitches, dithering) and
//     disabling OnRenderImage on frames/cameras with no active vignette.
//   - RUBINITE_POSTFX=0 disables post-processing everywhere; RUBINITE_POSTFX=1 forces it on; RUBINITE_POSTFX_ONLY,
//     RUBINITE_POSTFX_TIMING=1 and RUBINITE_POSTFX_TEST are diagnostics.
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
            bool isPc = false;
            try { isPc = string.Equals(Radical.Runtime.Target(), "pc", StringComparison.OrdinalIgnoreCase); }
            catch { isPc = false; }
            bool on = true;
            string env = Environment.GetEnvironmentVariable("RUBINITE_POSTFX");
            if (env == "0") on = false;
            else if (env == "1") on = true;
            string envOnly = Environment.GetEnvironmentVariable("RUBINITE_POSTFX_ONLY");
            PostFxEffects.only = envOnly;
            PostFxEffects.timing = Environment.GetEnvironmentVariable("RUBINITE_POSTFX_TIMING") == "1";
            PostFxEffects.test = Environment.GetEnvironmentVariable("RUBINITE_POSTFX_TEST");
            if (on)
            {
                if (isPc)
                {
                    PostFxEffects.dither = true;
                    PostFxEffects.skipEmpty = false;
                    PostFxEffects.Register(new EdgeDetectionRobertsEffect());
                    PostFxX.Register();  // X-PostProcessing: RapidVignetteV2, ColorReplace, the glitches
                }
                else
                {
                    // Vita lightweight profile: vignette-only (PPv2 Vignette + X-PostProcessing RapidVignetteV2),
                    // skipping expensive passes (Bloom, ColorGrading, Grain, LensDistortion, EdgeDetection, Glitches,
                    // dithering) and bypassing OnRenderImage whenever no vignette is active on the camera.
                    if (string.IsNullOrEmpty(envOnly)) PostFxEffects.only = "Vignette,RapidVignetteV2";
                    PostFxEffects.dither = false;
                    PostFxEffects.skipEmpty = true;
                    PostFxX.RegisterVignetteOnly();
                }
                PostFxEffects.Enable();  // also catches up layers and volumes enabled before this ran
            }
            string mode = !on ? "off" : (isPc ? "on" : "vignette-only (" + PostFxEffects.only + ")");
            Debug.Log("RubCompat.PostFx: post-processing " + mode);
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
