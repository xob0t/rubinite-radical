// Port replacement of Unity's Post Processing Stack v2 (Unity.Postprocessing.Runtime) for Rubinite on Radical: the
// serialized shapes of the parameter overrides, written for this port. Field names, types and order follow the
// shipped assembly's, so profiles and volumes deserialize as they were saved; behaviour is this port's own and covers
// only what the replacement draws (see PostProcessLayer.cs).
using System;
using UnityEngine;

namespace UnityEngine.Rendering.PostProcessing
{
    [Serializable]
    public abstract class ParameterOverride
    {
        public bool overrideState;

        // Blends this parameter's value toward `to`'s by t (0..1) into this one; the stack calls it per volume.
        internal abstract void BlendTo(ParameterOverride to, float t);
        internal abstract void CopyFrom(ParameterOverride other);
    }

    [Serializable]
    public class ParameterOverride<T> : ParameterOverride
    {
        public T value;

        public ParameterOverride() : this(default(T), false) { }
        public ParameterOverride(T value) : this(value, false) { }
        public ParameterOverride(T value, bool overrideState)
        {
            this.value = value;
            this.overrideState = overrideState;
        }

        public virtual void Interp(T from, T to, float t) { value = t > 0f ? to : from; }

        public void Override(T x)
        {
            overrideState = true;
            value = x;
        }

        internal override void BlendTo(ParameterOverride to, float t)
        {
            var other = to as ParameterOverride<T>;
            if (other != null) Interp(value, other.value, t);
        }

        internal override void CopyFrom(ParameterOverride other)
        {
            var o = other as ParameterOverride<T>;
            if (o == null) return;
            overrideState = o.overrideState;
            value = o.value;
        }

        public static implicit operator T(ParameterOverride<T> prop) { return prop.value; }
    }

    [Serializable]
    public sealed class FloatParameter : ParameterOverride<float>
    {
        public override void Interp(float from, float to, float t) { value = from + (to - from) * t; }
    }

    [Serializable]
    public sealed class IntParameter : ParameterOverride<int>
    {
        public override void Interp(int from, int to, float t) { value = (int)(from + (to - from) * t); }
    }

    [Serializable]
    public sealed class BoolParameter : ParameterOverride<bool> { }

    [Serializable]
    public sealed class ColorParameter : ParameterOverride<Color>
    {
        public override void Interp(Color from, Color to, float t)
        {
            value = new Color(from.r + (to.r - from.r) * t, from.g + (to.g - from.g) * t, from.b + (to.b - from.b) * t,
                              from.a + (to.a - from.a) * t);
        }
    }

    [Serializable]
    public sealed class Vector2Parameter : ParameterOverride<Vector2>
    {
        public override void Interp(Vector2 from, Vector2 to, float t) { value = from + (to - from) * t; }
    }

    [Serializable]
    public sealed class Vector3Parameter : ParameterOverride<Vector3>
    {
        public override void Interp(Vector3 from, Vector3 to, float t) { value = from + (to - from) * t; }
    }

    [Serializable]
    public sealed class Vector4Parameter : ParameterOverride<Vector4>
    {
        public override void Interp(Vector4 from, Vector4 to, float t) { value = from + (to - from) * t; }
    }

    public enum TextureParameterDefault { None, Black, White, Transparent, Lut2D }

    [Serializable]
    public sealed class TextureParameter : ParameterOverride<Texture>
    {
        public TextureParameterDefault defaultState = TextureParameterDefault.Black;

        // As PPv2: two textures blend on the GPU (Texture2DLerp); with one missing, the other blends toward the
        // default state's colour (None switches; Lut2D endpoints aren't modelled and switch too).
        public override void Interp(Texture from, Texture to, float t)
        {
            if (from == null && to == null)
            {
                value = null;
                return;
            }
            if (from != null && to != null)
            {
                value = PostFxEffects.LerpTextures(from, to, t);
                return;
            }
            Color color;
            switch (defaultState)
            {
                case TextureParameterDefault.Black: color = Color.black; break;
                case TextureParameterDefault.White: color = Color.white; break;
                case TextureParameterDefault.Transparent: color = Color.clear; break;
                default:
                    base.Interp(from, to, t);
                    return;
            }
            value = from == null ? PostFxEffects.LerpToColor(to, color, 1f - t) : PostFxEffects.LerpToColor(from, color, t);
        }

        internal override void CopyFrom(ParameterOverride other)
        {
            base.CopyFrom(other);
            TextureParameter o = other as TextureParameter;
            if (o != null) defaultState = o.defaultState;
        }
    }

    [Serializable]
    public sealed class Spline
    {
        public AnimationCurve curve;
        [SerializeField] bool m_Loop;
        [SerializeField] float m_ZeroValue;
        [SerializeField] float m_Range;
        public float[] cachedData;

        public bool loop { get { return m_Loop; } }
        public float zeroValue { get { return m_ZeroValue; } }
        public float range { get { return m_Range; } }

        public Spline(AnimationCurve curve, float zeroValue, bool loop, Vector2 bounds)
        {
            this.curve = curve;
            m_ZeroValue = zeroValue;
            m_Loop = loop;
            m_Range = bounds.magnitude;
        }
    }

    [Serializable]
    public sealed class SplineParameter : ParameterOverride<Spline> { }

    public enum VignetteMode { Classic, Masked }
    [Serializable] public sealed class VignetteModeParameter : ParameterOverride<VignetteMode> { }

    public enum GradingMode { LowDefinitionRange, HighDefinitionRange, External }
    [Serializable] public sealed class GradingModeParameter : ParameterOverride<GradingMode> { }

    public enum Tonemapper { None, Neutral, ACES, Custom }
    [Serializable] public sealed class TonemapperParameter : ParameterOverride<Tonemapper> { }

    public enum KernelSize { Small, Medium, Large, VeryLarge }
    [Serializable] public sealed class KernelSizeParameter : ParameterOverride<KernelSize> { }
}
