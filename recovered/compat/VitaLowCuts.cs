// PS Vita Low-preset cosmetic pruning & ParkCosmeticScripts for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Low.cs   (one-camera-flat, grass, glow, ambient, particles)
//   - tools/downgrade/compat/Perf8.cs (ParkCosmeticScripts: EyeMoveController, MoveOnWaterFX)
//
// Visual-only cuts: actors, attacks, hazards and their telegraphs, hit effects, and HUD stay untouched; TitleMenu
// keeps the game's full picture. PC defaults are all OFF (zero hooks, zero tracking, zero runner).
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_LOW_PRESET    = on|off|<parts>  Vita default: "on" (= one-camera-flat,grass,glow,ambient,particles); PC: "off"
//                                            Parts: one-camera, one-camera-flat, light-flat, light-off, ui, aim, masks,
//                                                   grass, glow, ambient, particles
//   RUBINITE_LOW_FLAT      = 0..1            Flat darkness LUT mask share for light-flat (default 0.5)
//   RUBINITE_LOW_SHARE     = 0.05..1         Particle max/emission multiplier for particles part (default 0.5)
//   RUBINITE_COSMETIC_OFF  = 1|0             Park purely cosmetic EyeMoveController / MoveOnWaterFX (Vita 1, PC 0)
//   RUBINITE_LOW_AB        = <mode>:<secs>   Optional in-session A-B-B-A toggler (all, low, cosmetic, or part list; default 10s/seg)
//   RUBINITE_LOW_WARP      = <SceneName>     Optional clean scene warp via ApplicationCore.LoadLevel after TitleMenu

