// TEST-ONLY fight-load benchmark and A/B timing harness for PS Vita & PC perf measurement.
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/GameSpeed.cs (Stopwatch process clock vs Time.deltaTime at timeScale 1)
//   - tools/downgrade/compat/Autoplay.cs (fight loop, sensor warp, god + bossfloor)
// Completely dormant unless RUBINITE_BENCH_SCENE is set in the environment.
//
// Env vars (all TEST-ONLY):
//   RUBINITE_BENCH_SCENE=<name>              Scene to warp to (e.g. BeastLevel, EyesTreeLevel, CultLevel, DarkRubyLevel;
//                                            every fight and its walk-in pad script: tools/reference-capture/routes/bench/)
//   RUBINITE_BENCH_AB=<cut>:<sec>:<cycles>   In-session A-B-B-A segments inside one fight (default: none:30:1)
//       cuts: none, fixed-step, fps, unitask, locks, all-pr1
//       cycles=2 -> 4 segments (off, on, on, off); cycles=1 -> 2 segments (off, on) or 1 for "none"
//   RUBINITE_BENCH_WARMUP=<sec>              Warmup settle seconds after each toggle (default: 3)
//   RUBINITE_BENCH_QUIT=<1|0>                Quit cleanly via Application.Quit(0) when done (default: 1)
//   RUBINITE_BENCH_PHASES=<sec>[:<trans>[:<cap>]]  Phase-complete mode (RubFightPhases.cs; replaces the A/B windows): every
//                                            phase of the boss gets a <sec> s segment (game time, default 30; accepts
//                                            comma-separated per-phase durations such as 110,30:5:90), each behind a
//                                            transition segment of at least <trans> s (default 5) that ends once the
//                                            phase's trigger is in and the player can move again (at most <cap> s,
//                                            default 90). "1" takes the defaults.
//   RUBINITE_BENCH_GHOST_BOW=<1|0>           Phase mode (default 0): in GhostLevel Phase 1, extends p1 (up to +90 s)
//                                            until Ghost possesses a Bow puppet and spawns its FireWall, then runs
//                                            at least 15 s of Bow Puppet combat so FireWall + BowAttack1 are always
//                                            covered without affecting existing 30:5 comparisons.
//   RUBINITE_BENCH_DEATH=<sec>               Phase mode: after the last phase, a death segment (kind=death) of at most
//                                            <sec> game seconds (default 30; 0: none): the boss is killed through its
//                                            own Hurt and the bot walks up and presses Triangle for its execution, so
//                                            the death and the execution cutscene are measured. It ends early when the
//                                            level leaves the scene.
//   RUBINITE_BENCH_KIT=full|basic            Phase mode: the player's kit (RubFightKit.cs). full (the default): every
//                                            skill granted and the all-in-one strike skill equipped; the bot cycles
//                                            the special attack, the aimed critical strike (Blood Blade, Blood Needle,
//                                            Detonate Blood) and the charged shot between its slashes. basic: the
//                                            window mode's bot (slashes, dodges, an aim and strike every 6.5 s).
//   RUBINITE_BENCH_TALISMANS=all|none|<names> Phase mode, full kit: the talismans equipped (default all, past the
//                                            notch limit; names: a comma list matched in the prefab name or id).
//   RUBINITE_BENCH_ATTACKS=cover|natural     Phase mode: cover (the default) gives the boss's judges, every other pick,
//                                            an attack it hasn't made yet in the phase whose own condition holds
//                                            (RubFightKit.cs, BossAttackCover); natural leaves the picks to the boss.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Text;
using InControl;
using UnityEngine;
using UnityEngine.SceneManagement;
using Debug = UnityEngine.Debug;

namespace RubCompat
{
    sealed class BenchPadDevice : InputDevice
    {
        internal Vector2 StickL;
        internal Vector2 StickR;
        internal bool Cross, Circle, Square, Triangle, L1, R1, Start, PadUp;

        public BenchPadDevice() : base("RubBenchPad")
        {
            DeviceClass = InputDeviceClass.Controller;
            DeviceStyle = InputDeviceStyle.PlayStationVita;
            AddControl(InputControlType.LeftStickLeft, "Left Stick Left", 0.2f, 0.9f);
            AddControl(InputControlType.LeftStickRight, "Left Stick Right", 0.2f, 0.9f);
            AddControl(InputControlType.LeftStickUp, "Left Stick Up", 0.2f, 0.9f);
            AddControl(InputControlType.LeftStickDown, "Left Stick Down", 0.2f, 0.9f);
            AddControl(InputControlType.RightStickLeft, "Right Stick Left", 0.2f, 0.9f);
            AddControl(InputControlType.RightStickRight, "Right Stick Right", 0.2f, 0.9f);
            AddControl(InputControlType.RightStickUp, "Right Stick Up", 0.2f, 0.9f);
            AddControl(InputControlType.RightStickDown, "Right Stick Down", 0.2f, 0.9f);
            AddControl(InputControlType.Action1, "Cross");
            AddControl(InputControlType.Action2, "Circle");
            AddControl(InputControlType.Action3, "Square");
            AddControl(InputControlType.Action4, "Triangle");
            AddControl(InputControlType.LeftBumper, "Left Bumper");
            AddControl(InputControlType.LeftTrigger, "L1");
            AddControl(InputControlType.RightBumper, "Right Bumper");
            AddControl(InputControlType.RightTrigger, "R1");
            AddControl(InputControlType.Start, "Start");
            AddControl(InputControlType.DPadUp, "DPad Up");
        }

        public override void Update(ulong updateTick, float deltaTime)
        {
            UpdateLeftStickWithValue(StickL, updateTick, deltaTime);
            UpdateRightStickWithValue(StickR, updateTick, deltaTime);
            UpdateWithState(InputControlType.Action1, Cross, updateTick, deltaTime);
            UpdateWithState(InputControlType.Action2, Circle, updateTick, deltaTime);
            UpdateWithState(InputControlType.Action3, Square, updateTick, deltaTime);
            UpdateWithState(InputControlType.Action4, Triangle, updateTick, deltaTime);
            UpdateWithState(InputControlType.LeftBumper, L1, updateTick, deltaTime);
            UpdateWithState(InputControlType.LeftTrigger, L1, updateTick, deltaTime);
            UpdateWithState(InputControlType.RightBumper, R1, updateTick, deltaTime);
            UpdateWithState(InputControlType.RightTrigger, R1, updateTick, deltaTime);
            UpdateWithState(InputControlType.Start, Start, updateTick, deltaTime);
            UpdateWithState(InputControlType.DPadUp, PadUp, updateTick, deltaTime);
            Commit(updateTick, deltaTime);
        }
    }

    [DefaultExecutionOrder(-29000)]
    public sealed class RubFightBench : MonoBehaviour
    {
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;
        const float BenchDuelHP = 300f;
        static RubFightBench s_Instance;

        string targetScene;
        string abCut = "none";
        float segSeconds = 30f;
        float warmupSeconds = 3f;
        bool quitWhenDone = true;
        bool[] abOrder;
        int segIndex = -1;
        bool inWarmup;
        double segStartSec;
        int segStartFrame;

        bool warpedToScene;
        bool padAttached;
        BenchPadDevice pad;
        float sceneLoadedAt;
        string lastScene = "";
        bool sensorWarped;

        // Arenas whose fight starts at a trigger the player walks into: a left-stick path, each step (stick x, stick y,
        // game seconds), played from the first frame the player can move and paused while a cutscene plays, until the
        // level boss is active. It counts game time, not frames or the wall clock, so it walks the same on PC and the
        // Vita however fast the bench's Cross presses page the opening dialogue. (PlagueRootLevel, MasterLevel,
        // QueenLevel and GhostLevel walk in from their pad scripts instead, as benches #1-#4 did.)
        static readonly Dictionary<string, Vector3[]> WalkIns = new Dictionary<string, Vector3[]>
        {
            // North-east from the camp's west edge into PritestAppearOpeningCutScene.
            { "CultLevel", new[] { new Vector3(0.71f, 0.71f, 12f), new Vector3(1f, 0f, 8f) } },
            // West off the first platform, north up the path, then east and south-east into DarkRubyFirstAppearCutscene.
            { "DarkRubyLevel", new[] { new Vector3(-1f, 0f, 2f), new Vector3(0f, 1f, 12f), new Vector3(1f, 0f, 2f),
                                       new Vector3(0.71f, -0.71f, 6f) } },
        };
        int walkStep;
        float walkStepTime;
        bool walkLogged;

