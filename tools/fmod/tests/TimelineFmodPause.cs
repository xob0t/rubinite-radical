using System;
using System.Collections.Generic;
using FMOD.Studio;
using FMODUnity;
using UnityEngine;
using UnityEngine.Playables;
using UnityEngine.Timeline;

// Minimal pure-C# stubs of UnityEngine / Unity.Timeline / FMODUnity / RubFmod so we can compile and run
// the real recovered/compat/TimelineFmod.cs without a Unity player.

namespace RubFmod
{
    static class FmodRuntime
    {
        public static bool Quitting = false;
        public static object Data = new object();
        public static Action OnTick;
    }
}

namespace UnityEngine
{
    public struct Vector3
    {
        public static readonly Vector3 zero = new Vector3();
    }

    public enum FindObjectsInactive { Exclude, Include }
    public enum FindObjectsSortMode { None, InstanceID }

    public class Object
    {
        static int nextId = 1;
        public int instanceId = nextId++;
        public static readonly List<PlayableDirector> AllDirectors = new List<PlayableDirector>();

        public int GetInstanceID() { return instanceId; }

        public static T[] FindObjectsByType<T>(FindObjectsInactive inactive, FindObjectsSortMode sort) where T : Object
        {
            if (typeof(T) == typeof(PlayableDirector))
            {
                var arr = new T[AllDirectors.Count];
                for (int i = 0; i < AllDirectors.Count; i++) arr[i] = (T)(object)AllDirectors[i];
                return arr;
            }
            return new T[0];
        }
    }

    public class GameObject : Object
    {
        public T GetComponent<T>() where T : class { return null; }
    }

    public class Rigidbody2D { }

    public static class Time
    {
        public static int frameCount = 1;
    }
}

namespace UnityEngine.SceneManagement
{
    public struct Scene { }
    public enum LoadSceneMode { Single, Additive }

    public static class SceneManager
    {
        public static event Action<Scene, LoadSceneMode> sceneLoaded;
        public static event Action<Scene> sceneUnloaded;

        public static void FireLoaded()
        {
            if (sceneLoaded != null) sceneLoaded(new Scene(), LoadSceneMode.Single);
        }

        public static void FireUnloaded()
        {
            if (sceneUnloaded != null) sceneUnloaded(new Scene());
        }
    }
}

namespace UnityEngine.Playables
{
    public enum PlayState { Paused = 0, Playing = 1 }

    public class PlayableDirector : UnityEngine.Object
    {
        public bool isActiveAndEnabled = true;
        public PlayState state = PlayState.Playing;
        public object playableAsset;
        public double time;
        public bool graphValid = true;
        public int rootCount = 1;
        public bool rootValid = true;
        public double rootSpeed = 1.0;
        public PlayState rootPlayState = PlayState.Playing;
        public readonly Dictionary<object, UnityEngine.Object> Bindings = new Dictionary<object, UnityEngine.Object>();

        public PlayableGraph playableGraph { get { return new PlayableGraph { Director = this }; } }

        public UnityEngine.Object GetGenericBinding(UnityEngine.Object key)
        {
            UnityEngine.Object val;
            return Bindings.TryGetValue(key, out val) ? val : null;
        }
    }

    public struct PlayableGraph
    {
        public PlayableDirector Director;
        public bool IsValid() { return Director != null && Director.graphValid; }
        public int GetRootPlayableCount() { return Director != null && Director.graphValid ? Director.rootCount : 0; }
        public Playable GetRootPlayable(int index) { return new Playable { Director = index == 0 ? Director : null }; }
    }

    public struct Playable
    {
        public PlayableDirector Director;
    }

    public static class PlayableExtensions
    {
        public static bool IsValid(this Playable p) { return p.Director != null && p.Director.graphValid && p.Director.rootValid; }
        public static double GetSpeed(this Playable p) { return p.Director != null ? p.Director.rootSpeed : 0.0; }
        public static PlayState GetPlayState(this Playable p) { return p.Director != null ? p.Director.rootPlayState : PlayState.Paused; }
    }
}

