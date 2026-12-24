"""Unit tests for RubCompat.TimelineCameras DiscreteTime clip-bound quantization.

Compiles the real recovered/compat/TimelineCameras.cs with C# 5 (/langversion:5 /optimize+ /warnaserror+)
against minimal UnityEngine / Cinemachine / UnityEngine.Timeline stubs and verifies:
- Sub-picosecond start offset (Witch_FirstRunLevel WitchFirstRunAppear CM1 m_Start = 1.7763568394002505e-15)
  is active at director.time == 0.0 and clamps evalTime to clip.start so EvaluateMixIn never sees a negative
  relative time.
- Macro start offset (1e-6) is inactive at director.time == 0.0.
- Exclusive end bound uses DiscreteTime ticks: (7.6 - 1e-15) quantizes to endTick and is inactive, while
  (7.6 - 1e-6) is active.
- Edge cases: zero-duration and sub-picosecond clips, negative/sub-picosecond boundaries, NaN, +/-Infinity,
  huge double overflow guards, and end-to-end BrainUpdate() mix-in/mix-out evaluation.
"""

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
using System.Collections.Generic;
using Cinemachine;
using UnityEngine;
using UnityEngine.Playables;
using UnityEngine.SceneManagement;
using UnityEngine.Timeline;

namespace UnityEngine
{
    public enum FindObjectsInactive { Exclude, Include }
    public enum FindObjectsSortMode { None, InstanceID }

    public class Object
    {
        static int nextId = 1;
        readonly int id = nextId++;
        public static readonly List<PlayableDirector> AllDirectors = new List<PlayableDirector>();

        public int GetInstanceID() { return id; }

        public static T[] FindObjectsByType<T>(FindObjectsInactive inactive, FindObjectsSortMode sortMode) where T : Object
        {
            var result = new List<T>();
            for (int i = 0; i < AllDirectors.Count; i++)
            {
                var item = AllDirectors[i] as T;
                if (item != null) result.Add(item);
            }
            return result.ToArray();
        }
    }

    public class Behaviour : Object
    {
        public bool isActiveAndEnabled = true;
    }

    public static class Time
    {
        public static int frameCount = 1;
        public static float deltaTime = 1f / 60f;
    }

    public struct ExposedReference<T> where T : Object
    {
        public T Target;
        public T Resolve(IExposedPropertyTable resolver) { return Target; }
    }

    public interface IExposedPropertyTable { }
}

namespace UnityEngine.SceneManagement
{
    public struct Scene { public string name; }
    public enum LoadSceneMode { Single, Additive }

    public static class SceneManager
    {
        public static event Action<Scene, LoadSceneMode> sceneLoaded;
        public static event Action<Scene> sceneUnloaded;

        public static void FireLoaded(string name = "TestScene")
        {
            if (sceneLoaded != null) sceneLoaded(new Scene { name = name }, LoadSceneMode.Single);
        }

        public static void FireUnloaded(string name = "TestScene")
        {
            if (sceneUnloaded != null) sceneUnloaded(new Scene { name = name });
        }
    }
}

namespace UnityEngine.Playables
{
    public enum PlayState { Paused, Playing }

    public class PlayableAsset : UnityEngine.Object { }

    public class PlayableDirector : Behaviour, IExposedPropertyTable
    {
        public PlayState state = PlayState.Playing;
        public PlayableAsset playableAsset;
        public double time;
        public readonly Dictionary<UnityEngine.Object, UnityEngine.Object> Bindings =
            new Dictionary<UnityEngine.Object, UnityEngine.Object>();

        public UnityEngine.Object GetGenericBinding(UnityEngine.Object key)
        {
            UnityEngine.Object val;
            return Bindings.TryGetValue(key, out val) ? val : null;
        }
    }
}

namespace UnityEngine.Timeline
{
    public class TrackAsset : UnityEngine.Object
    {
        public UnityEngine.Object parent;
        public bool muted;
        public readonly List<TimelineClip> Clips = new List<TimelineClip>();

        public IEnumerable<TimelineClip> GetClips() { return Clips; }
    }

    public class TimelineAsset : PlayableAsset
    {
        public readonly List<TrackAsset> Tracks = new List<TrackAsset>();

        public IEnumerable<TrackAsset> GetOutputTracks() { return Tracks; }
    }

    public class TimelineClip
    {
        public double start;
        public double end;
        public double mixInDuration;
        public double mixOutDuration;
        public UnityEngine.Object asset;

        public double LastMixInTime = double.NaN;
        public double LastMixOutTime = double.NaN;
        public bool SawNegativeMixInOffset;

