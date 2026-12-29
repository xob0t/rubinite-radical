// The capture plan capture.py writes (RUBINITE_REFCAP=<file>): one directive per line; a line starting with '#' is a
// comment.
//
//   out <dir>                          where shots, refcap.log and scenes.tsv go
//   sandbox <dir>                      the game's save/settings folder (DataSaver.path_versionFolder) for this run
//   fps <n>                            Time.captureFramerate: every frame advances game time by 1/n s
//   pace <n>                           Application.targetFrameRate (wall-clock frames per second; GPU load); 0: uncapped
//   size <w> <h>                       the window's client size (the shots' size)
//   max_frames <n>                     quit at this frame whatever happened
//   disable <class>...                 diagnostics: Behaviour types kept disabled
//   dumprt <name>...                   diagnostics: RenderTextures saved beside every shot
//   hide <path suffix>                 diagnostics: Renderers kept disabled (one per line; may hold spaces)
//   probe <path suffix>|camera:<name> diagnostics: Renderers logged at every shot (one per line)
//   wav <path>                         diagnostics: FMOD's WAVWRITER output to <path> (an absolute path) instead of
//                                      NOSOUND; the mix isn't muted then (no device is opened either way)
//   fmodtrace <0|1>                    diagnostics: every EventInstance.start to <out>/fmod-events.log (RUB_FMOD_EV)
//   fmoddry <0|1>                      diagnostics: the game's reverbs off (FmodTrace.Dry)
//   pulses <tsv>                       diagnostics: AnimationClip activation pulses to watch (PulseWatch.cs);
//                                      per-frame log in <out>/pulses.log
//   perf <frames>                      diagnostics: at every shot, the process's memory and the last <frames> frames'
//                                      wall times (refcap.log `perf` lines)
//   bosstrace <n> [late]               diagnostics: every n frames, Ruby and the level boss (refcap.log `bosstrace`
//                                      lines, the fields of RubTrace's RUB_TRACE)
//   exact <0|1>                        diagnostics: every FixedUpdate and frame, RubTrace's full-precision RUB_DET line
//                                      (times, Random probe, Ruby and the boss) to <out>/det.log (ExactTrace.cs)
//   fixeddt <seconds>                  diagnostics: Time.fixedDeltaTime set in frame 2's Update (Radical:
//                                      RUBINITE_FIXED_DT_AT_START=<seconds>), so the fixed steps keep one phase
//   seed <scene> <n>                   diagnostics: UnityEngine.Random.InitState(n) when <scene> first loads (Radical:
//                                      RUBINITE_SEED_ON_LOAD=<scene>:<n>)
//   key <anchor> <offset> down|up <KeyCode name>
//   shot <anchor> <offset> <png path relative to out, no spaces>
//   quit <anchor> <offset>
//
// <anchor> is `start` (frame 0 is the first frame of the first scene) or `<scene>#<n>`, the n-th time (1-based) the
// scene named <scene> loaded; <offset> counts frames from that load. An event whose anchor never loads never fires.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;

namespace RefCapture
{
    internal sealed class Anchored
    {
        public string Anchor;
        public int Offset;
        public int Frame = -1; // resolved absolute frame, -1 until the anchor loads
        public string Verb;     // key: "down"/"up"; shot: the file name; quit: "quit"; load: the level name
        public string Key;
        public int Line;
    }

    internal sealed class Config
    {
        public string Out;
        public string Sandbox;
        public int Fps = 50;
        public int Pace = 100;
        public int Width = 1920, Height = 1080;
        public int MaxFrames = 30000;
        public readonly List<Anchored> Keys = new List<Anchored>();
        public readonly List<Anchored> Shots = new List<Anchored>();
        public readonly List<Anchored> Quits = new List<Anchored>();
        public readonly List<Anchored> Loads = new List<Anchored>();
        // TEST-ONLY fight hooks (the calls file's RubTrace.BossHp/God, as in Radical's runs): Verb = "bosshp"/"god",
        // Key = the value.
        public readonly List<Anchored> Hooks = new List<Anchored>();
        // Diagnostics: Behaviour types (class names) kept disabled every frame, to see the real game without a stage.
        public readonly List<string> Disable = new List<string>();
        // Diagnostics: RenderTextures (by name) saved next to every shot, as <shot>-rt-<name>.png.
        public readonly List<string> DumpRT = new List<string>();
        // Diagnostics: Renderers whose hierarchy path ends with one of these (whole names: "Floor/light (3)/light_mask"
        // or "light_mask") kept disabled every frame, to see the real game without single sprites.
        public readonly List<string> Hide = new List<string>();
        // Diagnostics: Renderers whose hierarchy path ends with one of these, logged at every shot (colour, material,
        // sorting, bounds). "camera:<name>" logs every enabled Renderer on a layer that camera draws.
        public readonly List<string> Probe = new List<string>();
        // Diagnostics: frames in the window of the `perf` line at every shot (0: off).
        public int Perf;
        // Diagnostics: every this many frames a `bosstrace` line (0: off).
        public int BossTrace;
        public bool BossTraceLate;
        // Diagnostics: RUB_DET lines every FixedUpdate and frame, to det.log.
        public bool Exact;
        // Diagnostics: UnityEngine.Random.InitState(SeedValue) at the first load of SeedScene (null: off).
        public string SeedScene;
        public int SeedValue;
        // Diagnostics: Time.fixedDeltaTime set in frame 2's Update (0: off).
        public float FixedDtAtStart;
        // Diagnostics: Collider2D.Overlap(ContactFilter2D, List) calls and results logged to det.log in [from, to].
        public int OverlapFrom = -1, OverlapTo = -1;
        // Diagnostics: the pulse list PulseWatch watches (clip, path, attribute, start, end, value per line), or null.
        public string Pulses;
        // Diagnostics: FMOD's WAVWRITER output to this file instead of NOSOUND (null: NOSOUND).
        public string Wav;
        // Diagnostics: every EventInstance.start logged to <out>/fmod-events.log.
        public bool FmodTrace;
        // Diagnostics: the game's reverbs off (reverb return buses muted, SFX reverb DSPs bypassed).
        public bool FmodDry;

