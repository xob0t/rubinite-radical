// Vita graphics quality defaults, PC-only settings menu cleanup, and oversized RenderTexture asset scaling
// for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Menus.cs      (GraphicsPage, SettingTabs, VSyncOnly)
//   - tools/downgrade/compat/FrameCosts.cs (MaskScale)
//   - tools/downgrade/perf_rules.py        (VITA_RT_HALF / 1920x1080 -> screen RT scaling)
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_GRAPHIC_QUALITY = low|medium|high|save  Override DataSaver.GetGraphicQuality without editing SettingData.json
//                                                    (Vita defaults to forced low; PC defaults to save)
//   RUBINITE_PC_SETTINGS     = 0|1                   0: hide PC-only menu rows & Graphic Quality, force VSync (Vita default);
//                                                    1: show all (PC default)
//   RUBINITE_RT_CAP          = 1|0                   1: scale >screen RenderTexture assets on load (Vita default); 0: off (PC default)
//   RUBINITE_RT_HALF         = 1|0                   1: cap mask RenderTextures at <= 0.5x screen (Vita default); 0: off (PC default)
//   RUBINITE_RT_SHOWN        = 1|0                   1: a resizer's RenderTexture that a RawImage shows on screen (the kill
//                                                    silhouette's CharacterMask) stays at >= 0.5x screen whatever the
//                                                    graphic quality, the size the game gives it on the Switch (Vita default);
//                                                    0: it follows GraphicQuality like the other masks (PC default)
//   RUBINITE_UI_PIXEL_SNAP   = 1|0                   1: screen-space canvases are pixel-perfect (Canvas.pixelPerfect), so
//                                                    the UI, laid out for 1920x1080 and drawn at half that, keeps whole
//                                                    pixels (Vita default); 0: as the scene has them (PC default)
//   RUBINITE_RT_DUMP         = 1|0                   1: log RenderTexture inventory on scene load (default 0)
//   RUBINITE_QUALITY_BENCH   = 1|0                   Explicit opt-in gate for benchmark warp/A-B/quit harness (default 0)
//   RUBINITE_QUALITY_AB      = <mode>:<seconds>      Optional in-session A-B-B-A toggler (quality, rt-cap, all; requires BENCH=1)

using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;
using UnityEngine.Experimental.Rendering;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

namespace RubCompat
{
    public static class VitaQuality
    {
        static bool s_Installed;
        static bool s_IsVita;
        static bool s_HidePcSettings;
        static bool s_RtCap;
        static bool s_HalfMasks;
        static bool s_ShownMasks;
        static bool s_PixelSnap;
        static int s_SnappedCanvases;
        // SliceScreenTexture's size against what the game asks for (RUBINITE_SLICE_RT_SCALE).
        const string SliceScreenName = "SliceScreenTexture";
        static float s_SliceScale = 1f;
        static int s_QualityOverride = -1; // -1 = use save file; 0 = High, 1 = Medium, 2 = Low

        // A/B and scoreboard harness state (off unless RUBINITE_QUALITY_AB / RUBINITE_WARP_SCENE is set).
        static string s_AbMode;
        static float s_AbSegSeconds;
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
        static int s_WarpQuitAfter;
        static int s_ScoreboardStartFrame = -1;
        static float s_ScoreboardStartReal;
        static bool s_BeforeRenderHooked;
        static bool s_RtDump;
        static int s_NextRtDumpFrame = 600;

        // Cached original row positions for GraphSettingPaper (page may be opened repeatedly).
        static readonly Dictionary<int, Vector2> s_RowPlaces = new Dictionary<int, Vector2>();

        // Cached original RenderTexture asset dimensions & formats (by instance ID) so A/B toggling can restore cleanly.
        struct RtOrigSize
        {
            public int W;
            public int H;
            public GraphicsFormat ColorFmt;
            public GraphicsFormat DepthFmt;
        }
        static readonly Dictionary<int, RtOrigSize> s_RtOrig = new Dictionary<int, RtOrigSize>();
        static readonly Dictionary<int, bool> s_HalfMaskById = new Dictionary<int, bool>();
        // Instance IDs of the RenderTextures some RawImage shows (RUBINITE_RT_SHOWN); null = to be collected again
        // (after a scene load).
        static HashSet<int> s_ShownRtIds;
        // The least share of the screen, on each side, a shown RenderTexture keeps.
        const float ShownMinScale = 0.5f;

