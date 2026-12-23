// Pure-C# analytic UV crop bounds for Shader Graphs/Fire and Shader Graphs/Fire_BakedNoise SpriteRenderers.
// Kept free of UnityEngine dependencies so unit tests execute the exact production rules directly.

using System;

namespace RubCompat
{
    public static partial class VitaSwitchCuts
    {
        public const float FireCropMaxArea = 0.70f;
        public const float FireCropMinPad = 0.02f;
        // FireFXController..ctor initializes private YStretchMax = 3.0f and interpolates _YStretch
        // between sharedMaterial._YStretch and YStretchMax via MaterialPropertyBlock.
        public const float FireFXControllerYStretchMax = 3.0f;

        static double Clamp01(double v)
        {
            if (v < 0.0) return 0.0;
            if (v > 1.0) return 1.0;
            return v;
        }

        // Analytically computes a tight conservative UV rect [u0..u1] x [v0..v1] in [0, 1]^2
        // containing every pixel where emask * cmask * fadeTop > 0 is possible in
        // Shader Graphs/Fire and Shader Graphs/Fire_BakedNoise for ALL noise n in [0, 1]
        // and ALL _YStretch in [min(yStretchMin, yStretchMax), max(yStretchMin, yStretchMax)].
        // Returns true only when the cropped quad area is strictly less than FireCropMaxArea.
        public static bool ComputeFireCropUvRect(
            float sizeX, float sizeY,
            float scaleX, float scaleY,
            float offsetX, float offsetY,
            float circleMaskOffsetX, float circleMaskOffsetY,
            float angle,
            float yStretchMin, float yStretchMax,
            float distortionStrength, float fireBottomOffset,
            float pixelateAmount,
            out float u0, out float v0, out float u1, out float v1)
        {
            u0 = 0f; v0 = 0f; u1 = 1f; v1 = 1f;

            if (Math.Abs(angle) >= 0.001f) return false;
            if (scaleX <= 0.001f || scaleY <= 0.001f || sizeX <= 0.001f || sizeY <= 0.001f) return false;
            if (float.IsNaN(sizeX) || float.IsNaN(sizeY) || float.IsNaN(scaleX) || float.IsNaN(scaleY) ||
                float.IsNaN(offsetX) || float.IsNaN(offsetY) || float.IsNaN(circleMaskOffsetX) || float.IsNaN(circleMaskOffsetY) ||
                float.IsNaN(yStretchMin) || float.IsNaN(yStretchMax) || float.IsNaN(distortionStrength) ||
                float.IsNaN(fireBottomOffset) || float.IsNaN(pixelateAmount))
                return false;

            double sx = sizeX, sy = sizeY;
            double scx = scaleX, scy = scaleY;
            double ox = offsetX, oy = offsetY;
            double cx = circleMaskOffsetX, cy = circleMaskOffsetY;
            double invSx = 1.0 / Math.Max(scx, 0.0001);
            double invSy = 1.0 / Math.Max(scy, 0.0001);
            double baseOffX = (invSx - 1.0) * -0.5 + ox;
            double baseOffY = (invSy - 1.0) * 2.0 + oy;
            double pix = Math.Max((double)pixelateAmount, 1.0);
            double cell = 1.0 / pix;

            // 1. Quantized uv.x bounds from ellipse (|2*uv.x - 1| < sizeX) and circle (|(uv.x + cx)*2 - 1| < 2).
            double uvxLo = Math.Max(0.5 - 0.5 * sx, -0.5 - cx);
            double uvxHi = Math.Min(0.5 + 0.5 * sx, 1.5 - cx);
            if (uvxLo >= uvxHi) return false;

            // 2. Quantized uv.y bounds from circle mask.
            double cdxA = (uvxLo + cx) * 2.0 - 1.0;
            double cdxB = (uvxHi + cx) * 2.0 - 1.0;
            double cdxMin = (cdxA <= 0.0 && cdxB >= 0.0) ? 0.0 : Math.Min(Math.Abs(cdxA), Math.Abs(cdxB));
            double rySq = 4.0 - cdxMin * cdxMin;
            if (rySq <= 0.0) return false;
            double ry = Math.Sqrt(rySq);
            double uvyLo = 0.5 - 0.5 * ry - cy;
            double uvyHi = 0.5 + 0.5 * ry - cy;

            // Intersect with quantized uv.y reachable from texcoord0.y in [0, 1].
            double qLo = Math.Floor(baseOffY * pix) * cell;
            double qHi = Math.Floor((invSy + baseOffY) * pix) * cell;
            if (uvyLo < qLo) uvyLo = qLo;
            if (uvyHi > qHi) uvyHi = qHi;
            if (uvyLo > uvyHi) return false;

            // 3. Tighten quantized uv.y using ellipse mask across all n in [0, 1] and _YStretch in [ysLo, ysHi].
            double g2Lo = Math.Max(0.0, 0.5 - 0.5 * sy);
            double g2Hi = 0.5 + 0.5 * sy;
            double pReqHi = 1.0 - Math.Sqrt(g2Lo);
            bool hasPReqLo = g2Hi < 1.0;
            double pReqLo = hasPReqLo ? (1.0 - Math.Sqrt(g2Hi)) : -1e9;

            double ysLo = Math.Min((double)yStretchMin, (double)yStretchMax);
            double ysHi = Math.Max((double)yStretchMin, (double)yStretchMax);
            double distStr = distortionStrength;
            double botOff = fireBottomOffset;
            double dLo = Math.Min(-0.8 * distStr, 0.2 * distStr);
            double dHi = Math.Max(-0.8 * distStr, 0.2 * distStr);

            const int Steps = 256;
            double span = uvyHi - uvyLo;
            double dy = span > 0.0 ? span / Steps : 0.0;
            bool found = false;
            double foundLo = uvyLo;
            double foundHi = uvyHi;
            for (int i = 0; i <= Steps; i++)
            {
                double ya = i > 0 ? uvyLo + dy * (i - 1) : uvyLo;
                double yb = uvyLo + dy * i;
                double p00 = ya * ysLo, p01 = ya * ysHi, p10 = yb * ysLo, p11 = yb * ysHi;
                double prodMin = Math.Min(Math.Min(p00, p01), Math.Min(p10, p11));
                double prodMax = Math.Max(Math.Max(p00, p01), Math.Max(p10, p11));

                double powA = Math.Pow(Math.Max(ya, 0.0001), botOff);
                double powB = Math.Pow(Math.Max(yb, 0.0001), botOff);
                double powLo = Math.Min(powA, powB);
                double powHi = Math.Max(powA, powB);
                double e00 = dLo * powLo, e01 = dLo * powHi, e10 = dHi * powLo, e11 = dHi * powHi;
                double distMin = Math.Min(Math.Min(e00, e01), Math.Min(e10, e11));
                double distMax = Math.Max(Math.Max(e00, e01), Math.Max(e10, e11));

                double pMin = prodMin + distMin;
                double pMax = prodMax + distMax;
                if (pMin < pReqHi && (!hasPReqLo || pMax > pReqLo))
                {
                    if (!found)
                    {
                        found = true;
                        foundLo = ya;
                    }
                    foundHi = yb;
                }
            }
            if (!found) return false;
            if (foundLo > uvyLo) uvyLo = foundLo;
            if (foundHi < uvyHi) uvyHi = foundHi;

            // 4. Map quantized uv back to pre-quantization uvp ([uv, uv + cell]) and texcoord0 in [0, 1],
            // with conservative padding >= 1/_PixelateAmount + 0.02.
            double padU = Math.Max(cell, cell * scx) + FireCropMinPad;
            double padV = Math.Max(cell, cell * scy) + FireCropMinPad;
            double cu0 = Clamp01((uvxLo - baseOffX) * scx - padU);
            double cu1 = Clamp01((uvxHi + cell - baseOffX) * scx + padU);
            double cv0 = Clamp01((uvyLo - baseOffY) * scy - padV);
            double cv1 = Clamp01((uvyHi + cell - baseOffY) * scy + padV);

            if (cu1 <= cu0 || cv1 <= cv0) return false;
            if ((cu1 - cu0) * (cv1 - cv0) >= (double)FireCropMaxArea) return false;

            u0 = (float)cu0;
            v0 = (float)cv0;
            u1 = (float)cu1;
            v1 = (float)cv1;
            return true;
        }

