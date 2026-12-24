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

    public static int Main(string[] args)
    {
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


if __name__ == "__main__":
    unittest.main()