        // Fight state
        readonly System.Random rng = new System.Random(1);
        float bossStartHP;
        float lastBossHP = -1f;
        float totalBossDmg;
        int godRefills, bossRefills, attackPresses;
        float nextAttack, nextDodge, nextAim, aimUntil, nextSkip, nextBeat;
        int dodgeFrames, attackFrames, critFrames, healFrames;
        // Cutscene skip: Start up for SkipReleaseFrames, then held, every SkipHoldCycle frames (> 1 s of hold at 60 fps
        // or RADICAL_FIXED_DT=50).
        const int SkipHoldCycle = 90, SkipReleaseFrames = 3;
        int skipHoldFrames;
        float walkSlash = -1f;
        Vector2 dodgeDir;
        bool windSwirlsActive;
        int windSwirlsCount;
        int inhalationEvadeFrames;

        // Process-clock GameSpeed + frame timing (Stopwatch)
        readonly Stopwatch clock = Stopwatch.StartNew();
        long lastTick = -1;
        float lastTimeScale = 1f;
        readonly List<float> segFrameMs = new List<float>(2048);
        double segGame1, segReal1, segAllReal;
        int segSteps1, segClamped;
        float segDistSum;
        int segDistSamples;
        float segDmgStart;

        // Totals across A (off) and B (on) segments
        readonly List<float> allOffMs = new List<float>(4096);
        readonly List<float> allOnMs = new List<float>(4096);
        double offGame1, offReal1, onGame1, onReal1;
        int offSteps1, onSteps1;

        // Phase-complete mode (RUBINITE_BENCH_PHASES)
        bool phaseMode;
        float phaseSeconds = 30f, transSeconds = 5f, transCap = 90f;
        float[] phaseSecondsPerPhase;
        bool ghostBowMode;
        bool ghostBowPuppetActive;
        bool ghostBowFireWallActive;
        bool ghostBowFireWallSeen;
        float ghostBowFireWallSeenAt = -1f;
        int ghostBowFireWallCount;
        FightPhaseDriver phases;
        int phaseIdx = -1;          // the phase being entered or run
        bool phaseTransition;       // in phase phaseIdx's transition segment (else its phase segment)
        bool phasesDone;
        float phaseSegGame;         // game seconds (unscaled) in the current segment
        int phaseSegCount;
        string phaseState = "";
        string lastBossState = "";
        readonly List<string> phaseSummary = new List<string>();
        readonly List<float> phaseAllMs = new List<float>(8192);
        bool fullKit, coverAttacks, kitEffectForced, prereqDone;

        // Attacks whose condition waits on a state the bot's fight rarely builds, given that state 10 s into a phase by
        // the game's own calls, so the boss's own condition picks the attack: the Master's strike attack
        // (StrikeAttackCondition: its own three marks on the player, in its Final state; its Focus attack adds them
        // one at a time and the bot's dodges keep them from piling up).
        void AttackPrerequisites(EnemyCoreBase boss)
        {
            var master = boss as MasterCore;
            if (master != null && master.levelType == MasterCore.LevelType.Final && master.enemyFocusPlayerItem != null &&
                master.enemyFocusPlayerItem.currentFocusCount < 3)
            {
                while (master.enemyFocusPlayerItem.currentFocusCount < 3) master.enemyFocusPlayerItem.AddMark();
                Debug.Log("RUB_BENCH_ATTACK prerequisite: the Master's three marks on the player (its strike attack) at f=" + Time.frameCount);
            }
        }
        float deathSeconds = 30f;
        bool inDeath, deathKilled;
        readonly PlayerKit kit = new PlayerKit();
        readonly BossAttackCover cover = new BossAttackCover();

        // The full kit's cycle (game seconds, unscaled), two rounds: (1) slashes, an aim held until the target has a
        // mark, the critical strike (Blood Blade, Blood Needle, Detonate Blood), slashes and a special attack with the
        // strike skills up; (2) slashes, the special attack (Square while aiming), a charged shot (Circle held until
        // the charge is full, released, pressed again), 2.5 s backing off.
        enum KitStep { Melee, Special, Aim, Strike, StrikeMelee, Charge, ChargeRelease, ChargeFire, Retreat }
        KitStep kitStep = KitStep.Melee;
        float kitClock, kitStepAt, kitAimAt;
        int kitFrames, kitPress;
        bool kitNextIsCharge;

        public static void Install(string sceneName)
        {
            if (s_Instance != null || string.IsNullOrEmpty(sceneName)) return;
            var go = new GameObject("RubFightBench");
            DontDestroyOnLoad(go);
            s_Instance = go.AddComponent<RubFightBench>();
            s_Instance.Init(sceneName);
        }

        void Init(string sceneName)
        {
            targetScene = sceneName;
            string ab = VitaPerf.ReadEnv("RUBINITE_BENCH_AB", "RADICAL_GAME_BENCH_AB");
            int cycles = 1;
            if (!string.IsNullOrEmpty(ab))
            {
                string[] parts = ab.Split(':');
                if (parts.Length >= 1 && parts[0].Length > 0) abCut = parts[0].Trim().ToLowerInvariant();
                float s;
                if (parts.Length >= 2 && float.TryParse(parts[1], NumberStyles.Float, Inv, out s) && s >= 5f) segSeconds = s;
                int c;
                if (parts.Length >= 3 && int.TryParse(parts[2], NumberStyles.Integer, Inv, out c) && c >= 1 && c <= 6) cycles = c;
            }
            string warm = VitaPerf.ReadEnv("RUBINITE_BENCH_WARMUP", "RADICAL_GAME_BENCH_WARMUP");
            float w;
            if (!string.IsNullOrEmpty(warm) && float.TryParse(warm, NumberStyles.Float, Inv, out w) && w >= 0f) warmupSeconds = w;
            string q = VitaPerf.ReadEnv("RUBINITE_BENCH_QUIT", "RADICAL_GAME_BENCH_QUIT");
            if (q == "0") quitWhenDone = false;
            string ph = VitaPerf.ReadEnv("RUBINITE_BENCH_PHASES", "RADICAL_GAME_BENCH_PHASES");
            if (!string.IsNullOrEmpty(ph) && ph != "0")
            {
                phaseMode = true;
                abCut = "phases";
                string[] parts = ph.Split(':');
                float v;
                if (parts.Length >= 1 && parts[0] != "1")
                {
                    if (parts[0].IndexOf(',') >= 0)
                    {
                        string[] durs = parts[0].Split(',');
                        var parsedDurs = new List<float>();
                        for (int di = 0; di < durs.Length; di++)
                        {
                            float dv;
                            if (float.TryParse(durs[di].Trim(), NumberStyles.Float, Inv, out dv) && dv >= 5f)
                                parsedDurs.Add(dv);
                        }
                        if (parsedDurs.Count > 0)
                        {
                            phaseSecondsPerPhase = parsedDurs.ToArray();
                            phaseSeconds = phaseSecondsPerPhase[0];
                        }
                    }
                    else if (float.TryParse(parts[0], NumberStyles.Float, Inv, out v) && v >= 5f)
                    {
                        phaseSeconds = v;
                    }
                }
                if (parts.Length >= 2 && float.TryParse(parts[1], NumberStyles.Float, Inv, out v) && v >= 0f) transSeconds = v;
                if (parts.Length >= 3 && float.TryParse(parts[2], NumberStyles.Float, Inv, out v) && v >= transSeconds) transCap = v;
                string gbow = VitaPerf.ReadEnv("RUBINITE_BENCH_GHOST_BOW", "RADICAL_GAME_BENCH_GHOST_BOW");
                ghostBowMode = !string.IsNullOrEmpty(gbow) && gbow != "0" &&
                               !string.Equals(gbow, "false", StringComparison.OrdinalIgnoreCase);
                abOrder = new[] { true };
                fullKit = (VitaPerf.ReadEnv("RUBINITE_BENCH_KIT", "RADICAL_GAME_BENCH_KIT") ?? "full").Trim().ToLowerInvariant() != "basic";
                string ds = VitaPerf.ReadEnv("RUBINITE_BENCH_DEATH", "RADICAL_GAME_BENCH_DEATH");
                if (!string.IsNullOrEmpty(ds) && float.TryParse(ds, NumberStyles.Float, Inv, out v) && v >= 0f) deathSeconds = v;
                kit.Talismans = VitaPerf.ReadEnv("RUBINITE_BENCH_TALISMANS", "RADICAL_GAME_BENCH_TALISMANS") ?? "all";
                coverAttacks = (VitaPerf.ReadEnv("RUBINITE_BENCH_ATTACKS", "RADICAL_GAME_BENCH_ATTACKS") ?? "cover").Trim().ToLowerInvariant() != "natural";
                Debug.Log("RUB_BENCH_FIGHT init scene=" + targetScene + " phases phase=" + phaseSeconds.ToString("F0", Inv) +
                          "s transition=" + transSeconds.ToString("F0", Inv) + "s cap=" + transCap.ToString("F0", Inv) +
                          "s quit=" + (quitWhenDone ? "1" : "0") + " kit=" + (fullKit ? "full" : "basic") +
                          " talismans=" + (fullKit ? kit.Talismans : "none") + " attacks=" + (coverAttacks ? "cover" : "natural") +
                          (ghostBowMode ? " ghost_bow=1" : ""));
                return;
            }

            if (abCut == "none")
            {
                abOrder = new bool[cycles];
                for (int i = 0; i < cycles; i++) abOrder[i] = true;
            }
            else if (cycles == 1)
            {
                abOrder = new[] { false, true };
            }
            else
            {
                // Symmetric A B B A ... ordering to cancel fight-phase drift.
                abOrder = new bool[cycles * 2];
                for (int i = 0; i < cycles; i++)
                {
                    bool firstOn = (i & 1) == 1;
                    abOrder[i * 2] = firstOn;
                    abOrder[i * 2 + 1] = !firstOn;
                }
            }
            Debug.Log("RUB_BENCH_FIGHT init scene=" + targetScene + " ab=" + abCut +
                      " seg=" + segSeconds.ToString("F0", Inv) + "s warmup=" + warmupSeconds.ToString("F0", Inv) +
                      "s segments=" + abOrder.Length + " quit=" + (quitWhenDone ? "1" : "0"));
        }

