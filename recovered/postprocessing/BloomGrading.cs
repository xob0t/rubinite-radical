// Port replacement of Post Processing Stack v2: Bloom and ColorGrading, two effects of the Uber pass (see
// PostProcessLayer.cs), drawn with the shaders the game ships (Hidden/PostProcessing/Bloom, Lut2DBaker, Uber). The
// parameters reach the shaders as PPv2 3.x computes them; the code is this port's own.
//   - Bloom: a pyramid of half-size targets, a prefilter (threshold, soft knee, clamp) into the first, downsamples to
//     the smallest, then tent or box upsamples back up, each adding its level; diffusion picks the depth. The Uber pass
//     adds the result by intensity and colour, and the dirt texture.
//   - ColorGrading: the HDR and LDR grading modes (LDR without a user LUT) bake a strip LUT with Lut2DBaker (PPv2's
//     path where compute shaders aren't used; the 3D compute path grades the same way), 33 nodes a side in HDR as
//     PPv2's 3D LUT that the real game uses, 32 in LDR, only when the blended parameters change; the
//     Uber pass looks the frame up in it. An external LUT isn't drawn (no scene of the game uses one).
using System;
using UnityEngine;

namespace UnityEngine.Rendering.PostProcessing
{
    sealed class BloomEffect : PostFxEffect
    {
        Material m_Material;
        readonly RenderTexture[] m_Down = new RenderTexture[16];
        readonly RenderTexture[] m_Up = new RenderTexture[16];

