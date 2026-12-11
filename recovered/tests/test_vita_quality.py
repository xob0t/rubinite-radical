"""Unit tests for RubCompat.VitaQuality: Vita forces Low regardless of save and hides the
graphicQuality row (leaving only Talismans laid out & navigable), RUBINITE_GRAPHIC_QUALITY
overrides work for A/B, a render texture a RawImage shows stays at >= 0.5x the screen on Vita
(RUBINITE_RT_SHOWN), screen-space canvases become pixel-perfect on Vita (RUBINITE_UI_PIXEL_SNAP),
and PC stays completely unchanged.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

CSC_PATHS = [
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
]

STUBS_AND_DRIVER_CS = r"""
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;
using RubCompat;

namespace Radical
{
    public static class Runtime
    {
        public static string Target()
        {
            return Environment.GetEnvironmentVariable("TEST_RADICAL_TARGET") ?? "pc";
        }
    }
}

namespace UnityEngine.Experimental.Rendering
{
    public enum GraphicsFormat
    {
        None = 0,
        R8G8B8A8_UNorm = 1,
        R16G16B16A16_SFloat = 2,
        D24_UNorm_S8_UInt = 3,
        D32_SFloat_S8_UInt = 4,
    }
}

namespace UnityEngine.SceneManagement
{
    public struct Scene { public string name; }
    public enum LoadSceneMode { Single = 0 }
    public static class SceneManager
    {
        public static event Action<Scene, LoadSceneMode> sceneLoaded;
        public static Scene GetActiveScene() { return new Scene { name = "TitleMenu" }; }
        public static void LoadScene(string n) { if (sceneLoaded != null) sceneLoaded(new Scene { name = n }, LoadSceneMode.Single); }
    }
}

namespace UnityEngine
{
    using UnityEngine.Experimental.Rendering;

    public struct Vector2
    {
        public float x, y;
        public Vector2(float x, float y) { this.x = x; this.y = y; }
        public static bool operator ==(Vector2 a, Vector2 b) { return a.x == b.x && a.y == b.y; }
        public static bool operator !=(Vector2 a, Vector2 b) { return !(a == b); }
        public override bool Equals(object o) { return o is Vector2 && this == (Vector2)o; }
        public override int GetHashCode() { return x.GetHashCode() ^ y.GetHashCode(); }
        public override string ToString() { return "(" + x + "," + y + ")"; }
    }

    public struct Color { public static Color clear { get { return new Color(); } } }

    public class Object
    {
        static int s_NextId = 1;
        readonly int _id = s_NextId++;
        public string name = "";
        public int GetInstanceID() { return _id; }
        public static void DontDestroyOnLoad(Object o) { }
    }

    public class Material : Object { }

    public class Component : Object
    {
        public GameObject gameObject;
        public Transform transform;
        public readonly List<Component> children = new List<Component>();
        public T GetComponent<T>() where T : Component
        {
            return gameObject != null ? gameObject.GetComponent<T>() : null;
        }
        public T[] GetComponentsInChildren<T>(bool includeInactive) where T : Component
        {
            var hits = new List<T>();
            for (int i = 0; i < children.Count; i++)
            {
                T t = children[i] as T;
                if (t != null) hits.Add(t);
            }
            return hits.ToArray();
        }
    }

    public enum RenderMode { ScreenSpaceOverlay = 0, ScreenSpaceCamera = 1, WorldSpace = 2 }

    public class Canvas : Component
    {
        public bool isRootCanvas = true;
        public RenderMode renderMode;
        public bool pixelPerfect;
    }

    public class Transform : Component
    {
        public Transform parent;
    }

    public class RectTransform : Transform
    {
        public Vector2 anchoredPosition;
    }

    public class GameObject : Object
    {
        public bool activeSelf = true;
        public Transform transform;
        readonly List<Component> _comps = new List<Component>();

        public GameObject(string name = "")
        {
            this.name = name;
            var rt = new RectTransform { gameObject = this };
            rt.transform = rt;
            transform = rt;
            _comps.Add(rt);
        }

        public void SetActive(bool v) { activeSelf = v; }

        public T AddComponent<T>() where T : Component, new()
        {
            var c = new T { gameObject = this, transform = transform };
            _comps.Add(c);
            return c;
        }

        public T GetComponent<T>() where T : Component
        {
            for (int i = 0; i < _comps.Count; i++)
            {
                var hit = _comps[i] as T;
                if (hit != null) return hit;
            }
            return null;
        }
    }

