// PS Vita: keep a font's atlas out of video memory when the selected language can't draw anything from it
// (C# 5, zero reflection).
//
// Rubinite's texts all use Cubic_11_1 (a Chinese/Japanese pixel font on an 8192x8192 atlas, 4 MiB on the Vita) as their
// primary font, with SILVER SDF - Latin_CyrillicFallback, the Korean fusion-pixel-12px-monospaced-ko (another 4 MiB
// atlas) and NotJamOldStyle11 as fallbacks, so every scene references every font and Unity keeps every atlas loaded.
//
// Which atlases can a language draw? TextMeshPro draws a character from the first font in a text's chain that has it
// (the primary, its fallbacks depth first, then TMP_Settings' fallbacks and default font). So a font serves exactly the
// characters it holds that no font before it in some chain holds. This works that out from the fonts' own character
// tables and fallback lists, for the primary font of every loaded text (TMP_Text.font, inactive ones and prefabs
// included) and TMP's default font, and sorts each served character by script: Han,
// Kana, Bopomofo, Hangul or common (Latin, Cyrillic, digits, punctuation, symbols, CJK and fullwidth punctuation). A
// language uses common characters and its own scripts (zh: Han and Bopomofo; ja: Han and Kana; ko: Hangul and Han;
// any other: none of the four). A static font whose served characters are all in scripts the language doesn't use
// can't draw anything in it, and its atlases are unloaded with Resources.UnloadAsset:
// - Cubic_11_1 serves common characters (+ " _ … — and fullwidth punctuation): needed in every language, stays.
// - fusion-pixel-12px-monospaced-ko serves only Hangul (its one other character, _, Cubic has first): unloaded in
//   every language but Korean, the Chinese and Japanese ones included.
// A font that can draw something in the language is never unloaded, so no gameplay frame reloads an atlas. A text
// showing another script than the language's (a Korean name in English) would reload that font's atlas on its draw;
// Rubinite has none outside the language menu, where switching to Korean reloads it once.
//
// When: at sceneLoaded (but the boot scene's), again at that frame's Canvas.willRenderCanvases (Radical's scene
// prewarm uploads an asynchronously loaded scene's textures after its Start, which is after sceneLoaded), and on each
// language change (I2's OnLocalizeEvent). Fonts, character tables and fallback chains stay as they are. A dynamic font
// (one that adds glyphs at run time), a font in no loaded text's chain, and one that serves nothing in them (all its
// characters come from earlier fonts: NotJamOldStyle11 behind SILVER's Latin) are never unloaded.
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
        // Script bits a served character can have.
        public const int Common = 0, Han = 1, Kana = 2, Bopomofo = 4, Hangul = 8;

        static bool s_Installed;
        static bool s_On;
        static int s_Loads;
        static bool s_PendingFrameEnd;
        static string s_LastCode;
        static readonly HashSet<int> s_Logged = new HashSet<int>();
        static string s_ServedKey;
        static Dictionary<int, int> s_Served;
        static readonly Dictionary<int, HashSet<uint>> s_Chars = new Dictionary<int, HashSet<uint>>();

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
            Debug.Log("RUB_FONT_ATLASES on: atlases of fonts the selected language can't draw leave video memory");
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            // The boot scene has nothing uploaded yet, and asking I2 for the language there would initialize it
            // earlier than the game does.
            if (s_Loads++ == 0) return;
            if (s_Loads == 2) LocalizationManager.OnLocalizeEvent += OnLocalize;
            Run(scene.name);
            s_PendingFrameEnd = true;
        }

        // Every frame; does something only in the frame of a scene load.
        static void OnWillRenderCanvases()
        {
            if (!s_PendingFrameEnd) return;
            s_PendingFrameEnd = false;
            Run("(frame end)");
        }

        // A language change (the options menu): the fonts the new language can't draw go now.
        static void OnLocalize()
        {
            string code = CurrentCode();
            if (code == s_LastCode) return;
            Run("(language change)");
        }

        static string CurrentCode()
        {
            try { return LocalizationManager.CurrentLanguageCode; }
            catch { return null; }
        }

        static void Run(string where)
        {
            try
            {
                string code = CurrentCode();
                if (string.IsNullOrEmpty(code)) return;
                s_LastCode = code;
                int foreign = ForeignScripts(code);
                TMP_FontAsset[] fonts = Resources.FindObjectsOfTypeAll<TMP_FontAsset>();
                Dictionary<int, int> served = ServedScripts(Primaries());
                for (int i = 0; i < fonts.Length; i++)
                {
                    TMP_FontAsset font = fonts[i];
                    if (font == null || font.atlasPopulationMode != AtlasPopulationMode.Static) continue;
                    int scripts;
                    // A font in no loaded text's chain stays: a text made later (a prefab) may use it.
                    if (!served.TryGetValue(font.GetInstanceID(), out scripts)) continue;
                    // A font that serves nothing in the loaded chains (every character it has comes from an earlier
                    // font) stays too: it may be a later text's primary font. Only a font whose served characters are
                    // all in scripts the language doesn't use goes.
                    if (scripts != 0 && !CanDraw(scripts, foreign)) Unload(font, code, where);
                }
            }
            catch (Exception e)
            {
                Debug.LogWarning("RUB_FONT_ATLASES failed: " + e.Message);
            }
        }

        static void Unload(TMP_FontAsset font, string code, string where)
        {
            Texture2D[] atlases = font.atlasTextures;
            if (atlases == null) return;
            for (int a = 0; a < atlases.Length; a++)
                if (atlases[a] != null) Resources.UnloadAsset(atlases[a]);
            if (s_Logged.Add(font.GetInstanceID()))
                Debug.Log("RUB_FONT_ATLASES language " + code + " " + where + ": unloaded the atlas of '" + font.name +
                          "' (it serves no character of the language)");
        }

        // Whether a font whose served characters have these script bits (plus 16 when it serves common ones) draws
        // anything in a language that doesn't use the `foreign` scripts.
        public static bool CanDraw(int served, int foreign)
        {
            if ((served & 16) != 0) return true;
            return (served & ~foreign & 15) != 0;
        }

        // The scripts a language doesn't use, from its I2 code (BCP-47 style).
        public static int ForeignScripts(string code)
        {
            string c = (code ?? "").Trim().ToLowerInvariant();
            if (Prefix(c, "zh")) return Kana | Hangul;
            if (Prefix(c, "ja")) return Bopomofo | Hangul;
            if (Prefix(c, "ko")) return Kana | Bopomofo;
            return Han | Kana | Bopomofo | Hangul;
        }

        static bool Prefix(string c, string lang)
        {
            return c == lang || c.StartsWith(lang + "-", StringComparison.Ordinal) ||
                   c.StartsWith(lang + "_", StringComparison.Ordinal);
        }

        public static int ScriptOf(uint u)
        {
            if ((u >= 0x2E80u && u <= 0x2FDFu) || (u >= 0x3400u && u <= 0x4DBFu) || (u >= 0x4E00u && u <= 0x9FFFu) ||
                (u >= 0xF900u && u <= 0xFAFFu) || (u >= 0x20000u && u <= 0x3134Fu))
                return Han;
            if ((u >= 0x3040u && u <= 0x30FFu) || (u >= 0x31F0u && u <= 0x31FFu) || (u >= 0xFF66u && u <= 0xFF9Fu))
                return Kana;
            if ((u >= 0x3100u && u <= 0x312Fu) || (u >= 0x31A0u && u <= 0x31BFu)) return Bopomofo;
            if ((u >= 0x1100u && u <= 0x11FFu) || (u >= 0x3130u && u <= 0x318Fu) || (u >= 0xA960u && u <= 0xA97Fu) ||
                (u >= 0xAC00u && u <= 0xD7FFu) || (u >= 0xFFA0u && u <= 0xFFDCu))
                return Hangul;
            return Common;
        }

        // The primary fonts of the loaded texts (TMP's default font for a text with none).
        static TMP_FontAsset[] Primaries()
        {
            var list = new List<TMP_FontAsset>();
            var ids = new HashSet<int>();
            TMP_Text[] texts = Resources.FindObjectsOfTypeAll<TMP_Text>();
            for (int i = 0; i < texts.Length; i++)
            {
                TMP_FontAsset f = texts[i] != null ? texts[i].font : null;
                if (f != null && ids.Add(f.GetInstanceID())) list.Add(f);
            }
            TMP_FontAsset d = TMP_Settings.defaultFontAsset;
            if (d != null && ids.Add(d.GetInstanceID())) list.Add(d);
            return list.ToArray();
        }

        // Per font instance id: the script bits of the characters it serves first in the chain of any of these
        // primary fonts (16 for common ones). A font in no chain isn't in the result.
        public static Dictionary<int, int> ServedScripts(TMP_FontAsset[] fonts)
        {
            // The same fonts give the same answer: cached on the set of loaded fonts.
            var key = new System.Text.StringBuilder();
            for (int i = 0; i < fonts.Length; i++)
                if (fonts[i] != null) key.Append(fonts[i].GetInstanceID()).Append(',');
            string k = key.ToString();
            if (s_ServedKey == k && s_Served != null) return s_Served;
            var served = new Dictionary<int, int>();
            var chain = new List<TMP_FontAsset>();
            var seen = new HashSet<int>();
            for (int i = 0; i < fonts.Length; i++)
            {
                if (fonts[i] == null) continue;
                chain.Clear();
                seen.Clear();
                Walk(fonts[i], chain, seen);
                List<TMP_FontAsset> global = TMP_Settings.fallbackFontAssets;
                if (global != null)
                    for (int g = 0; g < global.Count; g++) Walk(global[g], chain, seen);
                Walk(TMP_Settings.defaultFontAsset, chain, seen);
                AddServed(chain, served);
            }
            s_ServedKey = k;
            s_Served = served;
            return served;
        }

        static void Walk(TMP_FontAsset font, List<TMP_FontAsset> chain, HashSet<int> seen)
        {
            if (font == null || !seen.Add(font.GetInstanceID())) return;
            chain.Add(font);
            List<TMP_FontAsset> fallbacks = font.fallbackFontAssetTable;
            if (fallbacks != null)
                for (int i = 0; i < fallbacks.Count; i++) Walk(fallbacks[i], chain, seen);
        }

        static void AddServed(List<TMP_FontAsset> chain, Dictionary<int, int> served)
        {
            var earlier = new HashSet<uint>();
            for (int i = 0; i < chain.Count; i++)
            {
                HashSet<uint> chars = CharsOf(chain[i]);
                int id = chain[i].GetInstanceID();
                int bits;
                served.TryGetValue(id, out bits);
                foreach (uint u in chars)
                {
                    if (earlier.Contains(u) || u <= 0x20u) continue;
                    int s = ScriptOf(u);
                    bits |= s == Common ? 16 : s;
                }
                served[id] = bits;
                earlier.UnionWith(chars);
            }
        }

        static HashSet<uint> CharsOf(TMP_FontAsset font)
        {
            HashSet<uint> set;
            int id = font.GetInstanceID();
            if (s_Chars.TryGetValue(id, out set)) return set;
            set = new HashSet<uint>();
            List<TMP_Character> table = font.characterTable;
            if (table != null)
                for (int i = 0; i < table.Count; i++)
                    if (table[i] != null) set.Add(table[i].unicode);
            s_Chars[id] = set;
            return set;
        }
    }
}
