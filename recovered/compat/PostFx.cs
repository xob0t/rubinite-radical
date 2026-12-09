// Rubinite's side of the post-processing replacement (recovered/postprocessing): which platforms draw it, and the
// game's own after-stack effects. PostFx.Install runs once at start (the RubiniteFixes pass calls it from
// ApplicationCore.Awake).
//   - On PC (Radical.Runtime.Target() "pc"): full stack (Bloom, ColorGrading, Vignette, Grain, LensDistortion,
//     EdgeDetectionRoberts, X-PostProcessing, dithering).
//   - On non-PC targets (PS Vita): lightweight vignette-only subset (PPv2 Vignette via Radical's built-in
//     Hidden/PostProcessing/Uber Cg program + X-PostProcessing RapidVignetteV2), skipping expensive effects
//     (Bloom, ColorGrading, Grain, LensDistortion, EdgeDetectionRoberts, ColorReplace, Glitches, dithering) and
//     disabling OnRenderImage on frames/cameras with no active vignette.
//   - RUBINITE_POSTFX=0 / RADICAL_GAME_POSTFX=0 disables post-processing everywhere; =1 forces it on;
//     RUBINITE_POSTFX_ONLY / RADICAL_GAME_POSTFX_ONLY, RUBINITE_POSTFX_TIMING=1 / RADICAL_GAME_POSTFX_TIMING=1,
//     and RUBINITE_POSTFX_TEST / RADICAL_GAME_POSTFX_TEST are diagnostics (RADICAL_GAME_* works via Vita run.py --env).
//   - The X-PostProcessing effects (PostFxX.cs).
//   - EdgeDetectionRoberts (PugPostProcessing): the outline pass of the game over screen, of aiming and of the memory
//     transitions, drawn with the game's Hidden/Pug-PostProcessing/EdgeDetectionRoberts shader.
using System;
using System.Collections.Generic;
using PugPostProcessing;
using UnityEngine;
using UnityEngine.Rendering.PostProcessing;

namespace RubCompat
{
    public static class PostFx
    {
        static bool s_Installed;
        static readonly string[] s_VitaWhitelist = { "Vignette", "RapidVignetteV2" };

        static bool IsVitaWhitelisted(string name)
        {
            for (int i = 0; i < s_VitaWhitelist.Length; i++)
                if (string.Equals(s_VitaWhitelist[i], name, StringComparison.Ordinal)) return true;
            return false;
        }

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            string target = null;
            try { target = Radical.Runtime.Target(); }
            catch { target = null; }
            bool isPc = string.Equals(target, "pc", StringComparison.OrdinalIgnoreCase);
            bool isVita = string.Equals(target, "vita", StringComparison.OrdinalIgnoreCase);
            // Default: full stack on PC, lightweight vignette-only on Vita, fail closed (off) if Target() throws or is unknown.
            bool on = isPc || isVita;
            string env = VitaPerf.ReadEnv("RUBINITE_POSTFX", "RADICAL_GAME_POSTFX");
            if (env == "0") on = false;
            else if (env == "1") on = true;
            string envOnly = VitaPerf.ReadEnv("RUBINITE_POSTFX_ONLY", "RADICAL_GAME_POSTFX_ONLY");
            PostFxEffects.logLocalFactor = !string.IsNullOrEmpty(envOnly);
            PostFxEffects.timing = VitaPerf.ReadEnv("RUBINITE_POSTFX_TIMING", "RADICAL_GAME_POSTFX_TIMING") == "1";
            PostFxEffects.test = VitaPerf.ReadEnv("RUBINITE_POSTFX_TEST", "RADICAL_GAME_POSTFX_TEST");
            string label = "off";
            if (on)
            {
                if (isPc)
                {
                    PostFxEffects.only = envOnly;
                    PostFxEffects.edgeEnabled = true;
                    PostFxEffects.dither = true;
                    PostFxEffects.skipEmpty = false;
                    PostFxEffects.quadVignette = false;
                    PostFxEffects.Register(new EdgeDetectionRobertsEffect());
                    PostFxX.Register();  // X-PostProcessing: RapidVignetteV2, ColorReplace, the glitches
                    label = string.IsNullOrEmpty(envOnly) ? "on" : "on (" + envOnly + ")";
                }
                else
                {
                    // Vita lightweight profile: register ONLY PPv2 Vignette + X-PostProcessing RapidVignetteV2,
                    // skipping expensive passes (Bloom, ColorGrading, Grain, LensDistortion, EdgeDetection, Glitches,
                    // dithering) and bypassing OnRenderImage whenever no vignette is active on the camera.
                    PostFxEffects.edgeEnabled = false;
                    PostFxEffects.dither = false;
                    PostFxEffects.skipEmpty = true;
                    string envQuad = VitaPerf.ReadEnv("RUBINITE_QUAD_VIGNETTE", "RADICAL_GAME_QUAD_VIGNETTE");
                    PostFxEffects.quadVignette = (envQuad != "0");
                    PostFxEffects.RegisterVitaBuiltins();
                    PostFxX.RegisterVignetteOnly();
                    if (string.IsNullOrEmpty(envOnly))
                    {
                        PostFxEffects.SetAllowed(s_VitaWhitelist, "Vignette,RapidVignetteV2");
                        label = "vignette-only (Vignette,RapidVignetteV2)";
                    }
                    else
                    {
                        // Intersect user RUBINITE_POSTFX_ONLY with the Vita whitelist so requesting an unported
                        // Uber effect (e.g. Bloom) cannot emit an uncompiled keyword variant (black screen).
                        var filtered = new List<string>();
                        string[] parts = envOnly.Split(',');
                        for (int i = 0; i < parts.Length; i++)
                        {
                            string n = parts[i].Trim();
                            if (n.Length == 0) continue;
                            if (IsVitaWhitelisted(n)) filtered.Add(n);
                            else Debug.LogWarning("RubCompat.PostFx: ignoring unsupported Vita effect '" + n + "' in RUBINITE_POSTFX_ONLY");
                        }
                        string joined = string.Join(",", filtered.ToArray());
                        PostFxEffects.SetAllowed(filtered, joined);
                        label = "vignette-only (" + (joined.Length > 0 ? joined : "none") + ")";
                    }
                }
                PostFxEffects.Enable();  // also catches up layers and volumes enabled before this ran
            }
            Debug.Log("RubCompat.PostFx: post-processing " + label);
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