    public class Behaviour : Component
    {
        public bool isActiveAndEnabled { get { return gameObject != null && gameObject.activeSelf; } }
    }

    public class MonoBehaviour : Behaviour { }

    public static class Debug { public static void Log(object o) { } }

    public static class Screen { public static int width = 960; public static int height = 544; }

    public static class Mathf
    {
        public static float Min(float a, float b) { return a < b ? a : b; }
        public static float Max(float a, float b) { return a > b ? a : b; }
        public static int Max(int a, int b) { return a > b ? a : b; }
        public static int RoundToInt(float v) { return (int)Math.Round(v); }
    }

    public static class Time
    {
        public static int frameCount = 1;
        public static float realtimeSinceStartup = 0f;
    }

    public static class Application { public static void Quit() { } }

    public static class Resources
    {
        public static readonly List<Object> All = new List<Object>();
        public static T[] FindObjectsOfTypeAll<T>() where T : Object
        {
            var hits = new List<T>();
            for (int i = 0; i < All.Count; i++)
            {
                T t = All[i] as T;
                if (t != null) hits.Add(t);
            }
            return hits.ToArray();
        }
    }

    public static class GL { public static void Clear(bool d, bool c, Color bg) { } }

    public struct RenderTextureDescriptor
    {
        public GraphicsFormat graphicsFormat;
        public GraphicsFormat depthStencilFormat;
    }

    public class Texture : Object { }

    public class RenderTexture : Texture
    {
        public static RenderTexture active;
        public int width;
        public int height;
        public GraphicsFormat graphicsFormat;
        public GraphicsFormat depthStencilFormat;
        public RenderTextureDescriptor descriptor
        {
            get { return new RenderTextureDescriptor { graphicsFormat = graphicsFormat, depthStencilFormat = depthStencilFormat }; }
        }
        public bool IsCreated() { return false; }
        public void Release() { }
        public bool Create() { return true; }
    }
}

namespace UnityEngine.UI
{
    public class LayoutGroup : Component { }

    public struct Navigation
    {
        public enum Mode { None = 0, Horizontal = 1, Vertical = 2, Automatic = 3, Explicit = 4 }
        public Mode mode;
        public Selectable selectOnUp;
        public Selectable selectOnDown;
        public Selectable selectOnLeft;
        public Selectable selectOnRight;
    }

    public class Image : Component { public Material material; }

    public class Graphic : Component
    {
        public int Dirtied;
        public void SetVerticesDirty() { Dirtied++; }
    }

    public class RawImage : Graphic { public Texture texture; }

    public class Selectable : Component
    {
        public Navigation navigation;
        public Image image;
        public bool SelectedDirectly;
        public void Select() { SelectedDirectly = true; }
    }

    public class Button : Selectable { }
}

namespace PugTool.Unity.Singleton
{
    public class SingletonPrefab<T> where T : class, new()
    {
        public static T Instance = new T();
    }
}

public enum GraphicQuality { High = 0, Medium = 1, Low = 2 }

public static class DataSaver
{
    public static GraphicQuality SavedQuality = GraphicQuality.High;

    // Mirrors Assembly-CSharp DataSaver.GetGraphicQuality() with VitaQuality's IL hook prepended.
    public static GraphicQuality GetGraphicQuality()
    {
        int ov = VitaQuality.OverrideGraphicQuality();
        if (ov >= 0) return (GraphicQuality)ov;
        return SavedQuality;
    }

    // Mirrors Assembly-CSharp DataSaver.GetRenderScale().
    public static float GetRenderScale()
    {
        GraphicQuality q = GetGraphicQuality();
        if (q == GraphicQuality.Medium) return 0.5f;
        if (q == GraphicQuality.Low) return 0.25f;
        return 1.0f;
    }
}

public class RenderTextureResizeWithScreen : MonoBehaviour
{
    public RenderTexture rt;
    public bool ignoreGraphicQuality;
    public bool switchOnly;
    public void ApplySizeNow() { }
}

public class MenuCore
{
    public static MenuCore Instance = new MenuCore();
    public Selectable Selected;
    public void SetSelect(Selectable s) { Selected = s; }
}

public class SettingPaperBase : MonoBehaviour { }

public class ApplicationCore
{
    public void LoadLevel(string scene) { }
}

