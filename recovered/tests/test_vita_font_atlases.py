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
import first_use_list  # noqa: E402
CSC = [Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
       Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe")]

STUBS = r"""
using System;
using System.Collections.Generic;
namespace Radical { public static class Runtime { public static string Target() { return "vita"; } } }
namespace UnityEngine
{
    public class Object { static int s_Next = 1; readonly int _id = s_Next++; public string name = "";
        public int GetInstanceID() { return _id; } }
    public class Texture2D : Object { }
    public static class Debug { public static void Log(object o) { } public static void LogWarning(object o) { } }
    public static class Resources {
        public static List<Object> All = new List<Object>();
        public static List<Object> Unloaded = new List<Object>();
        public static T[] FindObjectsOfTypeAll<T>() where T : Object { var r = new List<T>(); foreach (var o in All) if (o is T) r.Add((T)o); return r.ToArray(); }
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

        Console.WriteLine("VITA_FONT_ATLASES_OK");
        return 0;
    }
}
"""


class VitaFontAtlasesTest(unittest.TestCase):
    def test_rule(self):
        csc = next((p for p in CSC if p.is_file()), None)
        if csc is None:
            self.skipTest("csc.exe not available")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "Driver.cs").write_text(STUBS, encoding="utf-8")
            exe = tmp / "Driver.exe"
            res = subprocess.run([str(csc), "/nologo", "/langversion:5", "/warnaserror+", f"/out:{exe}",
                                  str(REPO / "recovered" / "compat" / "VitaFontAtlases.cs"), str(tmp / "Driver.cs")],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("VITA_FONT_ATLASES_OK", run.stdout)

    def test_prune_lp_textures(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "first-use.txt"
            p.write_text(
                "# radical first-use v1\n"
                "BeastLevel\ttex\tsharedassets0.assets\t14\tLP\t28\t184\tfusion-pixel-12px-monospaced-ko SDF Atlas\n"
                "BeastLevel\ttex\tsharedassets0.assets\t9\tLP\t28\t168\tNotJamOldStyle11 SDF Atlas\n"
                "BeastLevel\ttex\tsharedassets0.assets\t14\tL\t28\t184\tkeeps non-LP row\n"
                "BeastLevel\ttex\tsharedassets0.assets\t8\tLP\t28\t184\tNotoSansCJ_KTC_Regular_TMP_FontAsset Atlas\n"
                "BeastLevel\tvar\tresources.assets\t1\tL\t48\t0\tps WAVEUV_ON\n",
                encoding="utf-8",
                newline="\n",
            )
            removed = first_use_list.prune_lp_textures(p, [("sharedassets0.assets", 14), ("sharedassets0.assets", 9)])
            self.assertEqual(removed, 2)
            out = p.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(out), 4)
            self.assertIn("keeps non-LP row", out[1])
            self.assertIn("NotoSansCJ_KTC_Regular_TMP_FontAsset Atlas", out[2])
            self.assertIn("WAVEUV_ON", out[3])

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
