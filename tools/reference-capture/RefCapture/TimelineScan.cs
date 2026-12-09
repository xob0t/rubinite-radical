// Diagnostics for PulseWatch: the Timeline AnimationTracks whose clips hold a watched pulse, with the window the
// Timeline actually plays of each clip (clip-in, duration, time scale, extrapolation) and whether the pulse lies outside it.
using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;
using UnityEngine.Playables;
using UnityEngine.Timeline;

namespace RefCapture
{
    internal static class TimelineScan
    {
        static readonly HashSet<int> seen = new HashSet<int>();
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        static string F(double v) => v.ToString("F4", Inv);

        internal static void Scan(Func<string, float, List<PulseSpec>> pulsesOf, Action<string> write)
        {
            foreach (PlayableDirector d in UnityEngine.Object.FindObjectsByType<PlayableDirector>(FindObjectsInactive.Include, FindObjectsSortMode.None))
            {
                var tl = d.playableAsset as TimelineAsset;
                if (tl == null || !seen.Add(d.GetInstanceID())) continue;
                string dpath = d.transform.name;
                for (Transform p = d.transform.parent; p != null; p = p.parent) dpath = p.name + "/" + dpath;
                foreach (TrackAsset track in tl.GetOutputTracks())
                {
                    var at = track as AnimationTrack;
                    if (at == null) continue;
                    AnimationClip inf = at.infiniteClip;
                    if (inf != null)
                    {
                        var specs = pulsesOf(inf.name, inf.length);
                        if (specs != null)
                            foreach (PulseSpec s in specs)
                                write("timeline " + dpath + " '" + tl.name + "' dur " + F(tl.duration) + " wrap " + d.extrapolationMode +
                                      " track '" + at.name + "' infinite clip '" + inf.name + "' len " + F(inf.length) +
                                      " pre " + at.infiniteClipPreExtrapolation + " post " + at.infiniteClipPostExtrapolation +
                                      " pulse " + s + (s.T0 >= tl.duration ? " BEYOND-TIMELINE-END" : ""));
                    }
                    foreach (TimelineClip c in at.GetClips())
                    {
                        AnimationClip ac = c.animationClip;
                        if (ac == null) continue;
                        var specs = pulsesOf(ac.name, ac.length);
                        if (specs == null) continue;
                        double localEnd = c.clipIn + c.duration * c.timeScale;
                        foreach (PulseSpec s in specs)
                        {
                            string where = s.T0 >= localEnd ? " BEYOND-TRIMMED-END" : (s.T1 <= c.clipIn ? " BEFORE-CLIP-IN" : "");
                            write("timeline " + dpath + " '" + tl.name + "' dur " + F(tl.duration) + " wrap " + d.extrapolationMode +
                                  " track '" + at.name + "' clip '" + c.displayName + "' anim '" + ac.name + "' len " + F(ac.length) +
                                  " start " + F(c.start) + " dur " + F(c.duration) + " clipIn " + F(c.clipIn) + " scale " + F(c.timeScale) +
                                  " localEnd " + F(localEnd) + " pre " + c.preExtrapolationMode + " post " + c.postExtrapolationMode +
                                  " loop " + (ac.isLooping ? 1 : 0) + " pulse " + s + where);
                        }
                    }
                }
            }
        }
    }
}
