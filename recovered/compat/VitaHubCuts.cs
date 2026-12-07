// PS Vita per-frame Camera.main cache for Rubinite on Radical (C# 5, zero reflection, Vita-only default).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/FrameCosts.cs (MainCamera)
//
// Runtime-gated: Vita default ON (1), PC default OFF (0). When OFF (and no A/B or warp env var is set),
// MainCamera() calls Camera.main directly with zero runner, zero PlayerLoop hook, and zero scene-event
// subscriptions. When ON, s_Frame is bumped once per frame from PlayerLoop.EarlyUpdate, the cache bypasses
// in TitleMenu or whenever a loaded scene set has >1 MainCamera-tagged camera, and re-queries Camera.main
// whenever the cached camera is null or !isActiveAndEnabled (matching Radical's Camera.main semantics).
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_CACHE_CAMERA_MAIN = 1|0           Cache Camera.main per frame (Vita default 1, PC default 0)
//   RUBINITE_HUB_AB            = <mode>:<secs> Optional in-session A-B-B-A toggler (camera; default 10s/seg)
//   RUBINITE_HUB_WARP          = <SceneName>   Optional clean scene warp via ApplicationCore.LoadLevel after TitleMenu

using System;
using System.Globalization;
using UnityEngine;
using UnityEngine.LowLevel;
using UnityEngine.PlayerLoop;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaHubCuts
    {
        static bool s_Installed;
        static bool s_IsVita;
        static bool s_CacheCameraMain;
        static bool s_SceneEventsHooked;
        static bool s_EarlyUpdateHooked;
        static bool s_BypassCameraCache;

        // Per-frame Camera.main cache (s_Frame bumped once per frame in PlayerLoop.EarlyUpdate).
        static Camera s_MainCamera;
        static int s_MainFrame = -1;
        static int s_Frame;

        // Optional A-B-B-A / warp runner (ONLY created when RUBINITE_HUB_AB or RUBINITE_HUB_WARP is set).
        static HubAbRunner s_Runner;
        static string s_AbMode;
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

        struct CameraCacheLoopTag { }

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

        static void BumpFrame()
        {
            s_Frame++;
        }

        static bool HasEarlyUpdateHook(PlayerLoopSystem[] sub)
        {
            if (sub == null) return false;
            for (int i = 0; i < sub.Length; i++)
                if (sub[i].type == typeof(CameraCacheLoopTag)) return true;
            return false;
        }

        static void EnsureEarlyUpdateHook()
        {
            try
            {
                PlayerLoopSystem root = PlayerLoop.GetCurrentPlayerLoop();
                PlayerLoopSystem[] systems = root.subSystemList;
                if (systems == null) return;
                for (int i = 0; i < systems.Length; i++)
                {
                    if (systems[i].type == typeof(EarlyUpdate))
                    {
                        PlayerLoopSystem[] sub = systems[i].subSystemList;
                        if (HasEarlyUpdateHook(sub))
                        {
                            s_EarlyUpdateHooked = true;
                            return;
                        }
                        int len = sub != null ? sub.Length : 0;
                        PlayerLoopSystem[] next = new PlayerLoopSystem[len + 1];
                        next[0] = new PlayerLoopSystem
                        {
                            type = typeof(CameraCacheLoopTag),
                            updateDelegate = BumpFrame,
                        };
                        for (int j = 0; j < len; j++) next[j + 1] = sub[j];
                        systems[i].subSystemList = next;
                        root.subSystemList = systems;
                        PlayerLoop.SetPlayerLoop(root);
                        s_EarlyUpdateHooked = true;
                        return;
                    }
                }
            }
            catch (Exception e)
            {
                Debug.Log("RubCompat.VitaHubCuts: EarlyUpdate hook skipped (" + e.Message + ")");
                s_EarlyUpdateHooked = false;
            }
        }

        static void EnsureSceneEvents()
        {
            if (s_SceneEventsHooked) return;
            s_SceneEventsHooked = true;
            SceneManager.sceneLoaded += OnSceneLoaded;
            SceneManager.sceneUnloaded += OnSceneUnloaded;
        }

        static void EnsureRunner()
        {
            if (s_Runner != null) return;
            var host = new GameObject("RubVitaCameraCacheAb");
            UnityEngine.Object.DontDestroyOnLoad(host);
            s_Runner = host.AddComponent<HubAbRunner>();
        }

        static void RefreshBypassState()
        {
            s_MainCamera = null;
            s_MainFrame = -1;

            Scene title = SceneManager.GetSceneByName("TitleMenu");
            if (title.IsValid() && title.isLoaded)
            {
                s_BypassCameraCache = true;
                return;
            }

            int mainCamCount = 0;
            Camera[] cams = Resources.FindObjectsOfTypeAll<Camera>();
            for (int i = 0; i < cams.Length; i++)
            {
                Camera c = cams[i];
                if (c != null && c.gameObject.scene.IsValid() && c.CompareTag("MainCamera"))
                {
                    mainCamCount++;
                    if (mainCamCount > 1)
                    {
                        s_BypassCameraCache = true;
                        return;
                    }
                }
            }
            s_BypassCameraCache = false;
        }

        static void EnsureInit()
        {
            if (s_Installed) return;
            s_Installed = true;

            string target = "pc";
            try { target = Radical.Runtime.Target() ?? "pc"; }
            catch { target = "pc"; }
            s_IsVita = string.Equals(target, "vita", StringComparison.OrdinalIgnoreCase);

            s_CacheCameraMain = ParseBool(GetEnv("RUBINITE_CACHE_CAMERA_MAIN", "RADICAL_GAME_CACHE_CAMERA_MAIN"), s_IsVita);

            string ab = GetEnv("RUBINITE_HUB_AB", "RADICAL_GAME_HUB_AB");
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
            }
            s_WarpScene = GetEnv("RUBINITE_HUB_WARP", "RADICAL_GAME_HUB_WARP");

            bool needAbOrWarp = !string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene);
            if (s_CacheCameraMain || needAbOrWarp)
            {
                EnsureSceneEvents();
                EnsureEarlyUpdateHook();
                RefreshBypassState();
            }
            if (needAbOrWarp)
                EnsureRunner();

            Debug.Log(
                "RubCompat.VitaHubCuts: target=" + target +
                " cache_camera_main=" + (s_CacheCameraMain ? "1" : "0") +
                " early_hook=" + (s_EarlyUpdateHooked ? "1" : "0"));
        }

        public static void Install()
        {
            EnsureInit();
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            EnsureEarlyUpdateHook();
            RefreshBypassState();
        }

        static void OnSceneUnloaded(Scene scene)
        {
            RefreshBypassState();
        }

        // ---- CacheCameraMain ----

        public static Camera MainCamera()
        {
            if (!s_Installed) EnsureInit();
            if (!s_CacheCameraMain || s_BypassCameraCache || !s_EarlyUpdateHooked)
                return Camera.main;
            int frame = s_Frame;
            if (frame != s_MainFrame || s_MainCamera == null || !s_MainCamera.isActiveAndEnabled)
            {
                s_MainCamera = Camera.main;
                s_MainFrame = frame;
            }
            return s_MainCamera;
        }

        // ---- Optional A-B-B-A / warp harness (never created unless env var is set) ----

        sealed class HubAbRunner : MonoBehaviour
        {
            void Update()
            {
                if (!string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene))
                    TickAb();
            }
        }

        static void ApplyAbState(bool on)
        {
            if (s_AbMode == "all" || s_AbMode == "camera")
            {
                s_CacheCameraMain = on;
                if (on)
                {
                    EnsureSceneEvents();
                    EnsureEarlyUpdateHook();
                    RefreshBypassState();
                }
                else
                {
                    s_MainCamera = null;
                    s_MainFrame = -1;
                }
            }
        }

        static void TickAb()
        {
            float now = Time.realtimeSinceStartup;
            string active = SceneManager.GetActiveScene().name ?? "";

            if (!s_TitleReached && string.Equals(active, "TitleMenu", StringComparison.OrdinalIgnoreCase))
            {
                s_TitleReached = true;
                s_TitleFrame = Time.frameCount;
            }

            if (!s_Warped && !string.IsNullOrEmpty(s_WarpScene) && s_TitleReached && Time.frameCount >= s_TitleFrame + 90)
            {
                s_Warped = true;
                if (!string.Equals(s_WarpScene, "TitleMenu", StringComparison.OrdinalIgnoreCase))
                {
                    Debug.Log("RUB_HUB_WARP loading scene=" + s_WarpScene + " via ApplicationCore.LoadLevel at frame=" + Time.frameCount);
                    try
                    {
                        PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(s_WarpScene);
                    }
                    catch (Exception e)
                    {
                        Debug.Log("RUB_HUB_WARP LoadLevel exception: " + e.Message + "; falling back to SceneManager.LoadScene");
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
                    s_AbSettleFrame = Time.frameCount + 30;
                    s_AbStartTime = -1f;
                    s_AbSegment = -1;
                    s_AbSegFrames = 0;
                    Debug.Log("RUB_HUB_AB armed on scene=" + active + " mode=" + s_AbMode +
                        " seg=" + s_AbSegSeconds.ToString("0.#", CultureInfo.InvariantCulture) + "s settle_frame=" + s_AbSettleFrame);
                }
            }

            if (string.IsNullOrEmpty(s_AbMode) || string.IsNullOrEmpty(s_AbScene)) return;
            if (s_AbStartTime < 0f)
            {
                if (s_AbSettleFrame < 0 || Time.frameCount < s_AbSettleFrame) return;
                s_AbStartTime = now;
            }

            int seg = (int)((now - s_AbStartTime) / s_AbSegSeconds);
            if (seg != s_AbSegment)
            {
                if (s_AbSegment >= 0 && s_AbSegFrames > 0)
                {
                    float dt = Mathf.Max(0.001f, now - s_AbSegStartReal);
                    float avgMs = (dt * 1000f) / (float)s_AbSegFrames;
                    Debug.Log("RUB_HUB_AB_END seg=" + s_AbSegment + " scene=" + s_AbScene +
                        " end_frame=" + Time.frameCount + " frames=" + s_AbSegFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (s_AbSegFrames / dt).ToString("0.0", CultureInfo.InvariantCulture));
                }
                if (seg >= 4)
                {
                    Debug.Log("RUB_HUB_AB_DONE scene=" + s_AbScene + " mode=" + s_AbMode + " frame=" + Time.frameCount);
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
                Debug.Log("RUB_HUB_AB_START seg=" + seg + " side=" + (isB ? "B(ON)" : "A(OFF)") +
                    " scene=" + s_AbScene + " frame=" + Time.frameCount);
            }
            s_AbSegFrames++;
        }
    }
}
