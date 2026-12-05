// Stand-in for Cinemachine's CinemachineMixer playable (CinemachineTrack shots in a Timeline).
//
// Radical runs a PlayableDirector's Activation and Animation tracks natively, but not custom tracks, whose
// behaviour lives in ScriptPlayables of a PlayableGraph. Rubinite's cutscenes frame their shots with
// CinemachineTracks: without them the cutscene keeps the gameplay camera (the Prologue's opening stays zoomed on
// the player instead of showing the tree). The RubiniteFixes pass prepends TimelineCameras.BrainUpdate(this) to
// CinemachineBrain.ManualUpdate, so each brain, before it picks its camera, asks the playing directors which
// shots their CinemachineTracks bound to it show now and takes them as its camera override, as the mixer's
// ProcessFrame does (the first two active shots in track order, the later one weighted by its clip's mix).

using System.Collections.Generic;
using Cinemachine;
using UnityEngine;
using UnityEngine.Playables;
using UnityEngine.Timeline;

namespace RubCompat
{
    public static class TimelineCameras
    {
        sealed class Driven
        {
            public PlayableDirector director;
            public CinemachineBrain brain;
            public int overrideId = -1;
            public int frame;
        }

        static readonly List<Driven> driven = new List<Driven>();
        static readonly List<CinemachineTrack> tracks = new List<CinemachineTrack>();
        static PlayableDirector[] directors = new PlayableDirector[0];
        static int scannedFrame = -1;

        public static void BrainUpdate(object brainObject)
        {
            var brain = brainObject as CinemachineBrain;
            if (brain == null) return;
            int frame = Time.frameCount;
            if (scannedFrame != frame)
            {
                scannedFrame = frame;
                directors = Object.FindObjectsByType<PlayableDirector>(FindObjectsSortMode.None);
            }
            for (int d = 0; d < directors.Length; d++)
            {
                PlayableDirector director = directors[d];
                if (director == null || director.state != PlayState.Playing) continue;
                var timeline = director.playableAsset as TimelineAsset;
                if (timeline == null) continue;
                tracks.Clear();
                foreach (TrackAsset t in timeline.GetOutputTracks())
                {
                    var cm = t as CinemachineTrack;
                    if (cm != null && !cm.muted && director.GetGenericBinding(cm) as CinemachineBrain == brain)
                        tracks.Add(cm);
                }
                if (tracks.Count == 0) continue;
                Mix(director, brain, frame);
            }
            // Directors that stopped (or are gone) give the brain back.
            for (int i = driven.Count - 1; i >= 0; i--)
            {
                Driven x = driven[i];
                if (x.brain != brain || x.frame == frame) continue;
                if (x.brain != null) x.brain.ReleaseCameraOverride(x.overrideId);
                driven.RemoveAt(i);
            }
        }

        static void Mix(PlayableDirector director, CinemachineBrain brain, int frame)
        {
            double time = director.time;
            ICinemachineCamera camA = null, camB = null;
            float weightB = 1f;
            int active = 0;
            for (int t = 0; t < tracks.Count && active < 2; t++)
            {
                foreach (TimelineClip clip in tracks[t].GetClips())
                {
                    if (time < clip.start || time >= clip.end) continue;
                    var shot = clip.asset as CinemachineShot;
                    if (shot == null) continue;
                    CinemachineVirtualCameraBase vcam = shot.VirtualCamera.Resolve(director);
                    if (vcam == null) continue;
                    float weight = clip.EvaluateMixIn(time) * clip.EvaluateMixOut(time);
                    if (weight <= 0f) continue;
                    camA = camB;
                    camB = vcam;
                    weightB = weight;
                    if (++active == 2) break;
                }
            }
            Driven entry = null;
            for (int i = 0; i < driven.Count; i++)
                if (driven[i].director == director && driven[i].brain == brain) entry = driven[i];
            if (entry == null)
            {
                entry = new Driven { director = director, brain = brain };
                driven.Add(entry);
            }
            entry.frame = frame;
            entry.overrideId = brain.SetCameraOverride(entry.overrideId, camA, camB, weightB, Time.deltaTime);
        }
    }
}