namespace UnityEngine.Timeline
{
    public class TimelineClip
    {
        public double start;
        public double end;
        public object asset;
    }

    public class TrackAsset : UnityEngine.Object
    {
        public TrackAsset parent;
        public bool muted;
        public readonly List<TimelineClip> Clips = new List<TimelineClip>();
        public IEnumerable<TimelineClip> GetClips() { return Clips; }
    }

    public class TimelineAsset : UnityEngine.Object
    {
        public readonly List<TrackAsset> Tracks = new List<TrackAsset>();
        public IEnumerable<TrackAsset> GetOutputTracks() { return Tracks; }
    }
}

namespace FMOD.Studio
{
    public enum STOP_MODE { ALLOWFADEOUT = 0, IMMEDIATE = 1 }

    public class MockInstanceState
    {
        public string EventPath;
        public bool Started;
        public bool Paused;
        public bool Released;
        public bool Stopped;
        public STOP_MODE StopMode;
        public float Volume = 1f;
        public int TimelinePosMs;
        public int SetPausedCount;
        public int SeekCount;
    }

    public struct EventDescription { }

    public struct EventInstance
    {
        public MockInstanceState State;

        public bool isValid() { return State != null; }
        public void clearHandle() { State = null; }
        public void set3DAttributes(object attrs) { }
        public void setParameterByID(int id, float value) { }
        public void setVolume(float v) { if (State != null) State.Volume = v; }
        public void setTimelinePosition(int ms) { if (State != null) { State.TimelinePosMs = ms; State.SeekCount++; } }
        public void setPaused(bool p) { if (State != null) { State.Paused = p; State.SetPausedCount++; } }
        public void start() { if (State != null) State.Started = true; }
        public void stop(STOP_MODE mode) { if (State != null) { State.Stopped = true; State.StopMode = mode; } }
        public void release() { if (State != null) State.Released = true; }
    }
}

namespace FMODUnity
{
    public enum STOP_MODE { AllowFadeout, Immediate, None }

    public struct EventReference
    {
        public string Path;
        public bool IsNull { get { return string.IsNullOrEmpty(Path); } }
    }

    public struct ParamRef
    {
        public int ID;
        public float Value;
    }

    public class ParameterAutomationLink
    {
        public int Slot;
        public int ID;
    }

    public class AutomatableSlots
    {
        public float GetValue(int slot) { return 0f; }
    }

    public class FMODEventPlayableBehavior
    {
        public List<ParameterAutomationLink> ParameterLinks;
        public AutomatableSlots ParameterAutomation = new AutomatableSlots();
    }

    public class FMODEventPlayable
    {
        public EventReference EventReference;
        public STOP_MODE StopType = STOP_MODE.AllowFadeout;
        public ParamRef[] Parameters;
        public FMODEventPlayableBehavior Template;
        public void LinkParameters(EventDescription desc) { }
    }

    public class FMODEventMixerBehaviour
    {
        public float volume = 1f;
    }

    public class FMODEventTrack : UnityEngine.Timeline.TrackAsset
    {
        public FMODEventMixerBehaviour template = new FMODEventMixerBehaviour();
    }

    public static class RuntimeUtils
    {
        public static object To3DAttributes(Vector3 v) { return null; }
    }

    public static class RuntimeManager
    {
        public static readonly List<MockInstanceState> Created = new List<MockInstanceState>();

        public static EventDescription GetEventDescription(EventReference r) { return new EventDescription(); }

        public static EventInstance CreateInstance(EventReference r)
        {
            var st = new MockInstanceState { EventPath = r.Path };
            Created.Add(st);
            return new EventInstance { State = st };
        }

        public static void AttachInstanceToGameObject(EventInstance inst, GameObject go) { }
        public static void AttachInstanceToGameObject(EventInstance inst, GameObject go, Rigidbody2D rb) { }
    }
}

