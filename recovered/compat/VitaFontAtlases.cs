// PS Vita: keep unused static font atlases out of video memory and out of scene_prewarm (C# 5, zero reflection).
//
// Rubinite's texts all use Cubic_11_1 (a Chinese/Japanese pixel font on an 8192x8192 atlas, 4 MiB on the Vita) as their
// primary font, with the Korean fusion-pixel-12px-monospaced-ko (another 4 MiB atlas), SILVER SDF - Latin_CyrillicFallback,
// and NotJamOldStyle11 (1 MiB) as fallbacks, so every scene references every font and Radical's scene_prewarm walks
// Cubic_11_1.fallbackFontAssetTable and uploads every fallback atlas into CDRAM on every scene load.
//
// Which atlases can a language draw? TextMeshPro draws a character from the first font in a text's chain that has it
// (the primary, its fallbacks depth first, then TMP_Settings' fallbacks and default font). So a font serves exactly the
// characters it holds that no font before it in some chain holds. This works that out from the fonts' own character
// tables and fallback lists, for the primary font of every loaded text (TMP_Text.font, inactive ones and prefabs
// included) and TMP's default font, and sorts each served character by script: Han, Kana, Bopomofo, Hangul or common
// (Latin, Cyrillic, digits, punctuation, symbols, CJK and fullwidth punctuation). A language uses common characters and
// its own scripts (zh: Han and Bopomofo; ja: Han and Kana; ko: Hangul and Han; any other: none of the four).
//
// Two classes of static fallback fonts are unneeded for the active language:
// - Foreign-script-only: serves characters, all in scripts the active language doesn't use
//   (fusion-pixel-12px-monospaced-ko serves only Hangul, since Cubic has '_': unused in every language but Korean).
// - Fully shadowed non-primary: serves 0 characters across every loaded chain (every character it holds is matched by an
//   earlier font) and is not the primary font of any loaded text (NotJamOldStyle11 behind Cubic + SILVER Latin).
//
// How & when:
// - At SceneManager.sceneLoaded (skipping the boot scene so I2 isn't initialized early), which runs BEFORE Radical's
//   render::prewarm_scene_textures and post-Start prewarm: temporarily detach unneeded static fallback fonts (whose
//   fallback subtrees also need no prewarm) from fallbackFontAssetTable / TMP_Settings.fallbackFontAssets, and unload
//   their atlases with Resources.UnloadAsset. Scene prewarm then never reads, decodes, reserves CDRAM for, or uploads
//   those atlases (avoiding the 4 MiB Korean + 1 MiB shadowed-fallback CDRAM spike and I/O on every scene load).
// - At Canvas.preWillRenderCanvases of that load frame (after both scene_prewarm passes and before
//   Canvas.willRenderCanvases / TMP mesh rebuilds; with Canvas.willRenderCanvases as a safety net): restore all hidden
//   fallback lists to their exact original order without uploading their atlases, and unload any unneeded atlas that
//   happened to upload during Start/Update. Because the full fallback chains are restored before any UI renders,
//   out-of-locale glyphs (e.g. "한국어" in the English Options/Language menu) and runtime language switches to Korean/CJK
//   still resolve and lazily load cleanly with zero missing glyphs.
// - On LocalizationManager.OnLocalizeEvent (language switch): restore fallback lists and immediately unload atlases the
//   new language can't draw. Dynamic fonts and fonts in no loaded text's chain are never touched.
// - On synchronous TMP fallback lookups during the hide window (e.g. ForceMeshUpdate / GetPreferredValues / HasCharacter
//   in Start, Update, LateUpdate, or a nested scene's Awake): passes/VitaFontAtlases.cs hooks TMP's lookup entry points
//   in Unity.TextMeshPro.dll with a zero-overhead `s_HasHidden` fast-path guard. In-locale glyphs resolve from visible
//   fonts without restoring; any lookup needing a hidden script or missing on visible fonts while present in a hidden
//   font restores the hidden fallbacks immediately on demand so the exact glyph resolves on that same call.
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

        // Public fast-path guard read by Unity.TextMeshPro IL hooks (passes/VitaFontAtlases.cs).
        public static bool s_HasHidden;

        sealed class HiddenList
        {
            public List<TMP_FontAsset> Target;
            public TMP_FontAsset[] OriginalOrder;
            public int[] HiddenIndices;
        }

        sealed class CharCacheEntry
        {
            public HashSet<uint> Set;
            public int Count;
            public ulong Sum;
            public uint Xor;
        }

        static bool s_Installed;
        static bool s_On;
        static int s_Loads;
        static bool s_PendingPreRender;
        static string s_LastCode;
        static readonly HashSet<int> s_Logged = new HashSet<int>();
        static readonly List<HiddenList> s_Hidden = new List<HiddenList>();
        static readonly List<TMP_FontAsset> s_HiddenFonts = new List<TMP_FontAsset>();
        static int s_HiddenScripts;
        static string s_ServedKey;
        static Dictionary<int, int> s_Served;
        static readonly Dictionary<int, CharCacheEntry> s_Chars = new Dictionary<int, CharCacheEntry>();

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
            Canvas.preWillRenderCanvases += OnPreWillRenderCanvases;
            Canvas.willRenderCanvases += OnWillRenderCanvases;
            Debug.Log("RUB_FONT_ATLASES on: unused static font fallbacks hidden during prewarm and unloaded from video memory");
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            // The boot scene has nothing uploaded yet, and asking I2 for the language there would initialize it
            // earlier than the game does.
            if (s_Loads++ == 0) return;
            if (s_Loads == 2) LocalizationManager.OnLocalizeEvent += OnLocalize;
            Run(scene.name, true);
            s_PendingPreRender = true;
        }

        // Runs after both scene_prewarm passes and strictly before Canvas.willRenderCanvases / TMP text rebuilds.
        static void OnPreWillRenderCanvases()
        {
            if (!s_PendingPreRender) return;
            s_PendingPreRender = false;
            RestoreFallbacks();
            Run("(pre-render)", false);
        }

        // Safety net if preWillRenderCanvases did not fire on the load frame.
        static void OnWillRenderCanvases()
        {
            if (!s_PendingPreRender) return;
            s_PendingPreRender = false;
            RestoreFallbacks();
            Run("(frame end)", false);
        }

        // A language change (the options menu): restore any hidden fallbacks and unload fonts the new language can't draw.
        static void OnLocalize()
        {
            RestoreFallbacks();
            string code = CurrentCode();
            if (code == s_LastCode) return;
            s_Logged.Clear();
            Run("(language change)", false);
        }

        // Called by Unity.TextMeshPro IL hooks before searching fallbacks for `unicode`.
        // Restores hidden fallbacks only if `unicode` belongs to a foreign script served by a currently hidden font,
        // preserving exact fallback precedence while keeping fallbacks hidden across Start() for in-locale text.
        public static void EnsureFallbackForUnicode(uint unicode)
        {
            if (!s_HasHidden) return;
            int sc = ScriptOf(unicode);
            if (sc != Common && (sc & s_HiddenScripts) != 0) RestoreFallbacks();
        }

        // Called by Unity.TextMeshPro IL hooks before HasCharacters(string, ...) searches fallbacks.
        public static void EnsureFallbackForString(string text)
        {
            if (!s_HasHidden || string.IsNullOrEmpty(text)) return;
            int len = text.Length;
            for (int i = 0; i < len; i++)
            {
                uint u = text[i];
                if (char.IsHighSurrogate(text[i]) && i + 1 < len && char.IsLowSurrogate(text[i + 1]))
                    u = (uint)char.ConvertToUtf32(text[i], text[++i]);
                int sc = ScriptOf(u);
                if (sc != Common && (sc & s_HiddenScripts) != 0)
                {
                    RestoreFallbacks();
                    return;
                }
            }
        }

        // Called by Unity.TextMeshPro IL hooks when a fallback-enabled lookup misses in the visible fonts.
        // Restores hidden fallbacks and returns true (so TMP retries once) only if a currently hidden font holds `unicode`.
        public static bool RestoreIfHiddenHasUnicode(uint unicode)
        {
            if (!s_HasHidden) return false;
            for (int i = 0; i < s_HiddenFonts.Count; i++)
            {
                TMP_FontAsset f = s_HiddenFonts[i];
                if (f != null && CharsOf(f).Contains(unicode))
                {
                    RestoreFallbacks();
                    return true;
                }
            }
            return false;
        }

        // Called by Unity.TextMeshPro IL hooks when HasCharacters(string, ...) misses in the visible fonts.
        public static bool RestoreIfHiddenHasString(string text)
        {
            if (!s_HasHidden || string.IsNullOrEmpty(text)) return false;
            int len = text.Length;
            for (int i = 0; i < len; i++)
            {
                uint u = text[i];
                if (char.IsHighSurrogate(text[i]) && i + 1 < len && char.IsLowSurrogate(text[i + 1]))
                    u = (uint)char.ConvertToUtf32(text[i], text[++i]);
                for (int h = 0; h < s_HiddenFonts.Count; h++)
                {
                    TMP_FontAsset f = s_HiddenFonts[h];
                    if (f != null && CharsOf(f).Contains(u))
                    {
                        RestoreFallbacks();
                        return true;
                    }
                }
            }
            return false;
        }

        static string CurrentCode()
        {
            try { return LocalizationManager.CurrentLanguageCode; }
            catch { return null; }
        }

        static int IndexOfRef(List<TMP_FontAsset> list, TMP_FontAsset item)
        {
            for (int i = 0; i < list.Count; i++)
                if (object.ReferenceEquals(list[i], item)) return i;
            return -1;
        }

        static int LastIndexOfRef(List<TMP_FontAsset> list, TMP_FontAsset item)
        {
            for (int i = list.Count - 1; i >= 0; i--)
                if (object.ReferenceEquals(list[i], item)) return i;
            return -1;
        }

        // Neighbor-preserving non-destructive restoration: for each non-destroyed hidden entry not already present in
        // Target, inserts right before its earliest surviving original right neighbor (or right after its latest
        // surviving original left neighbor), preserving intervening additions and removals made by game code.
        public static void RestoreFallbacks()
        {
            if (s_Hidden.Count == 0)
            {
                s_HasHidden = false;
                s_HiddenScripts = 0;
                s_HiddenFonts.Clear();
                return;
            }
            s_HasHidden = false;
            s_HiddenScripts = 0;
            for (int i = 0; i < s_Hidden.Count; i++)
            {
                HiddenList hl = s_Hidden[i];
                List<TMP_FontAsset> target = hl.Target;
                if (target == null) continue;
                TMP_FontAsset[] orig = hl.OriginalOrder;
                int[] indices = hl.HiddenIndices;
                for (int k = 0; k < indices.Length; k++)
                {
                    int pos = indices[k];
                    TMP_FontAsset font = orig[pos];
                    if (font == null) continue;
                    if (target.Contains(font)) continue;

                    int insertIdx = -1;
                    for (int r = pos + 1; r < orig.Length; r++)
                    {
                        TMP_FontAsset nr = orig[r];
                        if (nr == null) continue;
                        int idx = IndexOfRef(target, nr);
                        if (idx >= 0) { insertIdx = idx; break; }
                    }
                    if (insertIdx < 0)
                    {
                        for (int l = pos - 1; l >= 0; l--)
                        {
                            TMP_FontAsset nl = orig[l];
                            if (nl == null) continue;
                            int idx = LastIndexOfRef(target, nl);
                            if (idx >= 0) { insertIdx = idx + 1; break; }
                        }
                    }
                    if (insertIdx < 0) insertIdx = pos == 0 ? 0 : target.Count;
                    target.Insert(insertIdx, font);
                }
            }
            s_Hidden.Clear();
            s_HiddenFonts.Clear();
        }

        static void Run(string where, bool hideForPrewarm)
        {
            try
            {
                // Always evaluate on the full, unmodified fallback graph.
                RestoreFallbacks();
                string code = CurrentCode();
                if (string.IsNullOrEmpty(code)) return;
                s_LastCode = code;
                int foreign = ForeignScripts(code);
                TMP_FontAsset[] primaries = Primaries();
                var primaryIds = new HashSet<int>();
                for (int i = 0; i < primaries.Length; i++)
                    if (primaries[i] != null) primaryIds.Add(primaries[i].GetInstanceID());
                TMP_FontAsset[] fonts = Resources.FindObjectsOfTypeAll<TMP_FontAsset>();
                Dictionary<int, int> served = ServedScripts(primaries);
                HashSet<int> prunable = null;
                for (int i = 0; i < fonts.Length; i++)
                {
                    TMP_FontAsset font = fonts[i];
                    if (font == null || font.atlasPopulationMode != AtlasPopulationMode.Static) continue;
                    int id = font.GetInstanceID();
                    int scripts;
                    // A font in no loaded text's chain stays: a text made later (a prefab) may use it.
                    if (!served.TryGetValue(id, out scripts)) continue;
                    bool foreignOnly = scripts != 0 && !CanDraw(scripts, foreign);
                    bool shadowedNonPrimary = scripts == 0 && !primaryIds.Contains(id);
                    if (!foreignOnly && !shadowedNonPrimary) continue;
                    if (prunable == null) prunable = new HashSet<int>();
                    prunable.Add(id);
                    Unload(font, code, where, shadowedNonPrimary, hideForPrewarm);
                }
                if (hideForPrewarm && prunable != null && prunable.Count > 0)
                    HideUnusedFallbacks(fonts, prunable, primaryIds, served);
            }
            catch (Exception e)
            {
                RestoreFallbacks();
                Debug.LogWarning("RUB_FONT_ATLASES failed: " + e.Message);
            }
        }

        static void HideUnusedFallbacks(TMP_FontAsset[] fonts, HashSet<int> prunable, HashSet<int> primaryIds,
                                        Dictionary<int, int> served)
        {
            var hideable = new HashSet<int>();
            var visited = new HashSet<int>();
            for (int i = 0; i < fonts.Length; i++)
            {
                TMP_FontAsset f = fonts[i];
                if (f == null) continue;
                int id = f.GetInstanceID();
                if (!prunable.Contains(id) || primaryIds.Contains(id)) continue;
                visited.Clear();
                if (SubtreeAllPrunable(f, prunable, primaryIds, visited)) hideable.Add(id);
            }
            if (hideable.Count == 0) return;
            for (int i = 0; i < fonts.Length; i++)
                if (fonts[i] != null) HideFromList(fonts[i].fallbackFontAssetTable, hideable, served);
            HideFromList(TMP_Settings.fallbackFontAssets, hideable, served);
        }

        static bool SubtreeAllPrunable(TMP_FontAsset font, HashSet<int> prunable, HashSet<int> primaryIds, HashSet<int> visited)
        {
            if (font == null) return true;
            int id = font.GetInstanceID();
            if (!visited.Add(id)) return true;
            if (!prunable.Contains(id) || primaryIds.Contains(id)) return false;
            List<TMP_FontAsset> fallbacks = font.fallbackFontAssetTable;
            if (fallbacks != null)
            {
                for (int i = 0; i < fallbacks.Count; i++)
                    if (!SubtreeAllPrunable(fallbacks[i], prunable, primaryIds, visited)) return false;
            }
            return true;
        }

        static void HideFromList(List<TMP_FontAsset> list, HashSet<int> hideable, Dictionary<int, int> served)
        {
            if (list == null || list.Count == 0) return;
            // Record the pre-hide snapshot and ascending hidden indices so neighbor-preserving restoration can put
            // every entry back in its exact relative slot even if game code removes earlier entries or appends new ones;
            // remove in reverse so tail slots in List<T>._items are nulled cleanly.
            List<int> indices = null;
            for (int i = 0; i < list.Count; i++)
            {
                TMP_FontAsset f = list[i];
                if (f != null && hideable.Contains(f.GetInstanceID()))
                {
                    if (indices == null) indices = new List<int>();
                    indices.Add(i);
                    s_HiddenFonts.Add(f);
                    int bits;
                    if (served.TryGetValue(f.GetInstanceID(), out bits)) s_HiddenScripts |= (bits & 15);
                }
            }
            if (indices == null) return;
            s_Hidden.Add(new HiddenList { Target = list, OriginalOrder = list.ToArray(), HiddenIndices = indices.ToArray() });
            s_HasHidden = true;
            for (int i = indices.Count - 1; i >= 0; i--)
                list.RemoveAt(indices[i]);
        }

        static void Unload(TMP_FontAsset font, string code, string where, bool shadowed, bool hidForPrewarm)
        {
            Texture2D[] atlases = font.atlasTextures;
            if (atlases == null) return;
            for (int a = 0; a < atlases.Length; a++)
                if (atlases[a] != null) Resources.UnloadAsset(atlases[a]);
            if (s_Logged.Add(font.GetInstanceID()))
                Debug.Log("RUB_FONT_ATLASES language " + code + " " + where + ": " +
                          (hidForPrewarm ? "hidden from prewarm and unloaded" : "unloaded") +
                          " the atlas of '" + font.name + "' (" +
                          (shadowed ? "fully shadowed non-primary fallback" : "it serves no character of the language") + ")");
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
            // Key on the entire walked fallback graph (primaries, TMP_Settings global fallbacks, defaultFontAsset,
            // and every visited font's fallbackFontAssetTable order + character count) so any runtime mutation
            // invalidates the cache automatically.
            string k = BuildGraphKey(fonts);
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

        static string BuildGraphKey(TMP_FontAsset[] fonts)
        {
            var sb = new System.Text.StringBuilder(128);
            var seen = new HashSet<int>();
            sb.Append("P:");
            for (int i = 0; i < fonts.Length; i++)
                if (fonts[i] != null) sb.Append(fonts[i].GetInstanceID()).Append(',');
            sb.Append("|G:");
            List<TMP_FontAsset> global = TMP_Settings.fallbackFontAssets;
            if (global != null)
                for (int g = 0; g < global.Count; g++)
                    if (global[g] != null) sb.Append(global[g].GetInstanceID()).Append(',');
            sb.Append("|D:");
            TMP_FontAsset def = TMP_Settings.defaultFontAsset;
            sb.Append(def != null ? def.GetInstanceID() : 0);
            for (int i = 0; i < fonts.Length; i++) AppendFontKey(fonts[i], sb, seen);
            if (global != null)
                for (int g = 0; g < global.Count; g++) AppendFontKey(global[g], sb, seen);
            AppendFontKey(def, sb, seen);
            return sb.ToString();
        }

        static void CharacterFingerprint(List<TMP_Character> table, out int count, out ulong sum, out uint xor)
        {
            count = table != null ? table.Count : 0;
            sum = 0;
            xor = 0;
            if (table == null) return;
            for (int i = 0; i < count; i++)
            {
                TMP_Character c = table[i];
                if (c == null) continue;
                uint u = c.unicode;
                sum += u;
                xor ^= u * 2654435761u;
            }
        }

        static void AppendFontKey(TMP_FontAsset font, System.Text.StringBuilder sb, HashSet<int> seen)
        {
            if (font == null) return;
            int id = font.GetInstanceID();
            if (!seen.Add(id)) return;
            int count;
            ulong sum;
            uint xor;
            CharacterFingerprint(font.characterTable, out count, out sum, out xor);
            sb.Append('|').Append(id).Append('#').Append(count).Append('.').Append(sum).Append('.').Append(xor).Append(':');
            List<TMP_FontAsset> fbs = font.fallbackFontAssetTable;
            if (fbs != null)
            {
                for (int i = 0; i < fbs.Count; i++)
                    sb.Append(fbs[i] != null ? fbs[i].GetInstanceID() : 0).Append(',');
                for (int i = 0; i < fbs.Count; i++)
                    AppendFontKey(fbs[i], sb, seen);
            }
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
            List<TMP_Character> table = font.characterTable;
            int count;
            ulong sum;
            uint xor;
            CharacterFingerprint(table, out count, out sum, out xor);
            int id = font.GetInstanceID();
            CharCacheEntry entry;
            if (s_Chars.TryGetValue(id, out entry) && entry.Count == count && entry.Sum == sum && entry.Xor == xor)
                return entry.Set;
            var set = new HashSet<uint>();
            if (table != null)
                for (int i = 0; i < count; i++)
                    if (table[i] != null) set.Add(table[i].unicode);
            s_Chars[id] = new CharCacheEntry { Set = set, Count = count, Sum = sum, Xor = xor };
            return set;
        }
    }
}
