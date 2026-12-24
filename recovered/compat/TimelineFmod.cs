// Stand-in for FMOD Studio's FMODEventTrack / FMODEventMixerBehaviour / FMODEventPlayableBehavior in Timelines.
//
// Radical runs a PlayableDirector's Activation and Animation tracks natively, but not custom tracks, whose
// behaviour lives in ScriptPlayables of a PlayableGraph. Rubinite's cutscenes (including GameStartup's logo
// intro and 220+ cutscene tracks) trigger SFX through FMODEventTracks: without this driver those clips stay
// silent. Driven once per frame after DirectorUpdate from FmodRuntime.LateTick.

using System;
using System.Collections.Generic;
using FMOD.Studio;
using FMODUnity;
using UnityEngine;
using UnityEngine.LowLevel;
using UnityEngine.Playables;
using UnityEngine.PlayerLoop;
using UnityEngine.SceneManagement;
using UnityEngine.Timeline;

namespace RubCompat
{
    public static class TimelineFmod
    {
        public static void Install()
        {
            RubFmod.FmodRuntime.OnTick = Update;
            EnsureSceneHooks();
            HookPlayerLoop();
        }

        sealed class ActiveClip
        {
            public PlayableDirector Director;
            public FMODEventTrack Track;
            public TimelineClip Clip;
            public FMODEventPlayable Playable;
            public EventInstance Instance;
            public float Volume;
            public double LastTime;
            public double LastDsp;
            public double ClampDriftSec;
            public double HoldRemaining;
            public int EventLengthMs;
            public bool Paused;
            public bool HadNonUnitSpeed;
            public bool Crossed;
            public int Pass;
        }

        sealed class DirectorState
        {
            public bool HasPrevTime;
            public double PrevTime;
            public int HoldUntilFrame;
            public int LastNotifyPlayFrame;
            public bool Preloaded;
            public bool PreloadedInactive;
            public bool SubscribedPlayed;
        }

        sealed class BeforeDirectorUpdateMarker { }

        const int RescanFrames = 60;
        const double LongClipDurationSec = 3.0;
        const double ShortClipDurationSec = 1.0;
        const double NormalEntryNoSeekSec = 0.25;
        const double ClampDriftThresholdSec = 0.12;
        const int DriftResyncThresholdMs = 120;
        // UnityEngine.Timeline.DiscreteTime quantizes Timeline times to 1e-12 s (1 picosecond) ticks.
        const double DiscreteTick = 1e-12;
        const double MaxDiscreteTicks = 9223372036854775808.0; // (double)long.MaxValue = 2^63

        static readonly List<PlayableDirector> directors = new List<PlayableDirector>();
        static readonly List<ActiveClip> active = new List<ActiveClip>();
        static readonly Dictionary<int, DirectorState> states = new Dictionary<int, DirectorState>();
        static bool hooked, dirty = true;
        static int scannedFrame = -RescanFrames;
        static int pass;
        static int directorPassStartedFrame = -1;
        static bool loopInstalled;
        static int loopInstallTries;

        internal static bool TryToDiscreteTicks(double time, out long ticks)
        {
            if (double.IsNaN(time) || double.IsInfinity(time))
            {
                ticks = 0;
                return false;
            }
            double scaled = System.Math.Floor(time / DiscreteTick + 0.5);
            if (!(scaled < MaxDiscreteTicks && scaled > -MaxDiscreteTicks))
            {
                ticks = 0;
                return false;
            }
            ticks = (long)scaled;
            return true;
        }

        internal static void ResetForTests()
        {
            directors.Clear();
            active.Clear();
            states.Clear();
            dirty = true;
            scannedFrame = -RescanFrames;
            pass = 0;
            directorPassStartedFrame = -1;
            loopInstalled = false;
            loopInstallTries = 0;
        }

        internal static void NoteDirectorPassStarting()
        {
            directorPassStartedFrame = Time.frameCount;
        }

