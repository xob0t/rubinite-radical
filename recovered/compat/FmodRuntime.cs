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

        // Generic audio bus routing & dynamics icalls (busId 1..63; 0 = direct to master).
        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern void SetBus(int busId, int parentBusId, float gain, float postGain);

        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern void ClearBusEffects(int busId, bool resetState);

        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern void AddBusCompressor(
            int busId, float thresholdDb, float ratio, float attackMs, float releaseMs,
            float makeupDb, bool linked, bool useSidechain, int sidechainBusId);

        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern void AddBusLimiter(
            int busId, float releaseMs, float ceilingDb, float maximizerGainDb, bool linked);

        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern void SetSourceBus(AudioSource source, int busId, float inputScale);
    }

    public static class Runtime
    {
        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern string Target();
    }
}

namespace RubFmod
{
    sealed class FmodBus
    {
        internal FmodBusData Data;
        internal int Index;
        internal FmodBus Parent;
        internal float Fader = 1f;
        internal float Vca = 1f;
        internal bool Paused, Muted;
        internal float SnapshotDb;
        internal float OwnGain = 1f;
        internal float Gain;
        internal bool ChainPaused;
        internal int MixerBusId;
        internal FmodBus EffectiveMixerBus;
        internal FmodBus ParentNativeBus;
        internal float GainBelowNativeBus = 1f;
        internal float GainToParentNative = 1f;
        internal float LastNativeGain = -1f;
        internal float LastNativePostGain = -1f;
    }

    sealed class FmodEvent
    {
        internal FmodEventData Data;
        internal int Index;
        internal FmodBus Bus;
        internal float Gain;
        internal bool HasStopping;
        internal bool HasActiveDynamics;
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
        internal int TrackDynamics = -1;
        internal int BusId;
        internal float BusInputScale = 1f;
        internal bool Stream;
        internal bool Sync;
        internal double StartDsp, EndDsp;
        internal double FadeInEnd, FadeOutStart, FadeOutEnd;
        internal float Db;
        internal float Pitch;
        internal float Attack;
        internal float Volume, AudibleVolume, Pan, Ratio;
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
        // Rubinite's FMOD mix is mastered 10-20 dB below typical console loudness (-26..-35 dBFS RMS at 100%
        // sliders, -35..-47 dBFS at default 50%/50% sliders). On Vita, applying +10 dB makeup gain via
        // AudioListener.volume brings max-slider loudness up to typical handheld levels while PC stays at
        // 1.0x for FMOD parity (overrideable on either target via RUBINITE_FMOD_GAIN). Dividing per-voice
        // AudioSource.volume by VoiceHeadroom (sized from events.json's largest positive placement gain) and
        // compensating in AudioListener.volume keeps positive-dB SFX unclamped below Unity's [0, 1] voice cap.
        internal const float DefaultMakeupGain = 3.1622777f; // +10 dB (Vita default)
        internal static float VoiceHeadroom = 1f;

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
        internal static bool BusesDirty = true;
        internal static Action OnTick;
        static bool isVita;
        static bool busDspAvailable;
        static bool dynamicBusPoolExhaustedLogged;
        const int MaxNativeBusId = 63;
        static readonly Stack<int> freeDynamicBuses = new Stack<int>();
        internal static bool BusDspAvailable { get { return busDspAvailable; } }
        internal static bool Quitting;

        static bool DetectBusDsp()
        {
            try { Radical.Audio.ClearBusEffects(0, false); return true; }
            catch { return false; }
        }

        internal static bool HasActiveDynamics(FmodDynamicsData[] dynamics)
        {
            if (dynamics == null) return false;
            for (int i = 0; i < dynamics.Length; i++)
                if (dynamics[i] != null && !dynamics[i].bypass) return true;
            return false;
        }

        static void ApplyDynamicsToBus(int busId, FmodDynamicsData[] dynamics)
        {
            if (!busDspAvailable || busId <= 0 || dynamics == null) return;
            for (int i = 0; i < dynamics.Length; i++)
            {
                FmodDynamicsData d = dynamics[i];
                if (d == null || d.bypass) continue;
                if (d.kind == 0)
                {
                    int scBus = 0;
                    if (d.useSidechain && d.sidechainBus >= 0 && d.sidechainBus < Buses.Length)
                        scBus = Buses[d.sidechainBus].MixerBusId;
                    Radical.Audio.AddBusCompressor(
                        busId, d.threshold, d.ratio, d.attack, d.release, d.makeup, d.linked, d.useSidechain, scBus);
                }
                else if (d.kind == 1)
                {
                    Radical.Audio.AddBusLimiter(busId, d.release, d.ceiling, d.makeup, d.linked);
                }
            }
        }

