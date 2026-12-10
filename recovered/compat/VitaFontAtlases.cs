// PS Vita: keep only the font atlases the selected language draws in video memory (C# 5, zero reflection).
//
// Rubinite's texts all use Cubic_11_1 (a Chinese/Japanese pixel font, 6545 CJK glyphs on an 8192x8192 atlas) as their
// primary font, with Latin/Cyrillic and Korean fonts as its fallbacks, so every scene references every CJK font. The
// publisher splash draws its Chinese name (杯狗遊戲) in every language, which uploads Cubic's atlas (4 MiB on the Vita),
// and the scene prewarm uploads the Korean fallback's atlas (4 MiB) with the scenes that hold its material. Neither is
// drawn again in a Latin or Cyrillic language, and Unity would keep both resident.
//
// After every scene load but the first, when the selected language is not Chinese, Japanese or Korean, this unloads the
// atlas textures of every loaded CJK-dominant TMP_FontAsset with Resources.UnloadAsset: at sceneLoaded, and again at the
// end of that frame's script work (Canvas.willRenderCanvases, before anything is drawn), since an engine may upload a
// new scene's textures ahead of their first draw after its Start (Radical's scene prewarm does for scenes loaded
// asynchronously). The font assets, their character tables and their fallback chains stay as they are, so text
// layout and glyph lookup don't change: a CJK glyph drawn later (the splash again, a language switch) reads its atlas
// back on that draw, with no missing glyph, and the next scene load lets it go again. In a CJK language nothing is
// unloaded.
//
// A font is CJK-dominant from its own character table, the same rule for any font: at least 256 Han, Kana, Bopomofo
// or Hangul characters making up at least 75% of the table (Cubic_11_1: 6545 of 6670; fusion-pixel-12px-monospaced-ko:
// 11172 of 11173; SILVER SDF: 355 of 715, not one). The language is I2 Localization's current language code.
//
// Vita default on, PC default off (PC output stays byte-identical). Override: RUBINITE_FONT_ATLAS_UNLOAD=0|1 (or
// RADICAL_GAME_FONT_ATLAS_UNLOAD).

using System;
using System.Collections.Generic;
using I2.Loc;
using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaFontAtlases
    {
        public const int CjkMinChars = 256;

        static bool s_Installed;
        static bool s_On;
        static int s_Loads;
        static bool s_PendingFrameEnd;
        static readonly Dictionary<int, bool> s_CjkFont = new Dictionary<int, bool>();
        static readonly HashSet<int> s_Logged = new HashSet<int>();

        static string GetEnv(string rubName, string radName)
        {
            string v = Environment.GetEnvironmentVariable(rubName);
            if (!string.IsNullOrEmpty(v)) return v.Trim();
            v = Environment.GetEnvironmentVariable(radName);
            return string.IsNullOrEmpty(v) ? null : v.Trim();
        }

        public static bool Resolve(bool isVita, string raw)
        {
            if (!string.IsNullOrEmpty(raw))
            {
                string s = raw.Trim().ToLowerInvariant();
                if (s == "1" || s == "on" || s == "true" || s == "yes") return true;
                if (s == "0" || s == "off" || s == "false" || s == "no") return false;
            }
            return isVita;
        }

        // Prepended to ApplicationCore.Awake (passes/VitaFontAtlases.cs).
        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            bool isVita = false;
            try { isVita = string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase); }
            catch { isVita = false; }
            s_On = Resolve(isVita, GetEnv("RUBINITE_FONT_ATLAS_UNLOAD", "RADICAL_GAME_FONT_ATLAS_UNLOAD"));
            if (!s_On) return;
            SceneManager.sceneLoaded += OnSceneLoaded;
            Canvas.willRenderCanvases += OnWillRenderCanvases;
            Debug.Log("RUB_FONT_ATLASES on: CJK font atlases leave video memory at each scene load in a non-CJK language");
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            // The first scene (the boot scene ApplicationCore wakes in) has nothing uploaded yet, and asking I2 for the
            // language there would initialize it earlier than the game does.
            if (s_Loads++ == 0) return;
            try
            {
                string code = null;
                try { code = LocalizationManager.CurrentLanguageCode; }
                catch { code = null; }
                if (string.IsNullOrEmpty(code) || IsCjkLanguage(code)) return;
                UnloadCjkAtlases(code, scene.name);
                s_PendingFrameEnd = true;
            }
            catch (Exception e)
            {
                Debug.LogWarning("RUB_FONT_ATLASES failed: " + e.Message);
            }
        }

        // Every frame; does something only in the frame of a scene load.
        static void OnWillRenderCanvases()
        {
            if (!s_PendingFrameEnd) return;
            s_PendingFrameEnd = false;
            try
            {
                string code = LocalizationManager.CurrentLanguageCode;
                if (!string.IsNullOrEmpty(code) && !IsCjkLanguage(code)) UnloadCjkAtlases(code, "(frame end)");
            }
            catch (Exception e)
            {
                Debug.LogWarning("RUB_FONT_ATLASES failed: " + e.Message);
            }
        }

        static void UnloadCjkAtlases(string code, string scene)
        {
            TMP_FontAsset[] fonts = Resources.FindObjectsOfTypeAll<TMP_FontAsset>();
            for (int i = 0; i < fonts.Length; i++)
            {
                TMP_FontAsset font = fonts[i];
                if (font == null) continue;
                int id = font.GetInstanceID();
                bool cjk;
                if (!s_CjkFont.TryGetValue(id, out cjk))
                {
                    cjk = IsCjkDominant(font.characterTable);
                    s_CjkFont[id] = cjk;
                }
                if (!cjk) continue;
                Texture2D[] atlases = font.atlasTextures;
                if (atlases == null) continue;
                for (int a = 0; a < atlases.Length; a++)
                    if (atlases[a] != null) Resources.UnloadAsset(atlases[a]);
                if (s_Logged.Add(id))
                    Debug.Log("RUB_FONT_ATLASES language " + code + ", scene " + scene + ": unloaded the atlas of '" +
                              font.name + "' (CJK-dominant; reloads on its next draw)");
            }
        }

        // Han ideographs (and extension A, compatibility), Kana, Bopomofo, CJK symbols and Hangul.
        public static bool IsCjkCodepoint(uint u)
        {
            return (u >= 0x1100u && u <= 0x11FFu) ||
                   (u >= 0x2E80u && u <= 0x31FFu) ||
                   (u >= 0x3400u && u <= 0x4DBFu) ||
                   (u >= 0x4E00u && u <= 0x9FFFu) ||
                   (u >= 0xAC00u && u <= 0xD7AFu) ||
                   (u >= 0xF900u && u <= 0xFAFFu);
        }

        public static bool IsCjkDominant(List<TMP_Character> chars)
        {
            if (chars == null || chars.Count < CjkMinChars) return false;
            int cjk = 0;
            for (int i = 0; i < chars.Count; i++)
                if (chars[i] != null && IsCjkCodepoint(chars[i].unicode)) cjk++;
            return cjk >= CjkMinChars && cjk * 4 >= chars.Count * 3;
        }

        // I2 language codes (BCP-47 style): zh*, ja*, ko*.
        public static bool IsCjkLanguage(string code)
        {
            if (string.IsNullOrEmpty(code)) return false;
            string c = code.Trim().ToLowerInvariant();
            return Prefix(c, "zh") || Prefix(c, "ja") || Prefix(c, "ko");
        }

        static bool Prefix(string c, string lang)
        {
            return c == lang || c.StartsWith(lang + "-", StringComparison.Ordinal) ||
                   c.StartsWith(lang + "_", StringComparison.Ordinal);
        }
    }
}