        // Called from CutSceneController.Awake (via RubiniteFixes) so dynamically instantiated cutscenes
        // are registered immediately without waiting for the periodic fallback rescan.
        public static void RegisterDirector(PlayableDirector director)
        {
            if (director == null) return;
            AddDirector(director);
        }

        // Called from CutSceneController.StartCutScene (via RubiniteFixes) before transition masks or Play(),
        // so cutscene clips start loading immediately (including during fade-to-black transitions).
        public static void PrepareCutScene(Component controller)
        {
            if (controller == null) return;
            PlayableDirector director = controller.GetComponent<PlayableDirector>();
            if (director != null) PrepareDirector(director);
        }

        public static void PrepareDirector(PlayableDirector director)
        {
            if (director == null) return;
            AddDirector(director);
            PreloadDirector(director, false);
        }

        // Wraps PlayableDirector.Play() callsites (via RubiniteFixes) so newly started directors register,
        // preload immediately, and align t==0 clips with their first visually evaluated frame.
        public static void PlayDirector(PlayableDirector director)
        {
            if (director == null) return;
            NotifyPlay(director);
            director.Play();
        }

        internal static void NotifyPlay(PlayableDirector director)
        {
            if (director == null) return;
            AddDirector(director);
            // Same-frame Stop()+Play() or restart: tear down any stale active entries before the next tick.
            StopDirectorClips(director);
            DirectorState st = GetState(director);
            int frame = Time.frameCount;
            st.HasPrevTime = false;
            st.LastNotifyPlayFrame = frame;
            // Radical's director_play() sets hold_pass = g_director_pass + 1. If DirectorUpdate has already
            // started (or finished) on this frame (e.g. from another director's stopped callback or LateUpdate),
            // this director will not be visually evaluated until the next frame.
            if (directorPassStartedFrame == frame && director.timeUpdateMode != DirectorUpdateMode.Manual)
                st.HoldUntilFrame = frame + 1;
            else
                st.HoldUntilFrame = 0;
            PreloadDirector(director, false);
        }

        static void OnDirectorPlayed(PlayableDirector director)
        {
            if (director == null) return;
            AddDirector(director);
            DirectorState st = GetState(director);
            int frame = Time.frameCount;
            if (st.LastNotifyPlayFrame == frame) return;
            // Play() restarts at initialTime (unlike Resume() on a paused director): drop stale active entries.
            if (!HasPausedDirectorClips(director))
                StopDirectorClips(director);
            st.HasPrevTime = false;
            if (!director.playOnAwake && directorPassStartedFrame == frame &&
                director.timeUpdateMode != DirectorUpdateMode.Manual)
                st.HoldUntilFrame = frame + 1;
            else
                st.HoldUntilFrame = 0;
            PreloadDirector(director, false);
        }