        // Converts UV rect [u0..u1] x [v0..v1] to a valid pixel Rect inside [0..texW] x [0..texH] and
        // computes the exact un-clamped normalized pivot that preserves world vertex positions and UVs.
        public static bool ComputeCroppedSpriteRectAndPivot(
            int texW, int texH,
            float origPivotNormX, float origPivotNormY,
            float u0, float v0, float u1, float v1,
            out float rx, out float ry, out float rw, out float rh,
            out float pivotX, out float pivotY)
        {
            rx = ry = rw = rh = pivotX = pivotY = 0f;
            if (texW <= 0 || texH <= 0) return false;
            float fw = texW, fh = texH;
            rx = (float)Math.Max(0.0, Math.Min((double)fw, (double)u0 * fw));
            ry = (float)Math.Max(0.0, Math.Min((double)fh, (double)v0 * fh));
            float rx1 = (float)Math.Max((double)rx, Math.Min((double)fw, (double)u1 * fw));
            float ry1 = (float)Math.Max((double)ry, Math.Min((double)fh, (double)v1 * fh));
            rw = rx1 - rx;
            rh = ry1 - ry;
            if (rw < 1f || rh < 1f) return false;

            float eu0 = rx / fw;
            float eu1 = rx1 / fw;
            float ev0 = ry / fh;
            float ev1 = ry1 / fh;
            pivotX = (origPivotNormX - eu0) / (eu1 - eu0);
            pivotY = (origPivotNormY - ev0) / (ev1 - ev0);
            return true;
        }

