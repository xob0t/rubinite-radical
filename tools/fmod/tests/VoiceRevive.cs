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
        public AudioDataLoadState loadState = AudioDataLoadState.Loaded;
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
    public struct Scene { }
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

        static int Main()
        {
            try
            {
                TestCutsceneAndBgmReviveAfterBurst();
                TestNoPrematureFinishInLookaheadTail();
                TestFutureScheduledPlacementRevive();
                TestPartialPlacementReviveNoDuplicate();
                TestOneShotNoRestartAndHysteresis();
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
