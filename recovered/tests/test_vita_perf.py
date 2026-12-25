"""Unit tests for RubCompat.VitaPerf reload-same-scene UnloadUnusedAssets skip and EmptyEnumerator."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

DRIVER_CS = r"""
using System;
using System.Collections;
using RubCompat;

namespace Radical
{
    public static class Runtime
    {
        public static string Target()
        {
            return Environment.GetEnvironmentVariable("TEST_RADICAL_TARGET") ?? "pc";
        }
    }
}

namespace UnityEngine
{
    public class Object
    {
        static int s_Next = 1;
        readonly int _id = s_Next++;
        public int GetInstanceID() { return _id; }
    }

    public static class Debug { public static void Log(object o) { } }

    public static class Time
    {
        public static float timeScale = 1f;
        public static float unscaledDeltaTime = 0.016f;
        public static float fixedDeltaTime = 0.016f;
        public static double timeSinceLevelLoadAsDouble = 0.0;
    }

    public static class Mathf
    {
        public static float Clamp(float v, float a, float b) { return v < a ? a : (v > b ? b : v); }
        public static float Clamp01(float v) { return Clamp(v, 0f, 1f); }
        public static float Min(float a, float b) { return a < b ? a : b; }
        public static float Max(float a, float b) { return a > b ? a : b; }
        public static int Max(int a, int b) { return a > b ? a : b; }
        public static int RoundToInt(float v) { return (int)Math.Round(v); }
        public static int CeilToInt(float v) { return (int)Math.Ceiling(v); }
    }

    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
        public float sqrMagnitude { get { return x * x + y * y + z * z; } }
        public float magnitude { get { return (float)Math.Sqrt(sqrMagnitude); } }
        public static float Dot(Vector3 a, Vector3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
        public static Vector3 operator +(Vector3 a, Vector3 b) { return new Vector3(a.x + b.x, a.y + b.y, a.z + b.z); }
        public static Vector3 operator -(Vector3 a, Vector3 b) { return new Vector3(a.x - b.x, a.y - b.y, a.z - b.z); }
        public static Vector3 operator *(Vector3 a, float s) { return new Vector3(a.x * s, a.y * s, a.z * s); }
    }

    public class GameObject : Object
    {
        public bool activeInHierarchy = true;
    }

    public class Component : Object
    {
        public GameObject gameObject = new GameObject();
    }

    public class Behaviour : Component
    {
        public bool enabled = true;
    }

    public class Transform : Component
    {
        public Vector3 position;
    }

    public static class Physics2D
    {
        public static int SyncCalls;
        public static void SyncTransforms() { SyncCalls++; }
    }

    public static class QualitySettings { public static int vSyncCount; }
    public static class Application { public static int targetFrameRate; }
}

namespace UnityEngine.SceneManagement
{
    public struct Scene { public string name; }
    public enum LoadSceneMode { Single = 0, Additive = 1 }
    public static class SceneManager
    {
        public static event Action<Scene, LoadSceneMode> sceneLoaded;
        public static void Emit(string name, LoadSceneMode mode)
        {
            if (sceneLoaded != null) sceneLoaded(new Scene { name = name }, mode);
        }
    }
}

public class PlayerAttr
{
    public int perfectDashFrameInDashStart;
    public int perfectDodgeFrameInHurtStart;
}

public class DashPressedStub { public float FalseTimer; }

public class PlayerCore : UnityEngine.Object
{
    public enum State { Alive = 0, Dead = 1 }
    public State state;
    public DashPressedStub dashWasPressed;
    public PlayerAttr Attr = new PlayerAttr();
}

public class TimeEffectManager { public bool pause; }

public class GamePlayCore
{
    public static GamePlayCore Instance;
    public TimeEffectManager timeEffectManager;
}

public class IColliderTrigger : UnityEngine.Behaviour { }
public class ColliderTrigger : IColliderTrigger
{
    public int PollCount;
    public int Hits;
    public int MaxHits = 1;
    public float TargetX = float.NaN;
    public float HalfWidth = 0.5f;
    public UnityEngine.Transform TrackedPoint;
    public bool DeactivateOnHit;
    public UnityEngine.GameObject OwnerGo;

