// The RGBA texels of the Vita quad vignette (PostProcessLayer.BakeQuadVignette):
// - kind 1 (PPv2 Vignette Classic): rendered with multiplicative blending (Blend DstColor Zero) so black [0, 0, 0]
//   borders stay black and non-black pixels match PPv2 Uber's Gamma-space vignette:
//   dst.rgb * pow(max(lerp(color.rgb, 1, vfactor), 1e-6), 1/2.2), with alpha = 255.
// - kind 2 (X-PostProcessing RapidVignetteV2): rendered with alpha blending (Sprites/Default), baking
//   (color.rgb, 1 - vfactor) to match RapidVignetteV2's lerp(color.rgb, dst.rgb, vfactor).
// Pure System code, so recovered/tests can check it against the per-texel formula.
//
// The vignette is re-baked on every frame its parameters change, which is every frame of a vignette tween (a hit or
// an aim effect: ~25 frames). The per-texel formula took up to six Math.Pow per texel on colored vignettes. Here the
// column and row terms are taken once (W + H pows), black vignettes merge the falloff and gamma pows into one
// (pow(d2, B / 2.2)), non-black vignettes evaluate pow(m, 1/2.2) via a 256-entry sqrt(m)-indexed LUT (one Math.Sqrt
// + linear lerp, max error < 0.06/255), and a texel whose column and row terms equal those of one already done (the
// mirror half of a centred vignette) reuses its RGBA value.
using System;

namespace UnityEngine.Rendering.PostProcessing
{
    public static class QuadVignetteBake
    {
        public const int SmoothBakeIntervalFrames = 2;

        // Pure decision rule for throttling BakeQuadVignette CDRAM texture re-uploads during smooth volume
        // weight fades (e.g. MemorySpace_CommonVolume fading 0->1): bakes at most every 2nd frame while animating,
        // while ALWAYS baking immediately on first bake, aspect change, large delta, or when the transition settles.
        public static bool ShouldBakeQuadVignette(
            bool hasBaked,
            bool sameAsLast,
            bool aspectChanged,
            bool largeDelta,
            int framesSinceLastBake,
            bool settled)
        {
            if (!hasBaked || aspectChanged) return true;
            if (sameAsLast) return false;
            if (largeDelta || settled) return true;
            return framesSinceLastBake < 0 || framesSinceLastBake >= SmoothBakeIntervalFrames;
        }

        const float Gamma = 0.45454545f;
        const int GammaLutSteps = 256;
        // pow(1e-6, 1/2.2): the per-texel formula's floor on the falloff before its gamma.
        static readonly float KeepFloor = (float)Math.Pow(1e-6f, Gamma);
        // LUT indexed by u = sqrt(m) in [0, 1] storing pow(u * u, 1/2.2) * 255; u^(1/1.1) is nearly linear so 256
        // steps with linear interpolation stays within 0.06 of a byte across [0, 1] with zero per-channel Math.Pow.
        static readonly float[] s_GammaLut = BuildGammaLut();

        static float[] BuildGammaLut()
        {
            float[] lut = new float[GammaLutSteps + 1];
            lut[0] = 0f;
            for (int i = 1; i < GammaLutSteps; i++)
            {
                double u = (double)i / (double)GammaLutSteps;
                lut[i] = (float)(Math.Pow(u * u, Gamma) * 255.0);
            }
            lut[GammaLutSteps] = 255f;
            return lut;
        }

        static byte ToByte(float v)
        {
            int r = (int)Math.Round((double)(v * 255f));  // Mathf.RoundToInt
            return (byte)(r < 0 ? 0 : (r > 255 ? 255 : r));
        }

        static byte GammaByte(float m)
        {
            if (m <= 1e-6f) return 0;
            if (m >= 1f) return 255;
            float u = (float)Math.Sqrt(m) * (float)GammaLutSteps;
            int idx = (int)u;
            if (idx >= GammaLutSteps) return 255;
            float v = s_GammaLut[idx] + (s_GammaLut[idx + 1] - s_GammaLut[idx]) * (u - (float)idx);
            int r = (int)Math.Round((double)v);
            return (byte)(r < 0 ? 0 : (r > 255 ? 255 : r));
        }

