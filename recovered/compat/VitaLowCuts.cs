// PS Vita Low-preset cosmetic pruning & ParkCosmeticScripts for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Low.cs   (independently switchable parts: lighting-flat, ui-fold, aim, shadows/masks, glow, ambient, particles, grass)
//   - tools/downgrade/compat/Perf8.cs (ParkCosmeticScripts: EyeMoveController, MoveOnWaterFX)
//
// Visual-only cuts: actors, attacks, hazards and their telegraphs (e.g. OutWaterFX), grass (owned by ShareGrass),
// FocusAiming cue, HUD/UICamera grading, TitleMenu, and game lighting outside NestlingLevel stay untouched by default.
// PC defaults are all OFF (zero hooks, zero tracking, zero runner).
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_LOW_PRESET         = on|off|<parts>  Vita default: "on" (= glow,ambient,light-nestling,aim-ui,particles,bursts,distort,
//                                                 slice-water,mask-wave,overlay-cull,mesh-particles); PC: "off"
//                                                 Independently switchable parts:
//                                                   glow, ambient (cosmetic env emitters + undrawable Vita distortion shaders),
//                                                   particles (decorative allowlist density + NoiseModule off),
//                                                   bursts / particle-bursts (lighter pooled blood/hit/splash/wake bursts; telegraphs untouched),
//                                                   mesh-particles / mesh-ps (low-poly swirl mesh substitute + per-system triangle-budget
//                                                   emission cap for 3D Mesh ParticleSystems; VitaLowMeshParticles.cs),
//                                                   light-nestling (flat LUT + LightMask off in NestlingLevel only),
//                                                   aim-ui (replace AimingEffectCore MaskCamera + AmplifyColor + PostProcessVolume with UICamera overlay),
//                                                   distort / static-distort (large AllIn1 DISTORT_ON scene overlays draw
//                                                   without the distortion; VitaLowDistort.cs),
//                                                   slice-water (the slice screen's second render draws water without
//                                                   caustics; VitaLowSlice.cs),
//                                                   mask-wave (lights drawn only into light masks keep their shape
//                                                   without the 2DxFX distortion wave; VitaLowMaskWave.cs),
//                                                   light-flat / lighting-flat / lighting (opt-in global flat LUT + LightMask off),
//                                                   light-off (opt-in global), ui / ui-fold (opt-in), aim (opt-in full-off),
//                                                   masks / shadows (opt-in), grass (opt-in),
//                                                   one-camera, one-camera-flat
//   RUBINITE_LOW_FLAT           = 0..1            Flat darkness LUT mask share for light-flat (default 0.5)
//   RUBINITE_LOW_SHARE          = 0.05..1         Particle max/emission multiplier for decorative allowlist (default 0.5)
//   RUBINITE_LOW_BURST_SHARE    = 0.1..1          Particle max/emission/burst multiplier for pooled burst/wake allowlist (default 0.4)
//   RUBINITE_LOW_DUMP_GLOW      = 1|0             Log full hierarchy path of every hidden glow renderer and static-distort swap (default 0)
//   RUBINITE_LOW_DUMP_PARTICLES = 1|0             Diagnostic: sample active ParticleSystems and log per-system counts (default 0)
//   RUBINITE_LOW_DUMP_DRAWS     = <frame>,...     Diagnostic: log what covers the main camera's view, and that of the
//                                                 orthographic cameras drawing into textures, on those frames (default off)
//   RUBINITE_COSMETIC_OFF       = 1|0             Park purely cosmetic EyeMoveController / MoveOnWaterFX (opt-in; default 0)
//   RUBINITE_LOW_AB             = <mode>:<secs>   Optional in-session A-B-B-A toggler (all, low, cosmetic, or part list; default 10s/seg)
//   RUBINITE_LOW_WARP           = <SceneName>     Optional clean scene warp via ApplicationCore.LoadLevel after TitleMenu

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using BlendModes;
using UnityEngine;
using UnityEngine.LowLevel;
using UnityEngine.PlayerLoop;
using UnityEngine.Rendering.PostProcessing;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static partial class VitaLowCuts
    {
        const int PoisonEvery = 6;
        const int ScanBatchSize = 256;
        const int CameraRecheckEvery = 240;

        // Fast zero-overhead flag checked by Cecil-redirected Object.Instantiate wrappers.
        public static bool s_Active;

        // O(1) cache of prefab template instance IDs confirmed to contain no cuttable ParticleSystems
        // (cleared on scene load/unload, RevertLow, and A/B toggles) so clean prefabs (bullets, UI,
        // hitboxes, non-PS prefabs) skip GetComponentsInChildren completely with zero allocations.
        static readonly HashSet<int> s_CleanPrefabIds = new HashSet<int>();
        static readonly List<ParticleSystem> s_LatePsBuf = new List<ParticleSystem>(16);
        static readonly List<TrailRenderer> s_LateTrailBuf = new List<TrailRenderer>(8);

        static bool s_Installed;
        static bool s_IsVita;
        static bool s_Hooked;
        static bool s_PostLateTried;
        static bool s_PostLateHooked;
        static bool s_HasCameraKeepWork;
        static GameObject s_Anchor;
        static LowCutsRunner s_Runner;

        // Preset flags.
        static PresetConfig s_Config = new PresetConfig { Light = "game", PartsText = "off" };
        static float s_Flat = 0.5f;
        static float s_Share = 0.5f;
        static float s_BurstShare = 0.4f;
        static bool s_DumpGlow;
        static bool s_DumpParticles;
        static bool s_Suspended; // TitleMenu keeps full visuals

        // ParkCosmeticScripts (EyeMoveController, MoveOnWaterFX).
        static bool s_CosmeticOff;
        static readonly List<Behaviour> s_Parked = new List<Behaviour>();
        static readonly HashSet<int> s_ParkedIds = new HashSet<int>();

        // Event-driven scene-load scan state (1 scan per scene load; runner parks idle when done).
        static int s_ScanPendingFrame = -1;
        static int s_NextCameraCheckFrame = int.MaxValue;

        // Incremental FindObjectsByType scan scratch (spread over frames when active).
        static Renderer[] s_ScanRenderers;
        static ParticleSystem[] s_ScanSystems;
        static int s_ScanRendererIdx;
        static int s_ScanSystemIdx;
        static bool s_ScanActive;
        static readonly Camera[] s_ActiveCamBuf = new Camera[16];
        static readonly Dictionary<int, string> s_MatShaderCache = new Dictionary<int, string>();
        static readonly Dictionary<int, bool> s_ExcludedRendAncestors = new Dictionary<int, bool>();
        static readonly List<string> s_PathScratch = new List<string>(16);
        static readonly StringBuilder s_PathSb = new StringBuilder(128);
        static double s_ScanMs;
        static int s_ScanFrames;
        static string s_ScanScene = "";
        static string s_ScanEffLight = "game";

        // Tracked mutations (ONLY items actually disabled/modified by this cut).
        struct TrackedRenderer
        {
            public Renderer Renderer;
            public int Id;
            public bool WasInactive;
        }
        struct TrackedSpriteMask
        {
            public SpriteMask Mask;
            public int Id;
            public bool WasInactive;
        }
        struct TrackedTrail
        {
            public TrailRenderer Trail;
            public int Id;
            public float OrigMinVertexDistance;
            public float TargetMinVertexDistance;
        }
        struct TrackedBehaviour
        {
            public Behaviour Behaviour;
            public int Id;
            public bool IsLight;
            public bool WasInactive;
        }
        static readonly List<TrackedRenderer> s_OffRenderers = new List<TrackedRenderer>();
        static readonly HashSet<int> s_OffRendererIds = new HashSet<int>();
        static readonly List<TrackedSpriteMask> s_OffSpriteMasks = new List<TrackedSpriteMask>();
        static readonly HashSet<int> s_OffSpriteMaskIds = new HashSet<int>();
        static readonly List<TrackedTrail> s_TrimmedTrails = new List<TrackedTrail>();
        static readonly HashSet<int> s_TrimmedTrailIds = new HashSet<int>();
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
        sealed class TrackedAimVolume
        {
            public PostProcessVolume Vol;
            public int Id;
            public bool WasEnabled;
            public float OriginalWeight;
        }
        static readonly List<TrackedAimVolume> s_OffAimVolumes = new List<TrackedAimVolume>();
        static readonly HashSet<int> s_OffAimVolumeIds = new HashSet<int>();
        static readonly List<TrackedCamera> s_PoisonCameras = new List<TrackedCamera>();
        static readonly HashSet<int> s_PoisonCameraIds = new HashSet<int>();
        sealed class TrackedTransitionMaskCam
        {
            public Camera Cam;
            public int Id;
            public bool WasEnabled;
            public int ActiveSinceFrame = -1;
        }
        static readonly List<TrackedTransitionMaskCam> s_TransitionMaskCams = new List<TrackedTransitionMaskCam>();
        static readonly HashSet<int> s_TransitionMaskCamIds = new HashSet<int>();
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

        // Focus Aiming UICamera overlay (replaces AimingEffectCore MaskCamera + AmplifyColor LUT blend).
        const float AimUiMaxAlpha = 0.82f;
        const int AimUiSortingOrder = -1000;
        static Texture2D s_AimUiTexture;
        static Sprite s_AimUiEdgeSprite;
        static Sprite s_AimUiFillSprite;
        static GameObject s_AimGo;
        static AimingMaskAnimator s_AimMaskAnim;
        static SpriteRenderer s_AimSrcLeft;
        static SpriteRenderer s_AimSrcRight;
        static SpriteRenderer s_AimUiLeftEdge;
        static SpriteRenderer s_AimUiLeftFill;
        static SpriteRenderer s_AimUiRightEdge;
        static SpriteRenderer s_AimUiRightFill;
        static float s_AimUiLastAlphaL = -1f;
        static float s_AimUiLastAlphaR = -1f;

        sealed class CutPs
        {
            public ParticleSystem Ps;
            public int Id;
            public int Max;
            public float Rate;
            public float Distance;
            public bool Noise;
            public ParticleSystem.Burst[] OrigBursts;
            public bool ModifiedLifetime;
            public ParticleSystem.MinMaxCurve OrigLifetime;
        }
        static readonly List<CutPs> s_CutPs = new List<CutPs>();
        static readonly HashSet<int> s_CutPsIds = new HashSet<int>();

        sealed class StoppedPs
        {
            public ParticleSystem Ps;
            public int Id;
            public bool WasPlaying;
            public bool WasInactiveAtCut;
            public bool OrigEmissionEnabled;
            public bool OrigPlayOnAwake;
            public bool ModifiedStopState;
            public bool RendererOnly;
            public bool StoppedForLightMask;
            public ParticleSystemStopAction OrigStopAction;
            public Renderer Renderer;
        }
        static readonly List<StoppedPs> s_StoppedPs = new List<StoppedPs>();
        static readonly HashSet<int> s_StoppedPsIds = new HashSet<int>();

        // Opt-in diagnostic sampler (RUBINITE_LOW_DUMP_PARTICLES=1). Zero cost when disabled.
        const int DumpSampleEvery = 10;
        const int DumpFlushEvery = 300;
        sealed class PsStat
        {
            public string Path;
            public string Shader;
            public string CutStatus;
            public int Samples;
            public int SumParticles;
            public int MaxParticlesSeen;
            public int MaxCap;
            public float RateT;
            public float RateD;
            public int BurstTotal;
            public bool Noise;
            public int StopAction;
            public bool PsrEnabled;
        }
        static Dictionary<string, PsStat> s_PsStats;
        static string s_DumpScene = "";
        static int s_DumpLastSampleFrame = -1;
        static int s_DumpLastFlushFrame = -1;
        static int s_DumpSampleCount;

        // Optional A-B-B-A runner & scene warp.
        static readonly VitaAbHarness s_Ab = new VitaAbHarness("RUB_LOW");
        static string s_AbOnPreset = LowDefault;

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
            SyncSwitchThrottleFlagsForLight(effLight);
        }

        static void SyncSwitchThrottleFlagsForLight(string effLight)
        {
            bool active = s_Config.PartsText != "off" && !s_Suspended;
            s_Active = active;
            VitaSwitchCuts.LowForceLightMaskOff = active && effLight != "game";
            VitaSwitchCuts.LowDisableShadowMasks = active && s_Config.MaskCams;
            VitaSwitchCuts.LowPoisonMaskEvery = (active && s_Config.MaskCams) ? PoisonEvery : 0;
        }

        static bool HasAbOrWarp()
        {
            return s_Ab.HasWork;
        }

        static bool HasOffLightCamera()
        {
            for (int i = 0; i < s_OffCameras.Count; i++)
                if (s_OffCameras[i].IsLightCam && s_OffCameras[i].Cam != null) return true;
            return false;
        }

        static bool HasAimGateCamera()
        {
            for (int i = 0; i < s_OffCameras.Count; i++)
                if (s_OffCameras[i].IsAimGate && s_OffCameras[i].Cam != null) return true;
            return false;
        }

        static void RefreshCameraKeepWork()
        {
            s_HasCameraKeepWork = s_OffCameras.Count > 0 || s_OffAimVolumes.Count > 0 || s_UiFolds.Count > 0 ||
                                  s_PoisonCameras.Count > 0 || s_TransitionMaskCams.Count > 0;
            if (s_HasCameraKeepWork && !s_PostLateTried && FrameClock.Count >= 5)
                EnsurePostLateHook();
        }

        static void UpdateRunnerEnabled(string effLightOverride)
        {
            bool active = s_Config.PartsText != "off" && !s_Suspended;
            string effLight = "game";
            if (active)
                effLight = effLightOverride != null ? effLightOverride : EffectiveLightMode(null);

            bool needPeriodic = active && NeedsPeriodicCameraRecheck(
                s_Config, effLight, s_FlatMasks.Count > 0, HasOffLightCamera(), HasAimGateCamera());
            if (needPeriodic)
            {
                if (s_NextCameraCheckFrame == int.MaxValue)
                    s_NextCameraCheckFrame = FrameClock.Count + CameraRecheckEvery;
            }
            else
            {
                s_NextCameraCheckFrame = int.MaxValue;
            }

            bool keep = ShouldKeepRunnerEnabled(
                s_ScanPendingFrame >= 0,
                s_ScanActive,
                s_Suspended,
                HasAbOrWarp(),
                needPeriodic,
                s_HasCameraKeepWork,
                s_PostLateHooked,
                s_DumpParticles || HasDrawDump);

            if (s_Runner != null && s_Runner.enabled != keep)
                s_Runner.enabled = keep;
        }

        static void RevertLightState()
        {
            if (!VitaSwitchCuts.LowForceLightMaskOff &&
                s_FlatMasks.Count == 0 &&
                s_OffCameras.Count == 0 &&
                s_OffBehaviours.Count == 0 &&
                s_StoppedPs.Count == 0)
                return;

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

            // Restore Layer-12 particle renderers BEFORE re-enabling tracked light behaviours
            // (e.g. SortOrderSetterParticle) so OnEnable() -> Set() sees psr.enabled == true.
            for (int i = s_StoppedPs.Count - 1; i >= 0; i--)
            {
                StoppedPs s = s_StoppedPs[i];
                if (!s.StoppedForLightMask) continue;
                RestoreStoppedPs(s);
                s_StoppedPsIds.Remove(s.Id);
                s_StoppedPs.RemoveAt(i);
            }

            for (int i = s_OffBehaviours.Count - 1; i >= 0; i--)
            {
                TrackedBehaviour tb = s_OffBehaviours[i];
                if (!tb.IsLight) continue;
                if (tb.Behaviour != null && ShouldRestoreTrackedBehaviourOnRevert(true, tb.Behaviour.enabled))
                    tb.Behaviour.enabled = true;
                s_OffBehaviourIds.Remove(tb.Id);
                s_OffBehaviours.RemoveAt(i);
            }

            RefreshCameraKeepWork();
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
                " frame=" + FrameClock.Count);
        }

        static void EnsureHooked()
        {
            if (s_Hooked) return;
            s_Hooked = true;
            s_Anchor = new GameObject("RubVitaLowCuts");
            UnityEngine.Object.DontDestroyOnLoad(s_Anchor);
            s_Runner = s_Anchor.AddComponent<LowCutsRunner>();
            SceneManager.sceneLoaded += OnSceneLoaded;
            SceneManager.sceneUnloaded += OnSceneUnloaded;
            if (s_Config.PartsText != "off")
                ScheduleLoadScan();
            UpdateRunnerEnabled(null);
        }

        static void EnsureInit()
        {
            if (s_Installed) return;
            s_Installed = true;

            string target = VitaEnv.Target();
            if (target.Length == 0) target = "pc";
            s_IsVita = VitaEnv.IsVita();

            s_Flat = VitaEnv.ParseFloat(VitaEnv.Get("RUBINITE_LOW_FLAT", "RADICAL_GAME_LOW_FLAT"), 0.5f, 0f, 1f);
            s_Share = VitaEnv.ParseFloat(VitaEnv.Get("RUBINITE_LOW_SHARE", "RADICAL_GAME_LOW_SHARE"), 0.5f, 0.05f, 1f);
            s_BurstShare = VitaEnv.ParseFloat(VitaEnv.Get("RUBINITE_LOW_BURST_SHARE", "RADICAL_GAME_LOW_BURST_SHARE"), 0.4f, 0.1f, 1f);
            s_DumpGlow = VitaEnv.GetBool("RUBINITE_LOW_DUMP_GLOW", "RADICAL_GAME_LOW_DUMP_GLOW", false);
            s_DumpParticles = VitaEnv.GetBool("RUBINITE_LOW_DUMP_PARTICLES", "RADICAL_GAME_LOW_DUMP_PARTICLES", false);
            s_CosmeticOff = ResolveDefaultCosmeticOff(s_IsVita, VitaEnv.Get("RUBINITE_COSMETIC_OFF", "RADICAL_GAME_COSMETIC_OFF"));
            InitDistortDump();

            string presetRaw = ResolveDefaultPreset(s_IsVita, VitaEnv.Get("RUBINITE_LOW_PRESET", "RADICAL_GAME_LOW_PRESET"));
            if (!ParsePreset(presetRaw))
            {
                Debug.Log("RubCompat.VitaLowCuts: invalid preset '" + presetRaw + "', falling back to off");
                ParsePreset("off");
            }

            s_Ab.Configure(VitaEnv.Get("RUBINITE_LOW_AB", "RADICAL_GAME_LOW_AB"), VitaEnv.Get("RUBINITE_LOW_WARP", "RADICAL_GAME_LOW_WARP"));
            if (!string.IsNullOrEmpty(s_Ab.Mode) && s_Ab.Mode != "all" && s_Ab.Mode != "low" && s_Ab.Mode != "cosmetic")
                s_AbOnPreset = s_Ab.Mode;

            SyncSwitchThrottleFlags(null);

            if (NeedsHook(s_Config, s_Ab.Mode, s_Ab.WarpScene, s_DumpParticles || HasDrawDump))
                EnsureHooked();

            Debug.Log(
                "RubCompat.VitaLowCuts: target=" + target +
                " preset=" + s_Config.PartsText +
                " cosmetic_off=" + (s_CosmeticOff ? "1" : "0") +
                " flat=" + s_Flat.ToString("0.##", CultureInfo.InvariantCulture) +
                " share=" + s_Share.ToString("0.##", CultureInfo.InvariantCulture) +
                " burst_share=" + s_BurstShare.ToString("0.##", CultureInfo.InvariantCulture));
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

        static void ScheduleLoadScan()
        {
            s_ScanPendingFrame = FrameClock.Count + 5;
            s_NextCameraCheckFrame = int.MaxValue;
        }

        static void ClearScanState()
        {
            s_ScanRenderers = null;
            s_ScanSystems = null;
            s_ScanRendererIdx = 0;
            s_ScanSystemIdx = 0;
            s_ScanActive = false;
            s_MatShaderCache.Clear();
            s_ExcludedRendAncestors.Clear();
            ClearDistortScanPending();
        }

        // A scene scan is due or under way.
        public static bool ScanBusy
        {
            get { return s_ScanPendingFrame >= 0 || s_ScanActive; }
        }

        // Whether the coming scene scan (ProcessRenderer) will turn this renderer off: a glow, grass, or (with MaskCams)
        // anything sampling a _MaskTex. VitaStaticSprites merges in the load frame, before the scan, and leaves these
        // as sprites. Conservative on masks: the scan only hides those whose mask camera it turns off.
        public static bool WillHide(Renderer r)
        {
            if (r == null || !r.enabled || s_Config.PartsText == "off" || IsTitleSceneLoaded()) return false;
            if (r is ParticleSystemRenderer) return false;
            Material m = r.sharedMaterial;
            string shader = GetShaderName(m);
            if (s_Config.Grass && shader == "2DxFX/Standard/GrassFX") return true;
            if (s_Config.MaskCams && m != null && m.HasProperty("_MaskTex")) return true;
            if (!s_Config.Glow) return false;
            BlendModeEffect bm;
            return IsGlow(r, shader, out bm);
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
            if (s_DumpParticles && s_PsStats != null && s_PsStats.Count > 0)
            {
                FlushParticleDump("scene_change");
                s_PsStats.Clear();
                s_DumpSampleCount = 0;
            }

            if (string.Equals(scene.name, "TitleMenu", StringComparison.OrdinalIgnoreCase))
            {
                if (s_Suspended)
                {
                    s_Suspended = false;
                    s_CleanPrefabIds.Clear();
                    SyncSwitchThrottleFlags(null);
                    if (s_Config.PartsText != "off")
                        ScheduleLoadScan();
                    UpdateRunnerEnabled(null);
                }
                return;
            }
            s_CleanPrefabIds.Clear();
            RevertMaskWave();
            if (string.Equals(scene.name, FlatLightDefaultScene, StringComparison.OrdinalIgnoreCase) &&
                s_Config.Light == "flat-nestling")
            {
                RevertLightState();
                SyncSwitchThrottleFlags(null);
                UpdateRunnerEnabled("game");
            }
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return;

            for (int i = s_Parked.Count - 1; i >= 0; i--)
                if (s_Parked[i] == null) s_Parked.RemoveAt(i);

            if (s_DumpParticles && s_PsStats != null && s_PsStats.Count > 0)
            {
                FlushParticleDump("scene_change");
                s_PsStats.Clear();
                s_DumpSampleCount = 0;
            }

            if (string.Equals(scene.name, "TitleMenu", StringComparison.OrdinalIgnoreCase))
            {
                s_Suspended = true;
                RevertLow();
                LogLightState("TitleMenu");
                s_ScanPendingFrame = -1;
                s_NextCameraCheckFrame = int.MaxValue;
                UpdateRunnerEnabled("game");
                return;
            }

            s_Suspended = false;
            s_CleanPrefabIds.Clear();
            RevertMaskWave();
            RestoreOverlayCull();
            PruneDeadTracked();
            string effLight = EffectiveLightMode(scene.name);
            if (effLight == "game")
                RevertLightState();
            SyncSwitchThrottleFlagsForLight(effLight);
            if (s_Config.PartsText != "off")
                ScheduleLoadScan();
            UpdateRunnerEnabled(effLight);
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
            for (int i = s_OffSpriteMasks.Count - 1; i >= 0; i--)
            {
                if (s_OffSpriteMasks[i].Mask == null)
                {
                    s_OffSpriteMaskIds.Remove(s_OffSpriteMasks[i].Id);
                    s_OffSpriteMasks.RemoveAt(i);
                }
            }
            for (int i = s_TrimmedTrails.Count - 1; i >= 0; i--)
            {
                if (s_TrimmedTrails[i].Trail == null)
                {
                    s_TrimmedTrailIds.Remove(s_TrimmedTrails[i].Id);
                    s_TrimmedTrails.RemoveAt(i);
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
            for (int i = s_OffAimVolumes.Count - 1; i >= 0; i--)
            {
                if (s_OffAimVolumes[i].Vol == null)
                {
                    s_OffAimVolumeIds.Remove(s_OffAimVolumes[i].Id);
                    s_OffAimVolumes.RemoveAt(i);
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
            for (int i = s_TransitionMaskCams.Count - 1; i >= 0; i--)
            {
                if (s_TransitionMaskCams[i].Cam == null)
                {
                    s_TransitionMaskCamIds.Remove(s_TransitionMaskCams[i].Id);
                    s_TransitionMaskCams.RemoveAt(i);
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
            PruneDistortSwaps();
            PruneSliceWater();
            PruneMaskWave();
            PruneMeshParticles();
            if (s_AimMaskAnim == null)
            {
                s_AimGo = null;
                s_AimSrcLeft = null;
                s_AimSrcRight = null;
                s_AimUiLeftEdge = null;
                s_AimUiLeftFill = null;
                s_AimUiRightEdge = null;
                s_AimUiRightFill = null;
                s_AimUiLastAlphaL = -1f;
                s_AimUiLastAlphaR = -1f;
            }
            else if (s_AimGo == null)
            {
                s_AimGo = null;
            }
            RefreshCameraKeepWork();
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
            for (int i = s_OffSpriteMasks.Count - 1; i >= 0; i--)
            {
                SpriteMask sm = s_OffSpriteMasks[i].Mask;
                if (sm == null || sm.enabled)
                {
                    s_OffSpriteMaskIds.Remove(s_OffSpriteMasks[i].Id);
                    s_OffSpriteMasks.RemoveAt(i);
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

            string effLight = EffectiveLightMode(s_ScanScene);
            s_ScanEffLight = effLight;
            if (effLight == "game")
                RevertLightState();
            SyncSwitchThrottleFlagsForLight(effLight);
            ScanCameras(true, effLight);
            RelinquishGameReenabled();
            ClearScanState();

            bool needRend = s_Config.Grass || s_Config.Glow || s_Config.Distort || s_Config.SliceWater ||
                            s_Config.MaskWave || s_Config.Trails || s_MaskTargets.Count > 0;
            if (s_Config.OverlayCull)
                EnsureOverlayCullHooked();
            if (s_Config.Distort)
                PrepareDistortScan();
            if (s_Config.MaskWave)
                PrepareMaskWaveScan();
            if (s_Config.MeshParticles)
                ScanAllMeshParticles();
            if (s_Config.SpriteMasks)
                ScanRedundantSpriteMasks();
            bool needPs = s_Config.Ambient || s_Config.Particles || s_Config.Bursts || VitaSwitchCuts.LowForceLightMaskOff;
            if (!needRend && !needPs)
            {
                double camMs = (System.Diagnostics.Stopwatch.GetTimestamp() - t0) * 1000.0 / System.Diagnostics.Stopwatch.Frequency;
                LogScanDone(camMs, 1);
                UpdateRunnerEnabled(effLight);
                return;
            }

            if (needRend)
            {
                bool includeInactiveRend = s_Config.Distort || s_Config.Glow || s_Config.MaskWave || s_Config.Trails;
                s_ScanRenderers = UnityEngine.Object.FindObjectsByType<Renderer>(
                    includeInactiveRend ? FindObjectsInactive.Include : FindObjectsInactive.Exclude,
                    FindObjectsSortMode.None);
            }
            if (needPs)
                s_ScanSystems = UnityEngine.Object.FindObjectsByType<ParticleSystem>(FindObjectsInactive.Include, FindObjectsSortMode.None);

            s_ScanMs = (System.Diagnostics.Stopwatch.GetTimestamp() - t0) * 1000.0 / System.Diagnostics.Stopwatch.Frequency;
            s_ScanActive = true;
            if (immediate)
                ScanStep(int.MaxValue);
            else
                ScanStep(ScanBatchSize);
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
                " meshPs=" + MeshParticlesCount() +
                " maskWave=" + MaskWaveCount() +
                " distort=" + DistortSwapCount() +
                " offSM=" + s_OffSpriteMasks.Count +
                " trails=" + s_TrimmedTrails.Count +
                " ms=" + ms.ToString("0.00", inv) +
                " frames=" + frames +
                " frame=" + FrameClock.Count);
            LogLightState(s_ScanScene);
        }

        static void ScanStep(int maxItems)
        {
            if (!s_ScanActive) return;
            long t0 = System.Diagnostics.Stopwatch.GetTimestamp();
            s_ScanFrames++;
            int done = 0;

            Renderer[] rends = s_ScanRenderers;
            int rendLen = rends != null ? rends.Length : 0;
            while (done < maxItems && s_ScanRendererIdx < rendLen)
            {
                Renderer r = rends[s_ScanRendererIdx++];
                done++;
                if (r != null) ProcessRenderer(r);
            }

            ParticleSystem[] systems = s_ScanSystems;
            int sysLen = systems != null ? systems.Length : 0;
            while (done < maxItems && s_ScanSystemIdx < sysLen)
            {
                ParticleSystem ps = systems[s_ScanSystemIdx++];
                done++;
                if (ps != null) ProcessParticleSystem(ps);
            }

            s_ScanMs += (System.Diagnostics.Stopwatch.GetTimestamp() - t0) * 1000.0 / System.Diagnostics.Stopwatch.Frequency;
            if (s_ScanRendererIdx >= rendLen && s_ScanSystemIdx >= sysLen)
            {
                if (s_Config.Distort) FinishDistortScan();
                string effLight = s_ScanEffLight;
                ClearScanState();
                LogScanDone(s_ScanMs, s_ScanFrames);
                UpdateRunnerEnabled(effLight);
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

        static bool DisableRenderer(Renderer r, int id, bool allowInactive = false)
        {
            if (r == null || !r.enabled) return false;
            bool active = r.gameObject.activeInHierarchy;
            if (!allowInactive && !active) return false;
            if (!s_OffRendererIds.Add(id)) return false;
            r.enabled = false;
            s_OffRenderers.Add(new TrackedRenderer { Renderer = r, Id = id, WasInactive = !active });
            return true;
        }

        static bool DisableBehaviour(Behaviour b, bool isLight, bool allowInactive = false)
        {
            if (b == null || !b.enabled) return false;
            bool active = b.gameObject.activeInHierarchy;
            if (!allowInactive && !active) return false;
            int id = b.GetInstanceID();
            if (!s_OffBehaviourIds.Add(id)) return false;
            b.enabled = false;
            s_OffBehaviours.Add(new TrackedBehaviour { Behaviour = b, Id = id, IsLight = isLight, WasInactive = !active });
            return true;
        }

        static string GetShaderName(Material m)
        {
            if (m == null) return "";
            int mid = m.GetInstanceID();
            string name;
            if (s_MatShaderCache.TryGetValue(mid, out name)) return name;
            Shader sh = m.shader;
            name = sh != null ? (sh.name ?? "") : "";
            s_MatShaderCache[mid] = name;
            return name;
        }

        static bool HasExcludedAncestorName(Transform t)
        {
            for (Transform cur = t; cur != null; cur = cur.parent)
                if (IsExcludedHierarchyName(cur.name)) return true;
            return false;
        }

        static bool HasExcludedRendererComponentOn(Transform t)
        {
            return t.GetComponent<Camera>() != null ||
                   t.GetComponent<Canvas>() != null ||
                   t.GetComponent<Collider2D>() != null ||
                   t.GetComponent<PooledObject>() != null ||
                   t.GetComponent<EnemyCoreBase>() != null ||
                   t.GetComponent<PlayerCore>() != null ||
                   t.GetComponent<Combustion_Debuff>() != null ||
                   t.GetComponent<HurtFxGrabApplier>() != null;
        }

        static bool IsRendererAncestorExcluded(Transform t)
        {
            if (t == null) return false;
            int id = t.GetInstanceID();
            bool cached;
            if (s_ExcludedRendAncestors.TryGetValue(id, out cached))
                return cached;

            bool excluded = IsExcludedHierarchyName(t.name) ||
                            IsRendererAncestorExcluded(t.parent) ||
                            HasExcludedRendererComponentOn(t);
            s_ExcludedRendAncestors[id] = excluded;
            return excluded;
        }

        static bool IsExcludedRendererHierarchy(Renderer r)
        {
            Transform self = r.transform;
            if (IsExcludedHierarchyName(self.name)) return true;
            if (IsRendererAncestorExcluded(self.parent)) return true;
            if (HasExcludedRendererComponentOn(self)) return true;
            return r.GetComponentInChildren<Collider2D>(true) != null;
        }

        static void DisableGlowExtras(Renderer r, BlendModeEffect bm, bool allowInactive)
        {
            if (bm == null) bm = r.GetComponent<BlendModeEffect>();
            if (bm != null) DisableBehaviour(bm, false, allowInactive);
            LightFlash lf = r.GetComponent<LightFlash>();
            if (lf != null && !lf.IsUsprite) DisableBehaviour(lf, false, allowInactive);
        }

        static void ScanRedundantSpriteMasks()
        {
            SpriteMask[] masks = UnityEngine.Object.FindObjectsByType<SpriteMask>(FindObjectsInactive.Include, FindObjectsSortMode.None);
            for (int i = 0; i < masks.Length; i++)
            {
                SpriteMask sm = masks[i];
                if (sm == null || !sm.enabled) continue;
                int id = sm.GetInstanceID();
                if (s_OffSpriteMaskIds.Contains(id)) continue;
                Transform tr = sm.transform;
                string parentName = tr.parent != null ? tr.parent.name : "";
                string rootName;
                string path = BuildPathScratch(tr, out rootName);
                if (!IsRedundantDecorativeSpriteMask(
                        sm.name, parentName, path, sm.isCustomRangeActive,
                        sm.frontSortingOrder, sm.backSortingOrder))
                    continue;
                bool wasInactive = !sm.gameObject.activeInHierarchy;
                sm.enabled = false;
                s_OffSpriteMaskIds.Add(id);
                s_OffSpriteMasks.Add(new TrackedSpriteMask { Mask = sm, Id = id, WasInactive = wasInactive });
            }
        }

        static bool ProcessTrailRenderer(TrailRenderer tr)
        {
            if (tr == null) return false;
            int id = tr.GetInstanceID();
            if (s_TrimmedTrailIds.Contains(id)) return true;
            float cur = tr.minVertexDistance;
            if (cur >= PooledTrailMinVertexThreshold) return false;
            string rootName;
            string path = BuildPathScratch(tr.transform, out rootName);
            float target;
            if (!TryPlanTrailMinVertexDistance(tr.name, path, cur, out target)) return false;
            tr.minVertexDistance = target;
            s_TrimmedTrailIds.Add(id);
            s_TrimmedTrails.Add(new TrackedTrail
            {
                Trail = tr,
                Id = id,
                OrigMinVertexDistance = cur,
                TargetMinVertexDistance = target,
            });
            return true;
        }

        static void ProcessRenderer(Renderer r)
        {
            if (r == null || !r.enabled) return;
            int id = r.GetInstanceID();
            if (s_OffRendererIds.Contains(id)) return;

            if (s_Config.Trails)
            {
                TrailRenderer trail = r as TrailRenderer;
                if (trail != null)
                    ProcessTrailRenderer(trail);
            }

            if (!r.gameObject.activeInHierarchy)
            {
                Material im = r.sharedMaterial;
                string ishader = GetShaderName(im);
                if (s_Config.Distort && r is SpriteRenderer && im != null)
                    TryStaticDistort(r, id, im, ishader);
                if (s_Config.MaskWave && im != null)
                    TrackMaskWave(r, im, ishader);
                if (s_Config.Glow && !(r is ParticleSystemRenderer))
                {
                    BlendModeEffect bm;
                    if (IsGlow(r, ishader, out bm) && DisableRenderer(r, id, true))
                    {
                        DisableGlowExtras(r, bm, true);
                        if (s_DumpGlow)
                        {
                            Debug.Log("RUB_LOW_GLOW " + r.gameObject.scene.name + " | " +
                                FullPath(r.transform) + " | " + ishader + " | " + r.sortingLayerName + " | inactive=1");
                        }
                    }
                }
                return;
            }
            bool onlyGlow = s_Config.Glow && !s_Config.Grass && s_MaskTargets.Count == 0 && !s_Config.Distort && !s_Config.SliceWater && !s_Config.MaskWave;
            if (onlyGlow && r is ParticleSystemRenderer) return;

            Material m = r.sharedMaterial;
            string shader = GetShaderName(m);

            // Opt-in only (removed from Vita LowDefault; ShareGrass owns grass on Vita).
            // Hide by renderer only: never disable _2dxFX_GrassFX (its OnDisable/OnEnable swaps & leaks materials).
            if (s_Config.Grass && shader == "2DxFX/Standard/GrassFX")
            {
                if (!HasExcludedAncestorName(r.transform))
                    DisableRenderer(r, id);
                return;
            }

            if (s_MaskTargets.Count > 0 && m != null && m.HasProperty("_MaskTex"))
            {
                Texture maskTex = m.GetTexture("_MaskTex");
                if (maskTex != null && s_MaskTargets.Contains(maskTex))
                {
                    if (!HasExcludedAncestorName(r.transform))
                        DisableRenderer(r, id);
                    return;
                }
            }

            if (s_Config.Distort)
                TryStaticDistort(r, id, m, shader);
            if (s_Config.SliceWater)
                TrackSliceWater(m, shader);
            if (s_Config.MaskWave)
                TrackMaskWave(r, m, shader);

            if (s_Config.Glow)
            {
                BlendModeEffect bm;
                if (IsGlow(r, shader, out bm))
                {
                    if (DisableRenderer(r, id))
                    {
                        DisableGlowExtras(r, bm, false);
                        if (s_DumpGlow)
                        {
                            Debug.Log("RUB_LOW_GLOW " + r.gameObject.scene.name + " | " +
                                FullPath(r.transform) + " | " + shader + " | " + r.sortingLayerName);
                        }
                    }
                }
            }
        }

        static bool IsGlow(Renderer r, string shader, out BlendModeEffect cachedBm)
        {
            cachedBm = null;
            if (r is ParticleSystemRenderer) return false;
            SpriteRenderer sr = r as SpriteRenderer;
            bool isSr = sr != null;
            bool isBlendShader = !string.IsNullOrEmpty(shader) && shader.StartsWith("BlendModes/", StringComparison.Ordinal);
            if (!isBlendShader && !isSr) return false;

            string rname = r.name;
            if (string.IsNullOrEmpty(rname) || ContainsCI(rname, "mask")) return false;

            bool named = isSr && HasGlowName(rname);
            if (!isBlendShader && !named) return false;

            int layer = r.gameObject.layer;
            if (layer == 5 || layer == 12 || layer == 28 || layer == 29 || layer == 30) return false;

            string sortingLayer = isBlendShader ? r.sortingLayerName : "";
            bool hasBm = false;
            string spriteName = "";
            if (isSr && named && !isBlendShader)
            {
                cachedBm = r.GetComponent<BlendModeEffect>();
                hasBm = cachedBm != null;
                if (!hasBm)
                {
                    Sprite sp = sr.sprite;
                    if (sp != null) spriteName = sp.name;
                }
            }

            string rootName;
            string ancestorPath = BuildPathScratch(r.transform, out rootName);
            if (!ShouldHideGlow(rname, sortingLayer, shader, spriteName, isSr, false, hasBm, layer, false, ancestorPath))
                return false;
            return !IsExcludedRendererHierarchy(r);
        }

        static string BuildPathScratch(Transform t, out string rootName)
        {
            s_PathScratch.Clear();
            Transform root = t;
            for (Transform cur = t; cur != null; cur = cur.parent)
            {
                root = cur;
                s_PathScratch.Add(cur.name);
            }
            rootName = root != null ? root.name : "";
            s_PathSb.Length = 0;
            for (int i = s_PathScratch.Count - 1; i >= 0; i--)
            {
                if (s_PathSb.Length > 0) s_PathSb.Append('/');
                s_PathSb.Append(s_PathScratch[i]);
            }
            return s_PathSb.ToString();
        }

        static ParticleSystem.Burst ScaleBurst(ParticleSystem.Burst orig, float share)
        {
            ParticleSystem.Burst b = orig;
            ParticleSystem.MinMaxCurve c = b.count;
            switch (c.mode)
            {
                case ParticleSystemCurveMode.Constant:
                    if (c.constant > 0f)
                        c.constant = Mathf.Max(1f, Mathf.Ceil(c.constant * share));
                    break;
                case ParticleSystemCurveMode.TwoConstants:
                    if (c.constantMin > 0f)
                        c.constantMin = Mathf.Max(1f, Mathf.Ceil(c.constantMin * share));
                    if (c.constantMax > 0f)
                        c.constantMax = Mathf.Max(1f, Mathf.Ceil(c.constantMax * share));
                    if (c.constantMin > c.constantMax)
                        c.constantMin = c.constantMax;
                    break;
                default:
                    if (c.curveMultiplier > 0f)
                        c.curveMultiplier = Mathf.Max(1f, c.curveMultiplier * share);
                    break;
            }
            b.count = c;
            return b;
        }

        // Universal UnityEngine.Object.Instantiate wrappers redirected across Assembly-CSharp,
        // Assembly-CSharp-firstpass, and PugTool so NO dynamic spawner (ObjectPooler, SpawnerByDistance,
        // SpawnOnEnable, FXManager, GhostBullet2, etc.) can bypass Vita low particle cuts.
        public static T Instantiate<T>(T original) where T : UnityEngine.Object
        {
            T clone = UnityEngine.Object.Instantiate(original);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static T Instantiate<T>(T original, Transform parent) where T : UnityEngine.Object
        {
            T clone = UnityEngine.Object.Instantiate(original, parent);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static T Instantiate<T>(T original, Transform parent, bool worldPositionStays) where T : UnityEngine.Object
        {
            T clone = UnityEngine.Object.Instantiate(original, parent, worldPositionStays);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static T Instantiate<T>(T original, Vector3 position, Quaternion rotation) where T : UnityEngine.Object
        {
            T clone = UnityEngine.Object.Instantiate(original, position, rotation);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static T Instantiate<T>(T original, Vector3 position, Quaternion rotation, Transform parent) where T : UnityEngine.Object
        {
            T clone = UnityEngine.Object.Instantiate(original, position, rotation, parent);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static UnityEngine.Object Instantiate(UnityEngine.Object original)
        {
            UnityEngine.Object clone = UnityEngine.Object.Instantiate(original);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static UnityEngine.Object Instantiate(UnityEngine.Object original, Transform parent)
        {
            UnityEngine.Object clone = UnityEngine.Object.Instantiate(original, parent);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static UnityEngine.Object Instantiate(UnityEngine.Object original, Transform parent, bool instantiateInWorldSpace)
        {
            UnityEngine.Object clone = UnityEngine.Object.Instantiate(original, parent, instantiateInWorldSpace);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static UnityEngine.Object Instantiate(UnityEngine.Object original, Vector3 position, Quaternion rotation)
        {
            UnityEngine.Object clone = UnityEngine.Object.Instantiate(original, position, rotation);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static UnityEngine.Object Instantiate(UnityEngine.Object original, Vector3 position, Quaternion rotation, Transform parent)
        {
            UnityEngine.Object clone = UnityEngine.Object.Instantiate(original, position, rotation, parent);
            if (s_Active) OnLateSpawnObject(original, clone);
            return clone;
        }

        public static void OnLateSpawnObject(UnityEngine.Object original, UnityEngine.Object clone)
        {
            if (!s_Active || ReferenceEquals(clone, null)) return;
            bool needPs = s_Config.Ambient || s_Config.Particles || s_Config.Bursts || VitaSwitchCuts.LowForceLightMaskOff;
            bool needTrails = s_Config.Trails;
            if (!needPs && !needTrails) return;

            int origId = !ReferenceEquals(original, null) ? original.GetInstanceID() : 0;
            if (origId != 0 && s_CleanPrefabIds.Contains(origId)) return;

            GameObject go = clone as GameObject;
            if (ReferenceEquals(go, null))
            {
                Component comp = clone as Component;
                if (!ReferenceEquals(comp, null)) go = comp.gameObject;
            }
            if (ReferenceEquals(go, null))
            {
                if (origId != 0) s_CleanPrefabIds.Add(origId);
                return;
            }

            int count = 0;
            bool anyCut = false;
            if (needPs)
            {
                s_LatePsBuf.Clear();
                go.GetComponentsInChildren<ParticleSystem>(true, s_LatePsBuf);
                count = s_LatePsBuf.Count;
                for (int i = 0; i < count; i++)
                {
                    ParticleSystem ps = s_LatePsBuf[i];
                    if (ps != null && ProcessParticleSystem(ps))
                        anyCut = true;
                }
                s_LatePsBuf.Clear();
            }

            int trailCount = 0;
            if (needTrails)
            {
                s_LateTrailBuf.Clear();
                go.GetComponentsInChildren<TrailRenderer>(true, s_LateTrailBuf);
                trailCount = s_LateTrailBuf.Count;
                for (int i = 0; i < trailCount; i++)
                {
                    TrailRenderer tr = s_LateTrailBuf[i];
                    if (tr != null && ProcessTrailRenderer(tr))
                        anyCut = true;
                }
                s_LateTrailBuf.Clear();
            }

            if (ShouldCacheCleanPrefab(origId, count + trailCount, anyCut, !ReferenceEquals(go.transform.parent, null)))
                s_CleanPrefabIds.Add(origId);
        }

        static ParticleSystem.MinMaxCurve ClampMinMaxCurve(ParticleSystem.MinMaxCurve curve, float maxVal)
        {
            ParticleSystem.MinMaxCurve c = curve;
            switch (c.mode)
            {
                case ParticleSystemCurveMode.Constant:
                    if (c.constant > maxVal) c.constant = maxVal;
                    break;
                case ParticleSystemCurveMode.TwoConstants:
                    if (c.constantMin > maxVal) c.constantMin = maxVal;
                    if (c.constantMax > maxVal) c.constantMax = maxVal;
                    break;
                default:
                    if (c.curveMultiplier > maxVal) c.curveMultiplier = maxVal;
                    break;
            }
            return c;
        }

        // Called from Cecil-patched EllipseParticleCountControl.SetEmission() on Vita Low.
        public static float ScaleEllipseEmission(float rawEmission)
        {
            return ScaleEllipseEmissionValue(rawEmission, s_Active && s_Config.Bursts);
        }

        static bool ProcessParticleSystem(ParticleSystem ps)
        {
            if (ps == null) return false;
            int id = ps.GetInstanceID();
            if (s_CutPsIds.Contains(id) || s_StoppedPsIds.Contains(id) || s_MeshPsCapIds.Contains(id)) return true;

            int layer = ps.gameObject.layer;
            if (layer == 5) return false;

            bool lightMaskLayerOff = (layer == 12) && VitaSwitchCuts.LowForceLightMaskOff;
            string psName = ps.name;
            if (!lightMaskLayerOff && CanSkipParticleEarly(psName, s_Config.Ambient, s_Config.Particles, s_Config.Bursts))
                return false;

            Transform self = ps.transform;
            string parentName = self.parent != null ? self.parent.name : "";
            string rootName;
            string ancestorPath = BuildPathScratch(self, out rootName);

            bool hasExcludedName = false;
            bool hasFireAncestor = false;
            bool isUiOrCanvas = false;
            bool hasHardGameplayScript = false;
            bool hasCombustionAncestor = false;
            bool hasPoisonSmoke = false;
            bool hasActorOrCollider = false;
            bool hasEllipseControlOnSelf = self.GetComponent<EllipseParticleCountControl>() != null;

            for (Transform t = self; t != null; t = t.parent)
            {
                string tn = t.name;
                if (IsExcludedHierarchyName(tn)) hasExcludedName = true;
                if (IsGameplayFireAncestorName(tn)) hasFireAncestor = true;
                if (t.GetComponent<Canvas>() != null) { isUiOrCanvas = true; break; }
                if (t.GetComponent<DoThingMatchParticle>() != null ||
                    t.GetComponent<SoundMatchParticle>() != null ||
                    t.GetComponent<ParticleLimiter>() != null)
                {
                    hasHardGameplayScript = true;
                    break;
                }
                if (t.GetComponent<Combustion_Debuff>() != null) hasCombustionAncestor = true;
                if (t.GetComponent<PoisonSmoke>() != null) hasPoisonSmoke = true;
                if (!hasActorOrCollider &&
                    (t.GetComponent<Collider2D>() != null ||
                     t.GetComponent<PooledObject>() != null ||
                     t.GetComponent<EnemyCoreBase>() != null ||
                     t.GetComponent<PlayerCore>() != null ||
                     t.GetComponent<HurtFxGrabApplier>() != null))
                {
                    hasActorOrCollider = true;
                }
            }

            if (isUiOrCanvas || hasHardGameplayScript) return false;

            ParticleSystemRenderer psr = ps.GetComponent<ParticleSystemRenderer>();
            Material mat = psr != null ? psr.sharedMaterial : null;
            string shaderName = GetShaderName(mat);
            bool hasEffectBump = false;
            float distortionBlend = 0f;
            if (s_IsVita && mat != null &&
                (string.Equals(shaderName, "Particles/Standard Unlit", StringComparison.Ordinal) ||
                 string.Equals(shaderName, "Particles/Standard Surface", StringComparison.Ordinal)))
            {
                hasEffectBump = mat.IsKeywordEnabled("EFFECT_BUMP");
                if (hasEffectBump)
                    distortionBlend = mat.HasProperty("_DistortionBlend") ? mat.GetFloat("_DistortionBlend") : 0.5f;
            }
            bool isUndrawableMat = s_IsVita && IsUndrawableVitaParticleMaterial(shaderName, hasEffectBump, distortionBlend);
            bool hasGameplayScript = hasCombustionAncestor && !isUndrawableMat;
            if (hasGameplayScript) return false;

            ParticleSystem.MainModule main = ps.main;
            ParticleSystem.EmissionModule emission = ps.emission;
            bool hasNonNoneStopAction = main.stopAction != ParticleSystemStopAction.None;
            bool hasSubEmitters = ps.subEmitters.enabled;
            float rateOverTime = emission.rateOverTimeMultiplier;

            // Check child Collider2D only when a candidate could be classified as StopAmbient or CutDecorative.
            if (!hasActorOrCollider && !hasExcludedName && !hasPoisonSmoke &&
                ((s_Config.Ambient && !hasFireAncestor && IsAmbientParticlePath(psName, parentName, rootName, ancestorPath)) ||
                 (s_Config.Particles && !hasNonNoneStopAction && IsAllowedDecorativeParticleName(psName, rootName))))
            {
                if (ps.GetComponentInChildren<Collider2D>(true) != null)
                    hasActorOrCollider = true;
            }

            ParticleCutKind kind = ClassifyParticle(
                psName,
                parentName,
                rootName,
                ancestorPath,
                shaderName,
                s_IsVita,
                hasGameplayScript,
                hasActorOrCollider,
                hasPoisonSmoke,
                hasExcludedName,
                hasFireAncestor,
                isUiOrCanvas,
                hasNonNoneStopAction,
                hasSubEmitters,
                s_Config.Ambient,
                s_Config.Particles,
                s_Config.Bursts,
                s_Config.AimUi || s_Config.Aim,
                hasEffectBump,
                distortionBlend,
                rateOverTime,
                lightMaskLayerOff,
                hasEllipseControlOnSelf);

            if (kind == ParticleCutKind.None) return false;

            if (kind == ParticleCutKind.HideUndrawableRenderer)
            {
                if (psr == null || !psr.enabled) return false;
                var hide = new StoppedPs
                {
                    Ps = ps,
                    Id = id,
                    WasInactiveAtCut = !ps.gameObject.activeInHierarchy,
                    RendererOnly = true,
                    Renderer = psr,
                };
                psr.enabled = false;
                s_StoppedPs.Add(hide);
                s_StoppedPsIds.Add(id);
                return true;
            }

            if (kind == ParticleCutKind.StopAmbient || kind == ParticleCutKind.StopUndrawable)
            {
                var st = new StoppedPs
                {
                    Ps = ps,
                    Id = id,
                    WasPlaying = ps.isPlaying,
                    WasInactiveAtCut = !ps.gameObject.activeInHierarchy,
                    OrigEmissionEnabled = emission.enabled,
                    OrigPlayOnAwake = main.playOnAwake,
                    OrigStopAction = main.stopAction,
                    ModifiedStopState = false,
                    StoppedForLightMask = (kind == ParticleCutKind.StopUndrawable && lightMaskLayerOff),
                    Renderer = (psr != null && psr.enabled) ? psr : null,
                };
                emission.enabled = false;
                if (kind == ParticleCutKind.StopAmbient || !hasNonNoneStopAction)
                {
                    // Clear stopAction before Stop() so Disable/Destroy never fires while stopping ambient emitters.
                    st.ModifiedStopState = true;
                    if (hasNonNoneStopAction) main.stopAction = ParticleSystemStopAction.None;
                    main.playOnAwake = false;
                    ps.Stop(false, ParticleSystemStopBehavior.StopEmittingAndClear);
                }
                else
                {
                    // Undrawable pooled system with non-None stopAction: keep playback/stopAction intact with 0 emitted particles.
                    ps.Clear(false);
                }
                if (st.Renderer != null) st.Renderer.enabled = false;
                SortOrderSetterParticle sosp = ps.GetComponent<SortOrderSetterParticle>();
                if (sosp != null) DisableBehaviour(sosp, st.StoppedForLightMask, true);
                s_StoppedPs.Add(st);
                s_StoppedPsIds.Add(id);
                return true;
            }

            if (kind == ParticleCutKind.CapHighRateTelegraph)
            {
                ParticleSystem.NoiseModule tNoise = ps.noise;
                var tCut = new CutPs
                {
                    Ps = ps,
                    Id = id,
                    Max = main.maxParticles,
                    Rate = emission.rateOverTimeMultiplier,
                    Distance = emission.rateOverDistanceMultiplier,
                    Noise = tNoise.enabled,
                    OrigBursts = null,
                };
                main.maxParticles = Mathf.Max(1, Mathf.Min(tCut.Max, HighRateTelegraphMaxParticles));
                emission.rateOverTimeMultiplier = tCut.Rate * HighRateTelegraphScale;
                if (tCut.Noise) tNoise.enabled = false;
                s_CutPs.Add(tCut);
                s_CutPsIds.Add(id);
                return true;
            }

            if (kind == ParticleCutKind.CapSingle || kind == ParticleCutKind.CapShortBurnt)
            {
                bool capLife = (kind == ParticleCutKind.CapShortBurnt);
                ParticleSystem.MinMaxCurve origLife = main.startLifetime;
                ParticleSystem.MinMaxCurve clampedLife = capLife ? ClampMinMaxCurve(origLife, BurntOnGroundMaxLifetime) : origLife;
                bool lifeChanged = capLife && (
                    clampedLife.constant != origLife.constant ||
                    clampedLife.constantMin != origLife.constantMin ||
                    clampedLife.constantMax != origLife.constantMax ||
                    clampedLife.curveMultiplier != origLife.curveMultiplier);
                if (main.maxParticles <= 1 && !lifeChanged) return false;
                ParticleSystem.NoiseModule capNoise = ps.noise;
                var capCut = new CutPs
                {
                    Ps = ps,
                    Id = id,
                    Max = main.maxParticles,
                    Rate = emission.rateOverTimeMultiplier,
                    Distance = emission.rateOverDistanceMultiplier,
                    Noise = capNoise.enabled,
                    OrigBursts = null,
                    ModifiedLifetime = lifeChanged,
                    OrigLifetime = origLife,
                };
                if (main.maxParticles > 1) main.maxParticles = 1;
                if (lifeChanged) main.startLifetime = clampedLife;
                s_CutPs.Add(capCut);
                s_CutPsIds.Add(id);
                return true;
            }

            float share = (kind == ParticleCutKind.CutBurst) ? s_BurstShare : s_Share;
            ParticleSystem.NoiseModule noise = ps.noise;
            int burstCount = emission.burstCount;
            ParticleSystem.Burst[] origBursts = null;
            if (burstCount > 0)
            {
                origBursts = new ParticleSystem.Burst[burstCount];
                for (int j = 0; j < burstCount; j++)
                    origBursts[j] = emission.GetBurst(j);
            }

            var cut = new CutPs
            {
                Ps = ps,
                Id = id,
                Max = main.maxParticles,
                Rate = emission.rateOverTimeMultiplier,
                Distance = emission.rateOverDistanceMultiplier,
                Noise = noise.enabled,
                OrigBursts = origBursts,
            };
            main.maxParticles = Mathf.Max(1, Mathf.CeilToInt(cut.Max * share));
            emission.rateOverTimeMultiplier = cut.Rate * share;
            emission.rateOverDistanceMultiplier = cut.Distance * share;
            if (origBursts != null)
            {
                for (int j = 0; j < origBursts.Length; j++)
                    emission.SetBurst(j, ScaleBurst(origBursts[j], share));
            }
            if (cut.Noise) noise.enabled = false;
            s_CutPs.Add(cut);
            s_CutPsIds.Add(id);
            return true;
        }

        static void KeepCameraOff(Camera c, bool isAimGate, bool isLightCam)
        {
            if (c == null) return;
            int id = c.GetInstanceID();
            if (s_OffCameraIds.Add(id))
            {
                s_OffCameras.Add(new TrackedCamera { Cam = c, Id = id, WasEnabled = c.enabled, IsAimGate = isAimGate, IsLightCam = isLightCam });
                RefreshCameraKeepWork();
            }
            if (c.enabled) c.enabled = false;
        }

        static void KeepAimPostVolumesOff(Transform aimCore)
        {
            if (aimCore == null) return;
            PostProcessVolume[] vols = aimCore.GetComponentsInChildren<PostProcessVolume>(true);
            for (int i = 0; i < vols.Length; i++)
            {
                PostProcessVolume v = vols[i];
                if (v == null) continue;
                int id = v.GetInstanceID();
                if (s_OffAimVolumeIds.Add(id))
                {
                    s_OffAimVolumes.Add(new TrackedAimVolume { Vol = v, Id = id, WasEnabled = v.enabled, OriginalWeight = v.weight });
                    RefreshCameraKeepWork();
                }
                if (v.weight != 0f) v.weight = 0f;
                if (v.enabled) v.enabled = false;
            }
        }

        // Returns true for GamePlayCore/GameOver/AllGameObject/EffectCamera/AimingEffectCore (the Death Screen's
        // own AimingEffectCore, inactive during gameplay and owning AimingMask_MissionFailed + AimingPostEffect_Red).
        static bool IsGameOverAimCore(Transform pt)
        {
            if (pt == null) return false;
            Transform gp = pt.parent;
            if (gp != null && string.Equals(gp.name, "EffectCamera", StringComparison.Ordinal))
                return true;
            for (Transform cur = gp; cur != null; cur = cur.parent)
                if (cur.GetComponent<GameOverEffect>() != null) return true;
            return false;
        }

        static void InspectCamera(Camera c, string effLight)
        {
            if (c == null || !c.gameObject.scene.IsValid()) return;
            string cname = c.name;

            if (cname == "LightMaskCamera")
            {
                if (effLight != "game") KeepCameraOff(c, false, true);
            }
            else if (cname == "UICamera" && s_Config.Ui && c.targetTexture == null)
            {
                Transform pt = c.transform.parent;
                if (pt == null) return;
                Camera owner = pt.GetComponent<Camera>();
                if (owner == null || owner.targetTexture != null) return;
                for (int k = 0; k < s_UiFolds.Count; k++)
                    if (s_UiFolds[k].Ui == c) return;
                int added = c.cullingMask & ~owner.cullingMask;
                owner.cullingMask |= added;
                s_UiFolds.Add(new UiFold { Ui = c, Main = owner, AddedMask = added });
                RefreshCameraKeepWork();
                if (c.enabled) c.enabled = false;
            }
            else if (effLight != "game" && cname.StartsWith("AmplifyColor_", StringComparison.Ordinal) &&
                     cname != "AmplifyColor_Dark" && c.cullingMask == 0 && c.targetTexture == null)
            {
                Transform pt = c.transform.parent;
                string parent = pt != null ? pt.name : "";
                if (parent != "TransitionObj" && !parent.StartsWith("AimingEffectCore", StringComparison.Ordinal))
                    KeepCameraOff(c, false, true);
            }
            else if ((s_Config.Aim || s_Config.AimUi) && (cname == "MaskCamera" || cname == "AmplifyColor"))
            {
                Transform pt = c.transform.parent;
                if (pt != null && pt.name.StartsWith("AimingEffectCore", StringComparison.Ordinal))
                {
                    if (ShouldCutAimingEffectCore(pt.name, pt.parent != null ? pt.parent.name : null, IsGameOverAimCore(pt)))
                    {
                        KeepCameraOff(c, true, false);
                        KeepAimPostVolumesOff(pt);
                    }
                }
                else if (s_Config.MaskWave && cname == "MaskCamera" && pt != null && pt.name == "TransitionObj" && c.targetTexture != null)
                {
                    int id = c.GetInstanceID();
                    if (s_TransitionMaskCamIds.Add(id))
                    {
                        s_TransitionMaskCams.Add(new TrackedTransitionMaskCam { Cam = c, Id = id, WasEnabled = c.enabled, ActiveSinceFrame = -1 });
                        RefreshCameraKeepWork();
                    }
                }
            }
            else if (s_Config.MaskWave && cname == "MaskCamera" && c.targetTexture != null)
            {
                Transform pt = c.transform.parent;
                if (pt != null && pt.name == "TransitionObj")
                {
                    int id = c.GetInstanceID();
                    if (s_TransitionMaskCamIds.Add(id))
                    {
                        s_TransitionMaskCams.Add(new TrackedTransitionMaskCam { Cam = c, Id = id, WasEnabled = c.enabled, ActiveSinceFrame = -1 });
                        RefreshCameraKeepWork();
                    }
                }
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
                {
                    s_PoisonCameras.Add(new TrackedCamera { Cam = c, Id = id, WasEnabled = c.enabled, IsAimGate = false, IsLightCam = false });
                    RefreshCameraKeepWork();
                }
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

        static void ScanCameras(bool includeInactive, string effLight)
        {
            if (effLight == "game")
                RevertLightState();
            if (!NeedsCameraMaintenance(s_Config, effLight)) return;
            if (includeInactive)
            {
                Camera[] cams = UnityEngine.Object.FindObjectsByType<Camera>(FindObjectsInactive.Include, FindObjectsSortMode.None);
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

        static bool IsAimUiActive()
        {
            return !s_Suspended && !s_Config.Aim && s_Config.AimUi;
        }

        static bool IsGameOverEffectActive()
        {
            ApplicationCore app = PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance;
            GamePlayCore gpc = app != null ? app.GamePlayCore : null;
            GameOverEffect goe = gpc != null ? gpc.gameOverEnd : null;
            if (goe == null) return false;
            if (goe.isInEffect) return true;
            if (goe.mask != null && goe.mask.gameObject.activeInHierarchy) return true;
            if (goe.mask_Round != null && goe.mask_Round.gameObject.activeInHierarchy) return true;
            return false;
        }

        static void EnsureAimUiAssets()
        {
            if (s_AimUiTexture != null && s_AimUiEdgeSprite != null && s_AimUiFillSprite != null) return;
            const int W = 64;
            const int H = 4;
            s_AimUiTexture = new Texture2D(W, H, TextureFormat.RGBA32, false);
            s_AimUiTexture.wrapMode = TextureWrapMode.Clamp;
            s_AimUiTexture.filterMode = FilterMode.Bilinear;
            s_AimUiTexture.name = "RubAimUiMask";
            Color[] pixels = new Color[W * H];
            // Matches AimingEffect_Mask_RGBchannel_0 (rect 0..1024 of 2048): solid dark for u <= 0.88,
            // smooth feather over 0.88..0.945, transparent corridor for u >= 0.945.
            for (int x = 0; x < W; x++)
            {
                float u = (float)x / (float)(W - 1);
                float a;
                if (u <= 0.88f) a = 1f;
                else if (u >= 0.945f) a = 0f;
                else
                {
                    float t = (u - 0.88f) / (0.945f - 0.88f);
                    a = 1f - (t * t * (3f - 2f * t));
                }
                Color c = new Color(1f, 1f, 1f, a);
                for (int y = 0; y < H; y++) pixels[y * W + x] = c;
            }
            s_AimUiTexture.SetPixels(pixels);
            s_AimUiTexture.Apply(false, true);
            // Edge sprite covers 10.24 world units horizontally (64 / 6.25); child scales Y by 32 -> 20.48 units.
            s_AimUiEdgeSprite = Sprite.Create(s_AimUiTexture, new Rect(0f, 0f, W, H), new Vector2(0.5f, 0.5f), (float)W / 10.24f);
            s_AimUiEdgeSprite.name = "RubAimUiEdge";
            // Fill sprite reuses opaque pixels (0..4, 0..4) of the SAME texture so all 4 quads batch into 1 draw call.
            s_AimUiFillSprite = Sprite.Create(s_AimUiTexture, new Rect(0f, 0f, 4f, 4f), new Vector2(0.5f, 0.5f), 4f);
            s_AimUiFillSprite.name = "RubAimUiFill";
        }

        static SpriteRenderer GetOrCreateAimUiChild(Transform parent, string name, Sprite sprite, Vector3 localPos, Vector3 localScale)
        {
            Transform existing = parent.Find(name);
            GameObject go = existing != null ? existing.gameObject : new GameObject(name);
            if (existing == null)
            {
                go.transform.SetParent(parent, false);
                go.transform.localPosition = localPos;
                go.transform.localRotation = Quaternion.identity;
                go.transform.localScale = localScale;
            }
            go.layer = 5; // UI layer (rendered by Main Camera/UICamera)
            SpriteRenderer sr = go.GetComponent<SpriteRenderer>();
            if (sr == null) sr = go.AddComponent<SpriteRenderer>();
            sr.sprite = sprite;
            sr.sortingLayerID = 0;
            sr.sortingOrder = AimUiSortingOrder;
            sr.color = new Color(0.02f, 0.02f, 0.03f, 0f);
            sr.enabled = false;
            return sr;
        }

        static bool EnsureAimUiOverlay(PlayerCore player)
        {
            if (s_AimMaskAnim != null &&
                s_AimUiLeftEdge != null && s_AimUiLeftFill != null &&
                s_AimUiRightEdge != null && s_AimUiRightFill != null)
                return true;
            if (player == null) return false;
            AimingMaskAnimator ama = player.GetComponentInChildren<AimingMaskAnimator>(true);
            if (ama == null || ama.maskLeft == null || ama.maskRight == null) return false;
            EnsureAimUiAssets();
            s_AimMaskAnim = ama;
            s_AimSrcLeft = ama.maskLeft.GetComponent<SpriteRenderer>();
            s_AimSrcRight = ama.maskRight.GetComponent<SpriteRenderer>();
            Vector3 edgeScale = new Vector3(1f, 32f, 1f);
            Vector3 fillPos = new Vector3(-13.05f, 0f, 0f);
            Vector3 fillScale = new Vector3(15.86f, 20.54f, 1f);
            s_AimUiLeftEdge = GetOrCreateAimUiChild(ama.maskLeft, "RubAimUiEdge", s_AimUiEdgeSprite, Vector3.zero, edgeScale);
            s_AimUiLeftFill = GetOrCreateAimUiChild(ama.maskLeft, "RubAimUiFill", s_AimUiFillSprite, fillPos, fillScale);
            s_AimUiRightEdge = GetOrCreateAimUiChild(ama.maskRight, "RubAimUiEdge", s_AimUiEdgeSprite, Vector3.zero, edgeScale);
            s_AimUiRightFill = GetOrCreateAimUiChild(ama.maskRight, "RubAimUiFill", s_AimUiFillSprite, fillPos, fillScale);
            s_AimUiLastAlphaL = -1f;
            s_AimUiLastAlphaR = -1f;
            return true;
        }

        static void SetAimUiPair(SpriteRenderer edge, SpriteRenderer fill, float alpha, ref float lastAlpha)
        {
            if (edge == null || fill == null) return;
            if (Mathf.Abs(alpha - lastAlpha) <= 0.002f) return;
            lastAlpha = alpha;
            bool show = alpha > 0.002f;
            if (show)
            {
                Color c = new Color(0.02f, 0.02f, 0.03f, alpha);
                edge.color = c;
                fill.color = c;
            }
            if (edge.enabled != show) edge.enabled = show;
            if (fill.enabled != show) fill.enabled = show;
        }

        static void HideAimUiOverlay()
        {
            SetAimUiPair(s_AimUiLeftEdge, s_AimUiLeftFill, 0f, ref s_AimUiLastAlphaL);
            SetAimUiPair(s_AimUiRightEdge, s_AimUiRightFill, 0f, ref s_AimUiLastAlphaR);
        }

        static void DestroyAimUiOverlay()
        {
            if (s_AimUiLeftEdge != null) UnityEngine.Object.Destroy(s_AimUiLeftEdge.gameObject);
            if (s_AimUiLeftFill != null) UnityEngine.Object.Destroy(s_AimUiLeftFill.gameObject);
            if (s_AimUiRightEdge != null) UnityEngine.Object.Destroy(s_AimUiRightEdge.gameObject);
            if (s_AimUiRightFill != null) UnityEngine.Object.Destroy(s_AimUiRightFill.gameObject);
            s_AimGo = null;
            s_AimMaskAnim = null;
            s_AimSrcLeft = null;
            s_AimSrcRight = null;
            s_AimUiLeftEdge = null;
            s_AimUiLeftFill = null;
            s_AimUiRightEdge = null;
            s_AimUiRightFill = null;
            s_AimUiLastAlphaL = -1f;
            s_AimUiLastAlphaR = -1f;
        }

        static void UpdateAimUiOverlay(bool gameOverActive)
        {
            if (gameOverActive)
            {
                HideAimUiOverlay();
                return;
            }
            ApplicationCore app = PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance;
            GamePlayCore gpc = app != null ? app.GamePlayCore : null;
            PlayerCore player = gpc != null ? gpc.player : null;
            AimingAction act = player != null ? player.aimingAction : null;
            GameObject aimGo = act != null ? act.aim : null;
            if (aimGo != null) s_AimGo = aimGo;
            bool aiming = aimGo != null && aimGo.activeInHierarchy;
            if (!aiming)
            {
                if (s_AimUiLastAlphaL > 0f || s_AimUiLastAlphaR > 0f) HideAimUiOverlay();
                return;
            }
            if (!EnsureAimUiOverlay(player)) return;
            float aL = (s_AimSrcLeft != null && s_AimSrcLeft.gameObject.activeInHierarchy)
                ? Mathf.Clamp01(s_AimSrcLeft.color.a * AimUiMaxAlpha) : 0f;
            float aR = (s_AimSrcRight != null && s_AimSrcRight.gameObject.activeInHierarchy)
                ? Mathf.Clamp01(s_AimSrcRight.color.a * AimUiMaxAlpha) : 0f;
            SetAimUiPair(s_AimUiLeftEdge, s_AimUiLeftFill, aL, ref s_AimUiLastAlphaL);
            SetAimUiPair(s_AimUiRightEdge, s_AimUiRightFill, aR, ref s_AimUiLastAlphaR);
        }

        static void KeepCameras()
        {
            if (s_Suspended || !s_HasCameraKeepWork) return;
            bool removed = false;
            bool aimUi = IsAimUiActive();
            bool aimCamActive = false;
            // Tracked IsAimGate cameras and s_OffAimVolumes belong strictly to Main Camera/AimingEffectCore
            // (GameOver/AllGameObject/EffectCamera/AimingEffectCore is exempt in InspectCamera and runs its own
            // AimingMask_MissionFailed + AimingPostEffect_Red untouched). Keep Main Camera's AimingEffectCore
            // suppressed even during Game Over so re-enabling PlagueLevel_AimingPostProfile (same priority 0)
            // cannot append after AimingPostEffect_Red in PostProcessVolume.s_Active and overwrite the Death Screen.
            for (int i = s_OffCameras.Count - 1; i >= 0; i--)
            {
                TrackedCamera tc = s_OffCameras[i];
                Camera c = tc.Cam;
                if (c == null)
                {
                    s_OffCameraIds.Remove(tc.Id);
                    s_OffCameras.RemoveAt(i);
                    removed = true;
                }
                else if (tc.IsAimGate && aimUi)
                {
                    if (c.enabled)
                    {
                        c.enabled = false;
                        aimCamActive = true;
                    }
                }
                else if (c.enabled) c.enabled = false;
            }
            for (int i = s_OffAimVolumes.Count - 1; i >= 0; i--)
            {
                TrackedAimVolume tv = s_OffAimVolumes[i];
                PostProcessVolume v = tv.Vol;
                if (v == null)
                {
                    s_OffAimVolumeIds.Remove(tv.Id);
                    s_OffAimVolumes.RemoveAt(i);
                    removed = true;
                }
                else
                {
                    if (v.enabled) v.enabled = false;
                    if (v.weight != 0f) v.weight = 0f;
                }
            }
            if (ShouldUpdateAimUiOverlay(aimUi, aimCamActive, s_AimUiLastAlphaL, s_AimUiLastAlphaR,
                    s_AimGo != null && s_AimGo.activeInHierarchy))
                UpdateAimUiOverlay(IsGameOverEffectActive());
            for (int i = s_UiFolds.Count - 1; i >= 0; i--)
            {
                UiFold f = s_UiFolds[i];
                if (f.Ui == null || f.Main == null) { s_UiFolds.RemoveAt(i); removed = true; continue; }
                if (f.Ui.enabled) f.Ui.enabled = false;
                if ((f.Main.cullingMask & f.AddedMask) != f.AddedMask) f.Main.cullingMask |= f.AddedMask;
            }
            if (s_PoisonCameras.Count > 0)
            {
                bool drawPoison = (FrameClock.Count % PoisonEvery) == 0;
                for (int i = s_PoisonCameras.Count - 1; i >= 0; i--)
                {
                    TrackedCamera tc = s_PoisonCameras[i];
                    if (tc.Cam == null || VitaSwitchCuts.IsMaskThrottleManaged(tc.Id))
                    {
                        s_PoisonCameraIds.Remove(tc.Id);
                        s_PoisonCameras.RemoveAt(i);
                        removed = true;
                    }
                    else if (tc.Cam.enabled != drawPoison && tc.Cam.gameObject.activeInHierarchy)
                    {
                        tc.Cam.enabled = drawPoison;
                    }
                }
            }
            if (s_TransitionMaskCams.Count > 0)
            {
                int frame = FrameClock.Count;
                for (int i = s_TransitionMaskCams.Count - 1; i >= 0; i--)
                {
                    TrackedTransitionMaskCam tc = s_TransitionMaskCams[i];
                    if (tc.Cam == null)
                    {
                        s_TransitionMaskCamIds.Remove(tc.Id);
                        s_TransitionMaskCams.RemoveAt(i);
                        removed = true;
                        continue;
                    }
                    bool draw = ShouldDrawTransitionMaskCamera(frame, ref tc.ActiveSinceFrame, tc.Cam.gameObject.activeInHierarchy);
                    if (tc.Cam.enabled != draw)
                        tc.Cam.enabled = draw;
                }
            }
            if (removed) RefreshCameraKeepWork();
        }

        static void RestoreStoppedPs(StoppedPs s)
        {
            if (s.Renderer != null && ShouldRestoreStoppedRendererOnRevert(
                    true, s.Renderer.enabled, s.Renderer.gameObject.activeInHierarchy, s.WasInactiveAtCut))
                s.Renderer.enabled = true;
            if (s.RendererOnly || s.Ps == null) return;
            ParticleSystem.EmissionModule emission = s.Ps.emission;
            emission.enabled = s.OrigEmissionEnabled;
            if (s.ModifiedStopState)
            {
                ParticleSystem.MainModule main = s.Ps.main;
                main.playOnAwake = s.OrigPlayOnAwake;
                main.stopAction = s.OrigStopAction;
            }
            if (ShouldReplayStoppedPsOnRevert(
                    s.WasPlaying, s.WasInactiveAtCut, s.ModifiedStopState && s.OrigPlayOnAwake, s.Ps.gameObject.activeInHierarchy))
                s.Ps.Play(false);
        }

        static void RevertLow()
        {
            s_Active = false;
            s_CleanPrefabIds.Clear();
            VitaSwitchCuts.LowForceLightMaskOff = false;
            VitaSwitchCuts.LowDisableShadowMasks = false;
            VitaSwitchCuts.LowPoisonMaskEvery = 0;

            for (int i = 0; i < s_OffRenderers.Count; i++)
            {
                TrackedRenderer tr = s_OffRenderers[i];
                if (tr.Renderer != null && ShouldRestoreOnRevert(true, tr.Renderer.enabled, tr.Renderer.gameObject.activeInHierarchy, tr.WasInactive))
                    tr.Renderer.enabled = true;
            }
            s_OffRenderers.Clear();
            s_OffRendererIds.Clear();

            for (int i = 0; i < s_OffSpriteMasks.Count; i++)
            {
                TrackedSpriteMask sm = s_OffSpriteMasks[i];
                if (sm.Mask != null && ShouldRestoreStoppedRendererOnRevert(true, sm.Mask.enabled, sm.Mask.gameObject.activeInHierarchy, sm.WasInactive))
                    sm.Mask.enabled = true;
            }
            s_OffSpriteMasks.Clear();
            s_OffSpriteMaskIds.Clear();

            for (int i = 0; i < s_TrimmedTrails.Count; i++)
            {
                TrackedTrail tt = s_TrimmedTrails[i];
                if (tt.Trail != null && tt.Trail.minVertexDistance == tt.TargetMinVertexDistance)
                    tt.Trail.minVertexDistance = tt.OrigMinVertexDistance;
            }
            s_TrimmedTrails.Clear();
            s_TrimmedTrailIds.Clear();

            // Restore stopped ParticleSystemRenderers BEFORE re-enabling tracked behaviours (e.g.
            // SortOrderSetterParticle) so synchronous OnEnable() -> Set() sees psr.enabled == true
            // and computes the sortingOrder immediately for OnlySetOnStart emitters.
            for (int i = 0; i < s_StoppedPs.Count; i++)
                RestoreStoppedPs(s_StoppedPs[i]);
            s_StoppedPs.Clear();
            s_StoppedPsIds.Clear();

            for (int i = 0; i < s_OffBehaviours.Count; i++)
            {
                TrackedBehaviour tb = s_OffBehaviours[i];
                if (tb.Behaviour != null && ShouldRestoreTrackedBehaviourOnRevert(true, tb.Behaviour.enabled))
                    tb.Behaviour.enabled = true;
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

            for (int i = 0; i < s_OffAimVolumes.Count; i++)
            {
                TrackedAimVolume tv = s_OffAimVolumes[i];
                if (tv.Vol == null) continue;
                float restoredWeight = ComputeRestoredAimVolumeWeight(tv.Vol.weight, tv.OriginalWeight);
                if (tv.Vol.weight != restoredWeight)
                    tv.Vol.weight = restoredWeight;
                if (tv.WasEnabled && ShouldRestoreTrackedBehaviourOnRevert(true, tv.Vol.enabled))
                    tv.Vol.enabled = true;
            }
            s_OffAimVolumes.Clear();
            s_OffAimVolumeIds.Clear();

            for (int i = 0; i < s_PoisonCameras.Count; i++)
                if (s_PoisonCameras[i].Cam != null && s_PoisonCameras[i].WasEnabled) s_PoisonCameras[i].Cam.enabled = true;
            s_PoisonCameras.Clear();
            s_PoisonCameraIds.Clear();

            for (int i = 0; i < s_TransitionMaskCams.Count; i++)
                if (s_TransitionMaskCams[i].Cam != null) s_TransitionMaskCams[i].Cam.enabled = s_TransitionMaskCams[i].WasEnabled;
            s_TransitionMaskCams.Clear();
            s_TransitionMaskCamIds.Clear();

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
                if (c.ModifiedLifetime) main.startLifetime = c.OrigLifetime;
                emission.rateOverTimeMultiplier = c.Rate;
                emission.rateOverDistanceMultiplier = c.Distance;
                if (c.OrigBursts != null)
                {
                    int n = Mathf.Min(c.OrigBursts.Length, emission.burstCount);
                    for (int j = 0; j < n; j++)
                        emission.SetBurst(j, c.OrigBursts[j]);
                }
                noise.enabled = c.Noise;
            }
            s_CutPs.Clear();
            s_CutPsIds.Clear();

            s_MaskTargets.Clear();
            RevertDistort();
            RevertSliceWater();
            RevertMaskWave();
            RevertMeshParticles();
            RestoreOverlayCull();
            DestroyAimUiOverlay();
            ClearScanState();
            RefreshCameraKeepWork();
        }

        // ---- Runner & optional A-B-B-A harness ----

        static void EnsurePostLateHook()
        {
            if (s_PostLateTried) return;
            s_PostLateTried = true;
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
            }
        }

        [DefaultExecutionOrder(32000)]
        sealed class LowCutsRunner : MonoBehaviour
        {
            void Update() { TickUpdate(); }
            void LateUpdate() { if (!s_PostLateHooked && s_HasCameraKeepWork) KeepCameras(); }
            void OnApplicationQuit() { if (s_DumpParticles) FlushParticleDump("quit"); }
        }

        static int SumBurstCount(ParticleSystem.EmissionModule emission)
        {
            int bc = emission.burstCount;
            int total = 0;
            for (int i = 0; i < bc; i++)
            {
                ParticleSystem.Burst b = emission.GetBurst(i);
                ParticleSystem.MinMaxCurve c = b.count;
                if (c.mode == ParticleSystemCurveMode.Constant) total += Mathf.RoundToInt(c.constant);
                else if (c.mode == ParticleSystemCurveMode.TwoConstants) total += Mathf.RoundToInt(c.constantMax);
                else total += Mathf.RoundToInt(c.curveMultiplier);
            }
            return total;
        }

        static void TickParticleDump(int frame)
        {
            if (s_DumpLastSampleFrame >= 0 && frame - s_DumpLastSampleFrame < DumpSampleEvery)
                return;
            s_DumpLastSampleFrame = frame;

            string sc = CurrentSceneName();
            if (string.IsNullOrEmpty(sc) ||
                string.Equals(sc, "GameStartup", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(sc, "SceneTransition", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(sc, "TitleMenu", StringComparison.OrdinalIgnoreCase))
                return;

            if (s_PsStats == null) s_PsStats = new Dictionary<string, PsStat>(128);
            s_DumpScene = sc;
            s_DumpSampleCount++;

            ParticleSystem[] active = UnityEngine.Object.FindObjectsByType<ParticleSystem>(FindObjectsInactive.Exclude, FindObjectsSortMode.None);
            for (int i = 0; i < active.Length; i++)
            {
                ParticleSystem ps = active[i];
                if (ps == null) continue;
                int cnt = ps.particleCount;
                if (cnt <= 0 && !ps.isPlaying) continue;
                int id = ps.GetInstanceID();
                string path = FullPath(ps.transform);
                string cutSt = s_StoppedPsIds.Contains(id) ? "STOP" : (s_CutPsIds.Contains(id) ? "CUT" : "NONE");
                PsStat st;
                if (!s_PsStats.TryGetValue(path, out st))
                {
                    ParticleSystem.MainModule m = ps.main;
                    ParticleSystem.EmissionModule em = ps.emission;
                    ParticleSystem.NoiseModule nm = ps.noise;
                    ParticleSystemRenderer psr = ps.GetComponent<ParticleSystemRenderer>();
                    string sh = psr != null ? GetShaderName(psr.sharedMaterial) : "";
                    st = new PsStat
                    {
                        Path = path,
                        Shader = sh,
                        CutStatus = cutSt,
                        MaxCap = m.maxParticles,
                        RateT = em.rateOverTimeMultiplier,
                        RateD = em.rateOverDistanceMultiplier,
                        BurstTotal = SumBurstCount(em),
                        Noise = nm.enabled,
                        StopAction = (int)m.stopAction,
                        PsrEnabled = psr != null && psr.enabled,
                    };
                    s_PsStats[path] = st;
                }
                else
                {
                    st.CutStatus = cutSt;
                }
                st.Samples++;
                st.SumParticles += cnt;
                if (cnt > st.MaxParticlesSeen) st.MaxParticlesSeen = cnt;
            }

            if (s_DumpLastFlushFrame < 0) s_DumpLastFlushFrame = frame;
            if (frame - s_DumpLastFlushFrame >= DumpFlushEvery)
            {
                s_DumpLastFlushFrame = frame;
                FlushParticleDump("periodic");
            }
        }

        static void FlushParticleDump(string reason)
        {
            if (s_PsStats == null || s_PsStats.Count == 0) return;
            var list = new List<PsStat>(s_PsStats.Values);
            list.Sort(delegate(PsStat a, PsStat b)
            {
                int cmp = b.SumParticles.CompareTo(a.SumParticles);
                return cmp != 0 ? cmp : b.Samples.CompareTo(a.Samples);
            });
            CultureInfo inv = CultureInfo.InvariantCulture;
            int totalSum = 0;
            for (int i = 0; i < list.Count; i++) totalSum += list[i].SumParticles;
            float totalAvg = s_DumpSampleCount > 0 ? (float)totalSum / (float)s_DumpSampleCount : 0f;
            Debug.Log("RUB_LOW_PS_SUMMARY reason=" + reason +
                " scene=" + s_DumpScene +
                " samples=" + s_DumpSampleCount +
                " unique=" + list.Count +
                " avg_total_p=" + totalAvg.ToString("0.0", inv) +
                " frame=" + FrameClock.Count);
            int limit = list.Count < 50 ? list.Count : 50;
            for (int i = 0; i < limit; i++)
            {
                PsStat st = list[i];
                float avgP = s_DumpSampleCount > 0 ? (float)st.SumParticles / (float)s_DumpSampleCount : 0f;
                Debug.Log("RUB_LOW_PS rank=" + (i + 1) +
                    " avgP=" + avgP.ToString("0.0", inv) +
                    " maxP=" + st.MaxParticlesSeen +
                    " seen=" + st.Samples +
                    " cap=" + st.MaxCap +
                    " rT=" + st.RateT.ToString("0.#", inv) +
                    " rD=" + st.RateD.ToString("0.#", inv) +
                    " burst=" + st.BurstTotal +
                    " noise=" + (st.Noise ? "1" : "0") +
                    " stop=" + st.StopAction +
                    " psr=" + (st.PsrEnabled ? "1" : "0") +
                    " cut=" + st.CutStatus +
                    " sh=" + st.Shader +
                    " path=" + st.Path);
            }
        }

        static void ApplyAbState(bool on)
        {
            bool doLow = (s_Ab.Mode != "cosmetic");
            bool doCos = (s_Ab.Mode == "all" || s_Ab.Mode == "cosmetic");

            if (doLow)
            {
                RevertLow();
                ParsePreset(on ? s_AbOnPreset : "off");
                SyncSwitchThrottleFlags(null);
                if (on && !s_Suspended) ScanAll(true);
                else UpdateRunnerEnabled(null);
            }
            if (doCos)
            {
                s_CosmeticOff = on;
                if (!on) UnparkCosmetics();
            }
        }

        static void TickUpdate()
        {
            FrameClock.Check();
            int frame = FrameClock.Count;
            if (s_HasCameraKeepWork && !s_PostLateTried && frame >= 5)
            {
                EnsurePostLateHook();
                UpdateRunnerEnabled(null);
            }

            if (!s_Suspended && s_Config.PartsText != "off")
            {
                if (s_ScanPendingFrame >= 0 && frame >= s_ScanPendingFrame)
                {
                    s_ScanPendingFrame = -1;
                    if (IsTitleSceneLoaded())
                    {
                        s_Suspended = true;
                        RevertLow();
                        UpdateRunnerEnabled("game");
                    }
                    else
                    {
                        ScanAll(false);
                    }
                }
                else if (s_ScanActive)
                {
                    ScanStep(ScanBatchSize);
                }
                else if (frame >= s_NextCameraCheckFrame)
                {
                    string effLight = EffectiveLightMode(null);
                    ScanCameras(false, effLight);
                    s_NextCameraCheckFrame = frame + CameraRecheckEvery;
                    UpdateRunnerEnabled(effLight);
                }
            }

            if (s_DumpParticles)
                TickParticleDump(frame);
            if (HasDrawDump)
                TickDrawDump(frame);

            if (!HasAbOrWarp()) return;

            s_Ab.Tick(
                frame,
                delegate(bool isB, int seg) { ApplyAbState(isB); },
                delegate(bool isB)
                {
                    return " offR=" + s_OffRenderers.Count + " offB=" + s_OffBehaviours.Count +
                        " offC=" + (s_OffCameras.Count + s_UiFolds.Count) +
                        " cutPs=" + s_CutPs.Count + " stopPs=" + s_StoppedPs.Count;
                },
                null,
                null,
                null);
        }
    }
}