        double NowSec()
        {
            return clock.ElapsedTicks / (double)Stopwatch.Frequency;
        }

        void FixedUpdate()
        {
            if (segIndex >= 0 && !inWarmup && Time.timeScale == 1f)
                segSteps1++;
        }

        void EnsurePad()
        {
            if (padAttached || !InputManager.IsSetup) return;
            pad = new BenchPadDevice();
            InputManager.AttachDevice(pad);
            padAttached = true;
            Debug.Log("RUB_BENCH_FIGHT attached virtual InControl device");
        }

        void ClearPad()
        {
            if (pad == null) return;
            pad.StickL = Vector2.zero;
            pad.StickR = Vector2.zero;
            pad.Cross = pad.Circle = pad.Square = pad.Triangle = pad.L1 = pad.R1 = pad.Start = pad.PadUp = false;
        }

        void ApplyAbState(bool on)
        {
            if (abCut == "fixed-step")
                VitaPerf.SetFixedStepMode(on ? "auto" : "game");
            else if (abCut == "fps")
                VitaPerf.SetFpsMode(on ? "30" : "60");
            else if (abCut == "unitask")
                VitaPerf.SetSkipIdleUniTask(on);
            else if (abCut == "locks")
                VitaPerf.SetElideLocks(on);
            else if (abCut == "all-pr1")
            {
                VitaPerf.SetFixedStepMode(on ? "auto" : "game");
                VitaPerf.SetFpsMode(on ? "30" : "60");
                VitaPerf.SetSkipIdleUniTask(on);
                VitaPerf.SetElideLocks(on);
            }
            Debug.Log("RUB_BENCH_FIGHT toggle seg=" + (segIndex + 1) + "/" + abOrder.Length +
                      " cut=" + abCut + " state=" + (on ? "ON" : "OFF") +
                      " f=" + Time.frameCount +
                      " fixed_step=" + VitaPerf.DescribeFixedStep() +
                      " fps=" + VitaPerf.DescribeFps());
        }

        void StartSegment(int idx, double nowSec)
        {
            segIndex = idx;
            ApplyAbState(abOrder[idx]);
            inWarmup = warmupSeconds > 0f;
            segStartSec = nowSec;
            segStartFrame = Time.frameCount;
            segFrameMs.Clear();
            segGame1 = segReal1 = segAllReal = 0;
            segSteps1 = segClamped = 0;
            segDistSum = 0f;
            segDistSamples = 0;
            segDmgStart = totalBossDmg;
        }

        static float Percentile(List<float> values, double q)
        {
            if (values.Count == 0) return 0f;
            var copy = new List<float>(values);
            copy.Sort();
            int idx = (int)(q * (copy.Count - 1) + 0.5);
            if (idx < 0) idx = 0;
            if (idx >= copy.Count) idx = copy.Count - 1;
            return copy[idx];
        }

        static float Mean(List<float> values)
        {
            if (values.Count == 0) return 0f;
            double sum = 0;
            for (int i = 0; i < values.Count; i++) sum += values[i];
            return (float)(sum / values.Count);
        }

        void FinishSegment(double nowSec)
        {
            bool on = abOrder[segIndex];
            int n = segFrameMs.Count;
            float p50 = Percentile(segFrameMs, 0.50);
            float p95 = Percentile(segFrameMs, 0.95);
            float p99 = Percentile(segFrameMs, 0.99);
            float mean = Mean(segFrameMs);
            double fps = segAllReal > 0 ? n / segAllReal : 0;
            double speed = segReal1 > 0 ? segGame1 / segReal1 : 0;
            double steps = segGame1 > 0 ? segSteps1 / segGame1 : 0;
            float avgDist = segDistSamples > 0 ? segDistSum / segDistSamples : -1f;
            float dmg = totalBossDmg - segDmgStart;

            Debug.Log("RUB_PERF_SEG seg=" + (segIndex + 1) + "/" + abOrder.Length +
                      " scene=" + targetScene + " cut=" + abCut + " state=" + (on ? "ON" : "OFF") +
                      " frames=" + segStartFrame + "-" + Time.frameCount + " n=" + n +
                      " fps=" + fps.ToString("F2", Inv) +
                      " mean=" + mean.ToString("F2", Inv) +
                      " p50=" + p50.ToString("F2", Inv) +
                      " p95=" + p95.ToString("F2", Inv) +
                      " p99=" + p99.ToString("F2", Inv) +
                      " speed=" + speed.ToString("F3", Inv) +
                      " speedS=" + segReal1.ToString("F1", Inv) +
                      " steps=" + steps.ToString("F1", Inv) +
                      " clamped=" + segClamped +
                      " bossDist=" + avgDist.ToString("F1", Inv) +
                      " bossDmg=" + dmg.ToString("F1", Inv) +
                      " attacks=" + attackPresses +
                      " god=" + godRefills + " bossfloor=" + bossRefills);

            if (on)
            {
                allOnMs.AddRange(segFrameMs);
                onGame1 += segGame1;
                onReal1 += segReal1;
                onSteps1 += segSteps1;
            }
            else
            {
                allOffMs.AddRange(segFrameMs);
                offGame1 += segGame1;
                offReal1 += segReal1;
                offSteps1 += segSteps1;
            }

            if (segIndex + 1 < abOrder.Length)
            {
                StartSegment(segIndex + 1, nowSec);
            }
            else
            {
                LogSummary();
                segIndex = abOrder.Length;
                if (quitWhenDone)
                {
                    Debug.Log("RUB_BENCH_FIGHT done, calling Application.Quit(0)");
                    Application.Quit(0);
                }
            }
        }

        void LogSummary()
        {
            var sb = new StringBuilder();
            sb.Append("RUB_PERF_SUMMARY scene=").Append(targetScene).Append(" cut=").Append(abCut);
            if (allOffMs.Count > 0)
            {
                double offSpeed = offReal1 > 0 ? offGame1 / offReal1 : 0;
                double offSteps = offGame1 > 0 ? offSteps1 / offGame1 : 0;
                sb.Append(" OFF(n=").Append(allOffMs.Count)
                  .Append(" mean=").Append(Mean(allOffMs).ToString("F2", Inv))
                  .Append(" p50=").Append(Percentile(allOffMs, 0.50).ToString("F2", Inv))
                  .Append(" p95=").Append(Percentile(allOffMs, 0.95).ToString("F2", Inv))
                  .Append(" speed=").Append(offSpeed.ToString("F3", Inv))
                  .Append(" steps=").Append(offSteps.ToString("F1", Inv)).Append(')');
            }
            if (allOnMs.Count > 0)
            {
                double onSpeed = onReal1 > 0 ? onGame1 / onReal1 : 0;
                double onSteps = onGame1 > 0 ? onSteps1 / onGame1 : 0;
                sb.Append(" ON(n=").Append(allOnMs.Count)
                  .Append(" mean=").Append(Mean(allOnMs).ToString("F2", Inv))
                  .Append(" p50=").Append(Percentile(allOnMs, 0.50).ToString("F2", Inv))
                  .Append(" p95=").Append(Percentile(allOnMs, 0.95).ToString("F2", Inv))
                  .Append(" speed=").Append(onSpeed.ToString("F3", Inv))
                  .Append(" steps=").Append(onSteps.ToString("F1", Inv)).Append(')');
            }
            sb.Append(" calls(fixed=").Append(VitaPerf.FixedStepCalls)
              .Append(" ticks=").Append(VitaPerf.StepTickCalls)
              .Append(" unitask=").Append(VitaPerf.UniTaskChecks).Append(')');
            Debug.Log(sb.ToString());
        }

