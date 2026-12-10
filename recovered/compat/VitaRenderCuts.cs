// PS Vita Render cuts (ShareGrass) for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Render.cs (ShareGrass)
//
// Deduplicates per-instance 2DxFX GrassFX materials (176 in BeastLevel, 201 managed in EyesTreeLevel) into shared
// canonical materials per (Heat, _Alpha, Speed, renderQueue, shaderKeywords) key, and supports two Vita modes:
//   - "static" (Vita default): deduplicates materials and disables _2dxFX_GrassFX (and _2dxFX_GrassFXManager) after
//     initial setup while guarding _2dxFX_GrassFX.OnDisable() so SpriteRenderers keep their initialized shared
//     GrassFX material without swapping/leaking materials — 0 grass Update() crossings/frame.
//   - "share": keeps blades swaying via _2dxFX_GrassFXManager with O(n) deferred RebuildPrimary() (one-time wind
//     phase reset ~5 frames after transition; shared first-primary Speed).
// Owns grass optimization on Vita (Low preset leaves grass visible). Gameplay is unchanged; PC default is OFF
// (zero runner, zero subscriptions, zero hooks active).
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_GRASS_SHARE  = static|share|1|0  Grass optimization mode (Vita default: static; 1/on -> static; PC: 0)
//   RUBINITE_RENDER_AB    = <mode>:<secs>     Optional in-session A-B-B-A toggler (grass, all; default 10s/seg)
//   RUBINITE_RENDER_WARP  = <SceneName>       Optional clean scene warp via ApplicationCore.LoadLevel after TitleMenu

