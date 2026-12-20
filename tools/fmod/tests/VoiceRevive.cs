using System;
using System.Collections.Generic;
using System.Reflection;

// Pure-C# stubs of UnityEngine types used by FmodRuntime / FmodInstance / FmodNative so we can execute
// the real voice allocation, stealing, virtualization, and revival state machine without UnityPlayer.
namespace UnityEngine
{
    public enum AudioDataLoadState { Unloaded, Loading, Loaded, Failed }
    public enum FindObjectsSortMode { None, InstanceID }

    [AttributeUsage(AttributeTargets.Class)]
    public class DefaultExecutionOrderAttribute : Attribute
    {
        public DefaultExecutionOrderAttribute(int order) { }
    }

    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
        public static readonly Vector3 zero = new Vector3();
        public float magnitude { get { return (float)Math.Sqrt(x * x + y * y + z * z); } }
        public static Vector3 operator -(Vector3 a, Vector3 b) { return new Vector3(a.x - b.x, a.y - b.y, a.z - b.z); }
    }

    public static class Mathf
    {
        public static float Min(float a, float b) { return a < b ? a : b; }
        public static float Max(float a, float b) { return a > b ? a : b; }
        public static float Abs(float a) { return Math.Abs(a); }
        public static float Ceil(float a) { return (float)Math.Ceiling(a); }
        public static float Pow(float a, float b) { return (float)Math.Pow(a, b); }
        public static float Clamp(float v, float min, float max) { return v < min ? min : (v > max ? max : v); }
        public static float Clamp01(float v) { return Clamp(v, 0f, 1f); }
    }

    public class Object
    {
        public static void DontDestroyOnLoad(Object obj) { }
        public static void Destroy(Object obj) { }
        public static T[] FindObjectsByType<T>(FindObjectsSortMode mode) where T : Object { return new T[0]; }
    }

    public class Component : Object
    {
        public Transform transform;
    }

    public class Behaviour : Component
    {
        public bool enabled = true;
    }

    public class MonoBehaviour : Behaviour { }

    public class Transform : Component
    {
        public Vector3 position;
        public void SetParent(Transform parent, bool worldPositionStays) { }
    }

    public class GameObject : Object
    {
        public Transform transform = new Transform();
        public GameObject(string name) { }
        public T AddComponent<T>() where T : Component, new() { return new T(); }
    }

    public class Camera : Behaviour
    {
        public static Camera main { get { return null; } }
    }

    public class TextAsset : Object
    {
        public string text = "";
    }

    public static class Resources
    {
        public static T Load<T>(string path) where T : Object { return null; }
        public static void UnloadAsset(Object asset) { }
    }

    public static class Application
    {
        public static string streamingAssetsPath = "";
        public static string dataPath = "";
        public static event Action quitting;
        public static void TriggerQuit() { if (quitting != null) quitting(); }
    }

    public static class AudioSettings
    {
        public static double dspTime;
    }

    public static class Time
    {
        public static int frameCount = 1;
        public static float unscaledDeltaTime = 0.02f;
        public static float realtimeSinceStartup = 0f;
    }

    public static class Debug
    {
        public static void Log(object msg) { }
        public static void LogWarning(object msg) { }
    }

    public class AudioClip : Object
    {
        public int samples;
        public int frequency;
        public int loadAudioDataCalls;
        public AudioDataLoadState loadState = AudioDataLoadState.Loaded;
        public bool LoadAudioData() { loadAudioDataCalls++; return true; }
    }

    public class AudioSource : Component
    {
        public AudioClip clip;
        public bool loop;
        public bool playOnAwake;
        public float spatialBlend;
        public float dopplerLevel;
        public int timeSamples;
        public float volume;
        public float panStereo;
        public float pitch;
        public bool isPlaying;
        public double scheduledStart = -1;
        public double scheduledEnd = -1;
        public int playCount;
        public int stopCount;

        public void Play()
        {
            isPlaying = true;
            scheduledStart = -1;
            playCount++;
        }

        public void PlayScheduled(double time)
        {
            isPlaying = true;
            scheduledStart = time;
            playCount++;
        }

        public void SetScheduledEndTime(double time)
        {
            scheduledEnd = time;
        }

        public void Stop()
        {
            isPlaying = false;
            stopCount++;
        }
    }

    public class AudioListener : Behaviour
    {
        public static float volume = 1f;
    }
}

namespace UnityEngine.SceneManagement
{
    public struct Scene
    {
        public int handle;
    }
    public enum LoadSceneMode { Single, Additive }

    public static class SceneManager
    {
        public static event Action<Scene, LoadSceneMode> sceneLoaded;
        public static event Action<Scene> sceneUnloaded;
        public static void FireLoaded() { if (sceneLoaded != null) sceneLoaded(new Scene(), LoadSceneMode.Single); }
        public static void FireUnloaded() { if (sceneUnloaded != null) sceneUnloaded(new Scene()); }
    }
}

namespace RubCompat
{
    public static class VitaHotScriptCuts { public static bool s_Fmod = false; }
}

namespace RubFmod
{
    static class VoiceRevive
    {
        static void Assert(bool cond, string msg)
        {
            if (!cond) throw new Exception("ASSERT FAILED: " + msg);
        }

        static FieldInfo Field(Type t, string name)
        {
            FieldInfo f = t.GetField(name, BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.Instance);
            if (f == null) throw new Exception("Missing field " + t.Name + "." + name);
            return f;
        }

        static List<FmodVoice> VoicesOf(FmodInstance inst)
        {
            return (List<FmodVoice>)Field(typeof(FmodInstance), "voices").GetValue(inst);
        }

        static void SetupPool(int voiceCount, FmodData data, UnityEngine.AudioClip[] mockClips)
        {
            FmodRuntime.Quitting = false;
            FmodRuntime.OnTick = null;
            FmodRuntime.VoiceHeadroom = 1f;
            FmodRuntime.Data = data;
            FmodRuntime.Buses = new FmodBus[0];
            FmodRuntime.Globals = new float[0];
            FmodRuntime.VcaVolumes = new float[0];
            FmodRuntime.Snapshots.Clear();

            var freeVoices = (List<FmodVoice>)Field(typeof(FmodRuntime), "freeVoices").GetValue(null);
            var usedVoices = (List<FmodVoice>)Field(typeof(FmodRuntime), "usedVoices").GetValue(null);
            var updating = (List<FmodInstance>)Field(typeof(FmodRuntime), "updating").GetValue(null);
            freeVoices.Clear();
            usedVoices.Clear();
            updating.Clear();
            Field(typeof(FmodRuntime), "streams").SetValue(null, 0);
            Field(typeof(FmodRuntime), "host").SetValue(null, null);
            Field(typeof(FmodRuntime), "clips").SetValue(null, mockClips);
            ((Dictionary<int, HashSet<int>>)Field(typeof(FmodRuntime), "scenePinnedClips").GetValue(null)).Clear();
            Field(typeof(FmodRuntime), "scenePreloadedSamples").SetValue(null, 0L);
            Field(typeof(FmodRuntime), "scenePreloadedStreams").SetValue(null, 0);
            ((List<FmodInstance>)Field(typeof(FmodNative), "slots").GetValue(null)).Clear();

            for (int i = 0; i < voiceCount; i++)
                freeVoices.Add(new FmodVoice { Source = new UnityEngine.AudioSource() });

            FmodRuntime.Events = new FmodEvent[data.events.Length];
            for (int i = 0; i < data.events.Length; i++)
            {
                FmodEventData ed = data.events[i];
                var ev = new FmodEvent { Data = ed, Index = i, Gain = FmodRuntime.Decibels(ed.volume) };
                FmodRuntime.Events[i] = ev;
                FmodRuntime.EventClips(ev);
            }
        }

        static FmodInstance StartEvent(int eventIndex, double now)
        {
            UnityEngine.AudioSettings.dspTime = now;
            var inst = new FmodInstance();
            inst.Reset(FmodRuntime.Events[eventIndex]);
            inst.StartAt(now, 0);
            return inst;
        }

