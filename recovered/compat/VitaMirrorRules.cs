// Pure-C# visibility, capture-budget, and downscaled crop math for RubCompat.VitaHotScriptCuts Mirror cuts.
// Kept free of UnityEngine dependencies so unit tests execute the exact production rules directly.

using System;
using System.Globalization;

namespace RubCompat
{
    public static class VitaMirrorRules
    {
        public const int OriginalOutputSize = 500;
        public const float OriginalPixelsPerUnit = 100f;
        public const int DefaultVitaSize = 192;
        public const int MinMirrorSize = 64;
        public const int MaxMirrorSize = 500;

        // World-unit margins around the active orthographic camera frustum.
        // Mirrors within TightMargin (3.0u, covering even scale=1.0 5.0u mirrors) tick LateUpdate normally;
        // mirrors in (TightMargin..WarmMargin] pre-warm their background capture smoothly before entering view;
        // mirrors beyond WarmMargin are skipped completely (0 LateUpdate icalls, 0 captures, 0 CDRAM).
        public const float TightMargin = 3.0f;
        public const float WarmMargin = 7.0f;

        // Per-frame RenderCameraToSprite() capture caps (each ReadPixels triggers a GXM GPU pipeline sync on Vita).
        public const int WarmCaptureBudgetPerFrame = 2;
        public const int VisibleCaptureBudgetPerFrame = 4;

        public const int VisibilityOffCamera = 0;
        public const int VisibilityWarmMargin = 1;
        public const int VisibilityOnScreen = 2;

        public static int ResolveMirrorSize(bool isVita, string envValue)
        {
            int fallback = isVita ? DefaultVitaSize : OriginalOutputSize;
            if (string.IsNullOrEmpty(envValue)) return fallback;
            int parsed;
            if (!int.TryParse(envValue.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed))
                return fallback;
            if (parsed < MinMirrorSize) return MinMirrorSize;
            if (parsed > MaxMirrorSize) return MaxMirrorSize;
            return parsed;
        }

        // Maps Mirror.BGSize (authored in 500px space at 100 PPU -> 5.0 world units) to an outputSize x outputSize
        // capture, returning the centered ReadPixels sub-rect (x0, y0, cropW, cropH) and matching pixelsPerUnit so
        // world-space size (cropW / ppu == bgSizeX / 100) is preserved without any CPU ClearOutsideCrop loop.
        public static void ComputeMirrorCrop(
            float bgSizeX,
            float bgSizeY,
            int outputSize,
            out int cropW,
            out int cropH,
            out int x0,
            out int y0,
            out float pixelsPerUnit)
        {
            int size = outputSize;
            if (size < MinMirrorSize) size = MinMirrorSize;
            if (size > MaxMirrorSize) size = MaxMirrorSize;
            float scale = (float)size / (float)OriginalOutputSize;
            int cw = (int)Math.Round((double)(bgSizeX * scale));
            int ch = (int)Math.Round((double)(bgSizeY * scale));
            if (cw < 1) cw = 1;
            else if (cw > size) cw = size;
            if (ch < 1) ch = 1;
            else if (ch > size) ch = size;
            cropW = cw;
            cropH = ch;
            x0 = (size - cw) / 2;
            y0 = (size - ch) / 2;
            pixelsPerUnit = OriginalPixelsPerUnit * scale;
        }

        public static int ClassifyMirrorVisibility(
            float mirrorX,
            float mirrorY,
            float camX,
            float camY,
            float camHalfW,
            float camHalfH,
            float tightMargin = TightMargin,
            float warmMargin = WarmMargin)
        {
            float dx = Math.Abs(mirrorX - camX);
            float dy = Math.Abs(mirrorY - camY);
            if (dx <= camHalfW + tightMargin && dy <= camHalfH + tightMargin)
                return VisibilityOnScreen;
            if (dx <= camHalfW + warmMargin && dy <= camHalfH + warmMargin)
                return VisibilityWarmMargin;
            return VisibilityOffCamera;
        }

        public static bool CanCaptureMirror(
            int visibility,
            int capturesThisFrame,
            int warmBudget = WarmCaptureBudgetPerFrame,
            int visibleBudget = VisibleCaptureBudgetPerFrame)
        {
            if (visibility == VisibilityOnScreen)
                return capturesThisFrame < visibleBudget;
            if (visibility == VisibilityWarmMargin)
                return capturesThisFrame < warmBudget;
            return false;
        }

