// Runtime helpers for Rubinite's MIT IL passes (ElideMainThreadLocks, RouteForceFriction, PlotWalkArrives).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Locks.cs (Locks.Enter)
//   - tools/downgrade/compat/Bugs.cs (RootMotion.FrictionStep)
//   - tools/downgrade/compat/Menus.cs (PlotWalk.Step)
// Stripped of all rubinite-vita diagnostics/flags dependencies.

using System;
using System.Collections;
using System.Reflection;
using System.Threading;
using UnityEngine;

namespace RubCompat
{
    public static class Locks
    {
        [ThreadStatic] static bool onMain;
        static volatile bool elideEnabled;

        public static void MarkMainThread(bool elide = true)
        {
            onMain = true;
            elideEnabled = elide;
        }

        // Replacement for Monitor.Enter(obj, ref lockTaken) in Unity main-thread-only singletons.
        // Leaves lockTaken false on the main thread so the compiler's finally block skips Monitor.Exit too.
        public static void Enter(object obj, ref bool lockTaken)
        {
            if (elideEnabled && onMain) return;
            Monitor.Enter(obj, ref lockTaken);
        }
    }

    public static class RubFixes
    {
        // Knockback friction clamp for frames longer than 1 / friction (e.g. > 62.5 ms at friction=16):
        // prevents forceVelocity -= forceVelocity * friction * dt from reversing or exploding on slow frames.
        public static float FrictionStep(float friction)
        {
            float dt = Time.deltaTime;
            if (friction > 0f && dt * friction > 1f) return 1f / friction;
            return dt;
        }

        // PlotWalkArrives: a cutscene walk (MirrorRoom first-run memory) that stops short of its point for 0.5 s
        // snaps onto the plot point so the cutscene doesn't stall.
        const float StallSeconds = 0.5f;
        static Transform target;
        static float closest, since;
        static FieldInfo playerField, plotField;
        static MemberInfo instanceMember;

        public static void PlotWalkStep(object action)
        {
            if (action == null) return;
            try
            {
                if (playerField == null)
                {
                    Type baseType = action.GetType().BaseType;
                    if (baseType == null) return;
                    playerField = baseType.GetField("player", BindingFlags.NonPublic | BindingFlags.Instance);
                    Type core = action.GetType().Assembly.GetType("GamePlayCore");
                    if (core == null) return;
                    instanceMember = (MemberInfo)core.GetProperty("Instance", BindingFlags.Public | BindingFlags.Static)
                        ?? core.GetField("Instance", BindingFlags.Public | BindingFlags.Static);
                    plotField = core.GetField("plotPoint", BindingFlags.Public | BindingFlags.Instance);
                    if (playerField == null || instanceMember == null || plotField == null) return;
                }
                var prop = instanceMember as PropertyInfo;
                object instance = prop != null ? prop.GetValue(null, null) : ((FieldInfo)instanceMember).GetValue(null);
                var plot = instance != null ? plotField.GetValue(instance) as Transform : null;
                var player = playerField.GetValue(action) as Component;
                if (plot == null || player == null) return;

                float distance = Vector2.Distance(player.transform.position, plot.position);
                if (plot != target || distance < closest - 0.01f)
                {
                    target = plot;
                    closest = distance;
                    since = Time.time;
                    return;
                }
                if (distance < 0.05f || Time.time - since < StallSeconds) return;

                Debug.Log("RUB_PLOTWALK stuck " + distance.ToString("F2") + " from " + plot.name + ": put on point");
                player.transform.position = plot.position;
                var body = player.GetComponent<Rigidbody2D>();
                if (body != null) body.position = plot.position;
                closest = 0f;
                since = Time.time;
            }
            catch (Exception e)
            {
                Debug.Log("RUB_PLOTWALK failed: " + e.GetType().Name + " " + e.Message);
                playerField = null;
            }
        }

        // TitleMenu.WarmSaveMenuUI activates SaveMenu for 2 frames right as TransitionsMask begins FadeOut, causing a
        // ~2 s stutter on PS Vita that destroys both the fade-out and the TitleMenu music opening. On Vita, SaveMenu
        // initializes inside CrossFadeMenu when Start Game is pressed instead (PC / deterministic routes unchanged).
        public static bool SkipWarmSaveMenuOnVita()
        {
            return RubFmod.FmodRuntime.IsVita;
        }

        public static IEnumerator EmptyCoroutine()
        {
            yield break;
        }
    }
}
