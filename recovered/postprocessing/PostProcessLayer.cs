// Port replacement of Post Processing Stack v2: the camera's layer, which blends the volumes it sees and draws the
// effects this replacement supports with the game's own shaders. Not PPv2's renderer: no command buffers, temporal
// anti-aliasing, debug layers or bundles. Each frame it
//   - takes the enabled volumes on the camera's volumeLayer, by priority (lowest first), each at its weight (a local
//     volume counts as if the camera were inside it: Radical has no 3D colliders to measure the blend distance);
//   - blends each supported effect's parameters over its defaults, as PPv2's volume manager does (overridden
//     parameters only, numbers and colours by weight, the rest switched);
//   - draws the stack's effects (the Uber pass: Vignette) and then the after-stack ones (registered by the port,
//     PostFxEffects.Register), each a full-screen triangle into a temporary target, as BlitFullscreenTriangle does.
// PostFxEffects.enabled turns it all off (the port's install switch: off on the PS Vita until measured).
using System;
using System.Collections.Generic;
using UnityEngine;

namespace UnityEngine.Rendering.PostProcessing
{
    // One effect the layer draws: its settings class, its parameters in a fixed order (for blending), and its pass.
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
        public static bool enabled = true;
        // Diagnostics (set by the port from RUBINITE_POSTFX_ONLY): draw only the effects named here (settings class
        // names, comma-separated; "Copy" adds a plain copy through PPv2's own copy shader). Null: all.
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

        static Mesh s_Triangle;
        static int s_Logged;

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
            material.SetFloat("_RenderViewportScaleFactor", 1f);
            if (src != null)
            {
                Vector4 texel = new Vector4(1f / src.width, 1f / src.height, src.width, src.height);
                material.SetVector("_MainTex_TexelSize", texel);
                Shader.SetGlobalVector("_MainTex_TexelSize", texel);
            }
            RenderTexture previous = RenderTexture.active;
            RenderTexture.active = dst;
            GL.Clear(true, true, Color.clear);
            bool set = material.SetPass(pass);
            if (set) Graphics.DrawMeshNow(s_Triangle, Matrix4x4.identity);
            RenderTexture.active = previous;
            if (only != null && s_Logged < 4)
            {
                s_Logged++;
                Debug.Log("PostFx blit: " + material.shader.name + " pass " + pass + " SetPass " + set + ", src " +
                          (src != null ? src.GetInstanceID() + " " + src.width + "x" + src.height : "null") + ", dst " +
                          (dst != null ? dst.GetInstanceID() + " " + dst.width + "x" + dst.height : "null"));
            }
        }
    }

    public sealed class PostProcessLayer : MonoBehaviour
    {
        public Transform volumeTrigger;
        public LayerMask volumeLayer;
        // The shipped layer's other serialized fields (anti-aliasing, fog, debug, bundles) aren't read.

        static readonly List<PostProcessVolume> s_Volumes = new List<PostProcessVolume>();
        static readonly List<RenderTexture> s_Temps = new List<RenderTexture>();

        void OnRenderImage(RenderTexture src, RenderTexture dst)
        {
            if (!PostFxEffects.enabled)
            {
                Graphics.Blit(src, dst);
                return;
            }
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
                RenderTexture next = RenderTexture.GetTemporary(src.width, src.height, 0);
                s_Temps.Add(next);
                effect.Render(blended, current as RenderTexture, next);
                current = next;
            }
            if (PostFxEffects.only != null && PostFxEffects.Allowed("Copy"))
            {
                if (s_Copy == null)
                {
                    Shader copy = Shader.Find("Hidden/PostProcessing/Copy");
                    if (copy != null) s_Copy = new Material(copy);
                }
                if (s_Copy != null)
                {
                    RenderTexture next = RenderTexture.GetTemporary(src.width, src.height, 0);
                    s_Temps.Add(next);
                    if (PostFxEffects.Allowed("CopyBlit")) Graphics.Blit(current, next, s_Copy, 0);
                    else PostFxEffects.BlitFullscreenTriangle(current, next, s_Copy, 0);
                    current = next;
                    drawn += (drawn.Length > 0 ? ", " : "") + "Copy";
                }
            }
            Graphics.Blit(current, dst);
            for (int i = 0; i < s_Temps.Count; i++) RenderTexture.ReleaseTemporary(s_Temps[i]);
            s_Temps.Clear();
            if (drawn != m_LastDrawn)  // a line when what this camera draws changes
            {
                m_LastDrawn = drawn;
                string vols = "";
                for (int i = 0; i < s_Volumes.Count; i++)
                    vols += (i > 0 ? ", " : "") + s_Volumes[i].name + " (" + s_Volumes[i].profileRef.name + ", weight " + s_Volumes[i].weight + ")";
                Debug.Log("PostProcessLayer on '" + name + "': " + (drawn.Length > 0 ? drawn : "nothing") + "; volumes: " + vols);
            }
        }

        string m_LastDrawn = "";
        static Material s_Copy;

        void GatherVolumes()
        {
            s_Volumes.Clear();
            int mask = volumeLayer.value;
            List<PostProcessVolume> active = PostProcessVolume.s_Active;
            for (int i = 0; i < active.Count; i++)
            {
                PostProcessVolume v = active[i];
                if (v == null || !v.enabled || !v.gameObject.activeInHierarchy || v.weight <= 0f) continue;
                if ((mask & (1 << v.gameObject.layer)) == 0 || v.profileRef == null) continue;
                int at = s_Volumes.Count;
                while (at > 0 && s_Volumes[at - 1].priority > v.priority) at--;
                s_Volumes.Insert(at, v);
            }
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
                PostProcessVolume v = s_Volumes[i];
                float t = Mathf.Clamp01(v.weight);
                List<PostProcessEffectSettings> settings = v.profileRef.settings;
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

    // PPv2's Vignette, drawn by the game's own Uber shader with only its VIGNETTE path.
    sealed class VignetteEffect : PostFxEffect
    {
        Material m_Material;
        Texture2D m_White;

        public override Type SettingsType { get { return typeof(Vignette); } }
        public override int Order { get { return 100; } }

        public override PostProcessEffectSettings CreateSettings() { return ScriptableObject.CreateInstance<Vignette>(); }

        public override ParameterOverride[] Parameters(PostProcessEffectSettings settings)
        {
            Vignette v = (Vignette)settings;
            return new ParameterOverride[] { v.enabled, v.mode, v.color, v.center, v.intensity, v.smoothness, v.roundness, v.rounded, v.mask, v.opacity };
        }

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
            // VertUVTransform's scale and offset: PPv2's flip for an intermediate target where UVs start at the top, as
            // the Direct3D 11 programs Radical draws on PC are compiled (VertDefault flips by UNITY_UV_STARTS_AT_TOP).
            // Not from SystemInfo.graphicsUVStartsAtTop: Radical reports false there.
            m_Material.SetVector("_UVTransform", new Vector4(1f, -1f, 0f, 1f));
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
