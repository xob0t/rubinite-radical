// Vita game-level performance runtime controls for Rubinite on Radical.
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/FrameCosts.cs (FixedStep, StepTicks, SkipIdleUniTask)
//   - tools/downgrade/compat/Locks.cs (main-thread singleton lock elision activation)
//
// Defaults:
//   - PS Vita (Radical.Runtime.Target() == "vita"):
//       RUBINITE_FIXED_STEP=auto      (moving-average fixed step in [0.016, 1/30] s, with scaled step counters)
//       RUBINITE_FPS=game             (honor game's FrameRateMode VSync = 60 fps; set 30 for opt-in half-vsync)
//       RUBINITE_UNITASK_IDLE=skip    (idle PlayerLoopRunners skip their 3 Monitor locks/frame)
//       RUBINITE_ELIDE_LOCKS=1        (Locks.MarkMainThread(true) for PugTool/InControl singletons)
//   - PC (or unknown target): all cuts OFF (game defaults, byte-identical to unpatched PC)
//       RUBINITE_FIXED_STEP=game, RUBINITE_FPS=game, RUBINITE_UNITASK_IDLE=run, RUBINITE_ELIDE_LOCKS=0
//
// Any cut can be overridden on any platform with its RUBINITE_* env var for A/B measurement.
// VitaPerf.Install() is prepended to ApplicationCore.Awake by recovered/passes/VitaPerf.cs.