        void Update()
        {
            EnsurePad();
            ClearPad();

            long nowTick = clock.ElapsedTicks;
            double nowSec = nowTick / (double)Stopwatch.Frequency;
            double realDt = lastTick >= 0 ? (nowTick - lastTick) / (double)Stopwatch.Frequency : 0;
            lastTick = nowTick;

            string scene = SceneManager.GetActiveScene().name;
            if (scene != lastScene)
            {
                Debug.Log("RUB_BENCH_FIGHT scene " + lastScene + " -> " + scene + " at f=" + Time.frameCount + " rt=" + nowSec.ToString("F1", Inv));
                lastScene = scene;
                sceneLoadedAt = (float)nowSec;
                sensorWarped = false;
                bossStartHP = 0f;
                lastBossHP = -1f;
                windSwirlsActive = false;
                windSwirlsCount = 0;
                inhalationEvadeFrames = 0;
            }

            // Warp to targetScene once ApplicationCore is ready (after frame 10).
            if (!warpedToScene && Time.frameCount >= 10)
            {
                ApplicationCore app = null;
                try { app = PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance; } catch { }
                if (app != null)
                {
                    warpedToScene = true;
                    Debug.Log("RUB_BENCH_FIGHT warping to " + targetScene + " at f=" + Time.frameCount);
                    app.LoadLevel(targetScene);
                    return;
                }
            }

            if (phaseMode && inDeath && !phasesDone && scene != targetScene)
            {
                Debug.Log("RUB_BENCH_PHASE death: the level left for " + scene + " at f=" + Time.frameCount);
                FinishDeath(null);
                return;
            }
            if (scene != targetScene) return;
            if (phaseMode)
            {
                PhaseUpdate(nowSec, realDt);
                lastTimeScale = Time.timeScale;
                return;
            }
            if (segIndex >= abOrder.Length) return;

            GamePlayCore gp = null;
            try { gp = GamePlayCore.Instance; } catch { }
            PlayerCore player = gp != null ? gp.player : null;
            LevelManager level = gp != null ? gp.levelManager : null;
            EnemyCoreBase boss = level != null ? level.boss : null;

            bool cutscene = gp != null && gp.isCutSceneMode;
            bool canMove = gp == null || gp.enablePlayerMovement;

            // Keep player & boss alive during benchmark fights.
            if (level != null && level.enableDead != null && level.enableDead.activeSelf)
                level.enableDead.SetActive(false);

            if (player != null && player.Attr != null)
            {
                float maxHp = player.Attr.maxHP;
                if (maxHp > 0f && player.state != PlayerCore.State.Dead && player.HP < maxHp * 0.5f)
                {
                    player.HP = maxHp;
                    godRefills++;
                }
            }

            if (boss != null && boss.gameObject.activeInHierarchy && !boss.isDead)
            {
                float hp = boss.HP;
                // A one-hit duel (DarkRubyLevel: Dark Ruby has 1 HP) would end on the bot's first hit, before the
                // segment is measured: give such a boss bench HP once, so the floor below keeps the fight going.
                if (bossStartHP <= 0f && hp > 0f && hp <= 1f)
                {
                    boss.HP = BenchDuelHP;
                    hp = boss.HP;
                    Debug.Log("RUB_BENCH_FIGHT one-hit boss " + boss.name + ": bench HP " + BenchDuelHP.ToString("F0", Inv));
                }
                if (bossStartHP <= 0f && hp > 1f) bossStartHP = hp;
                if (lastBossHP > 0f && hp < lastBossHP) totalBossDmg += (lastBossHP - hp);
                if (bossStartHP > 0f && hp < bossStartHP * 0.25f)
                {
                    boss.HP = bossStartHP * 0.55f;
                    hp = boss.HP;
                    bossRefills++;
                }
                lastBossHP = hp;
            }

            // Hold Start during cutscenes to skip boss intro quickly. The game's SkipCheck arms only after it has seen
            // Start up once since it was enabled (waitForRelease), then skips after a 1 s hold, so the hold starts
            // with Start up for a few frames and lets go again every SkipHoldCycle frames. (Held without a release,
            // the skip only worked while Radical ran this script after InControl's update, a frame behind; radical#532
            // honours this class's [DefaultExecutionOrder(-29000)], as Unity does, and the pad is read the same frame.)
            if (cutscene || !canMove)
            {
                if (pad != null)
                {
                    pad.Start = skipHoldFrames % SkipHoldCycle >= SkipReleaseFrames;
                    skipHoldFrames++;
                    if (nowSec >= nextSkip)
                    {
                        nextSkip = (float)nowSec + 0.5f;
                        pad.Cross = true;
                    }
                }
                lastTimeScale = Time.timeScale;
                return;
            }
            skipHoldFrames = 0;

            // Walk into the arena's trigger first, where the scene has a walk-in path.
            Vector3[] walk;
            if (player != null && pad != null && (boss == null || !boss.gameObject.activeInHierarchy) &&
                WalkIns.TryGetValue(targetScene, out walk) && walkStep < walk.Length)
            {
                if (!walkLogged)
                {
                    walkLogged = true;
                    Debug.Log("RUB_BENCH_FIGHT walk-in starts at f=" + Time.frameCount + " from " + player.transform.position.ToString("F2"));
                }
                pad.StickL = new Vector2(walk[walkStep].x, walk[walkStep].y);
                walkStepTime += Time.deltaTime;
                if (walkStepTime >= walk[walkStep].z)
                {
                    walkStep++;
                    walkStepTime = 0f;
                    Debug.Log("RUB_BENCH_FIGHT walk-in step " + walkStep + "/" + walk.Length + " done at f=" + Time.frameCount +
                              " at " + player.transform.position.ToString("F2"));
                }
                lastTimeScale = Time.timeScale;
                return;
            }

            // Pick target: boss (or nearest active EnemyCoreBase if boss is indirect/inactive).
            EnemyCoreBase target = PickTarget(player, boss, level);

            // If no target is active yet, warp into the first PlayerSensor trigger to start the fight.
            if (target == null && player != null && !sensorWarped && nowSec - sceneLoadedAt > 1.5f)
            {
                WarpToSensor(player);
            }

            bool inFight = player != null && target != null && target.gameObject.activeInHierarchy && !target.isDead;
            bool isWalkScene = targetScene == "NamelessChurch";

            TrackPriestWindSwirls(boss, player);

            if (inFight && player != null && pad != null)
            {
                DriveFight(player, target, (float)nowSec);
            }
            else if (isWalkScene && player != null && pad != null)
            {
                float dir = ((int)(nowSec / 2.5)) % 2 == 0 ? 1f : -1f;
                pad.StickL = new Vector2(dir, 0f);
                // TEST-ONLY RUBINITE_BENCH_SLASH (RADICAL_GAME_BENCH_SLASH)=<seconds>: a slash that often while walking (into the pews and walls:
                // the hub's audio, its room reverb included).
                if (walkSlash < 0f)
                {
                    float v;
                    walkSlash = float.TryParse(VitaPerf.ReadEnv("RUBINITE_BENCH_SLASH", "RADICAL_GAME_BENCH_SLASH") ?? "",
                        System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out v) && v > 0f ? v : 0f;
                }
                if (walkSlash > 0f && nowSec >= nextAttack)
                {
                    nextAttack = (float)nowSec + walkSlash;
                    attackFrames = 3;
                }
                if (attackFrames > 0)
                {
                    pad.Square = true;
                    attackFrames--;
                }
            }

            // Start / advance A/B segments once in active fight (or walking in hub).
            if (inFight || (isWalkScene && player != null))
            {
                if (segIndex < 0)
                {
                    StartSegment(0, nowSec);
                }
                else
                {
                    double elapsed = nowSec - segStartSec;
                    if (inWarmup)
                    {
                        if (elapsed >= warmupSeconds)
                        {
                            inWarmup = false;
                            segStartSec = nowSec;
                            segStartFrame = Time.frameCount;
                            segFrameMs.Clear();
                            segGame1 = segReal1 = segAllReal = 0;
                            segSteps1 = segClamped = 0;
                            segDistSum = 0f;
                            segDistSamples = 0;
                            segDmgStart = totalBossDmg;
                        }
                    }
                    else
                    {
                        if (realDt > 0 && realDt <= 1.0)
                        {
                            segFrameMs.Add((float)(realDt * 1000.0));
                            segAllReal += realDt;
                            float ts = Time.timeScale;
                            if (ts == 1f && lastTimeScale == 1f)
                            {
                                segReal1 += realDt;
                                segGame1 += Time.deltaTime;
                            }
                            if (Time.unscaledDeltaTime >= Time.maximumDeltaTime - 1e-4f)
                                segClamped++;
                        }
                        if (target != null && player != null)
                        {
                            segDistSum += Vector2.Distance(player.transform.position, target.transform.position);
                            segDistSamples++;
                        }
                        if (nowSec >= nextBeat)
                        {
                            nextBeat = (float)nowSec + 5f;
                            float dist = target != null && player != null ? Vector2.Distance(player.transform.position, target.transform.position) : -1f;
                            Debug.Log("RUB_BENCH_FIGHT beat seg=" + (segIndex + 1) + "/" + abOrder.Length +
                                      " state=" + (abOrder[segIndex] ? "ON" : "OFF") +
                                      " n=" + segFrameMs.Count +
                                      " t=" + elapsed.ToString("F1", Inv) + "/" + segSeconds.ToString("F0", Inv) + "s" +
                                      " boss=" + (target != null ? target.name : "none") +
                                      " dist=" + dist.ToString("F1", Inv) +
                                      " hp=" + (target != null ? target.HP.ToString("F0", Inv) : "-") +
                                      " dmg=" + totalBossDmg.ToString("F1", Inv));
                        }
                        if (elapsed >= segSeconds)
                        {
                            FinishSegment(nowSec);
                        }
                    }
                }
            }

            lastTimeScale = Time.timeScale;
        }

