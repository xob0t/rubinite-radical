// FMOD Studio event runtime on Radical's zero-transcode multi-subsound FSB5 audio + Unity AudioSources.
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t) tools/downgrade/compat/FmodRuntime.cs.
// Stripped of all rubinite-vita diagnostics/flags dependencies; loads clips directly from shipped .bank files via
// Radical.Audio.CreateFsb5Clip(bankPath, subsoundIndex, stream).

using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.CompilerServices;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace Radical
{
    public static class Audio
    {
        // Radical engine icall (Track A0): creates an AudioClip backed directly by a subsound inside an FMOD .bank
        // RIFF/FSB5 file (zero WAV transcode).
        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern AudioClip CreateFsb5Clip(string bankPath, int subsoundIndex, bool stream);
    }

    public static class Runtime
    {
        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern string Target();
    }
}

namespace RubFmod
{
    [Serializable] public class FmodData
    {
        public string[] banks;
        public FmodEventData[] events;
        public FmodSnapshotData[] snapshots;
        public FmodBusData[] buses;
        public FmodVcaData[] vcas;
        public FmodParameterData[] parameters;
        public FmodInstrumentData[] instruments;
        public FmodClipData[] clips;
    }

    [Serializable] public class FmodClipData
    {
        public string path;
        public string bank;
        public string bankFile;
        public int subsound;
        public string name;
        public int samples;
        public int rate;
        public int channels;
        public bool stream;
    }

    [Serializable] public class FmodBusData { public string path; public int[] guid; public int parent; public float volume; }

    [Serializable] public class FmodVcaData { public string path; public int[] guid; public float volume; public int[] buses; }

    [Serializable] public class FmodParameterData
    {
        public string name;
        public int[] guid;
        public float minimum;
        public float maximum;
        public float defaultValue;
        public bool global;
        public bool discrete;
        public bool labeled;
        public bool distance;
        public string[] labels;
    }

    [Serializable] public class FmodSnapshotData
    {
        public string path;
        public int priority;
        public float intensity;
        public int[] buses;
        public int[] properties;
        public float[] values;
    }

    [Serializable] public class FmodInstrumentData
    {
        public int kind; // 0 single, 1 multi, 2 scatterer, 3 event, 4 snapshot, 5 command
        public int clip;
        public int[] children;
        public float[] weights;
        public bool shuffle;
        public int loopCount;
        public float volume;
        public float pitch;
        public float volumeRandom;
        public float pitchRandom;
        public float startOffset;
        public float startOffsetRandom;
        public int trim;
        public float attack;
        public float release;
        public float probability;
        public float delayMin;
        public float delayMax;
        public int maxVoices;
        public int @event;
        public int snapshot;
        public float intensity;
        public float intervalMin;
        public float intervalMax;
        public float spawnRate;
        public int spawnCount;
    }

    [Serializable] public class FmodPlacementData
    {
        public int instrument;
        public int start;
        public int length;
        public bool async;
        public bool sheet;
        public float volume;
        public int[] automation;
        public int[] parameters;
        public float[] minimum;
        public float[] maximum;
    }

    [Serializable] public class FmodMarkerData { public string name; public int position; }

    [Serializable] public class FmodTransitionData
    {
        public int start;
        public int end;
        public int destination;
        public int[] parameters;
        public float[] minimum;
        public float[] maximum;
        public bool stopping;
        public int quantization;
        public int quantizationCount;
        public float chance;
        public int fadeOut;
        public int fadeIn;
    }

    [Serializable] public class FmodTempoData { public int position; public float bpm; public int upper; public int lower; }

    [Serializable] public class FmodAutomationData { public int property; public int parameter; public float[] x; public float[] y; public bool[] step; }

    [Serializable] public class FmodEventData
    {
        public string path;
        public int[] guid;
        public int[] banks;
        public int bus;
        public float volume;
        public float pitch;
        public float volumeRandom;
        public float pitchRandom;
        public float attack;
        public float release;
        public bool is3D;
        public int rolloff;
        public float minDistance;
        public float maxDistance;
        public int maxInstances;
        public float cooldown;
        public int priority;
        public bool oneshot;
        public int length;
        public int snapshot;
        public int[] parameters;
        public FmodPlacementData[] placements;
        public FmodMarkerData[] markers;
        public FmodTransitionData[] transitions;
        public FmodTempoData[] tempos;
        public FmodAutomationData[] automation;
    }

