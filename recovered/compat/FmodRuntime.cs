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

        // FMOD's SFX Reverb on a bus: its 13 parameters in FMOD's order and units.
        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern void AddBusReverb(
            int busId, float decayMs, float earlyDelayMs, float lateDelayMs, float hfReferenceHz, float hfDecayRatio,
            float diffusion, float density, float lowShelfHz, float lowShelfGainDb, float highCutHz, float earlyLateMix,
            float wetDb, float dryDb);

        // The bus's signal after its effects, times gain, into the target bus too (0 turns it off). False when a new
        // send is refused (the bus has no send slot left, or it would close a cycle).
        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern bool SetBusSend(int busId, int targetBusId, float gain);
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
        // Reverbs and sends (events.json's "reverbs" and "sends"): their current values with the snapshots applied,
        // and what the mixer last got.
        internal float[] Reverb = new float[0], ReverbApplied = new float[0];
        internal float[] SendDb = new float[0];
        internal float[] SendApplied = new float[0];
        internal bool SendTarget;    // some bus sends to it (a reverb return)
        internal bool EffectsLive;   // its effect chain is on the mixer bus (a return's only once a send reaches it)
        internal bool FaderAfterEffects;  // FMOD puts effects or sends before its fader: its gain goes after them
        internal bool IsMusic;
        internal bool IsEnvironment;
        internal bool IsPlayerFeedback;
    }

    sealed class FmodEvent
    {
        internal FmodEventData Data;
        internal int Index;
        internal FmodBus Bus;
        internal bool IsMusic;
        internal bool IsEnvironment;
        internal bool IsPlayerFeedback;
        internal float Gain;
        internal bool HasStopping;
        internal bool HasActiveDynamics;
        internal bool HasSends;  // the master track sends to a mixer bus (a reverb return)
        internal bool Streams;
        internal int StreamPlacements;
        internal int SampleRefs;
        internal int[] Clips;
        internal int[] PlacementOrder;
        internal double LastStart = -1e9;
        internal double LastAudibilitySwapDsp = -1e9;
        internal readonly List<FmodInstance> Playing = new List<FmodInstance>();
    }

    sealed class FmodVoice
    {
        internal AudioSource Source;
        internal FmodInstance Owner;
        internal int Placement;
        internal int Occurrence;
        internal int LeafInstrument = -1;
        internal int Trim;
        internal float StartOffset;
        internal int TrackDynamics = -1;
        internal int BusId;
        internal float BusInputScale = 1f;
        internal bool Stream;
        internal bool EnvStream;
        internal bool Sync;
        internal bool Loop;
        internal bool NeedPlayingPoll;
        internal double NextPlayingCheckDsp;
        internal float InitialRatio;
        internal double StartDsp, EndDsp, AttackStartDsp, PlayOffset;
        internal double FadeInEnd, FadeOutStart, FadeOutEnd;
        internal float Db;
        internal float Pitch;
        internal float Attack;
        internal float Volume, AudibleVolume, CompareVolume, Pan, Ratio;
        internal int Clip;
        internal int StealTier = FmodRuntime.TierSfxActive;
        internal int SourcePriority = -1;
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
        internal static int MaxVoices { get { return isVita ? 24 : 32; } }
        static int maxStreamsOverride;
        internal static int MaxStreams { get { return maxStreamsOverride > 0 ? maxStreamsOverride : (isVita ? 6 : 12); } }
        // On Vita, cap concurrent streaming Vorbis decoders held by Environment ambience events to at most 2
        // across all active Environment events (e.g., WindWind + FireCracking) so Core 2 is not saturated by
        // background ambience streams while BGM tracks keep full headroom. Unlimited (0) on PC.
        internal const int VitaMaxEnvStreams = 2;
        static int maxEnvStreamsOverride = -1;
        internal static int MaxEnvStreams { get { return maxEnvStreamsOverride >= 0 ? maxEnvStreamsOverride : (isVita ? VitaMaxEnvStreams : 0); } }
        internal static int ActiveEnvStreams { get { return envStreams; } }
        internal static bool IsStreamCapReached { get { return streams >= MaxStreams; } }
        internal static bool IsEnvStreamCapReached { get { int cap = MaxEnvStreams; return cap > 0 && envStreams >= cap; } }
        // On Vita, cap simultaneous active voices per single non-Music, non-PlayerFeedback, non-UI event instance
        // so heavy multi-placement enemy events (e.g., 25-37 placement boss explosions) cannot burst 10-18 opens
        // in a single frame. Unlimited on PC (gated on BurstCoalesceEnabled).
        internal const int VitaMaxVoicesPerSfxInstance = 4;

        // Cooldown after a non-Music streaming voice is stolen before it may reopen its Vorbis stream.
        // Music (Tier 0/1) is never delayed. Tier 2 SFX/Cutscene uses 0.50 s; Tier 3 Environment uses 0.85 s.
        internal const double SfxStreamReviveCooldown = 0.50;
        internal const double EnvStreamReviveCooldown = 0.85;
        // Minimum spacing between retriggers of a cooldown-gated event once all maxInstances slots are already active.
        internal const double SaturatedRetriggerFloor = 0.05;
        // Minimum spacing for simultaneous/rapid-fire bursts of the same non-Music, non-Environment,
        // non-Player-feedback oneshot SFX on Vita (e.g., 10 RandomDownArrows or 8 SwordAttack2FireSpawners
        // firing in 1-2 frames) so quieter/duplicate spawns are coalesced BEFORE allocating voices or
        // stealing ambience/active voices. Disabled by default on PC (RUBINITE_FMOD_BURST_COALESCE=1|0).
        internal const double OneshotBurstCoalesceWindow = 0.05;
        // Heavy multi-placement (>= 4 placements) non-Music/non-Env/non-PlayerFeedback SFX (e.g.,
        // GP_Puppet_Attack_Bow_ArrowFallDown_Hit [6 pl] and GP_Puppet_MagicSound [5 pl]) use a wider
        // coalesce window and a tighter active-instance cap on Vita so rapid barrages cannot overflow
        // the 28-voice pool or starve audio worker threads.
        internal const int HeavyPlacementThreshold = 4;
        internal const double HeavyOneshotBurstCoalesceWindow = 0.14;
        internal const int HeavyOneshotMaxActive = 2;
        // Global Vita short-window voice-open-rate budget (zero-alloc fixed ring buffer; disabled on PC):
        // protects audio worker threads and voice pool from multi-event storms while exempting Music,
        // Player, SkillHit/SlashHit, and UI buses. Past SoftBudget opens in 100 ms, revivals and secondary
        // layered placements (#2..#N of an instance that already has a voice) are shed while primary
        // voices of fresh sounds still play up to HardBudget.
        internal const double VitaVoiceOpenWindow = 0.10;
        internal const int VitaVoiceOpenSoftBudget = 6;
        internal const int VitaVoiceOpenHardBudget = 10;
        internal static bool BurstCoalesceEnabled;
        static readonly double[] recentSfxOpens = new double[VitaVoiceOpenHardBudget];
        static int recentSfxOpenCursor;
        static int recentSfxOpenCount;
        static double lastSfxOpenDsp = -1e9;

        internal static void ResetSfxOpenBudget()
        {
            for (int i = 0; i < recentSfxOpens.Length; i++) recentSfxOpens[i] = -1e9;
            recentSfxOpenCursor = 0;
            recentSfxOpenCount = 0;
            lastSfxOpenDsp = -1e9;
        }

        internal static double OneshotBurstWindowFor(FmodEvent ev)
        {
            if (ev != null && ev.Data != null && ev.Data.placements != null &&
                ev.Data.placements.Length >= HeavyPlacementThreshold)
                return HeavyOneshotBurstCoalesceWindow;
            return OneshotBurstCoalesceWindow;
        }

        internal static bool UsesOneshotBurstCoalesce(FmodEvent ev, bool standbyCap, bool isChild)
        {
            if (!BurstCoalesceEnabled || isChild || standbyCap || ev == null || ev.Data == null) return false;
            if (ev.IsMusic || ev.IsEnvironment || ev.IsPlayerFeedback || !ev.Data.oneshot) return false;
            return ev.Data.maxInstances >= 2 ||
                   (ev.Data.maxInstances == 0 && ev.Data.placements != null &&
                    ev.Data.placements.Length >= HeavyPlacementThreshold);
        }

        internal static bool ShouldShedByOpenBudget(
            double now, int tier, bool isPlayerFeedback, bool reviving, int ownerVoiceCount, bool firstAudibility)
        {
            if (!BurstCoalesceEnabled || tier < TierSfxActive || isPlayerFeedback) return false;
            if (now < lastSfxOpenDsp) ResetSfxOpenBudget();
            int recent = 0;
            for (int i = 0; i < recentSfxOpenCount; i++)
            {
                double age = now - recentSfxOpens[i];
                if (age >= 0.0 && age < VitaVoiceOpenWindow) recent++;
            }
            if (recent >= VitaVoiceOpenHardBudget) return true;
            if (recent >= VitaVoiceOpenSoftBudget && ((reviving && !firstAudibility) || ownerVoiceCount >= 1)) return true;
            return false;
        }

        internal static void RecordSfxOpen(double now, int tier, bool isPlayerFeedback)
        {
            if (!BurstCoalesceEnabled || tier < TierSfxActive || isPlayerFeedback) return;
            if (now < lastSfxOpenDsp) ResetSfxOpenBudget();
            lastSfxOpenDsp = now;
            recentSfxOpens[recentSfxOpenCursor] = now;
            recentSfxOpenCursor++;
            if (recentSfxOpenCursor >= recentSfxOpens.Length) recentSfxOpenCursor = 0;
            if (recentSfxOpenCount < recentSfxOpens.Length) recentSfxOpenCount++;
        }

        internal static double ComputeEffectiveCooldown(FmodEvent ev, int maxActive, int activeLive, bool standbyCap, bool isChild)
        {
            if (ev == null || ev.Data == null) return 0.0;
            double cd = ev.Data.cooldown;
            if (!standbyCap && cd > 0.0 && maxActive > 0 && activeLive >= maxActive && cd < SaturatedRetriggerFloor)
                return SaturatedRetriggerFloor;
            return cd;
        }
        // Bounded-frequency health check interval for looping and fixed-pitch sync voices so externally stopped
        // or failed AudioSources release their voice/stream slots promptly without per-frame isPlaying polling.
        internal const double PlayingHealthCheckInterval = 0.50;
        // Stabilization window before audibility-boundary jitter demotes a previously audible active fire to standby.
        internal const double StandbyAudibilityHysteresis = 0.25;

        // Voice steal tiers (lower = higher protection from stealing / Mixer virtualization):
        //   0: Active Music (bus:/Music)
        //   1: Fading-out Music (bus:/Music crossfade or stop fade)
        //   2: Active Player feedback / SkillHit / UI (bus:/SFX/.../Player, SkillHit, SFX_UIOnly)
        //   3: Active non-Music SFX / Enemy / Talisman / Cutscene
        //   4: Active Environment ambience (bus:/SFX/SFX_Environment)
        //   5: Fading-out non-Music (crossfade tails or stopping SFX / ambience)
        internal const int TierMusicActive = 0;
        internal const int TierMusicFading = 1;
        internal const int TierPlayerFeedbackActive = 2;
        internal const int TierSfxActive = 3;
        internal const int TierEnvActive = 4;
        internal const int TierNonMusicFading = 5;

        internal static void ClassifyBus(FmodBus bus)
        {
            if (bus == null) return;
            string path = bus.Data != null ? bus.Data.path : null;
            bool parentMusic = bus.Parent != null && bus.Parent.IsMusic;
            bool parentEnv = bus.Parent != null && bus.Parent.IsEnvironment;
            bool parentPlayerFb = bus.Parent != null && bus.Parent.IsPlayerFeedback;
            bus.IsMusic = parentMusic || IsBusPath(path, "bus:/Music");
            bus.IsEnvironment = !bus.IsMusic && (parentEnv || IsBusPath(path, "bus:/SFX/SFX_Environment"));
            bus.IsPlayerFeedback = !bus.IsMusic && !bus.IsEnvironment && (
                parentPlayerFb ||
                IsBusPath(path, "bus:/SFX/SFX_ExceptUI/GamePlay/Player") ||
                IsBusPath(path, "bus:/SFX/SFX_ExceptUI/GamePlay/SkillHit") ||
                IsBusPath(path, "bus:/SFX/SFX_UIOnly"));
        }

        static bool IsBusPath(string path, string prefix)
        {
            if (string.IsNullOrEmpty(path)) return false;
            if (string.Equals(path, prefix, StringComparison.OrdinalIgnoreCase)) return true;
            return path.Length > prefix.Length &&
                   path[prefix.Length] == '/' &&
                   path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
        }

        internal static int ComputeStealTier(bool isMusic, bool isEnvironment, bool fadingOut)
        {
            return ComputeStealTier(isMusic, isEnvironment, false, fadingOut);
        }

        internal static int ComputeStealTier(bool isMusic, bool isEnvironment, bool isPlayerFeedback, bool fadingOut)
        {
            if (isMusic) return fadingOut ? TierMusicFading : TierMusicActive;
            if (fadingOut) return TierNonMusicFading;
            if (isPlayerFeedback) return TierPlayerFeedbackActive;
            return isEnvironment ? TierEnvActive : TierSfxActive;
        }

        internal static int ComputeSourcePriority(int tier)
        {
            // Unity AudioSource.priority: 0 = highest, 255 = lowest.
            switch (tier)
            {
                case TierMusicActive: return 16;
                case TierMusicFading: return 32;
                case TierPlayerFeedbackActive: return 64;
                case TierSfxActive: return 112;
                case TierEnvActive: return 160;
                default: return 224;
            }
        }

        internal static FmodData Data;
        internal static FmodEvent[] Events = new FmodEvent[0];
        internal static FmodBus[] Buses = new FmodBus[0];
        internal static float[] Globals = new float[0];
        internal static float[] VcaVolumes = new float[0];
        static AudioClip[] clips = new AudioClip[0];
        static readonly List<FmodInstance> updating = new List<FmodInstance>();
        static readonly List<FmodInstance> lateSnapshot = new List<FmodInstance>();
        static readonly List<FmodEvent> standbyEvents = new List<FmodEvent>();
        static readonly List<FmodVoice> freeVoices = new List<FmodVoice>(), usedVoices = new List<FmodVoice>();
        internal static readonly List<FmodSnapshotUse> Snapshots = new List<FmodSnapshotUse>();
        static readonly Dictionary<FmodInstrumentData, int> sequence = new Dictionary<FmodInstrumentData, int>();
        static readonly Dictionary<FmodInstrumentData, int> lastPick = new Dictionary<FmodInstrumentData, int>();
        internal static readonly System.Random Rng = new System.Random();
        internal static Vector3 ListenerPosition;
        internal static bool ListenerSet;
        static int streams;
        static int envStreams;
        static GameObject host;
        static AudioListener ownListener;
        static int lastUpdateFrame = -1;
        internal static int TickSerial;
        internal static bool BusesDirty = true;
        internal static int StateRevision;
        internal static Action OnTick;
        static bool isVita;
        const long VitaScenePreloadSampleBudget = 180L * 48000L; // ~2.2 MiB compressed Vorbis cap for inactive scene directors on Vita
        const int VitaScenePreloadStreamBudget = 16;
        static readonly Dictionary<int, HashSet<int>> scenePinnedClips = new Dictionary<int, HashSet<int>>();
        static long scenePreloadedSamples;
        static int scenePreloadedStreams;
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
            // Radical decides what a reverb costs (RADICAL_AUDIO_REVERB=full|off, off on the Vita by default); a reverb
            // it turns off keeps its dry level.
            reverbAvailable = true;
            string reverbMode = Environment.GetEnvironmentVariable("RADICAL_AUDIO_REVERB");
            ReverbsOff = reverbMode == "off" || (isVita && reverbMode != "full");
            Lean = Environment.GetEnvironmentVariable("RADICAL_GAME_FMOD_LEAN") != "0";
            // With the reverbs off a send only feeds a return whose reverb has nothing wet to give (the returns' dry
            // level is -80 dB): the lean mixer leaves the sends and the returns out.
            bool noSends = ReverbsOff && Lean;
            EventSends = !noSends;
            for (int i = 0; i < Buses.Length; i++)
            {
                FmodBusData d = Buses[i].Data;
                Buses[i].Reverb = new float[d.reverbs.Length];
                Array.Copy(d.reverbs, Buses[i].Reverb, d.reverbs.Length);
                Buses[i].ReverbApplied = new float[d.reverbs.Length];
                int sends = noSends ? 0 : d.sends.Length / FmodBusData.SendStride;
                Buses[i].SendDb = new float[sends];
                Buses[i].SendApplied = new float[sends];
                for (int k = 0; k < sends; k++)
                {
                    Buses[i].SendApplied[k] = -1f;
                    int target = (int)d.sends[k * FmodBusData.SendStride + 1];
                    if (target >= 0 && target < Buses.Length) Buses[target].SendTarget = true;
                }
                Buses[i].FaderAfterEffects = d.fader > 0 && (HasActiveDynamics(d.dynamics) || HasActiveReverb(d) || sends > 0);
            }
            // The returns the events' own tracks send to.
            if (EventSends)
                for (int e = 0; e < Data.events.Length; e++)
                {
                    FmodEventData ed = Data.events[e];
                    MarkSendTargets(ed.sends);
                    if (ed.trackDynamics != null)
                        foreach (FmodTrackDynamicsData td in ed.trackDynamics) MarkSendTargets(td.sends);
                }
            // Buses some event plays into, directly or below them; a reverb on a bus that nothing reaches gets no mixer
            // bus and no delay lines.
            var reached = new bool[Buses.Length];
            for (int e = 0; e < Data.events.Length; e++)
                for (int b = Data.events[e].bus; b >= 0 && b < Buses.Length && !reached[b]; b = Buses[b].Data.parent)
                    reached[b] = true;
            int nextId = 1;
            for (int i = 0; i < Buses.Length; i++)
            {
                FmodBus b = Buses[i];
                bool needsNative = HasActiveDynamics(b.Data.dynamics) || b.Data.sidechainSender ||
                                   (HasActiveReverb(b.Data) && (reached[i] || b.SendTarget)) ||
                                   (b.SendDb.Length > 0 && reached[i]) || b.SendTarget;
                if (needsNative && nextId <= MaxNativeBusId) b.MixerBusId = nextId++;
                else if (needsNative) Debug.LogWarning("RUB_FMOD no mixer bus left for " + b.Data.path);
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
            var fx = new List<FmodBus>();
            for (int i = 0; i < Buses.Length; i++)
            {
                FmodBus b = Buses[i];
                if (b.MixerBusId <= 0)
                {
                    // Nothing renders its reverb: the snapshots' writes to it would go nowhere.
                    b.Reverb = b.ReverbApplied = new float[0];
                    continue;
                }
                if (b.Reverb.Length > 0 || b.SendDb.Length > 0) fx.Add(b);
                // A reverb return gets its reverb (and its delay lines) when a send first reaches it.
                if (b.SendTarget && HasActiveReverb(b.Data) && !HasActiveDynamics(b.Data.dynamics))
                    Radical.Audio.ClearBusEffects(b.MixerBusId, true);
                else ApplyBusEffects(b, false);
            }
            fxBuses = fx.ToArray();
        }

        static void MarkSendTargets(float[] sends)
        {
            if (sends == null) return;
            for (int k = 0; k + FmodTrackDynamicsData.SendStride <= sends.Length; k += FmodTrackDynamicsData.SendStride)
            {
                int t = (int)sends[k];
                if (t >= 0 && t < Buses.Length) Buses[t].SendTarget = true;
            }
        }

        // An instance's sends from its own bus (its master track's, or a track bus's) to the mixer's returns, levels in
        // dB relative to what the bus carries. A return gets its effect chain when a send first reaches it.
        internal static void ApplyInstanceSends(int busId, float[] sends)
        {
            if (!busDspAvailable || !EventSends || !reverbAvailable || busId <= 0 || sends == null) return;
            for (int k = 0; k + FmodTrackDynamicsData.SendStride <= sends.Length; k += FmodTrackDynamicsData.SendStride)
            {
                int t = (int)sends[k];
                FmodBus target = t >= 0 && t < Buses.Length ? Buses[t] : null;
                if (target == null || target.MixerBusId <= 0) continue;
                if (!target.EffectsLive) ApplyBusEffects(target, false);
                try { Radical.Audio.SetBusSend(busId, target.MixerBusId, Decibels(sends[k + 1])); }
                catch (Exception) { reverbAvailable = false; return; }
            }
        }

        static bool reverbAvailable;
        // RADICAL_AUDIO_REVERB's mode as Radical's mixer reads it, and RADICAL_GAME_FMOD_LEAN (default on; 0 for A/Bs):
        // with the reverbs off no sends or returns, and the buses updated only when a snapshot, fader or VCA changed.
        internal static bool ReverbsOff, Lean = true;
        // The events' own sends play (they don't with the lean mixer's reverbs off: their returns would be silent).
        internal static bool EventSends;
        // The mixer buses with reverbs or sends: the only ones UpdateBuses resets and UpdateEffects visits.
        static FmodBus[] fxBuses = new FmodBus[0];

        static bool HasActiveReverb(FmodBusData d)
        {
            for (int k = 0; k + FmodBusData.ReverbStride <= d.reverbs.Length; k += FmodBusData.ReverbStride)
                if (d.reverbs[k + 1] == 0f) return true;
            return false;
        }

        // The bus's effects in their FMOD order: its compressors and limiters, and its SFX reverbs with the snapshots'
        // values. `preserve` keeps the effects' state (a reverb's tail) when only their parameters change.
        static void ApplyBusEffects(FmodBus b, bool preserve)
        {
            Radical.Audio.ClearBusEffects(b.MixerBusId, !preserve);
            if (!preserve)
                for (int k = 0; k < b.SendApplied.Length; k++) b.SendApplied[k] = -1f;  // a reset clear drops the sends
            FmodDynamicsData[] dynamics = b.Data.dynamics;
            float[] reverbs = b.Reverb;
            int di = 0, ri = 0;
            while (true)
            {
                while (di < dynamics.Length && (dynamics[di] == null || dynamics[di].bypass)) di++;
                while (ri + FmodBusData.ReverbStride <= reverbs.Length && reverbs[ri + 1] != 0f) ri += FmodBusData.ReverbStride;
                bool haveD = di < dynamics.Length, haveR = ri + FmodBusData.ReverbStride <= reverbs.Length;
                if (!haveD && !haveR) break;
                if (haveR && (!haveD || reverbs[ri] < dynamics[di].order))
                {
                    AddReverb(b.MixerBusId, reverbs, ri + 2);
                    ri += FmodBusData.ReverbStride;
                }
                else
                {
                    ApplyDynamicsToBus(b.MixerBusId, new[] { dynamics[di] });
                    di++;
                }
            }
            Array.Copy(b.Reverb, b.ReverbApplied, b.Reverb.Length);
            b.EffectsLive = true;
        }

        static void AddReverb(int busId, float[] v, int at)
        {
            if (!reverbAvailable) return;
            try
            {
                Radical.Audio.AddBusReverb(busId, v[at], v[at + 1], v[at + 2], v[at + 3], v[at + 4], v[at + 5], v[at + 6],
                                           v[at + 7], v[at + 8], v[at + 9], v[at + 10], v[at + 11], v[at + 12]);
            }
            catch (Exception e)
            {
                // A Radical without the reverb: play on without it (the dry level still applies through it otherwise).
                reverbAvailable = false;
                Debug.LogWarning("RUB_FMOD no bus reverb in this Radical (" + e.GetType().Name + "): reverbs left out");
            }
        }

        // Each frame the buses change: the snapshots' send levels and reverb parameters, and the sends' gains (a send
        // into a return whose own level is off is dropped, so its reverb doesn't run on nothing).
        static void UpdateEffects()
        {
            if (!busDspAvailable) return;
            for (int i = 0; i < fxBuses.Length; i++)
            {
                FmodBus b = fxBuses[i];
                if (b.EffectsLive && b.Reverb.Length > 0)
                {
                    bool changed = false;
                    for (int k = 0; k < b.Reverb.Length && !changed; k++)
                        changed = Math.Abs(b.Reverb[k] - b.ReverbApplied[k]) > 1e-3f;
                    if (changed) ApplyBusEffects(b, true);
                }
                float[] sends = b.Data.sends;
                for (int k = 0; k < b.SendDb.Length; k++)
                {
                    int t = (int)sends[k * FmodBusData.SendStride + 1];
                    FmodBus target = t >= 0 && t < Buses.Length ? Buses[t] : null;
                    float gain = target != null && target.MixerBusId > 0 && target.OwnGain > 1e-4f ? Decibels(b.SendDb[k]) : 0f;
                    if (gain > 0f && !target.EffectsLive) ApplyBusEffects(target, false);
                    if (Math.Abs(gain - b.SendApplied[k]) <= 1e-5f) continue;
                    if (!reverbAvailable && gain > 0f) continue;
                    bool taken;
                    try { taken = Radical.Audio.SetBusSend(b.MixerBusId, target != null ? target.MixerBusId : 0, gain); }
                    catch (Exception) { reverbAvailable = false; continue; }
                    // A refused send isn't recorded as on: the next bus update asks again.
                    if (taken) b.SendApplied[k] = gain;
                    else BusesDirty = true;
                }
            }
        }

        // Buses kept free for compressors and limiters: an instance bus only for sends doesn't take them.
        const int SendBusReserve = 8;

        internal static int AcquireDynamicBus(int parentBusId, float gain, float postGain, FmodDynamicsData[] dynamics)
        {
            if (!busDspAvailable) return 0;
            if (!HasActiveDynamics(dynamics) && freeDynamicBuses.Count <= SendBusReserve) return 0;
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
            ApplyVoiceRoute(voice.Source, busId, inputScale);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void ApplyNativeBus(int busId, int parentBusId, float preGain, float postGain)
        {
            Radical.Audio.SetBus(busId, parentBusId, preGain, postGain);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void ApplyVoiceRoute(AudioSource source, int busId, float inputScale)
        {
            Radical.Audio.SetSourceBus(source, busId, inputScale);
        }

        static bool DetectVita() { return RubCompat.VitaEnv.IsVita(); }

        static string LoadEventsJsonText()
        {
            // RADICAL_GAME_FMOD_EVENTS too: a console run's run.txt only passes RADICAL_* names.
            string envPath = Environment.GetEnvironmentVariable("RUBINITE_FMOD_EVENTS");
            if (string.IsNullOrEmpty(envPath)) envPath = Environment.GetEnvironmentVariable("RADICAL_GAME_FMOD_EVENTS");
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
            string burstRaw = RubCompat.VitaEnv.Get("RUBINITE_FMOD_BURST_COALESCE", "RADICAL_GAME_FMOD_BURST_COALESCE");
            BurstCoalesceEnabled = !string.IsNullOrEmpty(burstRaw) ? RubCompat.VitaEnv.ParseBool(burstRaw, isVita) : isVita;
            string maxStreamsRaw = RubCompat.VitaEnv.Get("RUBINITE_FMOD_MAX_STREAMS", "RADICAL_GAME_FMOD_MAX_STREAMS");
            maxStreamsOverride = !string.IsNullOrEmpty(maxStreamsRaw) ? RubCompat.VitaEnv.ParseInt(maxStreamsRaw, 0, 1, 32) : 0;
            string maxEnvStreamsRaw = RubCompat.VitaEnv.Get("RUBINITE_FMOD_MAX_ENV_STREAMS", "RADICAL_GAME_FMOD_MAX_ENV_STREAMS");
            maxEnvStreamsOverride = !string.IsNullOrEmpty(maxEnvStreamsRaw) ? RubCompat.VitaEnv.ParseInt(maxEnvStreamsRaw, -1, 0, 32) : -1;
            envStreams = 0;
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
                ClassifyBus(bus);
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
            standbyEvents.Clear();
            ResetSfxOpenBudget();
            scenePinnedClips.Clear();
            scenePreloadedSamples = 0;
            scenePreloadedStreams = 0;
            lastUpdateFrame = -1;
            TickSerial = 0;
            Application.quitting += () => Quitting = true;
            SceneManager.sceneUnloaded += scene => OnSceneUnloaded(scene);
            SceneManager.sceneLoaded += (scene, mode) =>
            {
                if (!string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                    KeepOneListener();
            };
            BuildPool();
            ConfigureOutputGain();
            ConfigureMixerBuses();
            UpdateBuses();
            Debug.Log("RUB_FMOD " + Data.events.Length + " events, " + Data.snapshots.Length + " snapshots, " +
                      Data.clips.Length + " clips, " + MaxVoices + " voices, " + MaxStreams + " streams" +
                      (MaxEnvStreams > 0 ? " (env<=" + MaxEnvStreams + ")" : "") +
                      " (zero-transcode FSB5, gain " +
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
            if (ev.Bus != null)
            {
                ev.IsMusic = ev.Bus.IsMusic;
                ev.IsEnvironment = ev.Bus.IsEnvironment;
                ev.IsPlayerFeedback = ev.Bus.IsPlayerFeedback;
            }
            ev.HasActiveDynamics = HasActiveDynamics(data.dynamics);
            if (data.sends == null) data.sends = new float[0];
            ev.HasSends = data.sends.Length > 0;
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
            envStreams = 0;
            ResetSfxOpenBudget();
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
            int streamPlacements = 0;
            FmodPlacementData[] placements = ev.Data.placements;
            for (int i = 0; i < placements.Length; i++)
                if (CollectInstrument(Data.instruments[placements[i].instrument], found, seen, 0))
                    streamPlacements++;
            ev.Clips = found.ToArray();
            ev.StreamPlacements = streamPlacements;
            ev.Streams = streamPlacements > 0;
            ev.PlacementOrder = BuildPlacementOrder(ev);
            return ev.Clips;
        }

        internal static int[] GetPlacementOrder(FmodEvent ev)
        {
            if (ev == null || ev.Data == null || ev.Data.placements == null || ev.Data.placements.Length <= 1)
                return null;
            if (ev.PlacementOrder == null)
                ev.PlacementOrder = BuildPlacementOrder(ev);
            return ev.PlacementOrder;
        }

        static float ComputePlacementStaticDb(FmodPlacementData pl)
        {
            if (pl == null || Data == null || Data.instruments == null ||
                pl.instrument < 0 || pl.instrument >= Data.instruments.Length)
                return float.NegativeInfinity;
            FmodInstrumentData inst = Data.instruments[pl.instrument];
            if (inst == null) return float.NegativeInfinity;
            float leafDb = 0f;
            if (inst.children != null && inst.children.Length > 0)
            {
                float best = float.NegativeInfinity;
                for (int c = 0; c < inst.children.Length; c++)
                {
                    int ci = inst.children[c];
                    if (ci >= 0 && ci < Data.instruments.Length && Data.instruments[ci] != null && Data.instruments[ci].volume > best)
                        best = Data.instruments[ci].volume;
                }
                if (best > float.NegativeInfinity) leafDb = best;
            }
            float db = pl.volume + inst.volume + leafDb;
            if (inst.clip >= 0 && Data.clips != null && inst.clip < Data.clips.Length && Data.clips[inst.clip].channels == 1)
                db -= 3.0103f;
            return db;
        }

        static int[] BuildPlacementOrder(FmodEvent ev)
        {
            if (ev == null || ev.Data == null || ev.Data.placements == null || ev.Data.placements.Length <= 1)
                return null;
            FmodPlacementData[] placements = ev.Data.placements;
            int n = placements.Length;
            int[] order = new int[n];
            float[] dbs = new float[n];
            for (int i = 0; i < n; i++)
            {
                order[i] = i;
                dbs[i] = ComputePlacementStaticDb(placements[i]);
            }
            // Insertion sort: earlier start first; for simultaneous starts, louder static gain first;
            // deterministic tie-breaker by original placement index.
            for (int i = 1; i < n; i++)
            {
                int key = order[i];
                int keyStart = placements[key].start;
                float keyDb = dbs[key];
                int j = i - 1;
                while (j >= 0)
                {
                    int cur = order[j];
                    int curStart = placements[cur].start;
                    bool move = keyStart < curStart ||
                                (keyStart == curStart && (keyDb > dbs[cur] || (keyDb == dbs[cur] && key < cur)));
                    if (!move) break;
                    order[j + 1] = cur;
                    j--;
                }
                order[j + 1] = key;
            }
            return order;
        }

        internal static int EffectiveMaxActiveInstances(FmodEvent ev)
        {
            return EffectiveMaxActiveInstances(ev, false);
        }

        internal static int EffectiveMaxActiveInstances(FmodEvent ev, bool isChild)
        {
            if (ev == null || ev.Data == null) return 0;
            if (ev.Clips == null && Data != null) EventClips(ev);
            int maxInst = ev.Data.maxInstances;
            if (ev.Streams && !ev.IsMusic && !ev.Data.oneshot && ev.StreamPlacements >= 2 && maxInst > 1)
                return Math.Min(maxInst, MaxStreams <= 8 ? 1 : 2);
            if (!isChild && BurstCoalesceEnabled && !ev.IsMusic && !ev.IsEnvironment && !ev.IsPlayerFeedback &&
                ev.Data.placements != null && ev.Data.placements.Length >= HeavyPlacementThreshold)
            {
                if (ev.Data.oneshot)
                {
                    if (maxInst == 0 || maxInst > HeavyOneshotMaxActive)
                        return HeavyOneshotMaxActive;
                }
                else
                {
                    int loopCap = (ev.Streams && MaxStreams <= 8) ? 1 : HeavyOneshotMaxActive;
                    if (maxInst == 0 || maxInst > loopCap)
                        return loopCap;
                }
            }
            return maxInst > 0 ? maxInst : 0;
        }

        static bool CollectClips(FmodEvent ev, List<int> found, HashSet<int> seen, int depth)
        {
            if (depth > 4) return false;
            bool anyStream = false;
            foreach (FmodPlacementData placement in ev.Data.placements)
                anyStream |= CollectInstrument(Data.instruments[placement.instrument], found, seen, depth);
            return anyStream;
        }

        static bool CollectInstrument(FmodInstrumentData instrument, List<int> found, HashSet<int> seen, int depth)
        {
            bool anyStream = false;
            if (instrument.clip >= 0 && Data != null && Data.clips != null && instrument.clip < Data.clips.Length)
            {
                if (seen.Add(instrument.clip)) found.Add(instrument.clip);
                anyStream |= Data.clips[instrument.clip].stream;
            }
            if (instrument.children != null)
                foreach (int child in instrument.children)
                    anyStream |= CollectInstrument(Data.instruments[child], found, seen, depth);
            if (instrument.kind == 3 && instrument.@event >= 0)
                anyStream |= CollectClips(Events[instrument.@event], found, seen, depth + 1);
            return anyStream;
        }

        internal static void LoadClips(FmodEvent ev)
        {
            foreach (int c in EventClips(ev)) Clip(c);
        }

        static bool IsClipPinnedAnywhere(int clipIndex)
        {
            foreach (HashSet<int> set in scenePinnedClips.Values)
                if (set.Contains(clipIndex)) return true;
            return false;
        }

        internal static void PreloadClips(FmodEvent ev, int sceneHandle, bool respectBudget)
        {
            if (ev == null || Data == null || Quitting) return;
            int[] evClips = EventClips(ev);
            for (int i = 0; i < evClips.Length; i++)
            {
                int c = evClips[i];
                if (c < 0 || c >= clips.Length) continue;
                FmodClipData meta = Data.clips[c];
                bool alreadyPinned = IsClipPinnedAnywhere(c);
                bool wasNull = clips[c] == null;
                bool chargeBudget = !alreadyPinned;
                if (chargeBudget && respectBudget && isVita)
                {
                    if (meta.stream)
                    {
                        if (scenePreloadedStreams >= VitaScenePreloadStreamBudget) continue;
                    }
                    else if (scenePreloadedSamples + meta.samples > VitaScenePreloadSampleBudget)
                    {
                        continue;
                    }
                }
                AudioClip clip = Clip(c);
                if (clip == null) continue;
                PrewarmClipData(clip);
                bool newlyPinned = sceneHandle != 0 && PinSceneClip(sceneHandle, c);
                if (chargeBudget && (newlyPinned || (sceneHandle == 0 && wasNull)))
                {
                    if (meta.stream) scenePreloadedStreams++;
                    else scenePreloadedSamples += meta.samples;
                }
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void PrewarmClipData(AudioClip clip)
        {
            if (clip != null) clip.LoadAudioData();
        }

        static bool PinSceneClip(int sceneHandle, int clipIndex)
        {
            HashSet<int> set;
            if (!scenePinnedClips.TryGetValue(sceneHandle, out set))
            {
                set = new HashSet<int>();
                scenePinnedClips[sceneHandle] = set;
            }
            return set.Add(clipIndex);
        }

        internal static void OnSceneUnloaded(Scene scene)
        {
            if (scenePinnedClips.Remove((int)scene.handle))
                RecomputePreloadTotals();
            SweepClips();
        }

        static void RecomputePreloadTotals()
        {
            scenePreloadedSamples = 0;
            scenePreloadedStreams = 0;
            if (Data == null || scenePinnedClips.Count == 0) return;
            var counted = new HashSet<int>();
            foreach (HashSet<int> set in scenePinnedClips.Values)
            {
                foreach (int c in set)
                {
                    if (c < 0 || c >= Data.clips.Length || !counted.Add(c)) continue;
                    if (Data.clips[c].stream) scenePreloadedStreams++;
                    else scenePreloadedSamples += Data.clips[c].samples;
                }
            }
        }

        internal static AudioClip Clip(int index)
        {
            if (clips[index] == null) clips[index] = LoadClip(index);
            return clips[index];
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static AudioClip LoadClip(int index)
        {
            FmodClipData meta = Data.clips[index];
            string fileName = !string.IsNullOrEmpty(meta.bankFile) ? meta.bankFile : (meta.bank + ".bank");
            string bankPath = System.IO.Path.Combine(Application.streamingAssetsPath, fileName);
            AudioClip loaded;
            try
            {
                loaded = Radical.Audio.CreateFsb5Clip(bankPath, meta.subsound, meta.stream);
            }
            catch (Exception e)
            {
                Debug.LogWarning("RUB_FMOD CreateFsb5Clip failed for " + fileName + "#" + meta.subsound + ": " + e.Message);
                return null;
            }
            if (loaded == null)
                Debug.LogWarning("RUB_FMOD CreateFsb5Clip returned null for " + fileName + "#" + meta.subsound);
            return loaded;
        }

        internal static bool ClipsLoaded(FmodEvent ev)
        {
            foreach (int c in EventClips(ev))
                if (clips[c] == null || clips[c].loadState == AudioDataLoadState.Loading) return false;
            return true;
        }

        internal static void SweepClips()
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
            foreach (HashSet<int> pinned in scenePinnedClips.Values)
                foreach (int c in pinned)
                    if (c >= 0 && c < needed.Length) needed[c] = true;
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

        internal static void TrackStandbyEvent(FmodEvent ev)
        {
            if (ev != null && !standbyEvents.Contains(ev)) standbyEvents.Add(ev);
        }

        internal static void ReconcileStandbyEvents()
        {
            if (Quitting || standbyEvents.Count == 0) return;
            for (int i = standbyEvents.Count - 1; i >= 0; i--)
            {
                if (i >= standbyEvents.Count) continue;
                FmodEvent ev = standbyEvents[i];
                if (!FmodInstance.ReconcileStandby(ev))
                    standbyEvents.RemoveAt(i);
            }
        }

        internal static int BusyVoices { get { return usedVoices.Count; } }

        static bool RevivalRequiresFreeSlot(bool stream, int tier)
        {
            // Music (Tier 0/1) may always reclaim a slot from lower tiers.
            // Non-Music streaming voices (Tier 2+) and all Environment ambience (Tier 4+) must wait for
            // a genuinely free voice/stream slot rather than stealing another voice just to ping-pong back.
            if (tier <= TierMusicFading) return false;
            return stream || tier >= TierEnvActive;
        }

        internal static bool CanStealExternalStream(
            FmodInstance excludeOwner, bool stream, bool isEnvironment, int tier, float gain, bool reviving)
        {
            if (Quitting || !stream) return false;
            bool envStream = isEnvironment;
            int envCap = MaxEnvStreams;
            bool envStreamFull = envStream && envCap > 0 && envStreams >= envCap;
            bool streamFull = streams >= MaxStreams;
            if (!envStreamFull && !streamFull) return true;
            if (reviving && RevivalRequiresFreeSlot(true, tier)) return false;
            FmodVoice victim = FindVictim(streamFull, envStreamFull, excludeOwner);
            return victim != null && victim.Owner != excludeOwner && CanSteal(victim, tier, gain, reviving, excludeOwner);
        }

        internal static FmodVoice Allocate(bool stream, int tier, float gain, bool reviving)
        {
            bool shed;
            return Allocate(stream, false, tier, gain, reviving, false, 0, false, out shed, null);
        }

        internal static FmodVoice Allocate(
            bool stream, bool isEnvironment, int tier, float gain, bool reviving, bool isPlayerFeedback, int ownerVoiceCount, bool firstAudibility, out bool shedByBudget, FmodInstance caller = null)
        {
            shedByBudget = false;
            if (Quitting) return null;
            double now = AudioSettings.dspTime;
            if (ShouldShedByOpenBudget(now, tier, isPlayerFeedback, reviving, ownerVoiceCount, firstAudibility))
            {
                shedByBudget = true;
                if (!reviving && FmodNative.Tracing)
                    Debug.Log("RUB_FMOD_EV f=" + Time.frameCount + " voice open-budget shed (t=" + tier + " gain " + gain.ToString("0.0000") + ", " + usedVoices.Count + " busy)");
                return null;
            }
            if (host == null && freeVoices.Count == 0 && usedVoices.Count == 0) BuildPool();
            bool envStream = stream && isEnvironment;
            int envCap = MaxEnvStreams;
            bool envStreamFull = envStream && envCap > 0 && envStreams >= envCap;
            bool streamFull = stream && streams >= MaxStreams;
            FmodVoice voice = null;
            if (!envStreamFull && !streamFull && freeVoices.Count > 0)
            {
                voice = freeVoices[freeVoices.Count - 1];
                freeVoices.RemoveAt(freeVoices.Count - 1);
            }
            else
            {
                if (reviving && RevivalRequiresFreeSlot(stream, tier)) return null;
                FmodVoice victim = FindVictim(streamFull, envStreamFull, caller);
                if (!CanSteal(victim, tier, gain, reviving, caller))
                {
                    if (!reviving && FmodNative.Tracing) Debug.Log("RUB_FMOD_EV f=" + Time.frameCount + " voice dropped (t=" + tier + " gain " + gain.ToString("0.0000") + ", " + usedVoices.Count + " busy)");
                    return null;
                }
                if (FmodNative.Tracing) Debug.Log("RUB_FMOD_EV f=" + Time.frameCount + " voice stolen from " + (victim.Owner != null ? victim.Owner.Event.Data.path : "?") + " (t=" + victim.StealTier + " " + victim.CompareVolume.ToString("0.0000") + " < t=" + tier + " " + gain.ToString("0.0000") + ")");
                if (victim.Owner != null) victim.Owner.Lose(victim);
                Free(victim);
                freeVoices.Remove(victim);
                voice = victim;
            }
            voice.Stream = stream;
            voice.EnvStream = envStream;
            usedVoices.Add(voice);
            if (stream) streams++;
            if (envStream) envStreams++;
            RecordSfxOpen(now, tier, isPlayerFeedback);
            return voice;
        }

        static bool IsMoreStealable(FmodVoice candidate, FmodVoice current, FmodInstance caller)
        {
            if (current == null) return true;
            if (candidate.StealTier != current.StealTier) return candidate.StealTier > current.StealTier;
            if (candidate.CompareVolume != current.CompareVolume) return candidate.CompareVolume < current.CompareVolume;
            if (caller != null)
            {
                bool candSelf = candidate.Owner == caller;
                bool curSelf = current.Owner == caller;
                if (candSelf != curSelf) return !candSelf;
            }
            return candidate.StartDsp < current.StartDsp;
        }

        static FmodVoice FindVictim(bool requireStream, bool requireEnvStream, FmodInstance caller = null)
        {
            double now = AudioSettings.dspTime;
            FmodVoice victim = null;
            for (int i = 0; i < usedVoices.Count; i++)
            {
                FmodVoice candidate = usedVoices[i];
                if (candidate.Owner != null &&
                    (candidate.Owner.IsFadingOut || (candidate.FadeOutEnd > 0 && now >= candidate.FadeOutStart)))
                    candidate.Owner.ApplyVoicePriority(candidate, true);
                if (requireEnvStream)
                {
                    if (!candidate.EnvStream) continue;
                }
                else if (requireStream && !candidate.Stream)
                {
                    continue;
                }
                if (IsMoreStealable(candidate, victim, caller)) victim = candidate;
            }
            return victim;
        }

        static bool CanSteal(FmodVoice victim, int tier, float gain, bool reviving, FmodInstance caller = null)
        {
            if (victim == null) return false;
            if (tier != victim.StealTier) return tier < victim.StealTier;
            if (reviving) return gain > victim.CompareVolume * 1.05f && gain > victim.CompareVolume + 1e-4f;
            if (caller != null && victim.Owner == caller) return gain > victim.CompareVolume;
            return gain >= victim.CompareVolume;
        }

        internal static bool CanAllocate(bool stream, int tier, float gain, bool reviving)
        {
            return CanAllocate(stream, false, tier, gain, reviving, null);
        }

        internal static bool CanAllocate(bool stream, bool isEnvironment, int tier, float gain, bool reviving, FmodInstance caller = null)
        {
            if (Quitting) return false;
            bool envStream = stream && isEnvironment;
            int envCap = MaxEnvStreams;
            bool envStreamFull = envStream && envCap > 0 && envStreams >= envCap;
            bool streamFull = stream && streams >= MaxStreams;
            if (host == null && freeVoices.Count == 0 && usedVoices.Count == 0) return !envStreamFull;
            if (!envStreamFull && !streamFull && freeVoices.Count > 0) return true;
            if (reviving && RevivalRequiresFreeSlot(stream, tier)) return false;
            return CanSteal(FindVictim(streamFull, envStreamFull, caller), tier, gain, reviving, caller);
        }

        internal static void Free(FmodVoice voice)
        {
            if (!usedVoices.Remove(voice)) return;
            if (voice.Source != null) voice.Source.Stop();
            RouteVoice(voice, 0, 1f);
            voice.TrackDynamics = -1;
            voice.Occurrence = 0;
            voice.LeafInstrument = -1;
            voice.Trim = 0;
            voice.StartOffset = 0f;
            voice.AttackStartDsp = 0;
            voice.PlayOffset = 0;
            voice.Loop = false;
            voice.NeedPlayingPoll = false;
            voice.NextPlayingCheckDsp = 0.0;
            voice.InitialRatio = 0f;
            voice.CompareVolume = 0f;
            voice.StealTier = TierNonMusicFading;
            voice.SourcePriority = -1;
            if (voice.Stream) streams--;
            if (voice.EnvStream) envStreams--;
            voice.Stream = false;
            voice.EnvStream = false;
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
                FmodBus b = Buses[i];
                b.SnapshotDb = b.Data.volume;
                b.Vca = 1f;
            }
            for (int i = 0; i < fxBuses.Length; i++)
            {
                FmodBus b = fxBuses[i];
                if (b.Reverb.Length == b.Data.reverbs.Length) Array.Copy(b.Data.reverbs, b.Reverb, b.Reverb.Length);
                for (int k = 0; k < b.SendDb.Length; k++) b.SendDb[k] = b.Data.sends[k * FmodBusData.SendStride + 2];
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
                    int prop = use.Data.properties[i];
                    FmodBus bus = Buses[use.Data.buses[i]];
                    float value = use.Data.values[i];
                    if (prop == 0) bus.SnapshotDb += (value - bus.SnapshotDb) * t;
                    else if (prop >= SnapSend)
                    {
                        // A send's level (to the bus prop - SnapSend).
                        float[] sends = bus.Data.sends;
                        for (int k = 0; k < bus.SendDb.Length; k++)
                            if ((int)sends[k * FmodBusData.SendStride + 1] == prop - SnapSend)
                                bus.SendDb[k] += (value - bus.SendDb[k]) * t;
                    }
                    else if (prop >= SnapReverb && prop < SnapReverb + 13 && bus.Reverb.Length >= FmodBusData.ReverbStride)
                    {
                        int at = 2 + prop - SnapReverb;  // the bus's first reverb
                        bus.Reverb[at] += (value - bus.Reverb[at]) * t;
                    }
                }
            }
            for (int v = 0; v < Data.vcas.Length; v++)
            {
                float gain = VcaVolumes[v] * Decibels(Data.vcas[v].volume);
                foreach (int b in Data.vcas[v].buses) Buses[b].Vca *= gain;
            }
            bool stateChanged = false;
            for (int i = 0; i < Buses.Length; i++)
            {
                FmodBus bus = Buses[i];
                float own = bus.Muted ? 0f : Decibels(bus.SnapshotDb) * bus.Fader * bus.Vca;
                float newGain = (bus.Parent != null ? bus.Parent.Gain : 1f) * own;
                bool newPaused = bus.Paused || (bus.Parent != null && bus.Parent.ChainPaused);
                if (Math.Abs(newGain - bus.Gain) > 1e-5f || newPaused != bus.ChainPaused)
                    stateChanged = true;
                bus.OwnGain = own;
                bus.Gain = newGain;
                bus.ChainPaused = newPaused;
                if (bus.MixerBusId > 0)
                {
                    bus.GainBelowNativeBus = 1f;
                    bus.GainToParentNative = bus.Parent != null
                        ? (bus.ParentNativeBus != null ? bus.Parent.GainBelowNativeBus : bus.Parent.Gain)
                        : 1f;
                    if (busDspAvailable)
                    {
                        float postGain = bus.ParentNativeBus != null
                            ? bus.GainToParentNative
                            : (VoiceHeadroom > 0f ? bus.GainToParentNative / VoiceHeadroom : 0f);
                        // The mixer's bus gain comes before its effects and sends; FMOD's fader comes after those
                        // FMOD puts before it.
                        float pre = own;
                        if (bus.FaderAfterEffects)
                        {
                            pre = 1f;
                            postGain *= own;
                        }
                        if (Math.Abs(pre - bus.LastNativeGain) > 1e-4f || Math.Abs(postGain - bus.LastNativePostGain) > 1e-4f)
                        {
                            bus.LastNativeGain = pre;
                            bus.LastNativePostGain = postGain;
                            ApplyNativeBus(bus.MixerBusId, bus.ParentNativeBus != null ? bus.ParentNativeBus.MixerBusId : 0, pre, postGain);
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
            if (stateChanged)
            {
                StateRevision++;
                ReconcileStandbyEvents();
            }
            if (busDspAvailable) UpdateEffects();
        }

        // events.json snapshot properties beyond volume (0) and pitch (1): a reverb parameter, a send's level.
        const int SnapReverb = 1000, SnapSend = 2000;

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
            int frame = Time.frameCount;
            if (Data == null || Quitting || lastUpdateFrame == frame) return;
            lastUpdateFrame = frame;
            TickSerial++;
            if (!RubCompat.VitaHotScriptCuts.s_Fmod || BusesDirty || (Snapshots.Count > 0 && !Lean))
                UpdateBuses();
            ReconcileStandbyEvents();
            if (updating.Count == 0) return;
            double now = AudioSettings.dspTime;
            float dt = Time.unscaledDeltaTime;
            for (int i = updating.Count - 1; i >= 0; i--)
            {
                if (i >= updating.Count) continue;
                FmodInstance instance = updating[i];
                bool alive = instance.Update(now, dt);
                instance.LastTickFrame = frame;
                if (alive) continue;
                updating.Remove(instance);
                if (instance.Released && instance.State == FmodInstance.STOPPED) FmodNative.Recycle(instance);
            }
            ReconcileStandbyEvents();
        }

        static void FlushLateInstance(FmodInstance instance, double now, float unscaledDt, int frame)
        {
            if (instance == null || !instance.NeedsLateUpdate) return;
            if (instance.Parent != null && instance.Parent.NeedsLateUpdate)
                FlushLateInstance(instance.Parent, now, unscaledDt, frame);
            if (!instance.NeedsLateUpdate) return;
            float dt = instance.LastTickFrame == frame ? 0f : unscaledDt;
            bool alive = instance.Update(now, dt);
            instance.LastTickFrame = frame;
            if (!alive)
            {
                updating.Remove(instance);
                if (instance.Released && instance.State == FmodInstance.STOPPED) FmodNative.Recycle(instance);
            }
        }

        internal static void LateTick()
        {
            if (Data == null || Quitting) return;
            int frame = Time.frameCount;
            if (lastUpdateFrame != frame) Update();
            if (!RubCompat.VitaHotScriptCuts.s_Fmod || BusesDirty || (Snapshots.Count > 0 && !Lean))
                UpdateBuses();
            if (OnTick != null) OnTick();
            ReconcileStandbyEvents();
            bool anyLate = false;
            for (int i = 0; i < updating.Count; i++)
            {
                if (updating[i].NeedsLateUpdate) { anyLate = true; break; }
            }
            if (!anyLate) return;
            double now = AudioSettings.dspTime;
            float unscaledDt = Time.unscaledDeltaTime;
            lateSnapshot.Clear();
            for (int i = 0; i < updating.Count; i++) lateSnapshot.Add(updating[i]);
            // Traverse newest-first (matching Update() so competing maxInstances=1 starts retain the newer instance),
            // while FlushLateInstance recursively flushes parents before children.
            for (int i = lateSnapshot.Count - 1; i >= 0; i--)
                FlushLateInstance(lateSnapshot[i], now, unscaledDt, frame);
            lateSnapshot.Clear();
            // If flushing a late instance paused or virtualized it, reconcile and flush any newly promoted standby.
            ReconcileStandbyEvents();
            for (int i = updating.Count - 1; i >= 0; i--)
            {
                if (i < updating.Count && updating[i].PendingStart)
                    FlushLateInstance(updating[i], now, unscaledDt, frame);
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