        static void ConfigureMixerBuses()
        {
            freeDynamicBuses.Clear();
            dynamicBusPoolExhaustedLogged = false;
            busDspAvailable = DetectBusDsp();
            if (!busDspAvailable) return;
            int nextId = 1;
            for (int i = 0; i < Buses.Length; i++)
            {
                FmodBus b = Buses[i];
                bool needsNative = HasActiveDynamics(b.Data.dynamics) || b.Data.sidechainSender || Math.Abs(b.Data.dryGainDb) > 1e-4f;
                if (needsNative && nextId <= MaxNativeBusId) b.MixerBusId = nextId++;
                if (b.Parent != null)
                {
                    b.ParentNativeBus = b.Parent.EffectiveMixerBus;
                    b.EffectiveMixerBus = b.MixerBusId > 0 ? b : b.Parent.EffectiveMixerBus;
                }
                else
                {
                    b.ParentNativeBus = null;
                    b.EffectiveMixerBus = b.MixerBusId > 0 ? b : null;
                }
            }
            for (int id = MaxNativeBusId; id >= nextId; id--) freeDynamicBuses.Push(id);
            for (int i = 0; i < Buses.Length; i++)
            {
                FmodBus b = Buses[i];
                if (b.MixerBusId <= 0) continue;
                Radical.Audio.ClearBusEffects(b.MixerBusId, true);
                ApplyDynamicsToBus(b.MixerBusId, b.Data.dynamics);
            }
        }

        internal static int AcquireDynamicBus(int parentBusId, float gain, float postGain, FmodDynamicsData[] dynamics)
        {
            if (!busDspAvailable) return 0;
            if (freeDynamicBuses.Count == 0)
            {
                if (!dynamicBusPoolExhaustedLogged)
                {
                    dynamicBusPoolExhaustedLogged = true;
                    Debug.LogWarning("[FmodRuntime] dynamic bus pool exhausted; falling back to shared mixer bus");
                }
                return 0;
            }
            int id = freeDynamicBuses.Pop();
            Radical.Audio.ClearBusEffects(id, true);
            Radical.Audio.SetBus(id, parentBusId, gain, postGain);
            ApplyDynamicsToBus(id, dynamics);
            return id;
        }

        internal static void UpdateDynamicBus(int busId, int parentBusId, float gain, float postGain)
        {
            if (!busDspAvailable || busId <= 0) return;
            Radical.Audio.SetBus(busId, parentBusId, gain, postGain);
        }

        internal static void ReleaseDynamicBus(int busId)
        {
            if (!busDspAvailable || busId <= 0) return;
            Radical.Audio.ClearBusEffects(busId, true);
            Radical.Audio.SetBus(busId, 0, 1f, 0f);
            freeDynamicBuses.Push(busId);
        }

        internal static void RouteVoice(FmodVoice voice, int busId, float inputScale)
        {
            if (!busDspAvailable || voice == null || voice.Source == null) return;
            if (voice.BusId == busId && Math.Abs(voice.BusInputScale - inputScale) <= 1e-4f) return;
            voice.BusId = busId;
            voice.BusInputScale = inputScale;
            Radical.Audio.SetSourceBus(voice.Source, busId, inputScale);
        }

        static bool DetectVita()
        {
            try { return string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase); }
            catch { return false; }
        }