        // ---- Phase-complete mode -------------------------------------------------------------------------------

        void PhaseUpdate(double nowSec, double realDt)
        {
            if (phasesDone) return;
            GamePlayCore gp = null;
            try { gp = GamePlayCore.Instance; } catch { }
            PlayerCore player = gp != null ? gp.player : null;
            LevelManager level = gp != null ? gp.levelManager : null;
            EnemyCoreBase boss = level != null ? level.boss : null;
            bool cutscene = gp != null && gp.isCutSceneMode;
            bool canMove = gp == null || gp.enablePlayerMovement;

            if (level != null && level.enableDead != null && level.enableDead.activeSelf)
                level.enableDead.SetActive(false);
            if (player != null && player.Attr != null)
            {
                float maxHp = player.Attr.maxHP;
                if (maxHp > 0f && player.state != PlayerCore.State.Dead && player.HP < maxHp * 0.5f)
                {
                    player.HP = maxHp;
                    godRefills++;
                }
            }
            if (boss != null && boss.gameObject.activeInHierarchy && !boss.isDead && phases == null)
            {
                float hp = boss.HP;
                if (bossStartHP <= 0f && hp > 0f && hp <= 1f)
                {
                    boss.HP = BenchDuelHP;
                    hp = boss.HP;
                    Debug.Log("RUB_BENCH_FIGHT one-hit boss " + boss.name + ": bench HP " + BenchDuelHP.ToString("F0", Inv));
                }
                if (bossStartHP <= 0f && hp > 1f) bossStartHP = hp;
            }
            if (boss != null && boss.gameObject.activeInHierarchy && !boss.isDead)
            {
                float hp = boss.HP;
                if (lastBossHP > 0f && hp < lastBossHP) totalBossDmg += (lastBossHP - hp);
                lastBossHP = hp;
            }

            // Measure every frame of a running segment, cutscenes included.
            if (phaseIdx >= 0)
            {
                if (realDt > 0 && realDt <= 1.0)
                {
                    segFrameMs.Add((float)(realDt * 1000.0));
                    segAllReal += realDt;
                }
                phaseSegGame += Time.unscaledDeltaTime;
                kit.Track(player, Time.unscaledDeltaTime);
                string st = phases.State();
                if (st != lastBossState)
                {
                    Debug.Log("RUB_BENCH_PHASE state " + lastBossState + " -> " + st + " at f=" + Time.frameCount +
                              " hp=" + (boss != null ? boss.HP.ToString("F1", Inv) : "-"));
                    lastBossState = st;
                }
            }

            // Cutscenes: before the fight and in its first transition (a boss intro), page and skip them as the window
            // mode does; later (a phase's own cutscene) page the dialogue only and let it play, skipping only one that
            // outlasts the transition cap.
            if (cutscene || !canMove)
            {
                if (pad != null)
                {
                    bool skip = !inDeath && (phaseIdx <= 0 || (phaseTransition && phaseSegGame > transCap * 0.8f));
                    if (skip)
                    {
                        pad.Start = skipHoldFrames % SkipHoldCycle >= SkipReleaseFrames;
                        skipHoldFrames++;
                    }
                    if (nowSec >= nextSkip)
                    {
                        nextSkip = (float)nowSec + 0.5f;
                        pad.Cross = true;
                    }
                    // The execution cutscene is a chain of button prompts (L1, then Square, ...): one of the four
                    // buttons every 8 frames, each held 3.
                    if (inDeath)
                    {
                        int k = (int)(phaseSegGame * 50f);
                        if (k % 8 < 3)
                        {
                            switch ((k / 8) % 4)
                            {
                                case 0: pad.L1 = true; break;
                                case 1: pad.Square = true; break;
                                case 2: pad.Triangle = true; break;
                                default: pad.Circle = true; break;
                            }
                        }
                    }
                }
                if (inDeath) DeathAdvance();
                else if (phaseIdx >= 0) PhaseAdvance(boss, false);
                return;
            }
            skipHoldFrames = 0;
            if (inDeath)
            {
                DriveExecution(player);
                DeathAdvance();
                return;
            }

            Vector3[] walk;
            if (phaseIdx < 0 && player != null && pad != null && (boss == null || !boss.gameObject.activeInHierarchy) &&
                WalkIns.TryGetValue(targetScene, out walk) && walkStep < walk.Length)
            {
                if (!walkLogged)
                {
                    walkLogged = true;
                    Debug.Log("RUB_BENCH_FIGHT walk-in starts at f=" + Time.frameCount + " from " + player.transform.position.ToString("F2"));
                }
                pad.StickL = new Vector2(walk[walkStep].x, walk[walkStep].y);
                walkStepTime += Time.deltaTime;
                if (walkStepTime >= walk[walkStep].z)
                {
                    walkStep++;
                    walkStepTime = 0f;
                    Debug.Log("RUB_BENCH_FIGHT walk-in step " + walkStep + "/" + walk.Length + " done at f=" + Time.frameCount +
                              " at " + player.transform.position.ToString("F2"));
                }
                return;
            }

            EnemyCoreBase target = PickTarget(player, boss, level);
            if (target == null && player != null && !sensorWarped && nowSec - sceneLoadedAt > 1.5f)
                WarpToSensor(player);
            TrackPriestWindSwirls(boss, player);
            if (ghostBowMode) TrackGhostBowPuppet(boss);
            bool inFight = player != null && target != null && target.gameObject.activeInHierarchy && !target.isDead;
            if (inFight && fullKit)
            {
                kit.Ensure(gp, player);
                if (phaseIdx >= 0 && !phaseTransition && phaseSegGame >= 12f && kit.Crits == 0 && !kitEffectForced)
                {
                    kitEffectForced = true;
                    kit.ForceStrikeEffect(player, target);
                }
            }
            if (phaseIdx >= 0)
            {
                cover.Update(coverAttacks && !phaseTransition && inFight);
                if (coverAttacks && !phaseTransition && inFight && phaseSegGame >= 10f && !prereqDone)
                {
                    prereqDone = true;
                    AttackPrerequisites(boss);
                }
            }
            if (inFight && pad != null)
                DriveFight(player, target, (float)nowSec);

            if (phaseIdx < 0)
            {
                // The fight starts: the plan is read from the boss as it is now.
                if (!inFight || boss == null || bossStartHP <= 0f && !(boss is PlagueRootCore)) return;
                phases = FightPhaseDriver.Create(boss, bossStartHP);
                if (phases == null || phases.Count == 0) return;
                Debug.Log("RUB_BENCH_PHASE plan scene=" + targetScene + " " + phases.Describe() + " at f=" + Time.frameCount);
                lastBossState = phases.State();
                StartPhaseSegment(0, true);
                return;
            }
            PhaseAdvance(boss, inFight);
        }

        void StartPhaseSegment(int idx, bool transition)
        {
            phaseIdx = idx;
            phaseTransition = transition;
            phaseSegGame = 0f;
            segStartFrame = Time.frameCount;
            segFrameMs.Clear();
            segAllReal = 0;
            segDmgStart = totalBossDmg;
            phaseSegCount++;
            kit.ResetSegment();
            kitEffectForced = false;
            prereqDone = false;
            windSwirlsActive = false;
            inhalationEvadeFrames = 0;
            ghostBowPuppetActive = false;
            ghostBowFireWallActive = false;
            ghostBowFireWallSeen = false;
            ghostBowFireWallSeenAt = -1f;
            ghostBowFireWallCount = 0;
            if (!transition) cover.BeginPhase();
            if (transition)
                Debug.Log("RUB_BENCH_PHASE enter p" + (idx + 1) + "/" + phases.Count + " " + phases.Label(idx) + " at f=" + Time.frameCount +
                          " state=" + phases.State());
            else
            {
                phaseState = phases.State();
                Debug.Log("RUB_BENCH_PHASE run p" + (idx + 1) + "/" + phases.Count + " " + phases.Label(idx) + " at f=" + Time.frameCount +
                          " state=" + phaseState);
            }
        }

