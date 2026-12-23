// Pure-C# WorldSpace Canvas sleep and ImageColorSetter write-on-change rules for VitaBossScriptCuts.
// Kept free of UnityEngine dependencies so unit tests compile and execute the exact production rules directly.

namespace RubCompat
{
    public static partial class VitaBossScriptCuts
    {
        // A FocusItem's WorldSpace Canvas draws only UI Images under Bar_States (Normal/Pause, whose parent
        // Bar_States is deactivated by FocusBar_Idle whenever RingState == Idle (0) and whose alpha is driven
        // by FocusItem.alpha) and Finish (active only while finish.activeSelf). Icon/Count/MiddleCrystal are
        // SpriteRenderers and FX are ParticleSystemRenderers (unaffected by Canvas.enabled).
        // When finish is inactive and either alpha <= 0 or (ringState == Idle && focusFillAmount <= 0),
        // every UI element on the Canvas renders 0 visible pixels and the Canvas can safely sleep.
        public static bool ShouldFocusItemCanvasBeEnabled(
            float alpha,
            float focusFillAmount,
            int ringState,
            bool finishActive)
        {
            if (finishActive) return true;
            if (alpha <= 0f) return false;
            return ringState != 0 || focusFillAmount > 0f;
        }

        // A WorldSpace BossUI Canvas (such as per-body boss/puppet health bars) can sleep only when it is
        // explicitly hidden (`alwaysHide`) or driven to alpha <= 0 by an attached Animator while not fading in.
        // WorldSpace BossUIs without an Animator keep alpha == 0 while actively visible and MUST stay enabled.
        public static bool ShouldWorldBossUiCanvasBeEnabled(
            bool isWorldSpace,
            bool alwaysHide,
            bool hasAnimator,
            float alpha,
            float hideSpeed)
        {
            if (!isWorldSpace) return true;
            if (alwaysHide) return false;
            if (hasAnimator && alpha <= 0f && hideSpeed <= 0f) return false;
            return true;
        }

        // Current-value compare for ImageColorSetter.LateUpdate: write Image.color only when the target's
        // current RGBA differs from the desired RGBA so unchanged images never dirty Canvas meshes.
        public static bool ShouldWriteImageColor(
            float curR, float curG, float curB, float curA,
            float wantR, float wantG, float wantB, float wantA)
        {
            return curR != wantR || curG != wantG || curB != wantB || curA != wantA;
        }
    }
}
