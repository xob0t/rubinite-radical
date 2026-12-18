// Stand-in for FMOD Studio's FMODEventTrack / FMODEventMixerBehaviour / FMODEventPlayableBehavior in Timelines.
//
// Radical runs a PlayableDirector's Activation and Animation tracks natively, but not custom tracks, whose
// behaviour lives in ScriptPlayables of a PlayableGraph. Rubinite's cutscenes (including GameStartup's logo
// intro and 220+ cutscene tracks) trigger SFX through FMODEventTracks: without this driver those clips stay
// silent. Modeled on TimelineCameras.cs, called every frame from FmodRuntime.Update / FmodRuntime.LateTick.

using System.Collections.Generic;
using FMOD.Studio;
using FMODUnity;
using UnityEngine;
using UnityEngine.Playables;
using UnityEngine.SceneManagement;
using UnityEngine.Timeline;

namespace RubCompat
{
    public static class TimelineFmod
    {
        public static void Install()
        {
            RubFmod.FmodRuntime.OnTick = Update;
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
            public bool Paused;
            public int Pass;
        }

        const int RescanFrames = 60;
        static readonly List<PlayableDirector> directors = new List<PlayableDirector>();
        static readonly List<ActiveClip> active = new List<ActiveClip>();
        static bool hooked, dirty = true;
        static int scannedFrame = -RescanFrames;
        static int pass;

        internal static void Update()
        {
            if (RubFmod.FmodRuntime.Quitting || RubFmod.FmodRuntime.Data == null) return;
            pass++;
            Rescan();
            for (int d = 0; d < directors.Count; d++)
            {
                PlayableDirector director = directors[d];
                if (director == null || !director.isActiveAndEnabled) continue;
                bool playing = director.state == PlayState.Playing;
                bool paused = !playing
                    ? director.playableGraph.IsValid()
                    : IsDirectorPaused(director);
                if (!playing && !paused) continue;
                var timeline = director.playableAsset as TimelineAsset;
                if (timeline == null) continue;
                if (paused)
                {
                    PauseDirectorClips(director);
                    continue;
                }
                double time = director.time;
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
                        if (time >= clip.start && time < clip.end)
                        {
                            if (entry == null)
                            {
                                EventInstance inst = StartClip(playable, target, volume, time - clip.start);
                                active.Add(new ActiveClip
                                {
                                    Director = director,
                                    Track = track,
                                    Clip = clip,
                                    Playable = playable,
                                    Instance = inst,
                                    Volume = volume,
                                    LastTime = time,
                                    Paused = false,
                                    Pass = pass,
                                });
                            }
                            else
                            {
                                entry.Pass = pass;
                                if (entry.Paused)
                                {
                                    entry.Paused = false;
                                    if (entry.Instance.isValid())
                                    {
                                        if (time < entry.LastTime - 0.05 || time - entry.LastTime > 0.5)
                                        {
                                            int posMs = System.Math.Max(0, (int)((time - clip.start) * 1000.0));
                                            entry.Instance.setTimelinePosition(posMs);
                                        }
                                        entry.Instance.setPaused(false);
                                    }
                                }
                                entry.LastTime = time;
                                if (entry.Volume != volume)
                                {
                                    entry.Volume = volume;
                                    if (entry.Instance.isValid()) entry.Instance.setVolume(volume);
                                }
                                UpdateParameterLinks(entry);
                            }
                        }
                        else if (entry != null)
                        {
                            StopClip(entry, false);
                            active.Remove(entry);
                        }
                    }
                }
            }
            // Director stopped, disabled, or destroyed: OnGraphStop stops active instances immediately.
            for (int i = active.Count - 1; i >= 0; i--)
            {
                if (active[i].Pass == pass) continue;
                StopClip(active[i], true);
                active.RemoveAt(i);
            }
        }

        static bool IsDirectorPaused(PlayableDirector director)
        {
            if (director.state != PlayState.Playing) return true;
            PlayableGraph graph = director.playableGraph;
            if (graph.IsValid() && graph.GetRootPlayableCount() > 0)
            {
                Playable root = graph.GetRootPlayable(0);
                if (root.IsValid())
                {
                    if (root.GetPlayState() == PlayState.Paused) return true;
                    if (System.Math.Abs(root.GetSpeed()) < 1e-6) return true;
                }
            }
            return false;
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

        static void Rescan()
        {
            if (!hooked)
            {
                hooked = true;
                SceneManager.sceneLoaded += (scene, mode) => dirty = true;
                SceneManager.sceneUnloaded += scene => dirty = true;
            }
            int frame = Time.frameCount;
            if (!dirty && frame - scannedFrame < RescanFrames) return;
            dirty = false;
            scannedFrame = frame;
            directors.Clear();
            directors.AddRange(Object.FindObjectsByType<PlayableDirector>(FindObjectsInactive.Include, FindObjectsSortMode.None));
            directors.Sort((a, b) => a.GetInstanceID().CompareTo(b.GetInstanceID()));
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

        static EventInstance StartClip(FMODEventPlayable playable, GameObject target, float volume, double offsetSec)
        {
            EventDescription desc = RuntimeManager.GetEventDescription(playable.EventReference);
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
            if (startMs > 0) inst.setTimelinePosition(startMs);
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