    public void SimulatedPoll()
    {
        PollCount++;
        if (TrackedPoint != null && !float.IsNaN(TargetX))
        {
            if (Math.Abs(TrackedPoint.position.x - TargetX) <= HalfWidth && Hits < MaxHits)
            {
                Hits++;
                if (DeactivateOnHit && OwnerGo != null)
                    OwnerGo.activeInHierarchy = false;
            }
        }
    }
}

public class AttackTrigger : UnityEngine.Behaviour
{
    public IColliderTrigger colliderTrigger;
}

public class TreeRoot : UnityEngine.Behaviour
{
    public AttackTrigger attackTrigger;
}

namespace RubCompat
{
    static class FrameClock
    {
        public static int Count = 1;
        public static void Install() { }
    }

    static class Locks
    {
        public static void MarkMainThread(bool v) { }
    }

    static class RubFightBench
    {
        public static void Install(string scene) { }
    }
}

static class Driver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static int RunSweep(
        UnityEngine.Transform pointC,
        UnityEngine.Vector3 nextPos,
        TreeRoot root,
        UnityEngine.Vector3 targetC)
    {
        UnityEngine.Vector3 startPos;
        UnityEngine.Vector3 sweepEnd;
        ColliderTrigger ct;
        int steps = VitaPerf.BeginTreeRootPokeSweep(pointC, nextPos, root, targetC, out startPos, out sweepEnd, out ct);
        if (steps <= 0) return 0;
        for (int k = 1; k <= steps; k++)
        {
            if (!VitaPerf.StepTreeRootPoke(pointC, root, ct, startPos, sweepEnd, k, steps))
                break;
            ct.SimulatedPoll();
        }
        VitaPerf.EndTreeRootPokeSweep(pointC, nextPos);
        return steps;
    }

    static bool Near(UnityEngine.Vector3 a, UnityEngine.Vector3 b)
    {
        return (a - b).magnitude < 1e-4f;
    }

    public static int Main(string[] args)
    {
        if (args[0] == "treeroot")
        {
            bool expectSweep = args[1] == "on";
            var pt = new UnityEngine.Transform();
            var ct = new ColliderTrigger { TrackedPoint = pt, HalfWidth = 0.7f, TargetX = 2.5f };
            var at = new AttackTrigger { colliderTrigger = ct };
            ct.OwnerGo = at.gameObject;
            var root = new TreeRoot { attackTrigger = at };

            // 1. 30 fps step (5.0 units along +X) with target at x=2.5 (would tunnel past 0.7 half-width without sweep)
            pt.position = new UnityEngine.Vector3(0f, 0f, 0f);
            UnityEngine.Physics2D.SyncCalls = 0;
            int steps = RunSweep(pt, new UnityEngine.Vector3(5f, 0f, 0f), root, new UnityEngine.Vector3(15f, 0f, 0f));
            Assert(Near(pt.position, new UnityEngine.Vector3(5f, 0f, 0f)), "pointC must end at nextPos");
            if (!expectSweep)
            {
                Assert(steps == 0, "Expected sweep disabled (0 steps), got " + steps);
                Assert(UnityEngine.Physics2D.SyncCalls == 0, "Disabled sweep must not call SyncTransforms");
                Assert(ct.PollCount == 0, "Disabled sweep must not poll ColliderTrigger");
                Console.WriteLine("VITA_PERF_TREEROOT_OK:off");
                return 0;
            }
            Assert(steps == 4, "5.0-unit 30fps step should divide into 4 sub-steps, got " + steps);
            Assert(UnityEngine.Physics2D.SyncCalls == 4, "Expected 4 SyncTransforms calls, got " + UnityEngine.Physics2D.SyncCalls);
            Assert(ct.PollCount == 4, "Expected 4 polls, got " + ct.PollCount);
            Assert(ct.Hits == 1, "Target at x=2.5 must be hit exactly once (maxHitCount=1), got " + ct.Hits);

            // 2. 40 fps step (3.75 units) -> 3 sub-steps
            pt.position = new UnityEngine.Vector3(0f, 0f, 0f);
            ct.PollCount = 0; ct.Hits = 0; ct.TargetX = 2.5f;
            UnityEngine.Physics2D.SyncCalls = 0;
            steps = RunSweep(pt, new UnityEngine.Vector3(3.75f, 0f, 0f), root, new UnityEngine.Vector3(15f, 0f, 0f));
            Assert(steps == 3, "3.75-unit 40fps step should divide into 3 sub-steps, got " + steps);
            Assert(ct.Hits == 1, "40fps sweep must hit target once");

            // 3. 60 fps step (2.5 units) -> 2 sub-steps
            pt.position = new UnityEngine.Vector3(0f, 0f, 0f);
            ct.PollCount = 0; ct.Hits = 0; ct.TargetX = 1.25f;
            steps = RunSweep(pt, new UnityEngine.Vector3(2.5f, 0f, 0f), root, new UnityEngine.Vector3(15f, 0f, 0f));
            Assert(steps == 2, "2.5-unit 60fps step should divide into 2 sub-steps, got " + steps);
            Assert(ct.Hits == 1, "60fps sweep must hit target once");

            // 4. Final step overshooting targetC: must clamp sweep at targetC (never poll beyond wall),
            //    yet restore pointC.position = nextPos so AttackCoroutine's wasPassTarget becomes true!
            pt.position = new UnityEngine.Vector3(13f, 0f, 0f);
            ct.PollCount = 0; ct.Hits = 0; ct.TargetX = 17.5f; // beyond targetC=15
            steps = RunSweep(pt, new UnityEngine.Vector3(18f, 0f, 0f), root, new UnityEngine.Vector3(15f, 0f, 0f));
            Assert(steps == 2, "Overshoot clamp (13->15) should take 2 sub-steps, got " + steps);
            Assert(ct.Hits == 0, "Must never poll beyond targetC (17.5 > 15)");
            Assert(Near(pt.position, new UnityEngine.Vector3(18f, 0f, 0f)), "pointC must be restored to nextPos after overshoot clamp");

            // And a target right at targetC=15 MUST be hit before AttackCoroutine disables attackTrigger:
            pt.position = new UnityEngine.Vector3(13f, 0f, 0f);
            ct.PollCount = 0; ct.Hits = 0; ct.TargetX = 15f;
            steps = RunSweep(pt, new UnityEngine.Vector3(18f, 0f, 0f), root, new UnityEngine.Vector3(15f, 0f, 0f));
            Assert(ct.Hits == 1, "Target at targetC=15 must be hit on final step");
            Assert(Near(pt.position, new UnityEngine.Vector3(18f, 0f, 0f)), "pointC must still be restored to nextPos");

            // 5. Early stop if attackTrigger deactivates mid-sweep, still restoring pointC to nextPos:
            pt.position = new UnityEngine.Vector3(0f, 0f, 0f);
            ct.PollCount = 0; ct.Hits = 0; ct.TargetX = 1.25f; ct.DeactivateOnHit = true;
            steps = RunSweep(pt, new UnityEngine.Vector3(5f, 0f, 0f), root, new UnityEngine.Vector3(15f, 0f, 0f));
            Assert(ct.Hits == 1 && ct.PollCount == 1, "Deactivating on sub-step 1 must stop remaining polls");
            Assert(Near(pt.position, new UnityEngine.Vector3(5f, 0f, 0f)), "Early break must still restore pointC to nextPos");

            // 6. Zero-distance step is a safe no-op
            at.gameObject.activeInHierarchy = true;
            ct.DeactivateOnHit = false;
            ct.PollCount = 0;
            pt.position = new UnityEngine.Vector3(4f, 0f, 0f);
            steps = RunSweep(pt, new UnityEngine.Vector3(4f, 0f, 0f), root, new UnityEngine.Vector3(15f, 0f, 0f));
            Assert(steps == 0 && ct.PollCount == 0, "Zero-distance step must not poll");

            Console.WriteLine("VITA_PERF_TREEROOT_OK:on");
            return 0;
        }

        bool expectSkip = args[0] == "skip";
        Assert(VitaPerf.SkipReloadSameSceneUnload() == expectSkip,
            "SkipReloadSameSceneUnload expected " + expectSkip);

        IEnumerator e1 = VitaPerf.EmptyEnumerator();
        IEnumerator e2 = VitaPerf.EmptyEnumerator();
        Assert(e1 != null, "EmptyEnumerator must be non-null");
        Assert(ReferenceEquals(e1, e2), "EmptyEnumerator must be a zero-alloc cached singleton");
        Assert(!e1.MoveNext(), "EmptyEnumerator.MoveNext() must return false immediately");
        Assert(e1.Current == null, "EmptyEnumerator.Current must be null");
        e1.Reset();
        Assert(!e1.MoveNext(), "EmptyEnumerator.MoveNext() stays false after Reset()");

        Console.WriteLine("VITA_PERF_RELOAD_UNLOAD_OK:" + args[0]);
        return 0;
    }
}
"""


class VitaPerfReloadUnloadTest(unittest.TestCase):
    def test_skip_reload_unload_defaults_and_overrides(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            driver_cs = tmp_path / "Driver.cs"
            driver_exe = tmp_path / "Driver.exe"
            driver_cs.write_text(DRIVER_CS, encoding="utf-8")

            cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/optimize+",
                "/warnaserror+",
                f"/out:{driver_exe}",
                str(REPO / "recovered" / "compat" / "VitaEnv.cs"),
                str(REPO / "recovered" / "compat" / "VitaPerf.cs"),
                str(driver_cs),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")

            cases = [
                ("skip", {"TEST_RADICAL_TARGET": "vita"}),
                ("run", {"TEST_RADICAL_TARGET": "pc"}),
                ("run", {"TEST_RADICAL_TARGET": "vita", "RUBINITE_SKIP_RELOAD_UNLOAD": "0"}),
                ("skip", {"TEST_RADICAL_TARGET": "pc", "RUBINITE_SKIP_RELOAD_UNLOAD": "1"}),
                ("run", {"TEST_RADICAL_TARGET": "vita", "RADICAL_GAME_SKIP_RELOAD_UNLOAD": "0"}),
                ("skip", {"TEST_RADICAL_TARGET": "pc", "RADICAL_GAME_SKIP_RELOAD_UNLOAD": "1"}),
            ]
            for expected, extra_env in cases:
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.startswith("RUBINITE_") and not k.startswith("RADICAL_GAME_")
                }
                env.update(extra_env)
                run = subprocess.run([str(driver_exe), expected], capture_output=True, text=True, env=env)
                self.assertEqual(run.returncode, 0, f"case={extra_env} failed:\n{run.stdout}\n{run.stderr}")
                self.assertIn(f"VITA_PERF_RELOAD_UNLOAD_OK:{expected}", run.stdout)

    def test_treeroot_poke_sweep_defaults_overrides_and_geometry(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            driver_cs = tmp_path / "Driver.cs"
            driver_exe = tmp_path / "Driver.exe"
            driver_cs.write_text(DRIVER_CS, encoding="utf-8")

            cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/optimize+",
                "/warnaserror+",
                f"/out:{driver_exe}",
                str(REPO / "recovered" / "compat" / "VitaEnv.cs"),
                str(REPO / "recovered" / "compat" / "VitaPerf.cs"),
                str(driver_cs),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")

            cases = [
                ("on", {"TEST_RADICAL_TARGET": "vita"}),
                ("off", {"TEST_RADICAL_TARGET": "pc"}),
                ("on", {"TEST_RADICAL_TARGET": "pc", "RUBINITE_FIXED_STEP": "auto"}),
                ("on", {"TEST_RADICAL_TARGET": "pc", "RUBINITE_FIXED_STEP": "40"}),
                ("on", {"TEST_RADICAL_TARGET": "pc", "RUBINITE_TREEROOT_SWEEP": "1"}),
                ("off", {"TEST_RADICAL_TARGET": "vita", "RUBINITE_TREEROOT_SWEEP": "0"}),
                ("off", {"TEST_RADICAL_TARGET": "vita", "RADICAL_GAME_TREEROOT_SWEEP": "0"}),
                ("on", {"TEST_RADICAL_TARGET": "pc", "RADICAL_GAME_TREEROOT_SWEEP": "1"}),
            ]
            for expected, extra_env in cases:
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.startswith("RUBINITE_") and not k.startswith("RADICAL_GAME_")
                }
                env.update(extra_env)
                run = subprocess.run([str(driver_exe), "treeroot", expected], capture_output=True, text=True, env=env)
                self.assertEqual(run.returncode, 0, f"case={extra_env} failed:\n{run.stdout}\n{run.stderr}")
                self.assertIn(f"VITA_PERF_TREEROOT_OK:{expected}", run.stdout)


if __name__ == "__main__":
    unittest.main()
