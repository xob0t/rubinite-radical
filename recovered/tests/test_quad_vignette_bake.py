"""QuadVignetteBake (the Vita quad vignette's texture) against the per-texel formula it replaced: every alpha within
one step of 255, over intensities, smoothness, roundness, rounded/not, centred and off-centre vignettes, both kinds.
"""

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

DRIVER_CS = r"""
using System;
using UnityEngine.Rendering.PostProcessing;

static class QuadVignetteBakeDriver
{
    static float Pow(float f, float p) { return (float)Math.Pow(f, p); }  // Mathf.Pow
    static byte ToByte(float a) { int r = (int)Math.Round((double)(a * 255f)); return (byte)(r < 0 ? 0 : (r > 255 ? 255 : r)); }

    // PostProcessLayer.BakeQuadVignette's per-texel formula before QuadVignetteBake.
    static byte Reference(int kind, int x, int y, int w, int h, float cx, float cy, float a, float b, float c, float d, float aspect)
    {
        float u = ((float)x + 0.5f) / (float)w;
        float v = ((float)y + 0.5f) / (float)h;
        float alpha;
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
            float keep = Pow(vf < 1e-6f ? 1e-6f : vf, 0.45454545f);
            alpha = 1f - keep;
        }
        else
        {
            float dx = u - cx;
            float dy = v - cy;
            float len = (float)Math.Sqrt(dx * dx + dy * dy);
            float denom = b * 0.799f - 0.8f;
            float t = (len * (a + b) - 0.8f) / (Math.Abs(denom) < 1e-5f ? -1e-5f : denom);
            t = t < 0f ? 0f : (t > 1f ? 1f : t);
            float vf = t * t * (3f - 2f * t);
            alpha = 1f - vf;
        }
        return ToByte(alpha);
    }

    static int Main()
    {
        const int W = 64, H = 36;
        byte[] alpha = new byte[W * H];
        float[] cols = new float[W], rows = new float[H];
        float[] intensities = { 0f, 0.05f, 0.2f, 0.35f, 0.45f, 0.6f, 1f };
        float[] smooth = { 0.01f, 0.2f, 0.45f, 1f };
        float[] round = { 0.3f, 1f, 1.7f };
        float[][] centres = { new[] { 0.5f, 0.5f }, new[] { 0.3f, 0.62f }, new[] { 0.71f, 0.5f } };
        int cases = 0, texels = 0, off = 0, maxDiff = 0;
        for (int kind = 1; kind <= 2; kind++)
            foreach (float[] ctr in centres)
                foreach (float it in intensities)
                    foreach (float sm in smooth)
                        foreach (float rd in round)
                            for (int rounded = 0; rounded <= 1; rounded++)
                            {
                                float a = kind == 1 ? it * 3f : it, b = kind == 1 ? sm * 5f : sm;
                                float c = kind == 1 ? rd : 0f, d = kind == 1 ? rounded : 0f;
                                float aspect = 16f / 9f;
                                QuadVignetteBake.Fill(alpha, W, H, kind, ctr[0], ctr[1], a, b, c, d, aspect, cols, rows);
                                cases++;
                                for (int y = 0; y < H; y++)
                                    for (int x = 0; x < W; x++)
                                    {
                                        int r = Reference(kind, x, y, W, H, ctr[0], ctr[1], a, b, c, d, aspect);
                                        int diff = Math.Abs(r - alpha[y * W + x]);
                                        texels++;
                                        if (diff != 0) off++;
                                        if (diff > maxDiff) maxDiff = diff;
                                        if (diff > 1)
                                        {
                                            Console.WriteLine("FAIL kind " + kind + " texel " + x + "," + y + " ref " + r + " got " + alpha[y * W + x]);
                                            return 1;
                                        }
                                        if (kind == 2 && diff != 0)
                                        {
                                            Console.WriteLine("FAIL kind 2 must be exact at " + x + "," + y);
                                            return 1;
                                        }
                                    }
                            }
        Console.WriteLine("QUAD_VIGNETTE_BAKE_OK cases " + cases + " texels " + texels + " off-by-one " + off + " max " + maxDiff);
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