        public float EvaluateMixIn(double time)
        {
            LastMixInTime = time;
            if (mixInDuration > 0.0)
            {
                double rel = time - start;
                if (rel < 0.0) SawNegativeMixInOffset = true;
                double t = rel / mixInDuration;
                if (t <= 0.0) return 0.5f; // non-zero boundary value so a clipped shot still registers if active
                if (t >= 1.0) return 1f;
                return (float)t;
            }
            return 1f;
        }

        public float EvaluateMixOut(double time)
        {
            LastMixOutTime = time;
            if (mixOutDuration > 0.0)
            {
                double mixOutStart = end - mixOutDuration;
                if (time <= mixOutStart) return 1f;
                double t = 1.0 - (time - mixOutStart) / mixOutDuration;
                if (t <= 0.0) return 0f;
                if (t >= 1.0) return 1f;
                return (float)t;
            }
            return 1f;
        }
    }
}

namespace Cinemachine
{
    public interface ICinemachineCamera
    {
        string Name { get; }
    }

    public class CinemachineVirtualCameraBase : Behaviour, ICinemachineCamera
    {
        public string Name { get; set; }
    }

    public class CinemachineShot : UnityEngine.Object
    {
        public ExposedReference<CinemachineVirtualCameraBase> VirtualCamera;
    }

    public class CinemachineTrack : TrackAsset { }

    public class CinemachineBrain : Behaviour
    {
        public int NextOverrideId = 1;
        public ICinemachineCamera LastCamA;
        public ICinemachineCamera LastCamB;
        public float LastWeightB;
        public int OverrideCalls;
        public int ReleaseCalls;

        public int SetCameraOverride(int overrideId, ICinemachineCamera camA, ICinemachineCamera camB,
            float weightB, float deltaTime)
        {
            OverrideCalls++;
            LastCamA = camA;
            LastCamB = camB;
            LastWeightB = weightB;
            return overrideId < 0 ? NextOverrideId++ : overrideId;
        }

        public void ReleaseCameraOverride(int overrideId)
        {
            ReleaseCalls++;
        }
    }
}

namespace RubCompat
{
    static class TimelineCamerasDriver
    {
        static void Assert(bool cond, string msg)
        {
            if (!cond) throw new Exception("ASSERT FAILED: " + msg);
        }

        static void TestTryToDiscreteTicks()
        {
            long ticks;
            Assert(TimelineCameras.TryToDiscreteTicks(0.0, out ticks) && ticks == 0, "0.0 -> 0");
            Assert(TimelineCameras.TryToDiscreteTicks(-0.0, out ticks) && ticks == 0, "-0.0 -> 0");
            Assert(TimelineCameras.TryToDiscreteTicks(1.7763568394002505e-15, out ticks) && ticks == 0,
                "1.776e-15 -> 0");
            Assert(TimelineCameras.TryToDiscreteTicks(0.499e-12, out ticks) && ticks == 0, "0.499e-12 -> 0");
            Assert(TimelineCameras.TryToDiscreteTicks(0.5e-12, out ticks) && ticks == 1, "0.5e-12 -> 1");
            Assert(TimelineCameras.TryToDiscreteTicks(1e-6, out ticks) && ticks == 1000000L, "1e-6 -> 1e6");

            // Negative values round symmetrically via Math.Floor(t / 1e-12 + 0.5).
            Assert(TimelineCameras.TryToDiscreteTicks(-1e-15, out ticks) && ticks == 0, "-1e-15 -> 0");
            Assert(TimelineCameras.TryToDiscreteTicks(-0.5e-12, out ticks) && ticks == 0, "-0.5e-12 -> 0");
            Assert(TimelineCameras.TryToDiscreteTicks(-0.51e-12, out ticks) && ticks == -1, "-0.51e-12 -> -1");
            Assert(TimelineCameras.TryToDiscreteTicks(-1e-12, out ticks) && ticks == -1, "-1e-12 -> -1");
            Assert(TimelineCameras.TryToDiscreteTicks(-1.6e-12, out ticks) && ticks == -2, "-1.6e-12 -> -2");

            // Non-finite and overflow values return false without throwing.
            Assert(!TimelineCameras.TryToDiscreteTicks(double.NaN, out ticks), "NaN rejected");
            Assert(!TimelineCameras.TryToDiscreteTicks(double.PositiveInfinity, out ticks), "+Inf rejected");
            Assert(!TimelineCameras.TryToDiscreteTicks(double.NegativeInfinity, out ticks), "-Inf rejected");
            Assert(!TimelineCameras.TryToDiscreteTicks(double.MaxValue, out ticks), "MaxValue rejected");
            Assert(!TimelineCameras.TryToDiscreteTicks(-double.MaxValue, out ticks), "-MaxValue rejected");
            Assert(!TimelineCameras.TryToDiscreteTicks(9.223372036854776e6, out ticks), "2^63 ticks rejected");
            Assert(!TimelineCameras.TryToDiscreteTicks(-9.223372036854776e6, out ticks), "-2^63 ticks rejected");
            Assert(TimelineCameras.TryToDiscreteTicks(9.2e6, out ticks) && ticks == 9200000000000000000L,
                "9.2e6 s fits in Int64 ticks");
        }

