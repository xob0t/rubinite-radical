// Port replacement of Post Processing Stack v2: the camera's layer, which blends the volumes it sees and draws the
// effects this replacement supports with the game's own shaders. Not PPv2's renderer: no command buffers, temporal
// anti-aliasing, debug layers or bundles. Each frame it
//   - takes the enabled volumes on the camera's volumeLayer, by priority (lowest first): a global one at its weight,
//     a local one by PPv2 3.4's falloff (the closest point of its enabled colliders to the layer's volumeTrigger,
//     within blendDistance), skipped when the layer has no trigger or the volume no enabled collider;
//   - blends each supported effect's parameters over its defaults, as PPv2's volume manager does (overridden
//     parameters only, numbers and colours by weight, textures through Texture2DLerp, the rest switched);
//   - draws the stack's effects in one Uber pass with the game's Uber shader, as PPv2's builtin stack does: Lens
//     Distortion, Bloom (its pyramid drawn first with the Bloom shader), Vignette, Grain (a lookup baked with
//     GrainBaker) and ColorGrading (a strip LUT baked with Lut2DBaker when its parameters change); then the after-stack ones (registered by the port, PostFxEffects.Register), each a
//     full-screen triangle into a temporary target, as BlitFullscreenTriangle does;
//   - dithers in the last pass, as PPv2 always does: the Uber pass (it runs every frame, effects or none) or, after
//     after-stack effects, the game's FinalPass shader. The noise is +-1/255, so what it changes is how the camera's
//     HDR buffer (R11G11B10 in Rubinite's graphics tier, rounded toward zero) stores the result: about a level darker
//     from mid-grey up, and a white of 255 stored as 253 half the time.
// Off (PostFxEffects.enabled false, the default until the port turns it on for the PC): the layer adds no image
// effect to its camera and volumes don't register, so the camera renders as if there were no layer.
using System;
using System.Collections.Generic;
using UnityEngine;

namespace UnityEngine.Rendering.PostProcessing
{
    // Analytic screen-space vignette parameters rendered as a single camera quad on Vita
    // (avoiding a full-screen OnRenderImage temp RT + extra GXM scene pass):
    // - Kind == 1 (PPv2 Vignette Classic): multiplicative blend (Blend DstColor Zero) matching PPv2 Uber.
    // - Kind == 2 (X-PostProcessing RapidVignetteV2): alpha blend (Sprites/Default) matching lerp(color, dst, v).
    public struct QuadVignetteParams
    {
        // Kind: 1 = PPv2 Vignette (Classic), 2 = X-PostProcessing RapidVignetteV2.
        public int Kind;
        public Color Color;
        public Vector2 Center;
        // PPv2: A=intensity*3, B=smoothness*5, C=roundness, D=rounded(0/1).
        // RapidVignetteV2: A=intensity, B=sharpness.
        public float A;
        public float B;
        public float C;
        public float D;

        public bool SameAs(QuadVignetteParams o)
        {
            return Kind == o.Kind &&
                   Mathf.Abs(Color.r - o.Color.r) <= 1e-5f &&
                   Mathf.Abs(Color.g - o.Color.g) <= 1e-5f &&
                   Mathf.Abs(Color.b - o.Color.b) <= 1e-5f &&
                   Mathf.Abs(Center.x - o.Center.x) <= 1e-3f &&
                   Mathf.Abs(Center.y - o.Center.y) <= 1e-3f &&
                   Mathf.Abs(A - o.A) <= 1e-3f &&
                   Mathf.Abs(B - o.B) <= 1e-3f &&
                   Mathf.Abs(C - o.C) <= 1e-3f &&
                   Mathf.Abs(D - o.D) <= 1e-3f;
        }

        public bool HasLargeDeltaFrom(QuadVignetteParams o)
        {
            return Kind != o.Kind ||
                   Mathf.Abs(Color.r - o.Color.r) > 0.05f ||
                   Mathf.Abs(Color.g - o.Color.g) > 0.05f ||
                   Mathf.Abs(Color.b - o.Color.b) > 0.05f ||
                   Mathf.Abs(Center.x - o.Center.x) > 0.03f ||
                   Mathf.Abs(Center.y - o.Center.y) > 0.03f ||
                   Mathf.Abs(A - o.A) > 0.15f ||
                   Mathf.Abs(B - o.B) > 0.25f ||
                   Mathf.Abs(C - o.C) > 0.15f ||
                   Mathf.Abs(D - o.D) > 0.5f;
        }
    }

    // One effect the layer draws: its settings class, its parameters in a fixed order (for blending and copies), and
    // its pass.
    public abstract class PostFxEffect
    {
        public abstract Type SettingsType { get; }
        // Stack order: Uber effects 100, after-stack effects 200.
        public virtual int Order { get { return 200; } }
        public abstract PostProcessEffectSettings CreateSettings();
        public abstract ParameterOverride[] Parameters(PostProcessEffectSettings settings);
        // Whether the blended settings draw anything (PPv2's IsEnabledAndSupported).
        public abstract bool IsActive(PostProcessEffectSettings blended);
        // Draws src into dst through the effect (an after-stack effect).
        public abstract void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst);
        // Whether Render() handles direct-to-backbuffer (dst == null) Y-orientation itself on Vita.
        public virtual bool CanDrawDirectToBackbuffer { get { return false; } }
        // Whether this after-stack effect counts toward PostFxEffects.maxGlitchPasses on Vita.
        public virtual bool IsGlitch { get { return false; } }
        // Vita quad-overlay fast path: populates analytic vignette parameters so PostProcessLayer can draw
        // a single alpha-blended quad inside the camera's own scene instead of running OnRenderImage.
        public virtual bool TryGetQuadVignette(PostProcessEffectSettings blended, out QuadVignetteParams p)
        {
            p = default(QuadVignetteParams);
            return false;
        }
        // An effect of the Uber pass sets the shared Uber material up for the frame (keywords, parameters, the textures
        // it drew from src) instead of drawing.
        public virtual bool InUber { get { return false; } }
        internal virtual void SetupUber(PostProcessEffectSettings blended, Material uber, RenderTexture src) { }
        // Diagnostics (RUBINITE_POSTFX_TEST): settings the effect is drawn with when forced on, values a profile of
        // the game uses; null for an effect that can't be forced.
        public virtual PostProcessEffectSettings TestSettings() { return null; }

        internal ParameterOverride[] CachedParameters(PostProcessEffectSettings settings)
        {
            if (settings == null) return null;
            if (settings.m_CachedParams == null) settings.m_CachedParams = Parameters(settings);
            return settings.m_CachedParams;
        }

        internal string m_TypeName;
        internal string CachedTypeName()
        {
            if (m_TypeName == null) m_TypeName = SettingsType.Name;
            return m_TypeName;
        }