        internal static void Update()
        {
            if (RubFmod.FmodRuntime.Quitting || RubFmod.FmodRuntime.Data == null) return;
            CheckPlayerLoop();
            pass++;
            Rescan();
            double nowDsp = AudioSettings.dspTime;
            int frame = Time.frameCount;
            for (int d = 0; d < directors.Count; d++)
            {
                PlayableDirector director = directors[d];
                if (director == null) continue;
                DirectorState st = GetState(director);
                if (!director.isActiveAndEnabled)
                {
                    st.HasPrevTime = false;
                    st.HoldUntilFrame = 0;
                    continue;
                }
                bool playing = director.state == PlayState.Playing;
                bool paused = !playing
                    ? director.playableGraph.IsValid()
                    : IsDirectorPaused(director);
                if (!playing && !paused)
                {
                    st.HasPrevTime = false;
                    st.HoldUntilFrame = 0;
                    continue;
                }
                var timeline = director.playableAsset as TimelineAsset;
                if (timeline == null) continue;
                if (!st.Preloaded) PreloadDirector(director, false);
                if (paused)
                {
                    PauseDirectorClips(director);
                    continue;
                }
                double time = director.time;
                if (st.HoldUntilFrame > 0)
                {
                    if (frame < st.HoldUntilFrame && time <= director.initialTime + 1e-6)
                        continue;
                    st.HoldUntilFrame = 0;
                }

                double rootSpeed = GetRootSpeed(director);
                bool hadPrev = st.HasPrevTime;
                double prevTime = st.PrevTime;
                double delta = time - prevTime;
                double expectedDt = (director.timeUpdateMode == DirectorUpdateMode.UnscaledGameTime
                    ? (double)Time.unscaledDeltaTime
                    : (double)Time.deltaTime) * System.Math.Max(0.0, rootSpeed);
                double maxStep = expectedDt > 0.0 ? expectedDt + 0.05 : 0.5;
                bool steppedForward = hadPrev && delta > 0.0 && delta <= maxStep;
                double dirDur = director.duration;
                bool wrappedForward = hadPrev && time < prevTime &&
                    director.extrapolationMode == DirectorWrapMode.Loop &&
                    dirDur > 0.0 && prevTime <= dirDur + 1e-4 && rootSpeed > 0.0;
                if (wrappedForward)
                {
                    double wrapDelta = (dirDur - prevTime) + time;
                    if (wrapDelta <= 0.0 || wrapDelta > maxStep) wrappedForward = false;
                }
                bool nonUnitOnEntry =
                    director.timeUpdateMode != DirectorUpdateMode.Manual &&
                    director.timeUpdateMode != DirectorUpdateMode.UnscaledGameTime &&
                    ((Time.timeScale > 0f && Mathf.Abs(Time.timeScale - 1f) >= 1e-4f) ||
                     System.Math.Abs(rootSpeed - 1.0) >= 1e-4);

                long timeTick = 0, prevTick = 0, dirDurTick = 0;
                bool hasTimeTick = TryToDiscreteTicks(time, out timeTick);
                bool hasPrevTick = hadPrev && TryToDiscreteTicks(prevTime, out prevTick);
                bool hasDirDurTick = TryToDiscreteTicks(dirDur, out dirDurTick);

                foreach (TrackAsset t in timeline.GetOutputTracks())
                {
                    var track = t as FMODEventTrack;
                    if (track == null || MutedInHierarchy(track)) continue;
                    float volume = track.template != null ? track.template.volume : 1f;
                    GameObject target = director.GetGenericBinding(track) as GameObject;
                    foreach (TimelineClip clip in track.GetClips())
                    {
                        var playable = clip.asset as FMODEventPlayable;
                        if (playable == null || playable.EventReference.IsNull) continue;
                        ActiveClip entry = FindActive(director, track, clip);
                        double duration = clip.end - clip.start;
                        long startTick = 0, endTick = 0;
                        bool hasClipTicks = hasTimeTick &&
                            TryToDiscreteTicks(clip.start, out startTick) &&
                            TryToDiscreteTicks(clip.end, out endTick) &&
                            startTick < endTick;
                        if (hasClipTicks && timeTick >= startTick && timeTick < endTick)
                        {
                            double evalTime = time < clip.start ? clip.start : time;
                            if (entry == null)
                            {
                                double offset = evalTime - clip.start;
                                bool crossedStart = (steppedForward && hasPrevTick && prevTick < startTick) ||
                                    (wrappedForward && startTick >= 0 && startTick <= timeTick);
                                double startOffset;
                                if ((crossedStart && (duration < ShortClipDurationSec || offset < NormalEntryNoSeekSec)) ||
                                    (!crossedStart && duration < ShortClipDurationSec && offset < NormalEntryNoSeekSec))
                                    startOffset = 0.0;
                                else
                                    startOffset = offset;
                                int eventLenMs;
                                EventInstance inst = StartClip(playable, target, volume, startOffset, out eventLenMs);
                                active.Add(new ActiveClip
                                {
                                    Director = director,
                                    Track = track,
                                    Clip = clip,
                                    Playable = playable,
                                    Instance = inst,
                                    Volume = volume,
                                    LastTime = time,
                                    LastDsp = nowDsp,
                                    EventLengthMs = eventLenMs,
                                    HadNonUnitSpeed = nonUnitOnEntry,
                                    Paused = false,
                                    Pass = pass,
                                });
                            }
                            else
                            {
                                entry.Pass = pass;
                                entry.Crossed = false;
                                bool resumedNow = false;
                                if (entry.Paused)
                                {
                                    resumedNow = true;
                                    entry.Paused = false;
                                    entry.ClampDriftSec = 0.0;
                                    if (entry.Instance.isValid())
                                    {
                                        if (time < entry.LastTime - 0.05 || time - entry.LastTime > 0.5)
                                        {
                                            int posMs = System.Math.Max(0, (int)((evalTime - clip.start) * 1000.0));
                                            if (entry.EventLengthMs <= 0 || posMs < entry.EventLengthMs - 100)
                                                entry.Instance.setTimelinePosition(posMs);
                                        }
                                        entry.Instance.setPaused(false);
                                    }
                                }
                                if (!resumedNow)
                                    CheckClampDrift(director, entry, clip, time, nowDsp, rootSpeed);
                                entry.LastTime = time;
                                entry.LastDsp = nowDsp;
                                if (entry.Volume != volume)
                                {
                                    entry.Volume = volume;
                                    if (entry.Instance.isValid()) entry.Instance.setVolume(volume);
                                }
                                UpdateParameterLinks(entry);
                            }
                        }
                        else if (entry == null && hasClipTicks &&
                            ((steppedForward && hasPrevTick && prevTick < startTick && endTick <= timeTick) ||
                             (wrappedForward && ((hasPrevTick && prevTick < startTick && hasDirDurTick && startTick < dirDurTick) ||
                                                 (startTick >= 0 && endTick <= timeTick)))))
                        {
                            // Slow frame (or loop wrap) jumped completely across a short clip: trigger from start
                            // instead of silently skipping it, and hold for its authored duration so loops cannot leak.
                            int eventLenMs;
                            EventInstance inst = StartClip(playable, target, volume, 0.0, out eventLenMs);
                            active.Add(new ActiveClip
                            {
                                Director = director,
                                Track = track,
                                Clip = clip,
                                Playable = playable,
                                Instance = inst,
                                Volume = volume,
                                LastTime = time,
                                LastDsp = nowDsp,
                                EventLengthMs = eventLenMs,
                                HadNonUnitSpeed = nonUnitOnEntry,
                                Crossed = true,
                                HoldRemaining = System.Math.Max(0.05, duration),
                                Paused = false,
                                Pass = pass,
                            });
                        }
                        else if (entry != null && entry.Crossed)
                        {
                            if (entry.Paused)
                            {
                                entry.Paused = false;
                                if (entry.Instance.isValid()) entry.Instance.setPaused(false);
                            }
                            double step = Time.unscaledDeltaTime > 0f ? (double)Time.unscaledDeltaTime : (1.0 / 60.0);
                            entry.HoldRemaining -= step;
                            if (entry.HoldRemaining > 0.0)
                            {
                                entry.Pass = pass;
                                if (entry.Volume != volume)
                                {
                                    entry.Volume = volume;
                                    if (entry.Instance.isValid()) entry.Instance.setVolume(volume);
                                }
                                UpdateParameterLinks(entry);
                            }
                            else
                            {
                                StopClip(entry, false);
                                active.Remove(entry);
                            }
                        }
                        else if (entry != null)
                        {
                            StopClip(entry, false);
                            active.Remove(entry);
                        }
                    }
                }
                st.HasPrevTime = true;
                st.PrevTime = time;
            }
            // Director stopped, disabled, or destroyed: OnGraphStop stops active instances immediately.
            for (int i = active.Count - 1; i >= 0; i--)
            {
                if (active[i].Pass == pass) continue;
                StopClip(active[i], true);
                active.RemoveAt(i);
            }
        }