        static void TestIsClipActiveAt()
        {
            const double epsStart = 1.7763568394002505e-15;
            double evalTime;

            // Core Witch_FirstRunLevel / WitchFirstRunAppear CM1 bug: m_Start = 1.776e-15 at director.time == 0.0.
            Assert(TimelineCameras.IsClipActiveAt(0.0, epsStart, 7.6, out evalTime),
                "time=0.0, start=1.776e-15, end=7.6 must be active");
            Assert(evalTime == epsStart, "evalTime must clamp up to clip.start, got " + evalTime);

            // Real microsecond offset is NOT active at t=0.0.
            Assert(!TimelineCameras.IsClipActiveAt(0.0, 1e-6, 7.6, out evalTime),
                "time=0.0, start=1e-6, end=7.6 must be inactive");

            // End bound is exclusive in DiscreteTime ticks.
            Assert(!TimelineCameras.IsClipActiveAt(7.6 - 1e-15, 0.0, 7.6, out evalTime),
                "time=7.6-1e-15 quantizes to endTick and must be inactive");
            Assert(TimelineCameras.IsClipActiveAt(7.6 - 1e-6, 0.0, 7.6, out evalTime),
                "time=7.6-1e-6 must be active");
            Assert(evalTime == 7.6 - 1e-6, "mid-clip evalTime must preserve time");

            // Zero-duration, sub-picosecond, and inverted clips are never active.
            Assert(!TimelineCameras.IsClipActiveAt(5.0, 5.0, 5.0, out evalTime), "zero-duration clip inactive");
            Assert(!TimelineCameras.IsClipActiveAt(0.0, 0.0, 1e-15, out evalTime), "sub-picosecond clip inactive");
            Assert(!TimelineCameras.IsClipActiveAt(4.0, 5.0, 3.0, out evalTime), "inverted clip inactive");

            // Negative / sub-picosecond boundary around 0.
            Assert(TimelineCameras.IsClipActiveAt(-1e-15, 0.0, 7.6, out evalTime) && evalTime == 0.0,
                "time=-1e-15 quantizes to tick 0 and clamps evalTime to 0.0");
            Assert(!TimelineCameras.IsClipActiveAt(-0.51e-12, 0.0, 7.6, out evalTime),
                "time=-0.51e-12 quantizes to tick -1 and is inactive");

            // Non-finite and overflow inputs never activate and never throw.
            Assert(!TimelineCameras.IsClipActiveAt(double.NaN, 0.0, 7.6, out evalTime), "NaN time inactive");
            Assert(!TimelineCameras.IsClipActiveAt(1.0, double.NaN, 7.6, out evalTime), "NaN start inactive");
            Assert(!TimelineCameras.IsClipActiveAt(1.0, 0.0, double.NaN, out evalTime), "NaN end inactive");
            Assert(!TimelineCameras.IsClipActiveAt(double.PositiveInfinity, 0.0, 7.6, out evalTime), "+Inf time inactive");
            Assert(!TimelineCameras.IsClipActiveAt(double.NegativeInfinity, 0.0, 7.6, out evalTime), "-Inf time inactive");
            Assert(!TimelineCameras.IsClipActiveAt(1.0, 0.0, double.PositiveInfinity, out evalTime), "+Inf end inactive");
            Assert(!TimelineCameras.IsClipActiveAt(1e20, 0.0, 7.6, out evalTime), "huge time inactive");
            Assert(!TimelineCameras.IsClipActiveAt(1.0, -1e20, 1e20, out evalTime), "huge clip bounds rejected safely");
        }

