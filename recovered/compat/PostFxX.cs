// Rubinite's X-PostProcessing effects on the post-processing replacement: after-stack effects drawn with the game's own
// Hidden/X-PostProcessing shaders, their parameters set as the game's renderers set them (the renderers themselves stay
// rebased off PPv2 by the platform pass; their settings classes are kept, so profiles load them). PostFx.Install
// registers them while post-processing is on.
//   - RapidVignetteV2: PlagueRoot's opening and other vignettes (classic or coloured).
//   - ColorReplace: replaces a colour within a range.
//   - The glitches (memory and Mirra transitions): AnalogNoise, DigitalStripe, ImageBlock, ImageBlockV4, ScanLineJitter,
//     TileJitter. Their clocks run on Time.deltaTime and their noise on UnityEngine.Random, as the game's, so a run
//     under RADICAL_FIXED_DT draws them the same way each time.
using System;
using UnityEngine;
using UnityEngine.Rendering.PostProcessing;
using XPostProcessing;

namespace RubCompat
{
    abstract class XEffect<T> : PostFxEffect where T : PostProcessEffectSettings
    {
        readonly string m_ShaderName;
        Material m_Material;

        protected XEffect(string shader) { m_ShaderName = shader; }

        public override Type SettingsType { get { return typeof(T); } }
        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<T>(); }
        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings) { return Of((T)settings); }
        public override bool IsActive(PostProcessEffectSettings blended) { return blended.enabled.value && Active((T)blended); }

        // RUBINITE_POSTFX_TEST: the class's own defaults, every parameter overridden and the effect enabled.
        public override PostProcessEffectSettings TestSettings()
        {
            T s = ScriptableObject.CreateInstance<T>();
            foreach (ParameterOverride p in Of(s))
                if (p != null) p.overrideState = true;
            s.enabled.value = true;
            return s;
        }

        protected abstract ParameterOverride[] Of(T s);
        protected virtual bool Active(T s) { return true; }
        protected abstract int Setup(T s, Material m, RenderTexture src);  // the pass to draw
        protected virtual float ViewportScale(RenderTexture dst) { return 1f; }

        public override void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst)
        {
            if (m_Material == null)
            {
                Shader shader = Shader.Find(m_ShaderName);
                if (shader == null) return;
                m_Material = new Material(shader);
            }
            int pass = Setup((T)blended, m_Material, src);
            PostFxEffects.BlitFullscreenTriangle(src, dst, m_Material, pass, ViewportScale(dst));
        }

        protected static void Keyword(Material m, string keyword, bool on)
        {
            if (on) m.EnableKeyword(keyword);
            else m.DisableKeyword(keyword);
        }
    }

    // Base for Vita-ported X-PostProcessing effects whose Cg vertex shader flips sampled V on negative
    // _RenderViewportScaleFactor for direct-to-backbuffer draws (dst == null), eliminating an extra temp RT and blit.
    abstract class VitaDirectXEffect<T> : XEffect<T> where T : PostProcessEffectSettings
    {
        protected VitaDirectXEffect(string shader) : base(shader) { }
        public override bool CanDrawDirectToBackbuffer { get { return true; } }
        protected override float ViewportScale(RenderTexture dst)
        {
            return (dst == null && PostFxEffects.vitaDirectFlip) ? -1f : 1f;
        }
    }

    // Base for the 6 X-PostProcessing Glitch effects so PostProcessLayer can cap stacked glitch passes on Vita.
    // Parameter-based Active() guards apply only on the Vita lightweight profile (PostFxEffects.skipEmpty) so the
    // default PC profile preserves upstream UnityEngine.Random consumption and effect clocks even at zero intensity.
    abstract class VitaGlitchXEffect<T> : VitaDirectXEffect<T> where T : PostProcessEffectSettings
    {
        protected VitaGlitchXEffect(string shader) : base(shader) { }
        public override bool IsGlitch { get { return true; } }
        public override bool IsActive(PostProcessEffectSettings blended)
        {
            return blended.enabled.value && (!PostFxEffects.skipEmpty || Active((T)blended));
        }
    }

    sealed class RapidVignetteV2Effect : VitaDirectXEffect<RapidVignetteV2>
    {
        public RapidVignetteV2Effect() : base("Hidden/X-PostProcessing/RapidVignetteV2") { }

        protected override ParameterOverride[] Of(RapidVignetteV2 s)
        {
            return new ParameterOverride[] { s.enabled, s.vignetteType, s.vignetteIndensity, s.vignetteSharpness, s.vignetteCenter, s.vignetteColor, s.grident1 };
        }

        // Do not gate on vignetteIndensity > 0: rapid-vignette-v2-color.frag.cg still shades pixels when
        // vignetteIndensity == 0 with an off-center vignetteCenter and positive vignetteSharpness.
        protected override int Setup(RapidVignetteV2 s, Material m, RenderTexture src)
        {
            PostFxXIds.Ensure();
            m.SetFloat(PostFxXIds.VignetteIndensity, s.vignetteIndensity.value);
            m.SetFloat(PostFxXIds.VignetteSharpness, s.vignetteSharpness.value);
            m.SetVector(PostFxXIds.VignetteCenter, s.vignetteCenter.value);
            if (s.vignetteType.value == VignetteType.ColorMode) m.SetColor(PostFxXIds.VignetteColor, s.vignetteColor.value);
            return (int)s.vignetteType.value;
        }

        public override bool TryGetQuadVignette(PostProcessEffectSettings blended, out QuadVignetteParams p)
        {
            RapidVignetteV2 s = (RapidVignetteV2)blended;
            Color col = s.vignetteType.value == VignetteType.ColorMode ? s.vignetteColor.value : Color.black;
            p = new QuadVignetteParams
            {
                Kind = 2,
                Color = col,
                Center = s.vignetteCenter.value,
                A = s.vignetteIndensity.value,
                B = s.vignetteSharpness.value,
                C = 0f,
                D = 0f,
            };
            return true;
        }
    }

    sealed class ColorReplaceEffect : XEffect<ColorReplace>
    {
        public ColorReplaceEffect() : base("Hidden/X-PostProcessing/ColorReplace") { }

        protected override ParameterOverride[] Of(ColorReplace s)
        {
            return new ParameterOverride[] { s.enabled, s.FromColor, s.ToColor, s.Range, s.Fuzziness };
        }

        protected override int Setup(ColorReplace s, Material m, RenderTexture src)
        {
            PostFxXIds.Ensure();
            m.SetColor(PostFxXIds.FromColor, s.FromColor.value);
            m.SetColor(PostFxXIds.ToColor, s.ToColor.value);
            m.SetFloat(PostFxXIds.Range, s.Range.value);
            m.SetFloat(PostFxXIds.Fuzziness, s.Fuzziness.value);
            return 0;
        }
    }

    sealed class GlitchAnalogNoiseEffect : VitaGlitchXEffect<GlitchAnalogNoise>
    {
        float m_Time;

        public GlitchAnalogNoiseEffect() : base("Hidden/X-PostProcessing/Glitch/AnalogNoise") { }

        protected override ParameterOverride[] Of(GlitchAnalogNoise s)
        {
            return new ParameterOverride[] { s.enabled, s.NoiseSpeed, s.NoiseFading, s.LuminanceJitterThreshold };
        }

        protected override bool Active(GlitchAnalogNoise s)
        {
            if (s.NoiseFading.value <= 0f) return false;
            // On Vita, LuminanceJitterThreshold >= 1 disables luminance jitter, leaving only subtle film grain
            // (equivalent to PPv2 Grain, which Vita already skips). Skip it unless forced via ONLY/TEST so
            // grain-only memory profiles (e.g. MemorySceneGrayScale) avoid a full-screen OnRenderImage RT pass.
            if (PostFxEffects.skipEmpty && PostFx.SkipGrainOnlyAnalogNoise && s.LuminanceJitterThreshold.value >= 1f)
                return false;
            return true;
        }

        protected override int Setup(GlitchAnalogNoise s, Material m, RenderTexture src)
        {
            PostFxXIds.Ensure();
            m_Time += Time.deltaTime;
            if (m_Time > 100f) m_Time = 0f;
            m.SetVector(PostFxXIds.Params, new Vector4(s.NoiseSpeed.value, s.NoiseFading.value, s.LuminanceJitterThreshold.value, m_Time));
            return 0;
        }
    }

    sealed class GlitchDigitalStripeEffect : VitaGlitchXEffect<GlitchDigitalStripe>
    {
        const int VitaMaxNoiseWidth = 32;
        const int VitaMaxNoiseHeight = 64;

        Texture2D m_Noise;
        Color32[] m_Pixels;
        uint m_Rng = 0x6d2b79f5u;

        public GlitchDigitalStripeEffect() : base("Hidden/X-PostProcessing/Glitch/DigitalStripe") { }

        protected override ParameterOverride[] Of(GlitchDigitalStripe s)
        {
            return new ParameterOverride[] { s.enabled, s.intensity, s.frequncy, s.stripeLength, s.noiseTextureWidth, s.noiseTextureHeight,
                                             s.needStripColorAdjust, s.StripColorAdjustColor, s.StripColorAdjustIndensity };
        }

        protected override bool Active(GlitchDigitalStripe s) { return s.intensity.value > 0f; }

        static Color32 RandomColor()
        {
            return new Color32((byte)(UnityEngine.Random.value * 255f), (byte)(UnityEngine.Random.value * 255f),
                               (byte)(UnityEngine.Random.value * 255f), (byte)(UnityEngine.Random.value * 255f));
        }

        uint NextRand()
        {
            uint x = m_Rng;
            x ^= x << 13;
            x ^= x >> 17;
            x ^= x << 5;
            m_Rng = x;
            return x;
        }

        Color32 NextColor()
        {
            uint x = NextRand();
            return new Color32((byte)x, (byte)(x >> 8), (byte)(x >> 16), (byte)(x >> 24));
        }

        // A new strip pattern every `frequncy` frames: runs of one random colour, a new colour where a draw passes the
        // strip length. Preserves exact upstream UnityEngine.Random draws on PC (!skipEmpty) so PC visuals and
        // subsequent gameplay RNG state stay bit-identical; uses managed xorshift32 + 32x64 cap on Vita (skipEmpty).
        void UpdateNoise(int frequency, int width, int height, float stripLength)
        {
            if (frequency > 0 && Time.frameCount % frequency != 0 && m_Noise != null) return;
            width = Mathf.Max(1, width);
            height = Mathf.Max(1, height);
            bool vitaFast = PostFxEffects.skipEmpty;
            if (vitaFast)
            {
                if (width > VitaMaxNoiseWidth) width = VitaMaxNoiseWidth;
                if (height > VitaMaxNoiseHeight) height = VitaMaxNoiseHeight;
            }
            if (m_Noise == null || m_Noise.width != width || m_Noise.height != height)
            {
                if (m_Noise != null) UnityEngine.Object.Destroy(m_Noise);
                m_Noise = new Texture2D(width, height, TextureFormat.ARGB32, false);
                m_Noise.wrapMode = TextureWrapMode.Clamp;
                m_Noise.filterMode = FilterMode.Point;
                m_Pixels = new Color32[width * height];
            }
            if (vitaFast)
            {
                uint threshold = (uint)(Mathf.Clamp01(stripLength) * 4294967295.0);
                Color32 color = NextColor();
                for (int i = 0; i < m_Pixels.Length; i++)
                {
                    if (NextRand() > threshold) color = NextColor();
                    m_Pixels[i] = color;
                }
            }
            else
            {
                Color32 color = RandomColor();
                for (int i = 0; i < m_Pixels.Length; i++)
                {
                    if (UnityEngine.Random.value > stripLength) color = RandomColor();
                    m_Pixels[i] = color;
                }
            }
            m_Noise.SetPixels32(m_Pixels);
            m_Noise.Apply();
        }

        protected override int Setup(GlitchDigitalStripe s, Material m, RenderTexture src)
        {
            PostFxXIds.Ensure();
            UpdateNoise(s.frequncy.value, s.noiseTextureWidth.value, s.noiseTextureHeight.value, s.stripeLength.value);
            m.SetFloat(PostFxXIds.Indensity, s.intensity.value);
            if (m_Noise != null) m.SetTexture(PostFxXIds.NoiseTex, m_Noise);
            Keyword(m, "NEED_TRASH_FRAME", s.needStripColorAdjust.value);
            if (s.needStripColorAdjust.value)
            {
                m.SetColor(PostFxXIds.StripColorAdjustColor, s.StripColorAdjustColor.value);
                m.SetFloat(PostFxXIds.StripColorAdjustIndensity, s.StripColorAdjustIndensity.value);
            }
            return 0;
        }
    }

    sealed class GlitchImageBlockEffect : VitaGlitchXEffect<GlitchImageBlock>
    {
        float m_Time = 1f;

        public GlitchImageBlockEffect() : base("Hidden/X-PostProcessing/Glitch/ImageBlock") { }

        protected override ParameterOverride[] Of(GlitchImageBlock s)
        {
            return new ParameterOverride[] { s.enabled, s.Fade, s.Speed, s.Amount, s.BlockLayer1_U, s.BlockLayer1_V, s.BlockLayer2_U, s.BlockLayer2_V,
                                             s.BlockLayer1_Indensity, s.BlockLayer2_Indensity, s.RGBSplitIndensity, s.BlockVisualizeDebug };
        }

        protected override bool Active(GlitchImageBlock s) { return s.BlockVisualizeDebug.value || s.Fade.value > 0f; }

        protected override int Setup(GlitchImageBlock s, Material m, RenderTexture src)
        {
            PostFxXIds.Ensure();
            m_Time += Time.deltaTime;
            if (m_Time > 100f) m_Time = 0f;
            m.SetVector(PostFxXIds.Params, new Vector4(m_Time * s.Speed.value, s.Amount.value, s.Fade.value, 0f));
            m.SetVector(PostFxXIds.Params2, new Vector4(s.BlockLayer1_U.value, s.BlockLayer1_V.value, s.BlockLayer2_U.value, s.BlockLayer2_V.value));
            m.SetVector(PostFxXIds.Params3, new Vector4(s.RGBSplitIndensity.value, s.BlockLayer1_Indensity.value, s.BlockLayer2_Indensity.value, 0f));
            return s.BlockVisualizeDebug.value ? 1 : 0;
        }
    }

    sealed class GlitchImageBlockV4Effect : VitaGlitchXEffect<GlitchImageBlockV4>
    {
        public GlitchImageBlockV4Effect() : base("Hidden/X-PostProcessing/Glitch/ImageBlockV4") { }

        protected override ParameterOverride[] Of(GlitchImageBlockV4 s)
        {
            return new ParameterOverride[] { s.enabled, s.Speed, s.BlockSize, s.MaxRGBSplitX, s.MaxRGBSplitY };
        }

        protected override bool Active(GlitchImageBlockV4 s)
        {
            return s.Speed.value != 0f &&
                   (s.BlockSize.value > 0f || s.MaxRGBSplitX.value != 0f || s.MaxRGBSplitY.value != 0f);
        }

        protected override int Setup(GlitchImageBlockV4 s, Material m, RenderTexture src)
        {
            PostFxXIds.Ensure();
            m.SetVector(PostFxXIds.Params, new Vector4(s.Speed.value, s.BlockSize.value, s.MaxRGBSplitX.value, s.MaxRGBSplitY.value));
            return 0;
        }
    }

    sealed class GlitchScanLineJitterEffect : VitaGlitchXEffect<GlitchScanLineJitter>
    {
        public GlitchScanLineJitterEffect() : base("Hidden/X-PostProcessing/Glitch/ScanLineJitter") { }

        protected override ParameterOverride[] Of(GlitchScanLineJitter s)
        {
            return new ParameterOverride[] { s.enabled, s.JitterDirection, s.intervalType, s.frequency, s.JitterIndensity };
        }

        protected override bool Active(GlitchScanLineJitter s) { return s.JitterIndensity.value > 0f; }

        protected override int Setup(GlitchScanLineJitter s, Material m, RenderTexture src)
        {
            float frequency = s.frequency.value;
            if (s.intervalType.value == IntervalType.Random) frequency = UnityEngine.Random.Range(0f, s.frequency.value);
            Keyword(m, "USING_FREQUENCY_INFINITE", s.intervalType.value == IntervalType.Infinite);
            float amount = 0.005f + Mathf.Pow(s.JitterIndensity.value, 3f) * 0.1f;
            float threshold = Mathf.Clamp01(1f - s.JitterIndensity.value * 1.2f);
            PostFxXIds.Ensure();
            m.SetVector(PostFxXIds.Params, new Vector4(amount, threshold, frequency, 0f));
            return (int)s.JitterDirection.value;
        }
    }

    sealed class GlitchTileJitterEffect : VitaGlitchXEffect<GlitchTileJitter>
    {
        public GlitchTileJitterEffect() : base("Hidden/X-PostProcessing/Glitch/TileJitter") { }

        protected override ParameterOverride[] Of(GlitchTileJitter s)
        {
            return new ParameterOverride[] { s.enabled, s.jitterDirection, s.intervalType, s.frequency, s.splittingDirection, s.splittingNumber,
                                             s.amount, s.speed };
        }

        protected override bool Active(GlitchTileJitter s) { return s.amount.value != 0f; }

        protected override int Setup(GlitchTileJitter s, Material m, RenderTexture src)
        {
            float frequency = s.frequency.value;
            if (s.intervalType.value == IntervalType.Random) frequency = UnityEngine.Random.Range(0f, s.frequency.value);
            Keyword(m, "USING_FREQUENCY_INFINITE", s.intervalType.value == IntervalType.Infinite);
            Keyword(m, "JITTER_DIRECTION_HORIZONTAL", s.jitterDirection.value == Direction.Horizontal);
            PostFxXIds.Ensure();
            m.SetVector(PostFxXIds.Params, new Vector4(s.splittingNumber.value, s.amount.value, s.speed.value * 100f, frequency));
            return s.splittingDirection.value != Direction.Horizontal ? 1 : 0;
        }
    }

    static class PostFxXIds
    {
        static bool s_Init;
        internal static int VignetteIndensity;
        internal static int VignetteSharpness;
        internal static int VignetteCenter;
        internal static int VignetteColor;
        internal static int FromColor;
        internal static int ToColor;
        internal static int Range;
        internal static int Fuzziness;
        internal static int Params;
        internal static int Params2;
        internal static int Params3;
        internal static int Indensity;
        internal static int NoiseTex;
        internal static int StripColorAdjustColor;
        internal static int StripColorAdjustIndensity;

        internal static void Ensure()
        {
            if (s_Init) return;
            s_Init = true;
            VignetteIndensity = Shader.PropertyToID("_VignetteIndensity");
            VignetteSharpness = Shader.PropertyToID("_VignetteSharpness");
            VignetteCenter = Shader.PropertyToID("_VignetteCenter");
            VignetteColor = Shader.PropertyToID("_VignetteColor");
            FromColor = Shader.PropertyToID("_FromColor");
            ToColor = Shader.PropertyToID("_ToColor");
            Range = Shader.PropertyToID("_Range");
            Fuzziness = Shader.PropertyToID("_Fuzziness");
            Params = Shader.PropertyToID("_Params");
            Params2 = Shader.PropertyToID("_Params2");
            Params3 = Shader.PropertyToID("_Params3");
            Indensity = Shader.PropertyToID("_Indensity");
            NoiseTex = Shader.PropertyToID("_NoiseTex");
            StripColorAdjustColor = Shader.PropertyToID("_StripColorAdjustColor");
            StripColorAdjustIndensity = Shader.PropertyToID("_StripColorAdjustIndensity");
        }
    }

    static class PostFxX
    {
        internal static void Register()
        {
            PostFxEffects.Register(new RapidVignetteV2Effect());
            PostFxEffects.Register(new ColorReplaceEffect());
            PostFxEffects.Register(new GlitchAnalogNoiseEffect());
            PostFxEffects.Register(new GlitchDigitalStripeEffect());
            PostFxEffects.Register(new GlitchImageBlockEffect());
            PostFxEffects.Register(new GlitchImageBlockV4Effect());
            PostFxEffects.Register(new GlitchScanLineJitterEffect());
            PostFxEffects.Register(new GlitchTileJitterEffect());
        }

        internal static void RegisterVita()
        {
            PostFxEffects.Register(new RapidVignetteV2Effect());
            PostFxEffects.Register(new GlitchAnalogNoiseEffect());
            PostFxEffects.Register(new GlitchDigitalStripeEffect());
            PostFxEffects.Register(new GlitchImageBlockEffect());
            PostFxEffects.Register(new GlitchImageBlockV4Effect());
            PostFxEffects.Register(new GlitchScanLineJitterEffect());
            PostFxEffects.Register(new GlitchTileJitterEffect());
        }
    }
}