        static void CheckClampDrift(PlayableDirector director, ActiveClip entry, TimelineClip clip,
            double time, double nowDsp, double rootSpeed)
        {
            if (director.timeUpdateMode == DirectorUpdateMode.Manual ||
                director.timeUpdateMode == DirectorUpdateMode.UnscaledGameTime)
                return;
            // Menu pause sets Time.timeScale == 0 while pausing FMOD buses too; keep audio/timeline aligned.
            if (Time.timeScale == 0f) return;
            if (Mathf.Abs(Time.timeScale - 1f) >= 1e-4f || System.Math.Abs(rootSpeed - 1.0) >= 1e-4)
            {
                // Preserve intentional slow-motion (ChangeCutSceneSpeed) and dialogue holds (WaitForDialogueSystem).
                entry.HadNonUnitSpeed = true;
                entry.ClampDriftSec = 0.0;
                return;
            }
            if (clip.end - clip.start < LongClipDurationSec || entry.HadNonUnitSpeed || !entry.Instance.isValid())
                return;

            double dirStep = time - entry.LastTime;
            if (dirStep < 0.0)
            {
                entry.ClampDriftSec = 0.0;
                return;
            }
            double dspStep = nowDsp - entry.LastDsp;
            double unscaledStep = (double)Time.unscaledDeltaTime;
            // Only accumulate drift on frames where deltaTime was genuinely clamped (maximumDeltaTime or scene load).
            if (unscaledStep > (double)Time.deltaTime + 0.005 || dspStep > (double)Time.deltaTime + 0.02)
            {
                double wallStep = System.Math.Max(dspStep, unscaledStep);
                entry.ClampDriftSec += (wallStep - dirStep);
            }
            if (System.Math.Abs(entry.ClampDriftSec) <= ClampDriftThresholdSec) return;

            int targetMs = System.Math.Max(0, (int)((time - clip.start) * 1000.0));
            if (entry.EventLengthMs <= 0 || targetMs < entry.EventLengthMs - 100)
            {
                int curPosMs;
                if (entry.Instance.getTimelinePosition(out curPosMs) == FMOD.RESULT.OK &&
                    System.Math.Abs(curPosMs - targetMs) > DriftResyncThresholdMs)
                {
                    entry.Instance.setTimelinePosition(targetMs);
                }
            }
            entry.ClampDriftSec = 0.0;
        }