        // Screen-space masks and tutorial preview RTs that stay <= 0.5x screen on Vita (from rubinite-vita perf_rules.py).
        static readonly string[] HalfMaskNames =
        {
            "LightingMap",
            "CharacterMask",
            "AimingMask",
            "AimingMask_MissionFailed",
            "CamMask_MemoryTransition",
            "SliceScreenLightMaskTexture",
            "PoisonMaskRenderTexture",
            "ShadowInPlatformMaskTexture",
            "ShadowInWaterMaskTexture",
            "FogMaskRenderTexture",
            "FogRenderTexture",
            "FoucsTutorial",
        };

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

        // RUBINITE_SLICE_RT_SCALE = <0.25..1>: the slice screen's texture at that share of its size on each side.
        public static float ResolveSliceScale(bool isVita, string raw)
        {
            float v;
            if (!string.IsNullOrEmpty(raw) &&
                float.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out v) && v >= 0.25f && v <= 1f)
                return v;
            return 1f;
        }

        public static int ResolveDefaultGraphicQuality(bool isVita)
        {
            return isVita ? 2 : 0;
        }

        // Vita forces Low (2) regardless of SettingData.json unless explicitly overridden via
        // RUBINITE_GRAPHIC_QUALITY / RADICAL_GAME_GRAPHIC_QUALITY (for A/B testing).
        // PC defaults to -1 (read the player's saved GraphicQuality unchanged).
        public static int ResolveQualityOverride(bool isVita, string raw)
        {
            if (!string.IsNullOrEmpty(raw))
            {
                string s = raw.Trim().ToLowerInvariant();
                if (s == "high" || s == "0") return 0;
                if (s == "medium" || s == "med" || s == "1") return 1;
                if (s == "low" || s == "2") return 2;
                if (s == "save") return -1;
            }
            return isVita ? 2 : -1;
        }

        public static bool ResolveHidePcSettings(bool isVita, string raw)
        {
            return !ParseBool(raw, !isVita);
        }

        static void EnsureInit()
        {
            if (s_Installed) return;
            s_Installed = true;

            string target = "pc";
            try { target = Radical.Runtime.Target() ?? "pc"; }
            catch { target = "pc"; }
            s_IsVita = string.Equals(target, "vita", StringComparison.OrdinalIgnoreCase);

            s_QualityOverride = ResolveQualityOverride(s_IsVita, GetEnv("RUBINITE_GRAPHIC_QUALITY", "RADICAL_GAME_GRAPHIC_QUALITY"));
            s_HidePcSettings = ResolveHidePcSettings(s_IsVita, GetEnv("RUBINITE_PC_SETTINGS", "RADICAL_GAME_PC_SETTINGS"));
            s_RtCap = ParseBool(GetEnv("RUBINITE_RT_CAP", "RADICAL_GAME_RT_CAP"), s_IsVita);
            s_HalfMasks = ParseBool(GetEnv("RUBINITE_RT_HALF", "RADICAL_GAME_RT_HALF"), s_IsVita);
            s_ShownMasks = ParseBool(GetEnv("RUBINITE_RT_SHOWN", "RADICAL_GAME_RT_SHOWN"), s_IsVita);
            s_PixelSnap = ParseBool(GetEnv("RUBINITE_UI_PIXEL_SNAP", "RADICAL_GAME_UI_PIXEL_SNAP"), s_IsVita);
            s_RtDump = ParseBool(GetEnv("RUBINITE_RT_DUMP", "RADICAL_GAME_RT_DUMP"), false);
            s_SliceScale = ResolveSliceScale(s_IsVita, GetEnv("RUBINITE_SLICE_RT_SCALE", "RADICAL_GAME_SLICE_RT_SCALE"));

            bool benchEnabled = ParseBool(GetEnv("RUBINITE_QUALITY_BENCH", "RADICAL_GAME_QUALITY_BENCH"), false);
            if (benchEnabled)
            {
                string ab = GetEnv("RUBINITE_QUALITY_AB", "RADICAL_GAME_QUALITY_AB");
                if (!string.IsNullOrEmpty(ab))
                {
                    string[] parts = ab.Split(':');
                    s_AbMode = parts[0].Trim().ToLowerInvariant();
                    float secs = 15f;
                    if (parts.Length >= 2)
                    {
                        float parsed;
                        if (float.TryParse(parts[1], NumberStyles.Float, CultureInfo.InvariantCulture, out parsed) && parsed >= 3f)
                            secs = parsed;
                    }
                    s_AbSegSeconds = secs;
                }
                s_WarpScene = GetEnv("RUBINITE_WARP_SCENE", "RADICAL_GAME_WARP_SCENE");
                string quitAfterRaw = GetEnv("RUBINITE_WARP_QUIT_AFTER", "RADICAL_GAME_WARP_QUIT_AFTER");
                int quitAfter;
                if (!string.IsNullOrEmpty(quitAfterRaw) &&
                    int.TryParse(quitAfterRaw, NumberStyles.Integer, CultureInfo.InvariantCulture, out quitAfter) &&
                    quitAfter > 0)
                    s_WarpQuitAfter = quitAfter;
            }
            if ((!string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene) || s_WarpQuitAfter > 0 || s_RtDump) && !s_BeforeRenderHooked)
            {
                s_BeforeRenderHooked = true;
                var host = new GameObject("RubVitaQualityAb");
                UnityEngine.Object.DontDestroyOnLoad(host);
                host.AddComponent<AbRunner>();
            }