        static void TestBrainUpdateMixInAndBounds()
        {
            const double epsStart = 1.7763568394002505e-15;
            TimelineCameras.ResetForTests();
            UnityEngine.Object.AllDirectors.Clear();
            Time.frameCount = 1;

            var brain = new CinemachineBrain();
            var cm1 = new CinemachineVirtualCameraBase { Name = "CM1" };
            var shot1 = new CinemachineShot
            {
                VirtualCamera = new ExposedReference<CinemachineVirtualCameraBase> { Target = cm1 }
            };
            var clip1 = new TimelineClip
            {
                start = epsStart,
                end = 7.6,
                mixInDuration = 0.5,
                mixOutDuration = 0.5,
                asset = shot1,
            };
            var track = new CinemachineTrack();
            track.Clips.Add(clip1);
            var timeline = new TimelineAsset();
            timeline.Tracks.Add(track);
            var director = new PlayableDirector
            {
                playableAsset = timeline,
                state = PlayState.Playing,
                time = 0.0,
            };
            director.Bindings[track] = brain;
            UnityEngine.Object.AllDirectors.Add(director);
            SceneManager.FireLoaded();

            // At director.time == 0.0, CM1 (start = 1.776e-15) MUST activate with evalTime clamped to clip1.start.
            TimelineCameras.BrainUpdate(brain);
            Assert(brain.OverrideCalls == 1, "expected 1 SetCameraOverride call");
            Assert(brain.LastCamA == null && brain.LastCamB == cm1,
                "CM1 must be selected at director.time == 0.0");
            Assert(!clip1.SawNegativeMixInOffset,
                "EvaluateMixIn must never receive a negative offset relative to clip.start");
            Assert(clip1.LastMixInTime == epsStart && clip1.LastMixOutTime == epsStart,
                "mix-in and mix-out must receive clamped evalTime == clip.start");
            Assert(brain.LastWeightB == 0.5f, "expected mix-in boundary weight 0.5, got " + brain.LastWeightB);

            // At end - 1e-15, CM1 quantizes to endTick and deactivates (camB == null).
            director.time = 7.6 - 1e-15;
            TimelineCameras.BrainUpdate(brain);
            Assert(brain.LastCamA == null && brain.LastCamB == null,
                "CM1 must deactivate at end - 1e-15");

            // At end - 1e-6, CM1 is active again with positive mix-out weight.
            director.time = 7.6 - 1e-6;
            TimelineCameras.BrainUpdate(brain);
            Assert(brain.LastCamB == cm1 && brain.LastWeightB > 0f,
                "CM1 must remain active at end - 1e-6");
        }

        static void TestSceneTransitionSkipped()
        {
            TimelineCameras.ResetForTests();
            UnityEngine.Object.AllDirectors.Clear();
            Time.frameCount = 1;
            var brain = new CinemachineBrain();
            // First BrainUpdate attaches SceneManager hooks and performs initial scan.
            TimelineCameras.BrainUpdate(brain);
            // Add a director after initial scan; SceneTransition load/unload must NOT mark dirty
            // so BrainUpdate on the next frame skips FindObjectsByType (still 0 overrides).
            var cm = new CinemachineVirtualCameraBase { Name = "CM_ST" };
            var clip = new TimelineClip { start = 0.0, end = 5.0, asset = new CinemachineShot { VirtualCamera = new ExposedReference<CinemachineVirtualCameraBase> { Target = cm } } };
            var track = new CinemachineTrack();
            track.Clips.Add(clip);
            var tl = new TimelineAsset();
            tl.Tracks.Add(track);
            var dir = new PlayableDirector { playableAsset = tl, state = PlayState.Playing, time = 1.0 };
            dir.Bindings[track] = brain;
            UnityEngine.Object.AllDirectors.Add(dir);

            SceneManager.FireLoaded("SceneTransition");
            Time.frameCount = 2;
            TimelineCameras.BrainUpdate(brain);
            Assert(brain.OverrideCalls == 0, "SceneTransition load must not mark TimelineCameras dirty");

            SceneManager.FireUnloaded("SceneTransition");
            Time.frameCount = 3;
            TimelineCameras.BrainUpdate(brain);
            Assert(brain.OverrideCalls == 0, "SceneTransition unload must not mark TimelineCameras dirty");

            // A real scene load marks dirty and finds the director on the next BrainUpdate.
            SceneManager.FireLoaded("BeastLevel");
            Time.frameCount = 4;
            TimelineCameras.BrainUpdate(brain);
            Assert(brain.OverrideCalls == 1 && brain.LastCamB == cm, "Real scene load must rescan directors");
        }

        static int Main()
        {
            try
            {
                TestTryToDiscreteTicks();
                TestIsClipActiveAt();
                TestBrainUpdateMixInAndBounds();
                TestSceneTransitionSkipped();
                Console.WriteLine("TIMELINE_CAMERAS_OK");
                return 0;
            }
            catch (Exception e)
            {
                Console.Error.WriteLine(e);
                return 1;
            }
        }
    }
}
"""


class TimelineCamerasTest(unittest.TestCase):
    def test_discrete_time_clip_bounds_csharp5(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            driver_cs = tmp_path / "TimelineCamerasDriver.cs"
            driver_exe = tmp_path / "TimelineCamerasDriver.exe"
            driver_cs.write_text(DRIVER_CS, encoding="utf-8")

            cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/optimize+",
                "/warnaserror+",
                f"/out:{driver_exe}",
                str(REPO / "recovered" / "compat" / "TimelineCameras.cs"),
                str(driver_cs),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")

            run = subprocess.run([str(driver_exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"driver failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("TIMELINE_CAMERAS_OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