        // Exact reflection-range check matching Mirror.LateUpdate():
        //   playerReflection.position = (playerPos.x, 2 * pivot.position.y - playerPos.y, 0)
        //   center = playerReflection.position + centerOffset
        //   inRange = |center.x - rangeCenter.x| < rangeHalfW && |center.y - rangeCenter.y| < rangeHalfH
        public static bool ComputeMirrorInRange(
            float playerX,
            float playerY,
            float pivotY,
            float centerOffX,
            float centerOffY,
            float rangeCenterX,
            float rangeCenterY,
            float rangeHalfW,
            float rangeHalfH)
        {
            float reflY = pivotY + pivotY - playerY;
            float cx = playerX + centerOffX;
            float cy = reflY + centerOffY;
            return Math.Abs(cx - rangeCenterX) < rangeHalfW &&
                   Math.Abs(cy - rangeCenterY) < rangeHalfH;
        }

        // Pure-C# staggered throttle for static-target SetSortOrderByAnotherSpriteRenderer followers:
        // Only eligible when target has SortOrderSetter.OnlySetOnStart == true and neither target nor self has
        // any dynamic sorting writer. After 2 distinct frames with zero writes and constant order, the follower
        // enters a staggered 1/16th health-check poll (never permanently unregistered). Any SortOrderSetter.OnEnable
        // bumps currentEpoch to wake followers on the same frame, and any observed write or target order change
        // disables throttling for the rest of the current enable cycle.
        public const int StaticSortSettleRequiredFrames = 2;
        public const int StaticSortThrottlePeriod = 16;

        public static bool ShouldPollStaticSortThisFrame(
            bool settled,
            int frame,
            int staggerSlot,
            int currentEpoch,
            int settledEpoch)
        {
            if (!settled) return true;
            if (currentEpoch != settledEpoch) return true;
            return ((frame + staggerSlot) & (StaticSortThrottlePeriod - 1)) == 0;
        }

        public static bool UpdateStaticSortState(
            bool eligible,
            bool wroteThisFrame,
            int order,
            int frame,
            int currentEpoch,
            ref bool settled,
            ref int settleOrder,
            ref int settleFrame,
            ref int stableFrames,
            ref int settledEpoch)
        {
            if (!eligible)
            {
                settled = false;
                return false;
            }

            if (settled)
            {
                if (wroteThisFrame || order != settleOrder)
                {
                    settled = false;
                    stableFrames = 0;
                    return false;
                }
                settledEpoch = currentEpoch;
                settleFrame = frame;
                return true;
            }

            if (wroteThisFrame)
            {
                if (stableFrames > 0)
                    return false; // External writer changed sortingOrder after initial sync -> stay full-rate.
                settleOrder = order;
                settleFrame = frame;
                stableFrames = 0;
                return true;
            }

            if (settleFrame < 0)
            {
                settleOrder = order;
                settleFrame = frame;
                stableFrames = 0;
                return true;
            }

            if (frame == settleFrame)
                return true;

            if (order != settleOrder)
                return false; // Target's sortingOrder changed despite OnlySetOnStart -> stay full-rate.

            settleFrame = frame;
            stableFrames++;
            if (stableFrames >= StaticSortSettleRequiredFrames)
            {
                settled = true;
                settledEpoch = currentEpoch;
            }
            return true;
        }

        // Exclusive MPB ownership check for MaterialPropertyAnimator optimizations:
        // Only when a single MaterialPropertyAnimator targets the renderer and no external MPB/flash/fire/mask
        // writer shares it may we skip redundant MPB writes, clear the block, or swap an idle-glitch clone.
        public static bool IsMaterialPropertyAnimatorExclusive(
            int activeMpasOnRenderer,
            int rendererMpaComponentCount,
            bool hadExternalPropertyBlock,
            bool hasSpriteFlasher,
            bool hasFireFx,
            bool hasOtherMpbWriter = false)
        {
            return activeMpasOnRenderer <= 1 &&
                   rendererMpaComponentCount <= 1 &&
                   !hadExternalPropertyBlock &&
                   !hasSpriteFlasher &&
                   !hasFireFx &&
                   !hasOtherMpbWriter;
        }
    }
}
