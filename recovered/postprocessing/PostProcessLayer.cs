// Port replacement of Post Processing Stack v2: the camera's layer, which blends the volumes it sees and draws the
// effects this replacement supports with the game's own shaders. Not PPv2's renderer: no command buffers, temporal
// anti-aliasing, debug layers or bundles. Each frame it
//   - takes the enabled volumes on the camera's volumeLayer, by priority (lowest first): a global one at its weight,
//     a local one by PPv2 3.4's falloff (the closest point of its enabled colliders to the layer's volumeTrigger,
//     within blendDistance), skipped when the layer has no trigger or the volume no enabled collider;
//   - blends each supported effect's parameters over its defaults, as PPv2's volume manager does (overridden
//     parameters only, numbers and colours by weight, textures through Texture2DLerp, the rest switched);
//   - draws the stack's effects (the Uber pass: Vignette) and then the after-stack ones (registered by the port,
//     PostFxEffects.Register), each a full-screen triangle into a temporary target, as BlitFullscreenTriangle does.
// Off (PostFxEffects.enabled false, the default until the port turns it on for the PC): the layer adds no image
// effect to its camera and volumes don't register, so the camera renders as if there were no layer.
using System;
using System.Collections.Generic;
using UnityEngine;

namespace UnityEngine.Rendering.PostProcessing
{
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
        // Draws src into dst through the effect.
        public abstract void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst);

        internal PostProcessEffectSettings defaults, blended;
    }

    public static class PostFxEffects
    {
        // Off unless the port turns it on (fail closed) through Enable, which also catches up layers and volumes enabled
        // before it ran.
        public static bool enabled;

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
        // Diagnostics (set by the port from RUBINITE_POSTFX_ONLY): draw only the effects named here (settings class
        // names, comma-separated). Null: all.
        public static string only;

        internal static bool Allowed(string name)
        {
            if (only == null) return true;
            foreach (string n in only.Split(','))
                if (n.Trim() == name) return true;
            return false;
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
        }

        internal static void EnsureBuiltins()
        {
            if (s_Builtins) return;
            s_Builtins = true;
            Register(new VignetteEffect());
        }

        // A settings object's parameters: the built-in classes list theirs, a game's class answers through its
        // registered effect; null for a class neither knows.
        internal static ParameterOverride[] ParametersOf(PostProcessEffectSettings settings)
        {
            ParameterOverride[] own = settings.GetParameters();
            if (own != null) return own;
            Type type = settings.GetType();
            for (int i = 0; i < list.Count; i++)
                if (list[i].SettingsType == type) return list[i].Parameters(settings);
            return null;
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
            s_Lerp.SetTexture("_To", to);
            s_Lerp.SetFloat("_Interp", t);
            BlitFullscreenTriangle(from, rt, s_Lerp, 0);
            return rt;
        }

        internal static Texture LerpToColor(Texture from, Color to, float t)
        {
            if (t < 1e-5f) return from;
            if (!LerpMaterial()) return from;
            RenderTexture rt = RenderTexture.GetTemporary(from.width, from.height, 0);
            s_LerpTemps.Add(rt);
            s_Lerp.SetVector("_TargetColor", new Vector4(to.r, to.g, to.b, to.a));
            s_Lerp.SetFloat("_Interp", t);
            BlitFullscreenTriangle(from, rt, s_Lerp, 1);
            return rt;
        }

        internal static void ReleaseLerps()
        {
            for (int i = 0; i < s_LerpTemps.Count; i++) RenderTexture.ReleaseTemporary(s_LerpTemps[i]);
            s_LerpTemps.Clear();
        }

        static Mesh s_Triangle;

        // PPv2's BlitFullscreenTriangle: its shaders take clip-space positions from a triangle covering the screen.
        public static void BlitFullscreenTriangle(Texture src, RenderTexture dst, Material material, int pass)
        {
            if (s_Triangle == null)
            {
                s_Triangle = new Mesh();
                s_Triangle.vertices = new Vector3[] { new Vector3(-1f, -1f, 0f), new Vector3(-1f, 3f, 0f), new Vector3(3f, -1f, 0f) };
                s_Triangle.triangles = new int[] { 0, 1, 2 };
            }
            // PPv2 binds the source as the global _MainTex (its hidden shaders declare no properties) and sets the
            // viewport scale its vertex shaders multiply the UVs by.
            material.SetTexture("_MainTex", src);
            Shader.SetGlobalTexture("_MainTex", src);
            Shader.SetGlobalFloat("_RenderViewportScaleFactor", 1f);
            if (src != null)
            {
                Vector4 texel = new Vector4(1f / src.width, 1f / src.height, src.width, src.height);
                material.SetVector("_MainTex_TexelSize", texel);
                Shader.SetGlobalVector("_MainTex_TexelSize", texel);
            }
            RenderTexture previous = RenderTexture.active;
            RenderTexture.active = dst;
            GL.Clear(true, true, Color.clear);
            if (material.SetPass(pass)) Graphics.DrawMeshNow(s_Triangle, Matrix4x4.identity);
            RenderTexture.active = previous;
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

        PostProcessRender m_Render;
        string m_LastDrawn = "";

        // The image effect is a component of its own, added only while on: a camera counts its image effects by
        // their OnRenderImage, and one that never draws would still cost a full-size target and a blit every frame.
        void OnEnable() { Attach(); }

        internal void Attach()
        {
            if (!PostFxEffects.enabled || m_Render != null) return;
            m_Render = gameObject.AddComponent<PostProcessRender>();
            m_Render.layer = this;
        }

        void OnDisable()
        {
            if (m_Render != null) Destroy(m_Render);
            m_Render = null;
        }

        internal void Render(RenderTexture src, RenderTexture dst)
        {
            PostFxEffects.EnsureBuiltins();
            GatherVolumes();
            Texture current = src;
            string drawn = "";
            for (int i = 0; i < PostFxEffects.list.Count; i++)
            {
                PostFxEffect effect = PostFxEffects.list[i];
                if (!PostFxEffects.Allowed(effect.SettingsType.Name)) continue;
                PostProcessEffectSettings blended = Blend(effect);
                if (blended == null || !effect.IsActive(blended)) continue;
                drawn += (drawn.Length > 0 ? ", " : "") + effect.SettingsType.Name;
                RenderTexture next = RenderTexture.GetTemporary(src.width, src.height, 0, src.format);
                s_Temps.Add(next);
                effect.Render(blended, current as RenderTexture, next);
                current = next;
            }
            Graphics.Blit(current, dst);
            for (int i = 0; i < s_Temps.Count; i++) RenderTexture.ReleaseTemporary(s_Temps[i]);
            s_Temps.Clear();
            PostFxEffects.ReleaseLerps();
            if (drawn != m_LastDrawn)  // a line when what this camera draws changes
            {
                m_LastDrawn = drawn;
                string vols = "";
                for (int i = 0; i < s_Volumes.Count; i++)
                    vols += (i > 0 ? ", " : "") + s_Volumes[i].name + " (" + s_Volumes[i].profileRef.name + ", " + s_Weights[i] + ")";
                Debug.Log("PostProcessLayer on '" + name + "': " + (drawn.Length > 0 ? drawn : "nothing") + "; volumes: " + vols);
            }
        }

        void GatherVolumes()
        {
            s_Volumes.Clear();
            s_Weights.Clear();
            int mask = volumeLayer.value;
            List<PostProcessVolume> active = PostProcessVolume.s_Active;
            for (int i = 0; i < active.Count; i++)
            {
                PostProcessVolume v = active[i];
                if (v == null || !v.enabled || !v.gameObject.activeInHierarchy || v.weight <= 0f) continue;
                if ((mask & (1 << v.gameObject.layer)) == 0 || v.profileRef == null) continue;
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
            if (PostFxEffects.only != null && v.m_LoggedFactor != (factor > 0f ? 1 : 0))  // diagnostics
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
            ParameterOverride[] target = effect.Parameters(effect.blended);
            ParameterOverride[] defaults = effect.Parameters(effect.defaults);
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
                    ParameterOverride[] from = effect.Parameters(source);
                    for (int p = 0; p < target.Length && p < from.Length; p++)
                    {
                        if (from[p] == null || !from[p].overrideState) continue;
                        target[p].BlendTo(from[p], t);
                        target[p].overrideState = true;
                    }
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

        void OnRenderImage(RenderTexture src, RenderTexture dst)
        {
            if (layer != null && layer.isActiveAndEnabled) layer.Render(src, dst);
            else Graphics.Blit(src, dst);
        }
    }

    // PPv2's Vignette, drawn by the game's own Uber shader with only its VIGNETTE path.
    sealed class VignetteEffect : PostFxEffect
    {
        Material m_Material;
        Texture2D m_White;

        public override Type SettingsType { get { return typeof(Vignette); } }
        public override int Order { get { return 100; } }

        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<Vignette>(); }

        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings) { return settings.GetParameters(); }

        public override bool IsActive(PostProcessEffectSettings blended)
        {
            Vignette v = (Vignette)blended;
            if (!v.enabled.value) return false;
            if (v.mode.value == VignetteMode.Classic) return v.intensity.value > 0f;
            return v.opacity.value > 0f && v.mask.value != null;
        }

        public override void Render(PostProcessEffectSettings blended, RenderTexture src, RenderTexture dst)
        {
            if (m_Material == null)
            {
                Shader shader = Shader.Find("Hidden/PostProcessing/Uber");
                if (shader == null) return;
                m_Material = new Material(shader);
                m_Material.EnableKeyword("VIGNETTE");
                m_White = new Texture2D(1, 1, TextureFormat.RGBA32, false);
                m_White.SetPixel(0, 0, Color.white);
                m_White.Apply();
            }
            Vignette v = (Vignette)blended;
            m_Material.SetTexture("_AutoExposureTex", m_White);
            // VertUVTransform's scale and offset: PPv2's default flip for an intermediate target (ApplyDefaultFlip).
            m_Material.SetVector("_UVTransform", SystemInfo.graphicsUVStartsAtTop ? new Vector4(1f, -1f, 0f, 1f) : new Vector4(1f, 1f, 0f, 0f));
            m_Material.SetColor("_Vignette_Color", v.color.value);
            if (v.mode.value == VignetteMode.Classic)
            {
                m_Material.SetFloat("_Vignette_Mode", 0f);
                m_Material.SetVector("_Vignette_Center", v.center.value);
                float roundness = (1f - v.roundness.value) * 6f + v.roundness.value;
                m_Material.SetVector("_Vignette_Settings", new Vector4(v.intensity.value * 3f, v.smoothness.value * 5f, roundness, v.rounded.value ? 1f : 0f));
            }
            else
            {
                m_Material.SetFloat("_Vignette_Mode", 1f);
                m_Material.SetTexture("_Vignette_Mask", v.mask.value);
                m_Material.SetFloat("_Vignette_Opacity", Mathf.Clamp01(v.opacity.value));
            }
            PostFxEffects.BlitFullscreenTriangle(src, dst, m_Material, 0);
        }
    }
}