using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaRenderCuts
    {
        const int ModeOff = 0;
        const int ModeShare = 1;
        const int ModeStatic = 2;

        static bool s_Installed;
        static bool s_IsVita;
        static int s_GrassMode;
        static int s_ConfiguredOnMode = ModeStatic;
        static bool s_NeedRebuild;
        static bool s_Batching;
        static bool s_SkippingDisable;

        struct SwappedGrass
        {
            public SpriteRenderer Renderer;
            public Material OriginalMaterial;
            public int Id;
        }
        struct TrackedGrass
        {
            public _2dxFX_GrassFX Grass;
            public int Id;
        }
        struct ParkedManager
        {
            public _2dxFX_GrassFXManager Manager;
            public int Id;
        }
        static readonly List<SwappedGrass> s_Swapped = new List<SwappedGrass>();
        static readonly HashSet<int> s_SwappedIds = new HashSet<int>();
        static readonly List<TrackedGrass> s_Registered = new List<TrackedGrass>();
        static readonly HashSet<int> s_RegisteredIds = new HashSet<int>();
        static readonly List<TrackedGrass> s_Parked = new List<TrackedGrass>();
        static readonly HashSet<int> s_ParkedIds = new HashSet<int>();
        static readonly List<ParkedManager> s_ParkedManagers = new List<ParkedManager>();
        static readonly HashSet<int> s_ParkedManagerIds = new HashSet<int>();
        static int s_PendingShareFrame = -1;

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

        static int ParseGrassMode(string raw, int fallback)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            string s = raw.ToLowerInvariant();
            if (s == "0" || s == "off" || s == "false" || s == "no") return ModeOff;
            if (s == "share" || s == "sway" || s == "manager") return ModeShare;
            if (s == "static" || s == "freeze" || s == "park") return ModeStatic;
            if (s == "1" || s == "on" || s == "true" || s == "yes") return ModeStatic;
            return fallback;
        }

        static string ModeName(int mode)
        {
            if (mode == ModeStatic) return "static";
            if (mode == ModeShare) return "share";
            return "off";
        }

        static void EnsureInit()
        {
            if (s_Installed) return;
            s_Installed = true;

            string target = "pc";
            try { target = Radical.Runtime.Target() ?? "pc"; }
            catch { target = "pc"; }
            s_IsVita = string.Equals(target, "vita", StringComparison.OrdinalIgnoreCase);

            s_GrassMode = ParseGrassMode(GetEnv("RUBINITE_GRASS_SHARE", "RADICAL_GAME_GRASS_SHARE"), s_IsVita ? ModeStatic : ModeOff);
            if (s_GrassMode != ModeOff) s_ConfiguredOnMode = s_GrassMode;

            string ab = GetEnv("RUBINITE_RENDER_AB", "RADICAL_GAME_RENDER_AB");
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
            s_WarpScene = GetEnv("RUBINITE_RENDER_WARP", "RADICAL_GAME_RENDER_WARP");

            bool needRunner = s_GrassMode != ModeOff || !string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene);
            if (needRunner)
            {
                SceneManager.sceneLoaded += OnSceneLoaded;
                if (!s_RunnerSpawned)
                {
                    s_RunnerSpawned = true;
                    var host = new GameObject("RubVitaRenderCuts");
                    UnityEngine.Object.DontDestroyOnLoad(host);
                    host.AddComponent<RenderCutsRunner>();
                }
            }

            Debug.Log(
                "RubCompat.VitaRenderCuts: target=" + target +
                " grass_share=" + ModeName(s_GrassMode));
        }

        public static void Install()
        {
            EnsureInit();
            VitaStaticSprites.Install();
        }

        public static bool ConsumeGrassRebuild()
        {
            if (!s_NeedRebuild) return false;
            s_NeedRebuild = false;
            return true;
        }

        // Defers _2dxFX_GrassFXManager.RebuildPrimary() out of Register/Unregister so bulk enable/share/revert is O(n).
        public static bool DeferGrassRebuild()
        {
            if (s_GrassMode == ModeOff && !s_Batching) return false;
            s_NeedRebuild = true;
            return true;
        }

        // True only while VitaRenderCuts parks _2dxFX_GrassFX in static mode so OnDisable does not revert/leak materials.
        public static bool ShouldSkipGrassDisable()
        {
            return s_SkippingDisable;
        }

        static void PruneDeadTracked()
        {
            for (int i = s_Swapped.Count - 1; i >= 0; i--)
            {
                if (s_Swapped[i].Renderer == null)
                {
                    s_SwappedIds.Remove(s_Swapped[i].Id);
                    s_Swapped.RemoveAt(i);
                }
            }
            for (int i = s_Registered.Count - 1; i >= 0; i--)
            {
                if (s_Registered[i].Grass == null)
                {
                    s_RegisteredIds.Remove(s_Registered[i].Id);
                    s_Registered.RemoveAt(i);
                }
            }
            for (int i = s_Parked.Count - 1; i >= 0; i--)
            {
                if (s_Parked[i].Grass == null)
                {
                    s_ParkedIds.Remove(s_Parked[i].Id);
                    s_Parked.RemoveAt(i);
                }
            }
            for (int i = s_ParkedManagers.Count - 1; i >= 0; i--)
            {
                if (s_ParkedManagers[i].Manager == null)
                {
                    s_ParkedManagerIds.Remove(s_ParkedManagers[i].Id);
                    s_ParkedManagers.RemoveAt(i);
                }
            }
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return;

            PruneDeadTracked();
            if (s_GrassMode != ModeOff)
                s_PendingShareFrame = FrameClock.Count + 5;
        }

        static void ShareGrassInActiveScenes()
        {
            long t0 = System.Diagnostics.Stopwatch.GetTimestamp();
            _2dxFX_GrassFX[] grasses = UnityEngine.Object.FindObjectsByType<_2dxFX_GrassFX>(FindObjectsSortMode.None);
            if (grasses == null || grasses.Length == 0) return;

            var shared = new Dictionary<string, Material>();
            int seen = 0;
            int changed = 0;
            CultureInfo inv = CultureInfo.InvariantCulture;

            for (int i = 0; i < grasses.Length; i++)
            {
                _2dxFX_GrassFX grass = grasses[i];
                if (grass == null || grass.ForceMaterial != null) continue;
                SpriteRenderer sr = grass.GetComponent<SpriteRenderer>();
                if (sr == null) continue;
                Material mat = sr.sharedMaterial;
                if (mat == null || mat.shader == null || mat.shader.name != "2DxFX/Standard/GrassFX") continue;
                seen++;

                string kw = mat.shaderKeywords != null && mat.shaderKeywords.Length > 0
                    ? string.Join(" ", mat.shaderKeywords)
                    : "";
                string key = grass.Heat.ToString("R", inv) + "/" +
                             grass._Alpha.ToString("R", inv) + "/" +
                             grass.Speed.ToString("R", inv) + "/" +
                             mat.renderQueue.ToString(inv) + "/" + kw;

                Material canonical;
                if (!shared.TryGetValue(key, out canonical))
                {
                    shared[key] = mat;
                    continue;
                }
                if (canonical == mat) continue;

                int id = sr.GetInstanceID();
                if (s_SwappedIds.Add(id))
                    s_Swapped.Add(new SwappedGrass { Renderer = sr, OriginalMaterial = mat, Id = id });
                sr.sharedMaterial = canonical;
                changed++;
            }

            int regged = 0;
            int parked = 0;
            if (s_GrassMode == ModeStatic)
            {
                s_Batching = true;
                s_SkippingDisable = true;
                try
                {
                    for (int i = 0; i < grasses.Length; i++)
                    {
                        _2dxFX_GrassFX grass = grasses[i];
                        if (grass == null || !grass.enabled) continue;
                        if (_2dxFX_GrassFXManager.IsManaging(grass))
                            _2dxFX_GrassFXManager.Unregister(grass);
                        grass.enabled = false;
                        int gid = grass.GetInstanceID();
                        if (s_ParkedIds.Add(gid))
                            s_Parked.Add(new TrackedGrass { Grass = grass, Id = gid });
                        parked++;
                    }
                    _2dxFX_GrassFXManager[] mgrs = UnityEngine.Object.FindObjectsByType<_2dxFX_GrassFXManager>(FindObjectsSortMode.None);
                    if (mgrs != null)
                    {
                        for (int i = 0; i < mgrs.Length; i++)
                        {
                            _2dxFX_GrassFXManager m = mgrs[i];
                            if (m == null || !m.enabled) continue;
                            m.enabled = false;
                            int mid = m.GetInstanceID();
                            if (s_ParkedManagerIds.Add(mid))
                                s_ParkedManagers.Add(new ParkedManager { Manager = m, Id = mid });
                        }
                    }
                }
                finally
                {
                    s_SkippingDisable = false;
                    s_Batching = false;
                }
            }
            else if (s_GrassMode == ModeShare)
            {
                s_Batching = true;
                try
                {
                    for (int i = 0; i < grasses.Length; i++)
                    {
                        _2dxFX_GrassFX grass = grasses[i];
                        if (grass == null || !grass.isActiveAndEnabled) continue;
                        if (!_2dxFX_GrassFXManager.IsManaging(grass))
                        {
                            _2dxFX_GrassFXManager.Register(grass);
                            int gid = grass.GetInstanceID();
                            if (s_RegisteredIds.Add(gid))
                                s_Registered.Add(new TrackedGrass { Grass = grass, Id = gid });
                            regged++;
                        }
                    }
                }
                finally
                {
                    s_Batching = false;
                }
            }

            if (changed > 0 || regged > 0 || parked > 0)
            {
                if (regged > 0) s_NeedRebuild = true;
                double ms = (System.Diagnostics.Stopwatch.GetTimestamp() - t0) * 1000.0 / System.Diagnostics.Stopwatch.Frequency;
                Debug.Log("RUB_RENDER_CUTS grass_share: mode=" + ModeName(s_GrassMode) + " " + seen + " sprites share " + shared.Count +
                    " materials (" + changed + " swapped, " + regged + " managed, " + parked + " parked, " +
                    ms.ToString("0.00", inv) + " ms, frame=" + FrameClock.Count + ")");
            }
        }

        static void RevertGrass()
        {
            int restored = 0;
            for (int i = 0; i < s_Swapped.Count; i++)
            {
                SwappedGrass sw = s_Swapped[i];
                if (sw.Renderer != null && sw.OriginalMaterial != null)
                {
                    sw.Renderer.sharedMaterial = sw.OriginalMaterial;
                    restored++;
                }
            }
            s_Swapped.Clear();
            s_SwappedIds.Clear();

            int unparked = 0;
            int unregged = 0;
            s_Batching = true;
            try
            {
                for (int i = 0; i < s_ParkedManagers.Count; i++)
                {
                    _2dxFX_GrassFXManager m = s_ParkedManagers[i].Manager;
                    if (m != null && !m.enabled) m.enabled = true;
                }
                for (int i = 0; i < s_Parked.Count; i++)
                {
                    _2dxFX_GrassFX g = s_Parked[i].Grass;
                    if (g != null && !g.enabled)
                    {
                        g.enabled = true;
                        unparked++;
                    }
                }
                for (int i = 0; i < s_Registered.Count; i++)
                {
                    _2dxFX_GrassFX g = s_Registered[i].Grass;
                    if (g != null)
                    {
                        _2dxFX_GrassFXManager.Unregister(g);
                        unregged++;
                    }
                }
            }
            finally
            {
                s_Batching = false;
            }
            s_ParkedManagers.Clear();
            s_ParkedManagerIds.Clear();
            s_Parked.Clear();
            s_ParkedIds.Clear();
            s_Registered.Clear();
            s_RegisteredIds.Clear();
            if (restored > 0 || unregged > 0 || unparked > 0)
            {
                s_NeedRebuild = true;
                Debug.Log("RUB_RENDER_CUTS grass_share: restored " + restored + " per-sprite materials (" + unregged + " unmanaged, " + unparked + " unparked)");
            }
        }

        sealed class RenderCutsRunner : MonoBehaviour
        {
            void Update() { Tick(); }
        }

        static void ApplyAbState(bool on)
        {
            if (s_AbMode == "all" || s_AbMode == "grass")
            {
                s_GrassMode = on ? s_ConfiguredOnMode : ModeOff;
                if (on) ShareGrassInActiveScenes();
                else RevertGrass();
            }
        }

        static void Tick()
        {
            int frame = FrameClock.Count;
            if (s_PendingShareFrame >= 0 && frame >= s_PendingShareFrame)
            {
                Scene trans = SceneManager.GetSceneByName("SceneTransition");
                if (trans.IsValid() && trans.isLoaded)
                {
                    s_PendingShareFrame = frame + 5;
                }
                else
                {
                    s_PendingShareFrame = -1;
                    if (s_GrassMode != ModeOff) ShareGrassInActiveScenes();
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
                    Debug.Log("RUB_RENDER_WARP loading scene=" + s_WarpScene + " via ApplicationCore.LoadLevel at frame=" + frame);
                    try
                    {
                        PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(s_WarpScene);
                    }
                    catch (Exception e)
                    {
                        Debug.Log("RUB_RENDER_WARP LoadLevel exception: " + e.Message + "; falling back to SceneManager.LoadScene");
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
                    Debug.Log("RUB_RENDER_AB armed on scene=" + active + " mode=" + s_AbMode +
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
                    Debug.Log("RUB_RENDER_AB_END seg=" + s_AbSegment + " scene=" + s_AbScene +
                        " end_frame=" + frame + " frames=" + s_AbSegFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (s_AbSegFrames / dt).ToString("0.0", CultureInfo.InvariantCulture));
                }
                if (seg >= 4)
                {
                    Debug.Log("RUB_RENDER_AB_DONE scene=" + s_AbScene + " mode=" + s_AbMode + " frame=" + frame);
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
                Debug.Log("RUB_RENDER_AB_START seg=" + seg + " side=" + (isB ? "B(ON)" : "A(OFF)") +
                    " scene=" + s_AbScene + " frame=" + frame);
            }
            s_AbSegFrames++;
        }
    }
}
