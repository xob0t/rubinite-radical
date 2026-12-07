// PS Vita boss-specific performance cuts for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Perf9.cs (WarmGhostPuppets)
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_PUPPET_WARM  = 0..8|on|off   Pre-instantiate inactive GhostPuppetCore copies for GhostBullet2.LateUpdate
//                                         (Vita default 3, PC default 0)
//   RUBINITE_BOSS_AB      = <mode>:<secs> Optional in-session A-B-B-A toggler (all, puppet; default 10s/seg)
//   RUBINITE_BOSS_WARP    = <SceneName>   Optional clean scene warp via ApplicationCore.LoadLevel after TitleMenu

using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaBossCuts
    {
        static bool s_Installed;
        static bool s_IsVita;

        static int s_PuppetWarmCount;
        static bool s_PuppetWarmActive;

        // GhostPuppetCore warm queue tracking (only populated while active or in A/B mode).
        static readonly Dictionary<int, Queue<GhostPuppetCore>> s_WarmPuppets = new Dictionary<int, Queue<GhostPuppetCore>>();
        static GhostPuppetCore s_KnownPuppetPrefab;
        static int s_WarmTaken;
        static int s_WarmMissed;

        // Optional A-B-B-A runner & scene warp.
        static bool s_RunnerSpawned;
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

        static string GetEnv(string rubName, string radName)
        {
            string v = Environment.GetEnvironmentVariable(rubName);
            if (!string.IsNullOrEmpty(v)) return v.Trim();
            v = Environment.GetEnvironmentVariable(radName);
            return string.IsNullOrEmpty(v) ? null : v.Trim();
        }

        static int ParseWarmCount(string raw, int fallback)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            string s = raw.ToLowerInvariant();
            if (s == "off" || s == "false" || s == "no") return 0;
            if (s == "on" || s == "true" || s == "yes") return 3;
            int n;
            if (int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out n))
                return Mathf.Clamp(n, 0, 8);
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

            s_PuppetWarmCount = ParseWarmCount(GetEnv("RUBINITE_PUPPET_WARM", "RADICAL_GAME_PUPPET_WARM"), s_IsVita ? 3 : 0);
            s_PuppetWarmActive = s_PuppetWarmCount > 0;

            string ab = GetEnv("RUBINITE_BOSS_AB", "RADICAL_GAME_BOSS_AB");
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
                if (s_PuppetWarmCount <= 0 && (s_AbMode == "all" || s_AbMode == "puppet"))
                    s_PuppetWarmCount = 3;
            }
            s_WarpScene = GetEnv("RUBINITE_BOSS_WARP", "RADICAL_GAME_BOSS_WARP");

            bool anyEnabled = s_PuppetWarmActive ||
                              !string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene);
            if (anyEnabled)
                SceneManager.sceneLoaded += OnSceneLoaded;

            bool needRunner = !string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene);
            if (needRunner && !s_RunnerSpawned)
            {
                s_RunnerSpawned = true;
                var host = new GameObject("RubVitaBossCuts");
                UnityEngine.Object.DontDestroyOnLoad(host);
                host.AddComponent<BossCutsRunner>();
            }

            Debug.Log(
                "RubCompat.VitaBossCuts: target=" + target +
                " puppet_warm=" + (s_PuppetWarmActive ? s_PuppetWarmCount.ToString(CultureInfo.InvariantCulture) : "0"));
        }

        public static void Install()
        {
            EnsureInit();
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return;

            // Clear per-scene caches (scene objects are destroyed on scene unload).
            s_WarmPuppets.Clear();
            s_KnownPuppetPrefab = null;
            s_WarmTaken = 0;
            s_WarmMissed = 0;
        }

        // ---- WarmGhostPuppets ----

        public static void OnGhostCoreInit(GhostCore core)
        {
            if (!s_Installed) EnsureInit();
            if (core == null) return;
            bool track = s_PuppetWarmActive || !string.IsNullOrEmpty(s_AbMode);
            if (!track) return;

            GhostBullet2 bullet = core.bullet2Prefab;
            if (bullet == null || bullet.puppetPrefab == null) return;
            s_KnownPuppetPrefab = bullet.puppetPrefab;

            if (s_PuppetWarmActive && s_PuppetWarmCount > 0)
                WarmPrefab(s_KnownPuppetPrefab, s_PuppetWarmCount);
        }

        static void WarmPrefab(GhostPuppetCore prefab, int count)
        {
            if (prefab == null || count <= 0) return;
            int id = prefab.GetInstanceID();
            Queue<GhostPuppetCore> q;
            if (!s_WarmPuppets.TryGetValue(id, out q))
            {
                q = new Queue<GhostPuppetCore>();
                s_WarmPuppets[id] = q;
            }
            int live = 0;
            foreach (GhostPuppetCore item in q)
                if (item != null) live++;
            int need = count - live;
            if (need <= 0) return;

            GameObject go = prefab.gameObject;
            bool wasActive = go.activeSelf;
            go.SetActive(false);
            try
            {
                for (int i = 0; i < need; i++)
                {
                    GhostPuppetCore copy = UnityEngine.Object.Instantiate(prefab);
                    if (copy != null) q.Enqueue(copy);
                }
            }
            finally
            {
                go.SetActive(wasActive);
            }
            Debug.Log("RUB_BOSS_CUTS puppet_warm: pre-warmed " + need + " inactive copies of " + prefab.name + " (queue=" + q.Count + ")");
        }

        static void ClearWarmPuppets()
        {
            int destroyed = 0;
            foreach (KeyValuePair<int, Queue<GhostPuppetCore>> kv in s_WarmPuppets)
            {
                Queue<GhostPuppetCore> q = kv.Value;
                while (q.Count > 0)
                {
                    GhostPuppetCore c = q.Dequeue();
                    if (c != null && c.gameObject != null)
                    {
                        UnityEngine.Object.Destroy(c.gameObject);
                        destroyed++;
                    }
                }
            }
            s_WarmPuppets.Clear();
            if (destroyed > 0)
                Debug.Log("RUB_BOSS_CUTS puppet_warm: released " + destroyed + " unused warm copies");
        }

        public static GhostPuppetCore InstantiateWarmPuppet(GhostPuppetCore original, Vector3 position, Quaternion rotation)
        {
            if (!s_Installed) EnsureInit();
            if (s_PuppetWarmActive && original != null)
            {
                Queue<GhostPuppetCore> q;
                if (s_WarmPuppets.TryGetValue(original.GetInstanceID(), out q))
                {
                    while (q.Count > 0)
                    {
                        GhostPuppetCore c = q.Dequeue();
                        if (c == null) continue;
                        s_WarmTaken++;
                        c.transform.SetPositionAndRotation(position, rotation);
                        c.gameObject.SetActive(true);
                        Debug.Log("RUB_BOSS_CUTS puppet_warm: handed out copy #" + s_WarmTaken + " (" + q.Count + " left)");
                        return c;
                    }
                }
                s_WarmMissed++;
                Debug.Log("RUB_BOSS_CUTS puppet_warm: queue empty, Instantiate fallback (#" + s_WarmMissed + ")");
            }
            return UnityEngine.Object.Instantiate(original, position, rotation);
        }

        // ---- Optional A-B-B-A harness & scene warp ----

        sealed class BossCutsRunner : MonoBehaviour
        {
            void Update() { Tick(); }
        }

        static void ApplyAbState(bool on)
        {
            bool doPuppet = (s_AbMode == "all" || s_AbMode == "puppet");

            if (doPuppet)
            {
                s_PuppetWarmActive = on;
                if (on)
                {
                    if (s_KnownPuppetPrefab != null)
                        WarmPrefab(s_KnownPuppetPrefab, s_PuppetWarmCount > 0 ? s_PuppetWarmCount : 3);
                }
                else
                {
                    ClearWarmPuppets();
                }
            }
        }

        static void Tick()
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
                    Debug.Log("RUB_BOSS_WARP loading scene=" + s_WarpScene + " via ApplicationCore.LoadLevel at frame=" + Time.frameCount);
                    try
                    {
                        PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(s_WarpScene);
                    }
                    catch (Exception e)
                    {
                        Debug.Log("RUB_BOSS_WARP LoadLevel exception: " + e.Message + "; falling back to SceneManager.LoadScene");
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
                    Debug.Log("RUB_BOSS_AB armed on scene=" + active + " mode=" + s_AbMode +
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
                    Debug.Log("RUB_BOSS_AB_END seg=" + s_AbSegment + " scene=" + s_AbScene +
                        " end_frame=" + Time.frameCount + " frames=" + s_AbSegFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (s_AbSegFrames / dt).ToString("0.0", CultureInfo.InvariantCulture));
                }
                if (seg >= 4)
                {
                    Debug.Log("RUB_BOSS_AB_DONE scene=" + s_AbScene + " mode=" + s_AbMode + " frame=" + Time.frameCount);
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
                Debug.Log("RUB_BOSS_AB_START seg=" + seg + " side=" + (isB ? "B(ON)" : "A(OFF)") +
                    " scene=" + s_AbScene + " frame=" + Time.frameCount);
            }
            s_AbSegFrames++;
        }
    }
}
