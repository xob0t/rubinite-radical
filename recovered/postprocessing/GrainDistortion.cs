// Port replacement of Post Processing Stack v2: Grain and Lens Distortion, two more effects of the Uber pass (see
// PostProcessLayer.cs), with the shaders the game ships (Hidden/PostProcessing/GrainBaker, Uber). The parameters reach
// the shaders as PPv2 3.x computes them; the code is this port's own.
//   - Grain: a 128x128 noise lookup baked every frame with GrainBaker (mono or coloured), tiled over the screen by
//     size, its offset stepping through a Halton (2, 3) sequence. Its phase comes from the frame count, not the wall
//     clock, so a run under RADICAL_FIXED_DT draws the same grain frame for frame.
//   - Lens Distortion: the Uber pass's DISTORT path (intensity, the X and Y multipliers, centre, scale).
using System;
using UnityEngine;

namespace UnityEngine.Rendering.PostProcessing
{
    sealed class GrainEffect : PostFxEffect
    {
        const int k_Size = 128;
        const int k_Samples = 1024;

        Material m_Baker;
        RenderTexture m_Lookup;

        public override Type SettingsType { get { return typeof(Grain); } }
        public override int Order { get { return 105; } }
        public override bool InUber { get { return true; } }

        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<Grain>(); }

        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings) { return settings.GetParameters(); }

        public override bool IsActive(PostProcessEffectSettings blended)
        {
            Grain g = (Grain)blended;
            return g.enabled.value && g.intensity.value > 0f;
        }

        public override void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst) { }

        // WitchRoom's SecretRoom_PostProfile.
        public override PostProcessEffectSettings TestSettings()
        {
            Grain g = ScriptableObject.CreateInstance<Grain>();
            g.enabled.Override(true);
            g.colored.Override(true);
            g.intensity.Override(0.652f);
            g.size.Override(1.5f);
            g.lumContrib.Override(0.635f);
            return g;
        }

        static float Halton(int index, int radix)
        {
            float result = 0f, fraction = 1f / radix;
            while (index > 0)
            {
                result += (index % radix) * fraction;
                index /= radix;
                fraction /= radix;
            }
            return result;
        }

        internal override void SetupUber(PostProcessEffectSettings blended, Material uber, RenderTexture src)
        {
            if (m_Baker == null)
            {
                Shader shader = Shader.Find("Hidden/PostProcessing/GrainBaker");
                if (shader == null) return;
                m_Baker = new Material(shader);
            }
            if (m_Lookup == null || !m_Lookup.IsCreated())
            {
                if (m_Lookup != null) UnityEngine.Object.Destroy(m_Lookup);
                m_Lookup = new RenderTexture(k_Size, k_Size, 0, RenderTextureFormat.ARGBHalf);
                m_Lookup.name = "Grain Lookup Texture";
                m_Lookup.filterMode = FilterMode.Bilinear;
                m_Lookup.wrapMode = TextureWrapMode.Repeat;
                m_Lookup.Create();
            }
            Grain g = (Grain)blended;
            int frame = Time.frameCount;
            int sample = frame % k_Samples;
            // PPv2 takes the phase from realtimeSinceStartup (mod 10 s); the frame count at 60 a second keeps its pace
            // and stays the same from run to run.
            PostFxEffects.Ids.Ensure();
            m_Baker.SetFloat(PostFxEffects.Ids.Phase, (frame % 600) / 60f);
            m_Baker.SetVector(PostFxEffects.Ids.NoiseParameters, new Vector4(12.9898f, 78.233f, 43758.547f, 0f));
            PostFxEffects.BlitFullscreenTriangle(null, m_Lookup, m_Baker, g.colored.value ? 1 : 0);

            uber.EnableKeyword("GRAIN");
            uber.SetTexture(PostFxEffects.Ids.GrainTex, m_Lookup);
            uber.SetVector(PostFxEffects.Ids.GrainParams1, new Vector4(g.lumContrib.value, g.intensity.value * 20f, 0f, 0f));
            uber.SetVector(PostFxEffects.Ids.GrainParams2, new Vector4((float)src.width / k_Size / g.size.value, (float)src.height / k_Size / g.size.value,
                                                         Halton(sample, 2), Halton(sample, 3)));
        }
    }

    sealed class LensDistortionEffect : PostFxEffect
    {
        public override Type SettingsType { get { return typeof(LensDistortion); } }
        public override int Order { get { return 80; } }
        public override bool InUber { get { return true; } }

        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<LensDistortion>(); }

        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings) { return settings.GetParameters(); }

        public override bool IsActive(PostProcessEffectSettings blended)
        {
            LensDistortion d = (LensDistortion)blended;
            return d.enabled.value && !Mathf.Approximately(d.intensity.value, 0f) && (d.intensityX.value > 0f || d.intensityY.value > 0f);
        }

        public override void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst) { }

        // EndingSea's Post_EndingSea _MiraFinal.
        public override PostProcessEffectSettings TestSettings()
        {
            LensDistortion d = ScriptableObject.CreateInstance<LensDistortion>();
            d.enabled.Override(true);
            d.intensity.Override(100f);
            d.scale.Override(1f);
            return d;
        }

        internal override void SetupUber(PostProcessEffectSettings blended, Material uber, RenderTexture src)
        {
            LensDistortion d = (LensDistortion)blended;
            float amount = 1.6f * Mathf.Max(Mathf.Abs(d.intensity.value), 1f);
            float theta = Mathf.Deg2Rad * Mathf.Min(160f, amount);
            float sigma = 2f * Mathf.Tan(theta * 0.5f);
            PostFxEffects.Ids.Ensure();
            uber.EnableKeyword("DISTORT");
            uber.SetVector(PostFxEffects.Ids.DistortionCenterScale, new Vector4(d.centerX.value, d.centerY.value, Mathf.Max(d.intensityX.value, 1e-4f),
                                                                  Mathf.Max(d.intensityY.value, 1e-4f)));
            uber.SetVector(PostFxEffects.Ids.DistortionAmount, new Vector4(d.intensity.value >= 0f ? theta : 1f / theta, sigma, 1f / d.scale.value,
                                                             d.intensity.value));
        }
    }
}
