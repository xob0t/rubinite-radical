// Port replacement of Post Processing Stack v2: effect settings, profiles and volumes (serialized shapes as the
// shipped assembly saved them; see Parameters.cs). Only the settings classes the game's own scripts touch, or this
// replacement draws, are defined; a profile entry of any other built-in class doesn't load (null in the list).
using System;
using System.Collections.Generic;
using UnityEngine;

namespace UnityEngine.Rendering.PostProcessing
{
    public enum PostProcessEvent { BeforeTransparent, BeforeStack, AfterStack }

    [AttributeUsage(AttributeTargets.Class, AllowMultiple = false)]
    public sealed class PostProcessAttribute : Attribute
    {
        public readonly Type renderer;
        public readonly PostProcessEvent eventType;
        public readonly string menuItem;
        public readonly bool allowInSceneView;

        public PostProcessAttribute(Type renderer, PostProcessEvent eventType, string menuItem, bool allowInSceneView = true)
        {
            this.renderer = renderer;
            this.eventType = eventType;
            this.menuItem = menuItem;
            this.allowInSceneView = allowInSceneView;
        }
    }

    [Serializable]
    public class PostProcessEffectSettings : ScriptableObject
    {
        public bool active = true;
        public BoolParameter enabled = new BoolParameter { overrideState = true, value = false };
        [NonSerialized] internal ParameterOverride[] m_CachedParams;

        // Every parameter, in a fixed order (for copies and blending); null where the replacement doesn't know the
        // class (a game's own settings class answers through its registered PostFxEffect).
        internal virtual ParameterOverride[] GetParameters() { return null; }
    }

    [Serializable]
    public sealed class Vignette : PostProcessEffectSettings
    {
        public VignetteModeParameter mode = new VignetteModeParameter { value = VignetteMode.Classic };
        public ColorParameter color = new ColorParameter { value = new Color(0f, 0f, 0f, 1f) };
        public Vector2Parameter center = new Vector2Parameter { value = new Vector2(0.5f, 0.5f) };
        public FloatParameter intensity = new FloatParameter { value = 0f };
        public FloatParameter smoothness = new FloatParameter { value = 0.2f };
        public FloatParameter roundness = new FloatParameter { value = 1f };
        public BoolParameter rounded = new BoolParameter { value = false };
        public TextureParameter mask = new TextureParameter { value = null };
        public FloatParameter opacity = new FloatParameter { value = 1f };

        internal override ParameterOverride[] GetParameters()
        {
            if (m_CachedParams == null)
                m_CachedParams = new ParameterOverride[] { enabled, mode, color, center, intensity, smoothness, roundness, rounded, mask, opacity };
            return m_CachedParams;
        }
    }

    [Serializable]
    public sealed class Bloom : PostProcessEffectSettings
    {
        public FloatParameter intensity = new FloatParameter { value = 0f };
        public FloatParameter threshold = new FloatParameter { value = 1f };
        public FloatParameter softKnee = new FloatParameter { value = 0.5f };
        public FloatParameter clamp = new FloatParameter { value = 65472f };
        public FloatParameter diffusion = new FloatParameter { value = 7f };
        public FloatParameter anamorphicRatio = new FloatParameter { value = 0f };
        public ColorParameter color = new ColorParameter { value = Color.white };
        public BoolParameter fastMode = new BoolParameter { value = false };
        public TextureParameter dirtTexture = new TextureParameter { value = null };
        public FloatParameter dirtIntensity = new FloatParameter { value = 0f };

        internal override ParameterOverride[] GetParameters()
        {
            if (m_CachedParams == null)
                m_CachedParams = new ParameterOverride[] { enabled, intensity, threshold, softKnee, clamp, diffusion, anamorphicRatio, color, fastMode, dirtTexture, dirtIntensity };
            return m_CachedParams;
        }
    }

    [Serializable]
    public sealed class Grain : PostProcessEffectSettings
    {
        public BoolParameter colored = new BoolParameter { value = true };
        public FloatParameter intensity = new FloatParameter { value = 0f };
        public FloatParameter size = new FloatParameter { value = 1f };
        public FloatParameter lumContrib = new FloatParameter { value = 0.8f };

        internal override ParameterOverride[] GetParameters()
        {
            if (m_CachedParams == null)
                m_CachedParams = new ParameterOverride[] { enabled, colored, intensity, size, lumContrib };
            return m_CachedParams;
        }
    }

    [Serializable]
    public sealed class LensDistortion : PostProcessEffectSettings
    {
        public FloatParameter intensity = new FloatParameter { value = 0f };
        public FloatParameter intensityX = new FloatParameter { value = 1f };
        public FloatParameter intensityY = new FloatParameter { value = 1f };
        public FloatParameter centerX = new FloatParameter { value = 0f };
        public FloatParameter centerY = new FloatParameter { value = 0f };
        public FloatParameter scale = new FloatParameter { value = 1f };

        internal override ParameterOverride[] GetParameters()
        {
            if (m_CachedParams == null)
                m_CachedParams = new ParameterOverride[] { enabled, intensity, intensityX, intensityY, centerX, centerY, scale };
            return m_CachedParams;
        }
    }