        static string LoadEventsJsonText()
        {
            string envPath = Environment.GetEnvironmentVariable("RUBINITE_FMOD_EVENTS");
            if (!string.IsNullOrEmpty(envPath) && File.Exists(envPath))
                return File.ReadAllText(envPath);
            string streamingPath = System.IO.Path.Combine(Application.streamingAssetsPath, "FmodData/events.json");
            if (File.Exists(streamingPath))
                return File.ReadAllText(streamingPath);
            string altPath = System.IO.Path.Combine(Application.streamingAssetsPath, "events.json");
            if (File.Exists(altPath))
                return File.ReadAllText(altPath);
            string dataPath = System.IO.Path.Combine(Application.dataPath, "FmodData/events.json");
            if (File.Exists(dataPath))
                return File.ReadAllText(dataPath);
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
            FmodData parsed;
            if (!string.IsNullOrEmpty(json))
            {
                parsed = FmodJson.Deserialize(json);
            }
            else
            {
                Debug.Log("RUB_FMOD no event data (FmodData/events.json): playing silently");
                parsed = FmodJson.EmptyData();
            }
            parsed = FmodJson.Normalize(parsed);
            AudioClip[] newClips = new AudioClip[parsed.clips.Length];
            FmodBus[] newBuses = new FmodBus[parsed.buses.Length];
            for (int i = 0; i < newBuses.Length; i++)
            {
                var bus = new FmodBus { Data = parsed.buses[i], Index = i };
                if (bus.Data.parent >= 0 && bus.Data.parent < i) bus.Parent = newBuses[bus.Data.parent];
                newBuses[i] = bus;
            }
            float[] newVcaVolumes = new float[parsed.vcas.Length];
            for (int i = 0; i < newVcaVolumes.Length; i++) newVcaVolumes[i] = 1f;
            float[] newGlobals = new float[parsed.parameters.Length];
            for (int i = 0; i < newGlobals.Length; i++) newGlobals[i] = parsed.parameters[i].defaultValue;
            Data = parsed;
            clips = newClips;
            Buses = newBuses;
            VcaVolumes = newVcaVolumes;
            Globals = newGlobals;
            Events = new FmodEvent[Data.events.Length];
            for (int i = 0; i < Events.Length; i++) Events[i] = MakeEvent(Data.events[i], i);
            Application.quitting += () => Quitting = true;
            SceneManager.sceneUnloaded += scene => SweepClips();
            SceneManager.sceneLoaded += (scene, mode) => KeepOneListener();
            BuildPool();
            ConfigureOutputGain();
            ConfigureMixerBuses();
            UpdateBuses();
            Debug.Log("RUB_FMOD " + Data.events.Length + " events, " + Data.snapshots.Length + " snapshots, " +
                      Data.clips.Length + " clips, " + MaxVoices + " voices (zero-transcode FSB5, gain " +
                      (AudioListener.volume / VoiceHeadroom).ToString("F2", System.Globalization.CultureInfo.InvariantCulture) +
                      "x, headroom " + VoiceHeadroom.ToString("F1", System.Globalization.CultureInfo.InvariantCulture) + "x)");
            return Data.events.Length > 0;
        }

        static float ComputeVoiceHeadroom(FmodData data)
        {
            if (data == null || data.events == null || data.instruments == null) return 1f;
            float maxDb = 0f;
            for (int e = 0; e < data.events.Length; e++)
            {
                FmodEventData ev = data.events[e];
                if (ev == null || ev.placements == null) continue;
                for (int p = 0; p < ev.placements.Length; p++)
                {
                    FmodPlacementData pl = ev.placements[p];
                    if (pl == null || pl.instrument < 0 || pl.instrument >= data.instruments.Length) continue;
                    FmodInstrumentData inst = data.instruments[pl.instrument];
                    if (inst == null) continue;
                    float leafDb = 0f;
                    if (inst.children != null)
                    {
                        for (int c = 0; c < inst.children.Length; c++)
                        {
                            int ci = inst.children[c];
                            if (ci >= 0 && ci < data.instruments.Length && data.instruments[ci] != null && data.instruments[ci].volume > leafDb)
                                leafDb = data.instruments[ci].volume;
                        }
                    }
                    float autoDb = 0f;
                    if (pl.automation != null && ev.automation != null)
                    {
                        for (int a = 0; a < pl.automation.Length; a++)
                        {
                            int ai = pl.automation[a];
                            if (ai < 0 || ai >= ev.automation.Length) continue;
                            FmodAutomationData curve = ev.automation[ai];
                            if (curve == null || curve.property != 0 || curve.y == null) continue;
                            float curveMax = 0f;
                            for (int y = 0; y < curve.y.Length; y++)
                                if (curve.y[y] > curveMax) curveMax = curve.y[y];
                            autoDb += curveMax;
                        }
                    }
                    float db = ev.volume + pl.volume + inst.volume + leafDb + autoDb;
                    if (db > maxDb) maxDb = db;
                }
            }
            if (maxDb <= 0f) return 1f;
            return Mathf.Min(32f, Mathf.Ceil(Decibels(Mathf.Min(maxDb, 24f))));
        }