    sealed class FmodBus
    {
        internal FmodBusData Data;
        internal int Index;
        internal FmodBus Parent;
        internal float Fader = 1f;
        internal float Vca = 1f;
        internal bool Paused, Muted;
        internal float SnapshotDb;
        internal float Gain;
        internal bool ChainPaused;
    }

    sealed class FmodEvent
    {
        internal FmodEventData Data;
        internal int Index;
        internal FmodBus Bus;
        internal float Gain;
        internal bool HasStopping;
        internal bool Streams;
        internal int SampleRefs;
        internal int[] Clips;
        internal float LastStart = -1e9f;
        internal readonly List<FmodInstance> Playing = new List<FmodInstance>();
    }

    sealed class FmodVoice
    {
        internal AudioSource Source;
        internal FmodInstance Owner;
        internal int Placement;
        internal bool Stream;
        internal bool Sync;
        internal double StartDsp, EndDsp;
        internal double FadeInEnd, FadeOutStart, FadeOutEnd;
        internal float Db;
        internal float Pitch;
        internal float Attack;
        internal float Volume, Pan, Ratio;
        internal int Clip;
    }

    sealed class FmodSnapshotUse
    {
        internal FmodSnapshotData Data;
        internal float Intensity;
    }

    static class FmodRuntime
    {
        internal const double Lookahead = 0.12;
        internal const double StreamLookahead = 0.5;
        const float PanWidth = 0.75f;

        internal static bool IsVita { get { return isVita; } }
        internal static int MaxVoices { get { return isVita ? 28 : 32; } }
        internal static int MaxStreams { get { return isVita ? 6 : 12; } }

        internal static FmodData Data;
        internal static FmodEvent[] Events = new FmodEvent[0];
        internal static FmodBus[] Buses = new FmodBus[0];
        internal static float[] Globals = new float[0];
        internal static float[] VcaVolumes = new float[0];
        static AudioClip[] clips = new AudioClip[0];
        static readonly List<FmodInstance> updating = new List<FmodInstance>();
        static readonly List<FmodVoice> freeVoices = new List<FmodVoice>(), usedVoices = new List<FmodVoice>();
        internal static readonly List<FmodSnapshotUse> Snapshots = new List<FmodSnapshotUse>();
        static readonly Dictionary<FmodInstrumentData, int> sequence = new Dictionary<FmodInstrumentData, int>();
        static readonly Dictionary<FmodInstrumentData, int> lastPick = new Dictionary<FmodInstrumentData, int>();
        internal static readonly System.Random Rng = new System.Random();
        internal static Vector3 ListenerPosition;
        internal static bool ListenerSet;
        static int streams;
        static GameObject host;
        static AudioListener ownListener;
        static int lastUpdateFrame = -1;
        static bool isVita;
        internal static bool Quitting;

        static bool DetectVita()
        {
            try { return string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase); }
            catch { return false; }
        }

        static string LoadEventsJsonText()
        {
            string streamingPath = System.IO.Path.Combine(Application.streamingAssetsPath, "FmodData/events.json");
            if (File.Exists(streamingPath))
                return File.ReadAllText(streamingPath);
            string altPath = System.IO.Path.Combine(Application.streamingAssetsPath, "events.json");
            if (File.Exists(altPath))
                return File.ReadAllText(altPath);
            TextAsset asset = Resources.Load<TextAsset>("FmodData/events");
            if (asset != null)
            {
                string text = asset.text;
                Resources.UnloadAsset(asset);
                return text;
            }
            return null;
        }

