// The alpha of the Vita quad vignette (PostProcessLayer.BakeQuadVignette): the analytic PPv2 Classic vignette
// (kind 1) or X-PostProcessing RapidVignetteV2 (kind 2) at each texel centre of a W x H texture. Pure System code, so
// recovered/tests can check it against the per-texel formula.
//
// The vignette is re-baked on every frame its parameters change, which is every frame of a vignette tween (a hit or
// an aim effect: ~25 frames). The per-texel formula took four Math.Pow per texel (9,216 for 64 x 36, ~5.7 ms a frame
// on the console). Here the column and row terms are taken once (W + H pows), the two pows of the falloff are one
// (pow(pow(d2, B), 1/2.2) as pow(d2, B / 2.2), with the same 1e-6 floor), and a texel whose column and row terms equal
// those of one already done (the mirror half of a centred vignette) reuses its value. Merging the pows can move an
// alpha by one step of 255 at most; recovered/tests/test_quad_vignette_bake.py finds none moved over its sweep.
using System;

namespace UnityEngine.Rendering.PostProcessing
{
    public static class QuadVignetteBake
    {
        const float Gamma = 0.45454545f;
        // pow(1e-6, 1/2.2): the per-texel formula's floor on the falloff before its gamma.
        static readonly float KeepFloor = (float)Math.Pow(1e-6f, Gamma);

        static byte ToByte(float alpha)
        {
            int a = (int)Math.Round((double)(alpha * 255f));  // Mathf.RoundToInt
            return (byte)(a < 0 ? 0 : (a > 255 ? 255 : a));
        }

        // kind 1: a = intensity * 3, b = smoothness * 5, c = roundness, d = rounded (0/1); kind 2: a = intensity,
        // b = sharpness. alpha gets W * H bytes, row-major from the bottom row.
        public static void Fill(byte[] alpha, int w, int h, int kind, float cx, float cy, float a, float b, float c,
                                float d, float aspect, float[] colScratch, float[] rowScratch)
        {
            float[] col = colScratch;
            float[] row = rowScratch;
            if (kind == 1)
            {
                float roundedAspect = 1f + (aspect - 1f) * d;
                for (int x = 0; x < w; x++)
                {
                    float u = ((float)x + 0.5f) / (float)w;
                    float dx = Math.Abs(u - cx) * a * roundedAspect;
                    if (dx > 1f) dx = 1f;
                    dx = (float)Math.Pow(dx < 1e-6f ? 1e-6f : dx, c);
                    col[x] = dx * dx;
                }
                for (int y = 0; y < h; y++)
                {
                    float v = ((float)y + 0.5f) / (float)h;
                    float dy = Math.Abs(v - cy) * a;
                    if (dy > 1f) dy = 1f;
                    dy = (float)Math.Pow(dy < 1e-6f ? 1e-6f : dy, c);
                    row[y] = dy * dy;
                }
                float e = b * Gamma;
                for (int y = 0; y < h; y++)
                {
                    int at = y * w;
                    int mirrorRow = h - 1 - y;
                    if (mirrorRow < y && row[mirrorRow] == row[y])
                    {
                        Array.Copy(alpha, mirrorRow * w, alpha, at, w);
                        continue;
                    }
                    for (int x = 0; x < w; x++)
                    {
                        int mirrorCol = w - 1 - x;
                        if (mirrorCol < x && col[mirrorCol] == col[x])
                        {
                            alpha[at + x] = alpha[at + mirrorCol];
                            continue;
                        }
                        float d2 = 1f - (col[x] + row[y]);
                        if (d2 < 1e-6f) d2 = 1e-6f;
                        float keep = (float)Math.Pow(d2, e);
                        if (keep < KeepFloor) keep = KeepFloor;
                        alpha[at + x] = ToByte(1f - keep);
                    }
                }
                return;
            }
            float denom = b * 0.799f - 0.8f;
            if (Math.Abs(denom) < 1e-5f) denom = -1e-5f;
            for (int x = 0; x < w; x++)
            {
                float dx = ((float)x + 0.5f) / (float)w - cx;
                col[x] = dx * dx;
            }
            for (int y = 0; y < h; y++)
            {
                float dy = ((float)y + 0.5f) / (float)h - cy;
                row[y] = dy * dy;
            }
            for (int y = 0; y < h; y++)
            {
                int at = y * w;
                for (int x = 0; x < w; x++)
                {
                    float len = (float)Math.Sqrt(col[x] + row[y]);
                    float t = (len * (a + b) - 0.8f) / denom;
                    t = t < 0f ? 0f : (t > 1f ? 1f : t);
                    float vf = t * t * (3f - 2f * t);
                    alpha[at + x] = ToByte(1f - vf);
                }
            }
        }
    }
}
