// PS Vita UpdateHub & Camera.main cache for Rubinite on Radical (C# 5, zero reflection).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/FrameCosts.cs (UpdateHub, MainCamera)
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_CACHE_CAMERA_MAIN = 1|0           Cache Camera.main per frame (Vita default 1, PC default 0)
//   RUBINITE_HUB_AB            = <mode>:<secs> Optional in-session A-B-B-A toggler (camera; default 10s/seg)
//   RUBINITE_HUB_WARP          = <SceneName>   Optional clean scene warp via ApplicationCore.LoadLevel after TitleMenu

using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaHubCuts
    {
        static bool s_Installed;
        static bool s_IsVita;
        static bool s_CacheCameraMain;

        // Per-frame Camera.main cache (s_Frame bumped once per frame in UpdateHubRunner.Update -> zero icalls on hit).
        static Camera s_MainCamera;
        static int s_MainFrame = -1;
        static int s_Frame;

        // UpdateHub state (kind 0 = Update, kind 1 = LateUpdate).
        sealed class Entry
        {
            public MonoBehaviour Owner;
            public Action Call;
            public bool Started;
            public bool Removed;
        }

        static readonly List<Entry>[] s_Lists =
        {
            new List<Entry>(256),
            new List<Entry>(128),
        };
        static readonly Dictionary<int, Entry>[] s_ByOwner =
        {
            new Dictionary<int, Entry>(256),
            new Dictionary<int, Entry>(128),
        };
        static readonly HashSet<int> s_StartedIds = new HashSet<int>();
        static readonly bool[] s_Dirty = new bool[2];
        static readonly Predicate<Entry> s_IsRemoved = IsEntryRemoved;
        static bool s_RunnerSpawned;

        // Optional A-B-B-A runner & scene warp.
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

        static bool IsEntryRemoved(Entry e)
        {
            return e.Removed;
        }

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

        static void EnsureRunner()
        {
            if (s_RunnerSpawned) return;
            s_RunnerSpawned = true;
            var host = new GameObject("RubVitaUpdateHub");
            UnityEngine.Object.DontDestroyOnLoad(host);
            host.AddComponent<UpdateHubRunner>();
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

            SceneManager.sceneLoaded += OnSceneLoaded;
            EnsureRunner();

            Debug.Log(
                "RubCompat.VitaHubCuts: target=" + target +
                " update_hub=1" +
                " cache_camera_main=" + (s_CacheCameraMain ? "1" : "0"));
        }

        public static void Install()
        {
            EnsureInit();
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            s_MainCamera = null;
            s_MainFrame = -1;
            // Prune destroyed ids from s_StartedIds only on scene transitions if it grows large.
            if (s_StartedIds.Count > 2048)
                s_StartedIds.Clear();
        }

        // ---- 1. UpdateHub ----

        public static void HubAdd(MonoBehaviour owner, Action call, int kind, bool needsStart)
        {
            if (!s_Installed) EnsureInit();
            else if (!s_RunnerSpawned) EnsureRunner();
            if (owner == null || call == null) return;

            int id = owner.GetInstanceID();
            Dictionary<int, Entry> map = s_ByOwner[kind];
            Entry old;
            if (map.TryGetValue(id, out old))
            {
                old.Removed = true;
                s_Dirty[kind] = true;
            }

            bool started = !needsStart || s_StartedIds.Contains(id);
            var entry = new Entry
            {
                Owner = owner,
                Call = call,
                Started = started,
                Removed = false,
            };
            map[id] = entry;
            s_Lists[kind].Add(entry);
        }

        public static void HubMarkStarted(MonoBehaviour owner, int kind)
        {
            if (owner == null) return;
            int id = owner.GetInstanceID();
            s_StartedIds.Add(id);
            Entry entry;
            if (s_ByOwner[kind].TryGetValue(id, out entry))
                entry.Started = true;
        }

        public static void HubRemove(MonoBehaviour owner, int kind)
        {
            if (owner == null) return;
            int id = owner.GetInstanceID();
            Dictionary<int, Entry> map = s_ByOwner[kind];
            Entry entry;
            if (!map.TryGetValue(id, out entry)) return;
            entry.Removed = true;
            map.Remove(id);
            s_Dirty[kind] = true;
        }

        static void RunHub(int kind)
        {
            List<Entry> list = s_Lists[kind];
            int count = list.Count;
            for (int i = 0; i < count; i++)
            {
                Entry entry = list[i];
                if (entry.Removed || !entry.Started) continue;
                if (entry.Owner == null)
                {
                    entry.Removed = true;
                    s_Dirty[kind] = true;
                    continue;
                }
                try
                {
                    entry.Call();
                }
                catch (Exception e)
                {
                    Debug.LogException(e);
                }
            }
            if (s_Dirty[kind])
            {
                list.RemoveAll(s_IsRemoved);
                s_Dirty[kind] = false;
            }
        }

        // ---- 2. CacheCameraMain ----

        public static Camera MainCamera()
        {
            if (!s_Installed) EnsureInit();
            if (!s_CacheCameraMain) return Camera.main;
            int frame = s_Frame;
            if (frame != s_MainFrame || s_MainCamera == null)
            {
                s_MainCamera = Camera.main;
                s_MainFrame = frame;
            }
            return s_MainCamera;
        }

        // ---- Runner & optional A-B-B-A harness ----

        sealed class UpdateHubRunner : MonoBehaviour
        {
            void Update()
            {
                s_Frame++;
                RunHub(0);
                if (!string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene))
                    TickAb();
            }

            void LateUpdate()
            {
                RunHub(1);
            }
        }

        static void ApplyAbState(bool on)
        {
            if (s_AbMode == "all" || s_AbMode == "camera")
            {
                s_CacheCameraMain = on;
                s_MainCamera = null;
                s_MainFrame = -1;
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