using System;
using System.Globalization;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaPerf
    {
        static bool s_Installed;
        static bool s_IsVita;

        // Fixed step (RouteFixedStep + ScaleStepCounters)
        static bool s_AutoStep;
        static float s_FixedStep = 0.016f;
        static float s_AutoMax = 1f / 30f;
        static float s_FrameAverage = 0.016f;
        static int s_StepFrame = -1;
        static float s_TickTime = -1f;
        static float s_TickCarry;
        static int s_StepTicks = 1;

        // Frame rate pacing (HoldFrameRate)
        // 0 = game, 30 = vSyncCount 2, 60 = vSyncCount 1
        static int s_FpsMode;

        // UniTask idle runner skip (SkipIdleUniTaskRunners)
        static bool s_SkipIdleUniTask;

        // Main-thread singleton lock elision (RubCompat.Locks)
        static bool s_ElideLocks;

        // Real-time perfect-dodge window (FixPerfectDodgeWindow)
        // Replaces fixed-step tick counting in DashAction / CheckHurtPerfectDodgeTime when VitaPerf's
        // widened fixed step or Vita's low frame rate would otherwise collapse the late-dodge window
        // and quantize the early window. Default ON on Vita or whenever fixed_step != game; OFF on PC default.
        static bool s_RealTimePerfectDodge;
        static bool s_RealTimePerfectDodgeOverrideSet;
        static bool s_RealTimePerfectDodgeOverride;
        static int s_PdClockFrame = -1;
        static double s_PdClock;
        static double s_PdPrevClock;
        static double s_DashEnterClock = -1000.0;
        static double s_HurtCheckStartClock = -1000.0;
        static PlayerCore s_CachedDashPlayer;
        static DashAction s_CachedDashAction;

        // Engagement counters (logged in diagnostics/summaries to prove cuts actually ran)
        internal static int FixedStepCalls;
        internal static int StepTickCalls;
        internal static int UniTaskChecks;
        internal static int PerfectDodgeChecks;

        public static bool IsVita
        {
            get
            {
                if (!s_Installed) Install();
                return s_IsVita;
            }
        }

        static bool DetectVita()
        {
            try
            {
                return string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase);
            }
            catch
            {
                return false;
            }
        }

        internal static string ReadEnv(string rubiniteName, string radicalName)
        {
            string val = Environment.GetEnvironmentVariable(rubiniteName);
            if (!string.IsNullOrEmpty(val)) return val.Trim();
            val = Environment.GetEnvironmentVariable(radicalName);
            if (!string.IsNullOrEmpty(val)) return val.Trim();
            return null;
        }

        static string EnvOrDefault(string rubiniteName, string radicalName, string vitaDefault, string pcDefault)
        {
            string val = ReadEnv(rubiniteName, radicalName);
            if (!string.IsNullOrEmpty(val)) return val;
            return s_IsVita ? vitaDefault : pcDefault;
        }

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            s_IsVita = DetectVita();

            string stepVal = EnvOrDefault("RUBINITE_FIXED_STEP", "RADICAL_GAME_FIXED_STEP", "auto", "game");
            SetFixedStepMode(stepVal);

            string fpsVal = EnvOrDefault("RUBINITE_FPS", "RADICAL_GAME_FPS", "game", "game");
            SetFpsMode(fpsVal);

            string uniVal = EnvOrDefault("RUBINITE_UNITASK_IDLE", "RADICAL_GAME_UNITASK_IDLE", "skip", "run");
            SetSkipIdleUniTask(string.Equals(uniVal, "skip", StringComparison.OrdinalIgnoreCase) || uniVal == "1");

            string locksVal = EnvOrDefault("RUBINITE_ELIDE_LOCKS", "RADICAL_GAME_ELIDE_LOCKS", "1", "0");
            SetElideLocks(locksVal == "1" || string.Equals(locksVal, "on", StringComparison.OrdinalIgnoreCase) ||
                          string.Equals(locksVal, "true", StringComparison.OrdinalIgnoreCase));

            string pdVal = ReadEnv("RUBINITE_PERFECT_DODGE_RT", "RADICAL_GAME_PERFECT_DODGE_RT");
            if (!string.IsNullOrEmpty(pdVal))
            {
                s_RealTimePerfectDodgeOverrideSet = true;
                s_RealTimePerfectDodgeOverride = pdVal == "1" ||
                    string.Equals(pdVal, "on", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(pdVal, "true", StringComparison.OrdinalIgnoreCase);
            }
            UpdatePerfectDodgeMode();
            SceneManager.sceneLoaded += OnSceneLoaded;

            Debug.Log("RUB_PERF install target=" + (s_IsVita ? "vita" : "pc") +
                      " fixed_step=" + DescribeFixedStep() +
                      " fps=" + DescribeFps() +
                      " unitask_idle=" + (s_SkipIdleUniTask ? "skip" : "run") +
                      " elide_locks=" + (s_ElideLocks ? "1" : "0") +
                      " pd_rt=" + (s_RealTimePerfectDodge ? "1" : "0"));

            // TEST-ONLY: activate fight benchmark only when RUBINITE_BENCH_SCENE / RADICAL_GAME_BENCH_SCENE is set.
            string benchScene = ReadEnv("RUBINITE_BENCH_SCENE", "RADICAL_GAME_BENCH_SCENE");
            if (!string.IsNullOrEmpty(benchScene))
                RubFightBench.Install(benchScene);
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            s_DashEnterClock = -1000.0;
            s_HurtCheckStartClock = -1000.0;
            s_CachedDashPlayer = null;
            s_CachedDashAction = null;
        }

        static void UpdatePerfectDodgeMode()
        {
            if (s_RealTimePerfectDodgeOverrideSet)
                s_RealTimePerfectDodge = s_RealTimePerfectDodgeOverride;
            else
                s_RealTimePerfectDodge = s_IsVita || s_AutoStep || Math.Abs(s_FixedStep - 0.016f) >= 1e-6f;
        }

        static double AdvancePerfectDodgeClock()
        {
            int frame = Time.frameCount;
            if (frame != s_PdClockFrame)
            {
                s_PdPrevClock = s_PdClock;
                if (s_PdClockFrame >= 0 && Time.timeScale > 0f)
                    s_PdClock += Mathf.Min(Time.unscaledDeltaTime, 0.1f);
                s_PdClockFrame = frame;
            }
            return s_PdClock;
        }

        static DashAction FindDashAction(PlayerCore player)
        {
            if (player == null) return null;
            if (object.ReferenceEquals(s_CachedDashPlayer, player) && s_CachedDashAction != null)
                return s_CachedDashAction;
            s_CachedDashPlayer = player;
            s_CachedDashAction = null;
            var actions = player.switchActions;
            if (actions != null)
            {
                for (int i = 0; i < actions.Count; i++)
                {
                    var dash = actions[i] as DashAction;
                    if (dash != null)
                    {
                        s_CachedDashAction = dash;
                        break;
                    }
                }
            }
            return s_CachedDashAction;
        }

        static bool CheckPerfectDashRealTime(PlayerCore player, int windowSteps, int hurtWindowSteps)
        {
            double now = AdvancePerfectDodgeClock();
            // 1. Early dash: DashAction.Enter() ran within windowSteps * 0.016 s (default 128 ms, plus
            //    any Story Mode assist or talisman bonus), free of StepTicks quantization.
            double dashElapsed = now - s_DashEnterClock;
            if (dashElapsed >= 0.0 && dashElapsed < windowSteps * 0.016 - 1e-5)
                return true;

            // 2. Late reaction dodge: GamePlayCore.Update (-470) runs before InControlManager.Update (-100)
            //    and ApplicationCore.Update (0), so a Dash pressed on frame F only enters DashAction.Enter()
            //    on frame F+1 Update (after F+1 FixedUpdate). At 22-30 fps or widened fixedDeltaTime,
            //    CheckHurtPerfectDodgeTime's WaitForFixedUpdate loop otherwise expires before seeing it.
            //    If the player pressed Dash on frame F (dashWasPressed.FalseTimer == 0) within the PC-60-fps
            //    press grace window (< (hurtWindowSteps - 1) * 0.016 s, 48 ms default) and DashAction.Trigger()
            //    allows dashing, honor the press immediately while keeping WaitForFixedUpdate and BeHurt timing intact.
            if (player != null && player.dashWasPressed != null &&
                player.dashWasPressed.FalseTimer < 0.001f && hurtWindowSteps > 0)
            {
                double pressClock = (now > s_HurtCheckStartClock + 1e-9) ? s_PdPrevClock : now;
                double pressElapsed = pressClock - s_HurtCheckStartClock;
                if (pressElapsed >= -1e-5 && pressElapsed < (hurtWindowSteps - 1) * 0.016 - 1e-5)
                {
                    DashAction dash = FindDashAction(player);
                    if (dash != null && dash.Trigger())
                    {
                        var app = PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance;
                        if (app != null && app.controller != null)
                        {
                            Vector2 dir = app.controller.MoveDirection();
                            if (dir.sqrMagnitude > 0.0001f)
                            {
                                player.SetDirection(dir, false);
                                player.SetFlipX(dir.x >= 0f);
                            }
                        }
                        player.dashWasPressed.ExtendFalseTime();
                        s_DashEnterClock = now;
                        return true;
                    }
                }
            }
            return false;
        }

        internal static void SetFixedStepMode(string mode)
        {
            s_AutoStep = false;
            s_FixedStep = 0.016f;
            s_FrameAverage = 0.016f;
            s_StepFrame = -1;
            s_TickTime = -1f;
            s_TickCarry = 0f;
            s_StepTicks = 1;
            s_PdClockFrame = -1;
            s_DashEnterClock = -1000.0;
            s_HurtCheckStartClock = -1000.0;
            if (string.IsNullOrEmpty(mode) || string.Equals(mode, "game", StringComparison.OrdinalIgnoreCase))
            {
                // Leave Unity's TimeManager fixedDeltaTime (0.02 s / 50 Hz) untouched until TimeScaleManager runs.
                UpdatePerfectDodgeMode();
                return;
            }
            if (string.Equals(mode, "auto", StringComparison.OrdinalIgnoreCase))
            {
                s_AutoStep = true;
                s_FrameAverage = s_IsVita ? s_AutoMax : 0.016f;
                UpdatePerfectDodgeMode();
                return;
            }
            float hz;
            if (float.TryParse(mode, NumberStyles.Float, CultureInfo.InvariantCulture, out hz) && hz >= 10f && hz <= 120f)
            {
                s_FixedStep = 1f / hz;
                Time.fixedDeltaTime = s_FixedStep * Mathf.Clamp01(Time.timeScale > 0f ? Time.timeScale : 1f);
            }
            UpdatePerfectDodgeMode();
        }

        internal static string DescribeFixedStep()
        {
            if (s_AutoStep) return "auto(max=" + s_AutoMax.ToString("F4", CultureInfo.InvariantCulture) + ")";
            if (Math.Abs(s_FixedStep - 0.016f) < 1e-6f) return "game";
            return s_FixedStep.ToString("F4", CultureInfo.InvariantCulture);
        }

        internal static void SetFpsMode(string mode)
        {
            if (string.Equals(mode, "30", StringComparison.OrdinalIgnoreCase))
                s_FpsMode = 30;
            else if (string.Equals(mode, "60", StringComparison.OrdinalIgnoreCase))
                s_FpsMode = 60;
            else
                s_FpsMode = 0;

            if (s_FpsMode == 30)
            {
                QualitySettings.vSyncCount = 2;
                Application.targetFrameRate = -1;
            }
            else if (s_FpsMode == 60)
            {
                QualitySettings.vSyncCount = 1;
                Application.targetFrameRate = -1;
            }
        }

        internal static string DescribeFps()
        {
            if (s_FpsMode == 30) return "30(vsync=2)";
            if (s_FpsMode == 60) return "60(vsync=1)";
            return "game";
        }

        internal static void SetSkipIdleUniTask(bool skip)
        {
            s_SkipIdleUniTask = skip;
        }

        internal static void SetElideLocks(bool elide)
        {
            s_ElideLocks = elide;
            Locks.MarkMainThread(elide);
        }

        // Called by TimeScaleManager.Update in place of literal 0.016f (RouteFixedStep pass).
        public static float FixedStep()
        {
            if (!s_Installed) Install();
            FixedStepCalls++;
            if (s_RealTimePerfectDodge)
                AdvancePerfectDodgeClock();
            if (!s_AutoStep) return s_FixedStep;
            int frame = Time.frameCount;
            if (frame != s_StepFrame)
            {
                s_StepFrame = frame;
                float dt = Mathf.Min(Time.unscaledDeltaTime, 0.1f);
                s_FrameAverage += (dt - s_FrameAverage) * 0.125f;
            }
            return Mathf.Clamp(s_FrameAverage, 0.016f, s_AutoMax);
        }

        // Called by the step-counted fields/coroutines in place of +1 (ScaleStepCounters pass).
        // Returns the step's length at timeScale 1 in 0.016 s units with fractional carry; every counter
        // in the same FixedUpdate step (same Time.time, which Unity and Radical return as fixedTime in
        // FixedUpdate) receives the same integer tick count.
        public static int StepTicks()
        {
            if (!s_Installed) Install();
            StepTickCalls++;
            if (!s_AutoStep && Math.Abs(s_FixedStep - 0.016f) < 1e-6f) return 1;
            float ft = Time.time;
            if (ft != s_TickTime)
            {
                s_TickTime = ft;
                float step = s_AutoStep ? Mathf.Clamp(s_FrameAverage, 0.016f, s_AutoMax) : s_FixedStep;
                s_TickCarry += step / 0.016f;
                s_StepTicks = Mathf.Max(1, (int)s_TickCarry);
                s_TickCarry = Mathf.Max(0f, s_TickCarry - s_StepTicks);
            }
            return s_StepTicks;
        }

        // Called by DataSaver.ApplyFrameRateMode in place of QualitySettings.set_vSyncCount (HoldFrameRate pass).
        public static void SetVSyncCount(int count)
        {
            if (!s_Installed) Install();
            if (s_FpsMode == 30) QualitySettings.vSyncCount = 2;
            else if (s_FpsMode == 60) QualitySettings.vSyncCount = 1;
            else QualitySettings.vSyncCount = count;
        }

        // Called by DataSaver.ApplyFrameRateMode in place of Application.set_targetFrameRate (HoldFrameRate pass).
        public static void SetTargetFrameRate(int fps)
        {
            if (!s_Installed) Install();
            if (s_FpsMode == 30 || s_FpsMode == 60) Application.targetFrameRate = -1;
            else Application.targetFrameRate = fps;
        }

        // Called at the start of Cysharp.Threading.Tasks.Internal.PlayerLoopRunner.RunCore (SkipIdleUniTaskRunners pass).
        public static bool SkipIdleUniTask()
        {
            if (!s_Installed) Install();
            UniTaskChecks++;
            return s_SkipIdleUniTask;
        }

        // Called right after DashAction.Enter sets player.perfectDashFrameCount = 0 (FixPerfectDodgeWindow pass).
        public static void OnDashEnter()
        {
            if (!s_Installed) Install();
            if (s_RealTimePerfectDodge)
                s_DashEnterClock = AdvancePerfectDodgeClock();
        }

        // Called in place of `i = 0` before PlayerCore.CheckHurtPerfectDodgeTime's wait loop.
        public static int BeginPerfectDodgeCheck()
        {
            if (!s_Installed) Install();
            PerfectDodgeChecks++;
            if (s_RealTimePerfectDodge)
                s_HurtCheckStartClock = AdvancePerfectDodgeClock();
            return 0;
        }

        // Called in place of `perfectDashFrameCount < (perfectDashFrameInDashStart + perfectDodgeFrameInHurtStart)`.
        public static bool PerfectDashInWindow(int perfectDashFrameCount, int windowSteps, PlayerCore player)
        {
            if (!s_Installed) Install();
            if (!s_RealTimePerfectDodge)
                return perfectDashFrameCount < windowSteps;
            int hurtSteps = (player != null && player.Attr != null) ? player.Attr.perfectDodgeFrameInHurtStart : 4;
            return CheckPerfectDashRealTime(player, windowSteps, hurtSteps);
        }

        // Called right at CheckHurtPerfectDodgeTime's loop exit (before isPerfectDodgeChecking = false / BeHurt).
        // Gives the final WaitForFixedUpdate step that timed out the loop one last real-time check so a Dash
        // pressed on frame H+1 (still inside the 48 ms late grace window at 22-30 fps) is caught without
        // altering WaitForFixedUpdate count or BeHurt frame/phase when the player does not dash.
        public static bool FinalPerfectDodgeCheck(PlayerCore player, bool alreadySucceeded)
        {
            if (alreadySucceeded) return true;
            if (!s_Installed) Install();
            if (!s_RealTimePerfectDodge || player == null || player.state == PlayerCore.State.Dead)
                return false;
            PlayerAttr attr = player.Attr;
            if (attr == null || attr.perfectDodgeFrameInHurtStart <= 0)
                return false;
            int windowSteps = attr.perfectDashFrameInDashStart + attr.perfectDodgeFrameInHurtStart;
            return CheckPerfectDashRealTime(player, windowSteps, attr.perfectDodgeFrameInHurtStart);
        }
    }
}