        internal static bool Initialize()
        {
            if (Data != null) return Data.events.Length > 0;
            isVita = DetectVita();
            string json = LoadEventsJsonText();
            Data = !string.IsNullOrEmpty(json) ? JsonUtility.FromJson<FmodData>(json) : new FmodData();
            if (Data == null || Data.events == null)
            {
                Debug.Log("RUB_FMOD no event data (FmodData/events.json): playing silently");
                Data = new FmodData
                {
                    banks = new string[0], events = new FmodEventData[0], snapshots = new FmodSnapshotData[0],
                    buses = new FmodBusData[0], vcas = new FmodVcaData[0], parameters = new FmodParameterData[0],
                    instruments = new FmodInstrumentData[0], clips = new FmodClipData[0],
                };
            }
            clips = new AudioClip[Data.clips.Length];
            Buses = new FmodBus[Data.buses.Length];
            for (int i = 0; i < Buses.Length; i++)
            {
                var bus = new FmodBus { Data = Data.buses[i], Index = i };
                if (bus.Data.parent >= 0 && bus.Data.parent < i) bus.Parent = Buses[bus.Data.parent];
                Buses[i] = bus;
            }
            VcaVolumes = new float[Data.vcas.Length];
            for (int i = 0; i < VcaVolumes.Length; i++) VcaVolumes[i] = 1f;
            Globals = new float[Data.parameters.Length];
            for (int i = 0; i < Globals.Length; i++) Globals[i] = Data.parameters[i].defaultValue;
            Events = new FmodEvent[Data.events.Length];
            for (int i = 0; i < Events.Length; i++) Events[i] = MakeEvent(Data.events[i], i);
            Application.quitting += () => Quitting = true;
            SceneManager.sceneUnloaded += scene => SweepClips();
            SceneManager.sceneLoaded += (scene, mode) => KeepOneListener();
            BuildPool();
            UpdateBuses();
            Debug.Log("RUB_FMOD " + Data.events.Length + " events, " + Data.snapshots.Length + " snapshots, " +
                      Data.clips.Length + " clips, " + MaxVoices + " voices (zero-transcode FSB5)");
            return Data.events.Length > 0;
        }

        static FmodEvent MakeEvent(FmodEventData data, int index)
        {
            if (data.parameters == null) data.parameters = new int[0];
            if (data.placements == null) data.placements = new FmodPlacementData[0];
            if (data.markers == null) data.markers = new FmodMarkerData[0];
            if (data.transitions == null) data.transitions = new FmodTransitionData[0];
            if (data.tempos == null) data.tempos = new FmodTempoData[0];
            if (data.automation == null) data.automation = new FmodAutomationData[0];
            var ev = new FmodEvent { Data = data, Index = index, Gain = Decibels(data.volume) };
            ev.Bus = data.bus >= 0 && data.bus < Buses.Length ? Buses[data.bus] : null;
            foreach (FmodTransitionData t in data.transitions) ev.HasStopping |= t.stopping;
            return ev;
        }

        static void BuildPool()
        {
            host = new GameObject("RubFmod");
            UnityEngine.Object.DontDestroyOnLoad(host);
            ownListener = host.AddComponent<AudioListener>();
            host.AddComponent<FmodHost>();
            for (int i = 0; i < MaxVoices; i++)
            {
                var voiceObject = new GameObject("Voice");
                voiceObject.transform.SetParent(host.transform, false);
                var source = voiceObject.AddComponent<AudioSource>();
                source.playOnAwake = false;
                source.spatialBlend = 0f;
                source.dopplerLevel = 0f;
                freeVoices.Add(new FmodVoice { Source = source });
            }
            KeepOneListener();
        }

        static void KeepOneListener()
        {
            if (ownListener == null) return;
            foreach (AudioListener listener in UnityEngine.Object.FindObjectsByType<AudioListener>(FindObjectsSortMode.None))
                if (listener != ownListener) listener.enabled = false;
        }

        internal static void PoolLost()
        {
            for (int i = usedVoices.Count - 1; i >= 0; i--)
                if (usedVoices[i].Owner != null) usedVoices[i].Owner.Lose(usedVoices[i]);
            usedVoices.Clear();
            freeVoices.Clear();
            streams = 0;
            host = null;
            if (!Quitting) Debug.Log("RUB_FMOD voice pool destroyed: will recreate on next sound");
        }

        internal static float Decibels(float db) { return db <= -80f ? 0f : Mathf.Pow(10f, db / 20f); }

        // ------------------------------------------------------------ clips (zero-transcode FSB5)

        internal static int[] EventClips(FmodEvent ev)
        {
            if (ev.Clips != null) return ev.Clips;
            var found = new List<int>();
            var seen = new HashSet<int>();
            CollectClips(ev, found, seen, 0);
            ev.Clips = found.ToArray();
            foreach (int c in ev.Clips) ev.Streams |= Data.clips[c].stream;
            return ev.Clips;
        }

        static void CollectClips(FmodEvent ev, List<int> found, HashSet<int> seen, int depth)
        {
            if (depth > 4) return;
            foreach (FmodPlacementData placement in ev.Data.placements)
                CollectInstrument(Data.instruments[placement.instrument], found, seen, depth);
        }

