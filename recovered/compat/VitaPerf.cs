// Vita game-level performance runtime controls for Rubinite on Radical.
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/FrameCosts.cs (FixedStep, StepTicks, SkipIdleUniTask)
//   - tools/downgrade/compat/Locks.cs (main-thread singleton lock elision activation)
//
// Defaults:
//   - PS Vita (Radical.Runtime.Target() == "vita"): all cuts ON
//       RUBINITE_FIXED_STEP=auto      (moving-average fixed step in [0.016, 1/30] s, with scaled step counters)
//       RUBINITE_FPS=60               (full-vsync vSyncCount = 1, targetFrameRate = -1; set 30 for half-vsync)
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

        // Engagement counters (logged in diagnostics/summaries to prove cuts actually ran)
        internal static int FixedStepCalls;
        internal static int StepTickCalls;
        internal static int UniTaskChecks;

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

            string fpsVal = EnvOrDefault("RUBINITE_FPS", "RADICAL_GAME_FPS", "60", "game");
            SetFpsMode(fpsVal);

            string uniVal = EnvOrDefault("RUBINITE_UNITASK_IDLE", "RADICAL_GAME_UNITASK_IDLE", "skip", "run");
            SetSkipIdleUniTask(string.Equals(uniVal, "skip", StringComparison.OrdinalIgnoreCase) || uniVal == "1");

            string locksVal = EnvOrDefault("RUBINITE_ELIDE_LOCKS", "RADICAL_GAME_ELIDE_LOCKS", "1", "0");
            SetElideLocks(locksVal == "1" || string.Equals(locksVal, "on", StringComparison.OrdinalIgnoreCase) ||
                          string.Equals(locksVal, "true", StringComparison.OrdinalIgnoreCase));

            Debug.Log("RUB_PERF install target=" + (s_IsVita ? "vita" : "pc") +
                      " fixed_step=" + DescribeFixedStep() +
                      " fps=" + DescribeFps() +
                      " unitask_idle=" + (s_SkipIdleUniTask ? "skip" : "run") +
                      " elide_locks=" + (s_ElideLocks ? "1" : "0"));

            // TEST-ONLY: activate fight benchmark only when RUBINITE_BENCH_SCENE / RADICAL_GAME_BENCH_SCENE is set.
            string benchScene = ReadEnv("RUBINITE_BENCH_SCENE", "RADICAL_GAME_BENCH_SCENE");
            if (!string.IsNullOrEmpty(benchScene))
                RubFightBench.Install(benchScene);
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
            if (string.IsNullOrEmpty(mode) || string.Equals(mode, "game", StringComparison.OrdinalIgnoreCase))
            {
                Time.fixedDeltaTime = 0.016f * Mathf.Clamp01(Time.timeScale > 0f ? Time.timeScale : 1f);
                return;
            }
            if (string.Equals(mode, "auto", StringComparison.OrdinalIgnoreCase))
            {
                s_AutoStep = true;
                s_FrameAverage = s_IsVita ? s_AutoMax : 0.016f;
                return;
            }
            float hz;
            if (float.TryParse(mode, NumberStyles.Float, CultureInfo.InvariantCulture, out hz) && hz >= 10f && hz <= 120f)
            {
                s_FixedStep = 1f / hz;
                Time.fixedDeltaTime = s_FixedStep * Mathf.Clamp01(Time.timeScale > 0f ? Time.timeScale : 1f);
            }
        }

        internal static string DescribeFixedStep()
        {
            if (s_AutoStep) return "auto(max=" + s_AutoMax.ToString("F4", CultureInfo.InvariantCulture) + ")";
            if (Math.Abs(s_FixedStep - 0.016f) < 1e-6f) return "game(0.0160)";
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

        // Called by the 9 step-counted fields/coroutines in place of +1 (ScaleStepCounters pass).
        // Returns the step's length at timeScale 1 in 0.016 s units with fractional carry; every counter
        // in the same FixedUpdate step (same Time.fixedTime) receives the same integer tick count.
        public static int StepTicks()
        {
            if (!s_Installed) Install();
            StepTickCalls++;
            if (!s_AutoStep && Math.Abs(s_FixedStep - 0.016f) < 1e-6f) return 1;
            float ft = Time.fixedTime;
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
    }
}