        // Pure bitmask math for GameOverEffect single-render (matches GameOverEffect.KeepSingleRender).
        // Strips layers already rendered by EffectCamera from Main Camera while preserving any layer
        // bits toggled externally during Game Over.
        public static int ComputeGameOverSingleRenderMask(int mainMask, int effectMask)
        {
            return mainMask & ~effectMask;
        }

        public static int ComputeGameOverRestoreMask(int currentMask, int originMask, int targetMask)
        {
            if (currentMask == targetMask || currentMask == originMask)
                return originMask;
            return originMask ^ (currentMask ^ targetMask);
        }

        // Resolves the logical culling mask for Cinemachine virtual-camera layer filtering while
        // GameOverEffect single-render narrows Main Camera's actual rendering cullingMask.
        public static int ComputeGameOverCinemachineMask(
            bool isOverriddenMainCamera, int currentMask, int originMask, int targetMask)
        {
            if (!isOverriddenMainCamera)
                return currentMask;
            return ComputeGameOverRestoreMask(currentMask, originMask, targetMask);
        }

        // Bounded paused refresh interval: avoids redundant every-2-frame light-mask draws while
        // paused, while ensuring unscaled-time lighting updates can never freeze indefinitely.
        public const int PausedLightMaskEvery = 6;

        // Pure decision helper (unit-tested in recovered/tests): decides whether LightMaskCamera should
        // render on `frame` given its last rendered pose, interval `every`, off-cadence jump threshold `snap`,
        // pause state, and whether a slice-screen animation (which updates on unscaledDeltaTime) is active.
        public static bool ShouldRedrawLightMask(
            int frame, int lastFrame, int every, bool targetChanged,
            float dx, float dy, float dz, float dSize, float snap,
            bool paused = false, bool sliceActive = false)
        {
            if (targetChanged || lastFrame < 0 || frame < lastFrame) return true;
            if (paused && !sliceActive)
            {
                int pausedEvery = every > PausedLightMaskEvery ? every : PausedLightMaskEvery;
                if ((frame - lastFrame) >= pausedEvery) return true;
                return (dx * dx + dy * dy + dz * dz) > 1e-10f || (dSize > 1e-5f || dSize < -1e-5f);
            }
            if ((frame - lastFrame) >= every) return true;
            if (snap <= 0f)
                return (dx * dx + dy * dy + dz * dz) > 1e-10f || (dSize > 1e-5f || dSize < -1e-5f);
            return (dx * dx + dy * dy + dz * dz) > (snap * snap) || (dSize > 0.25f || dSize < -0.25f);
        }

        // Shader Graphs/Fire and Fire_BakedNoise compute phase = uv1.z + _Seed + color.x and effective
        // yStretch = _YStretch * color.y (default white color.g = 1.0 leaves _YStretch unchanged), and never
        // read color.rgb for output RGB (only _Color uniform and color.a). Packing per-instance _Seed into
        // color.r and _YStretch multiplier into color.g eliminates MaterialPropertyBlocks completely so
        // Radical batches identical-material fire sprites even while _YStretch animates.
        public static float ComputeFireColorRedForSeed(float seed, float baseSeed)
        {
            return (1f + seed) - baseSeed;
        }

        public static bool CanPackFireYStretchInColor(float baseYStretch)
        {
            return !float.IsNaN(baseYStretch) && !float.IsInfinity(baseYStretch) && baseYStretch > 1e-4f;
        }

