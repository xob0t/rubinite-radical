// FocusItem transition-state predicate for VitaBossScriptCuts.
// Partial of VitaBossScriptCuts kept decoupled from scene/game types so unit tests compile and exercise
// the exact production implementation directly (C# 5, zero reflection).

namespace RubCompat
{
    public static partial class VitaBossScriptCuts
    {
        // Exact switch cases handled by FocusItem.HandleTransitionAnimationComplete() (IL_0058..IL_0213):
        // states 4, 5, 7, 8, 11, 13. All other FocusItemIconAnimationType values return immediately without
        // effect, so checking this before isTimeOverCurrentAnimationLength avoids 4 Animator icalls/frame/FocusItem.
        public static bool IsFocusIconTransitionState(int animState)
        {
            return animState == 4 || animState == 5 || animState == 7 ||
                   animState == 8 || animState == 11 || animState == 13;
        }
    }
}