        internal PostProcessEffectSettings defaults, blended;
    }

    public static class PostFxEffects
    {
        // Off unless the port turns it on (fail closed) through Enable, which also catches up layers and volumes enabled
        // before it ran.
        public static bool enabled;
        // True when EdgeDetectionRoberts is registered (PC full stack and Vita lightweight profile) so PugPostProcessingEdgeValueChange runs.
        public static bool edgeEnabled;
        // Vita-only fast path: render analytic vignettes (Vignette Classic, RapidVignetteV2) as a single alpha-blended
        // SpriteRenderer quad on the camera instead of running OnRenderImage (eliminates own_src temp RT + extra GXM scenes).
        public static bool quadVignette;
        // Vita cap on simultaneous stacked Glitch* after-stack passes per frame (0 = unlimited).
        public static int maxGlitchPasses;

        // Turns post-processing on and runs the enable path of every layer and volume already enabled: those whose
        // OnEnable ran while it was off (before the port's start-up hook) would otherwise never draw or register.
        public static void Enable()
        {
            enabled = true;
            foreach (PostProcessLayer layer in UnityEngine.Object.FindObjectsByType<PostProcessLayer>(FindObjectsSortMode.None))
                if (layer.isActiveAndEnabled) layer.Attach();
            foreach (PostProcessVolume volume in UnityEngine.Object.FindObjectsByType<PostProcessVolume>(FindObjectsSortMode.None))
                if (volume.isActiveAndEnabled) volume.Register();
        }
        static string s_Only;
        static Dictionary<string, bool> s_OnlySet;
        static string s_Test;
        static Dictionary<string, bool> s_TestSet;
        internal static int s_FilterVersion;

        static Dictionary<string, bool> ParseNameSet(string csv)
        {
            if (csv == null) return null;
            var set = new Dictionary<string, bool>(StringComparer.Ordinal);
            string[] parts = csv.Split(',');
            for (int i = 0; i < parts.Length; i++)
            {
                string t = parts[i].Trim();
                if (t.Length > 0) set[t] = true;
            }
            return set;
        }

        // Diagnostics (set by the port from RUBINITE_POSTFX_ONLY): draw only the effects named here (settings class
        // names, comma-separated). Null: all. Parsed once into a Dictionary for zero-alloc per-frame Allowed() checks.
        public static string only
        {
            get { return s_Only; }
            set
            {
                s_Only = value;
                s_OnlySet = ParseNameSet(value);
                s_FilterVersion++;
            }
        }

        // Sets the allowed effect set directly (an empty set allows nothing; null allows all registered effects).
        public static void SetAllowed(IEnumerable<string> names, string label)
        {
            s_Only = label;
            if (names == null)
            {
                s_OnlySet = null;
            }
            else
            {
                s_OnlySet = new Dictionary<string, bool>(StringComparer.Ordinal);
                foreach (string n in names)
                    if (!string.IsNullOrEmpty(n)) s_OnlySet[n] = true;
            }
            s_FilterVersion++;
        }

        // True only when the user explicitly set RUBINITE_POSTFX_ONLY (gates LocalFactor diagnostic logs).
        public static bool logLocalFactor;
        // Whether the final pass runs PPv2 dithering (true on PC; false on Vita lightweight profile).
        public static bool dither = true;
        // When true (Vita lightweight profile), skip Uber when no Uber effect is active, disable PostProcessRender on
        // frames/cameras with no active effect (avoiding an extra full-screen RT + blit), and draw the last pass
        // directly into dst without a trailing Graphics.Blit.
        public static bool skipEmpty = false;
        // True only on Vita where our Cg fullscreen vertex shaders flip sampled V on negative _RenderViewportScaleFactor.
        public static bool vitaDirectFlip = false;
        // Diagnostics (RUBINITE_POSTFX_TIMING=1): the layers log their main-thread time every 500 frames.
        public static bool timing;
        // Diagnostics (set by the port from RUBINITE_POSTFX_TEST): effects (settings class names, comma-separated)
        // drawn on every camera with a layer, with game values (PostFxEffect.TestSettings), whatever the volumes say.
        public static string test
        {
            get { return s_Test; }
            set
            {
                s_Test = value;
                s_TestSet = ParseNameSet(value);
            }
        }

        internal static bool hasForced { get { return s_TestSet != null && s_TestSet.Count > 0; } }

        internal static bool Forced(string name)
        {
            return s_TestSet != null && s_TestSet.ContainsKey(name);
        }

        internal static bool Allowed(string name)
        {
            return s_OnlySet == null || s_OnlySet.ContainsKey(name);
        }

        internal static readonly List<PostFxEffect> list = new List<PostFxEffect>();
        static bool s_Builtins;

        public static void Register(PostFxEffect effect)
        {
            if (effect == null) return;
            for (int i = 0; i < list.Count; i++)
                if (list[i].SettingsType == effect.SettingsType) return;
            int at = list.Count;
            while (at > 0 && list[at - 1].Order > effect.Order) at--;
            list.Insert(at, effect);
            s_FilterVersion++;
        }

        // Vita lightweight profile: register only PPv2 Vignette (skipping LensDistortion, Bloom, Grain, ColorGrading).
        public static void RegisterVitaBuiltins()
        {
            if (s_Builtins) return;
            s_Builtins = true;
            Register(new VignetteEffect());
        }

        internal static void EnsureBuiltins()
        {
            if (s_Builtins) return;
            s_Builtins = true;
            Register(new LensDistortionEffect());
            Register(new BloomEffect());
            Register(new VignetteEffect());
            Register(new GrainEffect());
            Register(new ColorGradingEffect());
        }

        // A settings object's parameters: the built-in classes list theirs, a game's class answers through its
        // registered effect; null for a class neither knows.
        internal static ParameterOverride[] ParametersOf(PostProcessEffectSettings settings)
        {
            ParameterOverride[] own = settings.GetParameters();
            if (own != null) return own;
            Type type = settings.GetType();
            for (int i = 0; i < list.Count; i++)
                if (list[i].SettingsType == type) return list[i].CachedParameters(settings);
            return null;
        }

        // Lazy Shader.PropertyToID cache for per-frame PPv2 uniform binds (avoids repeated string-to-ID icalls).
        internal static class Ids
        {
            static bool s_Init;
            internal static int To;
            internal static int Interp;
            internal static int TargetColor;
            internal static int AutoExposureTex;
            internal static int UVTransform;
            internal static int DitheringTex;
            internal static int DitheringCoords;
            internal static int MainTex;
            internal static int MainTexTexelSize;
            internal static int RenderViewportScaleFactor;
            internal static int SampleScale;
            internal static int Threshold;
            internal static int Params;
            internal static int BloomTex;
            internal static int BloomDirtTileOffset;
            internal static int BloomSettings;
            internal static int BloomColor;
            internal static int BloomDirtTex;
            internal static int Lut2DParams;
            internal static int Lut2D;
            internal static int PostExposure;
            internal static int ColorBalance;
            internal static int ColorFilter;
            internal static int HueSatCon;
            internal static int ChannelMixerRed;
            internal static int ChannelMixerGreen;
            internal static int ChannelMixerBlue;
            internal static int Lift;
            internal static int InvGamma;
            internal static int Gain;
            internal static int Curves;
            internal static int CustomToneCurve;
            internal static int ToeSegmentA;
            internal static int ToeSegmentB;
            internal static int MidSegmentA;
            internal static int MidSegmentB;
            internal static int ShoSegmentA;
            internal static int ShoSegmentB;
            internal static int Brightness;
            internal static int Phase;
            internal static int NoiseParameters;
            internal static int GrainTex;
            internal static int GrainParams1;
            internal static int GrainParams2;
            internal static int DistortionCenterScale;
            internal static int DistortionAmount;
            internal static int VignetteColor;
            internal static int VignetteMode;
            internal static int VignetteCenter;
            internal static int VignetteSettings;
            internal static int VignetteMask;
            internal static int VignetteOpacity;

            internal static void Ensure()
            {
                if (s_Init) return;
                s_Init = true;
                To = Shader.PropertyToID("_To");
                Interp = Shader.PropertyToID("_Interp");
                TargetColor = Shader.PropertyToID("_TargetColor");
                AutoExposureTex = Shader.PropertyToID("_AutoExposureTex");
                UVTransform = Shader.PropertyToID("_UVTransform");
                DitheringTex = Shader.PropertyToID("_DitheringTex");
                DitheringCoords = Shader.PropertyToID("_Dithering_Coords");
                MainTex = Shader.PropertyToID("_MainTex");
                MainTexTexelSize = Shader.PropertyToID("_MainTex_TexelSize");
                RenderViewportScaleFactor = Shader.PropertyToID("_RenderViewportScaleFactor");
                SampleScale = Shader.PropertyToID("_SampleScale");
                Threshold = Shader.PropertyToID("_Threshold");
                Params = Shader.PropertyToID("_Params");
                BloomTex = Shader.PropertyToID("_BloomTex");
                BloomDirtTileOffset = Shader.PropertyToID("_Bloom_DirtTileOffset");
                BloomSettings = Shader.PropertyToID("_Bloom_Settings");
                BloomColor = Shader.PropertyToID("_Bloom_Color");
                BloomDirtTex = Shader.PropertyToID("_Bloom_DirtTex");
                Lut2DParams = Shader.PropertyToID("_Lut2D_Params");
                Lut2D = Shader.PropertyToID("_Lut2D");
                PostExposure = Shader.PropertyToID("_PostExposure");
                ColorBalance = Shader.PropertyToID("_ColorBalance");
                ColorFilter = Shader.PropertyToID("_ColorFilter");
                HueSatCon = Shader.PropertyToID("_HueSatCon");
                ChannelMixerRed = Shader.PropertyToID("_ChannelMixerRed");
                ChannelMixerGreen = Shader.PropertyToID("_ChannelMixerGreen");
                ChannelMixerBlue = Shader.PropertyToID("_ChannelMixerBlue");
                Lift = Shader.PropertyToID("_Lift");
                InvGamma = Shader.PropertyToID("_InvGamma");
                Gain = Shader.PropertyToID("_Gain");
                Curves = Shader.PropertyToID("_Curves");
                CustomToneCurve = Shader.PropertyToID("_CustomToneCurve");
                ToeSegmentA = Shader.PropertyToID("_ToeSegmentA");
                ToeSegmentB = Shader.PropertyToID("_ToeSegmentB");
                MidSegmentA = Shader.PropertyToID("_MidSegmentA");
                MidSegmentB = Shader.PropertyToID("_MidSegmentB");
                ShoSegmentA = Shader.PropertyToID("_ShoSegmentA");
                ShoSegmentB = Shader.PropertyToID("_ShoSegmentB");
                Brightness = Shader.PropertyToID("_Brightness");
                Phase = Shader.PropertyToID("_Phase");
                NoiseParameters = Shader.PropertyToID("_NoiseParameters");
                GrainTex = Shader.PropertyToID("_GrainTex");
                GrainParams1 = Shader.PropertyToID("_Grain_Params1");
                GrainParams2 = Shader.PropertyToID("_Grain_Params2");
                DistortionCenterScale = Shader.PropertyToID("_Distortion_CenterScale");
                DistortionAmount = Shader.PropertyToID("_Distortion_Amount");
                VignetteColor = Shader.PropertyToID("_Vignette_Color");
                VignetteMode = Shader.PropertyToID("_Vignette_Mode");
                VignetteCenter = Shader.PropertyToID("_Vignette_Center");
                VignetteSettings = Shader.PropertyToID("_Vignette_Settings");
                VignetteMask = Shader.PropertyToID("_Vignette_Mask");
                VignetteOpacity = Shader.PropertyToID("_Vignette_Opacity");
            }
        }

        // --- Texture blends (PPv2's TextureLerper): temporaries released when the frame's effects are drawn ---------

        static readonly List<RenderTexture> s_LerpTemps = new List<RenderTexture>();
        static Material s_Lerp;

        static bool LerpMaterial()
        {
            if (s_Lerp != null) return true;
            Shader shader = Shader.Find("Hidden/PostProcessing/Texture2DLerp");
            if (shader == null) return false;
            s_Lerp = new Material(shader);
            return true;
        }

        internal static Texture LerpTextures(Texture from, Texture to, float t)
        {
            if (from == to || t <= 0f) return from;
            if (t >= 1f) return to;
            if (!LerpMaterial()) return t < 0.5f ? from : to;
            RenderTexture rt = RenderTexture.GetTemporary(to.width, to.height, 0);
            s_LerpTemps.Add(rt);
            Ids.Ensure();
            s_Lerp.SetTexture(Ids.To, to);
            s_Lerp.SetFloat(Ids.Interp, t);
            BlitFullscreenTriangle(from, rt, s_Lerp, 0);
            return rt;
        }

        internal static Texture LerpToColor(Texture from, Color to, float t)
        {
            if (t < 1e-5f) return from;
            if (!LerpMaterial()) return from;
            RenderTexture rt = RenderTexture.GetTemporary(from.width, from.height, 0);
            s_LerpTemps.Add(rt);
            Ids.Ensure();
            s_Lerp.SetVector(Ids.TargetColor, new Vector4(to.r, to.g, to.b, to.a));
            s_Lerp.SetFloat(Ids.Interp, t);
            BlitFullscreenTriangle(from, rt, s_Lerp, 1);
            return rt;
        }

        // A temporary target for this frame's effects (texture blends, the bloom pyramid), released after they're drawn.
        internal static RenderTexture FrameTemporary(int width, int height, RenderTextureFormat format)
        {
            RenderTexture rt = RenderTexture.GetTemporary(width, height, 0, format);
            rt.filterMode = FilterMode.Bilinear;
            rt.wrapMode = TextureWrapMode.Clamp;
            s_LerpTemps.Add(rt);
            return rt;
        }

        internal static void ReleaseFrameTemporaries()
        {
            for (int i = 0; i < s_LerpTemps.Count; i++) RenderTexture.ReleaseTemporary(s_LerpTemps[i]);
            s_LerpTemps.Clear();
        }

        // --- The Uber pass ----------------------------------------------------------------------------------------

        static Material s_Uber;
        static Texture2D s_White;
        static readonly string[] s_UberKeywords = { "DISTORT", "BLOOM", "BLOOM_LOW", "VIGNETTE", "GRAIN", "COLOR_GRADING_HDR_2D",
                                                     "COLOR_GRADING_LDR_2D", "FINALPASS" };

        internal static Texture2D White
        {
            get
            {
                if (s_White == null)
                {
                    s_White = new Texture2D(1, 1, TextureFormat.RGBA32, false);
                    s_White.SetPixel(0, 0, Color.white);
                    s_White.Apply();
                }
                return s_White;
            }
        }

        // The game's Uber material, keywords cleared for a new frame: the effects of the pass turn theirs on.
        internal static Material Uber()
        {
            if (s_Uber == null)
            {
                Shader shader = Shader.Find("Hidden/PostProcessing/Uber");
                if (shader == null) return null;
                s_Uber = new Material(shader);
            }
            Ids.Ensure();
            for (int i = 0; i < s_UberKeywords.Length; i++) s_Uber.DisableKeyword(s_UberKeywords[i]);
            s_Uber.SetTexture(Ids.AutoExposureTex, White);
            // VertUVTransform's scale and offset: PPv2's default flip for an intermediate target (ApplyDefaultFlip).
            s_Uber.SetVector(Ids.UVTransform, SystemInfo.graphicsUVStartsAtTop ? new Vector4(1f, -1f, 0f, 1f) : new Vector4(1f, 1f, 0f, 0f));
            return s_Uber;
        }

        // --- Dithering (PPv2's Dithering) ---------------------------------------------------------------------------
        // PPv2 cycles through the 64 blue-noise textures of its resources. Those aren't loaded here (the layer's
        // m_Resources isn't read), so the noise is the replacement's own: one 64x64 Alpha8 texture of uniform values
        // from a fixed hash, which the game's shader shapes into the same triangular +-1/255 spread. Each render
        // takes two values for the offset from the dithering's own System.Random(1234), as the game's PPv2 does
        // (Dithering.m_Random): UnityEngine.Random is the game's, and drawing from it every frame would change every
        // random choice the game makes (a boss's attacks).
        static Texture2D s_Noise;
        static readonly System.Random s_DitherRandom = new System.Random(1234);

        static Texture2D Noise()
        {
            if (s_Noise != null) return s_Noise;
            const int size = 64;
            var pixels = new Color32[size * size];
            uint h = 0x9e3779b9u;
            for (int i = 0; i < pixels.Length; i++)
            {
                h ^= h << 13;
                h ^= h >> 17;
                h ^= h << 5;
                pixels[i] = new Color32(0, 0, 0, (byte)(h >> 24));
            }
            s_Noise = new Texture2D(size, size, TextureFormat.Alpha8, false);
            s_Noise.filterMode = FilterMode.Point;
            s_Noise.wrapMode = TextureWrapMode.Repeat;
            s_Noise.SetPixels32(pixels);
            s_Noise.Apply(false, true);
            return s_Noise;
        }

        // The last pass's dithering: FINALPASS and the noise, for a width x height target.
        internal static void SetupDithering(Material m, int width, int height)
        {
            Texture2D noise = Noise();
            float x = (float)s_DitherRandom.NextDouble();
            float y = (float)s_DitherRandom.NextDouble();
            Ids.Ensure();
            m.EnableKeyword("FINALPASS");
            m.SetTexture(Ids.DitheringTex, noise);
            m.SetVector(Ids.DitheringCoords, new Vector4((float)width / noise.width, (float)height / noise.height, x, y));
        }

        static Material s_FinalPass;

        // The game's FinalPass material (dithering after after-stack effects), or null.
        internal static Material FinalPass()
        {
            if (s_FinalPass == null)
            {
                Shader shader = Shader.Find("Hidden/PostProcessing/FinalPass");
                if (shader == null) return null;
                s_FinalPass = new Material(shader);
            }
            Ids.Ensure();
            s_FinalPass.SetVector(Ids.UVTransform, SystemInfo.graphicsUVStartsAtTop ? new Vector4(1f, -1f, 0f, 1f) : new Vector4(1f, 1f, 0f, 0f));
            return s_FinalPass;
        }

        static Mesh s_Triangle;

        // PPv2's BlitFullscreenTriangle: its shaders take clip-space positions from a triangle covering the screen.
        public static void BlitFullscreenTriangle(Texture src, RenderTexture dst, Material material, int pass)
        {
            BlitFullscreenTriangle(src, dst, material, pass, 1f);
        }

        public static void BlitFullscreenTriangle(Texture src, RenderTexture dst, Material material, int pass, float viewportScale)
        {
            if (s_Triangle == null)
            {
                s_Triangle = new Mesh();
                s_Triangle.vertices = new Vector3[] { new Vector3(-1f, -1f, 0f), new Vector3(-1f, 3f, 0f), new Vector3(3f, -1f, 0f) };
                s_Triangle.triangles = new int[] { 0, 1, 2 };
            }
            // PPv2 binds the source as the global _MainTex (its hidden shaders declare no properties) and sets the
            // viewport scale its vertex shaders multiply the UVs by.
            Ids.Ensure();
            material.SetTexture(Ids.MainTex, src);
            Shader.SetGlobalTexture(Ids.MainTex, src);
            Shader.SetGlobalFloat(Ids.RenderViewportScaleFactor, viewportScale);
            if (src != null)
            {
                Vector4 texel = new Vector4(1f / src.width, 1f / src.height, src.width, src.height);
                material.SetVector(Ids.MainTexTexelSize, texel);
                Shader.SetGlobalVector(Ids.MainTexTexelSize, texel);
            }
            RenderTexture previous = RenderTexture.active;
            RenderTexture.active = dst;
            if (material.SetPass(pass)) Graphics.DrawMeshNow(s_Triangle, Matrix4x4.identity);
            RenderTexture.active = previous;
            if (viewportScale != 1f) Shader.SetGlobalFloat(Ids.RenderViewportScaleFactor, 1f);
        }
    }

    public sealed class PostProcessLayer : MonoBehaviour
    {
        public Transform volumeTrigger;
        public LayerMask volumeLayer;
        // The shipped layer's other serialized fields (anti-aliasing, fog, debug, bundles) aren't read.

        static readonly List<PostProcessVolume> s_Volumes = new List<PostProcessVolume>();
        static readonly List<float> s_Weights = new List<float>();
        static readonly List<Collider> s_Colliders = new List<Collider>();
        static readonly List<RenderTexture> s_Temps = new List<RenderTexture>();
        static readonly List<PostFxEffect> s_After = new List<PostFxEffect>();
        static readonly List<PostProcessEffectSettings> s_AfterSettings = new List<PostProcessEffectSettings>();
        static PostProcessLayer s_LastBlendedLayer;

        PostProcessRender m_Render;
        Camera m_Cam;
        GameObject m_QuadGo;
        SpriteRenderer m_QuadSr;
        Texture2D m_QuadTex;
        Sprite m_QuadSprite;
        Material m_QuadAlphaMat;
        Material m_QuadMulMat;
        bool m_QuadMulMatTried;
        Color32[] m_QuadPixels;
        QuadVignetteParams m_QuadLast;
        QuadVignetteParams m_QuadPending;
        float m_QuadLastAspect = -1f;
        bool m_QuadHasBaked;
        bool m_QuadHasPending;
        int m_QuadLastBakeFrame = -100;
        string m_LastDrawn = "";
        int m_LastDrawnMask;
        int m_EvalFrame = -1;
        int m_QuadFrame = -1;
        int m_QuadMode; // 0 = none, 1 = quad replaced m_ActiveUber[0], 2 = quad replaced m_QuadAfterEffect
        PostFxEffect m_QuadAfterEffect;
        readonly List<PostFxEffect> m_ActiveUber = new List<PostFxEffect>(2);
        readonly List<PostProcessEffectSettings> m_ActiveUberSettings = new List<PostProcessEffectSettings>(2);
        readonly List<PostFxEffect> m_ActiveAfter = new List<PostFxEffect>(2);
        readonly List<PostProcessEffectSettings> m_ActiveAfterSettings = new List<PostProcessEffectSettings>(2);

        // The image effect is a component of its own, added only while on: a camera counts its image effects by
        // their OnRenderImage, and one that never draws would still cost a full-size target and a blit every frame.
        void OnEnable() { Attach(); }

        internal void Attach()
        {
            if (!PostFxEffects.enabled || m_Render != null) return;
            if (PostFxEffects.skipEmpty)
            {
                if (m_Cam == null) m_Cam = GetComponent<Camera>();
                // Offscreen mask cameras (e.g. Hall's stray PostProcessLayer on LightMaskCamera) never need post-processing.
                if (m_Cam != null && m_Cam.targetTexture != null) return;
            }
            m_Render = gameObject.AddComponent<PostProcessRender>();
            m_Render.layer = this;
            if (PostFxEffects.skipEmpty) m_Render.enabled = false;
        }

        void OnDisable()
        {
            if (m_Render != null) Destroy(m_Render);
            m_Render = null;
            DestroyQuadVignette();
            if (s_LastBlendedLayer == this) s_LastBlendedLayer = null;
        }

        void DestroyQuadVignette()
        {
            if (m_QuadGo != null) Destroy(m_QuadGo);
            if (m_QuadSprite != null) Destroy(m_QuadSprite);
            if (m_QuadTex != null) Destroy(m_QuadTex);
            if (m_QuadMulMat != null) Destroy(m_QuadMulMat);
            m_QuadGo = null;
            m_QuadSr = null;
            m_QuadSprite = null;
            m_QuadTex = null;
            m_QuadAlphaMat = null;
            m_QuadMulMat = null;
            m_QuadMulMatTried = false;
            m_QuadPixels = null;
            m_QuadRgba = null;
            m_QuadCols = null;
            m_QuadRows = null;
            m_QuadHasBaked = false;
            m_QuadHasPending = false;
            m_QuadLastBakeFrame = -100;
            m_QuadLastAspect = -1f;
            m_QuadMode = 0;
            m_QuadAfterEffect = null;
        }

        void HideQuadVignette()
        {
            if (m_QuadSr != null && m_QuadSr.enabled) m_QuadSr.enabled = false;
            m_QuadHasPending = false;
            m_QuadLastBakeFrame = -100;
            m_QuadMode = 0;
            m_QuadAfterEffect = null;
        }

        static int FirstSetLayer(int mask)
        {
            for (int i = 0; i < 32; i++)
                if ((mask & (1 << i)) != 0) return i;
            return 0;
        }

        static int TopSortingLayerId()
        {
            SortingLayer[] layers = SortingLayer.layers;
            if (layers != null && layers.Length > 0)
                return layers[layers.Length - 1].id;
            return 0;
        }

        Material EnsureQuadMulMaterial()
        {
            if (m_QuadMulMat != null) return m_QuadMulMat;
            if (m_QuadMulMatTried) return null;
            m_QuadMulMatTried = true;
            Shader shader = Shader.Find("AllIn1SpriteShader/AllIn1SpriteShader");
            if (shader == null) return null;
            // Single-pass Transparent sprite shader (no GrabPass, precompiled empty-keyword variant on Vita) with
            // dynamic _MySrcMode/_MyDstMode: Blend DstColor (2) Zero (0) computes dst.rgb * src.rgb identically on PC
            // D3D11 and PS Vita GXM, keeping black [0, 0, 0] borders black and matching PPv2 Uber's multiply vignette.
            m_QuadMulMat = new Material(shader);
            m_QuadMulMat.name = "RubVitaVignetteMulMat";
            m_QuadMulMat.hideFlags = HideFlags.HideAndDontSave;
            m_QuadMulMat.SetFloat("_MySrcMode", 2f);     // BlendMode.DstColor
            m_QuadMulMat.SetFloat("_MyDstMode", 0f);     // BlendMode.Zero
            m_QuadMulMat.SetFloat("_ZWrite", 0f);
            m_QuadMulMat.SetFloat("_CullingOption", 0f); // CullMode.Off
            m_QuadMulMat.SetFloat("_ColorMask", 14f);    // RGB only (preserve destination alpha)
            m_QuadMulMat.SetColor("_Color", Color.white);
            m_QuadMulMat.SetFloat("_Alpha", 1f);
            return m_QuadMulMat;
        }

        void EnsureQuadVignette(Camera cam)
        {
            if (m_QuadSr != null) return;
            const int W = 64;
            const int H = 36;
            m_QuadTex = new Texture2D(W, H, TextureFormat.RGBA32, false);
            m_QuadTex.wrapMode = TextureWrapMode.Clamp;
            m_QuadTex.filterMode = FilterMode.Bilinear;
            m_QuadTex.name = "RubVitaVignetteTex";
            m_QuadPixels = new Color32[W * H];
            // Unscaled sprite height = 1.0 world unit, width = W / H = 16 / 9.
            m_QuadSprite = Sprite.Create(m_QuadTex, new Rect(0f, 0f, W, H), new Vector2(0.5f, 0.5f), (float)H);
            m_QuadSprite.name = "RubVitaVignetteSprite";
            m_QuadGo = new GameObject("RubVitaVignetteQuad");
            m_QuadGo.layer = FirstSetLayer(cam.cullingMask);
            m_QuadGo.transform.SetParent(transform, false);
            m_QuadSr = m_QuadGo.AddComponent<SpriteRenderer>();
            m_QuadAlphaMat = m_QuadSr.sharedMaterial;
            m_QuadSr.sprite = m_QuadSprite;
            m_QuadSr.sortingLayerID = TopSortingLayerId();
            m_QuadSr.sortingOrder = 32700;
            m_QuadSr.color = Color.white;
            m_QuadSr.enabled = false;
        }

        byte[] m_QuadRgba;
        float[] m_QuadCols, m_QuadRows;

        void BakeQuadVignette(QuadVignetteParams p, float aspect)
        {
            const int W = 64;
            const int H = 36;
            if (m_QuadRgba == null)
            {
                m_QuadRgba = new byte[W * H * 4];
                m_QuadCols = new float[W];
                m_QuadRows = new float[H];
            }
            QuadVignetteBake.FillRgba(m_QuadRgba, W, H, p.Kind == 1 ? 1 : 2, p.Color.r, p.Color.g, p.Color.b,
                                      p.Center.x, p.Center.y, p.A, p.B, p.C, p.D, aspect, m_QuadCols, m_QuadRows);
            for (int i = 0, o = 0; i < W * H; i++, o += 4)
                m_QuadPixels[i] = new Color32(m_QuadRgba[o], m_QuadRgba[o + 1], m_QuadRgba[o + 2], m_QuadRgba[o + 3]);
            m_QuadTex.SetPixels32(m_QuadPixels);
            m_QuadTex.Apply(false, false);
            m_QuadLast = p;
            m_QuadLastAspect = aspect;
            m_QuadHasBaked = true;
        }

        // Offloads the leading analytic vignette (the sole active Uber Vignette, or the first AfterStack
        // RapidVignetteV2 when Uber is empty) onto a single camera quad (multiplicative for PPv2 Classic, alpha-blended
        // for RapidVignetteV2). Because the quad draws inside the camera's own scene pass before OnRenderImage runs, it
        // preserves exact Unity stack ordering even when after-stack effects (e.g. GlitchAnalogNoise in
        // MemorySceneGrayScale) also run, saving one full-screen GXM pass and temp RenderTexture per frame.
        bool TryUpdateQuadVignette(out int quadMode, out PostFxEffect quadAfterEffect)
        {
            quadMode = 0;
            quadAfterEffect = null;
            if (!PostFxEffects.quadVignette) return false;
            PostFxEffect eff = null;
            PostProcessEffectSettings set = null;
            int candidateMode = 0;
            if (m_ActiveUber.Count == 1)
            {
                eff = m_ActiveUber[0];
                set = m_ActiveUberSettings[0];
                candidateMode = 1;
            }
            else if (m_ActiveUber.Count == 0 && m_ActiveAfter.Count >= 1)
            {
                eff = m_ActiveAfter[0];
                set = m_ActiveAfterSettings[0];
                candidateMode = 2;
            }
            if (eff == null) return false;
            QuadVignetteParams qp;
            if (!eff.TryGetQuadVignette(set, out qp)) return false;
            if (m_Cam == null) m_Cam = GetComponent<Camera>();
            if (m_Cam == null || !m_Cam.orthographic || m_Cam.cullingMask == 0) return false;
            Material mulMat = null;
            if (qp.Kind == 1)
            {
                mulMat = EnsureQuadMulMaterial();
                if (mulMat == null) return false;
            }
            EnsureQuadVignette(m_Cam);
            Material targetMat = qp.Kind == 1 ? mulMat : m_QuadAlphaMat;
            if (m_QuadSr.sharedMaterial != targetMat) m_QuadSr.sharedMaterial = targetMat;
            float aspect = m_Cam.aspect;
            if (aspect <= 0.01f) aspect = 16f / 9f;
            bool aspectChanged = !m_QuadHasBaked || Mathf.Abs(aspect - m_QuadLastAspect) > 1e-3f;
            bool sameAsLast = m_QuadHasBaked && qp.SameAs(m_QuadLast);
            if (sameAsLast && !aspectChanged)
            {
                m_QuadHasPending = false;
            }
            else
            {
                bool largeDelta = !m_QuadHasBaked || aspectChanged || qp.HasLargeDeltaFrom(m_QuadLast);
                bool settled = m_QuadHasPending && qp.SameAs(m_QuadPending);
                int elapsed = Time.frameCount - m_QuadLastBakeFrame;
                if (QuadVignetteBake.ShouldBakeQuadVignette(m_QuadHasBaked, sameAsLast, aspectChanged, largeDelta, elapsed, settled))
                {
                    BakeQuadVignette(qp, aspect);
                    m_QuadLastBakeFrame = Time.frameCount;
                    m_QuadHasPending = false;
                }
                else
                {
                    m_QuadPending = qp;
                    m_QuadHasPending = true;
                }
            }
            float h = m_Cam.orthographicSize * 2.02f;
            float sx = (h * aspect) / (64f / 36f);
            Vector3 ps = transform.lossyScale;
            if (Mathf.Abs(ps.x) > 1e-4f) sx /= ps.x;
            float sy = h;
            if (Mathf.Abs(ps.y) > 1e-4f) sy /= ps.y;
            m_QuadGo.transform.localPosition = new Vector3(0f, 0f, m_Cam.nearClipPlane + 0.5f);
            m_QuadGo.transform.localRotation = Quaternion.identity;
            m_QuadGo.transform.localScale = new Vector3(sx, sy, 1f);
            if (!m_QuadSr.enabled) m_QuadSr.enabled = true;
            quadMode = candidateMode;
            quadAfterEffect = (candidateMode == 2) ? eff : null;
            return true;
        }

        // Vita lightweight evaluation: gathers only volumes with a relevant effect and blends active effects ONCE per
        // frame, caching results for Render() so neither GatherVolumes nor Blend runs twice in the same frame.
        bool EvaluateLightweight()
        {
            PostFxEffects.EnsureBuiltins();
            m_EvalFrame = Time.frameCount;
            m_ActiveUber.Clear();
            m_ActiveUberSettings.Clear();
            m_ActiveAfter.Clear();
            m_ActiveAfterSettings.Clear();
            GatherVolumes(true);
            if (s_Volumes.Count == 0 && !PostFxEffects.hasForced) return false;
            List<PostFxEffect> effects = PostFxEffects.list;
            int glitchCap = PostFxEffects.maxGlitchPasses;
            int glitchCount = 0;
            for (int i = 0; i < effects.Count; i++)
            {
                PostFxEffect effect = effects[i];
                if (!PostFxEffects.Allowed(effect.CachedTypeName())) continue;
                if (glitchCap > 0 && effect.IsGlitch && glitchCount >= glitchCap) continue;
                PostProcessEffectSettings blended = Blend(effect);
                if (blended == null || !effect.IsActive(blended)) continue;
                if (effect.InUber)
                {
                    m_ActiveUber.Add(effect);
                    m_ActiveUberSettings.Add(blended);
                }
                else
                {
                    if (effect.IsGlitch) glitchCount++;
                    m_ActiveAfter.Add(effect);
                    m_ActiveAfterSettings.Add(blended);
                }
            }
            if (m_ActiveUber.Count > 0 || m_ActiveAfter.Count > 0)
            {
                s_LastBlendedLayer = this;
                return true;
            }
            return false;
        }

        void LateUpdate()
        {
            if (!PostFxEffects.skipEmpty || m_Render == null) return;
            bool any = EvaluateLightweight();
            int quadMode;
            PostFxEffect quadAfterEffect;
            if (any && TryUpdateQuadVignette(out quadMode, out quadAfterEffect))
            {
                m_QuadFrame = Time.frameCount;
                m_QuadMode = quadMode;
                m_QuadAfterEffect = quadAfterEffect;
                bool needRender = quadMode == 1 ? (m_ActiveAfter.Count > 0) : (m_ActiveAfter.Count > 1);
                if (m_Render.enabled != needRender) m_Render.enabled = needRender;
                return;
            }
            HideQuadVignette();
            if (m_Render.enabled != any) m_Render.enabled = any;
        }

        internal void Render(RenderTexture src, RenderTexture dst)
        {
            if (PostFxEffects.skipEmpty)
            {
                // Lightweight path (Vita): reuse LateUpdate's single-pass evaluation when still valid, only run Uber
                // when an Uber effect is active and not already drawn by the vignette quad, never dither, and draw
                // directly into dst (zero redundant temp RT and zero trailing Graphics.Blit).
                if (m_EvalFrame != Time.frameCount || s_LastBlendedLayer != this)
                    EvaluateLightweight();
                int quadMode = (m_QuadFrame == Time.frameCount) ? m_QuadMode : 0;
                PostFxEffect quadAfter = (quadMode == 2) ? m_QuadAfterEffect : null;
                bool skipUber = (quadMode == 1);
                int skipAfterIdx = -1;
                if (quadAfter != null)
                {
                    for (int i = 0; i < m_ActiveAfter.Count; i++)
                    {
                        if (m_ActiveAfter[i] == quadAfter) { skipAfterIdx = i; break; }
                    }
                }
                int drawnMask = 0;
                if (quadMode != 0) drawnMask |= 1 << 30;
                bool uberActive = !skipUber && m_ActiveUber.Count > 0;
                Material uber = uberActive ? PostFxEffects.Uber() : null;
                if (uber != null)
                {
                    for (int i = 0; i < m_ActiveUber.Count; i++)
                    {
                        m_ActiveUber[i].SetupUber(m_ActiveUberSettings[i], uber, src);
                        int idx = PostFxEffects.list.IndexOf(m_ActiveUber[i]);
                        if (idx >= 0 && idx < 30) drawnMask |= 1 << idx;
                    }
                }
                else
                {
                    uberActive = false;
                }
                int remainingAfter = m_ActiveAfter.Count - (skipAfterIdx >= 0 ? 1 : 0);
                // On Vita, Main Camera's HDR src.format (B10G11R11_UFloatPack32) is unsupported for temporary RTs
                // and falls back to R8G8B8A8_UNorm with a warning on every GetTemporary; request ARGB32 directly.
                RenderTextureFormat tempFormat = PostFxEffects.vitaDirectFlip ? RenderTextureFormat.ARGB32 : src.format;
                Texture current = src;
                if (!uberActive && remainingAfter <= 0)
                {
                    Graphics.Blit(src, dst);
                }
                else
                {
                    if (uberActive)
                    {
                        if (remainingAfter <= 0)
                        {
                            // When writing directly to the backbuffer (dst == null), Radical's RenderTexture source
                            // has v=0 at the bottom while the backbuffer has clip y=+1 at the top, so disable the RT
                            // Y-flip (_UVTransform = (1, 1, 0, 0)).
                            if (dst == null)
                            {
                                PostFxEffects.Ids.Ensure();
                                uber.SetVector(PostFxEffects.Ids.UVTransform, new Vector4(1f, 1f, 0f, 0f));
                            }
                            PostFxEffects.BlitFullscreenTriangle(src, dst, uber, 0);
                            current = dst;
                        }
                        else
                        {
                            RenderTexture next = RenderTexture.GetTemporary(src.width, src.height, 0, tempFormat);
                            s_Temps.Add(next);
                            PostFxEffects.BlitFullscreenTriangle(src, next, uber, 0);
                            current = next;
                        }
                    }
                    bool needFinalBlit = false;
                    int drawnAfter = 0;
                    for (int i = 0; i < m_ActiveAfter.Count; i++)
                    {
                        if (i == skipAfterIdx) continue;
                        PostFxEffect after = m_ActiveAfter[i];
                        drawnAfter++;
                        int idx = PostFxEffects.list.IndexOf(after);
                        if (idx >= 0 && idx < 30) drawnMask |= 1 << idx;
                        bool last = (drawnAfter == remainingAfter);
                        bool directToDst = last && (dst != null || (after.CanDrawDirectToBackbuffer && PostFxEffects.vitaDirectFlip));
                        RenderTexture target = directToDst ? dst : RenderTexture.GetTemporary(src.width, src.height, 0, tempFormat);
                        if (!directToDst) s_Temps.Add(target);
                        after.Render(m_ActiveAfterSettings[i], current as RenderTexture, target);
                        current = target;
                        if (last && !directToDst) needFinalBlit = true;
                    }
                    if (needFinalBlit) Graphics.Blit(current, dst);
                }
                for (int i = 0; i < s_Temps.Count; i++) RenderTexture.ReleaseTemporary(s_Temps[i]);
                s_Temps.Clear();
                PostFxEffects.ReleaseFrameTemporaries();
                if (drawnMask != m_LastDrawnMask)
                {
                    m_LastDrawnMask = drawnMask;
                    string drawnNames = "";
                    for (int i = 0; i < m_ActiveUber.Count; i++)
                        drawnNames += (drawnNames.Length > 0 ? ", " : "") + m_ActiveUber[i].SettingsType.Name + (skipUber ? "(quad)" : "");
                    for (int i = 0; i < m_ActiveAfter.Count; i++)
                        drawnNames += (drawnNames.Length > 0 ? ", " : "") + m_ActiveAfter[i].SettingsType.Name + (i == skipAfterIdx ? "(quad)" : "");
                    string vols = "";
                    for (int i = 0; i < s_Volumes.Count; i++)
                        vols += (i > 0 ? ", " : "") + s_Volumes[i].name + " (" + s_Volumes[i].profileRef.name + ", " + s_Weights[i] + ")";
                    Debug.Log("PostProcessLayer on '" + name + "': " + (drawnNames.Length > 0 ? drawnNames : "nothing") + "; volumes: " + vols);
                }
                return;
            }
            PostFxEffects.EnsureBuiltins();
            GatherVolumes(false);
            LogUndrawn();
            Texture currentFull = src;
            string drawn = "";
            // The after-stack effects to draw: with any, the dithering moves from the Uber pass to a last FinalPass.
            s_After.Clear();
            s_AfterSettings.Clear();
            for (int i = 0; i < PostFxEffects.list.Count; i++)
            {
                PostFxEffect effect = PostFxEffects.list[i];
                if (effect.InUber || !PostFxEffects.Allowed(effect.SettingsType.Name)) continue;
                PostProcessEffectSettings blended = Blend(effect);
                if (blended == null || !effect.IsActive(blended)) continue;
                s_After.Add(effect);
                s_AfterSettings.Add(blended);
            }
            // The Uber pass, every frame as PPv2's: every active effect of it sets the one material up, then a single
            // draw.
            Material uberFull = PostFxEffects.Uber();
            if (uberFull != null)
            {
                for (int i = 0; i < PostFxEffects.list.Count; i++)
                {
                    PostFxEffect effect = PostFxEffects.list[i];
                    if (!effect.InUber || !PostFxEffects.Allowed(effect.SettingsType.Name)) continue;
                    PostProcessEffectSettings blended = Blend(effect);
                    if (blended == null || !effect.IsActive(blended)) continue;
                    drawn += (drawn.Length > 0 ? ", " : "") + effect.SettingsType.Name;
                    effect.SetupUber(blended, uberFull, src);
                }
                if (PostFxEffects.dither && s_After.Count == 0) PostFxEffects.SetupDithering(uberFull, src.width, src.height);
                RenderTexture next = RenderTexture.GetTemporary(src.width, src.height, 0, src.format);
                s_Temps.Add(next);
                PostFxEffects.BlitFullscreenTriangle(src, next, uberFull, 0);
                currentFull = next;
            }
            for (int i = 0; i < s_After.Count; i++)
            {
                drawn += (drawn.Length > 0 ? ", " : "") + s_After[i].SettingsType.Name;
                RenderTexture next = RenderTexture.GetTemporary(src.width, src.height, 0, src.format);
                s_Temps.Add(next);
                s_After[i].Render(s_AfterSettings[i], currentFull as RenderTexture, next);
                currentFull = next;
            }
            Material final = PostFxEffects.dither && s_After.Count > 0 ? PostFxEffects.FinalPass() : null;
            if (final != null)
            {
                PostFxEffects.SetupDithering(final, src.width, src.height);
                RenderTexture next = RenderTexture.GetTemporary(src.width, src.height, 0, src.format);
                s_Temps.Add(next);
                PostFxEffects.BlitFullscreenTriangle(currentFull, next, final, 0);
                currentFull = next;
            }
            Graphics.Blit(currentFull, dst);
            for (int i = 0; i < s_Temps.Count; i++) RenderTexture.ReleaseTemporary(s_Temps[i]);
            s_Temps.Clear();
            PostFxEffects.ReleaseFrameTemporaries();
            if (drawn != m_LastDrawn)  // a line when what this camera draws changes
            {
                m_LastDrawn = drawn;
                string vols = "";
                for (int i = 0; i < s_Volumes.Count; i++)
                    vols += (i > 0 ? ", " : "") + s_Volumes[i].name + " (" + s_Volumes[i].profileRef.name + ", " + s_Weights[i] + ")";
                Debug.Log("PostProcessLayer on '" + name + "': " + (drawn.Length > 0 ? drawn : "nothing") + "; volumes: " + vols);
            }
        }

        static readonly Dictionary<string, bool> s_Undrawn = new Dictionary<string, bool>();

        // A line, once per profile and class, for an active effect of a volume this camera sees that the replacement
        // doesn't draw (Depth of Field, the X-PostProcessing effects, ...).
        static void LogUndrawn()
        {
            for (int i = 0; i < s_Volumes.Count; i++)
            {
                PostProcessProfile profile = s_Volumes[i].profileRef;
                if (profile == null || profile.m_LoggedUndrawn || profile.settings == null) continue;
                profile.m_LoggedUndrawn = true;
                for (int j = 0; j < profile.settings.Count; j++)
                {
                    PostProcessEffectSettings fx = profile.settings[j];
                    if (fx == null || !fx.active || !fx.enabled.value) continue;
                    Type type = fx.GetType();
                    bool drawn = false;
                    for (int k = 0; k < PostFxEffects.list.Count && !drawn; k++) drawn = PostFxEffects.list[k].SettingsType == type;
                    if (drawn) continue;
                    string key = profile.name + "/" + type.FullName;
                    if (s_Undrawn.ContainsKey(key)) continue;
                    s_Undrawn[key] = true;
                    Debug.Log("PostFx: profile '" + profile.name + "' uses " + type.FullName + ", which the replacement doesn't draw");
                }
            }
        }

        void GatherVolumes(bool filterRelevant)
        {
            s_Volumes.Clear();
            s_Weights.Clear();
            int mask = volumeLayer.value;
            List<PostProcessVolume> active = PostProcessVolume.s_Active;
            for (int i = 0; i < active.Count; i++)
            {
                PostProcessVolume v = active[i];
                if (v == null || !v.enabled || v.weight <= 0f) continue;
                GameObject vgo = v.gameObject;
                if (!vgo.activeInHierarchy || (mask & (1 << vgo.layer)) == 0) continue;
                PostProcessProfile prof = v.profileRef;
                if (prof == null) continue;
                if (filterRelevant && !prof.HasRelevantEffect()) continue;
                float w = Mathf.Clamp01(v.weight);
                if (!v.isGlobal)
                {
                    float f = LocalFactor(v);
                    if (f <= 0f) continue;
                    w *= f;
                }
                int at = s_Volumes.Count;
                while (at > 0 && s_Volumes[at - 1].priority > v.priority) at--;
                s_Volumes.Insert(at, v);
                s_Weights.Insert(at, w);
            }
        }

        // PPv2 3.4 (PostProcessManager.UpdateSettings): a local volume counts only with a trigger to measure from, by
        // the distance from the trigger to the closest point of the volume's enabled colliders, halved as PPv2 halves
        // it (d = ((closest - trigger) / 2)^2): fully inside them, 1; d beyond blendDistance^2, 0; between,
        // 1 - d / blendDistance^2.
        float LocalFactor(PostProcessVolume v)
        {
            if (volumeTrigger == null) return 0f;
            Vector3 trigger = volumeTrigger.position;
            s_Colliders.Clear();
            v.GetComponents(s_Colliders);
            float closest = float.PositiveInfinity;
            for (int i = 0; i < s_Colliders.Count; i++)
            {
                Collider c = s_Colliders[i];
                if (c == null || !c.enabled) continue;
                float d = ((c.ClosestPoint(trigger) - trigger) * 0.5f).sqrMagnitude;
                if (d < closest) closest = d;
            }
            int found = s_Colliders.Count;
            s_Colliders.Clear();
            float blend = v.blendDistance * v.blendDistance;
            float factor = float.IsPositiveInfinity(closest) || closest > blend ? 0f : (blend > 0f ? 1f - closest / blend : 1f);
            if (PostFxEffects.logLocalFactor && v.m_LoggedFactor != (factor > 0f ? 1 : 0))  // diagnostics (RUBINITE_POSTFX_ONLY)
            {
                v.m_LoggedFactor = factor > 0f ? 1 : 0;
                Debug.Log("PostFx local volume '" + v.name + "': " + found + " collider(s), closest^2 " + closest + ", blend^2 " + blend +
                          ", trigger " + trigger + ", factor " + factor);
            }
            return factor;
        }

        static PostProcessEffectSettings Blend(PostFxEffect effect)
        {
            if (effect.defaults == null)
            {
                effect.defaults = effect.CreateSettings();
                effect.blended = effect.CreateSettings();
                if (effect.defaults == null || effect.blended == null) return null;
            }
            ParameterOverride[] target = effect.CachedParameters(effect.blended);
            ParameterOverride[] defaults = effect.CachedParameters(effect.defaults);
            for (int p = 0; p < target.Length; p++)
            {
                target[p].CopyFrom(defaults[p]);
                target[p].overrideState = false;
            }
            bool any = false;
            for (int i = 0; i < s_Volumes.Count; i++)
            {
                float t = s_Weights[i];
                List<PostProcessEffectSettings> settings = s_Volumes[i].profileRef.settings;
                if (settings == null) continue;
                for (int s = 0; s < settings.Count; s++)
                {
                    PostProcessEffectSettings source = settings[s];
                    if (source == null || !source.active || source.GetType() != effect.SettingsType) continue;
                    ParameterOverride[] from = effect.CachedParameters(source);
                    for (int p = 0; p < target.Length && p < from.Length; p++)
                    {
                        if (from[p] == null || !from[p].overrideState) continue;
                        target[p].BlendTo(from[p], t);
                        target[p].overrideState = true;
                    }
                    any = true;
                }
            }
            if (PostFxEffects.Forced(effect.SettingsType.Name))
            {
                PostProcessEffectSettings forced = effect.TestSettings();
                if (forced != null)
                {
                    ParameterOverride[] from = effect.CachedParameters(forced);
                    for (int p = 0; p < target.Length && p < from.Length; p++)
                        if (from[p] != null && from[p].overrideState) target[p].CopyFrom(from[p]);
                    any = true;
                }
            }
            return any ? effect.blended : null;
        }
    }

    // The layer's image effect while post-processing is on (see PostProcessLayer.OnEnable).
    public sealed class PostProcessRender : MonoBehaviour
    {
        internal PostProcessLayer layer;
        System.Diagnostics.Stopwatch m_Watch;
        double m_Ms, m_MaxMs;
        int m_Frames;

        void OnRenderImage(RenderTexture src, RenderTexture dst)
        {
            if (PostFxEffects.timing)
            {
                if (m_Watch == null) m_Watch = new System.Diagnostics.Stopwatch();
                m_Watch.Reset();
                m_Watch.Start();
            }
            if (layer != null && layer.isActiveAndEnabled) layer.Render(src, dst);
            else Graphics.Blit(src, dst);
            if (!PostFxEffects.timing) return;
            m_Watch.Stop();
            double ms = m_Watch.Elapsed.TotalMilliseconds;
            m_Ms += ms;
            if (ms > m_MaxMs) m_MaxMs = ms;
            if (++m_Frames < 500) return;
            Debug.Log("PostFx timing '" + name + "': " + (m_Ms / m_Frames).ToString("F3") + " ms a frame on average, " + m_MaxMs.ToString("F3") +
                      " ms at most, over " + m_Frames + " frames");
            m_Ms = m_MaxMs = 0;
            m_Frames = 0;
        }
    }

    // PPv2's Vignette: the Uber pass's VIGNETTE path.
    sealed class VignetteEffect : PostFxEffect
    {
        public override Type SettingsType { get { return typeof(Vignette); } }
        public override int Order { get { return 100; } }
        public override bool InUber { get { return true; } }

        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<Vignette>(); }

        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings) { return settings.GetParameters(); }

        public override bool IsActive(PostProcessEffectSettings blended)
        {
            Vignette v = (Vignette)blended;
            if (!v.enabled.value) return false;
            if (v.mode.value == VignetteMode.Classic) return v.intensity.value > 0f;
            return v.opacity.value > 0f && v.mask.value != null;
        }

        public override void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst) { }

        public override bool TryGetQuadVignette(PostProcessEffectSettings blended, out QuadVignetteParams p)
        {
            Vignette v = (Vignette)blended;
            if (v.mode.value != VignetteMode.Classic)
            {
                p = default(QuadVignetteParams);
                return false;
            }
            float roundness = (1f - v.roundness.value) * 6f + v.roundness.value;
            p = new QuadVignetteParams
            {
                Kind = 1,
                Color = v.color.value,
                Center = v.center.value,
                A = v.intensity.value * 3f,
                B = v.smoothness.value * 5f,
                C = roundness,
                D = v.rounded.value ? 1f : 0f,
            };
            return true;
        }

        internal override void SetupUber(PostProcessEffectSettings blended, Material uber, RenderTexture src)
        {
            Vignette v = (Vignette)blended;
            PostFxEffects.Ids.Ensure();
            uber.EnableKeyword("VIGNETTE");
            uber.SetColor(PostFxEffects.Ids.VignetteColor, v.color.value);
            if (v.mode.value == VignetteMode.Classic)
            {
                uber.SetFloat(PostFxEffects.Ids.VignetteMode, 0f);
                uber.SetVector(PostFxEffects.Ids.VignetteCenter, v.center.value);
                float roundness = (1f - v.roundness.value) * 6f + v.roundness.value;
                uber.SetVector(PostFxEffects.Ids.VignetteSettings, new Vector4(v.intensity.value * 3f, v.smoothness.value * 5f, roundness, v.rounded.value ? 1f : 0f));
            }
            else
            {
                uber.SetFloat(PostFxEffects.Ids.VignetteMode, 1f);
                uber.SetTexture(PostFxEffects.Ids.VignetteMask, v.mask.value);
                uber.SetFloat(PostFxEffects.Ids.VignetteOpacity, Mathf.Clamp01(v.opacity.value));
            }
        }
    }
}