        static void ConfigureOutputGain()
        {
            float makeup = isVita ? DefaultMakeupGain : 1f;
            string envGain = Environment.GetEnvironmentVariable("RUBINITE_FMOD_GAIN");
            if (!string.IsNullOrEmpty(envGain))
            {
                float parsed;
                if (float.TryParse(envGain, System.Globalization.NumberStyles.Float,
                                   System.Globalization.CultureInfo.InvariantCulture, out parsed) && parsed >= 0f)
                    makeup = parsed;
            }
            if (makeup <= 0f)
            {
                AudioListener.volume = 0f;
                VoiceHeadroom = 1f;
                return;
            }
            float headroom = ComputeVoiceHeadroom(Data);
            float target = makeup * headroom;
            AudioListener.volume = target;
            // Only divide per-voice gains when the host implements AudioListener.volume (older builds stub it
            // and read back 0 or 1, which would attenuate voices by -14 dB).
            if (Mathf.Abs(AudioListener.volume - target) < 0.01f)
            {
                VoiceHeadroom = headroom;
            }
            else
            {
                VoiceHeadroom = 1f;
                AudioListener.volume = 1f;
            }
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
            ev.HasActiveDynamics = HasActiveDynamics(data.dynamics);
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
                    if (quietest == null || candidate.AudibleVolume < quietest.AudibleVolume) quietest = candidate;
                }
                if (quietest == null || quietest.AudibleVolume >= gain) return null;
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
            RouteVoice(voice, 0, 1f);
            voice.TrackDynamics = -1;
            if (voice.Stream) streams--;
            voice.Owner = null;
            freeVoices.Add(voice);
        }

        // ------------------------------------------------------------ mixer

        static readonly List<FmodSnapshotUse> sortedSnapshots = new List<FmodSnapshotUse>();

        internal static void UpdateBuses()
        {
            BusesDirty = false;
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
                float dryPost = Math.Abs(bus.Data.dryGainDb) > 1e-4f ? Decibels(bus.Data.dryGainDb) : 1f;
                bus.OwnGain = own;
                bus.Gain = (bus.Parent != null ? bus.Parent.Gain : 1f) * own * dryPost;
                bus.ChainPaused = bus.Paused || (bus.Parent != null && bus.Parent.ChainPaused);
                if (bus.MixerBusId > 0)
                {
                    bus.GainBelowNativeBus = 1f;
                    bus.GainToParentNative = dryPost * (bus.Parent != null
                        ? (bus.ParentNativeBus != null ? bus.Parent.GainBelowNativeBus : bus.Parent.Gain)
                        : 1f);
                    if (busDspAvailable)
                    {
                        float postGain = bus.ParentNativeBus != null
                            ? bus.GainToParentNative
                            : (VoiceHeadroom > 0f ? bus.GainToParentNative / VoiceHeadroom : 0f);
                        if (Math.Abs(own - bus.LastNativeGain) > 1e-4f || Math.Abs(postGain - bus.LastNativePostGain) > 1e-4f)
                        {
                            bus.LastNativeGain = own;
                            bus.LastNativePostGain = postGain;
                            Radical.Audio.SetBus(bus.MixerBusId, bus.ParentNativeBus != null ? bus.ParentNativeBus.MixerBusId : 0, own, postGain);
                        }
                    }
                }
                else
                {
                    bus.GainBelowNativeBus = bus.Parent != null && bus.Parent.EffectiveMixerBus != null
                        ? bus.Parent.GainBelowNativeBus * own
                        : (bus.Parent != null ? bus.Parent.Gain * own : own);
                }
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
            if (!RubCompat.VitaHotScriptCuts.s_Fmod || BusesDirty || Snapshots.Count > 0)
                UpdateBuses();
            if (OnTick != null) OnTick();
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

        internal static void LateTick()
        {
            if (Data == null || Quitting) return;
            if (lastUpdateFrame != Time.frameCount)
            {
                Update();
                return;
            }
            if (!RubCompat.VitaHotScriptCuts.s_Fmod || BusesDirty || Snapshots.Count > 0)
                UpdateBuses();
            if (OnTick != null) OnTick();
            double now = AudioSettings.dspTime;
            for (int i = updating.Count - 1; i >= 0; i--)
            {
                if (i >= updating.Count) continue;
                FmodInstance instance = updating[i];
                if (!instance.PendingStart) continue;
                if (instance.Update(now)) continue;
                updating.Remove(instance);
                if (instance.Released) FmodNative.Recycle(instance);
            }
        }
    }

    [DefaultExecutionOrder(30000)]
    sealed class FmodHost : MonoBehaviour
    {
        void LateUpdate() { FmodRuntime.LateTick(); }

        void OnDestroy() { FmodRuntime.PoolLost(); }
    }
}