        public static Config Load(string path)
        {
            var c = new Config();
            int n = 0;
            foreach (string raw in File.ReadAllLines(path))
            {
                n++;
                string line = raw.Trim();
                if (line.Length == 0 || line[0] == '#') continue;
                string[] t = line.Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
                if (t.Length == 0) continue;
                switch (t[0])
                {
                    case "out": c.Out = Rest(line); break;
                    case "sandbox": c.Sandbox = Rest(line); break;
                    case "fps": c.Fps = Int(t, 1, n); break;
                    case "pace": c.Pace = Math.Max(0, Int(t, 1, n)); break;
                    case "size": c.Width = Int(t, 1, n); c.Height = Int(t, 2, n); break;
                    case "max_frames": c.MaxFrames = Int(t, 1, n); break;
                    case "disable": for (int i = 1; i < t.Length; i++) c.Disable.Add(t[i]); break;
                    case "dumprt": for (int i = 1; i < t.Length; i++) c.DumpRT.Add(t[i]); break;
                    // Names may hold spaces ("light (3)"): one per line.
                    case "hide": c.Hide.Add(Rest(line)); break;
                    case "probe": c.Probe.Add(Rest(line)); break;
                    case "perf": c.Perf = Int(t, 1, n); break;
                    case "bosstrace":
                        c.BossTrace = Int(t, 1, n);
                        c.BossTraceLate = t.Length == 3 && t[2] == "late";
                        break;
                    case "exact": c.Exact = Int(t, 1, n) != 0; break;
                    case "overlaplog": c.OverlapFrom = Int(t, 1, n); c.OverlapTo = Int(t, 2, n); break;
                    case "fixeddt": Need(t, 2, n); c.FixedDtAtStart = float.Parse(t[1], CultureInfo.InvariantCulture); break;
                    case "seed": Need(t, 3, n); c.SeedScene = t[1]; c.SeedValue = Int(t, 2, n); break;
                    case "pulses": c.Pulses = Rest(line); break;
                    case "wav": c.Wav = Rest(line); break;
                    case "fmodtrace": c.FmodTrace = Int(t, 1, n) != 0; break;
                    case "fmoddry": c.FmodDry = Int(t, 1, n) != 0; break;
                    case "key":
                        Need(t, 5, n);
                        c.Keys.Add(new Anchored { Anchor = t[1], Offset = Int(t, 2, n), Verb = t[3], Key = t[4], Line = n });
                        break;
                    case "shot":
                        Need(t, 4, n);
                        c.Shots.Add(new Anchored { Anchor = t[1], Offset = Int(t, 2, n), Verb = t[3], Line = n });
                        break;
                    case "load":
                        Need(t, 4, n);
                        c.Loads.Add(new Anchored { Anchor = t[1], Offset = Int(t, 2, n), Verb = t[3], Line = n });
                        break;
                    case "hook":
                        Need(t, 5, n);
                        c.Hooks.Add(new Anchored { Anchor = t[1], Offset = Int(t, 2, n), Verb = t[3], Key = t[4], Line = n });
                        break;
                    case "quit":
                        Need(t, 3, n);
                        c.Quits.Add(new Anchored { Anchor = t[1], Offset = Int(t, 2, n), Verb = "quit", Line = n });
                        break;
                    default:
                        throw new FormatException(path + ":" + n + ": unknown directive '" + t[0] + "'");
                }
            }
            if (string.IsNullOrEmpty(c.Out) || string.IsNullOrEmpty(c.Sandbox))
                throw new FormatException(path + ": 'out' and 'sandbox' are required");
            return c;
        }

        // Everything after the directive (paths may hold spaces).
        static string Rest(string line)
        {
            int sp = line.IndexOfAny(new[] { ' ', '	' });
            return sp < 0 ? "" : line.Substring(sp + 1).Trim();
        }

        static void Need(string[] t, int n, int line)
        {
            if (t.Length < n) throw new FormatException("line " + line + ": '" + t[0] + "' needs " + (n - 1) + " arguments");
        }

        static int Int(string[] t, int i, int line)
        {
            if (i >= t.Length || !int.TryParse(t[i], NumberStyles.Integer, CultureInfo.InvariantCulture, out int v))
                throw new FormatException("line " + line + ": expected an integer at argument " + i);
            return v;
        }
    }
}