        static void CollectInstrument(FmodInstrumentData instrument, List<int> found, HashSet<int> seen, int depth)
        {
            if (instrument.clip >= 0 && seen.Add(instrument.clip)) found.Add(instrument.clip);
            if (instrument.children != null)
                foreach (int child in instrument.children) CollectInstrument(Data.instruments[child], found, seen, depth);
            if (instrument.kind == 3 && instrument.@event >= 0) CollectClips(Events[instrument.@event], found, seen, depth + 1);
        }

        internal static void LoadClips(FmodEvent ev)
        {
            foreach (int c in EventClips(ev)) Clip(c);
        }

        internal static AudioClip Clip(int index)
        {
            if (clips[index] == null)
            {
                FmodClipData meta = Data.clips[index];
                string fileName = !string.IsNullOrEmpty(meta.bankFile) ? meta.bankFile : (meta.bank + ".bank");
                string bankPath = System.IO.Path.Combine(Application.streamingAssetsPath, fileName);
                try
                {
                    clips[index] = Radical.Audio.CreateFsb5Clip(bankPath, meta.subsound, meta.stream);
                }
                catch (Exception e)
                {
                    Debug.LogWarning("RUB_FMOD CreateFsb5Clip failed for " + fileName + "#" + meta.subsound + ": " + e.Message);
                    return null;
                }
                if (clips[index] == null)
                    Debug.LogWarning("RUB_FMOD CreateFsb5Clip returned null for " + fileName + "#" + meta.subsound);
            }
            return clips[index];
        }

        internal static bool ClipsLoaded(FmodEvent ev)
        {
            foreach (int c in EventClips(ev))
                if (clips[c] == null || clips[c].loadState == AudioDataLoadState.Loading) return false;
            return true;
        }

        static void SweepClips()
        {
            if (Data == null || Quitting) return;
            var needed = new bool[clips.Length];
            foreach (FmodEvent ev in Events)
            {
                if (ev.SampleRefs <= 0 && ev.Playing.Count == 0) continue;
                foreach (int c in EventClips(ev)) needed[c] = true;
            }
            foreach (FmodInstance instance in FmodNative.LiveInstances())
                foreach (int c in EventClips(instance.Event)) needed[c] = true;
            for (int i = 0; i < clips.Length; i++)
            {
                if (clips[i] == null || needed[i]) continue;
                UnityEngine.Object.Destroy(clips[i]);
                clips[i] = null;
            }
        }

        internal static int Pick(FmodInstrumentData instrument)
        {
            int count = instrument.children.Length;
            int index;
            if (!instrument.shuffle)
            {
                sequence.TryGetValue(instrument, out index);
                sequence[instrument] = (index + 1) % count;
            }
            else
            {
                int last;
                if (!lastPick.TryGetValue(instrument, out last)) last = -1;
                index = Weighted(instrument, last);
                lastPick[instrument] = index;
            }
            return instrument.children[index];
        }

        static int Weighted(FmodInstrumentData instrument, int exclude)
        {
            int count = instrument.children.Length;
            float total = 0f;
            for (int i = 0; i < count; i++)
                if (i != exclude || count == 1) total += Weight(instrument, i);
            double roll = Rng.NextDouble() * total;
            for (int i = 0; i < count; i++)
            {
                if (i == exclude && count > 1) continue;
                roll -= Weight(instrument, i);
                if (roll <= 0) return i;
            }
            return count - 1;
        }

        static float Weight(FmodInstrumentData instrument, int i)
        {
            return instrument.weights != null && i < instrument.weights.Length && instrument.weights[i] > 0f ? instrument.weights[i] : 1f;
        }

        // ------------------------------------------------------------ instances and voices

        internal static void Track(FmodInstance instance)
        {
            if (!updating.Contains(instance)) updating.Add(instance);
        }

        internal static void Untrack(FmodInstance instance) { updating.Remove(instance); }

        internal static FmodVoice Allocate(bool stream, float gain)
        {
            if (Quitting) return null;
            if (host == null) BuildPool();
            FmodVoice voice = null;
            if (!(stream && streams >= MaxStreams) && freeVoices.Count > 0)
            {
                voice = freeVoices[freeVoices.Count - 1];
                freeVoices.RemoveAt(freeVoices.Count - 1);
            }
            else
            {
                FmodVoice quietest = null;
                for (int i = 0; i < usedVoices.Count; i++)
                {
                    FmodVoice candidate = usedVoices[i];
                    if (stream && streams >= MaxStreams && !candidate.Stream) continue;
                    if (quietest == null || candidate.Volume < quietest.Volume) quietest = candidate;
                }
                if (quietest == null || quietest.Volume >= gain) return null;
                quietest.Owner.Lose(quietest);
                Free(quietest);
                freeVoices.Remove(quietest);
                voice = quietest;
            }
            usedVoices.Add(voice);
            if (stream) streams++;
            return voice;
        }

