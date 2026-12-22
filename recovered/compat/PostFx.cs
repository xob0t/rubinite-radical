// Rubinite's side of the post-processing replacement (recovered/postprocessing): which platforms draw it, and the
// game's own after-stack effects. PostFx.Install runs once at start (the RubiniteFixes pass calls it from
// ApplicationCore.Awake).
//   - On PC (Radical.Runtime.Target() "pc"): full stack (Bloom, ColorGrading, Vignette, Grain, LensDistortion,
//     EdgeDetectionRoberts, X-PostProcessing, dithering).
//   - On non-PC targets (PS Vita): lightweight profile (PPv2 Vignette via Radical's built-in
//     Hidden/PostProcessing/Uber Cg program + X-PostProcessing RapidVignetteV2 + EdgeDetectionRoberts + the 6
//     X-PostProcessing Glitch shaders), skipping expensive effects (Bloom, ColorGrading, Grain, LensDistortion,
//     ColorReplace, dithering) and disabling OnRenderImage on frames/cameras with no active effect (skipEmpty = true).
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
        internal static bool SkipGrainOnlyAnalogNoise;
        static readonly string[] s_VitaWhitelist =
        {
            "Vignette",
            "RapidVignetteV2",
            "EdgeDetectionRoberts",
            "GlitchAnalogNoise",
            "GlitchDigitalStripe",
            "GlitchImageBlock",
            "GlitchImageBlockV4",
            "GlitchScanLineJitter",
            "GlitchTileJitter",
        };

        static bool IsVitaWhitelisted(string name)
        {
            for (int i = 0; i < s_VitaWhitelist.Length; i++)
                if (string.Equals(s_VitaWhitelist[i], name, StringComparison.Ordinal)) return true;
            return false;
        }

        // Vita splits EdgeDetectionRoberts across pass 0 (fast 2-tap for edgeWidth <= 1) and pass 1 (exact 4-tap
        // Roberts cross for edgeWidth > 1, e.g. MirraShadowEvent_Corridor3_Blink_3 3.08). PC always uses shipped DXBC pass 0.
        public static int SelectEdgeDetectionRobertsPass(float edgeWidth, bool vitaSplitPass)
        {
            return (vitaSplitPass && edgeWidth > 1.0f) ? 1 : 0;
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
            // Default: full stack on PC, lightweight Vita profile on Vita, fail closed (off) if Target() throws or is unknown.
            bool on = isPc || isVita;
            string env = VitaPerf.ReadEnv("RUBINITE_POSTFX", "RADICAL_GAME_POSTFX");
            bool forceVitaProfile = string.Equals(env, "vita", StringComparison.OrdinalIgnoreCase);
            if (env == "0") on = false;
            else if (env == "1" || forceVitaProfile) on = true;
            string envOnly = VitaPerf.ReadEnv("RUBINITE_POSTFX_ONLY", "RADICAL_GAME_POSTFX_ONLY");
            PostFxEffects.logLocalFactor = !string.IsNullOrEmpty(envOnly);
            PostFxEffects.timing = VitaPerf.ReadEnv("RUBINITE_POSTFX_TIMING", "RADICAL_GAME_POSTFX_TIMING") == "1";
            PostFxEffects.test = VitaPerf.ReadEnv("RUBINITE_POSTFX_TEST", "RADICAL_GAME_POSTFX_TEST");
            string label = "off";
            if (on)
            {
                if (isPc && !forceVitaProfile)
                {
                    PostFxEffects.only = envOnly;
                    PostFxEffects.edgeEnabled = true;
                    PostFxEffects.dither = true;
                    PostFxEffects.skipEmpty = false;
                    PostFxEffects.vitaDirectFlip = false;
                    PostFxEffects.quadVignette = false;
                    PostFxEffects.maxGlitchPasses = 0;
                    SkipGrainOnlyAnalogNoise = false;
                    PostFxEffects.Register(new EdgeDetectionRobertsEffect());
                    PostFxX.Register();  // X-PostProcessing: RapidVignetteV2, ColorReplace, the glitches
                    label = string.IsNullOrEmpty(envOnly) ? "on" : "on (" + envOnly + ")";
                }
                else
                {
                    // Vita lightweight profile: register PPv2 Vignette + EdgeDetectionRoberts + X-PostProcessing
                    // RapidVignetteV2 and the 6 Glitch effects, skipping expensive passes (Bloom, ColorGrading, Grain,
                    // LensDistortion, ColorReplace, dithering) and bypassing OnRenderImage whenever no effect is active.
                    PostFxEffects.edgeEnabled = true;
                    PostFxEffects.dither = false;
                    PostFxEffects.skipEmpty = true;
                    PostFxEffects.vitaDirectFlip = isVita;
                    string envQuad = VitaPerf.ReadEnv("RUBINITE_QUAD_VIGNETTE", "RADICAL_GAME_QUAD_VIGNETTE");
                    PostFxEffects.quadVignette = (envQuad != "0");
                    int maxGlitch = (string.IsNullOrEmpty(envOnly) && string.IsNullOrEmpty(PostFxEffects.test)) ? 2 : 0;
                    SkipGrainOnlyAnalogNoise = string.IsNullOrEmpty(envOnly) && string.IsNullOrEmpty(PostFxEffects.test);
                    string envMaxGlitch = VitaPerf.ReadEnv("RUBINITE_MAX_GLITCH_PASSES", "RADICAL_GAME_MAX_GLITCH_PASSES");
                    int parsedMax;
                    if (!string.IsNullOrEmpty(envMaxGlitch) && int.TryParse(envMaxGlitch, out parsedMax) && parsedMax >= 0)
                        maxGlitch = parsedMax;
                    PostFxEffects.maxGlitchPasses = maxGlitch;
                    PostFxEffects.RegisterVitaBuiltins();
                    PostFxEffects.Register(new EdgeDetectionRobertsEffect());
                    PostFxX.RegisterVita();
                    if (string.IsNullOrEmpty(envOnly))
                    {
                        string defaultJoined = string.Join(",", s_VitaWhitelist);
                        PostFxEffects.SetAllowed(s_VitaWhitelist, defaultJoined);
                        label = "vita (" + defaultJoined + ")";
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
                        label = "vita (" + (joined.Length > 0 ? joined : "none") + ")";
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
        static bool s_IdsInit;
        static int s_IdParams;
        static int s_IdEdgeColor;
        static int s_IdBackgroundColor;
        static int s_IdMaskTex;
        static int s_IdThreshold1;
        static int s_IdThreshold2;
        static int s_IdIntensity1;
        static int s_IdIntensity2;
        static int s_IdFocusEdgeSkip;
        static int s_IdFocusAimShare;
        static int s_IdFocusSkipAimLut;

        static void EnsureIds()
        {
            if (s_IdsInit) return;
            s_IdsInit = true;
            s_IdParams = Shader.PropertyToID("_Params");
            s_IdEdgeColor = Shader.PropertyToID("_EdgeColor");
            s_IdBackgroundColor = Shader.PropertyToID("_BackgroundColor");
            s_IdMaskTex = Shader.PropertyToID("_MaskTex");
            s_IdThreshold1 = Shader.PropertyToID("_Threshold1");
            s_IdThreshold2 = Shader.PropertyToID("_Threshold2");
            s_IdIntensity1 = Shader.PropertyToID("_Intensity1");
            s_IdIntensity2 = Shader.PropertyToID("_Intensity2");
            s_IdFocusEdgeSkip = Shader.PropertyToID("_FocusEdgeSkipOutsideMask");
            s_IdFocusAimShare = Shader.PropertyToID("_FocusAimShareMask");
            s_IdFocusSkipAimLut = Shader.PropertyToID("_FocusSkipAimLutOutsideMask");
        }

        public EdgeDetectionRobertsEffect()
        {
            Prewarm();
        }

        internal void Prewarm()
        {
            if (m_Material != null) return;
            try
            {
                Shader shader = Shader.Find("Hidden/Pug-PostProcessing/EdgeDetectionRoberts");
                if (shader != null)
                {
                    m_Material = new Material(shader);
                    m_Material.hideFlags = HideFlags.HideAndDontSave;
                }
            }
            catch
            {
                // Keep lazy creation in Render() as fallback if called before shaders are ready.
            }
        }

        public override Type SettingsType { get { return typeof(EdgeDetectionRoberts); } }

        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<EdgeDetectionRoberts>(); }

        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings)
        {
            EdgeDetectionRoberts e = (EdgeDetectionRoberts)settings;
            return new ParameterOverride[] { e.enabled, e.edgeWidth, e.edgeColor, e.backgroundFade, e.backgroundColor, e.maskTexture,
                                             e.threshold1, e.threshold2, e.intensity1, e.intensity2 };
        }

        public override bool CanDrawDirectToBackbuffer { get { return true; } }

        // Negative _RenderViewportScaleFactor tells postfx-fullscreen.vert.cg to flip sampled V for direct-to-
        // backbuffer draws on Vita (dst == null), eliminating an extra full-screen temp RT and trailing Graphics.Blit.
        static float ViewportScale(RenderTexture dst)
        {
            return (dst == null && PostFxEffects.vitaDirectFlip) ? -1f : 1f;
        }

        public override bool IsActive(PostProcessEffectSettings blended)
        {
            EdgeDetectionRoberts e = (EdgeDetectionRoberts)blended;
            return e.enabled.value &&
                   (e.edgeWidth.value > 0f || e.backgroundFade.value > 0f ||
                    e.threshold1.value < 0f || e.threshold2.value < 0f);
        }

        public override void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst)
        {
            if (m_Material == null)
            {
                Shader shader = Shader.Find("Hidden/Pug-PostProcessing/EdgeDetectionRoberts");
                if (shader == null) return;
                m_Material = new Material(shader);
            }
            EnsureIds();
            EdgeDetectionRoberts e = (EdgeDetectionRoberts)blended;
            m_Material.SetVector(s_IdParams, new Vector4(e.edgeWidth.value, e.backgroundFade.value, 0f, 0f));
            m_Material.SetColor(s_IdEdgeColor, e.edgeColor.value);
            m_Material.SetColor(s_IdBackgroundColor, e.backgroundColor.value);
            m_Material.SetTexture(s_IdMaskTex, e.maskTexture.value != null ? e.maskTexture.value : Texture2D.whiteTexture);
            m_Material.SetFloat(s_IdThreshold1, e.threshold1.value);
            m_Material.SetFloat(s_IdThreshold2, e.threshold2.value);
            m_Material.SetFloat(s_IdIntensity1, e.intensity1.value);
            m_Material.SetFloat(s_IdIntensity2, e.intensity2.value);
            m_Material.SetFloat(s_IdFocusEdgeSkip, 0f);
            m_Material.SetFloat(s_IdFocusAimShare, 0f);
            m_Material.SetFloat(s_IdFocusSkipAimLut, 0f);
            int pass = PostFx.SelectEdgeDetectionRobertsPass(e.edgeWidth.value, PostFxEffects.vitaDirectFlip);
            PostFxEffects.BlitFullscreenTriangle(src, dst, m_Material, pass, ViewportScale(dst));
        }
    }
}
