// PS Vita Low-preset cosmetic pruning & ParkCosmeticScripts for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Low.cs   (independently switchable parts: lighting-flat, ui-fold, aim, shadows/masks, glow, ambient, particles, grass)
//   - tools/downgrade/compat/Perf8.cs (ParkCosmeticScripts: EyeMoveController, MoveOnWaterFX)
//
// Visual-only cuts: actors, attacks, hazards and their telegraphs, hit effects, grass (owned by ShareGrass),
// FocusAiming cue, HUD/UICamera grading, TitleMenu, and game lighting outside NestlingLevel stay untouched by default.
// PC defaults are all OFF (zero hooks, zero tracking, zero runner).
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_LOW_PRESET    = on|off|<parts>  Vita default: "on" (= glow,ambient,light-nestling); PC: "off"
//                                            Independently switchable parts:
//                                              glow, ambient,
//                                              light-nestling (flat LUT + LightMask off in NestlingLevel only),
//                                              light-flat / lighting-flat / lighting (opt-in global flat LUT + LightMask off),
//                                              light-off (opt-in global), ui / ui-fold (opt-in), aim (opt-in),
//                                              masks / shadows (opt-in), particles (opt-in), grass (opt-in),
//                                              one-camera, one-camera-flat
//   RUBINITE_LOW_FLAT      = 0..1            Flat darkness LUT mask share for light-flat (default 0.5)
//   RUBINITE_LOW_SHARE     = 0.05..1         Particle max/emission multiplier for decorative allowlist (default 0.5)
//   RUBINITE_LOW_DUMP_GLOW = 1|0             Log full hierarchy path of every hidden glow renderer (default 0)
//   RUBINITE_COSMETIC_OFF  = 1|0             Park purely cosmetic EyeMoveController / MoveOnWaterFX (opt-in; default 0)
//   RUBINITE_LOW_AB        = <mode>:<secs>   Optional in-session A-B-B-A toggler (all, low, cosmetic, or part list; default 10s/seg)
//   RUBINITE_LOW_WARP      = <SceneName>     Optional clean scene warp via ApplicationCore.LoadLevel after TitleMenu

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using BlendModes;
using UnityEngine;
using UnityEngine.LowLevel;
using UnityEngine.PlayerLoop;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static partial class VitaLowCuts
    {
        const int PoisonEvery = 6;

        static bool s_Installed;
        static bool s_IsVita;
        static bool s_Hooked;
        static bool s_PostLateHooked;
        static GameObject s_Anchor;

        // Preset flags.
        static PresetConfig s_Config = new PresetConfig { Light = "game", PartsText = "off" };
        static float s_Flat = 0.5f;
        static float s_Share = 0.5f;
        static bool s_DumpGlow;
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
        static readonly Camera[] s_ActiveCamBuf = new Camera[16];
        static int s_ScanRoot = -1;
        static double s_ScanMs;
        static int s_ScanFrames;
        static string s_ScanScene = "";

        // Tracked mutations (ONLY active items actually disabled/modified by this cut).
        struct TrackedRenderer
        {
            public Renderer Renderer;
            public int Id;
        }
        struct TrackedBehaviour
        {
            public Behaviour Behaviour;
            public int Id;
            public bool IsLight;
        }
        static readonly List<TrackedRenderer> s_OffRenderers = new List<TrackedRenderer>();
        static readonly HashSet<int> s_OffRendererIds = new HashSet<int>();
        static readonly List<TrackedBehaviour> s_OffBehaviours = new List<TrackedBehaviour>();
        static readonly HashSet<int> s_OffBehaviourIds = new HashSet<int>();

        sealed class TrackedCamera
        {
            public Camera Cam;
            public int Id;
            public bool WasEnabled;
            public bool IsAimGate;
            public bool IsLightCam;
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
            public int Id;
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
            public int Id;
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

        // ---- Init & wiring ----

        static bool ParsePreset(string value)
        {
            PresetConfig parsed;
            if (!TryParsePreset(value, out parsed)) return false;
            s_Config = parsed;
            return true;
        }

        static string CurrentSceneName()
        {
            string active = SceneManager.GetActiveScene().name ?? "";
            if (!string.IsNullOrEmpty(active) &&
                !string.Equals(active, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return active;
            for (int i = SceneManager.sceneCount - 1; i >= 0; i--)
            {
                Scene sc = SceneManager.GetSceneAt(i);
                if (!sc.IsValid() || !sc.isLoaded) continue;
                string n = sc.name ?? "";
                if (!string.IsNullOrEmpty(n) &&
                    !string.Equals(n, "SceneTransition", StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(n, "GameStartup", StringComparison.OrdinalIgnoreCase))
                    return n;
            }
            return active;
        }

        static string EffectiveLightMode(string sceneOverride)
        {
            string sc = !string.IsNullOrEmpty(sceneOverride) ? sceneOverride : CurrentSceneName();
            return ResolveEffectiveLightMode(s_Config.Light, sc, s_Suspended);
        }

        static void SyncSwitchThrottleFlags(string sceneOverride)
        {
            bool active = s_Config.PartsText != "off" && !s_Suspended;
            string effLight = active ? EffectiveLightMode(sceneOverride) : "game";
            VitaSwitchCuts.LowForceLightMaskOff = active && effLight != "game";
            VitaSwitchCuts.LowDisableShadowMasks = active && s_Config.MaskCams;
            VitaSwitchCuts.LowPoisonMaskEvery = (active && s_Config.MaskCams) ? PoisonEvery : 0;
        }

        static void RevertLightState()
        {
            VitaSwitchCuts.LowForceLightMaskOff = false;

            for (int i = 0; i < s_FlatMasks.Count; i++)
                if (s_FlatMasks[i].Effect != null) s_FlatMasks[i].Effect.MaskTexture = s_FlatMasks[i].OriginalTexture;
            s_FlatMasks.Clear();

            for (int i = s_OffCameras.Count - 1; i >= 0; i--)
            {
                TrackedCamera tc = s_OffCameras[i];
                if (!tc.IsLightCam) continue;
                if (tc.Cam != null && tc.WasEnabled)
                    tc.Cam.enabled = true;
                s_OffCameraIds.Remove(tc.Id);
                s_OffCameras.RemoveAt(i);
            }

            for (int i = s_OffBehaviours.Count - 1; i >= 0; i--)
            {
                TrackedBehaviour tb = s_OffBehaviours[i];
                if (!tb.IsLight) continue;
                if (tb.Behaviour != null && ShouldRestoreOnRevert(true, tb.Behaviour.enabled, tb.Behaviour.gameObject.activeInHierarchy))
                    tb.Behaviour.enabled = true;
                s_OffBehaviourIds.Remove(tb.Id);
                s_OffBehaviours.RemoveAt(i);
            }
        }

        static void LogLightState(string sceneName)
        {
            string sc = !string.IsNullOrEmpty(sceneName) ? sceneName : CurrentSceneName();
            string effLight = (s_Config.PartsText != "off" && !s_Suspended) ? EffectiveLightMode(sc) : "game";
            string lmState = "none";
            string lutName = "none";
            int flatLut = 0;
            int n = Camera.GetAllCameras(s_ActiveCamBuf);
            for (int i = 0; i < n; i++)
            {
                Camera c = s_ActiveCamBuf[i];
                s_ActiveCamBuf[i] = null;
                if (c == null) continue;
                if (c.name == "LightMaskCamera")
                    lmState = c.enabled ? "on" : "off";
                else if (c.name == "AmplifyColor_Dark")
                {
                    AmplifyColorEffect eff = c.GetComponent<AmplifyColorEffect>();
                    if (eff != null)
                    {
                        lutName = eff.MaskTexture != null ? eff.MaskTexture.name : "null";
                        if (s_FlatTexture != null && eff.MaskTexture == s_FlatTexture)
                            flatLut = 1;
                    }
                }
            }
            if (lmState == "none")
            {
                for (int i = 0; i < s_OffCameras.Count; i++)
                {
                    Camera c = s_OffCameras[i].Cam;
                    if (c != null && c.name == "LightMaskCamera")
                    {
                        lmState = c.enabled ? "on" : "off";
                        break;
                    }
                }
            }
            Debug.Log("RUB_LOW light scene=" + sc +
                " mode=" + effLight +
                " lightMask=" + lmState +
                " maskTex=" + lutName +
                " flatLut=" + flatLut +
                " switchOff=" + (VitaSwitchCuts.LowForceLightMaskOff ? "1" : "0") +
                " frame=" + Time.frameCount);
        }

        static void EnsureHooked()
        {
            if (s_Hooked) return;
            s_Hooked = true;
            s_Anchor = new GameObject("RubVitaLowCuts");
            UnityEngine.Object.DontDestroyOnLoad(s_Anchor);
            s_Anchor.AddComponent<LowCutsRunner>();
            SceneManager.sceneLoaded += OnSceneLoaded;
            SceneManager.sceneUnloaded += OnSceneUnloaded;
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
            s_DumpGlow = ParseBool(GetEnv("RUBINITE_LOW_DUMP_GLOW", "RADICAL_GAME_LOW_DUMP_GLOW"), false);
            s_CosmeticOff = ResolveDefaultCosmeticOff(s_IsVita, GetEnv("RUBINITE_COSMETIC_OFF", "RADICAL_GAME_COSMETIC_OFF"));

            string presetRaw = ResolveDefaultPreset(s_IsVita, GetEnv("RUBINITE_LOW_PRESET", "RADICAL_GAME_LOW_PRESET"));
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

            SyncSwitchThrottleFlags(null);

            if (NeedsHook(s_Config, s_AbMode, s_WarpScene))
                EnsureHooked();

            Debug.Log(
                "RubCompat.VitaLowCuts: target=" + target +
                " preset=" + s_Config.PartsText +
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
            // Safety guard: never park a script if any Collider2D sits under the transform(s) it moves.
            if (behaviour.GetComponentInChildren<Collider2D>(true) != null) return false;
            EyeMoveController eye = behaviour as EyeMoveController;
            if (eye != null && eye.pupil != null && eye.pupil.GetComponentInChildren<Collider2D>(true) != null)
                return false;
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

        static void OnSceneUnloaded(Scene scene)
        {
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return;
            if (string.Equals(scene.name, FlatLightDefaultScene, StringComparison.OrdinalIgnoreCase) &&
                s_Config.Light == "flat-nestling")
            {
                RevertLightState();
                SyncSwitchThrottleFlags(null);
            }
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return;

            for (int i = s_Parked.Count - 1; i >= 0; i--)
                if (s_Parked[i] == null) s_Parked.RemoveAt(i);

            if (string.Equals(scene.name, "TitleMenu", StringComparison.OrdinalIgnoreCase))
            {
                s_Suspended = true;
                RevertLow();
                LogLightState("TitleMenu");
                s_DueFrames.Clear();
                s_NextPeriodicFrame = Time.frameCount + 60;
                return;
            }

            s_Suspended = false;
            PruneDeadTracked();
            if (EffectiveLightMode(scene.name) == "game")
                RevertLightState();
            SyncSwitchThrottleFlags(scene.name);
            if (s_Config.PartsText != "off")
                ScheduleLoadScans();
        }

        static void PruneDeadTracked()
        {
            for (int i = s_OffRenderers.Count - 1; i >= 0; i--)
            {
                if (s_OffRenderers[i].Renderer == null)
                {
                    s_OffRendererIds.Remove(s_OffRenderers[i].Id);
                    s_OffRenderers.RemoveAt(i);
                }
            }
            for (int i = s_OffBehaviours.Count - 1; i >= 0; i--)
            {
                if (s_OffBehaviours[i].Behaviour == null)
                {
                    s_OffBehaviourIds.Remove(s_OffBehaviours[i].Id);
                    s_OffBehaviours.RemoveAt(i);
                }
            }
            for (int i = s_OffCameras.Count - 1; i >= 0; i--)
            {
                if (s_OffCameras[i].Cam == null)
                {
                    s_OffCameraIds.Remove(s_OffCameras[i].Id);
                    s_OffCameras.RemoveAt(i);
                }
            }
            for (int i = s_PoisonCameras.Count - 1; i >= 0; i--)
            {
                if (s_PoisonCameras[i].Cam == null)
                {
                    s_PoisonCameraIds.Remove(s_PoisonCameras[i].Id);
                    s_PoisonCameras.RemoveAt(i);
                }
            }
            for (int i = s_UiFolds.Count - 1; i >= 0; i--)
                if (s_UiFolds[i].Ui == null || s_UiFolds[i].Main == null) s_UiFolds.RemoveAt(i);
            for (int i = s_FlatMasks.Count - 1; i >= 0; i--)
                if (s_FlatMasks[i].Effect == null) s_FlatMasks.RemoveAt(i);
            for (int i = s_CutPs.Count - 1; i >= 0; i--)
            {
                if (s_CutPs[i].Ps == null)
                {
                    s_CutPsIds.Remove(s_CutPs[i].Id);
                    s_CutPs.RemoveAt(i);
                }
            }
            for (int i = s_StoppedPs.Count - 1; i >= 0; i--)
            {
                if (s_StoppedPs[i].Ps == null)
                {
                    s_StoppedPsIds.Remove(s_StoppedPs[i].Id);
                    s_StoppedPs.RemoveAt(i);
                }
            }
            for (int i = s_MaskTargets.Count - 1; i >= 0; i--)
                if (s_MaskTargets[i] == null) s_MaskTargets.RemoveAt(i);
        }

        // If the game explicitly turned a tracked renderer or behaviour back on, relinquish ownership
        // instead of fighting it (never re-hide, and don't touch it on revert).
        static void RelinquishGameReenabled()
        {
            for (int i = s_OffRenderers.Count - 1; i >= 0; i--)
            {
                Renderer r = s_OffRenderers[i].Renderer;
                if (r == null || r.enabled)
                {
                    s_OffRendererIds.Remove(s_OffRenderers[i].Id);
                    s_OffRenderers.RemoveAt(i);
                }
            }
            for (int i = s_OffBehaviours.Count - 1; i >= 0; i--)
            {
                Behaviour b = s_OffBehaviours[i].Behaviour;
                if (b == null || b.enabled)
                {
                    s_OffBehaviourIds.Remove(s_OffBehaviours[i].Id);
                    s_OffBehaviours.RemoveAt(i);
                }
            }
        }

        static void ScanAll(bool immediate)
        {
            if (s_Config.PartsText == "off" || s_Suspended) return;
            long t0 = System.Diagnostics.Stopwatch.GetTimestamp();
            s_ScanScene = CurrentSceneName();
            s_ScanFrames = 0;

            if (EffectiveLightMode(s_ScanScene) == "game")
                RevertLightState();
            SyncSwitchThrottleFlags(s_ScanScene);
            ScanCameras(true);
            RelinquishGameReenabled();

            s_ScanRoots.Clear();
            s_ScanDepths.Clear();
            s_PendingRenderers.Clear();
            s_PendingSystems.Clear();

            if (!(s_Config.Grass || s_Config.Glow || s_MaskTargets.Count > 0 || s_Config.Ambient || s_Config.Particles))
            {
                s_ScanRoot = -1;
                double camMs = (System.Diagnostics.Stopwatch.GetTimestamp() - t0) * 1000.0 / System.Diagnostics.Stopwatch.Frequency;
                LogScanDone(camMs, 1);
                return;
            }

            for (int i = 0; i < SceneManager.sceneCount; i++)
                AddSceneRoots(SceneManager.GetSceneAt(i));
            if (s_Anchor != null)
                AddSceneRoots(s_Anchor.scene);

            s_ScanMs = (System.Diagnostics.Stopwatch.GetTimestamp() - t0) * 1000.0 / System.Diagnostics.Stopwatch.Frequency;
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

        static void LogScanDone(double ms, int frames)
        {
            CultureInfo inv = CultureInfo.InvariantCulture;
            Debug.Log("RUB_LOW scan scene=" + s_ScanScene +
                " preset=" + s_Config.PartsText +
                " offR=" + s_OffRenderers.Count +
                " offB=" + s_OffBehaviours.Count +
                " offC=" + (s_OffCameras.Count + s_UiFolds.Count) +
                " cutPs=" + s_CutPs.Count +
                " stopPs=" + s_StoppedPs.Count +
                " ms=" + ms.ToString("0.00", inv) +
                " frames=" + frames +
                " frame=" + Time.frameCount);
            LogLightState(s_ScanScene);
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
            long t0 = System.Diagnostics.Stopwatch.GetTimestamp();
            s_ScanFrames++;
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

            s_ScanMs += (System.Diagnostics.Stopwatch.GetTimestamp() - t0) * 1000.0 / System.Diagnostics.Stopwatch.Frequency;
            if (s_ScanRoot >= s_ScanRoots.Count && s_PendingRenderers.Count == 0 && s_PendingSystems.Count == 0)
            {
                s_ScanRoots.Clear();
                s_ScanDepths.Clear();
                s_ScanRoot = -1;
                LogScanDone(s_ScanMs, s_ScanFrames);
            }
        }

        static void ExpandRoot(GameObject root, int depth)
        {
            // Never descend into pooled / cloned hierarchies (attacks, hazards, hit FX).
            if (IsExcludedHierarchyName(root.name)) return;

            Transform t = root.transform;
            bool needRend = s_Config.Grass || s_Config.Glow || s_MaskTargets.Count > 0;
            bool needPs = s_Config.Ambient || s_Config.Particles;
            if (depth < 2 && t.childCount > 4)
            {
                for (int i = 0; i < t.childCount; i++)
                {
                    GameObject ch = t.GetChild(i).gameObject;
                    if (IsExcludedHierarchyName(ch.name)) continue;
                    s_ScanRoots.Add(ch);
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
                root.GetComponentsInChildren(false, s_ScratchRenderers);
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

        static string FullPath(Transform t)
        {
            var parts = new List<string>();
            for (Transform cur = t; cur != null; cur = cur.parent)
                parts.Add(cur.name);
            var sb = new StringBuilder();
            for (int i = parts.Count - 1; i >= 0; i--)
            {
                if (sb.Length > 0) sb.Append('/');
                sb.Append(parts[i]);
            }
            return sb.ToString();
        }

        static bool DisableRenderer(Renderer r)
        {
            if (r == null || !r.enabled || !r.gameObject.activeInHierarchy) return false;
            int id = r.GetInstanceID();
            if (!s_OffRendererIds.Add(id)) return false;
            r.enabled = false;
            s_OffRenderers.Add(new TrackedRenderer { Renderer = r, Id = id });
            return true;
        }

        static bool DisableBehaviour(Behaviour b, bool isLight)
        {
            if (b == null || !b.enabled || !b.gameObject.activeInHierarchy) return false;
            int id = b.GetInstanceID();
            if (!s_OffBehaviourIds.Add(id)) return false;
            b.enabled = false;
            s_OffBehaviours.Add(new TrackedBehaviour { Behaviour = b, Id = id, IsLight = isLight });
            return true;
        }

        static bool IsExcludedRendererHierarchy(Renderer r)
        {
            for (Transform t = r.transform; t != null; t = t.parent)
            {
                if (IsExcludedHierarchyName(t.name)) return true;
                if (t.GetComponent<Camera>() != null ||
                    t.GetComponent<Canvas>() != null ||
                    t.GetComponent<Collider2D>() != null ||
                    t.GetComponent<PooledObject>() != null ||
                    t.GetComponent<EnemyCoreBase>() != null ||
                    t.GetComponent<PlayerCore>() != null ||
                    t.GetComponent<Combustion_Debuff>() != null ||
                    t.GetComponent<HurtFxGrabApplier>() != null)
                    return true;
            }
            return r.GetComponentInChildren<Collider2D>(true) != null;
        }

        static void ProcessRenderer(Renderer r)
        {
            if (r == null || !r.enabled || !r.gameObject.activeInHierarchy) return;
            if (s_OffRendererIds.Contains(r.GetInstanceID())) return;
            Material m = r.sharedMaterial;
            string shader = (m != null && m.shader != null) ? m.shader.name : "";

            // Opt-in only (removed from Vita LowDefault; ShareGrass owns grass on Vita).
            // Hide by renderer only: never disable _2dxFX_GrassFX (its OnDisable/OnEnable swaps & leaks materials).
            if (s_Config.Grass && shader == "2DxFX/Standard/GrassFX")
            {
                DisableRenderer(r);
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

            if (s_Config.Glow && IsGlow(r, shader))
            {
                if (DisableRenderer(r))
                {
                    BlendModeEffect bm = r.GetComponent<BlendModeEffect>();
                    if (bm != null) DisableBehaviour(bm, false);
                    if (s_DumpGlow)
                    {
                        Debug.Log("RUB_LOW_GLOW " + r.gameObject.scene.name + " | " +
                            FullPath(r.transform) + " | " + shader + " | " + r.sortingLayerName);
                    }
                }
            }
        }

        static bool IsGlow(Renderer r, string shader)
        {
            SpriteRenderer sr = r as SpriteRenderer;
            bool isSr = sr != null;
            bool isPsr = r is ParticleSystemRenderer;
            string spriteName = (isSr && sr.sprite != null) ? sr.sprite.name : "";
            // Cheap name/layer/shader pre-check before hierarchy walk.
            if (!ShouldHideGlow(r.name, r.sortingLayerName, shader, spriteName, isSr, isPsr,
                    r.GetComponent<BlendModeEffect>() != null, r.gameObject.layer, false))
                return false;
            return !IsExcludedRendererHierarchy(r);
        }

        static void ProcessParticleSystem(ParticleSystem ps)
        {
            if (ps == null) return;
            int id = ps.GetInstanceID();
            if (s_CutPsIds.Contains(id) || s_StoppedPsIds.Contains(id)) return;

            ParticleSystem.MainModule main = ps.main;
            bool nonNoneStop = main.stopAction != ParticleSystemStopAction.None;
            bool isUiOrCanvas = ps.gameObject.layer == 5;
            bool hasExcludedComp = false;
            bool hasExcludedName = false;
            bool hasFireAncestor = false;
            Transform root = ps.transform;

            for (Transform t = ps.transform; t != null; t = t.parent)
            {
                root = t;
                string tn = t.name;
                if (IsExcludedHierarchyName(tn)) { hasExcludedName = true; break; }
                if (ContainsCI(tn, "Fire")) hasFireAncestor = true;
                if (t.GetComponent<Canvas>() != null) { isUiOrCanvas = true; break; }
                if (t.GetComponent<PoisonSmoke>() != null ||
                    t.GetComponent<DoThingMatchParticle>() != null ||
                    t.GetComponent<Combustion_Debuff>() != null ||
                    t.GetComponent<EllipseParticleCountControl>() != null ||
                    t.GetComponent<ParticleLimiter>() != null ||
                    t.GetComponent<PooledObject>() != null ||
                    t.GetComponent<Collider2D>() != null ||
                    t.GetComponent<EnemyCoreBase>() != null ||
                    t.GetComponent<PlayerCore>() != null ||
                    t.GetComponent<HurtFxGrabApplier>() != null)
                {
                    hasExcludedComp = true;
                    break;
                }
            }
            if (!hasExcludedComp && !hasExcludedName && !isUiOrCanvas && ps.GetComponentInChildren<Collider2D>(true) != null)
                hasExcludedComp = true;

            bool isAmbient;
            if (!ShouldCutParticle(ps.name, root != null ? root.name : "", hasExcludedComp, hasExcludedName,
                    hasFireAncestor, isUiOrCanvas, nonNoneStop, s_Config.Ambient, s_Config.Particles, out isAmbient))
                return;

            if (isAmbient)
            {
                ParticleSystemRenderer psr = ps.GetComponent<ParticleSystemRenderer>();
                var st = new StoppedPs
                {
                    Ps = ps,
                    Id = id,
                    WasPlaying = ps.isPlaying,
                    Renderer = (psr != null && psr.enabled) ? psr : null,
                };
                // Safe: nonNoneStop is guaranteed false above, so Stop() cannot trigger Disable/Destroy.
                ps.Stop(false, ParticleSystemStopBehavior.StopEmittingAndClear);
                if (st.Renderer != null) st.Renderer.enabled = false;
                s_StoppedPs.Add(st);
                s_StoppedPsIds.Add(id);
                return;
            }

            ParticleSystem.EmissionModule emission = ps.emission;
            ParticleSystem.NoiseModule noise = ps.noise;
            var cut = new CutPs
            {
                Ps = ps,
                Id = id,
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

        static void KeepCameraOff(Camera c, bool isAimGate, bool isLightCam)
        {
            if (c == null) return;
            int id = c.GetInstanceID();
            if (s_OffCameraIds.Add(id))
                s_OffCameras.Add(new TrackedCamera { Cam = c, Id = id, WasEnabled = c.enabled, IsAimGate = isAimGate, IsLightCam = isLightCam });
            if (c.enabled) c.enabled = false;
        }

        static void InspectCamera(Camera c, string effLight)
        {
            if (c == null || !c.gameObject.scene.IsValid()) return;
            string parent = c.transform.parent != null ? c.transform.parent.name : "";
            string cname = c.name;

            if (cname == "LightMaskCamera")
            {
                if (effLight != "game") KeepCameraOff(c, false, true);
            }
            else if (cname == "UICamera" && s_Config.Ui && c.targetTexture == null && c.transform.parent != null)
            {
                Camera owner = c.transform.parent.GetComponent<Camera>();
                if (owner == null || owner.targetTexture != null) return;
                for (int k = 0; k < s_UiFolds.Count; k++)
                    if (s_UiFolds[k].Ui == c) return;
                int added = c.cullingMask & ~owner.cullingMask;
                owner.cullingMask |= added;
                s_UiFolds.Add(new UiFold { Ui = c, Main = owner, AddedMask = added });
                if (c.enabled) c.enabled = false;
            }
            else if (effLight != "game" && cname.StartsWith("AmplifyColor_", StringComparison.Ordinal) &&
                     cname != "AmplifyColor_Dark" && c.cullingMask == 0 && c.targetTexture == null &&
                     parent != "TransitionObj" && !parent.StartsWith("AimingEffectCore", StringComparison.Ordinal))
            {
                KeepCameraOff(c, false, true);
            }
            else if (s_Config.Aim && (cname == "MaskCamera" || cname == "AmplifyColor") &&
                     parent.StartsWith("AimingEffectCore", StringComparison.Ordinal))
            {
                KeepCameraOff(c, true, false);
            }
            else if (s_Config.MaskCams && (cname == "ShadowInWaterMaskCamera" || cname == "ShadowInPlatformMaskCamera"))
            {
                KeepCameraOff(c, false, false);
                if (c.targetTexture != null && !s_MaskTargets.Contains(c.targetTexture))
                    s_MaskTargets.Add(c.targetTexture);
            }
            else if (s_Config.MaskCams && cname == "PoisonGroundMaskCamera")
            {
                // Managed PlagueRootMaskCameraThrottle cameras are driven through VitaSwitchCuts.MaskThrottleEntry
                // (preserving hasContent). Only track unmanaged PoisonGroundMaskCameras here as a fallback.
                int id = c.GetInstanceID();
                if (!VitaSwitchCuts.IsMaskThrottleManaged(id) && s_PoisonCameraIds.Add(id))
                    s_PoisonCameras.Add(new TrackedCamera { Cam = c, Id = id, WasEnabled = c.enabled, IsAimGate = false, IsLightCam = false });
            }
            else if (cname == "AmplifyColor_Dark" && effLight != "game")
            {
                AmplifyColorEffect effect = c.GetComponent<AmplifyColorEffect>();
                if (effect == null) return;
                if (effLight == "off")
                {
                    DisableBehaviour(effect, true);
                    if (c.enabled) KeepCameraOff(c, false, true);
                }
                else if (effLight == "flat")
                {
                    for (int k = 0; k < s_FlatMasks.Count; k++)
                        if (s_FlatMasks[k].Effect == effect) return;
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

        static void ScanCameras(bool includeInactive)
        {
            string effLight = EffectiveLightMode(null);
            if (effLight == "game")
                RevertLightState();
            if (effLight == "game" && !s_Config.Ui && !s_Config.Aim && !s_Config.MaskCams) return;
            if (includeInactive)
            {
                Camera[] cams = Resources.FindObjectsOfTypeAll<Camera>();
                for (int i = 0; i < cams.Length; i++)
                    InspectCamera(cams[i], effLight);
            }
            else
            {
                int n = Camera.GetAllCameras(s_ActiveCamBuf);
                for (int i = 0; i < n; i++)
                {
                    InspectCamera(s_ActiveCamBuf[i], effLight);
                    s_ActiveCamBuf[i] = null;
                }
            }
        }

        static void KeepCameras()
        {
            if (s_Suspended) return;
            for (int i = s_OffCameras.Count - 1; i >= 0; i--)
            {
                Camera c = s_OffCameras[i].Cam;
                if (c == null)
                {
                    s_OffCameraIds.Remove(s_OffCameras[i].Id);
                    s_OffCameras.RemoveAt(i);
                }
                else if (c.enabled) c.enabled = false;
            }
            for (int i = s_UiFolds.Count - 1; i >= 0; i--)
            {
                UiFold f = s_UiFolds[i];
                if (f.Ui == null || f.Main == null) { s_UiFolds.RemoveAt(i); continue; }
                if (f.Ui.enabled) f.Ui.enabled = false;
                if ((f.Main.cullingMask & f.AddedMask) != f.AddedMask) f.Main.cullingMask |= f.AddedMask;
            }
            if (s_PoisonCameras.Count > 0)
            {
                bool drawPoison = (Time.frameCount % PoisonEvery) == 0;
                for (int i = s_PoisonCameras.Count - 1; i >= 0; i--)
                {
                    TrackedCamera tc = s_PoisonCameras[i];
                    if (tc.Cam == null || VitaSwitchCuts.IsMaskThrottleManaged(tc.Id))
                    {
                        s_PoisonCameraIds.Remove(tc.Id);
                        s_PoisonCameras.RemoveAt(i);
                    }
                    else if (tc.Cam.enabled != drawPoison && tc.Cam.gameObject.activeInHierarchy)
                    {
                        tc.Cam.enabled = drawPoison;
                    }
                }
            }
        }

        static void RevertLow()
        {
            VitaSwitchCuts.LowForceLightMaskOff = false;
            VitaSwitchCuts.LowDisableShadowMasks = false;
            VitaSwitchCuts.LowPoisonMaskEvery = 0;

            for (int i = 0; i < s_OffRenderers.Count; i++)
            {
                Renderer r = s_OffRenderers[i].Renderer;
                if (r != null && ShouldRestoreOnRevert(true, r.enabled, r.gameObject.activeInHierarchy))
                    r.enabled = true;
            }
            s_OffRenderers.Clear();
            s_OffRendererIds.Clear();

            for (int i = 0; i < s_OffBehaviours.Count; i++)
            {
                Behaviour b = s_OffBehaviours[i].Behaviour;
                if (b != null && ShouldRestoreOnRevert(true, b.enabled, b.gameObject.activeInHierarchy))
                    b.enabled = true;
            }
            s_OffBehaviours.Clear();
            s_OffBehaviourIds.Clear();

            for (int i = 0; i < s_OffCameras.Count; i++)
            {
                TrackedCamera tc = s_OffCameras[i];
                if (tc.Cam != null && !tc.IsAimGate && tc.WasEnabled)
                    tc.Cam.enabled = true;
            }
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
                if (s.Renderer != null && ShouldRestoreOnRevert(true, s.Renderer.enabled, s.Renderer.gameObject.activeInHierarchy))
                    s.Renderer.enabled = true;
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
                SyncSwitchThrottleFlags(null);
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
                        SyncSwitchThrottleFlags(null);
                        if (s_Config.PartsText != "off") ScheduleLoadScans();
                    }
                }
            }
            else if (s_Config.PartsText != "off")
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
                    ScanCameras(false);
                    RelinquishGameReenabled();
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