        // Matches real FMODUnity (FMODEventMixerBehaviour.ProcessFrame): never pauses on root.GetSpeed() == 0
        // (WaitForDialogueSystem / WaitForInput / DummyPlayer intentionally keep audio running while holding the
        // timeline; real pause menus pause FMOD buses via TimeScaleManager -> AudioManager_Fmod.setPause).
        static bool IsDirectorPaused(PlayableDirector director)
        {
            if (director.state != PlayState.Playing) return true;
            PlayableGraph graph = director.playableGraph;
            if (graph.IsValid() && graph.GetRootPlayableCount() > 0)
            {
                Playable root = graph.GetRootPlayable(0);
                if (root.IsValid() && root.GetPlayState() == PlayState.Paused)
                    return true;
            }
            return false;
        }

        static double GetRootSpeed(PlayableDirector director)
        {
            PlayableGraph graph = director.playableGraph;
            if (graph.IsValid() && graph.GetRootPlayableCount() > 0)
            {
                Playable root = graph.GetRootPlayable(0);
                if (root.IsValid()) return root.GetSpeed();
            }
            return 1.0;
        }

        static void PauseDirectorClips(PlayableDirector director)
        {
            for (int i = 0; i < active.Count; i++)
            {
                ActiveClip entry = active[i];
                if (entry.Director != director) continue;
                entry.Pass = pass;
                if (!entry.Paused)
                {
                    entry.Paused = true;
                    if (entry.Instance.isValid()) entry.Instance.setPaused(true);
                }
            }
        }