        void PhaseAdvance(EnemyCoreBase boss, bool inFight)
        {
            if (phaseTransition && phaseIdx > 0 && !phases.Entered(phaseIdx))
                phases.Enter(phaseIdx);
            phases.Hold(phaseIdx);

            if (phaseTransition)
            {
                bool ready = phaseSegGame >= transSeconds && phases.Entered(phaseIdx) && inFight;
                bool capped = phaseSegGame >= transCap;
                if (!ready && !capped) return;
                if (capped && !ready)
                    Debug.Log("RUB_BENCH_PHASE transition p" + (phaseIdx + 1) + " hit its " + transCap.ToString("F0", Inv) +
                              " s cap at f=" + Time.frameCount + " entered=" + (phases.Entered(phaseIdx) ? 1 : 0) + " inFight=" + (inFight ? 1 : 0));
                FinishPhaseSegment(boss);
                StartPhaseSegment(phaseIdx, false);
                return;
            }
            // A fight with one phase (PlagueLevel: its shadows and lunges come from timers and dice, not HP) runs it twice
            // as long, so its slower attacks come round.
            float baseDur = phaseSeconds;
            if (phaseSecondsPerPhase != null && phaseSecondsPerPhase.Length > 0)
                baseDur = phaseSecondsPerPhase[phaseIdx < phaseSecondsPerPhase.Length ? phaseIdx : phaseSecondsPerPhase.Length - 1];
            float targetDur = phases.Count == 1 ? baseDur * 2f : baseDur;
            if (phaseSegGame < targetDur) return;
            // Don't cut CultLevel's phase short while Priest's Inhalation (16.3 s) -> WindSwirlsAttack (8.6 s) is running.
            var priest = boss as PriestCore;
            if (priest != null && phaseSegGame < targetDur + 25f && IsPriestWindSwirlBusy(priest))
                return;
            // Opt-in RUBINITE_BENCH_GHOST_BOW=1: extend GhostLevel p1 (up to +90 s) until Ghost possesses a Bow
            // puppet and spawns FireWall, then run 15 s of Bow Puppet combat so FireWall + BowAttack1 are covered.
            var ghost = boss as GhostCore;
            if (ghostBowMode && ghost != null && phaseIdx == 0 && phaseSegGame < targetDur + 90f)
            {
                if (!ghostBowFireWallSeen || phaseSegGame - ghostBowFireWallSeenAt < 15f)
                    return;
            }
            FinishPhaseSegment(boss);
            if (phaseIdx + 1 < phases.Count)
            {
                StartPhaseSegment(phaseIdx + 1, true);
                return;
            }
            if (deathSeconds > 0f)
            {
                StartDeath();
                return;
            }
            EndPhases();
        }

        void StartDeath()
        {
            inDeath = true;
            deathKilled = false;
            phaseTransition = false;
            phaseSegGame = 0f;
            segStartFrame = Time.frameCount;
            segFrameMs.Clear();
            segAllReal = 0;
            segDmgStart = totalBossDmg;
            phaseSegCount++;
            kit.ResetSegment();
            Debug.Log("RUB_BENCH_PHASE death at f=" + Time.frameCount + " state=" + phases.State());
        }

        float deathBeat;

        void DeathAdvance()
        {
            if (phaseSegGame >= deathBeat)
            {
                deathBeat = phaseSegGame + 2f;
                GamePlayCore gp = null;
                try { gp = GamePlayCore.Instance; } catch { }
                PlayerCore pl = gp != null ? gp.player : null;
                InteractItem sel = pl != null && pl.interactAction != null ? pl.interactAction.selection : null;
                Debug.Log("RUB_BENCH_PHASE death beat t=" + phaseSegGame.ToString("F1", Inv) + " f=" + Time.frameCount +
                          " player=" + (pl != null ? pl.state + "@" + pl.transform.position.ToString("F1") : "-") +
                          " cutscene=" + (gp != null && gp.isCutSceneMode ? 1 : 0) + " move=" + (gp != null && gp.enablePlayerMovement ? 1 : 0) +
                          " item=" + (execItem != null ? execItem.name + "@" + execItem.transform.position.ToString("F1") : "-") +
                          " selection=" + (sel != null ? sel.name : "-"));
            }
            if (!deathKilled && phases.Kill())
            {
                deathKilled = true;
                Debug.Log("RUB_BENCH_PHASE death: the boss is dead at f=" + Time.frameCount);
            }
            if (phaseSegGame >= deathSeconds) FinishDeath(phases.State());
        }

        // The execution: the dead boss turns on an InteractItem (BeastCore.executionChecker, Guardian's
        // ExecutionInteractItem, ...). The player selects it with a 1-unit ray along its facing (InteractAction), so
        // the bot walks onto the active InteractItem nearest the boss and presses Triangle (Interact) every half
        // second. If the execution hasn't started 8 s after the item came on, the item's own Interact() is called.
        InteractItem execItem;
        float execSince;
        bool execForced;