        public override Type SettingsType { get { return typeof(Bloom); } }
        public override int Order { get { return 90; } }
        public override bool InUber { get { return true; } }

        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<Bloom>(); }

        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings) { return settings.GetParameters(); }

        public override bool IsActive(PostProcessEffectSettings blended)
        {
            Bloom b = (Bloom)blended;
            return b.enabled.value && b.intensity.value > 0f;
        }

        public override void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst) { }

        internal override void SetupUber(PostProcessEffectSettings blended, Material uber, RenderTexture src)
        {
            if (m_Material == null)
            {
                Shader shader = Shader.Find("Hidden/PostProcessing/Bloom");
                if (shader == null) return;
                m_Material = new Material(shader);
            }
            Bloom b = (Bloom)blended;
            PostFxEffects.Ids.Ensure();
            m_Material.SetTexture(PostFxEffects.Ids.AutoExposureTex, PostFxEffects.White);

            // The pyramid: from half the source (an anamorphic ratio halves one side less), as deep as diffusion says.
            float ratio = Mathf.Clamp(b.anamorphicRatio.value, -1f, 1f);
            int width = Mathf.FloorToInt(src.width / (2f - (ratio < 0f ? -ratio : 0f)));
            int height = Mathf.FloorToInt(src.height / (2f - (ratio > 0f ? ratio : 0f)));
            float logSize = Mathf.Log(Mathf.Max(width, height), 2f) + Mathf.Min(b.diffusion.value, 10f) - 10f;
            int logFloor = Mathf.FloorToInt(logSize);
            int levels = Mathf.Clamp(logFloor, 1, 16);
            float sampleScale = 0.5f + logSize - logFloor;
            m_Material.SetFloat(PostFxEffects.Ids.SampleScale, sampleScale);

            // Threshold and soft knee in linear terms: (threshold, threshold - knee, 2 knee, 0.25 / knee).
            float threshold = Mathf.GammaToLinearSpace(b.threshold.value);
            float knee = threshold * b.softKnee.value + 1e-5f;
            m_Material.SetVector(PostFxEffects.Ids.Threshold, new Vector4(threshold, threshold - knee, knee * 2f, 0.25f / knee));
            m_Material.SetVector(PostFxEffects.Ids.Params, new Vector4(Mathf.GammaToLinearSpace(b.clamp.value), 0f, 0f, 0f));

            int quality = b.fastMode.value ? 1 : 0;  // the 4-tap passes instead of the 13-tap ones
            RenderTextureFormat format = src.format;
            Texture last = src;
            for (int i = 0; i < levels; i++)
            {
                m_Down[i] = PostFxEffects.FrameTemporary(width, height, format);
                m_Up[i] = PostFxEffects.FrameTemporary(width, height, format);
                PostFxEffects.BlitFullscreenTriangle(last, m_Down[i], m_Material, i == 0 ? quality : 2 + quality);
                last = m_Down[i];
                width = Mathf.Max(width / 2, 1);
                height = Mathf.Max(height / 2, 1);
            }
            Texture up = m_Down[levels - 1];
            for (int i = levels - 2; i >= 0; i--)
            {
                // Each level adds itself (_BloomTex) to the upsampled level below it.
                m_Material.SetTexture(PostFxEffects.Ids.BloomTex, m_Down[i]);
                Shader.SetGlobalTexture(PostFxEffects.Ids.BloomTex, m_Down[i]);
                PostFxEffects.BlitFullscreenTriangle(up, m_Up[i], m_Material, 4 + quality);
                up = m_Up[i];
            }

            // The Uber pass: (sample scale, intensity, dirt intensity, levels), the colour in linear terms, the dirt
            // texture fitted to the screen's aspect.
            float intensity = Mathf.Pow(2f, b.intensity.value / 10f) - 1f;
            Texture dirt = b.dirtTexture.value != null ? b.dirtTexture.value : Texture2D.blackTexture;
            float dirtAspect = (float)dirt.width / dirt.height;
            float screenAspect = (float)src.width / src.height;
            Vector4 tileOffset = new Vector4(1f, 1f, 0f, 0f);
            if (dirtAspect > screenAspect)
            {
                tileOffset.x = screenAspect / dirtAspect;
                tileOffset.z = (1f - tileOffset.x) * 0.5f;
            }
            else if (screenAspect > dirtAspect)
            {
                tileOffset.y = dirtAspect / screenAspect;
                tileOffset.w = (1f - tileOffset.y) * 0.5f;
            }
            uber.EnableKeyword(b.fastMode.value ? "BLOOM_LOW" : "BLOOM");
            uber.SetVector(PostFxEffects.Ids.BloomDirtTileOffset, tileOffset);
            uber.SetVector(PostFxEffects.Ids.BloomSettings, new Vector4(sampleScale, intensity, b.dirtIntensity.value, levels));
            uber.SetColor(PostFxEffects.Ids.BloomColor, b.color.value.linear);
            uber.SetTexture(PostFxEffects.Ids.BloomDirtTex, dirt);
            uber.SetTexture(PostFxEffects.Ids.BloomTex, up);
            Shader.SetGlobalTexture(PostFxEffects.Ids.BloomTex, up);
            for (int i = 0; i < levels; i++) m_Down[i] = m_Up[i] = null;
        }
    }

    sealed class ColorGradingEffect : PostFxEffect
    {
        // The LUT's nodes per side. HDR grading: 33, the node count of PPv2's 3D LUT (k_Lut3DSize), which the real game
        // bakes with its compute shader on the PC (RenderHDRPipeline3D); with the same nodes the strip's bilinear
        // lookup and slice blend give the 3D LUT's trilinear result, where 32 nodes sit elsewhere on the LogC curve
        // and interpolate up to a level of 255 differently per colour. LDR grading: 32, PPv2's strip (k_Lut2DSize).
        const int k_LutSizeHdr = 33, k_LutSizeLdr = 32;

        Material m_Baker;
        RenderTexture m_Lut;
        Texture2D m_Curves;
        readonly Color[] m_CurvePixels = new Color[256];
        int m_Signature;
        bool m_Baked;
        readonly HableCurveFit m_Hable = new HableCurveFit();

        public override Type SettingsType { get { return typeof(ColorGrading); } }
        public override int Order { get { return 110; } }
        public override bool InUber { get { return true; } }

        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<ColorGrading>(); }

        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings) { return settings.GetParameters(); }

        public override bool IsActive(PostProcessEffectSettings blended)
        {
            ColorGrading g = (ColorGrading)blended;
            return g.enabled.value && g.gradingMode.value != GradingMode.External;
        }

        public override void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst) { }

        internal override void SetupUber(PostProcessEffectSettings blended, Material uber, RenderTexture src)
        {
            ColorGrading g = (ColorGrading)blended;
            bool hdr = g.gradingMode.value == GradingMode.HighDefinitionRange;
            bool recreated = false;
            int size = hdr ? k_LutSizeHdr : k_LutSizeLdr;
            if (m_Lut == null || !m_Lut.IsCreated() || m_Lut.height != size)
            {
                if (m_Lut != null) UnityEngine.Object.Destroy(m_Lut);
                m_Lut = new RenderTexture(size * size, size, 0, RenderTextureFormat.ARGBHalf, RenderTextureReadWrite.Linear);
                m_Lut.name = "Color Grading Strip Lut";
                m_Lut.filterMode = FilterMode.Bilinear;
                m_Lut.wrapMode = TextureWrapMode.Clamp;
                m_Lut.Create();
                recreated = true;
            }
            int signature = Signature(g);
            if (recreated || !m_Baked || signature != m_Signature)
            {
                if (!Bake(g, hdr)) return;
                m_Signature = signature;
                m_Baked = true;
            }
            PostFxEffects.Ids.Ensure();
            uber.EnableKeyword(hdr ? "COLOR_GRADING_HDR_2D" : "COLOR_GRADING_LDR_2D");
            uber.SetVector(PostFxEffects.Ids.Lut2DParams, new Vector4(1f / m_Lut.width, 1f / m_Lut.height, m_Lut.height - 1f, 0f));
            uber.SetTexture(PostFxEffects.Ids.Lut2D, m_Lut);
            if (hdr) uber.SetFloat(PostFxEffects.Ids.PostExposure, Mathf.Pow(2f, g.postExposure.value));
        }

        // Bakes the strip LUT from the blended parameters with Lut2DBaker: its HDR pass, or the LDR pass from scratch.
        bool Bake(ColorGrading g, bool hdr)
        {
            if (m_Baker == null)
            {
                Shader shader = Shader.Find("Hidden/PostProcessing/Lut2DBaker");
                if (shader == null) return false;
                m_Baker = new Material(shader);
            }
            PostFxEffects.Ids.Ensure();
            Material m = m_Baker;
            m.DisableKeyword("TONEMAPPING_ACES");
            m.DisableKeyword("TONEMAPPING_NEUTRAL");
            m.DisableKeyword("TONEMAPPING_CUSTOM");
            float k = m_Lut.height;
            m.SetVector(PostFxEffects.Ids.Lut2DParams, new Vector4(k, 0.5f / (k * k), 0.5f / k, k / (k - 1f)));
            m.SetVector(PostFxEffects.Ids.ColorBalance, ColorBalance(g.temperature.value, g.tint.value));
            m.SetVector(PostFxEffects.Ids.ColorFilter, g.colorFilter.value);
            float hue = g.hueShift.value / 360f;          // -0.5..0.5
            float saturation = g.saturation.value / 100f + 1f;  // 0..2
            float contrast = g.contrast.value / 100f + 1f;      // 0..2
            m.SetVector(PostFxEffects.Ids.HueSatCon, new Vector4(hue, saturation, contrast, 0f));
            m.SetVector(PostFxEffects.Ids.ChannelMixerRed, new Vector4(g.mixerRedOutRedIn.value, g.mixerRedOutGreenIn.value, g.mixerRedOutBlueIn.value, 0f) / 100f);
            m.SetVector(PostFxEffects.Ids.ChannelMixerGreen, new Vector4(g.mixerGreenOutRedIn.value, g.mixerGreenOutGreenIn.value, g.mixerGreenOutBlueIn.value, 0f) / 100f);
            m.SetVector(PostFxEffects.Ids.ChannelMixerBlue, new Vector4(g.mixerBlueOutRedIn.value, g.mixerBlueOutGreenIn.value, g.mixerBlueOutBlueIn.value, 0f) / 100f);
            // Lift, gamma and gain: trackball colours to offsets around their luminance (scaled down in HDR, as PPv2).
            m.SetVector(PostFxEffects.Ids.Lift, Offset(g.lift.value * (hdr ? 0.2f : 1f), 0f));
            m.SetVector(PostFxEffects.Ids.InvGamma, InverseGamma(g.gamma.value * (hdr ? 0.8f : 1f)));
            m.SetVector(PostFxEffects.Ids.Gain, Offset(g.gain.value * (hdr ? 0.8f : 1f), 1f));
            m.SetTexture(PostFxEffects.Ids.Curves, Curves(g, hdr));
            if (hdr)
            {
                switch (g.tonemapper.value)
                {
                    case Tonemapper.Custom:
                        m.EnableKeyword("TONEMAPPING_CUSTOM");
                        m_Hable.Fit(g.toneCurveToeStrength.value, g.toneCurveToeLength.value, g.toneCurveShoulderStrength.value,
                                    g.toneCurveShoulderLength.value, g.toneCurveShoulderAngle.value, g.toneCurveGamma.value);
                        m.SetVector(PostFxEffects.Ids.CustomToneCurve, m_Hable.Curve);
                        m.SetVector(PostFxEffects.Ids.ToeSegmentA, m_Hable.SegmentA(0));
                        m.SetVector(PostFxEffects.Ids.ToeSegmentB, m_Hable.SegmentB(0));
                        m.SetVector(PostFxEffects.Ids.MidSegmentA, m_Hable.SegmentA(1));
                        m.SetVector(PostFxEffects.Ids.MidSegmentB, m_Hable.SegmentB(1));
                        m.SetVector(PostFxEffects.Ids.ShoSegmentA, m_Hable.SegmentA(2));
                        m.SetVector(PostFxEffects.Ids.ShoSegmentB, m_Hable.SegmentB(2));
                        break;
                    case Tonemapper.ACES: m.EnableKeyword("TONEMAPPING_ACES"); break;
                    case Tonemapper.Neutral: m.EnableKeyword("TONEMAPPING_NEUTRAL"); break;
                }
            }
            else
            {
                m.SetFloat(PostFxEffects.Ids.Brightness, (g.brightness.value + 100f) / 100f);
            }
            PostFxEffects.BlitFullscreenTriangle(null, m_Lut, m, hdr ? 2 : 0);
            return true;
        }

        // The white balance as LMS multipliers: temperature moves the white point along the daylight locus, tint off it.
        static Vector4 ColorBalance(float temperature, float tint)
        {
            float t1 = temperature / 60f;
            float t2 = tint / 60f;
            float x = 0.31271f - t1 * (t1 < 0f ? 0.1f : 0.05f);
            float y = 2.87f * x - 3f * x * x - 0.27509508f + t2 * 0.05f;  // the standard illuminant's y, plus the tint
            float X = x / y, Z = (1f - x - y) / y;  // CIE xyY at Y = 1, to XYZ, to LMS (CAT02)
            float L = 0.7328f * X + 0.4296f - 0.1624f * Z;
            float M = -0.7036f * X + 1.6975f + 0.0061f * Z;
            float S = 0.003f * X + 0.0136f + 0.9834f * Z;
            return new Vector4(0.949237f / L, 1.03542f / M, 1.08728f / S, 0f);
        }

        // A trackball colour as offsets from its luminance, plus base + its w (lift: base 0; gain: base 1).
        static Vector4 Offset(Vector4 c, float baseValue)
        {
            float lum = c.x * 0.2126f + c.y * 0.7152f + c.z * 0.0722f;
            float o = c.w + baseValue;
            return new Vector4(c.x - lum + o, c.y - lum + o, c.z - lum + o, 0f);
        }

        static Vector4 InverseGamma(Vector4 c)
        {
            Vector4 v = Offset(c, 1f);
            return new Vector4(1f / Mathf.Max(v.x, 1e-3f), 1f / Mathf.Max(v.y, 1e-3f), 1f / Mathf.Max(v.z, 1e-3f), 0f);
        }

        // The curves texture (128x2): row 0 hue vs hue, hue vs saturation, saturation vs saturation, luminance vs
        // saturation; row 1 (LDR) red, green, blue and master. A curve's samples are those the profile saved (PPv2's
        // cache), else its curve evaluated, else its neutral value.
        Texture2D Curves(ColorGrading g, bool hdr)
        {
            if (m_Curves == null)
            {
                m_Curves = new Texture2D(128, 2, TextureFormat.RGBAHalf, false, true);
                m_Curves.name = "Internal Curves Texture";
                m_Curves.wrapMode = TextureWrapMode.Clamp;
                m_Curves.filterMode = FilterMode.Bilinear;
            }
            for (int i = 0; i < 128; i++)
            {
                m_CurvePixels[i] = new Color(Sample(g.hueVsHueCurve.value, i, 0.5f), Sample(g.hueVsSatCurve.value, i, 0.5f),
                                             Sample(g.satVsSatCurve.value, i, 0.5f), Sample(g.lumVsSatCurve.value, i, 0.5f));
                float t = i / 128f;
                m_CurvePixels[i + 128] = hdr ? Color.clear
                                             : new Color(Sample(g.redCurve.value, i, t), Sample(g.greenCurve.value, i, t),
                                                         Sample(g.blueCurve.value, i, t), Sample(g.masterCurve.value, i, t));
            }
            m_Curves.SetPixels(m_CurvePixels);
            m_Curves.Apply(false, false);
            return m_Curves;
        }

        static float Sample(Spline s, int i, float neutral)
        {
            if (s == null) return neutral;
            if (s.cachedData != null && s.cachedData.Length >= 128) return s.cachedData[i];
            if (s.curve == null || s.curve.length == 0) return s.zeroValue;
            return s.curve.Evaluate(i / 128f);
        }

        // What the LUT depends on: rebaked only when this changes (PPv2's skipLutRegenWhenUnchanged).
        static int Signature(ColorGrading g)
        {
            ParameterOverride[] ps = g.GetParameters();
            int h = 17;
            for (int i = 0; i < ps.Length; i++)
            {
                FloatParameter f = ps[i] as FloatParameter;
                if (f != null) { h = h * 31 + f.value.GetHashCode(); continue; }
                ColorParameter c = ps[i] as ColorParameter;
                if (c != null) { h = h * 31 + c.value.GetHashCode(); continue; }
                Vector4Parameter v = ps[i] as Vector4Parameter;
                if (v != null) { h = h * 31 + v.value.GetHashCode(); continue; }
                SplineParameter s = ps[i] as SplineParameter;
                if (s != null) { h = h * 31 + (s.value != null ? s.value.GetHashCode() : 0); continue; }
            }
            h = h * 31 + (int)g.gradingMode.value;
            h = h * 31 + (int)g.tonemapper.value;
            return h;
        }
    }

    // The custom tonemapper's curve (John Hable's piecewise power curve, as PPv2 fits it): a toe and a shoulder power
    // segment around a linear middle, given as the shader's segment uniforms.
    sealed class HableCurveFit
    {
        struct Segment
        {
            public float offsetX, offsetY, scaleX, scaleY, lnA, B;

            public float Eval(float x)
            {
                float x0 = (x - offsetX) * scaleX;
                float y0 = x0 > 0f ? Mathf.Exp(lnA + B * Mathf.Log(x0)) : 0f;
                return y0 * scaleY + offsetY;
            }
        }

        readonly Segment[] m_Segments = new Segment[3];
        float m_InverseWhite, m_X0, m_X1;

        public Vector4 Curve { get { return new Vector4(m_InverseWhite, m_X0, m_X1, 0f); } }
        public Vector4 SegmentA(int i) { Segment s = m_Segments[i]; return new Vector4(s.offsetX, s.offsetY, s.scaleX, s.scaleY); }
        public Vector4 SegmentB(int i) { Segment s = m_Segments[i]; return new Vector4(s.lnA, s.B, 0f, 0f); }

        public void Fit(float toeStrength, float toeLength, float shoulderStrength, float shoulderLength, float shoulderAngle, float gamma)
        {
            toeLength = Mathf.Pow(Mathf.Clamp01(toeLength), 2.2f);
            toeStrength = Mathf.Clamp01(toeStrength);
            shoulderAngle = Mathf.Clamp01(shoulderAngle);
            shoulderStrength = Mathf.Clamp(shoulderStrength, 1e-5f, 0.99999f);
            shoulderLength = Mathf.Max(0f, shoulderLength);
            gamma = Mathf.Max(1e-5f, gamma);

            // The user's controls as the curve's direct parameters: the toe and shoulder joints and the white point.
            float x0 = toeLength * 0.5f;
            float y0 = (1f - toeStrength) * x0;
            float remaining = 1f - y0;
            float initialW = x0 + remaining;
            float y1Offset = (1f - shoulderStrength) * remaining;
            float x1 = x0 + y1Offset;
            float y1 = y0 + y1Offset;
            float W = initialW + (Mathf.Pow(2f, shoulderLength) - 1f);
            float overshootX = W * 2f * shoulderAngle * shoulderLength;
            float overshootY = 0.5f * shoulderAngle * shoulderLength;

            // Normalized by the white point.
            m_InverseWhite = 1f / W;
            x0 /= W;
            x1 /= W;
            overshootX /= W;

            // The linear middle (in gamma terms), then the toe and shoulder matching its slope at the joints.
            float dx = x1 - x0;
            float m = dx == 0f ? 1f : (y1 - y0) / dx;
            float b = y0 - x0 * m;
            m_Segments[1] = new Segment { offsetX = -b / m, offsetY = 0f, scaleX = 1f, scaleY = 1f, lnA = gamma * Mathf.Log(m), B = gamma };
            float toeM = gamma * m * Mathf.Pow(m * x0 + b, gamma - 1f);
            float shoulderM = gamma * m * Mathf.Pow(m * x1 + b, gamma - 1f);
            y0 = Mathf.Max(1e-5f, Mathf.Pow(y0, gamma));
            y1 = Mathf.Max(1e-5f, Mathf.Pow(y1, gamma));
            overshootY = Mathf.Pow(1f + overshootY, gamma) - 1f;
            m_X0 = x0;
            m_X1 = x1;

            float lnA, B;
            SolveAB(out lnA, out B, x0, y0, toeM);
            m_Segments[0] = new Segment { offsetX = 0f, offsetY = 0f, scaleX = 1f, scaleY = 1f, lnA = lnA, B = B };
            SolveAB(out lnA, out B, 1f + overshootX - x1, 1f + overshootY - y1, shoulderM);
            m_Segments[2] = new Segment { offsetX = 1f + overshootX, offsetY = 1f + overshootY, scaleX = -1f, scaleY = -1f, lnA = lnA, B = B };

            // Scaled so that white maps to 1.
            float invScale = 1f / m_Segments[2].Eval(1f);
            for (int i = 0; i < 3; i++)
            {
                m_Segments[i].offsetY *= invScale;
                m_Segments[i].scaleY *= invScale;
            }
        }

        static void SolveAB(out float lnA, out float B, float x0, float y0, float m)
        {
            B = m * x0 / y0;
            lnA = Mathf.Log(y0) - B * Mathf.Log(x0);
        }
    }
}