    [Serializable]
    public sealed class DepthOfField : PostProcessEffectSettings
    {
        public FloatParameter focusDistance = new FloatParameter { value = 10f };
        public FloatParameter aperture = new FloatParameter { value = 5.6f };
        public FloatParameter focalLength = new FloatParameter { value = 50f };
        public KernelSizeParameter kernelSize = new KernelSizeParameter { value = KernelSize.Medium };

        internal override ParameterOverride[] GetParameters()
        {
            if (m_CachedParams == null)
                m_CachedParams = new ParameterOverride[] { enabled, focusDistance, aperture, focalLength, kernelSize };
            return m_CachedParams;
        }
    }

    [Serializable]
    public sealed class ColorGrading : PostProcessEffectSettings
    {
        public GradingModeParameter gradingMode = new GradingModeParameter { value = GradingMode.HighDefinitionRange };
        public TextureParameter externalLut = new TextureParameter { value = null };
        public TonemapperParameter tonemapper = new TonemapperParameter { value = Tonemapper.None };
        public FloatParameter toneCurveToeStrength = new FloatParameter { value = 0f };
        public FloatParameter toneCurveToeLength = new FloatParameter { value = 0.5f };
        public FloatParameter toneCurveShoulderStrength = new FloatParameter { value = 0f };
        public FloatParameter toneCurveShoulderLength = new FloatParameter { value = 0.5f };
        public FloatParameter toneCurveShoulderAngle = new FloatParameter { value = 0f };
        public FloatParameter toneCurveGamma = new FloatParameter { value = 1f };
        public TextureParameter ldrLut = new TextureParameter { value = null, defaultState = TextureParameterDefault.Lut2D };
        public FloatParameter ldrLutContribution = new FloatParameter { value = 1f };
        public FloatParameter temperature = new FloatParameter { value = 0f };
        public FloatParameter tint = new FloatParameter { value = 0f };
        public ColorParameter colorFilter = new ColorParameter { value = Color.white };
        public FloatParameter hueShift = new FloatParameter { value = 0f };
        public FloatParameter saturation = new FloatParameter { value = 0f };
        public FloatParameter brightness = new FloatParameter { value = 0f };
        public FloatParameter postExposure = new FloatParameter { value = 0f };
        public FloatParameter contrast = new FloatParameter { value = 0f };
        public FloatParameter mixerRedOutRedIn = new FloatParameter { value = 100f };
        public FloatParameter mixerRedOutGreenIn = new FloatParameter { value = 0f };
        public FloatParameter mixerRedOutBlueIn = new FloatParameter { value = 0f };
        public FloatParameter mixerGreenOutRedIn = new FloatParameter { value = 0f };
        public FloatParameter mixerGreenOutGreenIn = new FloatParameter { value = 100f };
        public FloatParameter mixerGreenOutBlueIn = new FloatParameter { value = 0f };
        public FloatParameter mixerBlueOutRedIn = new FloatParameter { value = 0f };
        public FloatParameter mixerBlueOutGreenIn = new FloatParameter { value = 0f };
        public FloatParameter mixerBlueOutBlueIn = new FloatParameter { value = 100f };
        public Vector4Parameter lift = new Vector4Parameter { value = new Vector4(1f, 1f, 1f, 0f) };
        public Vector4Parameter gamma = new Vector4Parameter { value = new Vector4(1f, 1f, 1f, 0f) };
        public Vector4Parameter gain = new Vector4Parameter { value = new Vector4(1f, 1f, 1f, 0f) };
        public SplineParameter masterCurve = new SplineParameter();
        public SplineParameter redCurve = new SplineParameter();
        public SplineParameter greenCurve = new SplineParameter();
        public SplineParameter blueCurve = new SplineParameter();
        public SplineParameter hueVsHueCurve = new SplineParameter();
        public SplineParameter hueVsSatCurve = new SplineParameter();
        public SplineParameter satVsSatCurve = new SplineParameter();
        public SplineParameter lumVsSatCurve = new SplineParameter();

        internal override ParameterOverride[] GetParameters()
        {
            if (m_CachedParams == null)
                m_CachedParams = new ParameterOverride[] { enabled, gradingMode, externalLut, tonemapper, toneCurveToeStrength, toneCurveToeLength, toneCurveShoulderStrength, toneCurveShoulderLength, toneCurveShoulderAngle, toneCurveGamma, ldrLut, ldrLutContribution, temperature, tint, colorFilter, hueShift, saturation, brightness, postExposure, contrast, mixerRedOutRedIn, mixerRedOutGreenIn, mixerRedOutBlueIn, mixerGreenOutRedIn, mixerGreenOutGreenIn, mixerGreenOutBlueIn, mixerBlueOutRedIn, mixerBlueOutGreenIn, mixerBlueOutBlueIn, lift, gamma, gain, masterCurve, redCurve, greenCurve, blueCurve, hueVsHueCurve, hueVsSatCurve, satVsSatCurve, lumVsSatCurve };
            return m_CachedParams;
        }
    }