static class VitaQualityUnitDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static Button MakeRow(string name, Transform parent, float y)
    {
        var go = new GameObject(name);
        var rt = (RectTransform)go.transform;
        rt.parent = parent;
        rt.anchoredPosition = new Vector2(0f, y);
        var btn = go.AddComponent<Button>();
        btn.image = go.AddComponent<Image>();
        return btn;
    }

    static RenderTextureResizeWithScreen MakeResizer(RenderTexture rt, bool ignoreQuality, bool switchOnly)
    {
        var r = new GameObject("Resizer").AddComponent<RenderTextureResizeWithScreen>();
        r.rt = rt;
        r.ignoreGraphicQuality = ignoreQuality;
        r.switchOnly = switchOnly;
        return r;
    }

    static int Main(string[] args)
    {
        string mode = args.Length > 0 ? args[0] : "vita-default";

        // Render textures as in Rubinite's data: CharacterMask shown by a RawImage (the kill silhouette), AimingMask a
        // mask nothing shows, both with switchOnly + ignoreGraphicQuality resizers (quality applies off the Switch), and
        // a shown one whose resizer ignores the quality everywhere.
        var characterMask = new RenderTexture { name = "CharacterMask" };
        var aimingMask = new RenderTexture { name = "AimingMask" };
        var shownNoQuality = new RenderTexture { name = "ShownNoQuality" };
        var rowImage = new GameObject("RowImage").AddComponent<RawImage>();
        rowImage.texture = characterMask;
        var otherImage = new GameObject("Other").AddComponent<RawImage>();
        otherImage.texture = shownNoQuality;
        Resources.All.Add(rowImage);
        Resources.All.Add(otherImage);
        var characterResizer = MakeResizer(characterMask, true, true);
        var aimingResizer = MakeResizer(aimingMask, true, true);
        var noQualityResizer = MakeResizer(shownNoQuality, true, false);

        // Canvases: a root overlay one holding a Graphic, a world-space one, a nested one, an already pixel-perfect one.
        var overlay = new GameObject("SavingDisplay").AddComponent<Canvas>();
        overlay.renderMode = RenderMode.ScreenSpaceOverlay;
        var icon = new GameObject("Icon").AddComponent<Graphic>();
        overlay.children.Add(icon);
        var world = new GameObject("World").AddComponent<Canvas>();
        world.renderMode = RenderMode.WorldSpace;
        var nested = new GameObject("Nested").AddComponent<Canvas>();
        nested.isRootCanvas = false;
        var already = new GameObject("Already").AddComponent<Canvas>();
        already.pixelPerfect = true;
        var alreadyIcon = new GameObject("AlreadyIcon").AddComponent<Graphic>();
        already.children.Add(alreadyIcon);
        Resources.All.Add(overlay);
        Resources.All.Add(world);
        Resources.All.Add(nested);
        Resources.All.Add(already);

        // Pure helper matrix checks (target-independent).
        Assert(VitaQuality.ResolveDefaultGraphicQuality(true) == 2, "Vita default quality must be Low (2)");
        Assert(VitaQuality.ResolveDefaultGraphicQuality(false) == 0, "PC default quality must be High (0)");
        Assert(VitaQuality.ResolveQualityOverride(true, null) == 2, "Vita with no env must force Low (2)");
        Assert(VitaQuality.ResolveQualityOverride(true, "") == 2, "Vita with empty env must force Low (2)");
        Assert(VitaQuality.ResolveQualityOverride(true, "high") == 0, "Vita env=high must allow A/B override");
        Assert(VitaQuality.ResolveQualityOverride(true, "0") == 0, "Vita env=0 must allow A/B override");
        Assert(VitaQuality.ResolveQualityOverride(true, "medium") == 1, "Vita env=medium must allow A/B override");
        Assert(VitaQuality.ResolveQualityOverride(true, "low") == 2, "Vita env=low -> 2");
        Assert(VitaQuality.ResolveQualityOverride(true, "save") == -1, "Vita env=save -> -1");
        Assert(VitaQuality.ResolveQualityOverride(false, null) == -1, "PC with no env must read save (-1)");
        Assert(VitaQuality.ResolveQualityOverride(false, "low") == 2, "PC env=low -> 2");
        Assert(VitaQuality.ResolveSliceScale(true, null) == 1f, "slice texture full size by default (Vita)");
        Assert(VitaQuality.ResolveSliceScale(false, null) == 1f, "slice texture full size by default (PC)");
        Assert(VitaQuality.ResolveSliceScale(true, "0.75") == 0.75f, "slice texture scale 0.75");
        Assert(VitaQuality.ResolveSliceScale(true, "0.1") == 1f, "slice texture scale below 0.25 ignored");
        Assert(VitaQuality.ResolveSliceScale(true, "2") == 1f, "slice texture scale above 1 ignored");
        Assert(VitaQuality.ResolveHidePcSettings(true, null), "Vita hides PC settings + GraphicQuality by default");
        Assert(!VitaQuality.ResolveHidePcSettings(true, "1"), "Vita env PC_SETTINGS=1 shows rows");
        Assert(!VitaQuality.ResolveHidePcSettings(false, null), "PC shows all settings rows by default");
        Assert(VitaQuality.ResolveHidePcSettings(false, "0"), "PC env PC_SETTINGS=0 hides rows");

        // Build a synthetic GraphSettingPaper matching the game's 5 rows + SettingMenu.defaultButton.
        var root = new GameObject("GraphSettingPaper").transform;
        Button fullScreen = MakeRow("FullScreen", root, 200f);
        Button resolution = MakeRow("Resolution", root, 100f);
        Button frameRate = MakeRow("FrameRate", root, 0f);
        Button quality = MakeRow("GraphicQuality", root, -100f);
        Button talismans = MakeRow("ShowTalismanIcon", root, -200f);
        Button defaultBtn = MakeRow("DefaultButton", new GameObject("SettingMenu").transform, -350f);

        fullScreen.navigation = new Navigation { mode = Navigation.Mode.Explicit, selectOnUp = null, selectOnDown = resolution };
        resolution.navigation = new Navigation { mode = Navigation.Mode.Explicit, selectOnUp = fullScreen, selectOnDown = frameRate };
        frameRate.navigation = new Navigation { mode = Navigation.Mode.Explicit, selectOnUp = resolution, selectOnDown = quality };
        quality.navigation = new Navigation { mode = Navigation.Mode.Explicit, selectOnUp = frameRate, selectOnDown = talismans };
        talismans.navigation = new Navigation { mode = Navigation.Mode.Explicit, selectOnUp = quality, selectOnDown = defaultBtn };

        var selectMat = new Material { name = "SelectMat" };
        // Simulate GraphSettingPaper.Enter() before VitaQuality.GraphicsPage runs.
        fullScreen.image.material = selectMat;
        quality.image.material = selectMat;
        MenuCore.Instance.SetSelect(fullScreen);

        // Simulate an existing save with GraphicQuality = High (0).
        DataSaver.SavedQuality = GraphicQuality.High;

        if (mode == "vita-default")
        {
            Assert(VitaQuality.DefaultGraphicQuality() == 2, "Vita DefaultGraphicQuality == Low");
            Assert(VitaQuality.OverrideGraphicQuality() == 2, "Vita OverrideGraphicQuality == Low");
            Assert(DataSaver.GetGraphicQuality() == GraphicQuality.Low, "Vita GetGraphicQuality forces Low even when save is High");
            Assert(DataSaver.GetRenderScale() == 0.25f, "Vita GetRenderScale forces 0.25f even when save is High");
            Assert(DataSaver.SavedQuality == GraphicQuality.High, "Vita read path must not mutate saved quality");
            Assert(VitaQuality.VSyncOnly(), "Vita forces VSync");

            // Low (0.25): the shown CharacterMask keeps 0.5 of the screen (ApplySize multiplies 2 by 0.25), the mask
            // nothing shows follows the quality, and a shown resizer that ignores the quality keeps >= 0.5 on its own.
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 2f, "shown CharacterMask -> 0.5x screen on Low");
            Assert(VitaQuality.MaskScale(1f, aimingMask, aimingResizer) == 1f, "AimingMask follows Low (0.25x screen)");
            Assert(VitaQuality.MaskScale(1f, shownNoQuality, noQualityResizer) == 1f, "shown, quality ignored: full scale kept");
            Assert(VitaQuality.MaskScale(0.25f, shownNoQuality, noQualityResizer) == 0.5f, "shown, quality ignored: >= 0.5x");
            Assert(VitaQuality.MaskScale(1f, characterMask, null) == 2f, "no resizer: the quality is taken to apply");

            // A scene load makes the root screen-space canvases pixel-perfect and rebuilds their graphics once.
            UnityEngine.SceneManagement.SceneManager.LoadScene("Prologue");
            Assert(overlay.pixelPerfect, "Vita: overlay canvas pixel-perfect");
            Assert(icon.Dirtied == 1, "Vita: the overlay canvas's graphics are rebuilt");
            Assert(!world.pixelPerfect, "Vita: world-space canvas untouched");
            Assert(!nested.pixelPerfect, "Vita: nested canvas untouched (it takes its root's)");
            Assert(alreadyIcon.Dirtied == 0, "Vita: an already pixel-perfect canvas isn't rebuilt");
            UnityEngine.SceneManagement.SceneManager.LoadScene("TutorialLevel");
            Assert(icon.Dirtied == 1, "Vita: a canvas is snapped once");

            VitaQuality.GraphicsPage(fullScreen, resolution, frameRate, quality, talismans, selectMat);
            Assert(!fullScreen.gameObject.activeSelf, "Vita hides fullScreen row");
            Assert(!resolution.gameObject.activeSelf, "Vita hides resolution row");
            Assert(!frameRate.gameObject.activeSelf, "Vita hides frameRate row");
            Assert(!quality.gameObject.activeSelf, "Vita hides graphicQuality row");
            Assert(talismans.gameObject.activeSelf, "Vita keeps talismans row visible");
            Assert(((RectTransform)talismans.transform).anchoredPosition == new Vector2(0f, 200f),
                "Vita moves talismans into first row slot");
            Assert(talismans.navigation.mode == Navigation.Mode.Explicit, "talismans navigation stays Explicit");
            Assert(talismans.navigation.selectOnUp == null, "talismans selectOnUp is null");
            Assert(talismans.navigation.selectOnDown == defaultBtn, "talismans selectOnDown preserves defaultButton");
            Assert(fullScreen.image.material == null, "fullScreen selectMat cleared");
            Assert(quality.image.material == null, "quality selectMat cleared");
            Assert(talismans.image.material == selectMat, "talismans receives selectMat");
            Assert(MenuCore.Instance.Selected == talismans, "MenuCore selects talismans");

            // Re-opening GraphSettingPaper must be idempotent and also null selectOnDown if it pointed at a hidden row.
            talismans.navigation = new Navigation { mode = Navigation.Mode.Explicit, selectOnUp = quality, selectOnDown = fullScreen };
            MenuCore.Instance.SetSelect(fullScreen);
            VitaQuality.GraphicsPage(fullScreen, resolution, frameRate, quality, talismans, selectMat);
            Assert(((RectTransform)talismans.transform).anchoredPosition == new Vector2(0f, 200f),
                "Re-open keeps talismans at original first row slot");
            Assert(talismans.navigation.selectOnUp == null, "Re-open keeps selectOnUp null");
            Assert(talismans.navigation.selectOnDown == null, "Hidden selectOnDown target is cleared to null");
            Assert(MenuCore.Instance.Selected == talismans, "Re-open selects talismans");
        }
        else if (mode == "vita-high")
        {
            Assert(VitaQuality.OverrideGraphicQuality() == 0, "RUBINITE_GRAPHIC_QUALITY=high overrides Vita to High");
            Assert(DataSaver.GetGraphicQuality() == GraphicQuality.High, "GetGraphicQuality == High under A/B override");
            Assert(DataSaver.GetRenderScale() == 1.0f, "GetRenderScale == 1.0f under High override");
            // High: RT_HALF already puts the CharacterMask at 0.5x, which a shown texture keeps.
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 0.5f, "High: CharacterMask at 0.5x (RT_HALF)");
        }
        else if (mode == "vita-medium")
        {
            Assert(VitaQuality.OverrideGraphicQuality() == 1, "RADICAL_GAME_GRAPHIC_QUALITY=medium overrides Vita to Medium");
            Assert(DataSaver.GetGraphicQuality() == GraphicQuality.Medium, "GetGraphicQuality == Medium");
            Assert(DataSaver.GetRenderScale() == 0.5f, "GetRenderScale == 0.5f");
        }
        else if (mode == "vita-shown-off")
        {
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 1f, "RUBINITE_RT_SHOWN=0: CharacterMask follows Low");
            UnityEngine.SceneManagement.SceneManager.LoadScene("Prologue");
            Assert(!overlay.pixelPerfect, "RUBINITE_UI_PIXEL_SNAP=0 leaves canvases alone");
        }
        else if (mode == "pc-default")
        {
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 1f, "PC leaves the shown mask's scale alone");
            UnityEngine.SceneManagement.SceneManager.LoadScene("Prologue");
            Assert(!overlay.pixelPerfect, "PC leaves canvases as the scene has them");
            Assert(icon.Dirtied == 0, "PC rebuilds nothing");
            Assert(VitaQuality.DefaultGraphicQuality() == 0, "PC DefaultGraphicQuality == High");
            Assert(VitaQuality.OverrideGraphicQuality() == -1, "PC OverrideGraphicQuality == -1 (use save)");
            Assert(DataSaver.GetGraphicQuality() == GraphicQuality.High, "PC reads saved High");
            Assert(DataSaver.GetRenderScale() == 1.0f, "PC GetRenderScale == 1.0f for saved High");
            DataSaver.SavedQuality = GraphicQuality.Medium;
            Assert(DataSaver.GetGraphicQuality() == GraphicQuality.Medium, "PC reads saved Medium");
            Assert(DataSaver.GetRenderScale() == 0.5f, "PC GetRenderScale == 0.5f for saved Medium");
            Assert(!VitaQuality.VSyncOnly(), "PC does not force VSync");

            VitaQuality.GraphicsPage(fullScreen, resolution, frameRate, quality, talismans, selectMat);
            Assert(fullScreen.gameObject.activeSelf, "PC keeps fullScreen visible");
            Assert(resolution.gameObject.activeSelf, "PC keeps resolution visible");
            Assert(frameRate.gameObject.activeSelf, "PC keeps frameRate visible");
            Assert(quality.gameObject.activeSelf, "PC keeps graphicQuality visible");
            Assert(talismans.gameObject.activeSelf, "PC keeps talismans visible");
            Assert(((RectTransform)talismans.transform).anchoredPosition == new Vector2(0f, -200f),
                "PC leaves talismans position untouched");
            Assert(talismans.navigation.selectOnUp == quality, "PC leaves talismans selectOnUp untouched");
            Assert(talismans.navigation.selectOnDown == defaultBtn, "PC leaves talismans selectOnDown untouched");
            Assert(fullScreen.image.material == selectMat, "PC leaves fullScreen selectMat untouched");
            Assert(MenuCore.Instance.Selected == fullScreen, "PC leaves fullScreen selected");
        }
        else
        {
            throw new Exception("Unknown mode: " + mode);
        }

        Console.WriteLine("VITA_QUALITY_UNIT_OK:" + mode);
        return 0;
    }
}
"""


def find_csc():
    for p in CSC_PATHS:
        if p.is_file():
            return p
    found = shutil.which("csc")
    return Path(found) if found else None


class VitaQualityTest(unittest.TestCase):
    def test_vita_forces_low_hides_row_and_pc_unchanged(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            driver_cs = tmp_path / "VitaQualityUnitDriver.cs"
            driver_exe = tmp_path / "VitaQualityUnitDriver.exe"
            driver_cs.write_text(STUBS_AND_DRIVER_CS, encoding="utf-8")

            cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/optimize+",
                "/warnaserror+",
                f"/out:{driver_exe}",
                str(REPO / "recovered" / "compat" / "VitaQuality.cs"),
                str(driver_cs),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")

            cases = [
                ("vita-default", {"TEST_RADICAL_TARGET": "vita"}),
                ("vita-high", {"TEST_RADICAL_TARGET": "vita", "RUBINITE_GRAPHIC_QUALITY": "high"}),
                ("vita-medium", {"TEST_RADICAL_TARGET": "vita", "RADICAL_GAME_GRAPHIC_QUALITY": "medium"}),
                ("vita-shown-off", {"TEST_RADICAL_TARGET": "vita", "RUBINITE_RT_SHOWN": "0", "RUBINITE_UI_PIXEL_SNAP": "0"}),
                ("pc-default", {"TEST_RADICAL_TARGET": "pc"}),
            ]
            for mode, extra_env in cases:
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.startswith("RUBINITE_") and not k.startswith("RADICAL_GAME_")
                }
                env.update(extra_env)
                run = subprocess.run([str(driver_exe), mode], capture_output=True, text=True, env=env)
                self.assertEqual(run.returncode, 0, f"mode={mode} failed:\n{run.stdout}\n{run.stderr}")
                self.assertIn(f"VITA_QUALITY_UNIT_OK:{mode}", run.stdout)


if __name__ == "__main__":
    unittest.main()