        // Scenario 1: Long sync cutscene track + looping BGM (sync loop & async loop) stolen by loud SFX burst,
        // then automatically revived at current cursor once burst ends.
        static void TestCutsceneAndBgmReviveAfterBurst()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":2880000,""rate"":48000,""channels"":2,""stream"":true},
                    {""samples"":480000,""rate"":48000,""channels"":2,""stream"":true},
                    {""samples"":480000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":48000,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":2,""loopCount"":-1,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":3,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/CutsceneSync"",""snapshot"":-1,""length"":2880000,""volume"":-3,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":2880000,""async"":false,""volume"":0}]},
                    {""path"":""event:/BgmSyncLoop"",""snapshot"":-1,""length"":480000,""volume"":-8,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":480000,""async"":false,""volume"":0}],
                     ""transitions"":[{""start"":456000,""end"":456000,""destination"":0,""chance"":100}]},
                    {""path"":""event:/BgmAsyncLoop"",""snapshot"":-1,""length"":480000,""volume"":-8,
                     ""placements"":[{""instrument"":2,""start"":0,""length"":480000,""async"":true,""volume"":0}],
                     ""transitions"":[{""start"":456000,""end"":456000,""destination"":0,""chance"":100}]},
                    {""path"":""event:/LoudEyeBurst"",""snapshot"":-1,""length"":48000,""volume"":3,
                     ""placements"":[{""instrument"":3,""start"":0,""length"":48000,""async"":false,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 2880000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 480000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 480000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 48000, frequency = 48000 },
            };
            SetupPool(4, data, clips);

            FmodInstance cutscene = StartEvent(0, 0.0);
            FmodInstance bgmSync = StartEvent(1, 0.0);
            FmodInstance bgmAsync = StartEvent(2, 0.0);

            Assert(VoicesOf(cutscene).Count == 1, "cutscene initially has 1 voice");
            Assert(VoicesOf(bgmSync).Count == 1, "bgmSync initially has 1 voice");
            Assert(VoicesOf(bgmAsync).Count == 1, "bgmAsync initially has 1 voice");
            Assert(FmodRuntime.BusyVoices == 3, "3 voices busy initially");

            // Advance to t=5.0s; burst of 4 loud eyes steals all 3 voices.
            UnityEngine.Time.frameCount = 250;
            UnityEngine.AudioSettings.dspTime = 5.0;
            Assert(cutscene.Update(5.0), "cutscene alive at 5.0");
            Assert(bgmSync.Update(5.0), "bgmSync alive at 5.0");
            Assert(bgmAsync.Update(5.0), "bgmAsync alive at 5.0");

            var eyes = new FmodInstance[4];
            for (int i = 0; i < 4; i++) eyes[i] = StartEvent(3, 5.0);

            Assert(FmodRuntime.BusyVoices == 4, "all 4 voices taken by loud eyes");
            Assert(VoicesOf(cutscene).Count == 0, "cutscene voice stolen");
            Assert(VoicesOf(bgmSync).Count == 0, "bgmSync voice stolen");
            Assert(VoicesOf(bgmAsync).Count == 0, "bgmAsync voice stolen");

            // Mid-burst (t=5.5s): stolen instances stay alive and virtualized, no thrashing.
            UnityEngine.Time.frameCount = 275;
            UnityEngine.AudioSettings.dspTime = 5.5;
            for (int i = 0; i < 4; i++) Assert(eyes[i].Update(5.5), "eye alive at 5.5");
            Assert(cutscene.Update(5.5), "cutscene stays alive while stolen");
            Assert(bgmSync.Update(5.5), "bgmSync stays alive while stolen");
            Assert(bgmAsync.Update(5.5), "bgmAsync stays alive while stolen");
            Assert(VoicesOf(cutscene).Count == 0, "cutscene stays virtual during burst");
            Assert(VoicesOf(bgmSync).Count == 0, "bgmSync stays virtual during burst");
            Assert(VoicesOf(bgmAsync).Count == 0, "bgmAsync stays virtual during burst");
            Assert(cutscene.State == FmodInstance.PLAYING, "cutscene still PLAYING");
            Assert(bgmSync.State == FmodInstance.PLAYING, "bgmSync still PLAYING");
            Assert(bgmAsync.State == FmodInstance.PLAYING, "bgmAsync still PLAYING");

            // Post-burst (t=6.2s): loud eyes finish and free slots; cutscene and both BGMs revive!
            UnityEngine.Time.frameCount = 310;
            UnityEngine.AudioSettings.dspTime = 6.2;
            for (int i = 0; i < 4; i++) Assert(!eyes[i].Update(6.2), "eye finished at 6.2");
            Assert(FmodRuntime.BusyVoices == 0, "all eye voices freed");

            Assert(cutscene.Update(6.2), "cutscene alive at 6.2");
            Assert(bgmSync.Update(6.2), "bgmSync alive at 6.2");
            Assert(bgmAsync.Update(6.2), "bgmAsync alive at 6.2");

            Assert(VoicesOf(cutscene).Count == 1, "cutscene revived 1 voice");
            Assert(VoicesOf(bgmSync).Count == 1, "bgmSync revived 1 voice");
            Assert(VoicesOf(bgmAsync).Count == 1, "bgmAsync revived 1 voice");
            Assert(FmodRuntime.BusyVoices == 3, "3 voices busy after revival");

            // Sync tracks must resume at current cursor (6.2s = 297600 samples), not sample 0.
            int expectedSample = (int)(6.2 * 48000.0);
            int cutsceneSample = VoicesOf(cutscene)[0].Source.timeSamples;
            int bgmSyncSample = VoicesOf(bgmSync)[0].Source.timeSamples;
            Assert(Math.Abs(cutsceneSample - expectedSample) <= 64, "cutscene resumed at cursor: " + cutsceneSample);
            Assert(Math.Abs(bgmSyncSample - expectedSample) <= 64, "bgmSync resumed at cursor: " + bgmSyncSample);
            Assert(VoicesOf(cutscene)[0].Source.isPlaying, "cutscene source playing");
            Assert(VoicesOf(bgmAsync)[0].Source.isPlaying && VoicesOf(bgmAsync)[0].Source.loop, "bgmAsync looping & playing");
        }

        // Scenario 2: Stolen sync streaming track does not finish prematurely when StreamLookahead crosses data.length.
        static void TestNoPrematureFinishInLookaheadTail()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":480000,""rate"":48000,""channels"":2,""stream"":true},
                    {""samples"":96000,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/SyncTenSec"",""snapshot"":-1,""length"":480000,""volume"":-6,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":480000,""async"":false,""volume"":0}]},
                    {""path"":""event:/LoudBlocker"",""snapshot"":-1,""length"":96000,""volume"":3,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":96000,""async"":false,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 480000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 96000, frequency = 48000 },
            };
            SetupPool(1, data, clips);

            FmodInstance track = StartEvent(0, 0.0);
            Assert(VoicesOf(track).Count == 1, "track started");

            // Steal at t=9.0s.
            UnityEngine.AudioSettings.dspTime = 9.0;
            Assert(track.Update(9.0), "track alive at 9.0");
            FmodInstance blocker = StartEvent(1, 9.0);
            Assert(VoicesOf(track).Count == 0, "track stolen at 9.0");

            // At t=9.6s: planPos crosses 10.0s (StreamLookahead=0.5s -> timelineDone=true), but cursor=9.6s < 10.0s.
            UnityEngine.AudioSettings.dspTime = 9.6;
            Assert(blocker.Update(9.6), "blocker alive at 9.6");
            Assert(track.Update(9.6), "track must NOT finish prematurely at 9.6s");
            Assert(track.State == FmodInstance.PLAYING, "track still PLAYING at 9.6s");

            // At t=10.1s: cursor >= data.length -> finishes cleanly.
            UnityEngine.AudioSettings.dspTime = 10.1;
            Assert(!track.Update(10.1), "track finishes after 10.0s");
            Assert(track.State == FmodInstance.STOPPED, "track STOPPED at 10.1s");
        }

        // Scenario 3: Sync placement with start > 0 dropped during lookahead revives with future scheduled DSP and sample 0.
        static void TestFutureScheduledPlacementRevive()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":240000,""rate"":48000,""channels"":2,""stream"":true},
                    {""samples"":48000,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/DelayedStart"",""snapshot"":-1,""length"":259200,""volume"":-3,
                     ""placements"":[{""instrument"":0,""start"":19200,""length"":240000,""async"":false,""volume"":0}]},
                    {""path"":""event:/ShortLoud"",""snapshot"":-1,""length"":4800,""volume"":3,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":4800,""async"":false,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 240000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 48000, frequency = 48000 },
            };
            SetupPool(1, data, clips);

            FmodInstance blocker = StartEvent(1, 0.0);
            // Start DelayedStart while voice pool is full; StreamLookahead (0.5s) triggers placement at start=0.4s -> dropped.
            FmodInstance delayed = StartEvent(0, 0.0);
            Assert(VoicesOf(delayed).Count == 0, "delayed dropped at t=0.0");

            // Blocker ends by t=0.2s (before delayed placement's 0.4s start!).
            UnityEngine.AudioSettings.dspTime = 0.2;
            Assert(!blocker.Update(0.2), "blocker finished at 0.2");
            Assert(delayed.Update(0.2), "delayed alive at 0.2");
            Assert(VoicesOf(delayed).Count == 1, "delayed revived at 0.2");
            FmodVoice v = VoicesOf(delayed)[0];
            Assert(v.Source.timeSamples == 0, "future placement must start at sample 0, got " + v.Source.timeSamples);
            Assert(Math.Abs(v.StartDsp - 0.4) < 0.002, "future placement scheduled at 0.4s, got " + v.StartDsp);
            Assert(Math.Abs(v.Source.scheduledStart - 0.4) < 0.002, "PlayScheduled(0.4) called");
        }

        // Scenario 4: Multi-placement event where only the quieter placement is stolen revives without duplicating the louder one.
        static void TestPartialPlacementReviveNoDuplicate()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":480000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":480000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":48000,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":-1,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":-1,""volume"":-8,""probability"":100},
                    {""kind"":0,""clip"":2,""loopCount"":0,""volume"":-3,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/TwoLayer"",""snapshot"":-1,""length"":480000,""volume"":0,
                     ""placements"":[
                        {""instrument"":0,""start"":0,""length"":480000,""async"":true,""volume"":0},
                        {""instrument"":1,""start"":0,""length"":480000,""async"":true,""volume"":0}
                     ],
                     ""transitions"":[{""start"":456000,""end"":456000,""destination"":0,""chance"":100}]},
                    {""path"":""event:/MidSfx"",""snapshot"":-1,""length"":48000,""volume"":0,
                     ""placements"":[{""instrument"":2,""start"":0,""length"":48000,""async"":false,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 480000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 480000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 48000, frequency = 48000 },
            };
            SetupPool(2, data, clips);

            FmodInstance layered = StartEvent(0, 0.0);
            Assert(VoicesOf(layered).Count == 2, "both layers active");

            // MidSfx (-3 dB) steals only layer 1 (-8 dB), leaving layer 0 (0 dB) intact.
            FmodInstance mid = StartEvent(1, 1.0);
            Assert(VoicesOf(layered).Count == 1, "one layer survived");
            Assert(VoicesOf(layered)[0].Placement == 0, "louder placement 0 survived");
            FmodVoice survivingVoice = VoicesOf(layered)[0];

            // MidSfx ends at t=2.2s -> layer 1 revives, layer 0 is untouched (not duplicated!).
            UnityEngine.AudioSettings.dspTime = 2.2;
            Assert(!mid.Update(2.2), "mid ended");
            Assert(layered.Update(2.2), "layered alive");
            Assert(VoicesOf(layered).Count == 2, "both layers active again, count=" + VoicesOf(layered).Count);
            Assert(VoicesOf(layered)[0] == survivingVoice, "surviving voice untouched");
            Assert(VoicesOf(layered)[1].Placement == 1, "revived placement 1");
        }

        // Scenario 5: One-shot async placement stolen does NOT restart from sample 0; hysteresis prevents equal-gain ping-pong.
        static void TestOneShotNoRestartAndHysteresis()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":240000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":48000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":480000,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":2,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/AsyncOneShot"",""snapshot"":-1,""length"":240000,""volume"":-6,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":240000,""async"":true,""volume"":0}]},
                    {""path"":""event:/LoudOneShot"",""snapshot"":-1,""length"":48000,""volume"":3,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":48000,""async"":false,""volume"":0}]},
                    {""path"":""event:/EqualSync"",""snapshot"":-1,""length"":480000,""volume"":-6,
                     ""placements"":[{""instrument"":2,""start"":0,""length"":480000,""async"":false,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 240000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 48000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 480000, frequency = 48000 },
            };
            SetupPool(1, data, clips);

            FmodInstance oneShot = StartEvent(0, 0.0);
            Assert(VoicesOf(oneShot).Count == 1, "oneShot started");
            FmodInstance loud = StartEvent(1, 0.5);
            Assert(VoicesOf(oneShot).Count == 0, "oneShot stolen");

            UnityEngine.AudioSettings.dspTime = 2.0;
            Assert(!loud.Update(2.0), "loud finished");
            Assert(oneShot.Update(2.0), "oneShot timeline still running");
            Assert(VoicesOf(oneShot).Count == 0, "stolen async one-shot must NOT restart from 0");

            // Hysteresis: two equal-gain sync events competing for 1 voice must not ping-pong.
            SetupPool(1, data, clips);
            FmodInstance eq1 = StartEvent(2, 0.0);
            FmodInstance eq2 = StartEvent(2, 0.0);
            Assert(VoicesOf(eq1).Count == 1 && VoicesOf(eq2).Count == 0, "eq1 holds voice, eq2 virtual");
            UnityEngine.AudioSettings.dspTime = 1.0;
            Assert(eq1.Update(1.0) && eq2.Update(1.0), "both alive");
            Assert(VoicesOf(eq1).Count == 1 && VoicesOf(eq2).Count == 0, "no equal-gain ping-pong steal");

            // If eq1 drops to -12 dB (Volume=0.25), eq2 (0 dB relative) revives and steals cleanly!
            eq1.Volume = 0.25f;
            UnityEngine.AudioSettings.dspTime = 1.1;
            Assert(eq1.Update(1.1), "eq1 updated with lower volume");
            Assert(eq2.Update(1.1), "eq2 revived over quieter eq1");
            Assert(VoicesOf(eq2).Count == 1 && VoicesOf(eq1).Count == 0, "louder virtualized voice stole quieter voice");
        }

        // Scenario 6 (Blocking #1): Loop transition with outgoing crossfade voice at MaxStreams cap (MemoryScene-style).
        // When a stream slot frees up before the crossfade finishes, the incoming epoch voice must revive without being
        // masked by the outgoing crossfade voice, and stay audible past crossfade end.
        static void TestLoopTransitionCrossfadeReviveAtStreamCap()
        {
            // MemoryScene: sync streaming placement [0, 110.45s], loop transition at 107.4s -> 0 with 3.05s fadeOut & 1.0s fadeIn.
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":5301600,""rate"":48000,""channels"":2,""stream"":true},
                    {""samples"":5760000,""rate"":48000,""channels"":2,""stream"":true},
                    {""samples"":62400,""rate"":48000,""channels"":2,""stream"":true}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":2,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/MemorySceneMusic"",""snapshot"":-1,""length"":5301600,""volume"":-6,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":5301600,""async"":false,""volume"":0}],
                     ""transitions"":[{""start"":5155200,""end"":5155200,""destination"":0,""fadeOut"":146400,""fadeIn"":48000,""chance"":100}]},
                    {""path"":""event:/LongStreamBlocker"",""snapshot"":-1,""length"":5760000,""volume"":0,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":5760000,""async"":false,""volume"":0}]},
                    {""path"":""event:/ShortStreamBlocker"",""snapshot"":-1,""length"":62400,""volume"":0,
                     ""placements"":[{""instrument"":2,""start"":0,""length"":62400,""async"":false,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 5301600, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 5760000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 62400, frequency = 48000 },
            };
            // Plenty of voice slots (24), so only MaxStreams (12) constrains stream allocation.
            SetupPool(24, data, clips);

            FmodInstance music = StartEvent(0, 0.0);
            Assert(VoicesOf(music).Count == 1, "music started with 1 voice");
            int epoch1 = VoicesOf(music)[0].Occurrence;

            // At t=106.0s, fill the remaining 11 stream slots (10 long blockers + 1 short blocker ending at 107.3s).
            UnityEngine.AudioSettings.dspTime = 106.0;
            Assert(music.Update(106.0), "music alive at 106.0");
            int longCount = FmodRuntime.MaxStreams - 2;
            var longBlockers = new FmodInstance[longCount];
            for (int i = 0; i < longCount; i++) longBlockers[i] = StartEvent(1, 106.0);
            FmodInstance shortBlocker = StartEvent(2, 106.0);
            Assert((int)Field(typeof(FmodRuntime), "streams").GetValue(null) == FmodRuntime.MaxStreams, "at MaxStreams cap");

            // At t=107.0s (within 0.5s StreamLookahead of 107.4s loop jump), outgoing voice gets fadeOut [107.4..110.45],
            // while incoming epoch 2 voice fails to allocate due to stream cap.
            UnityEngine.AudioSettings.dspTime = 107.0;
            Assert(music.Update(107.0), "music alive at 107.0");
            Assert(VoicesOf(music).Count == 1, "only outgoing crossfade voice exists at 107.0");
            Assert(VoicesOf(music)[0].Occurrence == epoch1 && VoicesOf(music)[0].FadeOutEnd > 110.4, "outgoing voice fading out");

            // Step another frame while still capped (107.1s): HasVoice must NOT miscount outgoing voice and clear needsRevive!
            UnityEngine.AudioSettings.dspTime = 107.1;
            Assert(music.Update(107.1), "music alive at 107.1");
            Assert(VoicesOf(music).Count == 1, "still only outgoing voice at 107.1");

            // At t=107.32s, shortBlocker finishes and frees 1 stream slot! Incoming epoch 2 voice MUST revive!
            UnityEngine.AudioSettings.dspTime = 107.32;
            Assert(!shortBlocker.Update(107.32), "shortBlocker ended at 107.32");
            Assert(music.Update(107.32), "music alive at 107.32");
            Assert(VoicesOf(music).Count == 2, "incoming loop voice revived alongside outgoing crossfade, count=" + VoicesOf(music).Count);
            FmodVoice incoming = VoicesOf(music)[1];
            Assert(incoming.Occurrence > epoch1, "incoming voice has newer epoch");
            Assert(incoming.Source.timeSamples == 0, "incoming voice starts at sample 0");
            Assert(Math.Abs(incoming.StartDsp - 107.4) < 0.002, "incoming voice scheduled at jumpDsp 107.4, got " + incoming.StartDsp);
            Assert(Math.Abs(incoming.FadeInEnd - 108.4) < 0.002, "incoming voice preserves jump fadeIn, got " + incoming.FadeInEnd);

            // Advance past crossfade end (110.45s) and through 120.0s: outgoing ends, incoming stays audible!
            double[] times = { 108.5, 110.5, 115.0, 120.0 };
            for (int t = 0; t < times.Length; t++)
            {
                double now = times[t];
                UnityEngine.AudioSettings.dspTime = now;
                for (int i = 0; i < longBlockers.Length; i++) longBlockers[i].Update(now);
                Assert(music.Update(now), "music alive at " + now);
                if (now >= 110.5)
                {
                    Assert(VoicesOf(music).Count == 1, "exactly 1 live voice after crossfade at " + now + ", got " + VoicesOf(music).Count);
                    Assert(VoicesOf(music)[0] == incoming, "incoming voice survived past crossfade at " + now);
                    Assert(incoming.Source.isPlaying && incoming.AudibleVolume > 0.1f, "incoming voice audible at " + now);
                }
            }
        }

        // Scenario 7 (Blocking #2): Two equal-gain instances with attack > 0 competing for 1 slot never ping-pong,
        // and reviving a voice stolen mid-attack preserves elapsed attack progress instead of resetting to 0.
        static void TestAttackEnvelopeHysteresisNoPingPong()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":240000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":48000,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""attack"":0.2,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/ET_Attack_Kernal_StartUp"",""snapshot"":-1,""length"":240000,""volume"":0,""attack"":0.2,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":240000,""async"":false,""volume"":0}]},
                    {""path"":""event:/LoudInterrupt"",""snapshot"":-1,""length"":2880,""volume"":6,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":2880,""async"":false,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 240000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 48000, frequency = 48000 },
            };
            SetupPool(1, data, clips);

            FmodInstance instA = StartEvent(0, 0.0);
            Assert(VoicesOf(instA).Count == 1, "instA acquires sole slot");
            UnityEngine.AudioSource soleSource = VoicesOf(instA)[0].Source;
            Assert(soleSource.playCount == 1, "initial playCount == 1");

            // Second identical instance starts during instA's attack envelope (t=0.01s).
            UnityEngine.AudioSettings.dspTime = 0.01;
            Assert(instA.Update(0.01), "instA alive at 0.01");
            FmodInstance instB = StartEvent(0, 0.01);
            Assert(VoicesOf(instA).Count == 1 && VoicesOf(instB).Count == 0, "instB must NOT steal instA during attack");

            // Step 12 frames over 120 ms: zero ping-pong, playCount stays 1, instA's attack ramps monotonically.
            float prevVol = soleSource.volume;
            for (int step = 2; step <= 14; step++)
            {
                double now = step * 0.01;
                UnityEngine.AudioSettings.dspTime = now;
                Assert(instA.Update(now), "instA alive at " + now);
                Assert(instB.Update(now), "instB alive at " + now);
                Assert(VoicesOf(instA).Count == 1 && VoicesOf(instB).Count == 0, "no ping-pong at t=" + now);
                Assert(soleSource.playCount == 1, "zero extra starts at t=" + now + ", got " + soleSource.playCount);
                Assert(soleSource.volume >= prevVol, "attack volume ramps monotonically at t=" + now);
                prevVol = soleSource.volume;
            }
            Assert(soleSource.volume > 0.4f, "instA actually ramped up, vol=" + soleSource.volume);

            // Part B: Steal instA mid-attack (t=0.04s) with louder interrupt (ends at 0.10s), then verify revival at 0.11s
            // continues attack from ~55% instead of resetting attack to 0!
            SetupPool(1, data, clips);
            FmodInstance attacker = StartEvent(0, 0.0);
            Assert(VoicesOf(attacker).Count == 1, "attacker started");

            UnityEngine.AudioSettings.dspTime = 0.04;
            Assert(attacker.Update(0.04), "attacker alive at 0.04");
            FmodInstance loud = StartEvent(1, 0.04); // length 2880 samples = 0.06s -> ends at 0.10s
            Assert(VoicesOf(attacker).Count == 0 && VoicesOf(loud).Count == 1, "loud stole attacker at 0.04");

            for (int step = 5; step <= 11; step++)
            {
                double now = step * 0.01;
                UnityEngine.AudioSettings.dspTime = now;
                loud.Update(now);
                Assert(attacker.Update(now), "attacker alive at " + now);
            }
            Assert(VoicesOf(attacker).Count == 1, "attacker revived at 0.11");
            FmodVoice revived = VoicesOf(attacker)[0];
            Assert(Math.Abs(revived.AttackStartDsp - 0.0) < 1e-4, "instrument AttackStartDsp preserved at 0.0, got " + revived.AttackStartDsp);
            // Both event attack (0.11/0.2 = 0.55) and instrument attack (0.11/0.2 = 0.55) -> combined ~0.3025 (not 0!).
            Assert(revived.Source.volume > 0.25f, "attack did not reset to 0 on revival, vol=" + revived.Source.volume);
        }

        // Scenario 8 (Blocking #3): Multi-instrument revival mid-clip preserves picked leaf, rolled randoms, and elapsed offset.
        static void TestMultiInstrumentRevivePreservesLeafRandomsAndOffset()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":240000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":240000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":240000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":21600,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":1,""clip"":-1,""loopCount"":0,""volume"":0,""volumeRandom"":6,""pitch"":0,""pitchRandom"":4,""startOffset"":5,""startOffsetRandom"":10,""shuffle"":false,""children"":[1,2,3],""probability"":100},
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":-1,""volumeRandom"":3,""pitch"":1,""pitchRandom"":2,""trim"":240,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":-2,""volumeRandom"":3,""pitch"":-1,""pitchRandom"":2,""trim"":480,""probability"":100},
                    {""kind"":0,""clip"":2,""loopCount"":0,""volume"":-3,""volumeRandom"":3,""pitch"":2,""pitchRandom"":2,""trim"":720,""probability"":100},
                    {""kind"":0,""clip"":3,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/CampfireHatFlyMulti"",""snapshot"":-1,""length"":240000,""volume"":0,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":240000,""async"":false,""volume"":0}]},
                    {""path"":""event:/LoudShort"",""snapshot"":-1,""length"":21600,""volume"":12,
                     ""placements"":[{""instrument"":4,""start"":0,""length"":21600,""async"":false,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 240000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 240000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 240000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 21600, frequency = 48000 },
            };
            SetupPool(1, data, clips);

            FmodInstance multi = StartEvent(0, 0.0);
            Assert(VoicesOf(multi).Count == 1, "multi started");
            FmodVoice orig = VoicesOf(multi)[0];
            int origClip = orig.Clip;
            int origLeaf = orig.LeafInstrument;
            float origDb = orig.Db;
            float origPitch = orig.Pitch;
            float origRatio = orig.Ratio;
            float origStartOffset = orig.StartOffset;
            int origSample0 = orig.Source.timeSamples;

            // Steal at t=0.20s with 0.45s loud blocker (ends at 0.65s).
            UnityEngine.AudioSettings.dspTime = 0.20;
            Assert(multi.Update(0.20), "multi alive at 0.20");
            FmodInstance loud = StartEvent(1, 0.20);
            Assert(VoicesOf(multi).Count == 0 && VoicesOf(loud).Count == 1, "multi stolen at 0.20");

            // At t=0.66s, loud finishes -> multi revives!
            UnityEngine.AudioSettings.dspTime = 0.66;
            Assert(!loud.Update(0.66), "loud finished at 0.66");
            Assert(multi.Update(0.66), "multi alive at 0.66");
            Assert(VoicesOf(multi).Count == 1, "multi revived at 0.66");

            FmodVoice revived = VoicesOf(multi)[0];
            Assert(revived.Clip == origClip, "revival kept same clip: " + revived.Clip + " vs " + origClip);
            Assert(revived.LeafInstrument == origLeaf, "revival kept same leaf: " + revived.LeafInstrument + " vs " + origLeaf);
            Assert(Math.Abs(revived.Db - origDb) < 1e-5f, "revival kept same rolled Db");
            Assert(Math.Abs(revived.Pitch - origPitch) < 1e-5f, "revival kept same rolled Pitch");
            Assert(Math.Abs(revived.StartOffset - origStartOffset) < 1e-5f, "revival kept same rolled StartOffset");
            int expectedSample = origSample0 + (int)(0.66 * 48000.0 * origRatio);
            Assert(Math.Abs(revived.Source.timeSamples - expectedSample) <= 64,
                "revival resumed at elapsed offset (" + expectedSample + "), got " + revived.Source.timeSamples);
        }

        // Scenario 9 (Blocking #4): Pausing & resuming an async one-shot (Arm_Grow-style) BOTH before deferred playback
        // (pendingStart) AND mid-playback resumes audibly at the paused position and finishes cleanly without replaying finished ones.
        static void TestAsyncOneShotPauseAndResume()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":96000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":96000,""rate"":48000,""channels"":2,""stream"":false},
                    {""samples"":48000,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":1,""clip"":-1,""loopCount"":0,""volume"":0,""shuffle"":false,""children"":[1,2],""probability"":100},
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":-1,""volumeRandom"":2,""pitch"":0,""pitchRandom"":1,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":-2,""volumeRandom"":2,""pitch"":0,""pitchRandom"":1,""probability"":100},
                    {""kind"":0,""clip"":2,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/Arm_Grow"",""snapshot"":-1,""length"":96000,""volume"":0,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":96000,""async"":true,""volume"":0}]},
                    {""path"":""event:/LongTimelineShortAsync"",""snapshot"":-1,""length"":240000,""volume"":0,
                     ""placements"":[{""instrument"":3,""start"":0,""length"":240000,""async"":true,""volume"":0}]},
                    {""path"":""event:/ShortBoxLongAsyncTail"",""snapshot"":-1,""length"":19200,""volume"":0,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":19200,""async"":true,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 96000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 96000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 48000, frequency = 48000 },
            };
            SetupPool(4, data, clips);

            // Part A: Pause BEFORE deferred playback (pendingStart == true), then unpause -> must start from sample 0!
            UnityEngine.AudioSettings.dspTime = 0.0;
            var arm = new FmodInstance();
            arm.Reset(FmodRuntime.Events[0]);
            arm.Start();
            Assert(arm.PendingStart, "arm is pendingStart after Start()");
            arm.SetPaused(true);

            // First Update runs BeginDeferredPlayback while paused.
            Assert(arm.Update(0.0), "arm stays alive paused on BeginDeferredPlayback");
            Assert(!arm.PendingStart && arm.EffectivePaused, "arm deferred-paused cleanly");
            Assert(VoicesOf(arm).Count == 0, "no voices while paused before first run");

            // Remain paused for 2s, then unpause at t=2.0s.
            UnityEngine.AudioSettings.dspTime = 1.0;
            Assert(arm.Update(1.0), "arm stays paused at 1.0");
            arm.SetPaused(false);
            UnityEngine.AudioSettings.dspTime = 2.0;
            Assert(arm.Update(2.0), "arm starts playing on unpause from pendingStart");
            Assert(!arm.EffectivePaused, "arm unpaused");
            Assert(VoicesOf(arm).Count == 1, "arm spawned its async one-shot voice on first unpause!");

            FmodVoice firstVoice = VoicesOf(arm)[0];
            int origClip = firstVoice.Clip;
            int origLeaf = firstVoice.LeafInstrument;
            float origDb = firstVoice.Db;
            float origRatio = firstVoice.Ratio;
            Assert(firstVoice.Source.isPlaying && firstVoice.Source.timeSamples == 0, "arm started at sample 0");

            // Part B: Pause MID-PLAYBACK at t=2.6s (0.6s elapsed), stay paused until t=10.0s, then resume!
            UnityEngine.AudioSettings.dspTime = 2.6;
            arm.SetPaused(true);
            Assert(arm.Update(2.6), "arm paused mid-playback at 2.6");
            Assert(arm.EffectivePaused && VoicesOf(arm).Count == 0, "arm voice freed on pause");

            UnityEngine.AudioSettings.dspTime = 6.0;
            Assert(arm.Update(6.0), "arm still paused at 6.0");

            arm.SetPaused(false);
            UnityEngine.AudioSettings.dspTime = 10.0;
            Assert(arm.Update(10.0), "arm resumed mid-playback at 10.0");
            Assert(VoicesOf(arm).Count == 1, "arm restored async one-shot voice on resume!");
            FmodVoice resumed1 = VoicesOf(arm)[0];
            Assert(resumed1.Source.isPlaying, "resumed voice is playing");
            Assert(resumed1.Clip == origClip && resumed1.LeafInstrument == origLeaf, "resumed voice kept exact leaf");
            Assert(Math.Abs(resumed1.Db - origDb) < 1e-5f, "resumed voice kept exact rolled Db");
            int expectedSample1 = (int)(0.6 * 48000.0 * origRatio);
            Assert(Math.Abs(resumed1.Source.timeSamples - expectedSample1) <= 64,
                "resumed at 0.6s (" + expectedSample1 + "), got " + resumed1.Source.timeSamples);

            // Pause a SECOND time at t=10.5s (+0.5s -> 1.1s total elapsed) and resume at t=15.0s!
            UnityEngine.AudioSettings.dspTime = 10.5;
            arm.SetPaused(true);
            Assert(arm.Update(10.5), "arm paused second time at 10.5");
            Assert(VoicesOf(arm).Count == 0, "voice freed on second pause");

            arm.SetPaused(false);
            UnityEngine.AudioSettings.dspTime = 15.0;
            Assert(arm.Update(15.0), "arm resumed second time at 15.0");
            Assert(VoicesOf(arm).Count == 1, "arm restored voice on second resume");
            FmodVoice resumed2 = VoicesOf(arm)[0];
            int expectedSample2 = (int)(1.1 * 48000.0 * origRatio);
            Assert(Math.Abs(resumed2.Source.timeSamples - expectedSample2) <= 64,
                "resumed at 1.1s (" + expectedSample2 + "), got " + resumed2.Source.timeSamples);

            // Simulate natural clip completion in Unity (remaining ~0.9s finishes by t=16.5s) -> finishes cleanly!
            resumed2.Source.isPlaying = false;
            UnityEngine.AudioSettings.dspTime = 16.5;
            Assert(!arm.Update(16.5), "arm finishes cleanly after resumed voice ends");
            Assert(arm.State == FmodInstance.STOPPED && VoicesOf(arm).Count == 0, "arm STOPPED cleanly");

            // Part C: An async one-shot that ALREADY finished before pause must NOT replay on resume.
            UnityEngine.AudioSettings.dspTime = 20.0;
            FmodInstance doneShot = StartEvent(1, 20.0);
            Assert(VoicesOf(doneShot).Count == 1, "doneShot started");
            VoicesOf(doneShot)[0].Source.isPlaying = false;
            UnityEngine.AudioSettings.dspTime = 21.2;
            Assert(doneShot.Update(21.2), "doneShot timeline still running after 1s clip finished");
            Assert(VoicesOf(doneShot).Count == 0, "finished async voice removed");

            doneShot.SetPaused(true);
            UnityEngine.AudioSettings.dspTime = 22.0;
            Assert(doneShot.Update(22.0), "doneShot paused at 22.0");
            doneShot.SetPaused(false);
            UnityEngine.AudioSettings.dspTime = 23.0;
            Assert(doneShot.Update(23.0), "doneShot resumed at 23.0");
            Assert(VoicesOf(doneShot).Count == 0, "already-finished async one-shot must NOT replay on resume");

            // Part D: Async one-shot paused in its tail (past placement.end and event.length) still restores & finishes cleanly.
            UnityEngine.AudioSettings.dspTime = 30.0;
            FmodInstance tailShot = StartEvent(2, 30.0);
            Assert(VoicesOf(tailShot).Count == 1, "tailShot started");
            float tailRatio = VoicesOf(tailShot)[0].Ratio;
            int tailClip = VoicesOf(tailShot)[0].Clip;
            UnityEngine.AudioSettings.dspTime = 30.6;
            Assert(tailShot.Update(30.6), "tailShot still alive past 0.4s placement end while 2.0s clip plays");
            tailShot.SetPaused(true);
            Assert(tailShot.Update(30.6), "tailShot paused in tail at 30.6");
            Assert(VoicesOf(tailShot).Count == 0, "tailShot voice freed on pause");

            tailShot.SetPaused(false);
            UnityEngine.AudioSettings.dspTime = 35.0;
            Assert(tailShot.Update(35.0), "tailShot must NOT finish prematurely on resume in tail");
            Assert(VoicesOf(tailShot).Count == 1, "tailShot restored voice in tail");
            Assert(VoicesOf(tailShot)[0].Clip == tailClip, "tailShot kept exact clip");
            int expectedTailSample = (int)(0.6 * 48000.0 * tailRatio);
            Assert(Math.Abs(VoicesOf(tailShot)[0].Source.timeSamples - expectedTailSample) <= 64,
                "tailShot resumed at 0.6s (" + expectedTailSample + "), got " + VoicesOf(tailShot)[0].Source.timeSamples);
            VoicesOf(tailShot)[0].Source.isPlaying = false;
            UnityEngine.AudioSettings.dspTime = 36.5;
            Assert(!tailShot.Update(36.5), "tailShot finishes cleanly after tail clip ends");
            Assert(tailShot.State == FmodInstance.STOPPED, "tailShot STOPPED");
        }

        // Scenario 10 (Non-blocking Nit): Stolen long stream with 350 ms remaining in StreamLookahead tail revives cleanly
        // when a slot frees up even though Placements() already crossed placement.end at the lookahead horizon.
        static void TestStolenStreamRevivesInLookaheadTail()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":480000,""rate"":48000,""channels"":2,""stream"":true},
                    {""samples"":31200,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/Memory04_Scene01"",""snapshot"":-1,""length"":480000,""volume"":-6,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":480000,""async"":false,""volume"":0}]},
                    {""path"":""event:/ShortLoudBlocker"",""snapshot"":-1,""length"":31200,""volume"":3,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":31200,""async"":false,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 480000, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 31200, frequency = 48000 },
            };
            SetupPool(1, data, clips);

            FmodInstance track = StartEvent(0, 0.0);
            Assert(VoicesOf(track).Count == 1, "Memory04_Scene01 started");

            // Steal at t=9.0s with 0.65s blocker (ends at 9.65s, leaving 350 ms before 10.0s).
            UnityEngine.AudioSettings.dspTime = 9.0;
            Assert(track.Update(9.0), "track alive at 9.0");
            FmodInstance blocker = StartEvent(1, 9.0);
            Assert(VoicesOf(track).Count == 0, "track stolen at 9.0");

            // At t=9.55s, StreamLookahead (0.5s) crosses 10.0s -> Placements() runs EndPlacement(0, 10.0, 0) & clears active[0]!
            UnityEngine.AudioSettings.dspTime = 9.55;
            Assert(blocker.Update(9.55), "blocker alive at 9.55");
            Assert(track.Update(9.55), "track stays alive in lookahead tail at 9.55");
            Assert(VoicesOf(track).Count == 0, "still virtual while blocked at 9.55");

            // At t=9.65s (350 ms left!), blocker finishes and frees the slot -> track MUST revive!
            UnityEngine.AudioSettings.dspTime = 9.65;
            Assert(!blocker.Update(9.65), "blocker finished at 9.65");
            Assert(track.Update(9.65), "track alive at 9.65");
            Assert(VoicesOf(track).Count == 1, "track revived in last 350 ms of lookahead tail!");
            FmodVoice revived = VoicesOf(track)[0];
            int expectedSample = (int)(9.65 * 48000.0);
            Assert(Math.Abs(revived.Source.timeSamples - expectedSample) <= 64,
                "revived at 9.65s (" + expectedSample + "), got " + revived.Source.timeSamples);
            Assert(Math.Abs(revived.EndDsp - 10.0) < 0.005, "revived voice ends cleanly at 10.0s, got " + revived.EndDsp);

            // At t=10.05s, track finishes cleanly.
            UnityEngine.AudioSettings.dspTime = 10.05;
            Assert(!track.Update(10.05), "track finished at 10.05");
            Assert(track.State == FmodInstance.STOPPED && VoicesOf(track).Count == 0, "track STOPPED cleanly");
        }

        // Scenario 11 (Re-review Blocking #1): Pausing inside the StreamLookahead window before a loop crossfade
        // (MemoryScene paused at 107.12s before 107.448s loop jump, resumed 2s later) must preserve the outgoing
        // voice's full gain (not reuse the incoming occurrence's FadeInEnd) AND schedule the incoming crossfade cleanly.
        static void TestPauseBeforeLoopCrossfadePreservesOutgoingGain()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":5316924,""rate"":48000,""channels"":2,""stream"":true}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/2D/Music/MemoryScene"",""snapshot"":-1,""length"":5316924,""volume"":-8,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":5316924,""async"":false,""volume"":0}],
                     ""transitions"":[{""start"":5157504,""end"":5157504,""destination"":0,""fadeOut"":144000,""fadeIn"":144000,""chance"":100}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 5316924, frequency = 48000 },
            };
            SetupPool(4, data, clips);

            FmodInstance music = StartEvent(0, 0.0);
            Assert(VoicesOf(music).Count == 1, "MemoryScene started");
            float expectedGain = (float)Math.Pow(10.0, -8.0 / 20.0); // ~0.3981

            // Advance into StreamLookahead window (0.5s) just before the 107.448s (5157504 / 48000) loop jump.
            // At t=107.12s, Plan(107.62s) schedules the incoming crossfade voice at 107.448s (FadeInEnd=110.448s).
            UnityEngine.AudioSettings.dspTime = 107.12;
            Assert(music.Update(107.12), "MemoryScene alive at 107.12");
            Assert(VoicesOf(music).Count == 2, "both outgoing and lookahead incoming voices exist at 107.12");
            Assert(Math.Abs(VoicesOf(music)[0].Volume - expectedGain) < 0.01f,
                "outgoing voice at full ~0.398 gain before pause, got " + VoicesOf(music)[0].Volume);

            // Pause at 107.12s and resume 2s later at 109.12s.
            music.SetPaused(true);
            Assert(music.Update(107.12), "MemoryScene paused at 107.12");
            Assert(VoicesOf(music).Count == 0, "voices freed on pause");

            music.SetPaused(false);
            UnityEngine.AudioSettings.dspTime = 109.12;
            Assert(music.Update(109.12), "MemoryScene resumed at 109.12");
            Assert(VoicesOf(music).Count == 2, "resumed outgoing + rescheduled lookahead incoming voice at 109.12");

            FmodVoice outVoice = null, inVoice = null;
            foreach (FmodVoice v in VoicesOf(music))
            {
                if (v.StartDsp <= 109.13) outVoice = v;
                else inVoice = v;
            }
            Assert(outVoice != null && inVoice != null, "found both outgoing and future incoming voice after resume");
            Assert(outVoice.FadeInEnd == 0, "outgoing voice must NOT inherit incoming FadeInEnd, got " + outVoice.FadeInEnd);
            Assert(Math.Abs(outVoice.Volume - expectedGain) < 0.01f,
                "outgoing voice retains ~0.398 gain immediately on resume, got " + outVoice.Volume);
            Assert(Math.Abs(inVoice.StartDsp - 109.448) < 0.01 && Math.Abs(inVoice.FadeInEnd - 112.448) < 0.01,
                "incoming voice scheduled cleanly at 109.448..112.448, got " + inVoice.StartDsp + ".." + inVoice.FadeInEnd);

            // Advance 0.15s (109.27s, still before 109.448s boundary) -> outgoing voice must stay at ~0.398!
            UnityEngine.AudioSettings.dspTime = 109.27;
            Assert(music.Update(109.27), "MemoryScene alive at 109.27");
            Assert(Math.Abs(outVoice.Volume - expectedGain) < 0.01f,
                "outgoing voice stays at ~0.398 through 109.27s before boundary, got " + outVoice.Volume);

            // Also verify pausing AT the loop boundary (107.448188s) and shortly after (107.698188s) during the
            // active crossfade: since pause drops the outgoing partner, resuming restores full ~0.3981 gain.
            double[] boundaryPositions = { 107.448188, 107.698188 };
            for (int b = 0; b < boundaryPositions.Length; b++)
            {
                double pauseAt = boundaryPositions[b];
                SetupPool(4, data, clips);
                FmodInstance m = StartEvent(0, 0.0);
                UnityEngine.AudioSettings.dspTime = 107.12;
                Assert(m.Update(107.12), "pre-boundary update at 107.12");
                UnityEngine.AudioSettings.dspTime = pauseAt;
                Assert(m.Update(pauseAt), "at/after boundary update at " + pauseAt);
                m.SetPaused(true);
                Assert(m.Update(pauseAt), "paused at " + pauseAt);
                Assert(VoicesOf(m).Count == 0, "voices freed on pause at " + pauseAt);

                m.SetPaused(false);
                double resumeAt = pauseAt + 2.0;
                UnityEngine.AudioSettings.dspTime = resumeAt;
                Assert(m.Update(resumeAt), "resumed at " + resumeAt);
                Assert(VoicesOf(m).Count == 1, "rebuilt voice at " + resumeAt);
                Assert(VoicesOf(m)[0].FadeInEnd == 0, "no orphaned crossfade fade-in after pause at " + pauseAt);
                Assert(Math.Abs(VoicesOf(m)[0].Volume - expectedGain) < 0.01f,
                    "resumed gain at " + pauseAt + " must be ~0.3981, got " + VoicesOf(m)[0].Volume);
            }

            // Also verify pausing during an active crossfade when BOTH crossfade voices were stolen right before pause:
            // FadeInEnd must still be cleared unconditionally so resuming after slots free up restores full ~0.3981 gain.
            var stealData = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":5316924,""rate"":48000,""channels"":2,""stream"":true},
                    {""samples"":480000,""rate"":48000,""channels"":2,""stream"":true}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":1,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/2D/Music/MemoryScene"",""snapshot"":-1,""length"":5316924,""volume"":-8,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":5316924,""async"":false,""volume"":0}],
                     ""transitions"":[{""start"":5157504,""end"":5157504,""destination"":0,""fadeOut"":144000,""fadeIn"":144000,""chance"":100}]},
                    {""path"":""event:/LoudStream"",""snapshot"":-1,""length"":480000,""volume"":3,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":480000,""async"":false,""volume"":0}]}
                ]
            }");
            var stealClips = new[]
            {
                new UnityEngine.AudioClip { samples = 5316924, frequency = 48000 },
                new UnityEngine.AudioClip { samples = 480000, frequency = 48000 },
            };
            for (int b = 0; b < boundaryPositions.Length; b++)
            {
                double pauseAt = boundaryPositions[b];
                SetupPool(16, stealData, stealClips);
                FmodInstance m = StartEvent(0, 0.0);
                UnityEngine.AudioSettings.dspTime = 107.12;
                Assert(m.Update(107.12), "steal-pause pre-boundary update");
                UnityEngine.AudioSettings.dspTime = pauseAt;
                Assert(m.Update(pauseAt), "steal-pause active crossfade update at " + pauseAt);
                // Exhaust all 12 streams to steal both crossfade voices before pausing.
                var blockers = new List<FmodInstance>();
                for (int k = 0; k < 12; k++) blockers.Add(StartEvent(1, pauseAt));
                Assert(VoicesOf(m).Count == 0, "both crossfade voices stolen before pause at " + pauseAt);

                m.SetPaused(true);
                Assert(m.Update(pauseAt), "paused while stolen at " + pauseAt);
                for (int k = 0; k < blockers.Count; k++) blockers[k].Stop(true);

                m.SetPaused(false);
                double resumeAt = pauseAt + 2.0;
                UnityEngine.AudioSettings.dspTime = resumeAt;
                Assert(m.Update(resumeAt), "resumed after stolen crossfade pause at " + resumeAt);
                Assert(VoicesOf(m).Count == 1, "rebuilt voice after stolen crossfade pause at " + pauseAt);
                Assert(VoicesOf(m)[0].FadeInEnd == 0, "FadeInEnd cleared even when stolen before pause at " + pauseAt);
                Assert(Math.Abs(VoicesOf(m)[0].Volume - expectedGain) < 0.01f,
                    "resumed gain after stolen crossfade pause at " + pauseAt + " must be ~0.3981, got " + VoicesOf(m)[0].Volume);
            }
        }

        // Scenario 12 (Re-review Blocking #2): Seeking while paused clears saved async voices and restarts planning
        // with unpaused seek semantics so async one-shots (Arm_Grow) trigger cleanly on resume.
        static void TestSeekWhilePausedTriggersAsyncOneShotOnResume()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":96000,""rate"":48000,""channels"":2,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""loopCount"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/Arm_Grow"",""snapshot"":-1,""length"":96000,""volume"":0,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":96000,""async"":true,""volume"":0}]}
                ]
            }");
            var clips = new[]
            {
                new UnityEngine.AudioClip { samples = 96000, frequency = 48000 },
            };
            SetupPool(4, data, clips);

            FmodInstance arm = StartEvent(0, 0.0);
            Assert(VoicesOf(arm).Count == 1, "Arm_Grow started at 0.0");

            // Pause at 250 ms, seek to 0 while paused, then resume at 2.0s.
            UnityEngine.AudioSettings.dspTime = 0.25;
            arm.SetPaused(true);
            Assert(arm.Update(0.25), "Arm_Grow paused at 0.25");
            Assert(arm.EffectivePaused && VoicesOf(arm).Count == 0, "voice freed on pause");

            arm.Seek(0);
            Assert(arm.TimelineMilliseconds == 0, "timeline position is 0 after paused seek");

            arm.SetPaused(false);
            UnityEngine.AudioSettings.dspTime = 2.0;
            Assert(arm.Update(2.0), "Arm_Grow resumed after paused seek");
            Assert(VoicesOf(arm).Count == 1, "Arm_Grow MUST trigger async one-shot voice at sample 0 after paused seek!");
            Assert(VoicesOf(arm)[0].Source.isPlaying && VoicesOf(arm)[0].Source.timeSamples == 0,
                "Arm_Grow restarted at sample 0, got " + VoicesOf(arm)[0].Source.timeSamples);
        }

        static void TestLateTickFlushesNonPendingStartWithoutDoubleDt()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[{""bank"":""Master"",""subsound"":0,""samples"":480000,""rate"":48000,""channels"":2,""stream"":false}],
                ""instruments"":[{""kind"":0,""clip"":0,""volume"":0,""probability"":100}],
                ""events"":[
                    {""path"":""event:/LateTickTest"",""snapshot"":-1,""length"":480000,""bus"":-1,""volume"":0,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":480000,""async"":false}]}
                ]
            }");
            var clips = new[] { new UnityEngine.AudioClip { samples = 480000, frequency = 48000 } };
            SetupPool(4, data, clips);
            var lastUpdateField = typeof(FmodRuntime).GetField("lastUpdateFrame", BindingFlags.NonPublic | BindingFlags.Static);
            lastUpdateField.SetValue(null, -1);

            int onTickCalls = 0;
            FmodInstance inst = StartEvent(0, 0.0);
            inst.Volume = 0.0001f; // quiet so silentFor accumulates
            inst.MarkDirty();

            FmodRuntime.OnTick = () =>
            {
                onTickCalls++;
                // Mutate an already-playing (non-PendingStart) instance during LateTick.
                inst.SetPaused(true);
            };

            UnityEngine.Time.frameCount = 10;
            UnityEngine.Time.unscaledDeltaTime = 0.02f;
            UnityEngine.AudioSettings.dspTime = 0.02;
            FmodRuntime.Update();
            Assert(onTickCalls == 0, "FmodRuntime.Update must NOT invoke OnTick before DirectorUpdate");
            Assert(!inst.EffectivePaused, "inst not paused before LateTick");
            var silentField = typeof(FmodInstance).GetField("silentFor", BindingFlags.NonPublic | BindingFlags.Instance);
            float silentAfterUpdate = (float)silentField.GetValue(inst);
            Assert(Math.Abs(silentAfterUpdate - 0.02f) < 1e-5f, "one frame of silentFor after Update");

            // Now LateTick runs on the same frame: invokes OnTick once and flushes SetPaused(true) immediately!
            FmodRuntime.LateTick();
            Assert(onTickCalls == 1, "FmodRuntime.LateTick invokes OnTick once");
            Assert(inst.EffectivePaused, "LateTick must flush non-PendingStart SetPaused(true) on same frame");
            Assert(VoicesOf(inst).Count == 0, "voices freed on same frame as LateTick pause");

            // Next frame: unpause via OnTick, verify silentFor does NOT double-advance when LateTick flushes!
            FmodRuntime.OnTick = () =>
            {
                onTickCalls++;
                inst.SetPaused(false);
            };
            UnityEngine.Time.frameCount = 11;
            UnityEngine.AudioSettings.dspTime = 0.04;
            FmodRuntime.Update();
            Assert(inst.EffectivePaused, "still paused during Update");
            FmodRuntime.LateTick();
            Assert(!inst.EffectivePaused, "LateTick flushed unpause on same frame");
            float silentAfterUnpause = (float)silentField.GetValue(inst);
            Assert(Math.Abs(silentAfterUnpause - silentAfterUpdate) < 1e-5f,
                "LateTick must NOT double-advance dt on same frame, got " + silentAfterUnpause);

            FmodRuntime.OnTick = null;
        }

        static void TestScenePreloadPinsUntilSceneUnloaded()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[{""bank"":""Master"",""subsound"":0,""samples"":48000,""rate"":48000,""channels"":1,""stream"":false}],
                ""instruments"":[{""kind"":0,""clip"":0,""volume"":0,""probability"":100}],
                ""events"":[
                    {""path"":""event:/CutscenePreload"",""snapshot"":-1,""length"":48000,""bus"":-1,""volume"":0,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":48000,""async"":false}]}
                ]
            }");
            var clipObj = new UnityEngine.AudioClip { samples = 48000, frequency = 48000 };
            SetupPool(4, data, new[] { clipObj });
            var clipsField = typeof(FmodRuntime).GetField("clips", BindingFlags.NonPublic | BindingFlags.Static);
            var clipArr = (UnityEngine.AudioClip[])clipsField.GetValue(null);
            // Preload on scene handle 42 -> calls LoadAudioData() and pins against SweepClips().
            FmodRuntime.PreloadClips(FmodRuntime.Events[0], 42, false);
            Assert(clipObj.loadAudioDataCalls >= 1, "PreloadClips must call AudioClip.LoadAudioData()");
            FmodRuntime.SweepClips();
            Assert(clipArr[0] != null, "SweepClips must keep clips pinned to an active scene");

            // Unloading an unrelated additive scene (handle 99) keeps scene 42's clips pinned.
            FmodRuntime.OnSceneUnloaded(new UnityEngine.SceneManagement.Scene { handle = 99 });
            Assert(clipArr[0] != null, "unloading another scene must keep scene 42 clips pinned");

            // Unloading scene 42 releases the pin and SweepClips destroys the unreferenced clip.
            FmodRuntime.OnSceneUnloaded(new UnityEngine.SceneManagement.Scene { handle = 42 });
            Assert(clipArr[0] == null, "unloading owning scene must allow SweepClips to free clip");
        }

        static void TestSeekInLateTickDoesNotDoubleCountDt()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[{""bank"":""Master"",""subsound"":0,""samples"":480000,""rate"":48000,""channels"":2,""stream"":false}],
                ""instruments"":[{""kind"":0,""clip"":0,""volume"":0,""probability"":100}],
                ""events"":[
                    {""path"":""event:/SeekDtTest"",""snapshot"":-1,""length"":480000,""bus"":-1,""volume"":0,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":480000,""async"":false}]}
                ]
            }");
            var clips = new[] { new UnityEngine.AudioClip { samples = 480000, frequency = 48000 } };
            SetupPool(4, data, clips);
            var lastUpdateField = typeof(FmodRuntime).GetField("lastUpdateFrame", BindingFlags.NonPublic | BindingFlags.Static);
            lastUpdateField.SetValue(null, -1);

            FmodInstance inst = StartEvent(0, 0.0);
            inst.Volume = 0.0001f; // quiet so silentFor accumulates
            inst.MarkDirty();

            UnityEngine.Time.frameCount = 20;
            UnityEngine.Time.unscaledDeltaTime = 0.02f;
            UnityEngine.AudioSettings.dspTime = 0.02;
            FmodRuntime.Update();
            var silentField = typeof(FmodInstance).GetField("silentFor", BindingFlags.NonPublic | BindingFlags.Instance);
            float silentAfterUpdate = (float)silentField.GetValue(inst);
            Assert(Math.Abs(silentAfterUpdate - 0.02f) < 1e-5f,
                "expected 0.02s silentFor after Update, got " + silentAfterUpdate);

            // LateTick triggers a synchronous Seek(500) on the same frame: MUST NOT double-count dt!
            FmodRuntime.OnTick = () => { inst.Seek(500); };
            FmodRuntime.LateTick();
            float silentAfterSeek = (float)silentField.GetValue(inst);
            Assert(Math.Abs(silentAfterSeek - 0.02f) < 1e-5f,
                "Seek in LateTick must NOT double-count frame dt, got " + silentAfterSeek);
            FmodRuntime.OnTick = null;
        }

        static void TestLateTickParentVolumeReachesChildSameFrame()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[{""bank"":""Master"",""subsound"":0,""samples"":480000,""rate"":48000,""channels"":2,""stream"":false}],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""volume"":0,""probability"":100},
                    {""kind"":3,""event"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/ChildEv"",""snapshot"":-1,""length"":480000,""bus"":-1,""volume"":0,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":480000,""async"":false}]},
                    {""path"":""event:/ParentEv"",""snapshot"":-1,""length"":480000,""bus"":-1,""volume"":0,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":480000,""async"":false}]}
                ]
            }");
            var clips = new[] { new UnityEngine.AudioClip { samples = 480000, frequency = 48000 } };
            SetupPool(4, data, clips);
            var lastUpdateField = typeof(FmodRuntime).GetField("lastUpdateFrame", BindingFlags.NonPublic | BindingFlags.Static);
            lastUpdateField.SetValue(null, -1);

            UnityEngine.Time.frameCount = 30;
            UnityEngine.AudioSettings.dspTime = 0.0;
            FmodInstance parent = StartEvent(1, 0.0);
            var childrenField = typeof(FmodInstance).GetField("children", BindingFlags.NonPublic | BindingFlags.Instance);
            var children = (List<FmodInstance>)childrenField.GetValue(parent);
            Assert(children.Count == 1, "parent spawned child event");
            FmodInstance child = children[0];
            Assert(VoicesOf(child).Count == 1, "child has active voice");
            Assert(Math.Abs(VoicesOf(child)[0].Source.volume - 1.0f) < 1e-3f,
                "child initial volume is 1.0, got " + VoicesOf(child)[0].Source.volume);

            // Frame 31: Update runs at volume 1.0, then LateTick's OnTick lowers parent.Volume to 0.25!
            UnityEngine.Time.frameCount = 31;
            UnityEngine.AudioSettings.dspTime = 0.02;
            FmodRuntime.Update();
            FmodRuntime.OnTick = () =>
            {
                parent.Volume = 0.25f;
                parent.MarkDirty();
            };
            FmodRuntime.LateTick();
            FmodRuntime.OnTick = null;

            float childVol = VoicesOf(child)[0].Source.volume;
            Assert(Math.Abs(childVol - 0.25f) < 1e-3f,
                "child voice MUST receive parent's LateTick volume change (0.25) on the same frame, got " + childVol);
        }

        static void TestVitaInactivePreloadBudgetCountsCachedUnpinnedClips()
        {
            // Clip 0 = 150s (already cached unpinned), Clip 1 = 100s (uncached). Vita inactive budget = 180s.
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""bank"":""Master"",""subsound"":0,""samples"":7200000,""rate"":48000,""channels"":1,""stream"":false},
                    {""bank"":""Master"",""subsound"":1,""samples"":4800000,""rate"":48000,""channels"":1,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""volume"":0,""probability"":100},
                    {""kind"":0,""clip"":1,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/CachedUnpinned150s"",""snapshot"":-1,""length"":7200000,""bus"":-1,""volume"":0,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":7200000,""async"":false}]},
                    {""path"":""event:/Uncached100s"",""snapshot"":-1,""length"":4800000,""bus"":-1,""volume"":0,
                     ""placements"":[{""instrument"":1,""start"":0,""length"":4800000,""async"":false}]}
                ]
            }");
            var clip0 = new UnityEngine.AudioClip { samples = 7200000, frequency = 48000 };
            var clip1 = new UnityEngine.AudioClip { samples = 4800000, frequency = 48000 };
            // Pre-populate clip0 as cached (unpinned) and clip1 as already present too so Clip() won't hit native CreateFsb5Clip.
            SetupPool(4, data, new[] { clip0, clip1 });
            var isVitaField = typeof(FmodRuntime).GetField("isVita", BindingFlags.NonPublic | BindingFlags.Static);
            var clipsField = typeof(FmodRuntime).GetField("clips", BindingFlags.NonPublic | BindingFlags.Static);
            var clipArr = (UnityEngine.AudioClip[])clipsField.GetValue(null);
            bool prevVita = (bool)isVitaField.GetValue(null);
            isVitaField.SetValue(null, true);
            try
            {
                // Pin clip1 (100s) within 180s Vita inactive budget -> succeeds.
                FmodRuntime.PreloadClips(FmodRuntime.Events[1], 10, true);
                Assert(clip1.loadAudioDataCalls == 1, "clip1 (100s) prewarmed within 180s budget");

                // Attempt to preload clip0 (150s, ALREADY cached in clips[0] but unpinned): 100s + 150s = 250s > 180s -> MUST be refused!
                FmodRuntime.PreloadClips(FmodRuntime.Events[0], 10, true);
                Assert(clip0.loadAudioDataCalls == 0,
                    "cached unpinned clip0 exceeding Vita inactive budget must NOT be prewarmed");

                // SweepClips must evict unpinned clip0 while keeping pinned clip1!
                FmodRuntime.SweepClips();
                Assert(clipArr[0] == null, "over-budget cached clip0 must remain unpinned so SweepClips frees it");
                Assert(clipArr[1] != null, "in-budget clip1 must stay pinned");

                FmodRuntime.OnSceneUnloaded(new UnityEngine.SceneManagement.Scene { handle = 10 });
                Assert(clipArr[1] == null, "scene unload releases clip1");
            }
            finally
            {
                isVitaField.SetValue(null, prevVita);
            }
        }

        static void TestLateTickCompetingMaxInstances1KeepsNewer()
        {
            var data = FmodJson.Deserialize(@"{
                ""clips"":[
                    {""samples"":48000,""rate"":48000,""channels"":1,""stream"":false}
                ],
                ""instruments"":[
                    {""kind"":0,""clip"":0,""volume"":0,""probability"":100}
                ],
                ""events"":[
                    {""path"":""event:/MaxOne"",""snapshot"":-1,""length"":48000,""bus"":-1,""volume"":0,""maxInstances"":1,
                     ""placements"":[{""instrument"":0,""start"":0,""length"":48000,""async"":false}]}
                ]
            }");
            SetupPool(4, data, new[] { new UnityEngine.AudioClip { samples = 48000, frequency = 48000 } });

            UnityEngine.Time.frameCount = 50;
            UnityEngine.Time.unscaledDeltaTime = 0.016f;
            UnityEngine.AudioSettings.dspTime = 10.0;
            FmodRuntime.Update();

            // Two instances of a maxInstances=1 event start after Update() on the same frame.
            FmodInstance older = new FmodInstance();
            older.Reset(FmodRuntime.Events[0]);
            FmodInstance newer = new FmodInstance();
            newer.Reset(FmodRuntime.Events[0]);
            older.Start();
            newer.Start();

            FmodRuntime.LateTick();
            Assert(newer.State == FmodInstance.PLAYING, "newer maxInstances=1 instance must win in LateTick");
            Assert(VoicesOf(newer).Count == 1, "newer instance holds the voice");
            Assert(older.State == FmodInstance.STOPPED && VoicesOf(older).Count == 0,
                "older maxInstances=1 instance must be stolen by newer, not vice versa");
        }

        static int Main()
        {
            try
            {
                TestCutsceneAndBgmReviveAfterBurst();
                TestNoPrematureFinishInLookaheadTail();
                TestFutureScheduledPlacementRevive();
                TestPartialPlacementReviveNoDuplicate();
                TestOneShotNoRestartAndHysteresis();
                TestLoopTransitionCrossfadeReviveAtStreamCap();
                TestAttackEnvelopeHysteresisNoPingPong();
                TestMultiInstrumentRevivePreservesLeafRandomsAndOffset();
                TestAsyncOneShotPauseAndResume();
                TestStolenStreamRevivesInLookaheadTail();
                TestPauseBeforeLoopCrossfadePreservesOutgoingGain();
                TestSeekWhilePausedTriggersAsyncOneShotOnResume();
                TestLateTickFlushesNonPendingStartWithoutDoubleDt();
                TestScenePreloadPinsUntilSceneUnloaded();
                TestSeekInLateTickDoesNotDoubleCountDt();
                TestLateTickParentVolumeReachesChildSameFrame();
                TestVitaInactivePreloadBudgetCountsCachedUnpinnedClips();
                TestLateTickCompetingMaxInstances1KeepsNewer();
                Console.WriteLine("VOICE_REVIVE_OK");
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