namespace RubCompat
{
    static class TimelineFmodPauseTest
    {
        static void Assert(bool cond, string msg)
        {
            if (!cond) throw new Exception("ASSERT FAILED: " + msg);
        }

        static PlayableDirector MakeDirector(out TimelineClip clip1, out TimelineClip clip2, FMODUnity.STOP_MODE stopMode)
        {
            var p1 = new FMODEventPlayable { EventReference = new EventReference { Path = "event:/CutsceneA" }, StopType = stopMode };
            var p2 = new FMODEventPlayable { EventReference = new EventReference { Path = "event:/CutsceneB" }, StopType = stopMode };
            clip1 = new TimelineClip { start = 0.0, end = 30.0, asset = p1 };
            clip2 = new TimelineClip { start = 10.0, end = 25.0, asset = p2 };
            var track = new FMODEventTrack();
            track.Clips.Add(clip1);
            track.Clips.Add(clip2);
            var asset = new TimelineAsset();
            asset.Tracks.Add(track);
            var dir = new PlayableDirector { playableAsset = asset, state = PlayState.Playing, time = 0.0, rootSpeed = 1.0 };
            UnityEngine.Object.AllDirectors.Clear();
            UnityEngine.Object.AllDirectors.Add(dir);
            UnityEngine.SceneManagement.SceneManager.FireLoaded();
            RuntimeManager.Created.Clear();
            return dir;
        }

        static void TestRootSpeedZeroPauseAndResume()
        {
            TimelineClip c1, c2;
            PlayableDirector dir = MakeDirector(out c1, out c2, FMODUnity.STOP_MODE.AllowFadeout);

            // Frame 1: clip1 starts at t=2.0.
            dir.time = 2.0;
            TimelineFmod.Update();
            Assert(RuntimeManager.Created.Count == 1, "clip1 started");
            MockInstanceState inst1 = RuntimeManager.Created[0];
            Assert(inst1.Started && !inst1.Paused && !inst1.Stopped && !inst1.Released, "inst1 playing");
            Assert(inst1.TimelinePosMs == 2000, "inst1 started at 2000ms");

            // Dialogue pauses director via RootPlayable.SetSpeed(0) while director.state stays Playing!
            // Also move time right onto clip2.start (10.0) to verify no new clip starts while paused.
            dir.time = 10.0;
            dir.rootSpeed = 0.0;
            TimelineFmod.Update();
            Assert(inst1.Paused, "inst1 paused on SetSpeed(0)");
            Assert(!inst1.Stopped && !inst1.Released, "inst1 kept alive while paused");
            Assert(RuntimeManager.Created.Count == 1, "clip2 must NOT start while paused");

            // Stays paused cleanly across multiple frames without redundant setPaused calls.
            int pauseCalls = inst1.SetPausedCount;
            TimelineFmod.Update();
            TimelineFmod.Update();
            Assert(inst1.Paused && !inst1.Stopped && inst1.SetPausedCount == pauseCalls, "stable while paused");

            // Dialogue finishes: SetSpeed(1.0). Because time moved 2.0 -> 10.0 while paused, inst1 seeks & unpauses,
            // and clip2 starts at offset 0.
            dir.rootSpeed = 1.0;
            TimelineFmod.Update();
            Assert(!inst1.Paused, "inst1 unpaused on resume");
            Assert(inst1.TimelinePosMs == 10000, "inst1 seeked to 10000ms after time jump, got " + inst1.TimelinePosMs);
            Assert(RuntimeManager.Created.Count == 2, "clip2 started on resume");
            MockInstanceState inst2 = RuntimeManager.Created[1];
            Assert(inst2.Started && !inst2.Paused, "inst2 playing");

            // Normal pause/resume without time jump: does NOT redundantly seek!
            int seekCountBefore = inst1.SeekCount;
            dir.time = 12.0;
            TimelineFmod.Update();
            dir.rootSpeed = 0.0;
            TimelineFmod.Update();
            Assert(inst1.Paused && inst2.Paused, "both clips paused");
            dir.rootSpeed = 1.0;
            dir.time = 12.02;
            TimelineFmod.Update();
            Assert(!inst1.Paused && !inst2.Paused, "both clips unpaused");
            Assert(inst1.SeekCount == seekCountBefore, "no redundant seek on normal pause/resume");

            // Normal exit past clip2.end (25.0) and clip1.end (30.0).
            dir.time = 26.0;
            TimelineFmod.Update();
            Assert(inst2.Stopped && inst2.Released && inst2.StopMode == FMOD.Studio.STOP_MODE.ALLOWFADEOUT, "inst2 stopped cleanly");
            Assert(!inst1.Stopped, "inst1 still playing at 26.0");

            dir.time = 31.0;
            TimelineFmod.Update();
            Assert(inst1.Stopped && inst1.Released, "inst1 stopped cleanly at 31.0");
        }