        void DriveExecution(PlayerCore player)
        {
            if (pad == null || player == null || !deathKilled) return;
            Transform boss = phases.Focus();
            if (execItem == null || !execItem.isActiveAndEnabled)
            {
                execItem = null;
                float best = float.MaxValue;
                Vector3 from = boss != null ? boss.position : player.transform.position;
                foreach (var it in FindObjectsByType<InteractItem>(FindObjectsSortMode.None))
                {
                    // Only the execution (a boss's ExecutionInteractItem / executionChecker): not a dialogue, a door or
                    // a pick-up the level turns on after the fight.
                    if (it == null || !it.isActiveAndEnabled || it.name.IndexOf("Execution", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    var col = it.GetComponent<Collider2D>();
                    if (col == null || !col.enabled) continue;
                    float d = (it.transform.position - from).sqrMagnitude;
                    if (d < best) { best = d; execItem = it; }
                }
                if (execItem == null) return;
                execSince = phaseSegGame;
                Debug.Log("RUB_BENCH_PHASE death: execution item " + execItem.name + " at f=" + Time.frameCount);
            }
            var c = execItem.GetComponent<Collider2D>();
            Vector3 target = c != null ? (Vector3)c.bounds.center : execItem.transform.position;
            Vector3 pPos = player.center != null ? player.center.position : player.transform.position;
            Vector2 dv = new Vector2(target.x - pPos.x, target.y - pPos.y);
            if (dv.magnitude > 0.35f) pad.StickL = dv.normalized;
            if ((int)(phaseSegGame * 50f) % 25 < 3) pad.Triangle = true;
            if (!execForced && phaseSegGame - execSince > 8f && player.state != PlayerCore.State.Interact)
            {
                execForced = true;
                Debug.Log("RUB_BENCH_PHASE death: " + execItem.name + ".Interact() at f=" + Time.frameCount +
                          " (the pad didn't select it; player at " + pPos.ToString("F2") + ", item at " + target.ToString("F2") + ")");
                execItem.Interact();
            }
        }

        void FinishDeath(string state)
        {
            int n = segFrameMs.Count;
            double fps = segAllReal > 0 ? n / segAllReal : 0;
            float p99 = Percentile(segFrameMs, 0.99);
            float max = 0f;
            for (int i = 0; i < n; i++) if (segFrameMs[i] > max) max = segFrameMs[i];
            Debug.Log("RUB_PERF_SEG seg=" + phaseSegCount + " scene=" + targetScene + " cut=phases kind=death phase=d of=" + phases.Count +
                      " range=dead state=" + (state ?? "left").Replace(' ', '_') + " frames=" + segStartFrame + "-" + Time.frameCount +
                      " n=" + n + " game_s=" + phaseSegGame.ToString("F1", Inv) + " fps=" + fps.ToString("F2", Inv) +
                      " p50=" + Percentile(segFrameMs, 0.50).ToString("F2", Inv) + " p99=" + p99.ToString("F2", Inv) +
                      " max=" + max.ToString("F1", Inv) + " killed=" + (deathKilled ? 1 : 0) + kit.Describe());
            phaseAllMs.AddRange(segFrameMs);
            inDeath = false;
            EndPhases();
        }

        void EndPhases()
        {
            phasesDone = true;
            var sb = new StringBuilder();
            sb.Append("RUB_PERF_PHASES scene=").Append(targetScene).Append(" phases=").Append(phases.Count)
              .Append(" segments=").Append(phaseSegCount)
              .Append(" n=").Append(phaseAllMs.Count)
              .Append(" p99=").Append(Percentile(phaseAllMs, 0.99).ToString("F2", Inv))
              .Append(" god=").Append(godRefills).Append(" | ").Append(string.Join(" | ", phaseSummary.ToArray()));
            Debug.Log(sb.ToString());
            if (quitWhenDone)
            {
                Debug.Log("RUB_BENCH_FIGHT done, calling Application.Quit(0)");
                Application.Quit(0);
            }
        }

        void FinishPhaseSegment(EnemyCoreBase boss)
        {
            int n = segFrameMs.Count;
            double fps = segAllReal > 0 ? n / segAllReal : 0;
            float p99 = Percentile(segFrameMs, 0.99);
            float max = 0f;
            for (int i = 0; i < n; i++) if (segFrameMs[i] > max) max = segFrameMs[i];
            string kind = phaseTransition ? "transition" : "phase";
            string name = (phaseTransition ? "t" : "p") + (phaseIdx + 1);
            string state = phaseTransition ? phases.State() : phaseState;
            Debug.Log("RUB_PERF_SEG seg=" + phaseSegCount + " scene=" + targetScene + " cut=phases kind=" + kind +
                      " phase=" + name + " of=" + phases.Count + " range=" + phases.Label(phaseIdx) + " state=" + state.Replace(' ', '_') +
                      " frames=" + segStartFrame + "-" + Time.frameCount + " n=" + n +
                      " game_s=" + phaseSegGame.ToString("F1", Inv) +
                      " fps=" + fps.ToString("F2", Inv) +
                      " p50=" + Percentile(segFrameMs, 0.50).ToString("F2", Inv) +
                      " p99=" + p99.ToString("F2", Inv) +
                      " max=" + max.ToString("F1", Inv) +
                      " bossHP=" + (boss != null ? boss.HP.ToString("F1", Inv) : "-") +
                      " bossDmg=" + (totalBossDmg - segDmgStart).ToString("F1", Inv) +
                      " attacks=" + attackPresses + " god=" + godRefills + kit.Describe());
            if (!phaseTransition)
                Debug.Log(cover.Describe(name));
            if (!phaseTransition)
                phaseSummary.Add(name + "(" + state.Replace(' ', '_') + ") fps=" + fps.ToString("F1", Inv) + " p99=" + p99.ToString("F1", Inv));
            phaseAllMs.AddRange(segFrameMs);
        }

        void WarpToSensor(PlayerCore player)
        {
            sensorWarped = true;
            foreach (var col in FindObjectsByType<Collider2D>(FindObjectsSortMode.None))
            {
                if (!col.isTrigger) continue;
                bool isSensor = false;
                foreach (var mb in col.GetComponents<MonoBehaviour>())
                {
                    if (mb != null && mb.GetType().Name.IndexOf("PlayerSensor", StringComparison.Ordinal) >= 0)
                    {
                        isSensor = true;
                        break;
                    }
                }
                if (!isSensor) continue;
                Vector3 dst = col.bounds.center;
                dst.z = player.transform.position.z;
                Debug.Log("RUB_BENCH_FIGHT sensor warp -> " + col.name + " at " + dst.ToString("F1"));
                player.transform.position = dst;
                var rb = player.GetComponent<Rigidbody2D>();
                if (rb != null) rb.position = dst;
                return;
            }
        }

        static EnemyCoreBase PickTarget(PlayerCore player, EnemyCoreBase boss, LevelManager level)
        {
            if (boss != null && boss.gameObject.activeInHierarchy && !boss.isDead && boss.HP > 0f)
            {
                // PlagueRootCore is hit through its snake bodies (PlagueRootBodyManager)
                if (boss.GetType().Name != "PlagueRootCore")
                    return boss;
            }
            if (player == null) return boss;
            EnemyCoreBase best = null;
            float bestDist = float.MaxValue;
            Vector3 from = player.transform.position;
            foreach (var e in FindObjectsByType<EnemyCoreBase>(FindObjectsSortMode.None))
            {
                if (e == null || e == boss || !e.gameObject.activeInHierarchy || e.isDead || e.HP <= 0f) continue;
                float d = (e.transform.position - from).sqrMagnitude;
                if (d < bestDist)
                {
                    bestDist = d;
                    best = e;
                }
            }
            return best ?? boss;
        }

        void KitTo(KitStep step)
        {
            kitStep = step;
            kitStepAt = kitClock;
            kitFrames = 0;
            kitPress = 0;
        }

        // The full kit (RUBINITE_BENCH_KIT=full, phase mode): returns true when it drove the buttons this frame, false to
        // let the plain bot (slashes, dodges) run.
        Vector2 aimDir = Vector2.right;

        bool DriveKit(PlayerCore player, float dist)
        {
            kitClock += Time.unscaledDeltaTime;
            float t = kitClock - kitStepAt;
            kitFrames++;
            FocusItem focus = player.currentFocusTarget;
            switch (kitStep)
            {
                case KitStep.Melee:
                    // Slashes and dodges for 2 s, then the aimed strike (or, every other cycle, the special attack and
                    // the charged shot).
                    if (t >= 2f) KitTo(kitNextIsCharge ? KitStep.Special : KitStep.Aim);
                    return false;
                case KitStep.Special:
                    // The special attack: Square while the focus button is held, three times in 1.5 s.
                    pad.R1 = true;
                    if (kitFrames % 25 < 3) pad.Square = true;
                    if (t >= 1.5f) KitTo(KitStep.Charge);
                    return true;
                case KitStep.Aim:
                    // Aim at the boss until it has a mark (or 5 s), then strike. On a pad the game aims along the
                    // left stick (AimingAction.CheckNewTarget: within 40 degrees, 120 inside 1.8 units), so the stick
                    // points straight at the boss.
                    pad.R1 = true;
                    pad.StickL = aimDir;
                    if (kitFrames == 1) kitAimAt = kitClock;
                    if (t >= 5f || (focus != null && focus.currentFocusCount >= 1 && t >= 1f)) KitTo(KitStep.Strike);
                    return true;
                case KitStep.Strike:
                    // The critical strike (L1) within reach of a marked target: Blood Blade, Blood Needle and Detonate
                    // Blood start from it.
                    if (kitPress == 0 && dist > 3f && t < 3f) return false;
                    if (kitPress == 0)
                        Debug.Log("RUB_BENCH_KIT strike at f=" + Time.frameCount + " marks=" + (focus != null ? focus.currentFocusCount : -1) +
                                  " dist=" + dist.ToString("F1", Inv) + " state=" + player.state + " aimed_s=" + (kitStepAt - kitAimAt).ToString("F1", Inv));
                    if (kitPress++ < 3) pad.L1 = true;
                    if (kitPress >= 60) KitTo(KitStep.StrikeMelee);
                    return true;
                case KitStep.StrikeMelee:
                    // Slashes with the strike skills up, and a special attack with Blood Blade's blade.
                    if (t >= 4f)
                    {
                        kitNextIsCharge = !kitNextIsCharge;
                        KitTo(KitStep.Melee);
                        return false;
                    }
                    if (t >= 2.5f && t < 3.2f)
                    {
                        pad.R1 = true;
                        if (kitFrames % 20 < 3) pad.Square = true;
                        return true;
                    }
                    return false;
                case KitStep.Charge:
                    // The charged shot: Circle held past the charge time, let go, pressed again.
                    pad.Circle = true;
                    if ((player.shootAction != null && player.shootAction.holdingCharge) || t >= 3f) KitTo(KitStep.ChargeRelease);
                    return true;
                case KitStep.ChargeRelease:
                    if (kitFrames >= 3) KitTo(KitStep.ChargeFire);
                    return true;
                case KitStep.ChargeFire:
                    if (kitFrames <= 3) pad.Circle = true;
                    if (t >= 1f) KitTo(KitStep.Retreat);
                    return true;
                case KitStep.Retreat:
                    // Back off from the boss for 4 s (dashing away while inside 7.5 units), as a player does between
                    // attacks: ranged attacks (Master's IdleToThrowKnife* requires dist > 6) wait for a player outside
                    // melee range.
                    pad.StickL = -aimDir;
                    if (dist < 7.5f && kitFrames % 30 < 3) pad.Cross = true;
                    if (t >= 4f)
                    {
                        kitNextIsCharge = !kitNextIsCharge;
                        KitTo(KitStep.Melee);
                    }
                    return true;
            }
            return false;
        }

        static bool IsPriestInhaling(PriestCore priest)
        {
            if (priest == null || !priest.gameObject.activeInHierarchy || priest.isDead) return false;
            if (priest.animatorController != null)
            {
                EnemyAnimationType anim = priest.animatorController.CurrentAnimation(0);
                if (anim == EnemyAnimationType.Special01 || anim == EnemyAnimationType.Special02)
                    return true;
            }
            if (priest.eatBool != null && priest.eatBool.activeSelf) return true;
            if (priest.inhalationArea != null && priest.inhalationArea.gameObject.activeInHierarchy) return true;
            return false;
        }

        static bool IsPriestWindSwirlBusy(PriestCore priest)
        {
            if (priest == null || !priest.gameObject.activeInHierarchy || priest.isDead) return false;
            if (IsPriestInhaling(priest)) return true;
            if (priest.animatorController != null)
            {
                EnemyAnimationType anim = priest.animatorController.CurrentAnimation(0);
                if (anim == EnemyAnimationType.Attack03 || anim == EnemyAnimationType.Special04)
                    return true;
            }
            if (priest.WindSwirls_Left != null && priest.WindSwirls_Left.activeInHierarchy) return true;
            if (priest.WindSwirls_Right != null && priest.WindSwirls_Right.activeInHierarchy) return true;
            return false;
        }

        void TrackGhostBowPuppet(EnemyCoreBase boss)
        {
            if (!ghostBowMode) return;
            var ghost = boss as GhostCore;
            if (ghost == null) return;
            GhostPuppetCore cur = ghost.currentPupet;
            bool isBow = cur != null && cur.gameObject.activeInHierarchy && !cur.isDead &&
                         cur.puppetType == GhostPuppetCore.PuppetType.Bow;
            if (isBow && !ghostBowPuppetActive)
            {
                ghostBowPuppetActive = true;
                Debug.Log("RUB_BENCH_FIGHT Ghost BowPuppet active phase=" + (phaseMode ? ("p" + (phaseIdx + 1)) : ("seg" + (segIndex + 1))) +
                          " game_s=" + phaseSegGame.ToString("F1", Inv) + " f=" + Time.frameCount);
            }
            else if (!isBow && ghostBowPuppetActive)
            {
                ghostBowPuppetActive = false;
            }

            bool hasFireWall = isBow && cur.fireWallForBowPuppet != null && cur.fireWallForBowPuppet.gameObject.activeInHierarchy;
            if (hasFireWall && !ghostBowFireWallActive)
            {
                ghostBowFireWallActive = true;
                ghostBowFireWallCount++;
                if (!ghostBowFireWallSeen)
                {
                    ghostBowFireWallSeen = true;
                    ghostBowFireWallSeenAt = phaseSegGame;
                }
                Debug.Log("RUB_BENCH_FIGHT Ghost BowPuppet FireWall active count=" + ghostBowFireWallCount +
                          " phase=" + (phaseMode ? ("p" + (phaseIdx + 1)) : ("seg" + (segIndex + 1))) +
                          " game_s=" + phaseSegGame.ToString("F1", Inv) + " f=" + Time.frameCount);
            }
            else if (!hasFireWall && ghostBowFireWallActive)
            {
                ghostBowFireWallActive = false;
            }
        }

        void TrackPriestWindSwirls(EnemyCoreBase boss, PlayerCore player)
        {
            var priest = boss as PriestCore;
            if (priest == null) return;
            bool left = priest.WindSwirls_Left != null && priest.WindSwirls_Left.activeInHierarchy;
            bool right = priest.WindSwirls_Right != null && priest.WindSwirls_Right.activeInHierarchy;
            bool active = left || right;
            if (active && !windSwirlsActive)
            {
                windSwirlsActive = true;
                windSwirlsCount++;
                Vector3 pPos = player != null ? (player.center != null ? player.center.position : player.transform.position) : Vector3.zero;
                Vector3 tPos = priest.center != null ? priest.center.position : priest.transform.position;
                float dist = player != null ? Vector2.Distance(pPos, tPos) : -1f;
                Debug.Log("RUB_BENCH_FIGHT WindSwirls active side=" + (left ? "Left" : "Right") +
                          " count=" + windSwirlsCount +
                          " phase=" + (phaseMode ? ("p" + (phaseIdx + 1)) : ("seg" + (segIndex + 1))) +
                          " game_s=" + phaseSegGame.ToString("F1", Inv) +
                          " dist=" + dist.ToString("F1", Inv) +
                          " f=" + Time.frameCount);
            }
            else if (!active && windSwirlsActive)
            {
                windSwirlsActive = false;
            }
        }

        void DriveFight(PlayerCore player, EnemyCoreBase target, float now)
        {
            var priest = target as PriestCore;
            Vector3 pPos = player.center != null ? player.center.position : player.transform.position;
            Vector3 tPos = (priest != null && priest.center != null) ? priest.center.position : target.transform.position;
            Vector2 delta = new Vector2(tPos.x - pPos.x, tPos.y - pPos.y);
            float dist = delta.magnitude;
            Vector2 dir = dist > 0.01f ? delta / dist : Vector2.right;

            // During Priest's Inhalation (Special01/Special02), run and dash away along the arena's X axis
            // (blended with gentle Y centering toward the midline so Ruby doesn't get pinned in a top/bottom corner)
            // to beat InhalationArea.power (7.5) and stay outside EatBool's 3.5-unit grab range so Inhalation
            // completes and branches into 0_WindSwirlsAttack (WindSwirls_Left / WindSwirls_Right).
            if (IsPriestInhaling(priest))
            {
                if (inhalationEvadeFrames == 0)
                    Debug.Log("RUB_BENCH_FIGHT Priest inhalation evade start dist=" + dist.ToString("F1", Inv) + " f=" + Time.frameCount);
                float dx = pPos.x - tPos.x;
                float escX;
                if (Mathf.Abs(dx) > 0.25f)
                    escX = dx > 0f ? 1f : -1f;
                else if (priest.centerPoint != null && Mathf.Abs(priest.centerPoint.position.x - tPos.x) > 0.25f)
                    escX = priest.centerPoint.position.x > tPos.x ? 1f : -1f;
                else
                    escX = tPos.x >= 0f ? -1f : 1f;
                float midY = priest.centerPoint != null ? priest.centerPoint.position.y : tPos.y;
                float dyMid = midY - pPos.y;
                float escY = Mathf.Abs(dyMid) > 1.5f ? Mathf.Clamp(dyMid * 0.25f, -0.4f, 0.4f) : 0f;
                pad.StickL = new Vector2(escX, escY).normalized;
                pad.StickR = dir;
                if (dist < 7f && inhalationEvadeFrames % 25 < 3)
                    pad.Cross = true;
                inhalationEvadeFrames++;
                return;
            }
            inhalationEvadeFrames = 0;

            // Move toward boss while outside melee range (~2.2 units), strafe slightly inside.
            if (dodgeFrames > 0)
            {
                pad.StickL = dodgeDir;
                pad.Cross = true;
                dodgeFrames--;
            }
            else if (dist > 2.2f)
            {
                pad.StickL = dir;
            }
            else
            {
                pad.StickL = new Vector2(-dir.y, dir.x) * 0.4f + dir * 0.6f;
            }
            pad.StickR = dir;

            aimDir = dir;
            if (phaseMode && fullKit && DriveKit(player, dist))
                return;

            // Periodic dash/dodge every 2.5-3.5s
            if (now >= nextDodge)
            {
                nextDodge = now + 2.5f + (float)rng.NextDouble();
                dodgeFrames = 3;
                float sign = rng.Next(2) == 0 ? 1f : -1f;
                dodgeDir = new Vector2(-dir.y * sign, dir.x * sign);
            }

            // Periodic Focus aiming (R1) + Critical Strike (L1) / Shoot (Circle) to exercise aiming masks & focus items
            if (now >= nextAim)
            {
                nextAim = now + 6.5f;
                aimUntil = now + 1.1f;
            }
            if (now < aimUntil)
            {
                pad.R1 = true;
                if (aimUntil - now < 0.2f)
                {
                    critFrames = 3;
                    pad.Circle = true;
                }
            }
            if (critFrames > 0)
            {
                pad.L1 = true;
                critFrames--;
            }

            // Regular melee attacks when near boss (every 0.25s)
            if (dist < 4.5f && now >= nextAttack)
            {
                nextAttack = now + 0.25f;
                attackFrames = 3;
                attackPresses++;
            }
            if (attackFrames > 0)
            {
                pad.Square = true;
                attackFrames--;
            }

            // Heal if low
            if (player.HPBottleCount > 0 && player.Attr != null && player.HP < player.Attr.maxHP * 0.6f && healFrames == 0)
                healFrames = 3;
            if (healFrames > 0)
            {
                pad.PadUp = true;
                healFrames--;
            }
        }
    }
}