using System;
using System.Collections.Generic;
using System.Globalization;
using BlendModes;
using UnityEngine;
using UnityEngine.LowLevel;
using UnityEngine.PlayerLoop;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaLowCuts
    {
        const string OneCamera = "light-off,ui,aim,masks";
        const string OneCameraFlat = "light-flat,ui,aim,masks";
        const string LowDefault = OneCameraFlat + ",grass,glow,ambient,particles";
        const int PoisonEvery = 6;

        static bool s_Installed;
        static bool s_IsVita;
        static bool s_Hooked;
        static bool s_PostLateHooked;
        static GameObject s_Anchor;

        // Preset flags.
        static string s_PartsText = "off";
        static bool s_Grass, s_Glow, s_Ambient, s_Particles, s_Ui, s_Aim, s_MaskCams;
        static string s_Light = "game"; // game | flat | off
        static float s_Flat = 0.5f;
        static float s_Share = 0.5f;
        static bool s_Suspended; // TitleMenu keeps full visuals

        // ParkCosmeticScripts (EyeMoveController, MoveOnWaterFX).
        static bool s_CosmeticOff;
        static readonly List<Behaviour> s_Parked = new List<Behaviour>();
        static readonly HashSet<int> s_ParkedIds = new HashSet<int>();

        // Deterministic frame-based scan schedule (avoids wall-clock nondeterminism under RADICAL_FIXED_DT).
        static readonly List<int> s_DueFrames = new List<int>();
        static int s_NextPeriodicFrame = int.MaxValue;

        // Incremental root scan scratch (spread over frames when active).
        static readonly List<GameObject> s_ScanRoots = new List<GameObject>();
        static readonly List<int> s_ScanDepths = new List<int>();
        static readonly List<Renderer> s_PendingRenderers = new List<Renderer>();
        static readonly List<ParticleSystem> s_PendingSystems = new List<ParticleSystem>();
        static readonly List<Renderer> s_ScratchRenderers = new List<Renderer>();
        static readonly List<ParticleSystem> s_ScratchSystems = new List<ParticleSystem>();
        static int s_ScanRoot = -1;

        // Tracked mutations (ONLY things disabled/modified by this cut).
        static readonly List<Renderer> s_OffRenderers = new List<Renderer>();
        static readonly HashSet<int> s_OffRendererIds = new HashSet<int>();
        static readonly List<Behaviour> s_OffBehaviours = new List<Behaviour>();
        static readonly HashSet<int> s_OffBehaviourIds = new HashSet<int>();
        sealed class TrackedCamera
        {
            public Camera Cam;
            public bool WasEnabled;
        }
        static readonly List<TrackedCamera> s_OffCameras = new List<TrackedCamera>();
        static readonly HashSet<int> s_OffCameraIds = new HashSet<int>();
        static readonly List<TrackedCamera> s_PoisonCameras = new List<TrackedCamera>();
        static readonly HashSet<int> s_PoisonCameraIds = new HashSet<int>();
        static readonly List<Texture> s_MaskTargets = new List<Texture>();

        sealed class UiFold
        {
            public Camera Ui;
            public Camera Main;
            public int AddedMask;
        }
        static readonly List<UiFold> s_UiFolds = new List<UiFold>();

        sealed class FlatMask
        {
            public AmplifyColorEffect Effect;
            public Texture OriginalTexture;
        }
        static readonly List<FlatMask> s_FlatMasks = new List<FlatMask>();
        static Texture2D s_FlatTexture;

        sealed class CutPs
        {
            public ParticleSystem Ps;
            public int Max;
            public float Rate;
            public float Distance;
            public bool Noise;
        }
        static readonly List<CutPs> s_CutPs = new List<CutPs>();
        static readonly HashSet<int> s_CutPsIds = new HashSet<int>();

        sealed class StoppedPs
        {
            public ParticleSystem Ps;
            public bool WasPlaying;
            public Renderer Renderer;
        }
        static readonly List<StoppedPs> s_StoppedPs = new List<StoppedPs>();
        static readonly HashSet<int> s_StoppedPsIds = new HashSet<int>();

        // Optional A-B-B-A runner & scene warp.
        static string s_AbMode;
        static string s_AbOnPreset = LowDefault;
        static float s_AbSegSeconds = 10f;
        static int s_AbSegment = -1;
        static float s_AbStartTime = -1f;
        static string s_AbScene;
        static int s_AbSegFrames;
        static float s_AbSegStartReal;
        static int s_AbSettleFrame = -1;
        static string s_WarpScene;
        static bool s_Warped;
        static bool s_TitleReached;
        static int s_TitleFrame = -1;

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

        static float ParseFloat(string raw, float fallback, float minVal, float maxVal)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            float f;
            if (float.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out f))
                return Mathf.Clamp(f, minVal, maxVal);
            return fallback;
        }

        static bool ParsePreset(string value)
        {
            bool g = false, w = false, a = false, p = false, u = false, m = false, k = false;
            string l = "game";
            string raw = string.IsNullOrEmpty(value) ? "off" : value.Trim().ToLowerInvariant();
            if (raw == "1" || raw == "true") raw = "on";
            else if (raw == "0" || raw == "false") raw = "off";
            string text = raw == "on" ? LowDefault : raw.Replace('_', '-');
            text = text.Replace("one-camera-flat", OneCameraFlat).Replace("one-camera", OneCamera);
            if (text != "off" && text != "game")
            {
                string[] parts = text.Split(',');
                for (int i = 0; i < parts.Length; i++)
                {
                    string part = parts[i].Trim();
                    if (part.Length == 0) continue;
                    switch (part)
                    {
                        case "grass": g = true; break;
                        case "glow": w = true; break;
                        case "ambient": a = true; break;
                        case "particles": p = true; break;
                        case "light-flat": l = "flat"; break;
                        case "light-off": l = "off"; break;
                        case "ui": u = true; break;
                        case "aim": m = true; break;
                        case "masks": k = true; break;
                        default: return false;
                    }
                }
            }
            s_Grass = g;
            s_Glow = w;
            s_Ambient = a;
            s_Particles = p;
            s_Light = l;
            s_Ui = u;
            s_Aim = m;
            s_MaskCams = k;
            s_PartsText = (text == "game" || text == "off") ? "off" : raw;
            return true;
        }

        static void EnsureHooked()
        {
            if (s_Hooked) return;
            s_Hooked = true;
            s_Anchor = new GameObject("RubVitaLowCuts");
            UnityEngine.Object.DontDestroyOnLoad(s_Anchor);
            s_Anchor.AddComponent<LowCutsRunner>();
            SceneManager.sceneLoaded += OnSceneLoaded;
            ScheduleLoadScans();
        }

        static void EnsureInit()
        {
            if (s_Installed) return;
            s_Installed = true;

            string target = "pc";
            try { target = Radical.Runtime.Target() ?? "pc"; }
            catch { target = "pc"; }
            s_IsVita = string.Equals(target, "vita", StringComparison.OrdinalIgnoreCase);

            s_Flat = ParseFloat(GetEnv("RUBINITE_LOW_FLAT", "RADICAL_GAME_LOW_FLAT"), 0.5f, 0f, 1f);
            s_Share = ParseFloat(GetEnv("RUBINITE_LOW_SHARE", "RADICAL_GAME_LOW_SHARE"), 0.5f, 0.05f, 1f);
            s_CosmeticOff = ParseBool(GetEnv("RUBINITE_COSMETIC_OFF", "RADICAL_GAME_COSMETIC_OFF"), s_IsVita);

            string presetRaw = GetEnv("RUBINITE_LOW_PRESET", "RADICAL_GAME_LOW_PRESET");
            if (string.IsNullOrEmpty(presetRaw)) presetRaw = s_IsVita ? "on" : "off";
            if (!ParsePreset(presetRaw))
            {
                Debug.Log("RubCompat.VitaLowCuts: invalid preset '" + presetRaw + "', falling back to off");
                ParsePreset("off");
            }

            string ab = GetEnv("RUBINITE_LOW_AB", "RADICAL_GAME_LOW_AB");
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
                if (s_AbMode != "all" && s_AbMode != "low" && s_AbMode != "cosmetic")
                    s_AbOnPreset = s_AbMode;
            }
            s_WarpScene = GetEnv("RUBINITE_LOW_WARP", "RADICAL_GAME_LOW_WARP");

            bool needHook = s_PartsText != "off" || !string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene);
            if (needHook)
                EnsureHooked();

            Debug.Log(
                "RubCompat.VitaLowCuts: target=" + target +
                " preset=" + s_PartsText +
                " cosmetic_off=" + (s_CosmeticOff ? "1" : "0") +
                " flat=" + s_Flat.ToString("0.##", CultureInfo.InvariantCulture) +
                " share=" + s_Share.ToString("0.##", CultureInfo.InvariantCulture));
        }

        public static void Install()
        {
            EnsureInit();
        }

        // ---- 1. ParkCosmeticScripts (EyeMoveController, MoveOnWaterFX) ----

        public static bool ParkCosmetic(MonoBehaviour behaviour)
        {
            if (!s_Installed) EnsureInit();
            if (!s_CosmeticOff || behaviour == null) return false;
            behaviour.enabled = false;
            if (s_ParkedIds.Add(behaviour.GetInstanceID()))
                s_Parked.Add(behaviour);
            return true;
        }

        static void UnparkCosmetics()
        {
            for (int i = 0; i < s_Parked.Count; i++)
                if (s_Parked[i] != null) s_Parked[i].enabled = true;
            s_Parked.Clear();
            s_ParkedIds.Clear();
        }

        // ---- 2. Low-preset scene scans ----

        static void ScheduleLoadScans()
        {
            int f = Time.frameCount;
            s_DueFrames.Clear();
            s_DueFrames.Add(f + 5);
            s_DueFrames.Add(f + 60);
            s_DueFrames.Add(f + 180);
            s_DueFrames.Add(f + 360);
            s_NextPeriodicFrame = f + 120;
        }

        static bool IsTitleSceneLoaded()
        {
            Scene s = SceneManager.GetSceneByName("TitleMenu");
            return s.IsValid() && s.isLoaded;
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return;

            // Prune destroyed parked cosmetic references.
            for (int i = s_Parked.Count - 1; i >= 0; i--)
                if (s_Parked[i] == null) s_Parked.RemoveAt(i);

            if (string.Equals(scene.name, "TitleMenu", StringComparison.OrdinalIgnoreCase))
            {
                s_Suspended = true;
                RevertLow();
                s_DueFrames.Clear();
                s_NextPeriodicFrame = Time.frameCount + 60;
                return;
            }

            s_Suspended = false;
            PruneDeadTracked();
            if (s_PartsText != "off")
                ScheduleLoadScans();
        }

        static void PruneDeadTracked()
        {
            for (int i = s_OffRenderers.Count - 1; i >= 0; i--)
                if (s_OffRenderers[i] == null) s_OffRenderers.RemoveAt(i);
            for (int i = s_OffBehaviours.Count - 1; i >= 0; i--)
                if (s_OffBehaviours[i] == null) s_OffBehaviours.RemoveAt(i);
            for (int i = s_OffCameras.Count - 1; i >= 0; i--)
                if (s_OffCameras[i].Cam == null) s_OffCameras.RemoveAt(i);
            for (int i = s_PoisonCameras.Count - 1; i >= 0; i--)
                if (s_PoisonCameras[i].Cam == null) s_PoisonCameras.RemoveAt(i);
            for (int i = s_UiFolds.Count - 1; i >= 0; i--)
                if (s_UiFolds[i].Ui == null || s_UiFolds[i].Main == null) s_UiFolds.RemoveAt(i);
            for (int i = s_FlatMasks.Count - 1; i >= 0; i--)
                if (s_FlatMasks[i].Effect == null) s_FlatMasks.RemoveAt(i);
            for (int i = s_CutPs.Count - 1; i >= 0; i--)
                if (s_CutPs[i].Ps == null) s_CutPs.RemoveAt(i);
            for (int i = s_StoppedPs.Count - 1; i >= 0; i--)
                if (s_StoppedPs[i].Ps == null) s_StoppedPs.RemoveAt(i);
            for (int i = s_MaskTargets.Count - 1; i >= 0; i--)
                if (s_MaskTargets[i] == null) s_MaskTargets.RemoveAt(i);
        }

        static void ScanAll(bool immediate)
        {
            if (s_PartsText == "off" || s_Suspended) return;
            ScanCameras();
            Reassert();

            s_ScanRoots.Clear();
            s_ScanDepths.Clear();
            s_PendingRenderers.Clear();
            s_PendingSystems.Clear();

            if (!(s_Grass || s_Glow || s_MaskTargets.Count > 0 || s_Ambient || s_Particles))
            {
                s_ScanRoot = -1;
                return;
            }

            for (int i = 0; i < SceneManager.sceneCount; i++)
                AddSceneRoots(SceneManager.GetSceneAt(i));
            if (s_Anchor != null)
                AddSceneRoots(s_Anchor.scene);

            s_ScanRoot = 0;
            if (immediate)
            {
                while (s_ScanRoot >= 0)
                    ScanStep(int.MaxValue);
            }
            else
            {
                ScanStep(64);
            }
        }

        static void AddSceneRoots(Scene scene)
        {
            if (!scene.IsValid() || !scene.isLoaded) return;
            GameObject[] roots = scene.GetRootGameObjects();
            for (int i = 0; i < roots.Length; i++)
            {
                s_ScanRoots.Add(roots[i]);
                s_ScanDepths.Add(0);
            }
        }

        static void ScanStep(int maxItems)
        {
            if (s_ScanRoot < 0) return;
            int done = 0;
            while (done < maxItems && (s_ScanRoot < s_ScanRoots.Count || s_PendingRenderers.Count > 0 || s_PendingSystems.Count > 0))
            {
                done++;
                if (s_PendingRenderers.Count > 0)
                {
                    int last = s_PendingRenderers.Count - 1;
                    Renderer r = s_PendingRenderers[last];
                    s_PendingRenderers.RemoveAt(last);
                    if (r != null) ProcessRenderer(r);
                    continue;
                }
                if (s_PendingSystems.Count > 0)
                {
                    int last = s_PendingSystems.Count - 1;
                    ParticleSystem ps = s_PendingSystems[last];
                    s_PendingSystems.RemoveAt(last);
                    if (ps != null) ProcessParticleSystem(ps);
                    continue;
                }
                GameObject root = s_ScanRoots[s_ScanRoot];
                int depth = s_ScanDepths[s_ScanRoot];
                s_ScanRoot++;
                if (root != null) ExpandRoot(root, depth);
            }

            if (s_ScanRoot >= s_ScanRoots.Count && s_PendingRenderers.Count == 0 && s_PendingSystems.Count == 0)
            {
                s_ScanRoots.Clear();
                s_ScanDepths.Clear();
                s_ScanRoot = -1;
            }
        }

        static void ExpandRoot(GameObject root, int depth)
        {
            Transform t = root.transform;
            bool needRend = s_Grass || s_Glow || s_MaskTargets.Count > 0;
            bool needPs = s_Ambient || s_Particles;
            if (depth < 2 && t.childCount > 4)
            {
                for (int i = 0; i < t.childCount; i++)
                {
                    s_ScanRoots.Add(t.GetChild(i).gameObject);
                    s_ScanDepths.Add(depth + 1);
                }
                if (needRend)
                {
                    s_ScratchRenderers.Clear();
                    root.GetComponents(s_ScratchRenderers);
                    for (int i = 0; i < s_ScratchRenderers.Count; i++) s_PendingRenderers.Add(s_ScratchRenderers[i]);
                    s_ScratchRenderers.Clear();
                }
                if (needPs)
                {
                    s_ScratchSystems.Clear();
                    root.GetComponents(s_ScratchSystems);
                    for (int i = 0; i < s_ScratchSystems.Count; i++) s_PendingSystems.Add(s_ScratchSystems[i]);
                    s_ScratchSystems.Clear();
                }
                return;
            }
            if (needRend)
            {
                s_ScratchRenderers.Clear();
                root.GetComponentsInChildren(true, s_ScratchRenderers);
                for (int i = 0; i < s_ScratchRenderers.Count; i++) s_PendingRenderers.Add(s_ScratchRenderers[i]);
                s_ScratchRenderers.Clear();
            }
            if (needPs)
            {
                s_ScratchSystems.Clear();
                root.GetComponentsInChildren(true, s_ScratchSystems);
                for (int i = 0; i < s_ScratchSystems.Count; i++) s_PendingSystems.Add(s_ScratchSystems[i]);
                s_ScratchSystems.Clear();
            }
        }

        static bool ContainsCI(string text, string part)
        {
            return text != null && text.IndexOf(part, StringComparison.OrdinalIgnoreCase) >= 0;
        }

        static void DisableRenderer(Renderer r)
        {
            if (r == null || !r.enabled) return;
            int id = r.GetInstanceID();
            if (!s_OffRendererIds.Add(id)) return;
            r.enabled = false;
            s_OffRenderers.Add(r);
        }

        static void DisableBehaviour(Behaviour b)
        {
            if (b == null || !b.enabled) return;
            int id = b.GetInstanceID();
            if (!s_OffBehaviourIds.Add(id)) return;
            b.enabled = false;
            s_OffBehaviours.Add(b);
        }

        static void ProcessRenderer(Renderer r)
        {
            if (r == null || s_OffRendererIds.Contains(r.GetInstanceID())) return;
            Material m = r.sharedMaterial;
            string shader = (m != null && m.shader != null) ? m.shader.name : "";

            if (s_Grass && shader == "2DxFX/Standard/GrassFX")
            {
                DisableRenderer(r);
                _2dxFX_GrassFX grassComp = r.GetComponent<_2dxFX_GrassFX>();
                if (grassComp != null) DisableBehaviour(grassComp);
                return;
            }

            if (s_MaskTargets.Count > 0 && m != null && m.HasProperty("_MaskTex"))
            {
                Texture maskTex = m.GetTexture("_MaskTex");
                if (maskTex != null && s_MaskTargets.Contains(maskTex))
                {
                    DisableRenderer(r);
                    return;
                }
            }

            if (s_Glow && IsGlow(r, shader))
            {
                DisableRenderer(r);
                BlendModeEffect bm = r.GetComponent<BlendModeEffect>();
                if (bm != null) DisableBehaviour(bm);
            }
        }

        static bool IsGlow(Renderer r, string shader)
        {
            string name = r.name;
            if (!(r is ParticleSystemRenderer) && shader.StartsWith("BlendModes/", StringComparison.Ordinal) && !ContainsCI(name, "mask"))
            {
                string layer = r.sortingLayerName;
                if (layer == "Near" || layer == "Background" || layer == "Far")
                    return true;
            }
            if (!(r is SpriteRenderer) || r.gameObject.layer == 5) return false;
            bool named = ContainsCI(name, "light") || ContainsCI(name, "glow") || ContainsCI(name, "fade_circle") || ContainsCI(name, "FadeCircle");
            if (!named || ContainsCI(name, "mask")) return false;
            for (Transform t = r.transform.parent; t != null; t = t.parent)
                if (t.GetComponent<Camera>() != null) return false;
            if (shader.StartsWith("BlendModes/", StringComparison.Ordinal)) return true;
            if (r.GetComponent<BlendModeEffect>() != null) return true;
            SpriteRenderer sr = (SpriteRenderer)r;
            string sprite = sr.sprite != null ? sr.sprite.name : "";
            return ContainsCI(sprite, "light_fade") || ContainsCI(sprite, "fade_circle") || ContainsCI(sprite, "light_mask");
        }

        static bool IsAmbientParticle(ParticleSystem ps)
        {
            string name = ps.name;
            bool named = name.StartsWith("Scene_Particle", StringComparison.Ordinal) ||
                         ContainsCI(name, "DustInAir") ||
                         ContainsCI(name, "Cloud_Particle") ||
                         name.StartsWith("LightParticle", StringComparison.Ordinal) ||
                         name.StartsWith("LigjtParticle", StringComparison.Ordinal) ||
                         ContainsCI(name, "Ambient");
            if (!named) return false;
            for (Transform t = ps.transform; t != null; t = t.parent)
            {
                string tn = t.name;
                if (tn.EndsWith("(Clone)", StringComparison.Ordinal) ||
                    tn.StartsWith("Objectpool", StringComparison.Ordinal) ||
                    ContainsCI(tn, "Fire"))
                    return false;
            }
            return true;
        }

        static void ProcessParticleSystem(ParticleSystem ps)
        {
            if (ps == null) return;
            int id = ps.GetInstanceID();
            if (s_CutPsIds.Contains(id) || s_StoppedPsIds.Contains(id)) return;
            if (ps.gameObject.layer == 5) return;
            for (Transform t = ps.transform; t != null; t = t.parent)
                if (t.GetComponent<Canvas>() != null) return;

            ParticleSystemRenderer psr = ps.GetComponent<ParticleSystemRenderer>();
            if (IsAmbientParticle(ps))
            {
                if (!s_Ambient) return;
                var st = new StoppedPs
                {
                    Ps = ps,
                    WasPlaying = ps.isPlaying,
                    Renderer = (psr != null && psr.enabled) ? psr : null,
                };
                ps.Stop(false, ParticleSystemStopBehavior.StopEmittingAndClear);
                if (st.Renderer != null) st.Renderer.enabled = false;
                s_StoppedPs.Add(st);
                s_StoppedPsIds.Add(id);
                return;
            }

            if (!s_Particles) return;
            ParticleSystem.MainModule main = ps.main;
            ParticleSystem.EmissionModule emission = ps.emission;
            ParticleSystem.NoiseModule noise = ps.noise;
            var cut = new CutPs
            {
                Ps = ps,
                Max = main.maxParticles,
                Rate = emission.rateOverTimeMultiplier,
                Distance = emission.rateOverDistanceMultiplier,
                Noise = noise.enabled,
            };
            main.maxParticles = Mathf.Max(1, Mathf.CeilToInt(cut.Max * s_Share));
            emission.rateOverTimeMultiplier = cut.Rate * s_Share;
            emission.rateOverDistanceMultiplier = cut.Distance * s_Share;
            if (cut.Noise) noise.enabled = false;
            s_CutPs.Add(cut);
            s_CutPsIds.Add(id);
        }

        static void KeepCameraOff(Camera c)
        {
            if (c == null) return;
            int id = c.GetInstanceID();
            if (s_OffCameraIds.Add(id))
                s_OffCameras.Add(new TrackedCamera { Cam = c, WasEnabled = c.enabled });
            if (c.enabled) c.enabled = false;
        }

        static void ScanCameras()
        {
            if (s_Light == "game" && !s_Ui && !s_Aim && !s_MaskCams) return;
            Camera[] cams = Resources.FindObjectsOfTypeAll<Camera>();
            for (int i = 0; i < cams.Length; i++)
            {
                Camera c = cams[i];
                if (c == null || !c.gameObject.scene.IsValid()) continue;
                string parent = c.transform.parent != null ? c.transform.parent.name : "";
                string cname = c.name;

                if (cname == "LightMaskCamera")
                {
                    if (s_Light != "game") KeepCameraOff(c);
                }
                else if (cname == "UICamera" && s_Ui && c.targetTexture == null && c.transform.parent != null)
                {
                    Camera owner = c.transform.parent.GetComponent<Camera>();
                    if (owner == null || owner.targetTexture != null) continue;
                    bool exists = false;
                    for (int k = 0; k < s_UiFolds.Count; k++)
                        if (s_UiFolds[k].Ui == c) { exists = true; break; }
                    if (exists) continue;
                    int added = c.cullingMask & ~owner.cullingMask;
                    owner.cullingMask |= added;
                    s_UiFolds.Add(new UiFold { Ui = c, Main = owner, AddedMask = added });
                    if (c.enabled) c.enabled = false;
                }
                else if (s_Light != "game" && cname.StartsWith("AmplifyColor_", StringComparison.Ordinal) &&
                         cname != "AmplifyColor_Dark" && c.cullingMask == 0 && c.targetTexture == null &&
                         parent != "TransitionObj" && !parent.StartsWith("AimingEffectCore", StringComparison.Ordinal))
                {
                    KeepCameraOff(c);
                }
                else if (s_Aim && (cname == "MaskCamera" || cname == "AmplifyColor") &&
                         parent.StartsWith("AimingEffectCore", StringComparison.Ordinal))
                {
                    KeepCameraOff(c);
                }
                else if (s_MaskCams && (cname == "ShadowInWaterMaskCamera" || cname == "ShadowInPlatformMaskCamera"))
                {
                    KeepCameraOff(c);
                    if (c.targetTexture != null && !s_MaskTargets.Contains(c.targetTexture))
                        s_MaskTargets.Add(c.targetTexture);
                }
                else if (s_MaskCams && cname == "PoisonGroundMaskCamera")
                {
                    if (s_PoisonCameraIds.Add(c.GetInstanceID()))
                        s_PoisonCameras.Add(new TrackedCamera { Cam = c, WasEnabled = c.enabled });
                }
                else if (cname == "AmplifyColor_Dark" && s_Light != "game")
                {
                    AmplifyColorEffect effect = c.GetComponent<AmplifyColorEffect>();
                    if (effect == null) continue;
                    if (s_Light == "off")
                    {
                        DisableBehaviour(effect);
                        if (c.enabled) KeepCameraOff(c);
                    }
                    else if (s_Light == "flat")
                    {
                        bool exists = false;
                        for (int k = 0; k < s_FlatMasks.Count; k++)
                            if (s_FlatMasks[k].Effect == effect) { exists = true; break; }
                        if (!exists)
                        {
                            if (s_FlatTexture == null)
                            {
                                s_FlatTexture = new Texture2D(4, 4, TextureFormat.RGBA32, false);
                                Color grey = new Color(s_Flat, s_Flat, s_Flat, s_Flat);
                                Color[] pixels = new Color[16];
                                for (int p = 0; p < 16; p++) pixels[p] = grey;
                                s_FlatTexture.SetPixels(pixels);
                                s_FlatTexture.Apply(false, true);
                                s_FlatTexture.name = "RubLowFlatMask";
                            }
                            s_FlatMasks.Add(new FlatMask { Effect = effect, OriginalTexture = effect.MaskTexture });
                            effect.MaskTexture = s_FlatTexture;
                        }
                    }
                }
            }
            if (s_Light != "game")
            {
                SwitchLightMaskCameraThrottle[] lts = Resources.FindObjectsOfTypeAll<SwitchLightMaskCameraThrottle>();
                for (int i = 0; i < lts.Length; i++)
                {
                    SwitchLightMaskCameraThrottle t = lts[i];
                    if (t != null && t.gameObject.scene.IsValid()) DisableBehaviour(t);
                }
            }
            if (s_MaskCams)
            {
                PlagueRootMaskCameraThrottle[] mts = Resources.FindObjectsOfTypeAll<PlagueRootMaskCameraThrottle>();
                for (int i = 0; i < mts.Length; i++)
                {
                    PlagueRootMaskCameraThrottle t = mts[i];
                    if (t != null && t.gameObject.scene.IsValid()) DisableBehaviour(t);
                }
            }
        }

        static void Reassert()
        {
            for (int i = 0; i < s_OffRenderers.Count; i++)
                if (s_OffRenderers[i] != null && s_OffRenderers[i].enabled) s_OffRenderers[i].enabled = false;
            for (int i = 0; i < s_OffBehaviours.Count; i++)
                if (s_OffBehaviours[i] != null && s_OffBehaviours[i].enabled) s_OffBehaviours[i].enabled = false;
            for (int i = 0; i < s_StoppedPs.Count; i++)
                if (s_StoppedPs[i].Renderer != null && s_StoppedPs[i].Renderer.enabled) s_StoppedPs[i].Renderer.enabled = false;
        }

        static void KeepCameras()
        {
            if (s_Suspended) return;
            for (int i = s_OffCameras.Count - 1; i >= 0; i--)
            {
                Camera c = s_OffCameras[i].Cam;
                if (c == null) s_OffCameras.RemoveAt(i);
                else if (c.enabled) c.enabled = false;
            }
            for (int i = s_UiFolds.Count - 1; i >= 0; i--)
            {
                UiFold f = s_UiFolds[i];
                if (f.Ui == null || f.Main == null) { s_UiFolds.RemoveAt(i); continue; }
                if (f.Ui.enabled) f.Ui.enabled = false;
                if ((f.Main.cullingMask & f.AddedMask) != f.AddedMask) f.Main.cullingMask |= f.AddedMask;
            }
            bool drawPoison = (Time.frameCount % PoisonEvery) == 0;
            for (int i = s_PoisonCameras.Count - 1; i >= 0; i--)
            {
                Camera c = s_PoisonCameras[i].Cam;
                if (c == null) s_PoisonCameras.RemoveAt(i);
                else if (c.enabled != drawPoison && c.gameObject.activeInHierarchy) c.enabled = drawPoison;
            }
        }

        static void RevertLow()
        {
            for (int i = 0; i < s_OffRenderers.Count; i++)
                if (s_OffRenderers[i] != null) s_OffRenderers[i].enabled = true;
            s_OffRenderers.Clear();
            s_OffRendererIds.Clear();

            for (int i = 0; i < s_OffBehaviours.Count; i++)
                if (s_OffBehaviours[i] != null) s_OffBehaviours[i].enabled = true;
            s_OffBehaviours.Clear();
            s_OffBehaviourIds.Clear();

            for (int i = 0; i < s_OffCameras.Count; i++)
                if (s_OffCameras[i].Cam != null && s_OffCameras[i].WasEnabled) s_OffCameras[i].Cam.enabled = true;
            s_OffCameras.Clear();
            s_OffCameraIds.Clear();

            for (int i = 0; i < s_PoisonCameras.Count; i++)
                if (s_PoisonCameras[i].Cam != null && s_PoisonCameras[i].WasEnabled) s_PoisonCameras[i].Cam.enabled = true;
            s_PoisonCameras.Clear();
            s_PoisonCameraIds.Clear();

            for (int i = 0; i < s_UiFolds.Count; i++)
            {
                UiFold f = s_UiFolds[i];
                if (f.Main != null) f.Main.cullingMask &= ~f.AddedMask;
                if (f.Ui != null) f.Ui.enabled = true;
            }
            s_UiFolds.Clear();

            for (int i = 0; i < s_FlatMasks.Count; i++)
                if (s_FlatMasks[i].Effect != null) s_FlatMasks[i].Effect.MaskTexture = s_FlatMasks[i].OriginalTexture;
            s_FlatMasks.Clear();

            for (int i = 0; i < s_CutPs.Count; i++)
            {
                CutPs c = s_CutPs[i];
                if (c.Ps == null) continue;
                ParticleSystem.MainModule main = c.Ps.main;
                ParticleSystem.EmissionModule emission = c.Ps.emission;
                ParticleSystem.NoiseModule noise = c.Ps.noise;
                main.maxParticles = c.Max;
                emission.rateOverTimeMultiplier = c.Rate;
                emission.rateOverDistanceMultiplier = c.Distance;
                noise.enabled = c.Noise;
            }
            s_CutPs.Clear();
            s_CutPsIds.Clear();

            for (int i = 0; i < s_StoppedPs.Count; i++)
            {
                StoppedPs s = s_StoppedPs[i];
                if (s.Renderer != null) s.Renderer.enabled = true;
                if (s.Ps != null && s.WasPlaying && s.Ps.gameObject.activeInHierarchy) s.Ps.Play(false);
            }
            s_StoppedPs.Clear();
            s_StoppedPsIds.Clear();

            s_MaskTargets.Clear();
            s_ScanRoots.Clear();
            s_ScanDepths.Clear();
            s_PendingRenderers.Clear();
            s_PendingSystems.Clear();
            s_ScanRoot = -1;
        }

        // ---- Runner & optional A-B-B-A harness ----

        static void EnsurePostLateHook()
        {
            if (s_PostLateHooked) return;
            try
            {
                PlayerLoopSystem root = PlayerLoop.GetCurrentPlayerLoop();
                PlayerLoopSystem[] systems = root.subSystemList;
                if (systems == null) return;
                for (int i = 0; i < systems.Length; i++)
                {
                    if (systems[i].type == typeof(PostLateUpdate))
                    {
                        PlayerLoopSystem[] sub = systems[i].subSystemList;
                        int len = sub != null ? sub.Length : 0;
                        PlayerLoopSystem[] next = new PlayerLoopSystem[len + 1];
                        next[0] = new PlayerLoopSystem
                        {
                            type = typeof(LowCutsRunner),
                            updateDelegate = KeepCameras,
                        };
                        for (int j = 0; j < len; j++) next[j + 1] = sub[j];
                        systems[i].subSystemList = next;
                        root.subSystemList = systems;
                        PlayerLoop.SetPlayerLoop(root);
                        s_PostLateHooked = true;
                        return;
                    }
                }
            }
            catch (Exception e)
            {
                Debug.Log("RubCompat.VitaLowCuts: PostLateUpdate hook skipped (" + e.Message + ")");
                s_PostLateHooked = true;
            }
        }

        [DefaultExecutionOrder(32000)]
        sealed class LowCutsRunner : MonoBehaviour
        {
            void Update() { TickUpdate(); }
            void LateUpdate() { if (!s_PostLateHooked) KeepCameras(); }
        }

        static void ApplyAbState(bool on)
        {
            bool doLow = (s_AbMode != "cosmetic");
            bool doCos = (s_AbMode == "all" || s_AbMode == "cosmetic");

            if (doLow)
            {
                RevertLow();
                ParsePreset(on ? s_AbOnPreset : "off");
                if (on && !s_Suspended) ScanAll(true);
            }
            if (doCos)
            {
                s_CosmeticOff = on;
                if (!on) UnparkCosmetics();
            }
        }

        static void TickUpdate()
        {
            int frame = Time.frameCount;
            if (!s_PostLateHooked && frame >= 5) EnsurePostLateHook();

            if (s_Suspended)
            {
                if (frame >= s_NextPeriodicFrame)
                {
                    s_NextPeriodicFrame = frame + 60;
                    if (!IsTitleSceneLoaded())
                    {
                        s_Suspended = false;
                        if (s_PartsText != "off") ScheduleLoadScans();
                    }
                }
            }
            else if (s_PartsText != "off")
            {
                bool due = false;
                for (int i = s_DueFrames.Count - 1; i >= 0; i--)
                {
                    if (frame >= s_DueFrames[i])
                    {
                        s_DueFrames.RemoveAt(i);
                        due = true;
                    }
                }
                if (due && IsTitleSceneLoaded())
                {
                    s_Suspended = true;
                    RevertLow();
                    s_DueFrames.Clear();
                }
                else if (due)
                {
                    ScanAll(false);
                }
                else if (s_ScanRoot >= 0)
                {
                    ScanStep(64);
                }
                else if (frame >= s_NextPeriodicFrame)
                {
                    s_NextPeriodicFrame = frame + 120;
                    ScanCameras();
                    Reassert();
                }
            }

            if (string.IsNullOrEmpty(s_AbMode) && string.IsNullOrEmpty(s_WarpScene)) return;

            float now = Time.realtimeSinceStartup;
            string active = SceneManager.GetActiveScene().name ?? "";
            if (!s_TitleReached && string.Equals(active, "TitleMenu", StringComparison.OrdinalIgnoreCase))
            {
                s_TitleReached = true;
                s_TitleFrame = frame;
            }
            if (!s_Warped && !string.IsNullOrEmpty(s_WarpScene) && s_TitleReached && frame >= s_TitleFrame + 90)
            {
                s_Warped = true;
                if (!string.Equals(s_WarpScene, "TitleMenu", StringComparison.OrdinalIgnoreCase))
                {
                    Debug.Log("RUB_LOW_WARP loading scene=" + s_WarpScene + " via ApplicationCore.LoadLevel at frame=" + frame);
                    try
                    {
                        PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(s_WarpScene);
                    }
                    catch (Exception e)
                    {
                        Debug.Log("RUB_LOW_WARP LoadLevel exception: " + e.Message + "; falling back to SceneManager.LoadScene");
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
                    s_AbSettleFrame = frame + 30;
                    s_AbStartTime = -1f;
                    s_AbSegment = -1;
                    s_AbSegFrames = 0;
                    Debug.Log("RUB_LOW_AB armed on scene=" + active + " mode=" + s_AbMode +
                        " seg=" + s_AbSegSeconds.ToString("0.#", CultureInfo.InvariantCulture) + "s settle_frame=" + s_AbSettleFrame);
                }
            }

            if (string.IsNullOrEmpty(s_AbMode) || string.IsNullOrEmpty(s_AbScene)) return;
            if (s_AbStartTime < 0f)
            {
                if (s_AbSettleFrame < 0 || frame < s_AbSettleFrame) return;
                s_AbStartTime = now;
            }

            int seg = (int)((now - s_AbStartTime) / s_AbSegSeconds);
            if (seg != s_AbSegment)
            {
                if (s_AbSegment >= 0 && s_AbSegFrames > 0)
                {
                    float dt = Mathf.Max(0.001f, now - s_AbSegStartReal);
                    float avgMs = (dt * 1000f) / (float)s_AbSegFrames;
                    Debug.Log("RUB_LOW_AB_END seg=" + s_AbSegment + " scene=" + s_AbScene +
                        " end_frame=" + frame + " frames=" + s_AbSegFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (s_AbSegFrames / dt).ToString("0.0", CultureInfo.InvariantCulture));
                }
                if (seg >= 4)
                {
                    Debug.Log("RUB_LOW_AB_DONE scene=" + s_AbScene + " mode=" + s_AbMode + " frame=" + frame);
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
                Debug.Log("RUB_LOW_AB_START seg=" + seg + " side=" + (isB ? "B(ON)" : "A(OFF)") +
                    " scene=" + s_AbScene + " frame=" + frame +
                    " offR=" + s_OffRenderers.Count + " offB=" + s_OffBehaviours.Count +
                    " offC=" + (s_OffCameras.Count + s_UiFolds.Count) +
                    " cutPs=" + s_CutPs.Count + " stopPs=" + s_StoppedPs.Count);
            }
            s_AbSegFrames++;
        }
    }
}