        // kind 1: a = intensity * 3, b = smoothness * 5, c = roundness, d = rounded (0/1); writes multiplicative
        //         (outR, outG, outB, 255) per texel.
        // kind 2: a = intensity, b = sharpness; writes alpha-blended (colorR, colorG, colorB, 1 - vfactor) per texel.
        // rgba gets W * H * 4 bytes, row-major from the bottom row.
        public static void FillRgba(byte[] rgba, int w, int h, int kind, float cr, float cg, float cb,
                                    float cx, float cy, float a, float b, float c, float d, float aspect,
                                    float[] colScratch, float[] rowScratch)
        {
            float[] col = colScratch;
            float[] row = rowScratch;
            int rowStride = w * 4;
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
                bool isBlack = cr == 0f && cg == 0f && cb == 0f;
                bool isGray = !isBlack && cr == cg && cg == cb;
                float e = b * Gamma;
                for (int y = 0; y < h; y++)
                {
                    int rowAt = y * rowStride;
                    int mirrorRow = h - 1 - y;
                    if (mirrorRow < y && row[mirrorRow] == row[y])
                    {
                        Array.Copy(rgba, mirrorRow * rowStride, rgba, rowAt, rowStride);
                        continue;
                    }
                    for (int x = 0; x < w; x++)
                    {
                        int at = rowAt + x * 4;
                        int mirrorCol = w - 1 - x;
                        if (mirrorCol < x && col[mirrorCol] == col[x])
                        {
                            int mAt = rowAt + mirrorCol * 4;
                            rgba[at] = rgba[mAt];
                            rgba[at + 1] = rgba[mAt + 1];
                            rgba[at + 2] = rgba[mAt + 2];
                            rgba[at + 3] = 255;
                            continue;
                        }
                        float d2 = 1f - (col[x] + row[y]);
                        if (d2 < 1e-6f) d2 = 1e-6f;
                        if (isBlack)
                        {
                            float keep = (float)Math.Pow(d2, e);
                            if (keep < KeepFloor) keep = KeepFloor;
                            byte k = ToByte(keep);
                            rgba[at] = k;
                            rgba[at + 1] = k;
                            rgba[at + 2] = k;
                            rgba[at + 3] = 255;
                        }
                        else if (isGray)
                        {
                            float vf = (float)Math.Pow(d2, b);
                            byte k = GammaByte(cr + (1f - cr) * vf);
                            rgba[at] = k;
                            rgba[at + 1] = k;
                            rgba[at + 2] = k;
                            rgba[at + 3] = 255;
                        }
                        else
                        {
                            float vf = (float)Math.Pow(d2, b);
                            rgba[at] = GammaByte(cr + (1f - cr) * vf);
                            rgba[at + 1] = GammaByte(cg + (1f - cg) * vf);
                            rgba[at + 2] = GammaByte(cb + (1f - cb) * vf);
                            rgba[at + 3] = 255;
                        }
                    }
                }
                return;
            }
            byte br = ToByte(cr);
            byte bg = ToByte(cg);
            byte bb = ToByte(cb);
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
                int rowAt = y * rowStride;
                for (int x = 0; x < w; x++)
                {
                    float len = (float)Math.Sqrt(col[x] + row[y]);
                    float t = (len * (a + b) - 0.8f) / denom;
                    t = t < 0f ? 0f : (t > 1f ? 1f : t);
                    float vf = t * t * (3f - 2f * t);
                    int at = rowAt + x * 4;
                    rgba[at] = br;
                    rgba[at + 1] = bg;
                    rgba[at + 2] = bb;
                    rgba[at + 3] = ToByte(1f - vf);
                }
            }
        }
    }
}
