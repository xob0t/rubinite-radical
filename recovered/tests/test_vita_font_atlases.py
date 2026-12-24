"""RubCompat.VitaFontAtlases' rule, compiled against small stand-ins of the Unity/TMP/I2 types it uses: which fonts
a language can draw from (served characters by script), on a chain shaped like Rubinite's (Cubic primary with the
Korean and Latin/Cyrillic fonts as fallbacks)."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
if str(REPO / "recovered" / "tests") not in sys.path:
    sys.path.insert(0, str(REPO / "recovered" / "tests"))
import first_use_list  # noqa: E402
from _helpers import find_csc  # noqa: E402

STUBS = r"""
using System;
using System.Collections.Generic;
namespace Radical { public static class Runtime { public static string Target() { return "vita"; } } }
namespace UnityEngine
{
    public class Object {
        static int s_Next = 1; readonly int _id = s_Next++; public string name = "";
        public bool Destroyed;
        public int GetInstanceID() { return _id; }
        public static bool operator ==(Object a, Object b) {
            bool an = object.ReferenceEquals(a, null) || a.Destroyed;
            bool bn = object.ReferenceEquals(b, null) || b.Destroyed;
            return an && bn ? true : (!an && !bn && object.ReferenceEquals(a, b));
        }
        public static bool operator !=(Object a, Object b) { return !(a == b); }
        public override bool Equals(object o) { return this == (o as Object); }
        public override int GetHashCode() { return _id; }
    }
    public class Texture2D : Object { }
    public static class Debug { public static void Log(object o) { } public static void LogWarning(object o) { } }
    public static class Resources {
        public static List<Object> All = new List<Object>();
        public static List<Object> Unloaded = new List<Object>();
        public static int FindCalls;
        public static T[] FindObjectsOfTypeAll<T>() where T : Object { FindCalls++; var r = new List<T>(); foreach (var o in All) if (o is T) r.Add((T)o); return r.ToArray(); }
        public static void UnloadAsset(Object o) { Unloaded.Add(o); } }
    public class Canvas { public delegate void WillRenderCanvases();
        public static event WillRenderCanvases preWillRenderCanvases;
        public static event WillRenderCanvases willRenderCanvases;
        public static void FirePre() { if (preWillRenderCanvases != null) preWillRenderCanvases(); }
        public static void Fire() { if (willRenderCanvases != null) willRenderCanvases(); } }
}
namespace UnityEngine.SceneManagement
{
    public struct Scene { public string name; }
    public enum LoadSceneMode { Single, Additive }
    public static class SceneManager { public static event Action<Scene, LoadSceneMode> sceneLoaded;
        public static void Fire(string n) { if (sceneLoaded != null) sceneLoaded(new Scene { name = n }, LoadSceneMode.Single); } }
}
namespace TMPro
{
    public enum AtlasPopulationMode { Static, Dynamic, DynamicOS }
    public class TMP_Character { public uint unicode; public TMP_Character(uint u) { unicode = u; } }
    public class TMP_FontAsset : UnityEngine.Object {
        public AtlasPopulationMode atlasPopulationMode;
        public List<TMP_Character> characterTable = new List<TMP_Character>();
        public List<TMP_FontAsset> fallbackFontAssetTable = new List<TMP_FontAsset>();
        public UnityEngine.Texture2D[] atlasTextures = new UnityEngine.Texture2D[] { new UnityEngine.Texture2D() }; }
    public class TMP_Text : UnityEngine.Object { public TMP_FontAsset font; }
    public static class TMP_Settings { public static List<TMP_FontAsset> fallbackFontAssets = new List<TMP_FontAsset>();
        public static TMP_FontAsset defaultFontAsset; }
}
namespace I2.Loc
{
    public static class LocalizationManager { public delegate void OnLocalizeCallback();
        public static event OnLocalizeCallback OnLocalizeEvent; public static string CurrentLanguageCode = "en-US";
        public static void Fire() { if (OnLocalizeEvent != null) OnLocalizeEvent(); } }
}
static class Driver
{
    static void Check(bool c, string m) { if (!c) throw new Exception("FAIL: " + m); }
    static TMPro.TMP_FontAsset Font(string n, params uint[][] ranges) {
        var f = new TMPro.TMP_FontAsset(); f.name = n;
        foreach (var r in ranges) for (uint u = r[0]; u <= r[1]; u++) f.characterTable.Add(new TMPro.TMP_Character(u));
        UnityEngine.Resources.All.Add(f); return f; }
    static int Main()
    {
        var cubic = Font("Cubic", new uint[] { 0x20, 0x20 }, new uint[] { 0x2B, 0x2B }, new uint[] { 0x5F, 0x5F },
                         new uint[] { 0x3041, 0x3050 }, new uint[] { 0x4E00, 0x4F00 });
        var korean = Font("Korean", new uint[] { 0x5F, 0x5F }, new uint[] { 0xAC00, 0xAD00 });
        var latin = Font("Latin", new uint[] { 0x20, 0x7E }, new uint[] { 0x410, 0x44F });
        // Shadowed Latin font shaped like Rubinite's NotJamOldStyle11 SDF (all chars already in Latin).
        var shadowed = Font("Shadowed", new uint[] { 0x41, 0x5A });
        // A shadowed parent whose own fallback serves a needed character must NOT be hidden from its parent's table.
        var bridgeShadowed = Font("BridgeShadowed", new uint[] { 0x4E00, 0x4E05 });
        var neededChild = Font("NeededChild", new uint[] { 0x20AC, 0x20AC });
        bridgeShadowed.fallbackFontAssetTable.Add(neededChild);
        cubic.fallbackFontAssetTable.Add(korean);
        cubic.fallbackFontAssetTable.Add(latin);
        cubic.fallbackFontAssetTable.Add(shadowed);
        cubic.fallbackFontAssetTable.Add(bridgeShadowed);
        var globalKo = Font("GlobalKorean", new uint[] { 0xB000, 0xB010 });
        TMPro.TMP_Settings.fallbackFontAssets.Add(globalKo);
        var text = new TMPro.TMP_Text(); text.font = cubic; UnityEngine.Resources.All.Add(text);
        var served = RubCompat.VitaFontAtlases.ServedScripts(new TMPro.TMP_FontAsset[] { cubic });
        int en = RubCompat.VitaFontAtlases.ForeignScripts("en-US"), ja = RubCompat.VitaFontAtlases.ForeignScripts("ja"),
            zh = RubCompat.VitaFontAtlases.ForeignScripts("zh-TW"), ko = RubCompat.VitaFontAtlases.ForeignScripts("ko"),
            ru = RubCompat.VitaFontAtlases.ForeignScripts("ru");
        // Every language code of the game (build 27284952 added es-US, Spanish - Latin America): the CJK ones use
        // their scripts, every other one is a Latin/Cyrillic-script language.
        foreach (string code in new[] { "en-US", "ru", "uk", "pt-BR", "es-ES", "es-US", "de-DE", "fr-FR", "it" })
            Check(RubCompat.VitaFontAtlases.ForeignScripts(code) == en, "a Latin/Cyrillic-script language: " + code);
        Func<TMPro.TMP_FontAsset, int, bool> can = (f, foreign) => { int b; served.TryGetValue(f.GetInstanceID(), out b); return RubCompat.VitaFontAtlases.CanDraw(b, foreign); };
        Check(can(cubic, en) && can(cubic, ru) && can(cubic, ja) && can(cubic, ko), "the primary serves common characters (+): every language");
        Check(!can(korean, en) && !can(korean, ru) && !can(korean, ja) && !can(korean, zh), "the Korean fallback serves only Hangul (_ is the primary's)");
        Check(can(korean, ko), "the Korean fallback in Korean");
        Check(can(latin, en) && can(latin, ja), "the Latin/Cyrillic fallback serves common letters");
        Check(!can(shadowed, ja) && !can(shadowed, en), "a fallback whose characters an earlier font has serves nothing");
        Check(can(neededChild, en), "child under shadowed bridge still serves its common glyph");
        Check(RubCompat.VitaFontAtlases.ScriptOf(0x3042) == RubCompat.VitaFontAtlases.Kana && RubCompat.VitaFontAtlases.ScriptOf(0xD55C) == RubCompat.VitaFontAtlases.Hangul &&
              RubCompat.VitaFontAtlases.ScriptOf(0x3105) == RubCompat.VitaFontAtlases.Bopomofo && RubCompat.VitaFontAtlases.ScriptOf(0x2026) == RubCompat.VitaFontAtlases.Common &&
              RubCompat.VitaFontAtlases.ScriptOf(0xFF0B) == RubCompat.VitaFontAtlases.Common, "script classes");

        // The flow: the boot scene does nothing; the next load hides Korean, Shadowed, and GlobalKorean from
        // fallbackFontAssetTable BEFORE scene_prewarm and unloads their atlases; BridgeShadowed stays reachable so
        // NeededChild still prewarms; dynamic fonts are never touched.
        var dyn = Font("Dynamic", new uint[] { 0xAC00, 0xAC10 }); dyn.atlasPopulationMode = TMPro.AtlasPopulationMode.Dynamic;
        cubic.fallbackFontAssetTable.Add(dyn);
        RubCompat.VitaFontAtlases.Install();
        UnityEngine.SceneManagement.SceneManager.Fire("GameStartup");
        Check(UnityEngine.Resources.Unloaded.Count == 0, "boot scene: nothing unloaded");
        Check(cubic.fallbackFontAssetTable.Count == 5, "boot scene: fallback table untouched");

        // Empty 0-GO SceneTransition (level50) right after boot must be skipped without advancing s_Loads
        // or calling FindObjectsOfTypeAll, so TitleMenu still runs and subscribes OnLocalizeEvent cleanly.
        int findsBefore = UnityEngine.Resources.FindCalls;
        UnityEngine.SceneManagement.SceneManager.Fire("SceneTransition");
        Check(UnityEngine.Resources.FindCalls == findsBefore, "SceneTransition right after boot: zero FindObjectsOfTypeAll scans");
        Check(UnityEngine.Resources.Unloaded.Count == 0, "SceneTransition right after boot: nothing unloaded");
        Check(cubic.fallbackFontAssetTable.Count == 5, "SceneTransition right after boot: fallback table untouched");

        UnityEngine.SceneManagement.SceneManager.Fire("TitleMenu");
        Check(UnityEngine.Resources.Unloaded.Contains(korean.atlasTextures[0]) &&
              UnityEngine.Resources.Unloaded.Contains(shadowed.atlasTextures[0]) &&
              UnityEngine.Resources.Unloaded.Contains(globalKo.atlasTextures[0]) &&
              !UnityEngine.Resources.Unloaded.Contains(cubic.atlasTextures[0]) &&
              !UnityEngine.Resources.Unloaded.Contains(latin.atlasTextures[0]) &&
              !UnityEngine.Resources.Unloaded.Contains(neededChild.atlasTextures[0]) &&
              !UnityEngine.Resources.Unloaded.Contains(dyn.atlasTextures[0]),
              "English: Korean, shadowed non-primary, and global Korean atlases unloaded; primary/Latin/NeededChild/dynamic kept");
        Check(!cubic.fallbackFontAssetTable.Contains(korean) && !cubic.fallbackFontAssetTable.Contains(shadowed) &&
              cubic.fallbackFontAssetTable.Contains(latin) && cubic.fallbackFontAssetTable.Contains(bridgeShadowed) &&
              cubic.fallbackFontAssetTable.Contains(dyn),
              "During prewarm window: Korean and Shadowed hidden from fallbackFontAssetTable; Latin, BridgeShadowed, Dynamic kept");
        Check(!TMPro.TMP_Settings.fallbackFontAssets.Contains(globalKo),
              "During prewarm window: GlobalKorean hidden from TMP_Settings.fallbackFontAssets");

        // Back-to-back scene load before preWillRenderCanvases must keep original fallback lists intact.
        UnityEngine.SceneManagement.SceneManager.Fire("BeastLevel");
        Check(!cubic.fallbackFontAssetTable.Contains(korean) && !cubic.fallbackFontAssetTable.Contains(shadowed),
              "Back-to-back load: unused fallbacks remain hidden during prewarm");

        // preWillRenderCanvases restores exact original fallback lists before TMP renders (so Language Menu Hangul works).
        int n = UnityEngine.Resources.Unloaded.Count;
        UnityEngine.Canvas.FirePre();
        Check(cubic.fallbackFontAssetTable.Count == 5 &&
              cubic.fallbackFontAssetTable[0] == korean && cubic.fallbackFontAssetTable[1] == latin &&
              cubic.fallbackFontAssetTable[2] == shadowed && cubic.fallbackFontAssetTable[3] == bridgeShadowed &&
              cubic.fallbackFontAssetTable[4] == dyn,
              "preWillRenderCanvases: exact original fallbackFontAssetTable restored");
        Check(TMPro.TMP_Settings.fallbackFontAssets.Count == 1 && TMPro.TMP_Settings.fallbackFontAssets[0] == globalKo,
              "preWillRenderCanvases: exact original TMP_Settings.fallbackFontAssets restored");
        Check(UnityEngine.Resources.Unloaded.Count > n, "preWillRenderCanvases: safety unload runs once");

        // Subsequent Canvas events on non-load frames do nothing.
        n = UnityEngine.Resources.Unloaded.Count;
        UnityEngine.Canvas.Fire();
        UnityEngine.Canvas.FirePre();
        Check(UnityEngine.Resources.Unloaded.Count == n, "other frames do nothing");

        // Empty SceneTransition after real scenes must skip Run(), avoid FindObjectsOfTypeAll,
        // keep fallbacks untouched, and NOT arm s_PendingPreRender for preWillRenderCanvases.
        int stFinds = UnityEngine.Resources.FindCalls;
        int stUnloads = UnityEngine.Resources.Unloaded.Count;
        UnityEngine.SceneManagement.SceneManager.Fire("SceneTransition");
        Check(UnityEngine.Resources.FindCalls == stFinds, "SceneTransition: zero FindObjectsOfTypeAll scans");
        Check(UnityEngine.Resources.Unloaded.Count == stUnloads, "SceneTransition: nothing unloaded");
        Check(!RubCompat.VitaFontAtlases.s_HasHidden && cubic.fallbackFontAssetTable.Count == 5,
              "SceneTransition: fallback tables untouched");
        UnityEngine.Canvas.FirePre();
        Check(UnityEngine.Resources.FindCalls == stFinds, "SceneTransition: did not arm preWillRenderCanvases scan");

        // Safety net: if only willRenderCanvases fires without preWillRenderCanvases, it still restores fallbacks.
        UnityEngine.SceneManagement.SceneManager.Fire("EyesTreeLevel");
        Check(!cubic.fallbackFontAssetTable.Contains(korean), "EyesTreeLevel: Korean hidden before prewarm");
        UnityEngine.Canvas.Fire();
        Check(cubic.fallbackFontAssetTable.Count == 5 && cubic.fallbackFontAssetTable[0] == korean,
              "willRenderCanvases safety net restores fallback table");

        // Switching to Korean: Korean and GlobalKorean stay in fallback table on scene load (not hidden/unloaded),
        // while shadowed non-primary still hides during prewarm.
        UnityEngine.Resources.Unloaded.Clear();
        I2.Loc.LocalizationManager.CurrentLanguageCode = "ko";
        I2.Loc.LocalizationManager.Fire();
        Check(!UnityEngine.Resources.Unloaded.Contains(korean.atlasTextures[0]) &&
              !UnityEngine.Resources.Unloaded.Contains(globalKo.atlasTextures[0]),
              "Korean language change: Korean atlases stay");
        UnityEngine.SceneManagement.SceneManager.Fire("MasterLevel");
        Check(cubic.fallbackFontAssetTable.Contains(korean) && TMPro.TMP_Settings.fallbackFontAssets.Contains(globalKo) &&
              !cubic.fallbackFontAssetTable.Contains(shadowed),
              "Korean scene load: Korean stays for prewarm, shadowed non-primary still hidden");
        UnityEngine.Canvas.FirePre();
        Check(cubic.fallbackFontAssetTable.Count == 5, "Korean preWillRenderCanvases: all fallbacks restored");

        // Switching back from Korean to English unloads Korean immediately.
        UnityEngine.Resources.Unloaded.Clear();
        I2.Loc.LocalizationManager.CurrentLanguageCode = "en-US";
        I2.Loc.LocalizationManager.Fire();
        Check(UnityEngine.Resources.Unloaded.Contains(korean.atlasTextures[0]) &&
              UnityEngine.Resources.Unloaded.Contains(globalKo.atlasTextures[0]),
              "Korean -> English: Korean atlases unloaded immediately");

        // If a later scene has a TMP_Text whose primary font is Shadowed, Shadowed is no longer hidden or unloaded.
        var shadowedPrimaryText = new TMPro.TMP_Text(); shadowedPrimaryText.font = shadowed;
        UnityEngine.Resources.All.Add(shadowedPrimaryText);
        UnityEngine.Resources.Unloaded.Clear();
        UnityEngine.SceneManagement.SceneManager.Fire("WitchLevel");
        Check(cubic.fallbackFontAssetTable.Contains(shadowed) &&
              !UnityEngine.Resources.Unloaded.Contains(shadowed.atlasTextures[0]),
              "When Shadowed becomes a primary font, it is neither hidden nor unloaded");
        UnityEngine.Canvas.FirePre();

        // Remove shadowedPrimaryText so Shadowed is non-primary again for the regression checks below.
        UnityEngine.Resources.All.Remove(shadowedPrimaryText);

        // Regression 1: Mid-load synchronous glyph lookup hitting a hidden fallback restores on demand,
        // while in-locale glyphs (and missing glyphs not in any hidden font) do NOT restore early.
        UnityEngine.SceneManagement.SceneManager.Fire("GhostLevel");
        Check(RubCompat.VitaFontAtlases.s_HasHidden && !cubic.fallbackFontAssetTable.Contains(korean) &&
              !cubic.fallbackFontAssetTable.Contains(shadowed),
              "GhostLevel: Korean and Shadowed hidden during prewarm window");
        // In-locale ASCII/Latin/punctuation does NOT restore hidden fallbacks.
        RubCompat.VitaFontAtlases.EnsureFallbackForUnicode('A');
        RubCompat.VitaFontAtlases.EnsureFallbackForUnicode('+');
        RubCompat.VitaFontAtlases.EnsureFallbackForString("Hello +5:00!");
        Check(RubCompat.VitaFontAtlases.s_HasHidden && !cubic.fallbackFontAssetTable.Contains(korean),
              "In-locale glyphs must not restore hidden fallbacks during prewarm window");
        // A miss on a glyph absent from ALL hidden fonts (e.g. emoji) does NOT restore either.
        Check(!RubCompat.VitaFontAtlases.RestoreIfHiddenHasUnicode(0x1F600u),
              "Miss on glyph absent from all hidden fonts must not restore");
        Check(RubCompat.VitaFontAtlases.s_HasHidden, "Still hidden after unrelated miss");
        // Synchronous lookup for Hangul ('한' = 0xD55C, or 0xAC00) restores immediately before lookup!
        RubCompat.VitaFontAtlases.EnsureFallbackForUnicode(0xAC00u);
        Check(!RubCompat.VitaFontAtlases.s_HasHidden && cubic.fallbackFontAssetTable.Contains(korean) &&
              cubic.fallbackFontAssetTable[0] == korean && cubic.fallbackFontAssetTable[2] == shadowed,
              "Hangul lookup restores hidden fallbacks on demand at exact original positions");
        UnityEngine.Canvas.FirePre();

        // Also test miss-retry path (RestoreIfHiddenHasUnicode / RestoreIfHiddenHasString) for a shadowed font.
        UnityEngine.SceneManagement.SceneManager.Fire("NestlingLevel");
        Check(RubCompat.VitaFontAtlases.s_HasHidden && !cubic.fallbackFontAssetTable.Contains(shadowed),
              "NestlingLevel: Shadowed hidden");
        Check(RubCompat.VitaFontAtlases.RestoreIfHiddenHasUnicode('A'),
              "Miss on 'A' (present in hidden Shadowed) triggers on-demand restore");
        Check(!RubCompat.VitaFontAtlases.s_HasHidden && cubic.fallbackFontAssetTable.Contains(shadowed),
              "Shadowed restored on miss");
        UnityEngine.Canvas.FirePre();

        // Also test EnsureFallbackForString with Hangul text.
        UnityEngine.SceneManagement.SceneManager.Fire("QueenLevel");
        Check(RubCompat.VitaFontAtlases.s_HasHidden, "QueenLevel: hidden");
        RubCompat.VitaFontAtlases.EnsureFallbackForString("Lang: \uAC00");
        Check(!RubCompat.VitaFontAtlases.s_HasHidden && cubic.fallbackFontAssetTable.Contains(korean),
              "EnsureFallbackForString with Hangul restores hidden fallbacks on demand");
        UnityEngine.Canvas.FirePre();

        // Regression 2: Non-destructive restoration preserves intervening additions/removals and skips destroyed fonts.
        UnityEngine.SceneManagement.SceneManager.Fire("PlagueLevel");
        Check(RubCompat.VitaFontAtlases.s_HasHidden && !cubic.fallbackFontAssetTable.Contains(korean) &&
              !cubic.fallbackFontAssetTable.Contains(shadowed), "PlagueLevel: hidden");
        var addedRuntime = Font("AddedRuntime", new uint[] { 0x0021, 0x0025 });
        cubic.fallbackFontAssetTable.Add(addedRuntime); // intervening addition
        cubic.fallbackFontAssetTable.Remove(dyn);       // intervening removal
        shadowed.Destroyed = true;                      // destroyed while hidden (Unity == null)
        UnityEngine.Canvas.FirePre();
        Check(cubic.fallbackFontAssetTable.Contains(korean), "Alive hidden Korean font restored");
        Check(cubic.fallbackFontAssetTable.Contains(addedRuntime), "Intervening runtime addition preserved");
        Check(!cubic.fallbackFontAssetTable.Contains(dyn), "Intervening runtime removal preserved");
        Check(!cubic.fallbackFontAssetTable.Contains(shadowed), "Destroyed hidden font NOT reinstated");
        // Restore test fixture state for next check.
        shadowed.Destroyed = false;
        cubic.fallbackFontAssetTable.Remove(addedRuntime);
        cubic.fallbackFontAssetTable.Add(dyn);

        // Regression 2b: Neighbor-preserving restoration when earlier entries are removed and new ones appended.
        // Case 1: [A, H1, B, H2, C] -> hide H1, H2 -> remove A, append D -> must restore [H1, B, H2, C, D].
        var fA = Font("NeighborA", new uint[] { 0x0026, 0x0026 }); // unique common char '&' so not prunable
        var fB = Font("NeighborB", new uint[] { 0x0040, 0x0040 }); // unique common char '@' so not prunable
        var fC = Font("NeighborC", new uint[] { 0x005E, 0x005E }); // unique common char '^' so not prunable
        var fD = Font("NeighborD", new uint[] { 0x007E, 0x007E }); // appended runtime entry
        var fH1 = Font("NeighborH1", new uint[] { 0xAC50, 0xAC50 }); // Hangul-only -> hidden in en
        var fH2 = Font("NeighborH2", new uint[] { 0xAC51, 0xAC51 }); // Hangul-only -> hidden in en
        var fHost1 = Font("NeighborHost1", new uint[] { 0x0030, 0x0030 });
        fHost1.fallbackFontAssetTable.Add(fA);
        fHost1.fallbackFontAssetTable.Add(fH1);
        fHost1.fallbackFontAssetTable.Add(fB);
        fHost1.fallbackFontAssetTable.Add(fH2);
        fHost1.fallbackFontAssetTable.Add(fC);
        var hostText1 = new TMPro.TMP_Text(); hostText1.font = fHost1; UnityEngine.Resources.All.Add(hostText1);
        // Case 2: [A, H1, H2] -> hide H1, H2 -> append D -> must restore [A, H1, H2, D].
        var fHost2 = Font("NeighborHost2", new uint[] { 0x0031, 0x0031 });
        fHost2.fallbackFontAssetTable.Add(fA);
        fHost2.fallbackFontAssetTable.Add(fH1);
        fHost2.fallbackFontAssetTable.Add(fH2);
        var hostText2 = new TMPro.TMP_Text(); hostText2.font = fHost2; UnityEngine.Resources.All.Add(hostText2);

        UnityEngine.SceneManagement.SceneManager.Fire("GhostLevel");
        Check(fHost1.fallbackFontAssetTable.Count == 3 && fHost1.fallbackFontAssetTable[0] == fA &&
              fHost1.fallbackFontAssetTable[1] == fB && fHost1.fallbackFontAssetTable[2] == fC,
              "GhostLevel: Host1 hid H1 and H2");
        Check(fHost2.fallbackFontAssetTable.Count == 1 && fHost2.fallbackFontAssetTable[0] == fA,
              "GhostLevel: Host2 hid H1 and H2");
        fHost1.fallbackFontAssetTable.Remove(fA);
        fHost1.fallbackFontAssetTable.Add(fD);
        fHost2.fallbackFontAssetTable.Add(fD);
        UnityEngine.Canvas.FirePre();
        Check(fHost1.fallbackFontAssetTable.Count == 5 &&
              fHost1.fallbackFontAssetTable[0] == fH1 &&
              fHost1.fallbackFontAssetTable[1] == fB &&
              fHost1.fallbackFontAssetTable[2] == fH2 &&
              fHost1.fallbackFontAssetTable[3] == fC &&
              fHost1.fallbackFontAssetTable[4] == fD,
              "Neighbor-preserving restore: [A,H1,B,H2,C] - A + D => [H1,B,H2,C,D]");
        Check(fHost2.fallbackFontAssetTable.Count == 4 &&
              fHost2.fallbackFontAssetTable[0] == fA &&
              fHost2.fallbackFontAssetTable[1] == fH1 &&
              fHost2.fallbackFontAssetTable[2] == fH2 &&
              fHost2.fallbackFontAssetTable[3] == fD,
              "Neighbor-preserving restore: [A,H1,H2] + D => [A,H1,H2,D]");

        // Regression 3: Full-graph ServedScripts cache invalidation (fallback mutation + same-count char replacement) and cycle safety.
        var cycA = Font("CycA", new uint[] { 0xAC10, 0xAC15 });
        var cycB = Font("CycB", new uint[] { 0xAC15, 0xAC20 });
        cycA.fallbackFontAssetTable.Add(cycB);
        cycB.fallbackFontAssetTable.Add(cycA); // direct cycle A <-> B
        var cycText = new TMPro.TMP_Text(); cycText.font = cycA; UnityEngine.Resources.All.Add(cycText);
        var s1 = RubCompat.VitaFontAtlases.ServedScripts(new TMPro.TMP_FontAsset[] { cycA });
        Check(s1.ContainsKey(cycB.GetInstanceID()) && s1[cycB.GetInstanceID()] == RubCompat.VitaFontAtlases.Hangul,
              "Cycle A<->B terminates cleanly and computes served scripts");
        // Mutate cycA.fallbackFontAssetTable without changing primary array -> ServedScripts must invalidate!
        var extraC = Font("ExtraC", new uint[] { 0x0041, 0x0042 });
        cycA.fallbackFontAssetTable.Add(extraC);
        var s2 = RubCompat.VitaFontAtlases.ServedScripts(new TMPro.TMP_FontAsset[] { cycA });
        Check(s2.ContainsKey(extraC.GetInstanceID()) && (s2[extraC.GetInstanceID()] & 16) != 0,
              "ServedScripts cache invalidates when fallbackFontAssetTable mutates");
        // Same-count character replacement in extraC (Latin -> Hangul, count stays 2) must invalidate CharsOf & ServedScripts!
        extraC.characterTable[0] = new TMPro.TMP_Character(0xAC80u);
        extraC.characterTable[1] = new TMPro.TMP_Character(0xAC81u);
        var s3 = RubCompat.VitaFontAtlases.ServedScripts(new TMPro.TMP_FontAsset[] { cycA });
        Check(s3.ContainsKey(extraC.GetInstanceID()) && s3[extraC.GetInstanceID()] == RubCompat.VitaFontAtlases.Hangul,
              "Same-count character replacement invalidates CharsOf and ServedScripts cache");
        // Run full scene hide/restore with cycle present to verify SubtreeAllPrunable terminates cleanly on cycles.
        UnityEngine.SceneManagement.SceneManager.Fire("DarkRubyLevel");
        UnityEngine.Canvas.FirePre();
        Check(!RubCompat.VitaFontAtlases.s_HasHidden, "Cycle font scene load + restore completes cleanly");

        Console.WriteLine("VITA_FONT_ATLASES_OK");
        return 0;
    }
}
"""


class VitaFontAtlasesTest(unittest.TestCase):
    def test_rule(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "Driver.cs").write_text(STUBS, encoding="utf-8")
            exe = tmp / "Driver.exe"
            res = subprocess.run([str(csc), "/nologo", "/langversion:5", "/warnaserror+", f"/out:{exe}",
                                  str(REPO / "recovered" / "compat" / "VitaEnv.cs"),
                                  str(REPO / "recovered" / "compat" / "VitaFontAtlases.cs"), str(tmp / "Driver.cs")],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("VITA_FONT_ATLASES_OK", run.stdout)

    def test_prune_lp_textures(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "first-use.txt"
            p.write_bytes(
                b"# radical first-use v1\r\n"
                b"BeastLevel\ttex\tsharedassets0.assets\t14\tLP\t28\t184\tfusion-pixel-12px-monospaced-ko SDF Atlas\r\n"
                b"BeastLevel\ttex\tsharedassets0.assets\t9\tLP\t28\t168\tNotJamOldStyle11 SDF Atlas\r\n"
                b"BeastLevel\ttex\tsharedassets0.assets\t14\tL\t28\t184\tkeeps non-LP row\r\n"
                b"BeastLevel\ttex\tsharedassets0.assets\t8\tLP\t28\t184\tNotoSansCJ_KTC_Regular_TMP_FontAsset Atlas\r\n"
                b"BeastLevel\tvar\tresources.assets\t1\tL\t48\t0\tps WAVEUV_ON"
            )
            removed = first_use_list.prune_lp_textures(p, [("sharedassets0.assets", 14), ("sharedassets0.assets", 9)])
            self.assertEqual(removed, 2)
            # Original CRLF and absent trailing newline are preserved byte-for-byte.
            expected = (
                b"# radical first-use v1\r\n"
                b"BeastLevel\ttex\tsharedassets0.assets\t14\tL\t28\t184\tkeeps non-LP row\r\n"
                b"BeastLevel\ttex\tsharedassets0.assets\t8\tLP\t28\t184\tNotoSansCJ_KTC_Regular_TMP_FontAsset Atlas\r\n"
                b"BeastLevel\tvar\tresources.assets\t1\tL\t48\t0\tps WAVEUV_ON"
            )
            self.assertEqual(p.read_bytes(), expected)
            # Re-running with zero matches leaves file bytes and mtime untouched.
            import os
            os.utime(p, (1700000000, 1700000000))
            removed2 = first_use_list.prune_lp_textures(p, [("sharedassets0.assets", 14)])
            self.assertEqual(removed2, 0)
            self.assertEqual(p.read_bytes(), expected)
            self.assertEqual(int(p.stat().st_mtime), 1700000000)

    def test_no_font_atlas_unload_overrides_inherited_radical_env(self):
        env = {"RADICAL_GAME_FONT_ATLAS_UNLOAD": "1", "RUBINITE_FONT_ATLAS_UNLOAD": "1"}
        first_use_list.apply_trace_env(env, Path("trace.tsv"), scene_cuts=None, no_font_atlas_unload=True)
        self.assertEqual(env.get("RUBINITE_FONT_ATLAS_UNLOAD"), "0")
        self.assertNotIn("RADICAL_GAME_FONT_ATLAS_UNLOAD", env)
        env2 = {}
        first_use_list.apply_trace_env(env2, Path("trace.tsv"), scene_cuts=Path("cuts"), no_font_atlas_unload=False)
        self.assertEqual(env2.get("RUBINITE_FONT_ATLAS_UNLOAD"), "1")
        self.assertEqual(env2.get("RADICAL_DATA_OVERLAY"), "cuts")

    def test_prune_scenes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "first-use.txt"
            p.write_bytes(
                b"# radical first-use v1\r\n"
                b"BeastLevel\ttex\tresources.assets\t488\tLP\t28\t6268\tUI_Crystal\r\n"
                b"SceneTransition\ttex\tresources.assets\t418\tLP\t28\t148\tAttack_F_FX\r\n"
                b"scenetransition\ttex\tresources.assets\t383\tLP\t28\t81272\tRuby_Attack_F\r\n"
                b"TitleMenu\ttex\tresources.assets\t197\tLP\t28\t160\tDefault-ParticleSystem"
            )
            removed = first_use_list.prune_scenes(p)
            self.assertEqual(removed, 2)
            expected = (
                b"# radical first-use v1\r\n"
                b"BeastLevel\ttex\tresources.assets\t488\tLP\t28\t6268\tUI_Crystal\r\n"
                b"TitleMenu\ttex\tresources.assets\t197\tLP\t28\t160\tDefault-ParticleSystem"
            )
            self.assertEqual(p.read_bytes(), expected)
            import os
            os.utime(p, (1700000000, 1700000000))
            self.assertEqual(first_use_list.prune_scenes(p), 0)
            self.assertEqual(p.read_bytes(), expected)
            self.assertEqual(int(p.stat().st_mtime), 1700000000)

    def test_repo_first_use_has_no_scene_transition(self):
        fu = REPO / "recovered" / "first-use.txt"
        for line in fu.read_text(encoding="utf-8").splitlines():
            if line.startswith("#") or not line.strip():
                continue
            scene = line.split("\t", 1)[0]
            self.assertNotEqual(scene.lower(), "scenetransition",
                                f"unexpected SceneTransition row in first-use.txt: {line}")

    def test_repo_first_use_has_no_unloaded_font_lp(self):
        fu = REPO / "recovered" / "first-use.txt"
        for line in fu.read_text(encoding="utf-8").splitlines():
            if line.startswith("#") or not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) >= 5 and parts[1] == "tex" and parts[4] == "LP":
                key = (parts[2].lower(), int(parts[3]))
                self.assertNotIn(key, {("sharedassets0.assets", 14), ("sharedassets0.assets", 9)},
                                 f"unexpected unloaded font LP row: {line}")


if __name__ == "__main__":
    unittest.main()
