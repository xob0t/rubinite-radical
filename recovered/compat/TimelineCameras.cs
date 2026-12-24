// Stand-in for Cinemachine's CinemachineMixer playable (CinemachineTrack shots in a Timeline).
//
// Radical runs a PlayableDirector's Activation and Animation tracks natively, but not custom tracks, whose
// behaviour lives in ScriptPlayables of a PlayableGraph. Rubinite's cutscenes frame their shots with
// CinemachineTracks: without them the cutscene keeps the gameplay camera. The RubiniteFixes pass prepends
// TimelineCameras.BrainUpdate(this) to CinemachineBrain.ManualUpdate, so each brain, before it picks its camera,
// does what each CinemachineTrack's mixer does in Unity: for every playing director whose CinemachineTrack is bound
// to it, one camera override per track (in track order, so a later track's shots win), from the first two active
// shots with a camera, the one that started later incoming and weighted by its clip's mix. A shot whose camera
// doesn't resolve is skipped, so a lone outgoing shot fades to the camera under the override, as in Unity.

using System.Collections.Generic;
using Cinemachine;
using UnityEngine;
using UnityEngine.Playables;
using UnityEngine.SceneManagement;
using UnityEngine.Timeline;

namespace RubCompat
{
    public static class TimelineCameras
    {
        sealed class Driven
        {
            public PlayableDirector director;
            public TrackAsset track;
            public CinemachineBrain brain;
            public int overrideId = -1;
            public int pass;
        }

        // Directors are found when a scene loads or unloads (and every RescanFrames, for ones a script
        // instantiates), not by scanning the scene every frame.
        const int RescanFrames = 120;
        // UnityEngine.Timeline.DiscreteTime quantizes Timeline times to 1e-12 s (1 picosecond) ticks.
        // Using Math.Floor(time / DiscreteTick + 0.5) matches Unity's DiscreteTime.DoubleToDiscreteTime
        // for all non-negative times while also rounding negative times symmetrically around 0.
        const double DiscreteTick = 1e-12;
        const double MaxDiscreteTicks = 9223372036854775808.0; // (double)long.MaxValue = 2^63
        static readonly List<PlayableDirector> directors = new List<PlayableDirector>();
        static readonly List<Driven> driven = new List<Driven>();
        static bool hooked, dirty = true;
        static int scannedFrame;
        static int pass;

        internal static void ResetForTests()
        {
            directors.Clear();
            driven.Clear();
            dirty = true;
            scannedFrame = 0;
            pass = 0;
        }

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

        internal static bool IsClipActiveAt(double time, double start, double end, out double evalTime)
        {
            evalTime = time;
            long timeTick, startTick, endTick;
            if (!TryToDiscreteTicks(time, out timeTick) ||
                !TryToDiscreteTicks(start, out startTick) ||
                !TryToDiscreteTicks(end, out endTick))
                return false;
            if (startTick >= endTick)
                return false;
            if (timeTick < startTick || timeTick >= endTick)
                return false;
            evalTime = time < start ? start : time;
            return true;
        }

        public static void BrainUpdate(object brainObject)
        {
            var brain = brainObject as CinemachineBrain;
            if (brain == null) return;
            pass++;
            for (int i = driven.Count - 1; i >= 0; i--)
                if (driven[i].brain == null) driven.RemoveAt(i);  // its brain was destroyed: nothing to give back
            Rescan();
            for (int d = 0; d < directors.Count; d++)
            {
                PlayableDirector director = directors[d];
                if (director == null || !director.isActiveAndEnabled || director.state != PlayState.Playing) continue;
                var timeline = director.playableAsset as TimelineAsset;
                if (timeline == null) continue;
                foreach (TrackAsset t in timeline.GetOutputTracks())
                {
                    var cm = t as CinemachineTrack;
                    if (cm == null || MutedInHierarchy(cm)) continue;
                    if (director.GetGenericBinding(cm) as CinemachineBrain != brain) continue;
                    Mix(director, cm, brain);
                }
            }
            // A director that stopped, was disabled or is gone gives the brain back at once.
            for (int i = driven.Count - 1; i >= 0; i--)
            {
                Driven x = driven[i];
                if (x.brain != brain || x.pass == pass) continue;
                brain.ReleaseCameraOverride(x.overrideId);
                driven.RemoveAt(i);
            }
        }

        static void Rescan()
        {
            if (!hooked)
            {
                hooked = true;
                SceneManager.sceneLoaded += (scene, mode) =>
                {
                    if (!string.Equals(scene.name, "SceneTransition", System.StringComparison.OrdinalIgnoreCase))
                        dirty = true;
                };
                SceneManager.sceneUnloaded += scene =>
                {
                    if (!string.Equals(scene.name, "SceneTransition", System.StringComparison.OrdinalIgnoreCase))
                        dirty = true;
                };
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

        static void Mix(PlayableDirector director, CinemachineTrack track, CinemachineBrain brain)
        {
            double time = director.time;
            ICinemachineCamera camA = null, camB = null;
            double startA = 0, startB = 0;
            float weightA = 0, weightB = 1;
            int active = 0;
            foreach (TimelineClip clip in track.GetClips())
            {
                double evalTime;
                if (!IsClipActiveAt(time, clip.start, clip.end, out evalTime)) continue;
                var shot = clip.asset as CinemachineShot;
                if (shot == null) continue;
                CinemachineVirtualCameraBase vcam = shot.VirtualCamera.Resolve(director);
                if (vcam == null) continue;
                float weight = clip.EvaluateMixIn(evalTime) * clip.EvaluateMixOut(evalTime);
                if (weight <= 0f) continue;
                camA = camB;
                startA = startB;
                weightA = weightB;
                camB = vcam;
                startB = clip.start;
                weightB = weight;
                if (++active == 2)
                {
                    // The shot that started later is the incoming one.
                    if (startB < startA)
                    {
                        ICinemachineCamera c = camA;
                        camA = camB;
                        camB = c;
                        weightB = weightA;
                    }
                    break;
                }
            }
            Driven entry = null;
            for (int i = 0; i < driven.Count; i++)
                if (driven[i].director == director && driven[i].track == track && driven[i].brain == brain) entry = driven[i];
            if (entry == null)
            {
                entry = new Driven { director = director, track = track, brain = brain };
                driven.Add(entry);
            }
            entry.pass = pass;
            entry.overrideId = brain.SetCameraOverride(entry.overrideId, camA, camB, weightB, Time.deltaTime);
        }
    }
}
