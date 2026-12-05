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
    }

    [Serializable]
    public sealed class DepthOfField : PostProcessEffectSettings
    {
        public FloatParameter focusDistance = new FloatParameter { value = 10f };
        public FloatParameter aperture = new FloatParameter { value = 5.6f };
        public FloatParameter focalLength = new FloatParameter { value = 50f };
        public KernelSizeParameter kernelSize = new KernelSizeParameter { value = KernelSize.Medium };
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
    }

    public sealed class PostProcessProfile : ScriptableObject
    {
        public List<PostProcessEffectSettings> settings = new List<PostProcessEffectSettings>();
        [NonSerialized] public bool isDirty = true;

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
    }

    public sealed class PostProcessVolume : MonoBehaviour
    {
        public PostProcessProfile sharedProfile;
        public bool isGlobal;
        public float blendDistance;
        public float weight = 1f;
        public float priority;

        PostProcessProfile m_InternalProfile;

        internal static readonly List<PostProcessVolume> s_Active = new List<PostProcessVolume>();

        // PPv2 makes the first read a copy of the shared profile. Here it is the shared profile itself: an instantiated
        // copy of these settings doesn't keep their parameter values on Radical, which disabled the effects, and the
        // game's scripts drive each shared profile from one place (ScreenFX: the hurt volumes' vignette).
        public PostProcessProfile profile
        {
            get { return m_InternalProfile != null ? m_InternalProfile : sharedProfile; }
            set { m_InternalProfile = value; }
        }

        internal PostProcessProfile profileRef { get { return m_InternalProfile != null ? m_InternalProfile : sharedProfile; } }

        public bool HasInstantiatedProfile() { return m_InternalProfile != null; }

        void OnEnable()
        {
            if (!s_Active.Contains(this)) s_Active.Add(this);
        }

        void OnDisable() { s_Active.Remove(this); }

        void OnDestroy() { s_Active.Remove(this); }
    }
}
