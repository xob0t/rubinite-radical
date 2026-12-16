// PS Vita Switch cuts and LightMask camera throttle for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/FrameCosts.cs (LightMaskThrottled, MainCamera cache)
//   - tools/downgrade/compat/Perf4.cs      (SwitchCuts: FocusThrottle, IdleSleep, MaskThrottle)
// Plus restores the game's own compiled-out SwitchAnimatorHalfRate, PlagueRootCausticDisable,
// SwitchParticleCroppedQuad and baked-noise fire (FireBakedNoiseSwitch) cuts. The baked fire follows
// xob0t/rubinite-vita's tools/downgrade/compat/Perf3.cs (MIT, (c) 2026 xob0t), "-rub-fire baked".
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_LIGHTMASK_EVERY = 1|N        LightMaskCamera interval (Vita default 2, PC default 1)
//   RUBINITE_LIGHTMASK_SNAP  = float      World-unit jump that forces an immediate off-cadence LightMaskCamera redraw
//                                         (Vita default 1.0; 0 restores legacy exact-equality motion redraw)
//   RUBINITE_FOCUS_THROTTLE  = 1|0        SwitchFocusBarThrottle (Vita default 1, PC default 0)
//   RUBINITE_IDLE_SLEEP      = 1|0        SwitchAnimatorIdleSleep (Vita default 1, PC default 0)
//   RUBINITE_ANIM_HALFRATE   = 1|0        SwitchAnimatorHalfRate (Vita default 1, PC default 0)
//   RUBINITE_MASK_THROTTLE   = off|switch|N  PlagueRootMaskCameraThrottle (Vita default switch, PC default off)
//   RUBINITE_CAUSTIC_DISABLE = 1|0        PlagueRootCausticDisable (Vita default 1, PC default 0)
//   RUBINITE_CROPPED_QUAD    = 1|0        SwitchParticleCroppedQuad: the particles draw the component's cropped quad
//                                         mesh instead of full billboards (Vita default 1, PC default 0)
//   RUBINITE_FIRE_BAKED      = 1|0        Every Shader Graphs/Fire material (candles, fire sticks, ground fires, the burning
//                                         overlay and particles) draws with its twin Shader Graphs/Fire_BakedNoise, one
//                                         noise-texture lookup instead of procedural noise, as the Switch build's ground
//                                         flames did (Vita default 1, PC default 0)
//   RUBINITE_FIRE_CROP       = 1|0        Analytically crop full-quad SpriteRenderers using Shader Graphs/Fire(_BakedNoise)
//                                         to the tight conservative UV rect where flame alpha can be non-zero, preserving
//                                         exact world positions and UVs while cutting empty transparent quad overdraw
//                                         (Vita default 1, PC default 0)
//   RUBINITE_GAMEOVER_SINGLE_RENDER = 1|0 Restore Switch GameOverEffect single-render culling mask override so Main Camera
//                                         skips layers already drawn by EffectCamera during Game Over (Vita default 1, PC default 0)
//   RUBINITE_SWITCH_AB       = <mode>:<secs> Optional in-session A-B-B-A toggler (all, lightmask, focus, idlesleep, halfrate, maskcam)
//   RUBINITE_SWITCH_WARP     = <SceneName>   Optional clean scene warp via ApplicationCore.LoadLevel after TitleMenu

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static partial class VitaSwitchCuts
    {
        static bool s_Installed;
        static bool s_IsVita;

        static int s_LightMaskEvery = 1;
        static float s_LightMaskSnap = 1.0f;
        static bool s_FocusThrottle;
        static bool s_IdleSleep;
        static bool s_AnimHalfRate;
        static int s_MaskEvery; // 0 = off, -1 = component's switchUpdateInterval, >0 = every N frames
        static bool s_DisableCaustics;
        static bool s_CroppedQuad;
        static int s_CroppedQuadCount;
        static bool s_FireBaked;
        static bool s_FireCrop;
        static bool s_RingTolerance;
        static bool s_GameOverSingleRender;
        static Shader s_BakedFireShader;
        static Texture s_BakedFireNoise;
        static bool s_BakedFireTried;

        struct FireCropKey : IEquatable<FireCropKey>
        {
            public int TexId;
            public int MatId;
            public int PpuKey;
            public int PivotXKey;
            public int PivotYKey;

            public bool Equals(FireCropKey other)
            {
                return TexId == other.TexId && MatId == other.MatId && PpuKey == other.PpuKey &&
                       PivotXKey == other.PivotXKey && PivotYKey == other.PivotYKey;
            }

            public override bool Equals(object obj)
            {
                return obj is FireCropKey && Equals((FireCropKey)obj);
            }

            public override int GetHashCode()
            {
                unchecked
                {
                    int h = TexId;
                    h = (h * 397) ^ MatId;
                    h = (h * 397) ^ PpuKey;
                    h = (h * 397) ^ PivotXKey;
                    h = (h * 397) ^ PivotYKey;
                    return h;
                }
            }
        }

        struct FireCropEntry
        {
            public Material Material;
            public Texture2D Texture;
            public Sprite Sprite;
            public bool HasCrop;
        }

        static readonly Dictionary<FireCropKey, FireCropEntry> s_FireCropCache = new Dictionary<FireCropKey, FireCropEntry>();
        static readonly List<FireCropKey> s_FireCropPruneKeys = new List<FireCropKey>();
        static bool s_FirePropIdsReady;
        static int s_IdSize;
        static int s_IdScale;
        static int s_IdOffset;
        static int s_IdCircleMaskOffset;
        static int s_IdAngle;
        static int s_IdYStretch;
        static int s_IdDistortionStrength;
        static int s_IdFireBottomOffset;
        static int s_IdPixelateAmount;

        // Cached main camera per frame (used by LightMaskThrottled).
        static Camera s_MainCam;
        static int s_MainCamFrame = -1;

        // Per-camera LightMaskCamera throttle state (keyed by Camera.GetInstanceID()).
        sealed class LightMaskState
        {
            public Vector3 LastPos;
            public float LastSize;
            public RenderTexture LastTarget;
            public int LastW;
            public int LastH;
            public int LastFrame = -1;
            public bool DisabledByUs;
        }
        static readonly Dictionary<int, LightMaskState> s_LightMaskStates = new Dictionary<int, LightMaskState>();
        static int s_LightMaskSkipped;

        // SwitchAnimatorIdleSleep counter.
        static int s_IdleSlept;

        // PlagueRootMaskCameraThrottle logging & Low-preset integration (driven without disabling throttle scripts).
        static int s_MaskLoggedId = -1;
        internal static bool LowForceLightMaskOff;
        internal static bool LowDisableShadowMasks;
        internal static int LowPoisonMaskEvery;
        static readonly Dictionary<int, int> s_MaskCamKinds = new Dictionary<int, int>(); // 0=other, 1=shadow, 2=poison

        internal static bool IsMaskThrottleManaged(int camInstanceId)
        {
            return s_MaskCamKinds.ContainsKey(camInstanceId);
        }

        // Optional A-B-B-A harness state (zero overhead when RUBINITE_SWITCH_AB / RUBINITE_SWITCH_WARP unset).
        static string s_AbMode;
        static float s_AbSegSeconds = 10f;
        static int s_AbSegment = -1;
        static float s_AbStartTime = -1f;
        static string s_AbScene;
        static int s_AbSegFrames;
        static float s_AbSegStartReal;
        static int s_AbSettleFrame = -1;
        static bool s_AbTogglingHalfRate;
        static string s_WarpScene;
        static bool s_Warped;
        static bool s_TitleReached;
        static int s_TitleFrame = -1;
        static bool s_RunnerSpawned;

        static string GetEnv(string rubName, string radName)
        {
            string v = Environment.GetEnvironmentVariable(rubName);
            if (!string.IsNullOrEmpty(v)) return v.Trim();
            v = Environment.GetEnvironmentVariable(radName);
            return string.IsNullOrEmpty(v) ? null : v.Trim();
        }

        static bool ParseBool(string raw, bool fallback)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            string s = raw.ToLowerInvariant();
            if (s == "1" || s == "on" || s == "true" || s == "yes") return true;
            if (s == "0" || s == "off" || s == "false" || s == "no") return false;
            return fallback;
        }

        static int ParseInt(string raw, int fallback, int minVal, int maxVal)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            int n;
            if (int.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out n))
                return Mathf.Clamp(n, minVal, maxVal);
            return fallback;
        }

        static float ParseFloat(string raw, float fallback, float minVal, float maxVal)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            float f;
            if (float.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out f))
                return Mathf.Clamp(f, minVal, maxVal);
            return fallback;
        }

        static int ParseMaskMode(string raw, int fallback)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            string s = raw.ToLowerInvariant();
            if (s == "off" || s == "0" || s == "false") return 0;
            if (s == "switch" || s == "on" || s == "true") return -1;
            int n;
            if (int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out n) && n >= 1)
                return n;
            return fallback;
        }

        static void EnsureInit()
        {
            if (s_Installed) return;
            s_Installed = true;

            string target = "pc";
            try { target = Radical.Runtime.Target() ?? "pc"; }
            catch { target = "pc"; }
            s_IsVita = string.Equals(target, "vita", StringComparison.OrdinalIgnoreCase);

            s_LightMaskEvery = ParseInt(GetEnv("RUBINITE_LIGHTMASK_EVERY", "RADICAL_GAME_LIGHTMASK_EVERY"), s_IsVita ? 2 : 1, 1, 8);
            s_LightMaskSnap = ParseFloat(GetEnv("RUBINITE_LIGHTMASK_SNAP", "RADICAL_GAME_LIGHTMASK_SNAP"), s_IsVita ? 1.0f : 0f, 0f, 100f);
            s_FocusThrottle = ParseBool(GetEnv("RUBINITE_FOCUS_THROTTLE", "RADICAL_GAME_FOCUS_THROTTLE"), s_IsVita);
            s_IdleSleep = ParseBool(GetEnv("RUBINITE_IDLE_SLEEP", "RADICAL_GAME_IDLE_SLEEP"), s_IsVita);
            s_AnimHalfRate = ParseBool(GetEnv("RUBINITE_ANIM_HALFRATE", "RADICAL_GAME_ANIM_HALFRATE"), s_IsVita);
            s_MaskEvery = ParseMaskMode(GetEnv("RUBINITE_MASK_THROTTLE", "RADICAL_GAME_MASK_THROTTLE"), s_IsVita ? -1 : 0);
            s_DisableCaustics = ParseBool(GetEnv("RUBINITE_CAUSTIC_DISABLE", "RADICAL_GAME_CAUSTIC_DISABLE"), s_IsVita);
            s_CroppedQuad = ParseBool(GetEnv("RUBINITE_CROPPED_QUAD", "RADICAL_GAME_CROPPED_QUAD"), s_IsVita);
            s_FireBaked = ParseBool(GetEnv("RUBINITE_FIRE_BAKED", "RADICAL_GAME_FIRE_BAKED"), s_IsVita);
            s_FireCrop = ParseBool(GetEnv("RUBINITE_FIRE_CROP", "RADICAL_GAME_FIRE_CROP"), s_IsVita);
            s_RingTolerance = ParseBool(GetEnv("RUBINITE_RING_TOLERANCE", "RADICAL_GAME_RING_TOLERANCE"), s_IsVita);
            s_GameOverSingleRender = ParseBool(GetEnv("RUBINITE_GAMEOVER_SINGLE_RENDER", "RADICAL_GAME_GAMEOVER_SINGLE_RENDER"), s_IsVita);

            string ab = GetEnv("RUBINITE_SWITCH_AB", "RADICAL_GAME_SWITCH_AB");
            if (!string.IsNullOrEmpty(ab))
            {
                string[] parts = ab.Split(':');
                s_AbMode = parts[0].Trim().ToLowerInvariant();
                float secs = 10f;
                if (parts.Length >= 2)
                {
                    float parsed;
                    if (float.TryParse(parts[1], NumberStyles.Float, CultureInfo.InvariantCulture, out parsed) && parsed >= 3f)
                        secs = parsed;
                }
                s_AbSegSeconds = secs;
                s_AbTogglingHalfRate = (s_AbMode == "all" || s_AbMode == "halfrate");
                if (s_AbMode == "all" || s_AbMode == "focus")
                    s_FocusThrottle = true; // Attach throttles at scene start so Enabled can toggle live in A/B.
            }
            s_WarpScene = GetEnv("RUBINITE_SWITCH_WARP", "RADICAL_GAME_SWITCH_WARP");

            SceneManager.sceneLoaded += OnSceneLoaded;

            if ((!string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene)) && !s_RunnerSpawned)
            {
                s_RunnerSpawned = true;
                var host = new GameObject("RubVitaSwitchAb");
                UnityEngine.Object.DontDestroyOnLoad(host);
                host.AddComponent<AbRunner>();
            }

            Debug.Log(
                "RubCompat.VitaSwitchCuts: target=" + target +
                " lightmask_every=" + s_LightMaskEvery +
                " lightmask_snap=" + s_LightMaskSnap.ToString("0.##", CultureInfo.InvariantCulture) +
                " focus_throttle=" + (s_FocusThrottle ? "1" : "0") +
                " idle_sleep=" + (s_IdleSleep ? "1" : "0") +
                " anim_halfrate=" + (s_AnimHalfRate ? "1" : "0") +
                " mask_throttle=" + (s_MaskEvery == 0 ? "off" : (s_MaskEvery < 0 ? "switch" : s_MaskEvery.ToString(CultureInfo.InvariantCulture))) +
                " caustic_disable=" + (s_DisableCaustics ? "1" : "0") +
                " cropped_quad=" + (s_CroppedQuad ? "1" : "0") +
                " fire_baked=" + (s_FireBaked ? "1" : "0") +
                " fire_crop=" + (s_FireCrop ? "1" : "0") +
                " ring_tolerance=" + (s_RingTolerance ? "1" : "0") +
                " gameover_single_render=" + (s_GameOverSingleRender ? "1" : "0") +
                (string.IsNullOrEmpty(s_AbMode) ? "" : " ab=" + s_AbMode + ":" + s_AbSegSeconds.ToString("0.#", CultureInfo.InvariantCulture)));
        }

        public static void Install()
        {
            EnsureInit();
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            s_MainCam = null;
            s_MainCamFrame = -1;
            s_LightMaskStates.Clear();
            s_MaskCamKinds.Clear();
            s_MaskLoggedId = -1;
            if (s_FireBaked) BakeFire(scene.name);
            if (s_FireCrop) CropFireSprites(scene.name);
        }

        static void EnsureFirePropIds()
        {
            if (s_FirePropIdsReady) return;
            s_FirePropIdsReady = true;
            s_IdSize = Shader.PropertyToID("_Size");
            s_IdScale = Shader.PropertyToID("_Scale");
            s_IdOffset = Shader.PropertyToID("_Offset");
            s_IdCircleMaskOffset = Shader.PropertyToID("_CircleMaskOffset");
            s_IdAngle = Shader.PropertyToID("_Angle");
            s_IdYStretch = Shader.PropertyToID("_YStretch");
            s_IdDistortionStrength = Shader.PropertyToID("_DistortionStrength");
            s_IdFireBottomOffset = Shader.PropertyToID("_FireBottomOffset");
            s_IdPixelateAmount = Shader.PropertyToID("_PixelateAmount");
        }

        // RUBINITE_FIRE_CROP: analytically crops full-quad SpriteRenderers using Shader Graphs/Fire(_BakedNoise)
        // to the tight conservative UV rect where flame alpha can be non-zero across all noise n in [0, 1] and
        // FireFXController's _YStretch range. Replaces sr.sprite with a cached Sprite.Create sub-rect + un-clamped
        // pivot that preserves exact world vertex positions and UVs while skipping permanently-transparent pixels.
        static void CropFireSprites(string sceneName)
        {
            EnsureFirePropIds();
            if (s_FireCropCache.Count > 0)
            {
                s_FireCropPruneKeys.Clear();
                foreach (KeyValuePair<FireCropKey, FireCropEntry> kv in s_FireCropCache)
                {
                    if (kv.Value.Material == null || kv.Value.Texture == null ||
                        (kv.Value.HasCrop && kv.Value.Sprite == null))
                        s_FireCropPruneKeys.Add(kv.Key);
                }
                for (int i = 0; i < s_FireCropPruneKeys.Count; i++)
                    s_FireCropCache.Remove(s_FireCropPruneKeys[i]);
                s_FireCropPruneKeys.Clear();
            }

            SpriteRenderer[] renderers = UnityEngine.Object.FindObjectsByType<SpriteRenderer>(
                FindObjectsInactive.Include, FindObjectsSortMode.None);
            int cropped = 0;
            for (int i = 0; i < renderers.Length; i++)
            {
                SpriteRenderer sr = renderers[i];
                if (sr == null || sr.drawMode != SpriteDrawMode.Simple || sr.flipX || sr.flipY) continue;
                Material m = sr.sharedMaterial;
                if (m == null) continue;
                Shader sh = m.shader;
                if (sh == null) continue;
                string shName = sh.name;
                if (shName != "Shader Graphs/Fire_BakedNoise" && shName != "Shader Graphs/Fire") continue;
                Sprite sp = sr.sprite;
                if (sp == null) continue;
                Texture2D tex = sp.texture;
                if (tex == null) continue;
                int texW = tex.width;
                int texH = tex.height;
                if (texW <= 0 || texH <= 0) continue;
                Rect r = sp.rect;
                if (Mathf.Abs(r.x) > 0.5f || Mathf.Abs(r.y) > 0.5f ||
                    Mathf.Abs(r.width - texW) > 0.5f || Mathf.Abs(r.height - texH) > 0.5f)
                    continue;

                float origPivotNormX = r.width > 0f ? sp.pivot.x / r.width : 0.5f;
                float origPivotNormY = r.height > 0f ? sp.pivot.y / r.height : 0.5f;
                float ppu = sp.pixelsPerUnit > 0f ? sp.pixelsPerUnit : 100f;
                var key = new FireCropKey
                {
                    TexId = tex.GetInstanceID(),
                    MatId = m.GetInstanceID(),
                    PpuKey = Mathf.RoundToInt(ppu * 1000f),
                    PivotXKey = Mathf.RoundToInt(origPivotNormX * 10000f),
                    PivotYKey = Mathf.RoundToInt(origPivotNormY * 10000f),
                };

                FireCropEntry entry;
                if (!s_FireCropCache.TryGetValue(key, out entry) || (entry.HasCrop && entry.Sprite == null))
                {
                    Vector4 sz = m.HasProperty(s_IdSize) ? m.GetVector(s_IdSize) : new Vector4(1f, 1f, 0f, 0f);
                    Vector4 sc = m.HasProperty(s_IdScale) ? m.GetVector(s_IdScale) : new Vector4(1f, 1f, 0f, 0f);
                    Vector4 off = m.HasProperty(s_IdOffset) ? m.GetVector(s_IdOffset) : Vector4.zero;
                    Vector4 coff = m.HasProperty(s_IdCircleMaskOffset) ? m.GetVector(s_IdCircleMaskOffset) : Vector4.zero;
                    float ang = m.HasProperty(s_IdAngle) ? m.GetFloat(s_IdAngle) : 0f;
                    float ystr = m.HasProperty(s_IdYStretch) ? m.GetFloat(s_IdYStretch) : 1f;
                    float dist = m.HasProperty(s_IdDistortionStrength) ? m.GetFloat(s_IdDistortionStrength) : 1f;
                    float boff = m.HasProperty(s_IdFireBottomOffset) ? m.GetFloat(s_IdFireBottomOffset) : 1.3f;
                    float pix = m.HasProperty(s_IdPixelateAmount) ? m.GetFloat(s_IdPixelateAmount) : 32f;

                    float u0, v0, u1, v1;
                    float rx, ry, rw, rh, px, py;
                    if (ComputeFireCropUvRect(
                            sz.x, sz.y, sc.x, sc.y, off.x, off.y, coff.x, coff.y, ang,
                            ystr, Mathf.Max(ystr, FireFXControllerYStretchMax), dist, boff, pix,
                            out u0, out v0, out u1, out v1) &&
                        ComputeCroppedSpriteRectAndPivot(
                            texW, texH, origPivotNormX, origPivotNormY, u0, v0, u1, v1,
                            out rx, out ry, out rw, out rh, out px, out py))
                    {
                        Sprite cs = Sprite.Create(tex, new Rect(rx, ry, rw, rh), new Vector2(px, py), ppu);
                        cs.name = sp.name + "_FireCrop";
                        entry = new FireCropEntry { Material = m, Texture = tex, Sprite = cs, HasCrop = true };
                    }
                    else
                    {
                        entry = new FireCropEntry { Material = m, Texture = tex, Sprite = null, HasCrop = false };
                    }
                    s_FireCropCache[key] = entry;
                }

                if (entry.HasCrop && entry.Sprite != null)
                {
                    sr.sprite = entry.Sprite;
                    cropped++;
                }
            }
            if (cropped > 0)
                Debug.Log("RubCompat.VitaSwitchCuts: " + sceneName + ": cropped " + cropped + " fire sprites");
        }

        // RUBINITE_FIRE_BAKED: the procedural flame (Shader Graphs/Fire: two octaves of ALU value noise a pixel) on
        // every loaded material that has it, switched in place to the game's own baked twin, Shader Graphs/Fire_BakedNoise
        // (the same flame mask and bands, the noise from one lookup in FireNoise_Baked), with the template material's
        // noise texture (Resources/FireBakedNoiseTemplate). In place, so every renderer, pool clone, material instance made
        // later and the burning debuff's material fields follow. Run at every scene load: the scene's own materials, its
        // object pools' prefabs and GamePlayCore's (the burning overlay) are loaded by then.
        static void BakeFire(string sceneName)
        {
            if (!s_BakedFireTried)
            {
                s_BakedFireTried = true;
                var template = Resources.Load<Material>("FireBakedNoiseTemplate");
                if (template != null)
                {
                    s_BakedFireShader = template.shader;
                    if (template.HasProperty("_NoiseTex")) s_BakedFireNoise = template.GetTexture("_NoiseTex");
                }
                Debug.Log("RubCompat.VitaSwitchCuts: baked fire template " + (template != null) + ", shader " +
                          (s_BakedFireShader != null ? s_BakedFireShader.name : "none") + ", noise " +
                          (s_BakedFireNoise != null ? s_BakedFireNoise.name : "none"));
            }
            if (s_BakedFireShader == null || s_BakedFireNoise == null) return;
            int n = 0;
            foreach (Material m in Resources.FindObjectsOfTypeAll<Material>())
            {
                if (m == null || m.shader == null || m.shader.name != "Shader Graphs/Fire") continue;
                int queue = m.renderQueue;
                m.shader = s_BakedFireShader;
                m.renderQueue = queue;
                m.SetTexture("_NoiseTex", s_BakedFireNoise);
                n++;
            }
            if (n > 0) Debug.Log("RubCompat.VitaSwitchCuts: " + sceneName + ": " + n + " fire materials baked");
        }

        static Camera MainCamera()
        {
            int frame = FrameClock.Count;
            if (frame != s_MainCamFrame || s_MainCam == null)
            {
                s_MainCam = Camera.main;
                s_MainCamFrame = frame;
            }
            return s_MainCam;
        }

        // Pure decision helper (unit-tested in recovered/tests): decides whether LightMaskCamera should
        // render on `frame` given its last rendered pose, interval `every`, and off-cadence jump threshold `snap`.
        public static bool ShouldRedrawLightMask(
            int frame, int lastFrame, int every, bool targetChanged,
            float dx, float dy, float dz, float dSize, float snap)
        {
            if (targetChanged || lastFrame < 0 || frame < lastFrame) return true;
            if ((frame - lastFrame) >= every) return true;
            if (snap <= 0f)
                return (dx * dx + dy * dy + dz * dz) > 1e-10f || (dSize > 1e-5f || dSize < -1e-5f);
            return (dx * dx + dy * dy + dz * dz) > (snap * snap) || (dSize > 0.25f || dSize < -0.25f);
        }

        // Prepended to SwitchLightMaskCameraThrottle.LateUpdate.
        // Returns true when handled (caller returns early), false to let the game's own LateUpdate run.
        public static bool LightMaskThrottled(Camera lightCamera)
        {
            EnsureInit();
            if (lightCamera == null) return false;
            int id = lightCamera.GetInstanceID();
            LightMaskState st;
            if (LowForceLightMaskOff)
            {
                if (!s_LightMaskStates.TryGetValue(id, out st))
                {
                    st = new LightMaskState();
                    s_LightMaskStates[id] = st;
                }
                st.DisabledByUs = true;
                if (lightCamera.enabled) lightCamera.enabled = false;
                return true;
            }
            if (s_LightMaskEvery <= 1)
            {
                if (s_LightMaskStates.Count > 0 && s_LightMaskStates.TryGetValue(id, out st) && st.DisabledByUs)
                {
                    st.DisabledByUs = false;
                    if (!lightCamera.enabled) lightCamera.enabled = true;
                }
                return false;
            }

            if (!s_LightMaskStates.TryGetValue(id, out st))
            {
                st = new LightMaskState();
                s_LightMaskStates[id] = st;
            }

            Camera main = MainCamera();
            Vector3 pos = st.LastPos;
            float size = st.LastSize;
            float dx = 0f, dy = 0f, dz = 0f, ds = 0f;
            bool noMain = (main == null);
            if (!noMain)
            {
                pos = main.transform.position;
                size = main.orthographicSize;
                if (st.LastFrame >= 0)
                {
                    dx = pos.x - st.LastPos.x;
                    dy = pos.y - st.LastPos.y;
                    dz = pos.z - st.LastPos.z;
                    ds = size - st.LastSize;
                }
            }

            RenderTexture rt = lightCamera.targetTexture;
            int w = rt != null ? rt.width : 0;
            int h = rt != null ? rt.height : 0;
            bool targetChanged = (st.LastFrame < 0 || rt != st.LastTarget || w != st.LastW || h != st.LastH);
            if (targetChanged)
            {
                st.LastTarget = rt;
                st.LastW = w;
                st.LastH = h;
            }

            int frame = FrameClock.Count;
            bool draw = noMain || ShouldRedrawLightMask(
                frame, st.LastFrame, s_LightMaskEvery, targetChanged, dx, dy, dz, ds, s_LightMaskSnap);
            if (draw)
            {
                st.LastFrame = frame;
                st.LastPos = pos;
                st.LastSize = size;
                st.DisabledByUs = false;
            }
            else
            {
                s_LightMaskSkipped++;
                st.DisabledByUs = true;
            }
            if (lightCamera.enabled != draw)
                lightCamera.enabled = draw;
            return true;
        }

        // Called by SwitchFocusBarThrottle.Attach(FocusItem, Animator).
        public static bool FocusThrottle()
        {
            EnsureInit();
            return s_FocusThrottle;
        }

        // Called by SwitchAnimatorIdleSleep.LateUpdate (Unity 6 keepAnimatorStateOnDisable).
        public static void IdleSleep(
            Animator a,
            int idleHash,
            int layer,
            int enabledFrame,
            bool holdAwake,
            bool globalEnabled,
            ref bool sleeping)
        {
            EnsureInit();
            if (!s_IdleSleep || sleeping || holdAwake || !globalEnabled || a == null || !a.isActiveAndEnabled) return;
            if (FrameClock.Count - enabledFrame < 2 || a.IsInTransition(layer)) return;
            AnimatorStateInfo state = a.GetCurrentAnimatorStateInfo(layer);
            if (state.shortNameHash != idleHash && state.fullPathHash != idleHash) return;
            a.keepAnimatorStateOnDisable = true;
            a.enabled = false;
            sleeping = true;
            s_IdleSlept++;
        }

        // Called by SwitchAnimatorHalfRate.Apply.
        public static bool WantAnimatorHalfRate(Animator animator, int interval)
        {
            EnsureInit();
            return s_AnimHalfRate && animator != null && interval > 1;
        }

        // Fast static check prepended to SwitchAnimatorHalfRate.LateUpdate so A/B mode can toggle live.
        public static bool AnimHalfRateToggling()
        {
            return s_AbTogglingHalfRate;
        }

        // Called per entry from PlagueRootMaskCameraThrottle.LateUpdate (reflection-free, uses game's own HasContent).
        public static void MaskThrottleEntry(
            MonoBehaviour self,
            int index,
            Camera cam,
            bool hasContent,
            int componentInterval,
            ref RenderTexture lastTarget,
            ref int lastWidth,
            ref int lastHeight,
            ref bool hadContent)
        {
            EnsureInit();
            if (cam == null) return;
            int camId = cam.GetInstanceID();
            int kind;
            if (!s_MaskCamKinds.TryGetValue(camId, out kind))
            {
                string cname = cam.name;
                if (cname == "ShadowInWaterMaskCamera" || cname == "ShadowInPlatformMaskCamera") kind = 1;
                else if (cname == "PoisonGroundMaskCamera") kind = 2;
                else kind = 0;
                s_MaskCamKinds[camId] = kind;
            }
            if (LowDisableShadowMasks && kind == 1)
            {
                if (cam.enabled) cam.enabled = false;
                return;
            }
            int lowPoisonEvery = (LowPoisonMaskEvery > 0 && kind == 2) ? LowPoisonMaskEvery : 0;
            if (s_MaskEvery == 0 && lowPoisonEvery == 0)
            {
                if (!cam.enabled) cam.enabled = true;
                return;
            }

            int baseEvery = s_MaskEvery == 0 ? 1 : Mathf.Max(1, s_MaskEvery < 0 ? componentInterval : s_MaskEvery);
            int every = lowPoisonEvery > baseEvery ? lowPoisonEvery : baseEvery;
            if (self != null)
            {
                int id = self.GetInstanceID();
                if (s_MaskLoggedId != id)
                {
                    s_MaskLoggedId = id;
                    Debug.Log("RUB_SWITCH mask throttle " + self.gameObject.scene.name + ": every " + every + " frames");
                }
            }

            RenderTexture t = cam.targetTexture;
            int w = t != null ? t.width : 0;
            int h = t != null ? t.height : 0;
            bool changed = (t != lastTarget || w != lastWidth || h != lastHeight);
            if (changed)
            {
                lastTarget = t;
                lastWidth = w;
                lastHeight = h;
            }

            bool due;
            if (!hasContent)
            {
                due = hadContent || changed;
                hadContent = false;
            }
            else
            {
                due = !hadContent || changed || ((FrameClock.Count + index) % every == 0);
                hadContent = true;
            }
            if (cam.enabled != due) cam.enabled = due;
        }

        // Called by PlagueRootCausticDisable.Start.
        public static bool DisableCaustics(bool hideOnSwitch)
        {
            EnsureInit();
            return s_DisableCaustics && hideOnSwitch;
        }

        // EllipsePolygonCollider.EffectiveTolerance (prepended by the VitaSwitchCuts pass): true when the Vita takes the
        // Switch build's rebuild tolerance. The Witch's fire rings rebuild their PolygonCollider2D (an annulus, 29
        // convex pieces) every frame while they grow; the Switch build rebuilds one only when its outline has moved
        // more than its rebuildTolerance (0.2 units in the rings' prefabs) and at most one ring a frame
        // (TryTakeRebuildSlot). Their data asks for that on the Switch only (toleranceSwitchOnly); the Vita takes it too.
        public static bool RingTolerance()
        {
            EnsureInit();
            return s_RingTolerance;
        }

        // Called by SwitchParticleCroppedQuad.Awake (added by the pass; the component's code is compiled out of the PC
        // build). The Switch build drew these particles (the Witch's FlameCircle and FireRipple fire, ~2,000 flames of
        // 5 units on Shader Graphs/Fire_BakedNoise) as the component's mesh: a quad cropped to the flame's part of the
        // billboard (vertices = UV - 0.5, UVs unchanged), 8% of its area, so the same pixels are drawn and the
        // fully transparent rest isn't shaded.
        public static void CroppedQuad(SwitchParticleCroppedQuad self, Mesh croppedQuad)
        {
            EnsureInit();
            if (!s_CroppedQuad || self == null || croppedQuad == null) return;
            var r = self.GetComponent<ParticleSystemRenderer>();
            if (r == null) return;
            r.mesh = croppedQuad;
            r.renderMode = ParticleSystemRenderMode.Mesh;

            if (s_CroppedQuadCount++ < 4)
                Debug.Log("RubCompat.VitaSwitchCuts: cropped quad " + croppedQuad.name + " on " + self.gameObject.name);
        }

        // Restores Switch's GameOverEffect.ApplySingleRender() so Main Camera skips layers already rendered
        // by EffectCamera during the Game Over sequence (avoiding drawing the entire boss arena twice per frame).
        // Matches GameOverEffect.KeepSingleRender's overriddenMainCamera / mainMaskOrigin / mainMaskTarget contract.
        public static void GameOverApplySingleRender(
            Camera effectCamera,
            ref Camera overriddenMainCamera,
            ref int mainMaskOrigin,
            ref int mainMaskTarget)
        {
            EnsureInit();
            if (!s_GameOverSingleRender) return;
            if (effectCamera == null || !effectCamera.isActiveAndEnabled) return;
            Camera main = Camera.main;
            if (main == null || main == effectCamera) return;
            if (overriddenMainCamera != null)
            {
                if (overriddenMainCamera == main)
                {
                    int cur = main.cullingMask;
                    if (cur != mainMaskTarget && cur != mainMaskOrigin)
                        mainMaskOrigin ^= (cur ^ mainMaskTarget);
                    int updatedTarget = ComputeGameOverSingleRenderMask(mainMaskOrigin, effectCamera.cullingMask);
                    mainMaskTarget = updatedTarget;
                    if (main.cullingMask != updatedTarget)
                        main.cullingMask = updatedTarget;
                    return;
                }
                GameOverRestoreSingleRender(ref overriddenMainCamera, ref mainMaskOrigin, ref mainMaskTarget);
            }
            int origin = main.cullingMask;
            int target = ComputeGameOverSingleRenderMask(origin, effectCamera.cullingMask);
            if (target == origin) return;
            overriddenMainCamera = main;
            mainMaskOrigin = origin;
            mainMaskTarget = target;
            main.cullingMask = target;
        }

        // Restores Main Camera's original culling mask (preserving any external layer toggles).
        public static void GameOverRestoreSingleRender(
            ref Camera overriddenMainCamera,
            ref int mainMaskOrigin,
            ref int mainMaskTarget)
        {
            Camera main = overriddenMainCamera;
            int origin = mainMaskOrigin;
            int target = mainMaskTarget;
            overriddenMainCamera = null;
            mainMaskOrigin = 0;
            mainMaskTarget = 0;
            if (main != null)
                main.cullingMask = ComputeGameOverRestoreMask(main.cullingMask, origin, target);
        }

        sealed class AbRunner : MonoBehaviour
        {
            void Update() { TickAb(); }
        }

        static void ApplyAbState(bool on)
        {
            if (s_AbMode == "lightmask" || s_AbMode == "all")
                s_LightMaskEvery = on ? 2 : 1;
            if (s_AbMode == "focus" || s_AbMode == "all")
                SwitchFocusBarThrottle.Enabled = on;
            if (s_AbMode == "idlesleep" || s_AbMode == "all")
            {
                s_IdleSleep = on;
                SwitchAnimatorIdleSleep.GlobalEnabled = on;
            }
            if (s_AbMode == "halfrate" || s_AbMode == "all")
                s_AnimHalfRate = on;
            if (s_AbMode == "maskcam" || s_AbMode == "all")
                s_MaskEvery = on ? -1 : 0;
        }

        static void TickAb()
        {
            string active = SceneManager.GetActiveScene().name ?? "";
            if (!s_TitleReached && string.Equals(active, "TitleMenu", StringComparison.OrdinalIgnoreCase))
            {
                s_TitleReached = true;
                s_TitleFrame = FrameClock.Count;
            }

            if (!s_Warped && !string.IsNullOrEmpty(s_WarpScene) && s_TitleReached && FrameClock.Count >= s_TitleFrame + 90)
            {
                s_Warped = true;
                if (!string.Equals(s_WarpScene, "TitleMenu", StringComparison.OrdinalIgnoreCase))
                {
                    Debug.Log("RUB_SWITCH_WARP loading scene=" + s_WarpScene + " via ApplicationCore.LoadLevel at frame=" + FrameClock.Count);
                    try
                    {
                        PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(s_WarpScene);
                    }
                    catch (Exception e)
                    {
                        Debug.Log("RUB_SWITCH_WARP LoadLevel exception: " + e.Message + "; falling back to SceneManager.LoadScene");
                        SceneManager.LoadScene(s_WarpScene);
                    }
                }
                return;
            }

            if (s_AbScene == null && !string.IsNullOrEmpty(active) && !string.IsNullOrEmpty(s_AbMode))
            {
                bool matchTarget = !string.IsNullOrEmpty(s_WarpScene)
                    ? string.Equals(active, s_WarpScene, StringComparison.OrdinalIgnoreCase)
                    : (!string.Equals(active, "GameStartup", StringComparison.OrdinalIgnoreCase) &&
                       !string.Equals(active, "SceneTransition", StringComparison.OrdinalIgnoreCase) &&
                       !string.Equals(active, "TitleMenu", StringComparison.OrdinalIgnoreCase));
                if (matchTarget)
                {
                    s_AbScene = active;
                    s_AbSettleFrame = FrameClock.Count + 30;
                    s_AbStartTime = -1f;
                    s_AbSegment = -1;
                    s_AbSegFrames = 0;
                    Debug.Log("RUB_SWITCH_AB armed on scene=" + active + " mode=" + s_AbMode + " seg=" + s_AbSegSeconds.ToString("0.#", CultureInfo.InvariantCulture) + "s settle_frame=" + s_AbSettleFrame);
                }
            }
            if (string.IsNullOrEmpty(s_AbMode) || string.IsNullOrEmpty(s_AbScene)) return;
            if (s_AbStartTime < 0f)
            {
                if (s_AbSettleFrame < 0 || FrameClock.Count < s_AbSettleFrame) return;
                s_AbStartTime = Time.realtimeSinceStartup;
            }
            float now = Time.realtimeSinceStartup;
            float elapsed = now - s_AbStartTime;
            int seg = (int)(elapsed / s_AbSegSeconds);
            if (seg != s_AbSegment)
            {
                if (s_AbSegment >= 0 && s_AbSegFrames > 0)
                {
                    float dt = Mathf.Max(0.001f, now - s_AbSegStartReal);
                    float avgMs = (dt * 1000f) / (float)s_AbSegFrames;
                    Debug.Log("RUB_SWITCH_AB_END seg=" + s_AbSegment + " scene=" + s_AbScene +
                        " end_frame=" + FrameClock.Count + " frames=" + s_AbSegFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (s_AbSegFrames / dt).ToString("0.0", CultureInfo.InvariantCulture) +
                        " lm_skip=" + s_LightMaskSkipped + " slept=" + s_IdleSlept);
                }
                if (seg >= 4)
                {
                    Debug.Log("RUB_SWITCH_AB_DONE scene=" + s_AbScene + " mode=" + s_AbMode + " frame=" + FrameClock.Count);
                    s_AbScene = null;
                    Application.Quit();
                    return;
                }
                s_AbSegment = seg;
                s_AbSegFrames = 0;
                s_AbSegStartReal = now;
                int phase = seg % 4;
                bool isB = (phase == 1 || phase == 2);
                ApplyAbState(isB);
                Debug.Log("RUB_SWITCH_AB_START seg=" + seg + " side=" + (isB ? "B(ON)" : "A(OFF)") +
                    " scene=" + s_AbScene + " frame=" + FrameClock.Count +
                    " lm=" + s_LightMaskEvery + " focus=" + (SwitchFocusBarThrottle.Enabled ? "1" : "0") +
                    " sleep=" + (s_IdleSleep ? "1" : "0") + " half=" + (s_AnimHalfRate ? "1" : "0") +
                    " mask=" + s_MaskEvery);
            }
            s_AbSegFrames++;
        }
    }
}
