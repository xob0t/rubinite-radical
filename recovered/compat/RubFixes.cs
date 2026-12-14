// Runtime helpers for Rubinite's MIT IL passes (ElideMainThreadLocks, RouteForceFriction, PlotWalkArrives, BindDummyShadow).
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
        // The campfire shadow follows the dummy while the player is hidden. Some dialogue
        // dummies omit that reference, but their renderer still has the usual Shadow sibling.
        public static void BindDummyShadow(IDummyPlayer dummy)
        {
            if (dummy.shadow != null || dummy.spriteRenderer == null) return;
            Transform art = dummy.spriteRenderer.transform.parent;
            if (art != null) dummy.shadow = art.Find("Shadow");
        }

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

        // TitleMenu.Start starts WarmSaveMenuUI, the game's own warm-up: from the next frame it activates SaveMenu,
        // invisible, for 2 frames (so the menu is laid out and drawn once), then deactivates it and puts back the save
        // slot the title shows, so the slots' Awake (each save's flags, the data overviews they read) and the menu's
        // first draw don't land on its first open. On PS Vita that is seconds of work with saved games, and it fell on
        // the first frames the TitleMenu shows. On Vita it all runs in the scene load's own frame: the activation inside
        // Start, the rest at that frame's end, after the menu has been drawn once (PC / deterministic routes unchanged).
        static bool warmingInLoad;

        public static Coroutine StartWarmSaveMenu(MonoBehaviour host, IEnumerator warm)
        {
            if (!RubFmod.FmodRuntime.IsVita || warm == null) return host.StartCoroutine(warm);
            // WarmSaveMenuUI: `yield return null`, activate, `yield return null` twice, deactivate and restore. Its
            // yields are only frames, so its steps can run back to back.
            if (!StepWarmSaveMenu(warm) || !StepWarmSaveMenu(warm)) return null;
            return host.StartCoroutine(FinishWarmSaveMenu(warm));
        }

        static IEnumerator FinishWarmSaveMenu(IEnumerator warm)
        {
            yield return new WaitForEndOfFrame();
            while (StepWarmSaveMenu(warm)) { }
        }

        static bool StepWarmSaveMenu(IEnumerator warm)
        {
            warmingInLoad = true;
            try
            {
                return warm.MoveNext();
            }
            finally
            {
                warmingInLoad = false;
            }
        }

        // WarmSaveMenuUI puts the save slot back only when no level load is running, which the game's own timing (three
        // frames after the TitleMenu loads) meets. Run in the TitleMenu's load, it must still put it back.
        public static bool WarmSaveMenuLoading(bool isLoading)
        {
            return isLoading && !warmingInLoad;
        }

        // Whether WarmSaveMenuUI is running in the TitleMenu's load (its restore then keeps a cutscene Start began).
        public static bool WarmSaveMenuInLoad()
        {
            return warmingInLoad;
        }
    }
}