        public static float ComputeFireColorGreenForYStretch(float value, float baseYStretch)
        {
            return CanPackFireYStretchInColor(baseYStretch) ? (value / baseYStretch) : 1f;
        }

        public static float DecodeFireYStretchFromColorGreen(float colorGreen, float baseYStretch)
        {
            return colorGreen * baseYStretch;
        }

        public static bool ShouldClearFireYStretchMpb(float value, float yStretchMin)
        {
            return Math.Abs(value - yStretchMin) <= 1e-4f;
        }

        // Analytically proves that Shader Graphs/Fire(_BakedNoise) produces emask == 0 (alpha == 0) at EVERY
        // pixel on the quad for all noise n in [0, 1] at the given _YStretch (e.g. FireOnGround_End settles at
        // _YStretch = 2.50 with _Offset.y = 0.39, _Size.y = 0.80, where p.y >= 0.74 -> g^2 <= 0.068 -> |ed.y| > 1).
        // Conservative: returns false on any degenerate/rotated/uncertain parameter set.
        public static bool IsFireFullyInvisibleAtYStretch(
            float yStretch,
            float sizeY,
            float scaleY,
            float offsetY,
            float angle,
            float distortionStrength,
            float fireBottomOffset,
            float pixelateAmount)
        {
            if (Math.Abs(angle) >= 0.001f) return false;
            if (sizeY <= 0.001f || scaleY <= 0.001f || yStretch <= 0f) return false;
            if (float.IsNaN(yStretch) || float.IsInfinity(yStretch) ||
                float.IsNaN(sizeY) || float.IsNaN(scaleY) || float.IsNaN(offsetY) ||
                float.IsNaN(distortionStrength) || float.IsNaN(fireBottomOffset) || float.IsNaN(pixelateAmount))
                return false;

            double g2Lo = Math.Max(0.0, 0.5 - 0.5 * (double)sizeY);
            if (g2Lo <= 0.0) return false; // ellipse reaches g2 == 0 -> never completely clipped by _YStretch alone
            double pReqHi = 1.0 - Math.Sqrt(g2Lo);

            double invSy = 1.0 / Math.Max((double)scaleY, 0.0001);
            double baseOffY = (invSy - 1.0) * 2.0 + (double)offsetY;
            double pix = Math.Max((double)pixelateAmount, 1.0);
            double cell = 1.0 / pix;
            double qLo = Math.Floor(baseOffY * pix) * cell;
            double qHi = Math.Floor((invSy + baseOffY) * pix) * cell;
            if (qLo <= 0.0 || qHi < qLo) return false;

            double dLo = Math.Min(-0.8 * (double)distortionStrength, 0.2 * (double)distortionStrength);
            double ys = yStretch;
            double botOff = fireBottomOffset;

            // Sample conservative lower bound of p.y = y * ys + dist over [qLo, qHi] (with 1-cell safety margin).
            const int Steps = 64;
            double yStart = Math.Max(0.0001, qLo - cell);
            double yEnd = Math.Max(yStart, qHi + cell);
            double dy = (yEnd - yStart) / Steps;
            for (int i = 0; i < Steps; i++)
            {
                double ya = yStart + dy * i;
                double yb = ya + dy;
                double prodMin = ya * ys;
                double powMax = Math.Max(Math.Pow(ya, botOff), Math.Pow(yb, botOff));
                double powMin = Math.Min(Math.Pow(ya, botOff), Math.Pow(yb, botOff));
                double distMin = Math.Min(dLo * powMin, dLo * powMax);
                if (prodMin + distMin < pReqHi + 0.005)
                    return false;
            }
            return true;
        }

        // Vita floor for EllipsePolygonCollider.ThetaScale: 1/12 (0.083333336f) yields a 12-gon
        // (cachedSize = 13 vertices per loop, 26 total vs 52 at shipped 0.04f) with exact 2*pi closure
        // on segment 12 and <= 3.4% radial sagitta error (< the 0.20-unit Switch rebuildTolerance),
        // cutting PolygonCollider2D convex decomposition + Box2D fixtures ~4-5x while keeping ring
        // radius and thickness identical.
        public const float VitaMinRingThetaScale = 1f / 12f;

        public static float ComputeEffectiveRingThetaScale(bool ringToleranceOn, float thetaScale)
        {
            if (!ringToleranceOn || thetaScale <= 0f || float.IsNaN(thetaScale) || float.IsInfinity(thetaScale))
                return thetaScale;
            return thetaScale < VitaMinRingThetaScale ? VitaMinRingThetaScale : thetaScale;
        }
    }
}