            if (s_RtCap || !string.IsNullOrEmpty(s_AbMode) || s_RtDump || s_ShownMasks || s_PixelSnap)
                SceneManager.sceneLoaded += OnSceneLoaded;

            Debug.Log(
                "RubCompat.VitaQuality: target=" + target +
                " default_quality=" + (s_IsVita ? "Low" : "High") +
                " override_quality=" + (s_QualityOverride < 0 ? "save" : QualityName(s_QualityOverride)) +
                " hide_pc_settings=" + (s_HidePcSettings ? "1" : "0") +
                " rt_cap=" + (s_RtCap ? "1" : "0") +
                " rt_half=" + (s_HalfMasks ? "1" : "0") +
                " rt_shown=" + (s_ShownMasks ? "1" : "0") +
                " ui_pixel_snap=" + (s_PixelSnap ? "1" : "0") +
                (string.IsNullOrEmpty(s_AbMode) ? "" : " ab=" + s_AbMode + ":" + s_AbSegSeconds.ToString("0.#", CultureInfo.InvariantCulture)));
        }

        static string QualityName(int q)
        {
            if (q == 0) return "High";
            if (q == 1) return "Medium";
            if (q == 2) return "Low";
            return q.ToString(CultureInfo.InvariantCulture);
        }

        // Prepended to ApplicationCore.Awake (before frame 0 renders).
        public static void Install()
        {
            EnsureInit();
            if (s_RtCap || s_RtDump)
                ApplyRenderTextureScaling("Startup");
        }

        // Called by GraphicData.SetDefault(): Low (2) on Vita, High (0) on PC.
        public static int DefaultGraphicQuality()
        {
            EnsureInit();
            return ResolveDefaultGraphicQuality(s_IsVita);
        }

        // Called by DataSaver.GetGraphicQuality(): returns >= 0 to override without modifying SettingData.json
        // (Vita defaults to 2 = Low regardless of save; explicit RUBINITE_GRAPHIC_QUALITY overrides for A/B),
        // or -1 on PC to fall through to the player's saved GraphicQuality.
        public static int OverrideGraphicQuality()
        {
            EnsureInit();
            return s_QualityOverride;
        }

        // Called by DataSaver.GetFrameRateMode(): forces FrameRateMode.VSync (0, 60 fps) when PC settings are hidden.
        public static bool VSyncOnly()
        {
            EnsureInit();
            return s_HidePcSettings;
        }

        static bool IsHalfMask(RenderTexture rt)
        {
            if (rt == null) return false;
            int id = rt.GetInstanceID();
            bool half;
            if (!s_HalfMaskById.TryGetValue(id, out half))
            {
                string name = rt.name;
                half = !string.IsNullOrEmpty(name) && Array.IndexOf(HalfMaskNames, name) >= 0;
                s_HalfMaskById[id] = half;
            }
            return half;
        }

        // Called by RenderTextureResizeWithScreen.ApplySize right after GetExtraScale. ApplySize multiplies the result by
        // the graphic quality's render scale unless the resizer ignores the quality.
        public static float MaskScale(float scale, RenderTexture rt, RenderTextureResizeWithScreen resizer)
        {
            EnsureInit();
            float s = MaskScaleOf(scale, rt);
            if (s_SliceScale < 1f && rt != null && rt.name == SliceScreenName) s *= s_SliceScale;
            if (s_ShownMasks && rt != null && IsShownRt(rt))
            {
                // RenderTextureResizeWithScreen applies the quality unless ignoreGraphicQuality is set and the resizer
                // isn't switchOnly (off the Switch, a switchOnly resizer's flags are ignored).
                bool qualityApplies = resizer == null || !resizer.ignoreGraphicQuality || resizer.switchOnly;
                float quality = qualityApplies ? CurrentRenderScale() : 1f;
                if (quality > 0f && s * quality < ShownMinScale) s = ShownMinScale / quality;
            }
            return s;
        }

        // A RenderTexture that a RawImage draws on screen shows its own pixels, magnified by however much smaller than
        // the screen it is; the masks Amplify Color and the light shaders blend with stay soft at any size. In
        // Rubinite's data: CharacterMask (the red-and-white kill silhouette: GameWin, the execution cutscenes, the
        // witch's final strike) and FoucsTutorial (the tutorial previews, a fixed-size asset ApplyRenderTextureScaling
        // keeps at 0.5x).
        static bool IsShownRt(RenderTexture rt)
        {
            if (s_ShownRtIds == null)
            {
                s_ShownRtIds = new HashSet<int>();
                RawImage[] images;
                try { images = Resources.FindObjectsOfTypeAll<RawImage>(); }
                catch { images = null; }
                if (images != null)
                {
                    for (int i = 0; i < images.Length; i++)
                    {
                        RawImage img = images[i];
                        if (img == null) continue;
                        RenderTexture t = img.texture as RenderTexture;
                        if (t != null) s_ShownRtIds.Add(t.GetInstanceID());
                    }
                }
            }
            return s_ShownRtIds.Contains(rt.GetInstanceID());
        }

        static float MaskScaleOf(float scale, RenderTexture rt)
        {
            if (!s_RtCap && s_AbMode == "rt-cap" && Screen.width == 960 && Screen.height == 544)
                return scale * 2.0f; // Faithfully emulate pre-PR 1920x1080 SetResolution target during rt-cap A-side.
            if (!s_HalfMasks || rt == null || scale <= 0.5f) return scale;
            // On Medium/Low, DataSaver.GetRenderScale() already scales by 0.5x/0.25x; only halve extraScale on High.
            if (CurrentRenderScale() <= 0.5f) return scale;
            return IsHalfMask(rt) ? 0.5f : scale;
        }

        static float CurrentRenderScale()
        {
            int q = s_QualityOverride;
            if (q < 0)
            {
                try { q = (int)DataSaver.GetGraphicQuality(); }
                catch { q = s_IsVita ? 2 : 0; }
            }
            if (q == 1) return 0.5f;
            if (q == 2) return 0.25f;
            return 1.0f;
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            s_ShownRtIds = null;
            string name = string.IsNullOrEmpty(scene.name) ? SceneManager.GetActiveScene().name : scene.name;
            if (string.IsNullOrEmpty(name)) name = "<unnamed>";
            if (s_PixelSnap) SnapCanvases(name);
            ApplyRenderTextureScaling(name);
        }

        // Rubinite's UI is laid out on a 1920x1080 reference (CanvasScaler) and the Vita draws it at 960x544, half that:
        // every odd-sized or odd-placed element then has its edges half way across a pixel. Its pixel art is
        // point-filtered, so its texels come out one and two pixels wide, and an edge that lands exactly on a pixel's
        // centre samples the neighbouring texel: in a sprite sheet with no gutter, the next frame's (the saving icon's
        // last frame shows the frame beside it as a one-pixel line; Unity does the same at 960x544). A pixel-perfect
        // canvas puts every Graphic's rect on whole pixels (Graphic.GetPixelAdjustedRect), as the game already does on
        // 68 of its 770 screen-space canvases. The prefab assets are marked too, so canvases instantiated later are
        // pixel-perfect from the start. World-space canvases are left alone.
        static void SnapCanvases(string sceneName)
        {
            Canvas[] canvases;
            try { canvases = Resources.FindObjectsOfTypeAll<Canvas>(); }
            catch { return; }
            if (canvases == null) return;
            int snapped = 0;
            for (int i = 0; i < canvases.Length; i++)
            {
                Canvas c = canvases[i];
                if (c == null || !c.isRootCanvas || c.renderMode == RenderMode.WorldSpace || c.pixelPerfect) continue;
                c.pixelPerfect = true;
                snapped++;
                // Graphics built their meshes before; rebuild them on whole pixels.
                Graphic[] graphics = c.GetComponentsInChildren<Graphic>(true);
                for (int g = 0; g < graphics.Length; g++)
                    if (graphics[g] != null) graphics[g].SetVerticesDirty();
            }
            s_SnappedCanvases += snapped;
            if (snapped > 0)
                Debug.Log("RUB_UI [" + sceneName + "] pixel-perfect: " + snapped + " screen-space canvases (" + s_SnappedCanvases + " in all)");
        }

        static bool IsLutRt(RenderTexture rt)
        {
            if (rt == null) return false;
            string name = rt.name;
            return !string.IsNullOrEmpty(name) && name.IndexOf("Lut", StringComparison.OrdinalIgnoreCase) >= 0;
        }

        static void ClearRenderTexture(RenderTexture rt)
        {
            RenderTexture prev = RenderTexture.active;
            RenderTexture.active = rt;
            GL.Clear(true, true, Color.clear);
            RenderTexture.active = prev;
        }

        static HashSet<int> CollectResizerOwnedRtIds()
        {
            HashSet<int> owned = null;
            RenderTextureResizeWithScreen[] resizers;
            try { resizers = Resources.FindObjectsOfTypeAll<RenderTextureResizeWithScreen>(); }
            catch { return null; }
            if (resizers == null || resizers.Length == 0) return null;
            for (int i = 0; i < resizers.Length; i++)
            {
                RenderTextureResizeWithScreen r = resizers[i];
                if (r == null || r.rt == null) continue;
                if (owned == null) owned = new HashSet<int>();
                owned.Add(r.rt.GetInstanceID());
            }
            return owned;
        }

        static void RefreshResizers()
        {
            RenderTextureResizeWithScreen[] resizers;
            try { resizers = Resources.FindObjectsOfTypeAll<RenderTextureResizeWithScreen>(); }
            catch { return; }
            if (resizers == null) return;
            for (int i = 0; i < resizers.Length; i++)
            {
                RenderTextureResizeWithScreen r = resizers[i];
                if (r != null && r.isActiveAndEnabled && r.rt != null)
                {
                    try { r.ApplySizeNow(); }
                    catch { }
                }
            }
        }

        // Scales oversized fixed-size RenderTexture assets (e.g. 1920x1080 fog/poison/slice RTs)
        // before GXM ever allocates GPU memory for them. Unused RTs stay uncreated (0 bytes GPU memory).
        // Returns immediately when s_RtCap is off (zero FindObjectsOfTypeAll scans on PC).
        // Skips RTs owned by RenderTextureResizeWithScreen (MaskScale already sizes them cleanly)
        // and never touches 1024x32 color-grading LUT strips (BlendCacheLut / MidBlendLut).
        public static void ApplyRenderTextureScaling(string sceneName)
        {
            EnsureInit();
            if (!s_RtCap && string.IsNullOrEmpty(s_AbMode))
            {
                if (s_RtDump) DumpRenderTextures(sceneName);
                return;
            }
            int sw = Screen.width;
            int sh = Screen.height;
            if (sw <= 0 || sh <= 0) return;

            RenderTexture[] all;
            try { all = Resources.FindObjectsOfTypeAll<RenderTexture>(); }
            catch { return; }
            if (all == null || all.Length == 0) return;

            HashSet<int> resizerOwned = CollectResizerOwnedRtIds();
            float qScale = CurrentRenderScale();
            int resized = 0;
            for (int i = 0; i < all.Length; i++)
            {
                RenderTexture rt = all[i];
                if (rt == null || IsLutRt(rt)) continue;
                int id = rt.GetInstanceID();
                if (resizerOwned != null && resizerOwned.Contains(id)) continue;
                RtOrigSize orig;
                if (!s_RtOrig.TryGetValue(id, out orig))
                {
                    RenderTextureDescriptor desc = rt.descriptor;
                    orig.W = rt.width;
                    orig.H = rt.height;
                    orig.ColorFmt = desc.graphicsFormat;
                    orig.DepthFmt = desc.depthStencilFormat;
                    s_RtOrig[id] = orig;
                }
                if (orig.W <= 0 || orig.H <= 0) continue;

                int tw = orig.W;
                int th = orig.H;
                GraphicsFormat targetColor = orig.ColorFmt;
                GraphicsFormat targetDepth = orig.DepthFmt;

                if (s_RtCap)
                {
                    // Cap any fixed-size screen-like RT larger than the display in both dimensions
                    // (e.g. 1920x1080 -> 960x544 on Vita), leaving 1024x32 LUT strips untouched.
                    if (tw > sw && th > sh)
                    {
                        if (tw == 1920 && th == 1080)
                        {
                            tw = sw;
                            th = sh;
                        }
                        else
                        {
                            float fit = Mathf.Min((float)sw / (float)tw, (float)sh / (float)th);
                            tw = Mathf.Max(1, Mathf.RoundToInt(tw * fit));
                            th = Mathf.Max(1, Mathf.RoundToInt(th * fit));
                        }
                    }
                    // Keep FoucsTutorial preview readable at 0.5x (360x240) regardless of quality level;
                    // scale other screen-space masks by quality / <= 0.5x.
                    if (string.Equals(rt.name, "FoucsTutorial", StringComparison.Ordinal))
                    {
                        if (s_HalfMasks)
                        {
                            tw = Mathf.Max(1, Mathf.RoundToInt(tw * 0.5f));
                            th = Mathf.Max(1, Mathf.RoundToInt(th * 0.5f));
                        }
                    }
                    else if (IsHalfMask(rt))
                    {
                        float maskMult = s_HalfMasks ? Mathf.Min(qScale, 0.5f) : qScale;
                        tw = Mathf.Max(1, Mathf.RoundToInt(tw * maskMult));
                        th = Mathf.Max(1, Mathf.RoundToInt(th * maskMult));
                    }
                    // Downgrade HDR float color (RGBA16F -> RGBA8) and 64-bit depth (D32FS8 -> D24S8) on Vita
                    // (matching rubinite-vita perf_rules.py: Vita cameras draw without HDR and use 24-bit depth+stencil).
                    if (targetColor == GraphicsFormat.R16G16B16A16_SFloat)
                        targetColor = GraphicsFormat.R8G8B8A8_UNorm;
                    if (targetDepth == GraphicsFormat.D32_SFloat_S8_UInt)
                        targetDepth = GraphicsFormat.D24_UNorm_S8_UInt;
                }

                RenderTextureDescriptor curDesc = rt.descriptor;
                bool fmtChanged = (curDesc.graphicsFormat != targetColor) || (curDesc.depthStencilFormat != targetDepth);
                if (rt.width != tw || rt.height != th || fmtChanged)
                {
                    int prevW = rt.width;
                    int prevH = rt.height;
                    bool wasCreated = rt.IsCreated();
                    if (wasCreated) rt.Release();
                    rt.width = tw;
                    rt.height = th;
                    if (curDesc.graphicsFormat != targetColor)
                        rt.graphicsFormat = targetColor;
                    if (curDesc.depthStencilFormat != targetDepth)
                        rt.depthStencilFormat = targetDepth;
                    if (wasCreated)
                    {
                        rt.Create();
                        ClearRenderTexture(rt);
                    }
                    resized++;
                    Debug.Log("RUB_RT [" + sceneName + "] " + rt.name + ": " + prevW + "x" + prevH + " -> " + tw + "x" + th +
                        " color=" + targetColor + " depth=" + targetDepth + " (wasCreated=" + (wasCreated ? "1" : "0") + ")");
                }
            }
            if (resized > 0)
                Debug.Log("RUB_RT [" + sceneName + "] scaled " + resized + " of " + all.Length + " RenderTextures (screen=" + sw + "x" + sh + " scale=" + qScale.ToString("0.00", CultureInfo.InvariantCulture) + " cap=" + (s_RtCap ? "1" : "0") + ")");
            if (s_RtDump)
                DumpRenderTextures(sceneName);
        }

        public static void DumpRenderTextures(string tag)
        {
            RenderTexture[] all;
            try { all = Resources.FindObjectsOfTypeAll<RenderTexture>(); }
            catch { return; }
            if (all == null) return;
            Debug.Log("RUB_RT_DUMP [" + tag + "] count=" + all.Length + " screen=" + Screen.width + "x" + Screen.height);
            for (int i = 0; i < all.Length; i++)
            {
                RenderTexture rt = all[i];
                if (rt == null) continue;
                RenderTextureDescriptor d = rt.descriptor;
                string nm = string.IsNullOrEmpty(rt.name) ? "<unnamed>" : rt.name;
                Debug.Log("RUB_RT_ITEM [" + tag + "] #" + i + " name=" + nm +
                    " size=" + rt.width + "x" + rt.height +
                    " color=" + d.graphicsFormat + " depth=" + d.depthStencilFormat +
                    " created=" + (rt.IsCreated() ? "1" : "0"));
            }
        }

        sealed class AbRunner : MonoBehaviour
        {
            void Update() { TickAb(); }
        }

        // Optional in-session scene warp + A-B-B-A toggler (A = High / unscaled, B = Low / scaled) for console A/B runs.
        static void TickAb()
        {
            if (s_RtDump && Time.frameCount >= s_NextRtDumpFrame)
            {
                s_NextRtDumpFrame = Time.frameCount + 600;
                string sc = SceneManager.GetActiveScene().name ?? "";
                DumpRenderTextures("frame_" + Time.frameCount + "_" + sc);
            }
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
                    Debug.Log("RUB_QUAL_WARP loading scene=" + s_WarpScene + " via ApplicationCore.LoadLevel at frame=" + Time.frameCount);
                    try
                    {
                        PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(s_WarpScene);
                    }
                    catch (Exception e)
                    {
                        Debug.Log("RUB_QUAL_WARP LoadLevel exception: " + e.Message + "; falling back to SceneManager.LoadScene");
                        SceneManager.LoadScene(s_WarpScene);
                    }
                }
                return;
            }

            if (s_AbScene == null && !string.IsNullOrEmpty(active))
            {
                bool matchTarget = !string.IsNullOrEmpty(s_WarpScene)
                    ? string.Equals(active, s_WarpScene, StringComparison.OrdinalIgnoreCase)
                    : (!string.Equals(active, "GameStartup", StringComparison.OrdinalIgnoreCase) &&
                       !string.Equals(active, "SceneTransition", StringComparison.OrdinalIgnoreCase) &&
                       !string.Equals(active, "TitleMenu", StringComparison.OrdinalIgnoreCase));
                if (matchTarget && !string.IsNullOrEmpty(s_AbMode))
                {
                    s_AbScene = active;
                    s_AbSettleFrame = Time.frameCount + 30;
                    s_AbStartTime = -1f;
                    s_AbSegment = -1;
                    s_AbSegFrames = 0;
                    Debug.Log("RUB_QUAL_AB armed on scene=" + active + " mode=" + s_AbMode + " seg=" + s_AbSegSeconds.ToString("0.#", CultureInfo.InvariantCulture) + "s settle_frame=" + s_AbSettleFrame);
                }
                else if (matchTarget && string.IsNullOrEmpty(s_AbMode) && s_WarpQuitAfter > 0 && s_ScoreboardStartFrame < 0)
                {
                    s_AbScene = active;
                    s_AbSettleFrame = Time.frameCount + 30;
                    Debug.Log("RUB_SCOREBOARD armed on scene=" + active + " target_frames=" + s_WarpQuitAfter + " settle_frame=" + s_AbSettleFrame);
                }
            }
            if (string.IsNullOrEmpty(s_AbScene)) return;

            // Steady-state scoreboard capture mode (no A/B toggle): wait settle frames, measure N frames, then quit cleanly.
            if (string.IsNullOrEmpty(s_AbMode) && s_WarpQuitAfter > 0)
            {
                if (s_ScoreboardStartFrame < 0)
                {
                    if (s_AbSettleFrame < 0 || Time.frameCount < s_AbSettleFrame) return;
                    s_ScoreboardStartFrame = Time.frameCount;
                    s_ScoreboardStartReal = Time.realtimeSinceStartup;
                    Debug.Log("RUB_SCOREBOARD_START scene=" + s_AbScene + " frame=" + s_ScoreboardStartFrame);
                    if (s_RtDump) DumpRenderTextures(s_AbScene + "_steady");
                    return;
                }
                int elapsedFrames = Time.frameCount - s_ScoreboardStartFrame;
                if (elapsedFrames >= s_WarpQuitAfter)
                {
                    float dt = Mathf.Max(0.001f, Time.realtimeSinceStartup - s_ScoreboardStartReal);
                    float avgMs = (dt * 1000f) / (float)elapsedFrames;
                    Debug.Log("RUB_SCOREBOARD_END scene=" + s_AbScene + " start_frame=" + s_ScoreboardStartFrame +
                        " end_frame=" + Time.frameCount + " frames=" + elapsedFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (elapsedFrames / dt).ToString("0.0", CultureInfo.InvariantCulture));
                    s_WarpQuitAfter = 0;
                    Application.Quit();
                }
                return;
            }

            if (string.IsNullOrEmpty(s_AbMode)) return;
            if (s_AbStartTime < 0f)
            {
                if (s_AbSettleFrame < 0 || Time.frameCount < s_AbSettleFrame) return;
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
                    Debug.Log("RUB_QUAL_AB_END seg=" + s_AbSegment + " scene=" + s_AbScene +
                        " end_frame=" + Time.frameCount + " frames=" + s_AbSegFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (s_AbSegFrames / dt).ToString("0.0", CultureInfo.InvariantCulture));
                }
                if (seg >= 4)
                {
                    Debug.Log("RUB_QUAL_AB_DONE scene=" + s_AbScene + " mode=" + s_AbMode + " frame=" + Time.frameCount);
                    s_AbScene = null;
                    Application.Quit();
                    return;
                }
                s_AbSegment = seg;
                s_AbSegFrames = 0;
                s_AbSegStartReal = now;
                // A-B-B-A pattern: seg 0 = A (baseline High), seg 1 = B (Low), seg 2 = B (Low), seg 3 = A (High).
                int phase = seg % 4;
                bool isB = (phase == 1 || phase == 2);
                if (s_AbMode == "quality")
                {
                    s_QualityOverride = isB ? 2 : 0; // Low (0.25x) vs High (1.0x)
                    s_HalfMasks = isB;
                    s_RtCap = true;
                }
                else
                {
                    s_RtCap = isB;
                    s_HalfMasks = isB;
                    s_QualityOverride = isB ? 2 : 0;
                }
                ApplyRenderTextureScaling(s_AbScene + ":AB" + seg);
                RefreshResizers();
                Debug.Log("RUB_QUAL_AB_START seg=" + seg + " side=" + (isB ? "B(LOW)" : "A(HIGH)") +
                    " scene=" + s_AbScene + " frame=" + Time.frameCount +
                    " quality=" + QualityName(s_QualityOverride) + " rt_cap=" + (s_RtCap ? "1" : "0") + " rt_half=" + (s_HalfMasks ? "1" : "0"));
            }
            s_AbSegFrames++;
        }

        // --- Vita Settings Menu Cleanup (adapted from xob0t/rubinite-vita MIT compat/Menus.cs, zero reflection) ---

        static Vector2 GetOriginalPlace(RectTransform row)
        {
            int id = row.GetInstanceID();
            Vector2 place;
            if (!s_RowPlaces.TryGetValue(id, out place))
                s_RowPlaces[id] = place = row.anchoredPosition;
            return place;
        }

        static void LinkVertical(Selectable from, Selectable up, Selectable down)
        {
            Navigation nav = from.navigation;
            nav.mode = Navigation.Mode.Explicit;
            nav.selectOnUp = up;
            nav.selectOnDown = down;
            from.navigation = nav;
        }

        public static void GraphicsPage(
            Button fullScreen,
            Button resolution,
            Button frameRate,
            Button quality,
            Button talismans,
            Material selectMat)
        {
            EnsureInit();
            if (!s_HidePcSettings) return;
            if (fullScreen == null || resolution == null || frameRate == null || quality == null || talismans == null) return;
            try
            {
                var first = fullScreen.transform as RectTransform;
                var talismanRow = talismans.transform as RectTransform;
                if (first == null || talismanRow == null) return;

                Vector2 firstPlace = GetOriginalPlace(first);
                GetOriginalPlace(talismanRow);

                fullScreen.gameObject.SetActive(false);
                resolution.gameObject.SetActive(false);
                frameRate.gameObject.SetActive(false);
                quality.gameObject.SetActive(false);

                bool hasLayout = talismanRow.parent != null && talismanRow.parent.GetComponent<LayoutGroup>() != null;
                if (!hasLayout && talismanRow.parent == first.parent)
                {
                    talismanRow.anchoredPosition = firstPlace;
                }

                Selectable down = talismans.navigation.selectOnDown;
                if (down == fullScreen || down == resolution || down == frameRate || down == quality)
                    down = null;
                LinkVertical(talismans, null, down);

                if (fullScreen.image != null) fullScreen.image.material = null;
                if (quality.image != null) quality.image.material = null;
                if (selectMat != null && talismans.image != null) talismans.image.material = selectMat;

                MenuCore core = MenuCore.Instance;
                if (core != null) core.SetSelect(talismans);
                else talismans.Select();
            }
            catch (Exception e)
            {
                Debug.Log("RubCompat.VitaQuality: GraphicsPage failed: " + e.GetType().Name + " " + e.Message);
            }
        }

        public static void SettingTabs(
            SettingPaperBase[] papers,
            SettingPaperBase keyboard,
            Button keyboardTab,
            Image[] tags)
        {
            EnsureInit();
            if (!s_HidePcSettings || papers == null || keyboard == null) return;
            try
            {
                for (int i = 0; i < papers.Length; i++)
                {
                    if (papers[i] != keyboard) continue;
                    if (keyboardTab != null) keyboardTab.gameObject.SetActive(false);
                    if (tags != null && i < tags.Length && tags[i] != null) tags[i].gameObject.SetActive(false);
                    Debug.Log("RubCompat.VitaQuality: settings tab " + i + " (" + keyboard.name + ") hidden");
                }
            }
            catch (Exception e)
            {
                Debug.Log("RubCompat.VitaQuality: SettingTabs failed: " + e.GetType().Name + " " + e.Message);
            }
        }
    }
}