        static bool HasPausedDirectorClips(PlayableDirector director)
        {
            for (int i = 0; i < active.Count; i++)
                if (active[i].Director == director && active[i].Paused) return true;
            return false;
        }

        static void StopDirectorClips(PlayableDirector director)
        {
            for (int i = active.Count - 1; i >= 0; i--)
            {
                if (active[i].Director != director) continue;
                StopClip(active[i], true);
                active.RemoveAt(i);
            }
        }

        static DirectorState GetState(PlayableDirector director)
        {
            int id = director.GetInstanceID();
            DirectorState st;
            if (!states.TryGetValue(id, out st))
            {
                st = new DirectorState();
                states[id] = st;
            }
            return st;
        }

        static void AddDirector(PlayableDirector director)
        {
            int id = director.GetInstanceID();
            bool exists = false;
            for (int i = 0; i < directors.Count; i++)
            {
                if (directors[i] != null && directors[i].GetInstanceID() == id)
                {
                    exists = true;
                    break;
                }
            }
            if (!exists)
            {
                directors.Add(director);
                directors.Sort((a, b) =>
                {
                    int aid = a != null ? a.GetInstanceID() : int.MaxValue;
                    int bid = b != null ? b.GetInstanceID() : int.MaxValue;
                    return aid.CompareTo(bid);
                });
            }
            DirectorState st = GetState(director);
            if (!st.SubscribedPlayed)
            {
                st.SubscribedPlayed = true;
                director.played += OnDirectorPlayed;
            }
        }

        static void EnsureSceneHooks()
        {
            if (hooked) return;
            hooked = true;
            SceneManager.sceneLoaded += (scene, mode) =>
            {
                if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                    return;
                dirty = true;
                if (!RubFmod.FmodRuntime.Quitting && RubFmod.FmodRuntime.Data != null)
                    Rescan();
            };
            SceneManager.sceneUnloaded += scene =>
            {
                if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                    return;
                dirty = true;
                PruneStates();
            };
        }

        static void PruneStates()
        {
            var live = new HashSet<int>();
            for (int i = directors.Count - 1; i >= 0; i--)
            {
                if (directors[i] == null) directors.RemoveAt(i);
                else live.Add(directors[i].GetInstanceID());
            }
            if (states.Count == live.Count) return;
            var dead = new List<int>();
            foreach (int id in states.Keys)
                if (!live.Contains(id)) dead.Add(id);
            for (int i = 0; i < dead.Count; i++) states.Remove(dead[i]);
        }

        static void Rescan()
        {
            EnsureSceneHooks();
            int frame = Time.frameCount;
            if (!dirty && frame - scannedFrame < RescanFrames) return;
            dirty = false;
            scannedFrame = frame;
            directors.Clear();
            PlayableDirector[] found = UnityEngine.Object.FindObjectsByType<PlayableDirector>(
                FindObjectsInactive.Include, FindObjectsSortMode.None);
            for (int i = 0; i < found.Length; i++)
            {
                PlayableDirector dir = found[i];
                if (dir == null) continue;
                directors.Add(dir);
                DirectorState st = GetState(dir);
                if (!st.SubscribedPlayed)
                {
                    st.SubscribedPlayed = true;
                    dir.played += OnDirectorPlayed;
                }
            }
            directors.Sort((a, b) => a.GetInstanceID().CompareTo(b.GetInstanceID()));
            PruneStates();
            PreloadSceneDirectors();
        }

        static void PreloadSceneDirectors()
        {
            if (RubFmod.FmodRuntime.Quitting || RubFmod.FmodRuntime.Data == null) return;
            // Preload active / playOnAwake directors first without budget restriction, then inactive directors
            // within the Vita memory budget so a large hub scene cannot exhaust ClipAudio memory.
            for (int i = 0; i < directors.Count; i++)
            {
                PlayableDirector dir = directors[i];
                if (dir == null) continue;
                if (dir.isActiveAndEnabled && (dir.playOnAwake || dir.state == PlayState.Playing))
                    PreloadDirector(dir, false);
            }
            for (int i = 0; i < directors.Count; i++)
            {
                PlayableDirector dir = directors[i];
                if (dir == null) continue;
                DirectorState st = GetState(dir);
                if (!st.Preloaded && !st.PreloadedInactive)
                    PreloadDirector(dir, true);
            }
        }

