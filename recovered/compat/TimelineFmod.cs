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

        // Ruby's Attack1/Attack2 clips pulse Sounds/Ruby_AttackSwing.m_IsActive for 16.7 ms (1 frame at 60 Hz) at t=0.
        // Whenever dt >= 16.7 ms (Vita < 60 fps or RADICAL_FIXED_DT=50), the animator's first sample lands past 16.7 ms
        // and skips OnEnable. Trigger the emitter directly from AttackAction.Enter and clear its ObjectEnable trigger
        // so 60+ fps frames never double-play.
        public static void EnsureAttackSwingSound(PlayerCore player, int attackCount)
        {
            if (player == null || attackCount < 1 || attackCount > 2) return;
            BloodBladeAction bba = player.bloodBladeAction;
            if (bba == null) return;
            StudioEventEmitter emitter = bba.Sound_slashEmitter;
            if (emitter == null) return;
            emitter.EventPlayTrigger = EmitterGameEvent.None;
            emitter.Play();
            emitter.SetParameter("AttackType", bba.isBloodBlade ? 1f : 0f);
        }

        sealed class ActiveClip
        {
            public PlayableDirector Director;
            public FMODEventTrack Track;
            public TimelineClip Clip;
            public FMODEventPlayable Playable;
            public EventInstance Instance;
            public float Volume;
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
                if (director == null || !director.isActiveAndEnabled || director.state != PlayState.Playing) continue;
                var timeline = director.playableAsset as TimelineAsset;
                if (timeline == null) continue;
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
                                    Pass = pass,
                                });
                            }
                            else
                            {
                                entry.Pass = pass;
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
            entry.Instance.release();
            entry.Instance.clearHandle();
        }
    }
}
