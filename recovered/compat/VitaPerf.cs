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
//       RUBINITE_STEP_DEBT=absorb     (a hit-stop's first frame takes the fixed time already owed in one step, not
//                                     in up to 1/timeScale steps of 0.016 * timeScale: see FixedStep)
//   - PC (or unknown target): all cuts OFF (game defaults, byte-identical to unpatched PC)
//       RUBINITE_FIXED_STEP=game, RUBINITE_FPS=game, RUBINITE_UNITASK_IDLE=run, RUBINITE_ELIDE_LOCKS=0,
//       RUBINITE_STEP_DEBT=game
//
// Any cut can be overridden on any platform with its RUBINITE_* env var for A/B measurement.
// VitaPerf.Install() is prepended to ApplicationCore.Awake by recovered/passes/VitaPerf.cs.

using System;
using System.Collections.Generic;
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
        static double s_TickTime = -1.0;
        static float s_TickCarry;
        static int s_StepTicks = 1;

        // Frame rate pacing (HoldFrameRate)
        // 0 = game, 30 = vSyncCount 2, 60 = vSyncCount 1
        static int s_FpsMode;

        // UniTask idle runner skip (SkipIdleUniTaskRunners)
        static bool s_SkipIdleUniTask;

        // Hit-stop step debt (FixedStep): absorb the fixed time owed when the step shrinks with timeScale
        static bool s_AbsorbStepDebt;

        // Main-thread singleton lock elision (RubCompat.Locks)
        static bool s_ElideLocks;

        // Real-time perfect-dodge window (FixPerfectDodgeWindow)
        // Replaces fixed-step tick counting in DashAction / CheckHurtPerfectDodgeTime when VitaPerf's
        // widened fixed step or Vita's low frame rate would otherwise collapse the late-dodge window
        // and quantize the early window. Default ON on Vita or whenever fixed_step != game; OFF on PC default.
        //
        // Clock & reset semantics:
        //   - s_PdClock advances by raw (unclamped) Time.unscaledDeltaTime once per unpaused frame
        //     (Time.timeScale > 0), so >100 ms hitches age windows accurately.
        //   - When Time.timeScale <= 0 (paused), s_PdClock freezes and OnInputSampled ignores pause-menu
        //     inputs; the first frame after unpausing clears s_PdPaused without counting paused time.
        //   - Timing state is stored per PlayerCore instance (keyed by GetInstanceID()), cleared on
        //     PlayerCore.Init() and LoadSceneMode.Single only (additive scene loads preserve persistent players).
        //   - Eligibility is only ever granted for dashes accepted by the normal PlayerCore.Process()
        //     sorted action selector (DashAction.Enter()), never by bypassing action priorities.
        sealed class PlayerDodgeState
        {
            public PlayerCore Player;
            public double DashEnterClock = double.NegativeInfinity;
            public int DashEnterFrame = -1;
            public int DashEnterSelectorPass = -1;
            public double DashAcceptedPressClock = double.NegativeInfinity;
            public double DashAcceptedPressMidClock = double.NegativeInfinity;
            public int DashAcceptedPressFrame = -1;
            public int DashAcceptedPressSelectorPass = -1;

            public double LastPressClock = double.NegativeInfinity;
            public double LastPressMidClock = double.NegativeInfinity;
            public int LastPressFrame = -1;
            public int LastPressSelectorPass = -1;

            public int SelectorPassCount;

            public bool HurtActive;
            public double HurtImpactClock = double.NegativeInfinity;
            public int HurtImpactFrame = -1;
        }

        static bool s_RealTimePerfectDodge;
        static bool s_RealTimePerfectDodgeOverrideSet;
        static bool s_RealTimePerfectDodgeOverride;
        static int s_PdClockFrame = -1;
        static double s_PdClock;
        static double s_PdFrameDt;
        static bool s_PdPaused;
        static readonly Dictionary<int, PlayerDodgeState> s_PlayerStates = new Dictionary<int, PlayerDodgeState>();

        // Engagement counters (logged in diagnostics/summaries to prove cuts actually ran)
        internal static int FixedStepCalls;
        internal static int StepDebtAbsorbed;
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

            FrameClock.Install();

            string stepVal = EnvOrDefault("RUBINITE_FIXED_STEP", "RADICAL_GAME_FIXED_STEP", "auto", "game");
            SetFixedStepMode(stepVal);

            string fpsVal = EnvOrDefault("RUBINITE_FPS", "RADICAL_GAME_FPS", "game", "game");
            SetFpsMode(fpsVal);

            string uniVal = EnvOrDefault("RUBINITE_UNITASK_IDLE", "RADICAL_GAME_UNITASK_IDLE", "skip", "run");
            SetSkipIdleUniTask(string.Equals(uniVal, "skip", StringComparison.OrdinalIgnoreCase) || uniVal == "1");

            string locksVal = EnvOrDefault("RUBINITE_ELIDE_LOCKS", "RADICAL_GAME_ELIDE_LOCKS", "1", "0");
            SetElideLocks(locksVal == "1" || string.Equals(locksVal, "on", StringComparison.OrdinalIgnoreCase) ||
                          string.Equals(locksVal, "true", StringComparison.OrdinalIgnoreCase));

            string debtVal = EnvOrDefault("RUBINITE_STEP_DEBT", "RADICAL_GAME_STEP_DEBT", "absorb", "game");
            s_AbsorbStepDebt = string.Equals(debtVal, "absorb", StringComparison.OrdinalIgnoreCase) || debtVal == "1";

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
                      " step_debt=" + (s_AbsorbStepDebt ? "absorb" : "game") +
                      " pd_rt=" + (s_RealTimePerfectDodge ? "1" : "0"));

            // TEST-ONLY: activate fight benchmark only when RUBINITE_BENCH_SCENE / RADICAL_GAME_BENCH_SCENE is set.
            string benchScene = ReadEnv("RUBINITE_BENCH_SCENE", "RADICAL_GAME_BENCH_SCENE");
            if (!string.IsNullOrEmpty(benchScene))
                RubFightBench.Install(benchScene);
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            // Additive loads keep the persistent PlayerCore alive; only clear on single-scene loads.
            if (mode == LoadSceneMode.Single)
            {
                s_PlayerStates.Clear();
                s_TickTime = -1.0;
            }
        }

        static bool IsGameplayPaused()
        {
            if (Time.timeScale <= 0f) return true;
            if (s_PlayerStates.Count == 0) return false;
            try
            {
                GamePlayCore gpc = GamePlayCore.Instance;
                if (gpc != null && gpc.timeEffectManager != null && gpc.timeEffectManager.pause)
                    return true;
            }
            catch
            {
            }
            return false;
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
            int frame = FrameClock.Count;
            if (frame != s_PdClockFrame)
            {
                bool paused = IsGameplayPaused();
                if (paused)
                {
                    s_PdPaused = true;
                    s_PdFrameDt = 0.0;
                }
                else
                {
                    double dt = 0.0;
                    if (s_PdClockFrame >= 0 && !s_PdPaused)
                    {
                        float udt = Time.unscaledDeltaTime;
                        if (udt > 0f)
                        {
                            dt = udt;
                            s_PdClock += dt;
                        }
                    }
                    s_PdFrameDt = dt;
                    s_PdPaused = false;
                }
                s_PdClockFrame = frame;
            }
            return s_PdClock;
        }

        static PlayerDodgeState GetDodgeState(PlayerCore player)
        {
            int id = player.GetInstanceID();
            PlayerDodgeState st;
            if (!s_PlayerStates.TryGetValue(id, out st))
            {
                st = new PlayerDodgeState();
                s_PlayerStates[id] = st;
            }
            st.Player = player;
            return st;
        }

        static bool IsPerfectDashEligible(PlayerCore player, int windowSteps, int hurtSteps)
        {
            if (player == null) return false;
            PlayerDodgeState st;
            if (!s_PlayerStates.TryGetValue(player.GetInstanceID(), out st))
                return false;
            if (st.DashEnterFrame < 0 || double.IsNegativeInfinity(st.DashEnterClock))
                return false;

            double impactClock = st.HurtActive ? st.HurtImpactClock : AdvancePerfectDodgeClock();
            int impactFrame = st.HurtActive ? st.HurtImpactFrame : FrameClock.Count;

            // 1. Early dash: DashAction.Enter() ran on or before the impact frame.
            //    Measure dash age strictly from impact time against windowSteps * 0.016 s
            //    (8 nominal ticks = 128 ms default, plus Story Mode assist / talisman bonuses read live).
            if (st.DashEnterFrame <= impactFrame)
            {
                double dashAge = impactClock - st.DashEnterClock;
                return dashAge >= -1e-5 && dashAge < windowSteps * 0.016 - 1e-5;
            }

            // 2. Late dash: DashAction.Enter() was accepted by the normal PlayerCore.Process() selector
            //    after impact. Apply strict impact-relative deadlines matching 60 fps:
            //    - fresh press at/after impact: midpoint of the press frame no later than
            //      impact + (hurtSteps - 3) / 60 s (+16.67 ms default; ties accepted), so 60 fps matches
            //      the original game exactly (H+1 accepted, H+2 rejected) and lower FPS stays centered;
            //    - pre-impact buffered press (e.g. during attack recovery): DashAction.Enter() within
            //      (hurtSteps - 1) * 0.016 s (48 ms default).
            if (hurtSteps <= 0) return false;
            double latePressMidLimit = (hurtSteps - 3) / 60.0;
            double lateBufferedLimit = (hurtSteps - 1) * 0.016;

            if (st.DashAcceptedPressFrame >= impactFrame)
            {
                double pressMidDelay = st.DashAcceptedPressMidClock - impactClock;
                if (pressMidDelay > latePressMidLimit + 1e-5)
                    return false;
                bool immediateSelector = st.DashAcceptedPressSelectorPass >= 0 &&
                                         st.DashEnterSelectorPass <= st.DashAcceptedPressSelectorPass;
                double enterDelay = st.DashEnterClock - impactClock;
                return immediateSelector || (enterDelay >= -1e-5 && enterDelay < lateBufferedLimit - 1e-5);
            }

            double bufferedEnterDelay = st.DashEnterClock - impactClock;
            return bufferedEnterDelay >= -1e-5 && bufferedEnterDelay < lateBufferedLimit - 1e-5;
        }

        internal static void SetFixedStepMode(string mode)
        {
            s_AutoStep = false;
            s_FixedStep = 0.016f;
            s_FrameAverage = 0.016f;
            s_StepFrame = -1;
            s_TickTime = -1.0;
            s_TickCarry = 0f;
            s_StepTicks = 1;
            s_PdClockFrame = -1;
            s_PdFrameDt = 0.0;
            s_PdPaused = false;
            s_PlayerStates.Clear();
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
            float step = s_FixedStep;
            if (s_AutoStep)
            {
                int frame = FrameClock.Count;
                if (frame != s_StepFrame)
                {
                    s_StepFrame = frame;
                    float dt = Mathf.Min(Time.unscaledDeltaTime, 0.1f);
                    s_FrameAverage += (dt - s_FrameAverage) * 0.125f;
                }
                step = Mathf.Clamp(s_FrameAverage, 0.016f, s_AutoMax);
            }
            return s_AbsorbStepDebt ? AbsorbStepDebt(step) : step;
        }

        // TimeScaleManager.Update sets timeScale, then fixedDeltaTime = FixedStep() * timeScale. When a hit-stop starts
        // (timeScale 1 -> 0.02), the fixed time already owed (Time.time - Time.fixedTime, up to one 0.016 s step) is
        // then paid in steps of 0.016 * 0.02 s: up to 50 FixedUpdates and Physics2D steps in the next frame, as Unity
        // does. On the PS Vita a step costs about 2-3 ms, so that frame takes 40-130 ms. With the debt over two of the
        // new steps, this returns the step that makes fixedDeltaTime the debt itself: the next frame pays it in one
        // step (the same game time, as a normal-speed frame would have stepped it), then the slow motion's own
        // steps follow (TimeScaleManager writes fixedDeltaTime again every frame). Nothing changes outside that frame,
        // and at timeScale 1 or 0 nothing changes at all.
        static float AbsorbStepDebt(float step)
        {
            float ts = Time.timeScale;
            if (!(ts > 0f && ts < 1f)) return step;
            double debt = Time.timeAsDouble - Time.fixedTimeAsDouble;
            if (debt <= 2.0 * step * ts) return step;
            StepDebtAbsorbed++;
            return (float)(debt / ts);
        }

        // Called by the step-counted fields/coroutines in place of +1 (ScaleStepCounters pass).
        // Returns the step's length at timeScale 1 in 0.016 s units with fractional carry; every counter
        // in the same FixedUpdate step (same Time.timeSinceLevelLoadAsDouble, which Unity and Radical
        // return as fixed_time - level_load_time inside FixedUpdate) receives the same integer tick count.
        public static int StepTicks()
        {
            if (!s_Installed) Install();
            StepTickCalls++;
            if (!s_AutoStep && Math.Abs(s_FixedStep - 0.016f) < 1e-6f) return 1;
            double ft = Time.timeSinceLevelLoadAsDouble;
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

        // Called right after ConditionTimer.Instance.Update() in ApplicationCore.Update() (FixPerfectDodgeWindow).
        // Timestamps gameplay Dash button edges (including press-frame midpoint) separately from impact time;
        // ignores inputs while paused and prunes destroyed PlayerCore entries.
        public static void OnInputSampled()
        {
            if (!s_Installed) Install();
            if (!s_RealTimePerfectDodge) return;
            double now = AdvancePerfectDodgeClock();
            if (IsGameplayPaused() || s_PlayerStates.Count == 0) return;
            int frame = FrameClock.Count;
            double frameMid = now - 0.5 * s_PdFrameDt;
            List<int> dead = null;
            foreach (KeyValuePair<int, PlayerDodgeState> kv in s_PlayerStates)
            {
                PlayerDodgeState st = kv.Value;
                PlayerCore player = st.Player;
                if (player == null)
                {
                    if (dead == null) dead = new List<int>();
                    dead.Add(kv.Key);
                    continue;
                }
                if (player.dashWasPressed != null && player.dashWasPressed.FalseTimer == 0f)
                {
                    st.LastPressClock = now;
                    st.LastPressMidClock = frameMid;
                    st.LastPressFrame = frame;
                    st.LastPressSelectorPass = st.SelectorPassCount;
                }
            }
            if (dead != null)
            {
                for (int i = 0; i < dead.Count; i++)
                    s_PlayerStates.Remove(dead[i]);
            }
        }

        // Called right after PlayerCore.Process() in GamePlayCore.Update() (only runs when unpaused).
        public static void OnPlayerSelectorFinished(PlayerCore player)
        {
            if (!s_Installed) Install();
            if (!s_RealTimePerfectDodge || player == null) return;
            AdvancePerfectDodgeClock();
            PlayerDodgeState st = GetDodgeState(player);
            st.SelectorPassCount++;
        }

        // Called in PlayerCore.Init() when a player resets/re-initializes.
        public static void OnPlayerReset(PlayerCore player)
        {
            if (!s_Installed) Install();
            if (!s_RealTimePerfectDodge || player == null) return;
            int id = player.GetInstanceID();
            PlayerDodgeState st = new PlayerDodgeState();
            st.Player = player;
            s_PlayerStates[id] = st;
        }

        // Called right after DashAction.Enter sets player.perfectDashFrameCount = 0 (only when the normal
        // PlayerCore.Process() sorted action selector accepts DashAction).
        public static void OnDashEnter(PlayerCore player)
        {
            if (!s_Installed) Install();
            if (!s_RealTimePerfectDodge || player == null) return;
            double now = AdvancePerfectDodgeClock();
            PlayerDodgeState st = GetDodgeState(player);
            int frame = FrameClock.Count;
            st.DashEnterClock = now;
            st.DashEnterFrame = frame;
            st.DashEnterSelectorPass = st.SelectorPassCount;
            if (st.LastPressFrame >= 0 && st.LastPressClock <= now + 1e-5)
            {
                st.DashAcceptedPressClock = st.LastPressClock;
                st.DashAcceptedPressMidClock = st.LastPressMidClock;
                st.DashAcceptedPressFrame = st.LastPressFrame;
                st.DashAcceptedPressSelectorPass = st.LastPressSelectorPass;
            }
            else
            {
                st.DashAcceptedPressClock = now;
                st.DashAcceptedPressMidClock = now - 0.5 * s_PdFrameDt;
                st.DashAcceptedPressFrame = frame;
                st.DashAcceptedPressSelectorPass = st.SelectorPassCount;
            }
        }

        // Called in place of `i = 0` before PlayerCore.CheckHurtPerfectDodgeTime's wait loop.
        public static int BeginPerfectDodgeCheck(PlayerCore player)
        {
            if (!s_Installed) Install();
            PerfectDodgeChecks++;
            if (s_RealTimePerfectDodge && player != null)
            {
                double now = AdvancePerfectDodgeClock();
                PlayerDodgeState st = GetDodgeState(player);
                st.HurtActive = true;
                st.HurtImpactClock = now;
                st.HurtImpactFrame = FrameClock.Count;
            }
            return 0;
        }

        // Called in place of `perfectDashFrameCount < (perfectDashFrameInDashStart + perfectDodgeFrameInHurtStart)`.
        public static bool PerfectDashInWindow(int perfectDashFrameCount, int windowSteps, PlayerCore player)
        {
            if (!s_Installed) Install();
            if (!s_RealTimePerfectDodge)
                return perfectDashFrameCount < windowSteps;
            int hurtSteps = (player != null && player.Attr != null) ? player.Attr.perfectDodgeFrameInHurtStart : 4;
            return IsPerfectDashEligible(player, windowSteps, hurtSteps);
        }

        // Called in place of `i + 1` on WaitForFixedUpdate resume in CheckHurtPerfectDodgeTime.
        // Holds ONLY while an in-window dash press has already been sampled by OnInputSampled() and is
        // still waiting for the normal PlayerCore.Process() selector pass. Never holds when no such press
        // is pending (leaving no-dash BeHurt timing unchanged; if a held press is rejected by the selector,
        // BeHurt runs on the next fixed step after that selector pass).
        public static int AdvancePerfectDodgeCheck(int current, PlayerCore player, int hurtSteps)
        {
            if (!s_Installed) Install();
            int next = current + StepTicks();
            if (!s_RealTimePerfectDodge || player == null || hurtSteps <= 0)
                return next;
            if (next < hurtSteps)
                return next;

            PlayerDodgeState st;
            if (!s_PlayerStates.TryGetValue(player.GetInstanceID(), out st) || !st.HurtActive)
                return next;

            if (st.LastPressFrame < 0 || st.SelectorPassCount > st.LastPressSelectorPass)
                return next;

            double now = AdvancePerfectDodgeClock();
            double latePressMidLimit = (hurtSteps - 3) / 60.0;
            double lateBufferedLimit = (hurtSteps - 1) * 0.016;
            bool hold;
            if (st.LastPressFrame >= st.HurtImpactFrame)
                hold = (st.LastPressMidClock - st.HurtImpactClock) <= latePressMidLimit + 1e-5;
            else
                hold = (now - st.HurtImpactClock) < lateBufferedLimit - 1e-5;

            if (hold)
            {
                Debug.Log(string.Format(
                    CultureInfo.InvariantCulture,
                    "RUB_PD hold f={0} impact_f={1} press_f={2} mid_ms={3:F2} now_ms={4:F2} hurt_steps={5}",
                    FrameClock.Count, st.HurtImpactFrame, st.LastPressFrame,
                    (st.LastPressMidClock - st.HurtImpactClock) * 1000.0,
                    (now - st.HurtImpactClock) * 1000.0, hurtSteps));
                return hurtSteps - 1;
            }

            return next;
        }

        // Called right at CheckHurtPerfectDodgeTime's loop exit (before isPerfectDodgeChecking = false / BeHurt).
        // Performs one final check against any DashAction.Enter() accepted by the normal selector on the
        // preceding Update() and clears the pending hurt state.
        public static bool FinalPerfectDodgeCheck(PlayerCore player, bool alreadySucceeded)
        {
            if (!s_Installed) Install();
            if (!s_RealTimePerfectDodge)
                return alreadySucceeded;

            bool result = alreadySucceeded;
            if (!result && player != null && player.state != PlayerCore.State.Dead)
            {
                PlayerAttr attr = player.Attr;
                if (attr != null && attr.perfectDodgeFrameInHurtStart > 0)
                {
                    int windowSteps = attr.perfectDashFrameInDashStart + attr.perfectDodgeFrameInHurtStart;
                    result = IsPerfectDashEligible(player, windowSteps, attr.perfectDodgeFrameInHurtStart);
                }
            }
            if (player != null)
            {
                PlayerDodgeState st;
                if (s_PlayerStates.TryGetValue(player.GetInstanceID(), out st))
                    st.HurtActive = false;
            }
            return result;
        }
    }
}
