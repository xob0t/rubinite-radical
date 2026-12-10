"""RubCompat.VitaFontAtlases' rule, compiled against small stand-ins of the Unity/TMP/I2 types it uses: which fonts
a language can draw from (served characters by script), on a chain shaped like Rubinite's (Cubic primary with the
Korean and Latin/Cyrillic fonts as fallbacks)."""

import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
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
    public class Canvas { public delegate void WillRenderCanvases(); public static event WillRenderCanvases willRenderCanvases;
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
        var shadowed = Font("Shadowed", new uint[] { 0x4E00, 0x4E10 });
        cubic.fallbackFontAssetTable.Add(korean); cubic.fallbackFontAssetTable.Add(latin); cubic.fallbackFontAssetTable.Add(shadowed);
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
        Check(RubCompat.VitaFontAtlases.ScriptOf(0x3042) == RubCompat.VitaFontAtlases.Kana && RubCompat.VitaFontAtlases.ScriptOf(0xD55C) == RubCompat.VitaFontAtlases.Hangul &&
              RubCompat.VitaFontAtlases.ScriptOf(0x3105) == RubCompat.VitaFontAtlases.Bopomofo && RubCompat.VitaFontAtlases.ScriptOf(0x2026) == RubCompat.VitaFontAtlases.Common &&
              RubCompat.VitaFontAtlases.ScriptOf(0xFF0B) == RubCompat.VitaFontAtlases.Common, "script classes");

        // The flow: the boot scene does nothing; the next load unloads the Korean atlas in English; a dynamic font
        // is never unloaded; switching to Korean unloads nothing more.
        var dyn = Font("Dynamic", new uint[] { 0xAC00, 0xAC10 }); dyn.atlasPopulationMode = TMPro.AtlasPopulationMode.Dynamic;
        RubCompat.VitaFontAtlases.Install();
        UnityEngine.SceneManagement.SceneManager.Fire("GameStartup");
        Check(UnityEngine.Resources.Unloaded.Count == 0, "boot scene: nothing unloaded");
        UnityEngine.SceneManagement.SceneManager.Fire("TitleMenu");
        Check(UnityEngine.Resources.Unloaded.Contains(korean.atlasTextures[0]) && UnityEngine.Resources.Unloaded.Contains(shadowed.atlasTextures[0]) &&
              !UnityEngine.Resources.Unloaded.Contains(cubic.atlasTextures[0]) &&
              !UnityEngine.Resources.Unloaded.Contains(latin.atlasTextures[0]) && !UnityEngine.Resources.Unloaded.Contains(dyn.atlasTextures[0]),
              "English: the Korean atlas and the fully shadowed one");
        int n = UnityEngine.Resources.Unloaded.Count;
        UnityEngine.Canvas.Fire();
        Check(UnityEngine.Resources.Unloaded.Count > n, "the load frame's end unloads again");
        n = UnityEngine.Resources.Unloaded.Count;
        UnityEngine.Canvas.Fire();
        Check(UnityEngine.Resources.Unloaded.Count == n, "other frames do nothing");
        I2.Loc.LocalizationManager.CurrentLanguageCode = "ko";
        I2.Loc.LocalizationManager.Fire();
        Check(UnityEngine.Resources.Unloaded.Count == n + 1 && UnityEngine.Resources.Unloaded[n] == shadowed.atlasTextures[0],
              "Korean: only the font that serves nothing goes, the Korean one stays");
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


if __name__ == "__main__":
    unittest.main()