        internal static void Free(FmodVoice voice)
        {
            if (!usedVoices.Remove(voice)) return;
            if (voice.Source != null) voice.Source.Stop();
            if (voice.Stream) streams--;
            voice.Owner = null;
            freeVoices.Add(voice);
        }

        // ------------------------------------------------------------ mixer

        static readonly List<FmodSnapshotUse> sortedSnapshots = new List<FmodSnapshotUse>();

        internal static void UpdateBuses()
        {
            for (int i = 0; i < Buses.Length; i++)
            {
                Buses[i].SnapshotDb = Buses[i].Data.volume;
                Buses[i].Vca = 1f;
            }
            sortedSnapshots.Clear();
            for (int s = 0; s < Snapshots.Count; s++)
            {
                FmodSnapshotUse use = Snapshots[s];
                int at = sortedSnapshots.Count;
                while (at > 0 && sortedSnapshots[at - 1].Data.priority > use.Data.priority) at--;
                sortedSnapshots.Insert(at, use);
            }
            for (int s = 0; s < sortedSnapshots.Count; s++)
            {
                FmodSnapshotUse use = sortedSnapshots[s];
                float t = Mathf.Clamp01(use.Intensity);
                for (int i = 0; i < use.Data.buses.Length; i++)
                {
                    if (use.Data.properties[i] != 0) continue;
                    FmodBus bus = Buses[use.Data.buses[i]];
                    bus.SnapshotDb += (use.Data.values[i] - bus.SnapshotDb) * t;
                }
            }
            for (int v = 0; v < Data.vcas.Length; v++)
            {
                float gain = VcaVolumes[v] * Decibels(Data.vcas[v].volume);
                foreach (int b in Data.vcas[v].buses) Buses[b].Vca *= gain;
            }
            for (int i = 0; i < Buses.Length; i++)
            {
                FmodBus bus = Buses[i];
                float own = bus.Muted ? 0f : Decibels(bus.SnapshotDb) * bus.Fader * bus.Vca;
                bus.Gain = (bus.Parent != null ? bus.Parent.Gain : 1f) * own;
                bus.ChainPaused = bus.Paused || (bus.Parent != null && bus.Parent.ChainPaused);
            }
        }

        internal static bool BusContains(FmodBus outer, FmodBus bus)
        {
            for (FmodBus b = bus; b != null; b = b.Parent)
                if (b == outer) return true;
            return false;
        }

        internal static float Spatialize(float min, float max, int rolloff, Vector3 position, out float pan, out float distance)
        {
            pan = 0f;
            Vector3 listener = ListenerPosition;
            if (!ListenerSet)
            {
                Camera camera = Camera.main;
                if (camera == null)
                {
                    distance = 0f;
                    return 1f;
                }
                listener = camera.transform.position;
            }
            Vector3 offset = position - listener;
            offset.z = 0f;
            distance = offset.magnitude;
            min = Mathf.Max(0.0001f, min);
            max = Mathf.Max(min, max);
            pan = Mathf.Clamp(offset.x / Mathf.Max(distance, min), -1f, 1f) * PanWidth;
            if (distance <= min) return 1f;
            if (distance >= max && rolloff != 2) return 0f;
            float linear = 1f - (distance - min) / (max - min);
            switch (rolloff)
            {
                case 1:
                case 4: return linear;
                case 2: return min / Mathf.Min(distance, max);
                case 3: return Mathf.Min(min / distance, linear * linear);
                case 0:
                default: return linear * linear;
            }
        }

        // ------------------------------------------------------------ frame update

        internal static void Update()
        {
            if (Data == null || Quitting || lastUpdateFrame == Time.frameCount) return;
            lastUpdateFrame = Time.frameCount;
            UpdateBuses();
            double now = AudioSettings.dspTime;
            for (int i = updating.Count - 1; i >= 0; i--)
            {
                if (i >= updating.Count) continue;
                FmodInstance instance = updating[i];
                if (instance.Update(now)) continue;
                updating.Remove(instance);
                if (instance.Released) FmodNative.Recycle(instance);
            }
        }
    }

    sealed class FmodHost : MonoBehaviour
    {
        void LateUpdate() { FmodRuntime.Update(); }

        void OnDestroy() { FmodRuntime.PoolLost(); }
    }
}