        static void PreloadDirector(PlayableDirector director, bool respectBudget)
        {
            if (director == null || RubFmod.FmodRuntime.Quitting || RubFmod.FmodRuntime.Data == null) return;
            DirectorState st = GetState(director);
            if (st.Preloaded) return;
            if (respectBudget && st.PreloadedInactive) return;
            var timeline = director.playableAsset as TimelineAsset;
            if (timeline == null) return;

            int sceneHandle = director.gameObject != null ? (int)director.gameObject.scene.handle : 0;
            foreach (TrackAsset t in timeline.GetOutputTracks())
            {
                if (t == null || MutedInHierarchy(t)) continue;
                var fmodTrack = t as FMODEventTrack;
                if (fmodTrack != null)
                {
                    foreach (TimelineClip clip in fmodTrack.GetClips())
                    {
                        var playable = clip.asset as FMODEventPlayable;
                        if (playable == null || playable.EventReference.IsNull) continue;
                        PreloadEventRef(playable.EventReference, sceneHandle, respectBudget);
                    }
                    continue;
                }
                if (t is ActivationTrack || t is AnimationTrack)
                {
                    UnityEngine.Object bound = director.GetGenericBinding(t);
                    GameObject go = bound as GameObject;
                    if (go == null)
                    {
                        Component comp = bound as Component;
                        if (comp != null) go = comp.gameObject;
                    }
                    if (go == null) continue;
                    StudioEventEmitter[] emitters = go.GetComponentsInChildren<StudioEventEmitter>(true);
                    if (emitters == null) continue;
                    for (int e = 0; e < emitters.Length; e++)
                    {
                        StudioEventEmitter em = emitters[e];
                        if (em == null || em.EventReference.IsNull) continue;
                        PreloadEventRef(em.EventReference, sceneHandle, respectBudget);
                    }
                }
            }
            if (respectBudget) st.PreloadedInactive = true;
            else st.Preloaded = true;
        }

        static void PreloadEventRef(EventReference evRef, int sceneHandle, bool respectBudget)
        {
            try
            {
                EventDescription desc = RuntimeManager.GetEventDescription(evRef);
                if (desc.isValid())
                    RubFmod.FmodNative.PreloadEventDescription(desc.handle, sceneHandle, respectBudget);
            }
            catch (Exception)
            {
                // Ignore missing/unauthored event references during background preload.
            }
        }

        static void CheckPlayerLoop()
        {
            if (!loopInstalled) return;
            if (directorPassStartedFrame == Time.frameCount) return;
            loopInstalled = false;
            HookPlayerLoop();
        }

        static void HookPlayerLoop()
        {
            if (loopInstallTries >= 3) return;
            try
            {
                PlayerLoopSystem root = PlayerLoop.GetCurrentPlayerLoop();
                PlayerLoopSystem[] groups = root.subSystemList;
                if (groups == null) return;
                for (int i = 0; i < groups.Length; i++)
                {
                    if (groups[i].type != typeof(UnityEngine.PlayerLoop.Update)) continue;
                    PlayerLoopSystem[] sub = groups[i].subSystemList;
                    int len = sub != null ? sub.Length : 0;
                    int at = len;
                    for (int j = 0; j < len; j++)
                    {
                        if (sub[j].type == typeof(BeforeDirectorUpdateMarker))
                        {
                            loopInstalled = true;
                            return;
                        }
                        if (sub[j].type == typeof(UnityEngine.PlayerLoop.Update.DirectorUpdate)) at = j;
                    }
                    loopInstallTries++;
                    PlayerLoopSystem[] next = new PlayerLoopSystem[len + 1];
                    for (int j = 0, k = 0; j <= len; j++)
                    {
                        if (j == at)
                            next[j] = new PlayerLoopSystem
                            {
                                type = typeof(BeforeDirectorUpdateMarker),
                                updateDelegate = NoteDirectorPassStarting,
                            };
                        else
                            next[j] = sub[k++];
                    }
                    groups[i].subSystemList = next;
                    root.subSystemList = groups;
                    PlayerLoop.SetPlayerLoop(root);
                    loopInstalled = true;
                    return;
                }
            }
            catch (Exception)
            {
                loopInstallTries = 3;
                // PlayerLoop unavailable (e.g. minimal standalone test stub); fall back gracefully.
            }
        }