        static void TestStopAndDisableWhilePaused()
        {
            TimelineClip c1, c2;
            PlayableDirector dir = MakeDirector(out c1, out c2, FMODUnity.STOP_MODE.AllowFadeout);
            dir.time = 1.0;
            TimelineFmod.Update();
            MockInstanceState inst1 = RuntimeManager.Created[0];

            // Pause via RootPlayable.SetSpeed(0), then director.Stop() (state=Paused, graphValid=false).
            dir.rootSpeed = 0.0;
            TimelineFmod.Update();
            Assert(inst1.Paused && !inst1.Stopped, "paused before stop");

            dir.state = PlayState.Paused;
            dir.graphValid = false;
            TimelineFmod.Update();
            Assert(inst1.Stopped && inst1.Released && inst1.StopMode == FMOD.Studio.STOP_MODE.IMMEDIATE,
                "director.Stop() while paused must stop & release immediately");

            // Pause via RootPlayable.Pause() (rootPlayState=Paused), then disable director.
            dir = MakeDirector(out c1, out c2, FMODUnity.STOP_MODE.AllowFadeout);
            dir.time = 1.0;
            TimelineFmod.Update();
            MockInstanceState inst2 = RuntimeManager.Created[0];
            dir.rootPlayState = PlayState.Paused;
            TimelineFmod.Update();
            Assert(inst2.Paused && !inst2.Stopped, "paused on rootPlayState=Paused");

            dir.isActiveAndEnabled = false;
            TimelineFmod.Update();
            Assert(inst2.Stopped && inst2.Released && inst2.StopMode == FMOD.Studio.STOP_MODE.IMMEDIATE,
                "disabling director while paused must stop & release immediately");
        }

        static void TestDirectorPauseAndSeekOutWithStopModeNone()
        {
            TimelineClip c1, c2;
            PlayableDirector dir = MakeDirector(out c1, out c2, FMODUnity.STOP_MODE.None);
            dir.time = 1.0;
            TimelineFmod.Update();
            MockInstanceState inst = RuntimeManager.Created[0];

            // Pause via director.Pause() (state=Paused, graphValid=true).
            dir.state = PlayState.Paused;
            dir.graphValid = true;
            TimelineFmod.Update();
            Assert(inst.Paused && !inst.Stopped && !inst.Released, "director.Pause() pauses without stopping");

            // Resume past clip1.end (35.0) with StopType.None -> must unpause before releasing!
            dir.state = PlayState.Playing;
            dir.time = 35.0;
            TimelineFmod.Update();
            Assert(!inst.Paused && !inst.Stopped && inst.Released, "StopType.None unpauses before release so instance is not leaked paused");
        }

        static int Main()
        {
            try
            {
                TestRootSpeedZeroPauseAndResume();
                TestStopAndDisableWhilePaused();
                TestDirectorPauseAndSeekOutWithStopModeNone();
                Console.WriteLine("TIMELINE_FMOD_PAUSE_OK");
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
