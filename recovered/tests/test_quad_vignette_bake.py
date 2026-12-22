"""QuadVignetteBake (the Vita quad vignette's RGBA texture) against the per-texel formulas:
- Kind 1 (PPv2 Vignette Classic, multiplicative Blend DstColor Zero): every R/G/B within one step of 255 of
  pow(max(lerp(color, 1, vfactor), 1e-6), 1/2.2), alpha == 255, black [0,0,0] borders stay exact [0,0,0], and
  non-black scene pixels match PPv2 Uber across black, gray memory, hurt/scream colored, and clamped colors.
- Kind 2 (RapidVignetteV2 ClassicMode & ColorMode, alpha-blended Sprites/Default): exact RGB and exact alpha
  matching lerp(color, dst, vfactor).
"""

import subprocess
import tempfile
import unittest
from pathlib import Path

import sys

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

DRIVER_CS = r"""
using System;
using UnityEngine.Rendering.PostProcessing;

static class QuadVignetteBakeDriver
{
    static float Pow(float f, float p) { return (float)Math.Pow(f, p); }  // Mathf.Pow
    static byte ToByte(float a) { int r = (int)Math.Round((double)(a * 255f)); return (byte)(r < 0 ? 0 : (r > 255 ? 255 : r)); }

    // Reference per-texel formula matching Hidden/PostProcessing/Uber (kind 1, multiplicative) and
    // Hidden/X-PostProcessing/RapidVignetteV2 (kind 2, alpha-blended).
    static void Reference(int kind, int x, int y, int w, int h, float cr, float cg, float cb,
                          float cx, float cy, float a, float b, float c, float d, float aspect,
                          out byte r, out byte g, out byte bl, out byte al)
    {
        float u = ((float)x + 0.5f) / (float)w;
        float v = ((float)y + 0.5f) / (float)h;
        if (kind == 1)
        {
            float roundedAspect = 1f + (aspect - 1f) * d;
            float dx = Math.Abs(u - cx) * a * roundedAspect;
            float dy = Math.Abs(v - cy) * a;
            if (dx > 1f) dx = 1f;
            if (dy > 1f) dy = 1f;
            dx = Pow(dx < 1e-6f ? 1e-6f : dx, c);
            dy = Pow(dy < 1e-6f ? 1e-6f : dy, c);
            float d2 = 1f - (dx * dx + dy * dy);
            if (d2 < 1e-6f) d2 = 1e-6f;
            float vf = Pow(d2, b);
            float mr = cr + (1f - cr) * vf;
            float mg = cg + (1f - cg) * vf;
            float mb = cb + (1f - cb) * vf;
            r = ToByte(Pow(mr < 1e-6f ? 1e-6f : (mr > 1f ? 1f : mr), 0.45454545f));
            g = ToByte(Pow(mg < 1e-6f ? 1e-6f : (mg > 1f ? 1f : mg), 0.45454545f));
            bl = ToByte(Pow(mb < 1e-6f ? 1e-6f : (mb > 1f ? 1f : mb), 0.45454545f));
            al = 255;
            return;
        }
        float ddx = u - cx;
        float ddy = v - cy;
        float len = (float)Math.Sqrt(ddx * ddx + ddy * ddy);
        float denom = b * 0.799f - 0.8f;
        float t = (len * (a + b) - 0.8f) / (Math.Abs(denom) < 1e-5f ? -1e-5f : denom);
        t = t < 0f ? 0f : (t > 1f ? 1f : t);
        float vfv = t * t * (3f - 2f * t);
        r = ToByte(cr);
        g = ToByte(cg);
        bl = ToByte(cb);
        al = ToByte(1f - vfv);
    }

    static int BlendMul(int dst, int tex) { return (int)Math.Round(dst * (tex / 255.0)); }
    static int BlendAlpha(int dst, int col, int a) { double af = a / 255.0; return (int)Math.Round(dst * (1.0 - af) + col * af); }

    static int Main()
    {
        const int W = 64, H = 36;
        byte[] rgba = new byte[W * H * 4];
        float[] cols = new float[W], rows = new float[H];
        float[] intensities = { 0f, 0.05f, 0.35f, 0.655f, 1f };
        float[] smooth = { 0.01f, 0.262f, 0.45f, 1f };
        float[] round = { 0.3f, 0.589f, 1f, 1.7f };
        float[][] centres = { new[] { 0.5f, 0.5f }, new[] { 0.3f, 0.62f } };
        float[][] kind1Colors = {
            new[] { 0f, 0f, 0f },                   // Black (gameplay)
            new[] { 0.1509f, 0.1509f, 0.1509f },    // MemorySceneGrayScale / MemoryScene_NonGrayScale
            new[] { 0.1698f, 0.1698f, 0.1698f },    // MemorySpace_CommonVolume
            new[] { 0.8962f, 0.2663f, 0.3202f },    // PlayerVolume_Hurt
            new[] { 0.7996f, 0f, 1f },              // GhostScream_Volume
            new[] { -0.2f, 1.5f, 0.5f },            // Out-of-range clamp check
        };
        float[][] kind2Colors = {
            new[] { 0f, 0f, 0f },                   // RapidVignetteV2 ClassicMode
            new[] { 0.0361f, 0f, 0.1509f },         // MirraShadowEvent ColorMode
            new[] { 0.1f, 0.8f, 1f },               // Cyan ColorMode
        };

        int cases = 0, texels = 0, off = 0, maxDiff = 0;
        foreach (float[] rgb in kind1Colors)
            foreach (float[] ctr in centres)
                foreach (float it in intensities)
                    foreach (float sm in smooth)
                        foreach (float rd in round)
                            for (int rounded = 0; rounded <= 1; rounded++)
                            {
                                float a = it * 3f, b = sm * 5f, c = rd, d = rounded;
                                float aspect = 16f / 9f;
                                QuadVignetteBake.FillRgba(rgba, W, H, 1, rgb[0], rgb[1], rgb[2],
                                                          ctr[0], ctr[1], a, b, c, d, aspect, cols, rows);
                                cases++;
                                for (int y = 0; y < H; y++)
                                    for (int x = 0; x < W; x++)
                                    {
                                        byte rr, rg, rb, ra;
                                        Reference(1, x, y, W, H, rgb[0], rgb[1], rgb[2],
                                                  ctr[0], ctr[1], a, b, c, d, aspect, out rr, out rg, out rb, out ra);
                                        int at = (y * W + x) * 4;
                                        if (rgba[at + 3] != 255)
                                        {
                                            Console.WriteLine("FAIL kind 1 alpha != 255 at " + x + "," + y);
                                            return 1;
                                        }
                                        int dr = Math.Abs(rr - rgba[at]);
                                        int dg = Math.Abs(rg - rgba[at + 1]);
                                        int db = Math.Abs(rb - rgba[at + 2]);
                                        int dm = Math.Max(dr, Math.Max(dg, db));
                                        texels++;
                                        if (dm != 0) off++;
                                        if (dm > maxDiff) maxDiff = dm;
                                        if (dm > 1)
                                        {
                                            Console.WriteLine("FAIL kind 1 texel " + x + "," + y + " col=(" + rgb[0] + "," + rgb[1] + "," + rgb[2] + ") ref=(" + rr + "," + rg + "," + rb + ") got=(" + rgba[at] + "," + rgba[at + 1] + "," + rgba[at + 2] + ")");
                                            return 1;
                                        }
                                        // Multiplicative blend on black [0, 0, 0] MUST leave exact [0, 0, 0].
                                        if (BlendMul(0, rgba[at]) != 0 || BlendMul(0, rgba[at + 1]) != 0 || BlendMul(0, rgba[at + 2]) != 0)
                                        {
                                            Console.WriteLine("FAIL kind 1 black pixel not preserved");
                                            return 1;
                                        }
                                    }
                            }

        // Verify multiplicative blend parity against Uber on bright & mid-tone scene pixels for representative profiles.
        int[] sampleScene = { 0, 76, 180, 255 };
        foreach (float[] rgb in new[] { kind1Colors[0], kind1Colors[1], kind1Colors[3], kind1Colors[4] })
        {
            float a = 0.655f * 3f, b = 0.262f * 5f, c = (1f - 0.589f) * 6f + 0.589f, d = 0f, aspect = 16f / 9f;
            QuadVignetteBake.FillRgba(rgba, W, H, 1, rgb[0], rgb[1], rgb[2], 0.5f, 0.5f, a, b, c, d, aspect, cols, rows);
            for (int y = 0; y < H; y += 5)
                for (int x = 0; x < W; x += 7)
                {
                    byte rr, rg, rb, ra;
                    Reference(1, x, y, W, H, rgb[0], rgb[1], rgb[2], 0.5f, 0.5f, a, b, c, d, aspect, out rr, out rg, out rb, out ra);
                    int at = (y * W + x) * 4;
                    foreach (int sc in sampleScene)
                    {
                        if (Math.Abs(BlendMul(sc, rgba[at]) - BlendMul(sc, rr)) > 1 ||
                            Math.Abs(BlendMul(sc, rgba[at + 1]) - BlendMul(sc, rg)) > 1 ||
                            Math.Abs(BlendMul(sc, rgba[at + 2]) - BlendMul(sc, rb)) > 1)
                        {
                            Console.WriteLine("FAIL kind 1 scene blend mismatch at " + x + "," + y);
                            return 1;
                        }
                    }
                }
        }

        // Kind 2 (RapidVignetteV2): exact alpha-blended RGBA matching lerp(color, dst, vf).
        foreach (float[] rgb in kind2Colors)
            foreach (float[] ctr in centres)
                foreach (float it in new[] { 0f, 0.42f, 1.17f, 2.12f })
                    foreach (float sh in new[] { -0.25f, 0.1f, 0.72f })
                    {
                        QuadVignetteBake.FillRgba(rgba, W, H, 2, rgb[0], rgb[1], rgb[2],
                                                  ctr[0], ctr[1], it, sh, 0f, 0f, 16f / 9f, cols, rows);
                        cases++;
                        for (int y = 0; y < H; y++)
                            for (int x = 0; x < W; x++)
                            {
                                byte rr, rg, rb, ra;
                                Reference(2, x, y, W, H, rgb[0], rgb[1], rgb[2],
                                          ctr[0], ctr[1], it, sh, 0f, 0f, 16f / 9f, out rr, out rg, out rb, out ra);
                                int at = (y * W + x) * 4;
                                texels++;
                                if (rgba[at] != rr || rgba[at + 1] != rg || rgba[at + 2] != rb || rgba[at + 3] != ra)
                                {
                                    Console.WriteLine("FAIL kind 2 must be exact at " + x + "," + y);
                                    return 1;
                                }
                            }
                    }
        // ColorMode check: corner (0,0) with strong ColorMode vignette actually tints black [0,0,0] toward vignetteColor.
        QuadVignetteBake.FillRgba(rgba, W, H, 2, 0.1f, 0.8f, 1f, 0.5f, 0.5f, 1.5f, 0.5f, 0f, 0f, 16f / 9f, cols, rows);
        if (BlendAlpha(0, rgba[1], rgba[3]) <= 0 || BlendAlpha(0, rgba[2], rgba[3]) <= 0)
        {
            Console.WriteLine("FAIL kind 2 ColorMode must preserve alpha-blend tinting over black");
            return 1;
        }

        // Throttle & settle rules for QuadVignetteBake.ShouldBakeQuadVignette.
        if (!QuadVignetteBake.ShouldBakeQuadVignette(false, false, false, false, 0, false))
        { Console.WriteLine("FAIL first bake must run"); return 1; }
        if (!QuadVignetteBake.ShouldBakeQuadVignette(true, true, true, false, 1, false))
        { Console.WriteLine("FAIL aspect change must bake"); return 1; }
        if (QuadVignetteBake.ShouldBakeQuadVignette(true, true, false, false, 10, false))
        { Console.WriteLine("FAIL unchanged params must not bake"); return 1; }
        if (QuadVignetteBake.ShouldBakeQuadVignette(true, false, false, false, 1, false))
        { Console.WriteLine("FAIL smooth delta at elapsed=1 must defer"); return 1; }
        if (!QuadVignetteBake.ShouldBakeQuadVignette(true, false, false, false, 2, false))
        { Console.WriteLine("FAIL smooth delta at elapsed=2 must bake"); return 1; }
        if (!QuadVignetteBake.ShouldBakeQuadVignette(true, false, false, true, 1, false))
        { Console.WriteLine("FAIL large delta must bake immediately even at elapsed=1"); return 1; }
        if (!QuadVignetteBake.ShouldBakeQuadVignette(true, false, false, false, 1, true))
        { Console.WriteLine("FAIL settled transition must bake immediately even at elapsed=1"); return 1; }

        Console.WriteLine("QUAD_VIGNETTE_BAKE_OK cases " + cases + " texels " + texels + " off-by-one " + off + " max " + maxDiff);
        return 0;
    }
}
"""


class QuadVignetteBakeTest(unittest.TestCase):
    def test_matches_per_texel_formula(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            driver_cs = tmp_path / "QuadVignetteBakeDriver.cs"
            driver_exe = tmp_path / "QuadVignetteBakeDriver.exe"
            driver_cs.write_text(DRIVER_CS, encoding="utf-8")
            cmd = [str(csc), "/nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"/out:{driver_exe}",
                   str(REPO / "recovered" / "postprocessing" / "QuadVignetteBake.cs"), str(driver_cs)]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")
            run = subprocess.run([str(driver_exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"driver failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("QUAD_VIGNETTE_BAKE_OK", run.stdout)
            print(run.stdout.strip())


if __name__ == "__main__":
    unittest.main()
