// PS Vita static-cosmetic script cuts for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Makes purely cosmetic per-frame scripts static (or event-driven / dirty-checked) so they incur zero
// per-frame Update/LateUpdate calls on Vita while keeping PC completely untouched.
// Does NOT touch GrassFX (owned separately) or any gameplay, hitbox, hazard, or attack telegraph script.
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_STATIC_COSMETICS = 1|0  Master switch (Vita default 1, PC default 0)
//   RUBINITE_STATIC_BROKEN    = 1|0  Disable BrokenExplosion until Broken()/SetBroken() wakes it (default: master)
//   RUBINITE_STATIC_PARALLAX  = 1|0  Freeze non-InfinityArea ParallaxObject after first positioned LateUpdate (default: master)
//   RUBINITE_STATIC_BLENDMODE = 1|0  Disable visible world BlendModeEffect after first LateUpdate (default: master)
//   RUBINITE_STATIC_TEXT_SIZE = 1|0  Skip TextAutoSetRectSize layout when text reference is unchanged (default: master)

using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaStaticCosmetics
    {
        static bool s_Installed;
        static bool s_IsVita;

        static bool s_StaticBroken;
        static bool s_StaticParallax;
        static bool s_StaticBlendMode;
        static bool s_StaticTextSize;

        static readonly Dictionary<int, string> s_TextCache = new Dictionary<int, string>();

        static string GetEnv(string rubName, string radName)
        {
            string v = Environment.GetEnvironmentVariable(rubName);
            if (!string.IsNullOrEmpty(v)) return v;
            v = Environment.GetEnvironmentVariable(radName);
            return string.IsNullOrEmpty(v) ? null : v;
        }

        static bool ParseBool(string raw, bool def)
        {
            if (string.IsNullOrEmpty(raw)) return def;
            raw = raw.Trim().ToLowerInvariant();
            if (raw == "1" || raw == "true" || raw == "on" || raw == "yes") return true;
            if (raw == "0" || raw == "false" || raw == "off" || raw == "no") return false;
            return def;
        }

        static bool DetectVita()
        {
            try
            {
                return string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase);
            }
            catch
            {
                return false;
            }
        }

        static void EnsureInstalled()
        {
            if (s_Installed) return;
            Install();
        }

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            s_IsVita = DetectVita();

            bool master = ParseBool(GetEnv("RUBINITE_STATIC_COSMETICS", "RADICAL_GAME_STATIC_COSMETICS"), s_IsVita);
            s_StaticBroken = ParseBool(GetEnv("RUBINITE_STATIC_BROKEN", "RADICAL_GAME_STATIC_BROKEN"), master);
            s_StaticParallax = ParseBool(GetEnv("RUBINITE_STATIC_PARALLAX", "RADICAL_GAME_STATIC_PARALLAX"), master);
            s_StaticBlendMode = ParseBool(GetEnv("RUBINITE_STATIC_BLENDMODE", "RADICAL_GAME_STATIC_BLENDMODE"), master);
            s_StaticTextSize = ParseBool(GetEnv("RUBINITE_STATIC_TEXT_SIZE", "RADICAL_GAME_STATIC_TEXT_SIZE"), master);

            if (!s_StaticBroken && !s_StaticParallax && !s_StaticBlendMode && !s_StaticTextSize)
                return;

            if (s_StaticTextSize)
                SceneManager.sceneLoaded += OnSceneLoaded;

            Debug.Log("RUB_STATIC_COSMETICS target=" + (s_IsVita ? "vita" : "pc") +
                      " broken=" + (s_StaticBroken ? 1 : 0) +
                      " parallax=" + (s_StaticParallax ? 1 : 0) +
                      " blendmode=" + (s_StaticBlendMode ? 1 : 0) +
                      " text_size=" + (s_StaticTextSize ? 1 : 0));
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            s_TextCache.Clear();
        }

        // BrokenExplosion.Start(): park unbroken props until Broken()/SetBroken() activates them.
        public static void OnBrokenStart(Behaviour self, GameObject brokenPartsPoint)
        {
            EnsureInstalled();
            if (!s_StaticBroken || self == null) return;
            if (brokenPartsPoint == null || !brokenPartsPoint.activeSelf)
                self.enabled = false;
        }

        // BrokenExplosion.Broken()/SetBroken(): wake the component so debris physics & fade-out run identically.
        public static void OnBrokenWake(Behaviour self)
        {
            EnsureInstalled();
            if (!s_StaticBroken || self == null) return;
            if (!self.enabled)
                self.enabled = true;
        }

        // ParallaxObject.LateUpdate(): after placing the layer once for Camera.main, freeze static
        // (skipping infinite-scrolling corridors under InfinityArea).
        public static void AfterParallaxLateUpdate(Behaviour self, bool inInfinityArea)
        {
            EnsureInstalled();
            if (!s_StaticParallax || self == null || inInfinityArea) return;
            self.enabled = false;
        }

        // BlendModes.BlendModeEffect.LateUpdate(): world SpriteRenderer lights on Vita have no GrabPass;
        // once visible after the first check, disable LateUpdate polling.
        public static void AfterBlendModeLateUpdate(Behaviour self, bool skippingRender, bool isUiGraphic)
        {
            EnsureInstalled();
            if (!s_StaticBlendMode || self == null) return;
            if (!skippingRender && !isUiGraphic)
                self.enabled = false;
        }

        // TextAutoSetRectSize.LateUpdate(): skip TMP preferredWidth/Height recomputation when the text
        // string reference has not changed since the previous layout pass.
        public static bool ShouldSkipTextAutoSize(int instanceId, string text)
        {
            EnsureInstalled();
            if (!s_StaticTextSize) return false;
            string prev;
            if (s_TextCache.TryGetValue(instanceId, out prev) && object.ReferenceEquals(prev, text))
                return true;
            s_TextCache[instanceId] = text;
            return false;
        }
    }
}