    public sealed class PostProcessProfile : ScriptableObject
    {
        public List<PostProcessEffectSettings> settings = new List<PostProcessEffectSettings>();
        [NonSerialized] public bool isDirty = true;
        [NonSerialized] internal int m_RelevantVersion = -1;
        [NonSerialized] internal int m_RelevantCount = -1;
        [NonSerialized] internal bool m_HasRelevant;
        [NonSerialized] internal bool m_LoggedUndrawn;

        internal bool HasRelevantEffect()
        {
            int count = settings != null ? settings.Count : 0;
            if (m_RelevantVersion == PostFxEffects.s_FilterVersion && m_RelevantCount == count) return m_HasRelevant;
            m_RelevantVersion = PostFxEffects.s_FilterVersion;
            m_RelevantCount = count;
            m_HasRelevant = false;
            if (settings != null)
            {
                for (int i = 0; i < count; i++)
                {
                    PostProcessEffectSettings s = settings[i];
                    if (s == null) continue;
                    Type t = s.GetType();
                    for (int k = 0; k < PostFxEffects.list.Count; k++)
                    {
                        PostFxEffect fx = PostFxEffects.list[k];
                        if (fx.SettingsType == t && PostFxEffects.Allowed(fx.SettingsType.Name))
                        {
                            m_HasRelevant = true;
                            return true;
                        }
                    }
                }
            }
            return false;
        }

        public bool TryGetSettings<T>(out T outSetting) where T : PostProcessEffectSettings
        {
            outSetting = null;
            if (settings == null) return false;
            for (int i = 0; i < settings.Count; i++)
            {
                T s = settings[i] as T;
                if (s != null)
                {
                    outSetting = s;
                    return true;
                }
            }
            return false;
        }

        public T GetSetting<T>() where T : PostProcessEffectSettings
        {
            T s;
            TryGetSettings(out s);
            return s;
        }

        public bool HasSettings<T>() where T : PostProcessEffectSettings
        {
            T s;
            return TryGetSettings(out s);
        }

        internal static PostProcessProfile CopyOf(PostProcessProfile source)
        {
            PostProcessProfile copy = ScriptableObject.CreateInstance<PostProcessProfile>();
            copy.name = source.name;
            copy.settings = new List<PostProcessEffectSettings>();
            if (source.settings != null)
                for (int i = 0; i < source.settings.Count; i++) copy.settings.Add(CopyOf(source.settings[i]));
            return copy;
        }

        static PostProcessEffectSettings CopyOf(PostProcessEffectSettings source)
        {
            if (source == null) return null;
            ParameterOverride[] from = PostFxEffects.ParametersOf(source);
            if (from == null) return source;
            PostProcessEffectSettings copy = (PostProcessEffectSettings)ScriptableObject.CreateInstance(source.GetType());
            ParameterOverride[] to = copy != null ? PostFxEffects.ParametersOf(copy) : null;
            if (to == null || to.Length != from.Length) return source;
            copy.name = source.name;
            copy.active = source.active;
            for (int i = 0; i < to.Length; i++)
                if (to[i] != null && from[i] != null) to[i].CopyFrom(from[i]);
            return copy;
        }
    }

    public sealed class PostProcessVolume : MonoBehaviour
    {
        public PostProcessProfile sharedProfile;
        public bool isGlobal;
        public float blendDistance;
        public float weight = 1f;
        public float priority;

        PostProcessProfile m_InternalProfile;
        internal int m_LoggedFactor = -1;

        internal static readonly List<PostProcessVolume> s_Active = new List<PostProcessVolume>();

        // As PPv2: the first read makes a private copy of the shared profile (an empty profile without one), which scripts
        // then change without touching the asset (GhostLevel's volumes share GhostScream_Volume; the hurt profile is
        // shared across scenes). An explicit copy of every settings object and its parameters, keeping asset references
        // (textures, curves): Radical's Instantiate doesn't keep these values. A settings class the replacement can't
        // enumerate stays shared.
        public PostProcessProfile profile
        {
            get
            {
                if (m_InternalProfile == null)
                {
                    if (sharedProfile != null) m_InternalProfile = PostProcessProfile.CopyOf(sharedProfile);
                    else
                    {
                        // As PPv2: no shared profile, a new empty one.
                        m_InternalProfile = ScriptableObject.CreateInstance<PostProcessProfile>();
                        m_InternalProfile.settings = new List<PostProcessEffectSettings>();
                    }
                }
                return m_InternalProfile;
            }
            set { m_InternalProfile = value; }
        }

        internal PostProcessProfile profileRef { get { return m_InternalProfile != null ? m_InternalProfile : sharedProfile; } }

        public bool HasInstantiatedProfile() { return m_InternalProfile != null; }

        // Volumes register only while post-processing is on: off, nothing looks at them.
        void OnEnable() { Register(); }

        internal void Register()
        {
            if (PostFxEffects.enabled && !s_Active.Contains(this)) s_Active.Add(this);
        }

        void OnDisable() { s_Active.Remove(this); }

        void OnDestroy() { s_Active.Remove(this); }
    }
}
