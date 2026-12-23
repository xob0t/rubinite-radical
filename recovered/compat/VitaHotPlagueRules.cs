// Pure-C# rules and math helpers for PlagueRoot, FMOD distance pan, and MoveOnWaterFX cuts
// in VitaHotScriptCuts (C# 5, zero reflection, zero UnityEngine dependencies so unit tests execute
// the exact production logic directly).

using System;

namespace RubCompat
{
    public static partial class VitaHotScriptCuts
    {
        // Fmod_DistancePanObjects deadband: 0.05 world units squared (0.05 * 0.1 = 0.005 stereo pan step, inaudible).
        public const float FmodPanMoveDeadbandSqr = 0.0025f;

        // MoveOnWaterFX movement threshold squared (0.02f * 0.02f).
        public const float MoveOnWaterThresholdSqr = 0.0004f;

        // PlagueRootBodyManager.UpdatePath spacing threshold squared (0.08f * 0.08f).
        public const float PlaguePathStepThresholdSqr = 0.0064f;

        // PlagueRootBody.FixedUpdate distance threshold squared (0.01f * 0.01f).
        public const float PlagueBodyStopThresholdSqr = 0.0001f;

        // PlagueRootBody.SetAnimatorDirection distance check threshold squared (0.15f * 0.15f).
        public const float PlagueAnimDirThresholdSqr = 0.0225f;

        // ProjectileCore.Update max distance from player squared (20f * 20f = 400f).
        public const float ProjectileDespawnDistSqr = 400f;

        // Staggered 30 Hz cadence for Fmod_DistancePanObjects after the initial forced update.
        public static bool ShouldSkipFmodPanFrame(bool forced, bool hasCached, int frameCount, int stagger)
        {
            return !forced && hasCached && (((frameCount + stagger) & 1) != 0);
        }

        // Skip FMOD parameter writes when both self and player moved by less than 0.05 world units.
        public static bool ShouldSkipFmodPanMove(
            bool forced,
            bool hasCached,
            bool sameHandle,
            float selfDx,
            float selfDy,
            float playerDx,
            float playerDy)
        {
            if (forced || !hasCached || !sameHandle) return false;
            return (selfDx * selfDx + selfDy * selfDy) < FmodPanMoveDeadbandSqr &&
                   (playerDx * playerDx + playerDy * playerDy) < FmodPanMoveDeadbandSqr;
        }

        // Exact math equivalent of MoveOnWaterFX.Update() rotation check (avoids sqrt and Vector3.normalized).
        public static bool ComputeMoveOnWaterRotationZ(float dx, float dy, out float degZ)
        {
            if (dx * dx + dy * dy <= MoveOnWaterThresholdSqr)
            {
                degZ = 0f;
                return false;
            }
            degZ = (float)(Math.Atan2((double)dy, (double)dx) * 57.295780181884766);
            return true;
        }

        // Exact PlagueRootBody.SetFlip sign: +1 for x > 0, -1 for x < 0, 0 for 0 and NaN (matching shipped IL).
        public static int ComputePlagueFlipSign(float x)
        {
            if (x > 0f) return 1;
            if (x < 0f) return -1;
            return 0;
        }

        // Exact PlagueRootBody.LateUpdate() sleep check (compare frame count before touching Animator.enabled).
        public static bool ShouldSleepPlagueAnimator(int frameCount, int animatorWakeFrame)
        {
            return frameCount > animatorWakeFrame;
        }

        // Pure single-pass path-segment interpolation matching PlagueRootBodyManager.GetPositionWithSpacingFromPath.
        public static void SamplePathSpacing(
            float[] xs,
            float[] ys,
            int count,
            float targetDist,
            ref int searchIndex,
            ref float searchDist,
            out float outX,
            out float outY)
        {
            int last = count - 1;
            if (last <= 0)
            {
                outX = count > 0 ? xs[0] : 0f;
                outY = count > 0 ? ys[0] : 0f;
                searchIndex = 0;
                return;
            }
            int idx = searchIndex;
            if (idx < 0) idx = 0;
            if (idx >= last)
            {
                searchIndex = last;
                outX = xs[last];
                outY = ys[last];
                return;
            }
            float px = xs[idx];
            float py = ys[idx];
            while (idx < last)
            {
                float nx = xs[idx + 1];
                float ny = ys[idx + 1];
                float dx = nx - px;
                float dy = ny - py;
                float seg = (float)Math.Sqrt((double)(dx * dx + dy * dy));
                if (searchDist + seg > targetDist)
                {
                    searchIndex = idx;
                    float t = (targetDist - searchDist) / seg;
                    if (t < 0f) t = 0f;
                    else if (t > 1f) t = 1f;
                    outX = px + dx * t;
                    outY = py + dy * t;
                    return;
                }
                searchDist += seg;
                px = nx;
                py = ny;
                idx++;
            }
            searchIndex = last;
            outX = xs[last];
            outY = ys[last];
        }
    }
}
