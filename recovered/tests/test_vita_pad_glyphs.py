"""Unit tests for RubCompat.VitaPadGlyphs:
- On PC (Pad.NativeDevice() == false), Resolve() returns null for all handles, no atlas is built,
  and ApplyImageLayout() returns false without modifying RectTransform sizeDelta or pivot.
- On Vita (Pad.NativeDevice() == true), Resolve() returns 4-frame supersampled (80 PPU) sprites
  for all 8 Vita glyphs (Triangle, Circle, Cross, Square, L, R, START, SELECT) across all handle
  aliases, packed into a single 256x128 (128 KiB) RGBA32 bilinear clamped Texture2D with non-
  overlapping rects and transparent outer borders (zero bleed / zero white haloing).
- ApplyImageLayout() scales Vita glyph UI.Image sizeDelta to logical 40-PPU dimensions and preserves
  normalized (0.5, 0.5) pivot, while leaving non-Vita sprites (40 PPU or 32 PPU) untouched.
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
using UnityEngine.UI;
using RubCompat;

public class ControlIconData
{
    public Sprite[] sprite;
}

namespace RubCompat
{
    public static class Pad
    {
        public static bool ForceNative = false;
        public static bool NativeDevice() { return ForceNative; }
    }
}

namespace UnityEngine
{
    [Flags]
    public enum HideFlags { None = 0, HideAndDontSave = 61 }
    public enum TextureFormat { RGBA32 = 4 }
    public enum FilterMode { Point = 0, Bilinear = 1, Trilinear = 2 }
    public enum TextureWrapMode { Repeat = 0, Clamp = 1 }

    public class Object
    {
        public string name;
        public HideFlags hideFlags;
    }

    public struct Vector2
    {
        public float x, y;
        public Vector2(float x, float y) { this.x = x; this.y = y; }
    }

    public struct Rect
    {
        public float x, y, width, height;
        public Rect(float x, float y, float w, float h) { this.x = x; this.y = y; this.width = w; this.height = h; }
        public Vector2 size { get { return new Vector2(width, height); } }
    }

    public struct Color32
    {
        public byte r, g, b, a;
        public Color32(byte r, byte g, byte b, byte a) { this.r = r; this.g = g; this.b = b; this.a = a; }
    }

    public static class Mathf
    {
        public static float Abs(float f) { return Math.Abs(f); }
        public static float Sqrt(float f) { return (float)Math.Sqrt(f); }
    }

    public class Texture2D : Object
    {
        public static int CreatedCount;
        public int width, height;
        public TextureFormat format;
        public bool mipChain;
        public FilterMode filterMode;
        public TextureWrapMode wrapMode;
        public int anisoLevel;
        public Color32[] pixels;
        public bool applied, appliedMips, madeNonReadable;

        public Texture2D(int w, int h, TextureFormat fmt, bool mipChain)
        {
            CreatedCount++;
            width = w; height = h; format = fmt; this.mipChain = mipChain;
        }
        public void SetPixels32(Color32[] px) { pixels = px; }
        public void Apply(bool updateMipmaps, bool makeNoLongerReadable)
        {
            applied = true; appliedMips = updateMipmaps; madeNonReadable = makeNoLongerReadable;
        }
    }

    public class Sprite : Object
    {
        public Texture2D texture;
        public Rect rect;
        public Vector2 pivot; // in texels, matching UnityEngine.Sprite.pivot
        public float pixelsPerUnit;

        public static Sprite Create(Texture2D tex, Rect rect, Vector2 pivotNorm, float ppu)
        {
            return new Sprite
            {
                texture = tex,
                rect = rect,
                pivot = new Vector2(pivotNorm.x * rect.width, pivotNorm.y * rect.height),
                pixelsPerUnit = ppu,
            };
        }
    }

    public class RectTransform : Object
    {
        public Vector2 sizeDelta;
        public Vector2 pivot;
    }
}

namespace UnityEngine.UI
{
    public class Image : UnityEngine.Object
    {
        public Sprite sprite;
        public RectTransform rectTransform = new RectTransform();
    }
}

static class Driver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static bool Near(float a, float b) { return Math.Abs(a - b) < 1e-4f; }

    static int Main()
    {
        // 1. PC default path: Pad.NativeDevice() == false -> zero allocations, null resolves, ApplyImageLayout == false.
        Pad.ForceNative = false;
        foreach (string h in new[] { "Triangle", "Circle", "Cross", "Square", "L1", "R1", "Start", "Share", "Action1" })
            Assert(VitaPadGlyphs.Resolve(h) == null, "PC must not resolve " + h);
        Assert(Texture2D.CreatedCount == 0, "PC must not allocate atlas texture");

        var pcTex = new Texture2D(14, 16, TextureFormat.RGBA32, false);
        var pcSprite = Sprite.Create(pcTex, new Rect(0, 0, 14, 16), new Vector2(0.5f, 0.5f), 40f);
        var img = new Image { sprite = pcSprite };
        img.rectTransform.sizeDelta = new Vector2(99f, 88f);
        img.rectTransform.pivot = new Vector2(0.25f, 0.75f);
        Assert(!VitaPadGlyphs.ApplyImageLayout(img), "ApplyImageLayout must return false on PC");
        Assert(Near(img.rectTransform.sizeDelta.x, 99f) && Near(img.rectTransform.pivot.x, 0.25f),
               "ApplyImageLayout must not touch PC RectTransform");

        // 2. Vita path: all 8 glyphs & handle aliases resolve to one 256x128 RGBA32 bilinear atlas.
        Pad.ForceNative = true;
        int beforeTex = Texture2D.CreatedCount;

        ControlIconData tri = VitaPadGlyphs.Resolve("Triangle");
        Assert(tri != null && ReferenceEquals(tri, VitaPadGlyphs.Resolve("Action4")) && ReferenceEquals(tri, VitaPadGlyphs.Resolve("Y")),
               "Triangle aliases must return same ControlIconData");
        ControlIconData cir = VitaPadGlyphs.Resolve("Circle");
        Assert(cir != null && ReferenceEquals(cir, VitaPadGlyphs.Resolve("Action2")) && ReferenceEquals(cir, VitaPadGlyphs.Resolve("B")),
               "Circle aliases must return same ControlIconData");
        ControlIconData crs = VitaPadGlyphs.Resolve("Cross");
        Assert(crs != null && ReferenceEquals(crs, VitaPadGlyphs.Resolve("Action1")) && ReferenceEquals(crs, VitaPadGlyphs.Resolve("A")),
               "Cross aliases must return same ControlIconData");
        ControlIconData sqr = VitaPadGlyphs.Resolve("Square");
        Assert(sqr != null && ReferenceEquals(sqr, VitaPadGlyphs.Resolve("Action3")) && ReferenceEquals(sqr, VitaPadGlyphs.Resolve("X")),
               "Square aliases must return same ControlIconData");
        ControlIconData l = VitaPadGlyphs.Resolve("L1");
        Assert(l != null && ReferenceEquals(l, VitaPadGlyphs.Resolve("L2")) &&
               ReferenceEquals(l, VitaPadGlyphs.Resolve("Left Bumper")) && ReferenceEquals(l, VitaPadGlyphs.Resolve("Left Trigger")),
               "L aliases must return same ControlIconData");
        ControlIconData r = VitaPadGlyphs.Resolve("R1");
        Assert(r != null && ReferenceEquals(r, VitaPadGlyphs.Resolve("R2")) &&
               ReferenceEquals(r, VitaPadGlyphs.Resolve("Right Bumper")) && ReferenceEquals(r, VitaPadGlyphs.Resolve("Right Trigger")),
               "R aliases must return same ControlIconData");
        ControlIconData st = VitaPadGlyphs.Resolve("Start");
        Assert(st != null && ReferenceEquals(st, VitaPadGlyphs.Resolve("Options")) && ReferenceEquals(st, VitaPadGlyphs.Resolve("Menu")),
               "START aliases must return same ControlIconData");
        ControlIconData sel = VitaPadGlyphs.Resolve("Select");
        Assert(sel != null && ReferenceEquals(sel, VitaPadGlyphs.Resolve("Share")) && ReferenceEquals(sel, VitaPadGlyphs.Resolve("Back")) &&
               ReferenceEquals(sel, VitaPadGlyphs.Resolve("Create")) && ReferenceEquals(sel, VitaPadGlyphs.Resolve("View")),
               "SELECT aliases must return same ControlIconData");

        // Unmapped handles still fall through.
        foreach (string h in new[] { "DPad Up", "Left Stick Up", "Right Stick Down", "", null })
            Assert(VitaPadGlyphs.Resolve(h) == null, "Unmapped handle must return null: " + h);

        Assert(Texture2D.CreatedCount == beforeTex + 1, "All 8 Vita glyphs must share exactly 1 atlas Texture2D");
        Texture2D atlas = tri.sprite[0].texture;
        Assert(atlas.width == 256 && atlas.height == 128, "Atlas must be 256x128 (128 KiB)");
        Assert(atlas.format == TextureFormat.RGBA32 && !atlas.mipChain, "Atlas must be RGBA32 without mipChain");
        Assert(atlas.filterMode == FilterMode.Bilinear && atlas.wrapMode == TextureWrapMode.Clamp,
               "Atlas must be Bilinear + Clamp");
        Assert(atlas.applied && !atlas.appliedMips && atlas.madeNonReadable, "Atlas must Apply(false, true)");
        Assert(atlas.hideFlags == HideFlags.HideAndDontSave, "Atlas must be HideAndDontSave");

        // Verify all 32 sprites: non-overlapping rects, 80 PPU, transparent outer border, distinct frames, and logical layout.
        var all = new[] {
            Tuple.Create("Triangle", tri, 14f, 16f),
            Tuple.Create("Circle",   cir, 14f, 16f),
            Tuple.Create("Cross",    crs, 14f, 16f),
            Tuple.Create("Square",   sqr, 14f, 16f),
            Tuple.Create("L",        l,   14f, 12f),
            Tuple.Create("R",        r,   14f, 12f),
            Tuple.Create("START",    st,  25f, 12f),
            Tuple.Create("SELECT",   sel, 29f, 12f),
        };
        var rects = new List<Rect>();
        foreach (var entry in all)
        {
            ControlIconData data = entry.Item2;
            Assert(data.sprite != null && data.sprite.Length == 4, entry.Item1 + " must have 4 animation frames");
            var frameSums = new long[4];
            for (int f = 0; f < 4; f++)
            {
                Sprite sp = data.sprite[f];
                Assert(ReferenceEquals(sp.texture, atlas), entry.Item1 + " frame " + f + " must use shared atlas");
                Assert(Near(sp.pixelsPerUnit, 80f), entry.Item1 + " must use 80 PPU");
                Assert(Near(sp.rect.width, entry.Item3 * 2f) && Near(sp.rect.height, entry.Item4 * 2f),
                       entry.Item1 + " texel size must be 2x logical");
                Assert(sp.rect.x >= 0 && sp.rect.y >= 0 && sp.rect.x + sp.rect.width <= atlas.width &&
                       sp.rect.y + sp.rect.height <= atlas.height, entry.Item1 + " rect out of atlas bounds");
                foreach (Rect prev in rects)
                {
                    bool overlap = sp.rect.x < prev.x + prev.width && sp.rect.x + sp.rect.width > prev.x &&
                                   sp.rect.y < prev.y + prev.height && sp.rect.y + sp.rect.height > prev.y;
                    Assert(!overlap, entry.Item1 + " frame " + f + " overlaps another sprite rect");
                }
                rects.Add(sp.rect);

                // Check 1-texel outer border has alpha == 0 (no edge clipping or neighbor bleed)
                // and every transparent pixel carries non-black, non-white rim RGB bleed (no haloing).
                int rx = (int)sp.rect.x, ry = (int)sp.rect.y, rw = (int)sp.rect.width, rh = (int)sp.rect.height;
                long sum = 0;
                for (int py = 0; py < rh; py++)
                {
                    for (int px = 0; px < rw; px++)
                    {
                        Color32 c = atlas.pixels[(ry + py) * atlas.width + (rx + px)];
                        bool border = px == 0 || py == 0 || px == rw - 1 || py == rh - 1;
                        if (border)
                            Assert(c.a == 0, entry.Item1 + " f" + f + " border pixel (" + px + "," + py + ") not transparent: a=" + c.a);
                        if (c.a == 0)
                        {
                            Assert(c.r > 0 || c.g > 0 || c.b > 0, entry.Item1 + " transparent pixel has black RGB (dark halo risk)");
                            Assert(!(c.r == 255 && c.g == 255 && c.b == 255), entry.Item1 + " transparent pixel has white RGB");
                        }
                        sum += (long)c.r + c.g + c.b + c.a * 4L;
                    }
                }
                Assert(sum > 0, entry.Item1 + " f" + f + " is blank");
                frameSums[f] = sum;

                // ApplyImageLayout scales to exact logical size and (0.5, 0.5) pivot.
                var ui = new Image { sprite = sp };
                Assert(VitaPadGlyphs.ApplyImageLayout(ui), entry.Item1 + " ApplyImageLayout must return true");
                Assert(Near(ui.rectTransform.sizeDelta.x, entry.Item3) && Near(ui.rectTransform.sizeDelta.y, entry.Item4),
                       entry.Item1 + " sizeDelta mismatch: " + ui.rectTransform.sizeDelta.x + "x" + ui.rectTransform.sizeDelta.y);
                Assert(Near(ui.rectTransform.pivot.x, 0.5f) && Near(ui.rectTransform.pivot.y, 0.5f),
                       entry.Item1 + " pivot must be (0.5, 0.5), got " + ui.rectTransform.pivot.x + "," + ui.rectTransform.pivot.y);
            }
            // Pressed frames (1, 2) must be dimmer than resting (0) and releasing (3).
            Assert(frameSums[1] < frameSums[0] && frameSums[2] < frameSums[0], entry.Item1 + " pressed frames must be dimmer than frame 0");
            Assert(frameSums[3] > frameSums[1], entry.Item1 + " releasing frame 3 must be brighter than frame 1");
        }

        // Verify left-right symmetry of all 4 face buttons (Triangle, Circle, Cross, Square).
        foreach (ControlIconData face in new[] { tri, cir, crs, sqr })
        {
            Rect rr = face.sprite[0].rect;
            int rx = (int)rr.x, ry = (int)rr.y, rw = (int)rr.width, rh = (int)rr.height;
            for (int py = 0; py < rh; py++)
                for (int px = 0; px < rw / 2; px++)
                {
                    Color32 a = atlas.pixels[(ry + py) * atlas.width + (rx + px)];
                    Color32 b = atlas.pixels[(ry + py) * atlas.width + (rx + (rw - 1 - px))];
                    Assert(Math.Abs(a.r - b.r) <= 1 && Math.Abs(a.g - b.g) <= 1 &&
                           Math.Abs(a.b - b.b) <= 1 && Math.Abs(a.a - b.a) <= 1,
                           "Face button " + face.sprite[0].name + " not horizontally symmetric at (" + px + "," + py + ")");
                }
        }

        // Non-Vita sprites (both 40 PPU and 32 PPU) must still return false even after atlas is created.
        var other32 = Sprite.Create(new Texture2D(32, 32, TextureFormat.RGBA32, false), new Rect(0, 0, 32, 32), new Vector2(0.5f, 0.5f), 32f);
        var otherImg = new Image { sprite = other32 };
        otherImg.rectTransform.sizeDelta = new Vector2(32f, 32f);
        otherImg.rectTransform.pivot = new Vector2(0.5f, 0.5f);
        Assert(!VitaPadGlyphs.ApplyImageLayout(otherImg), "Non-Vita 32-PPU sprite must return false");
        Assert(Near(otherImg.rectTransform.sizeDelta.x, 32f), "Non-Vita sprite sizeDelta must stay untouched");

        Console.WriteLine("VITA_PAD_GLYPHS_OK");
        return 0;
    }
}
"""


class VitaPadGlyphsTest(unittest.TestCase):
    def test_vita_pad_glyphs(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            driver = tmp_path / "Driver.cs"
            exe = tmp_path / "Driver.exe"
            driver.write_text(STUBS_AND_DRIVER_CS, encoding="utf-8")
            src = REPO / "recovered" / "compat" / "VitaPadGlyphs.cs"
            res = subprocess.run(
                [str(csc), "/nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"/out:{exe}", str(src), str(driver)],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"Driver failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("VITA_PAD_GLYPHS_OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