        static bool MutedInHierarchy(TrackAsset track)
        {
            for (TrackAsset t = track; t != null; t = t.parent as TrackAsset)
                if (t.muted) return true;
            return false;
        }

        static ActiveClip FindActive(PlayableDirector director, FMODEventTrack track, TimelineClip clip)
        {
            for (int i = 0; i < active.Count; i++)
                if (active[i].Director == director && active[i].Track == track && active[i].Clip == clip)
                    return active[i];
            return null;
        }

        static EventInstance StartClip(FMODEventPlayable playable, GameObject target, float volume,
            double offsetSec, out int eventLenMs)
        {
            EventDescription desc = RuntimeManager.GetEventDescription(playable.EventReference);
            desc.getLength(out eventLenMs);
            playable.LinkParameters(desc);
            EventInstance inst = RuntimeManager.CreateInstance(playable.EventReference);
            if (target != null)
            {
                Rigidbody2D rb2d = target.GetComponent<Rigidbody2D>();
                if (rb2d != null) RuntimeManager.AttachInstanceToGameObject(inst, target, rb2d);
                else RuntimeManager.AttachInstanceToGameObject(inst, target);
            }
            else
            {
                inst.set3DAttributes(RuntimeUtils.To3DAttributes(Vector3.zero));
            }
            if (playable.Parameters != null)
            {
                for (int i = 0; i < playable.Parameters.Length; i++)
                    inst.setParameterByID(playable.Parameters[i].ID, playable.Parameters[i].Value);
            }
            inst.setVolume(volume);
            int startMs = (int)(offsetSec * 1000.0);
            if (startMs > 0 && (eventLenMs <= 0 || startMs < eventLenMs - 100))
                inst.setTimelinePosition(startMs);
            inst.start();
            return inst;
        }

        static void UpdateParameterLinks(ActiveClip entry)
        {
            if (!entry.Instance.isValid() || entry.Playable == null || entry.Playable.Template == null) return;
            List<ParameterAutomationLink> links = entry.Playable.Template.ParameterLinks;
            if (links == null || links.Count == 0) return;
            for (int i = 0; i < links.Count; i++)
            {
                float val = entry.Playable.Template.ParameterAutomation.GetValue(links[i].Slot);
                entry.Instance.setParameterByID(links[i].ID, val);
            }
        }

        static void StopClip(ActiveClip entry, bool graphStop)
        {
            if (!entry.Instance.isValid()) return;
            if (graphStop)
            {
                entry.Instance.stop(FMOD.Studio.STOP_MODE.IMMEDIATE);
            }
            else if (entry.Playable != null && entry.Playable.StopType != FMODUnity.STOP_MODE.None)
            {
                entry.Instance.stop(entry.Playable.StopType == FMODUnity.STOP_MODE.Immediate
                    ? FMOD.Studio.STOP_MODE.IMMEDIATE
                    : FMOD.Studio.STOP_MODE.ALLOWFADEOUT);
            }
            else if (entry.Paused)
            {
                entry.Instance.setPaused(false);
            }
            entry.Instance.release();
            entry.Instance.clearHandle();
        }
    }
}
