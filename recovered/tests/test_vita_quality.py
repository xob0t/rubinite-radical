"""Unit tests for RubCompat.VitaQuality: Vita forces Low regardless of save and hides the
graphicQuality row (leaving only Talismans laid out & navigable), RUBINITE_GRAPHIC_QUALITY
overrides work for A/B, a render texture a RawImage shows stays at >= 1.0x the screen on Vita
and is released on scene load when inactive (RUBINITE_RT_SHOWN), screen-space canvases become
pixel-perfect on Vita (RUBINITE_UI_PIXEL_SNAP), and PC stays completely unchanged.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

STUBS_AND_DRIVER_CS = r"""
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Experimental.Rendering;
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

    public struct Color
    {
        public float r, g, b, a;
        public Color(float r, float g, float b, float a) { this.r = r; this.g = g; this.b = b; this.a = a; }
        public static Color clear { get { return new Color(0f, 0f, 0f, 0f); } }
    }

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
        public bool enabled = true;
        public bool isActiveAndEnabled { get { return enabled && gameObject != null && gameObject.activeSelf; } }
    }

    public class Camera : Behaviour
    {
        public RenderTexture targetTexture;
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
        public static int FindCalls;
        public static T[] FindObjectsOfTypeAll<T>() where T : Object
        {
            FindCalls++;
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
        public bool Created;
        public int ReleaseCount;
        public RenderTextureDescriptor descriptor
        {
            get { return new RenderTextureDescriptor { graphicsFormat = graphicsFormat, depthStencilFormat = depthStencilFormat }; }
        }
        public bool IsCreated() { return Created; }
        public void Release() { Created = false; ReleaseCount++; }
        public bool Create() { Created = true; return true; }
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
        public bool enabled = true;
        public bool isActiveAndEnabled { get { return enabled && gameObject != null && gameObject.activeSelf; } }
        public Color color = new Color(1f, 1f, 1f, 1f);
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
        // mask nothing shows, both with switchOnly + ignoreGraphicQuality resizers (quality applies off the Switch),
        // SliceScreenLightMaskTexture (HalfMaskNames with ignoreGraphicQuality=true, switchOnly=false),
        // SliceScreenTexture (crisp screen slice, NOT in HalfMaskNames, ignoreGraphicQuality=true, switchOnly=false),
        // LightingMap (HalfMaskNames with ignoreGraphicQuality=false, switchOnly=false),
        // and a shown one whose resizer ignores the quality everywhere.
        var characterMask = new RenderTexture { name = "CharacterMask", width = 960, height = 544, graphicsFormat = GraphicsFormat.R8G8B8A8_UNorm, depthStencilFormat = GraphicsFormat.D24_UNorm_S8_UInt };
        var aimingMask = new RenderTexture { name = "AimingMask", width = 240, height = 136, graphicsFormat = GraphicsFormat.R8G8B8A8_UNorm, depthStencilFormat = GraphicsFormat.D24_UNorm_S8_UInt };
        var lightingMap = new RenderTexture { name = "LightingMap", width = 240, height = 136, graphicsFormat = GraphicsFormat.R8G8B8A8_UNorm, depthStencilFormat = GraphicsFormat.D24_UNorm_S8_UInt };
        var sliceLightMask = new RenderTexture { name = "SliceScreenLightMaskTexture", width = 480, height = 272, graphicsFormat = GraphicsFormat.R16G16B16A16_SFloat, depthStencilFormat = GraphicsFormat.D32_SFloat_S8_UInt };
        var sliceScreen = new RenderTexture { name = "SliceScreenTexture", width = 960, height = 544, graphicsFormat = GraphicsFormat.R16G16B16A16_SFloat, depthStencilFormat = GraphicsFormat.D32_SFloat_S8_UInt };
        var shownNoQuality = new RenderTexture { name = "ShownNoQuality", width = 960, height = 544, graphicsFormat = GraphicsFormat.R8G8B8A8_UNorm, depthStencilFormat = GraphicsFormat.D24_UNorm_S8_UInt };
        Resources.All.Add(characterMask);
        Resources.All.Add(aimingMask);
        Resources.All.Add(lightingMap);
        Resources.All.Add(sliceLightMask);
        Resources.All.Add(sliceScreen);
        Resources.All.Add(shownNoQuality);
        var rowImage = new GameObject("RowImage").AddComponent<RawImage>();
        rowImage.texture = characterMask;
        rowImage.color = new Color(1f, 1f, 1f, 0f);
        var otherImage = new GameObject("Other").AddComponent<RawImage>();
        otherImage.texture = shownNoQuality;
        otherImage.color = new Color(1f, 1f, 1f, 0f);
        var characterCam = new GameObject("CharacterMaskCamera").AddComponent<Camera>();
        characterCam.targetTexture = characterMask;
        characterCam.gameObject.SetActive(false);
        Resources.All.Add(rowImage);
        Resources.All.Add(otherImage);
        Resources.All.Add(characterCam);
        var characterResizer = MakeResizer(characterMask, true, true);
        var aimingResizer = MakeResizer(aimingMask, true, true);
        var lightingResizer = MakeResizer(lightingMap, false, false);
        var sliceLightResizer = MakeResizer(sliceLightMask, true, false);
        var sliceScreenResizer = MakeResizer(sliceScreen, true, false);
        var noQualityResizer = MakeResizer(shownNoQuality, true, false);
        Resources.All.Add(characterResizer);
        Resources.All.Add(aimingResizer);
        Resources.All.Add(lightingResizer);
        Resources.All.Add(sliceLightResizer);
        Resources.All.Add(sliceScreenResizer);
        Resources.All.Add(noQualityResizer);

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

            // Low (0.25): the shown CharacterMask keeps 1.0 of the screen (ApplySize multiplies 4 by 0.25 -> 960x544),
            // the masks nothing shows follow Low (0.25x -> 240x136), SliceScreenLightMaskTexture (HalfMaskNames with
            // ignoreGraphicQuality=true) is capped at 0.5x (480x272), SliceScreenTexture (not HalfMaskNames) stays 1.0x
            // (960x544), and a shown resizer that ignores the quality keeps >= 1.0 on its own.
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 4f, "shown CharacterMask -> 1.0x screen on Low");
            Assert(VitaQuality.MaskScale(1f, aimingMask, aimingResizer) == 1f, "AimingMask follows Low (0.25x screen)");
            Assert(VitaQuality.MaskScale(1f, lightingMap, lightingResizer) == 1f, "LightingMap follows Low (0.25x screen)");
            Assert(VitaQuality.MaskScale(1f, sliceLightMask, sliceLightResizer) == 0.5f, "SliceScreenLightMaskTexture (ignoreGQ) capped at 0.5x on Low");
            Assert(VitaQuality.MaskScale(1f, sliceScreen, sliceScreenResizer) == 1f, "SliceScreenTexture stays 1.0x on Low");
            Assert(VitaQuality.MaskScale(1f, shownNoQuality, noQualityResizer) == 1f, "shown, quality ignored: full scale kept");
            Assert(VitaQuality.MaskScale(0.25f, shownNoQuality, noQualityResizer) == 1f, "shown, quality ignored: >= 1.0x");
            Assert(VitaQuality.MaskScale(1f, characterMask, null) == 4f, "no resizer: the quality is taken to apply");

            // Inactive shown RT (CharacterMask after boss defeat) is released on scene load, while non-shown masks stay.
            characterMask.Create();
            aimingMask.Create();
            // Empty 0-GO SceneTransition must skip OnSceneLoaded completely (zero FindObjectsOfTypeAll scans,
            // no canvas snapping, no RT release) while real scenes still process normally right after.
            int stFinds = Resources.FindCalls;
            UnityEngine.SceneManagement.SceneManager.LoadScene("SceneTransition");
            Assert(Resources.FindCalls == stFinds, "Vita: SceneTransition skips all FindObjectsOfTypeAll scans");
            Assert(!overlay.pixelPerfect && icon.Dirtied == 0, "Vita: SceneTransition leaves canvases untouched");
            Assert(characterMask.IsCreated() && characterMask.ReleaseCount == 0,
                "Vita: SceneTransition skips ReleaseInactiveShownRts");
            // A scene load makes the root screen-space canvases pixel-perfect, rebuilds their graphics once,
            // and releases inactive created shown RTs.
            UnityEngine.SceneManagement.SceneManager.LoadScene("Prologue");
            Assert(!characterMask.IsCreated() && characterMask.ReleaseCount == 1,
                "Vita: inactive created CharacterMask released on scene load");
            Assert(aimingMask.IsCreated() && aimingMask.ReleaseCount == 0,
                "Vita: non-shown AimingMask not released on scene load");
            Assert(overlay.pixelPerfect, "Vita: overlay canvas pixel-perfect");
            // Resizer-owned RTs (SliceScreenTexture, SliceScreenLightMaskTexture) MUST still get Vita format
            // downgrades (R16G16B16A16_SFloat -> R8G8B8A8_UNorm, D32_SFloat_S8_UInt -> D24_UNorm_S8_UInt)
            // while preserving their resizer-managed width/height untouched.
            Assert(sliceScreen.graphicsFormat == GraphicsFormat.R8G8B8A8_UNorm,
                "Vita: resizer-owned SliceScreenTexture color format downgraded to R8G8B8A8_UNorm");
            Assert(sliceScreen.depthStencilFormat == GraphicsFormat.D24_UNorm_S8_UInt,
                "Vita: resizer-owned SliceScreenTexture depth format downgraded to D24_UNorm_S8_UInt");
            Assert(sliceScreen.width == 960 && sliceScreen.height == 544,
                "Vita: resizer-owned SliceScreenTexture dimensions left to resizer");
            Assert(sliceLightMask.graphicsFormat == GraphicsFormat.R8G8B8A8_UNorm,
                "Vita: resizer-owned SliceScreenLightMaskTexture color format downgraded to R8G8B8A8_UNorm");
            Assert(sliceLightMask.depthStencilFormat == GraphicsFormat.D24_UNorm_S8_UInt,
                "Vita: resizer-owned SliceScreenLightMaskTexture depth format downgraded to D24_UNorm_S8_UInt");
            Assert(sliceLightMask.width == 480 && sliceLightMask.height == 272,
                "Vita: resizer-owned SliceScreenLightMaskTexture dimensions left to resizer");
            Assert(icon.Dirtied == 1, "Vita: the overlay canvas's graphics are rebuilt");
            Assert(!world.pixelPerfect, "Vita: world-space canvas untouched");
            Assert(!nested.pixelPerfect, "Vita: nested canvas untouched (it takes its root's)");
            Assert(alreadyIcon.Dirtied == 0, "Vita: an already pixel-perfect canvas isn't rebuilt");

            // Active camera targeting CharacterMask prevents release on scene load.
            characterMask.Create();
            characterCam.gameObject.SetActive(true);
            UnityEngine.SceneManagement.SceneManager.LoadScene("TutorialLevel");
            Assert(characterMask.IsCreated() && characterMask.ReleaseCount == 1,
                "Vita: CharacterMask not released while an active camera targets it");
            Assert(icon.Dirtied == 1, "Vita: a canvas is snapped once");

            // Visible active RawImage showing CharacterMask also prevents release on scene load.
            characterCam.gameObject.SetActive(false);
            rowImage.color = new Color(1f, 1f, 1f, 1f);
            UnityEngine.SceneManagement.SceneManager.LoadScene("BeastLevel");
            Assert(characterMask.IsCreated() && characterMask.ReleaseCount == 1,
                "Vita: CharacterMask not released while a visible RawImage displays it");

            // Once camera is inactive and RawImage is transparent again, next scene load releases it cleanly.
            rowImage.color = new Color(1f, 1f, 1f, 0f);
            UnityEngine.SceneManagement.SceneManager.LoadScene("GhostLevel");
            Assert(!characterMask.IsCreated() && characterMask.ReleaseCount == 2,
                "Vita: CharacterMask released once camera inactive and RawImage transparent");

            // OnGameWinReset() also releases inactive CharacterMask immediately (e.g. GameWinEffect.Reset in Start()).
            characterMask.Create();
            VitaQuality.OnGameWinReset();
            Assert(!characterMask.IsCreated() && characterMask.ReleaseCount == 3,
                "Vita: OnGameWinReset releases inactive CharacterMask");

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
            // High + RT_HALF=1: CharacterMask is not in HalfMaskNames and ShownMinScale is 1.0x -> 1.0x screen;
            // non-shown masks (AimingMask, SliceScreenLightMaskTexture) are halved to 0.5x by RT_HALF;
            // SliceScreenTexture stays 1.0x.
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 1f, "High: CharacterMask stays 1.0x (not halved by RT_HALF)");
            Assert(VitaQuality.MaskScale(1f, aimingMask, aimingResizer) == 0.5f, "High: AimingMask stays 0.5x (RT_HALF)");
            Assert(VitaQuality.MaskScale(1f, sliceLightMask, sliceLightResizer) == 0.5f, "High: SliceScreenLightMaskTexture capped at 0.5x");
            Assert(VitaQuality.MaskScale(1f, sliceScreen, sliceScreenResizer) == 1f, "High: SliceScreenTexture stays 1.0x");
        }
        else if (mode == "vita-high-shown-off")
        {
            // High + RT_HALF=1 + RT_SHOWN=0: CharacterMask is still not halved (removed from HalfMaskNames); AimingMask is halved.
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 1f, "High + RT_SHOWN=0: CharacterMask stays 1.0x");
            Assert(VitaQuality.MaskScale(1f, aimingMask, aimingResizer) == 0.5f, "High + RT_SHOWN=0: AimingMask stays 0.5x");
        }
        else if (mode == "vita-medium")
        {
            Assert(VitaQuality.OverrideGraphicQuality() == 1, "RADICAL_GAME_GRAPHIC_QUALITY=medium overrides Vita to Medium");
            Assert(DataSaver.GetGraphicQuality() == GraphicQuality.Medium, "GetGraphicQuality == Medium");
            Assert(DataSaver.GetRenderScale() == 0.5f, "GetRenderScale == 0.5f");
            // Medium (0.5): shown CharacterMask keeps 1.0x screen (ApplySize multiplies 2 by 0.5 -> 960x544);
            // non-shown AimingMask follows Medium (1 * 0.5 = 0.5x); SliceScreenLightMaskTexture (ignoreGQ) is capped at 0.5x;
            // SliceScreenTexture stays 1.0x.
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 2f, "Medium: shown CharacterMask -> 1.0x screen");
            Assert(VitaQuality.MaskScale(1f, aimingMask, aimingResizer) == 1f, "Medium: AimingMask follows Medium (0.5x screen)");
            Assert(VitaQuality.MaskScale(1f, sliceLightMask, sliceLightResizer) == 0.5f, "Medium: SliceScreenLightMaskTexture (ignoreGQ) capped at 0.5x");
            Assert(VitaQuality.MaskScale(1f, sliceScreen, sliceScreenResizer) == 1f, "Medium: SliceScreenTexture stays 1.0x");
        }
        else if (mode == "vita-shown-off")
        {
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 1f, "RUBINITE_RT_SHOWN=0: CharacterMask follows Low");
            characterMask.Create();
            UnityEngine.SceneManagement.SceneManager.LoadScene("Prologue");
            VitaQuality.OnGameWinReset();
            Assert(characterMask.IsCreated() && characterMask.ReleaseCount == 0, "RUBINITE_RT_SHOWN=0 does not release CharacterMask");
            Assert(!overlay.pixelPerfect, "RUBINITE_UI_PIXEL_SNAP=0 leaves canvases alone");
        }
        else if (mode == "pc-default")
        {
            Assert(VitaQuality.MaskScale(1f, characterMask, characterResizer) == 1f, "PC leaves the shown mask's scale alone");
            Assert(VitaQuality.MaskScale(1f, sliceLightMask, sliceLightResizer) == 1f, "PC leaves SliceScreenLightMaskTexture scale alone");
            Assert(VitaQuality.MaskScale(1f, sliceScreen, sliceScreenResizer) == 1f, "PC leaves SliceScreenTexture scale alone");
            characterMask.Create();
            UnityEngine.SceneManagement.SceneManager.LoadScene("Prologue");
            VitaQuality.OnGameWinReset();
            Assert(characterMask.IsCreated() && characterMask.ReleaseCount == 0, "PC does not release CharacterMask");
            Assert(!overlay.pixelPerfect, "PC leaves canvases as the scene has them");
            Assert(sliceScreen.graphicsFormat == GraphicsFormat.R16G16B16A16_SFloat,
                "PC keeps resizer-owned SliceScreenTexture HDR color format");
            Assert(sliceScreen.depthStencilFormat == GraphicsFormat.D32_SFloat_S8_UInt,
                "PC keeps resizer-owned SliceScreenTexture D32S8 depth format");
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
                str(REPO / "recovered" / "compat" / "VitaEnv.cs"),
                str(REPO / "recovered" / "compat" / "VitaAbHarness.cs"),
                str(REPO / "recovered" / "compat" / "VitaQuality.cs"),
                str(driver_cs),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")

            cases = [
                ("vita-default", {"TEST_RADICAL_TARGET": "vita"}),
                ("vita-high", {"TEST_RADICAL_TARGET": "vita", "RUBINITE_GRAPHIC_QUALITY": "high"}),
                ("vita-high-shown-off", {"TEST_RADICAL_TARGET": "vita", "RUBINITE_GRAPHIC_QUALITY": "high", "RUBINITE_RT_SHOWN": "0"}),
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
