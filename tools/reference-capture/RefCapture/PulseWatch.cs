// Diagnostics (`pulses <tsv>` in the plan, capture.py --pulses): what the real game does with an AnimationClip's short
// m_IsActive / m_Enabled runs ("pulses") at the capture's frame step.
//
// The TSV names the pulses: clip name, binding path (relative to the Animator), attribute, start, end, value. Every few
// frames the Animators whose controller plays one of those clips are found, and their pulse targets get a PulseProbe (a
// MonoBehaviour that only logs its OnEnable / OnDisable, with the managed caller: "native" when the Animator or the engine
// switched the object). After the Animators have run (LateUpdate), each watched layer playing a pulse clip logs its state
// (clip, normalized time, speed, transition) and every target's activeSelf and component enabled flags. FMOD emitter
// plays and AttackTrigger hits on a watched target are logged too. Everything goes to <out>/pulses.log, one line per
// event: "<frame>\t<what>".
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using HarmonyLib;
using UnityEngine;

namespace RefCapture
{
    internal sealed class PulseSpec
    {
        public string Clip, Path, Attr;
        public float T0, T1;
        public float Len = -1;  // the clip's length when the list gives it (Timeline clips share names like "Recorded")
        public bool Value;
        public override string ToString() =>
            Clip + ":" + Path + "." + Attr + "=" + (Value ? 1 : 0) + "@" + T0.ToString("F4", CultureInfo.InvariantCulture) + "-" +
            T1.ToString("F4", CultureInfo.InvariantCulture);
    }

    // Logs its GameObject's activation changes; added to each pulse target.
    internal sealed class PulseProbe : MonoBehaviour
    {
        internal string Label;
        void OnEnable() => PulseWatch.Toggle(this, true);
        void OnDisable() => PulseWatch.Toggle(this, false);
    }

    internal static class PulseWatch
    {
        sealed class Target
        {
            public Transform T;
            public string Label;
            public readonly List<PulseSpec> Specs = new List<PulseSpec>();
            public bool HasActive, HasEnabled;
            public string Last;
        }

        sealed class Watched
        {
            public Animator A;
            public int Rac;
            public string Path;
            public HashSet<string> Clips;
            public List<Target> Targets;
            public int[] LastHash, LastNextHash;
            public float[] LastNt, LastNextNt;
            public bool[] WasLogging;
        }

        static readonly Dictionary<string, List<PulseSpec>> byClip = new Dictionary<string, List<PulseSpec>>();
        static readonly Dictionary<int, Watched> watched = new Dictionary<int, Watched>();
        static readonly Dictionary<int, int> skipped = new Dictionary<int, int>();  // animator id -> controller id
        static readonly HashSet<int> watchedObjects = new HashSet<int>();         // target GameObject ids
        static StreamWriter log;
        internal static bool On;
        internal static string Phase = "boot";
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        internal static void Load(string tsv, string outDir)
        {
            int n = 0;
            foreach (string raw in File.ReadAllLines(tsv))
            {
                if (raw.Length == 0 || raw[0] == '#') continue;
                string[] t = raw.Split('\t');
                if (t.Length < 6) throw new FormatException(tsv + ": want clip, path, attr, t0, t1, value: " + raw);
                var s = new PulseSpec
                {
                    Clip = t[0], Path = t[1], Attr = t[2], T0 = float.Parse(t[3], Inv), T1 = float.Parse(t[4], Inv),
                    Value = t[5] == "1" || t[5] == "True" || t[5] == "true",
                    Len = t.Length > 6 ? float.Parse(t[6], Inv) : -1
                };
                if (!byClip.TryGetValue(s.Clip, out var list)) byClip[s.Clip] = list = new List<PulseSpec>();
                list.Add(s);
                n++;
            }
            log = new StreamWriter(System.IO.Path.Combine(outDir, "pulses.log"), false) { AutoFlush = false };
            On = true;
            Capture.Log("pulses: " + n + " pulses in " + byClip.Count + " clips from " + tsv);
        }

        static void Write(string s)
        {
            try { log?.WriteLine(Capture.CurrentFrame() + "\t" + s); } catch { }
        }

        internal static void Flush()
        {
            try { log?.Flush(); } catch { }
        }

        // After the first scene: FMOD emitter plays, one-shot emitters and AttackTrigger hits on watched targets.
        internal static void Patch(Harmony h)
        {
            int n = 0;
            n += P(h, AccessTools.Method(typeof(FMODUnity.StudioEventEmitter), "Play"), nameof(EmitterPlayPrefix), nameof(EmitterPlayPostfix));
            n += P(h, AccessTools.Method(typeof(OneShotEmitter), "PlayOneShot"), nameof(OneShotPrefix), null);
            n += P(h, AccessTools.Method(typeof(AttackTrigger), "Hit"), nameof(HitPrefix), null);
            Capture.Log("pulses: patched " + n + " of 3 methods");
            Write("dt " + Time.deltaTime.ToString("R", Inv) + " captureFramerate " + Time.captureFramerate + " fixedDeltaTime " +
                  Time.fixedDeltaTime.ToString("R", Inv));
        }

        static int P(Harmony h, System.Reflection.MethodBase m, string prefix, string postfix)
        {
            if (m == null) { Capture.Log("pulses: patch target missing for " + prefix); return 0; }
            h.Patch(m, prefix: prefix == null ? null : new HarmonyMethod(typeof(PulseWatch).GetMethod(prefix, System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.NonPublic)),
                    postfix: postfix == null ? null : new HarmonyMethod(typeof(PulseWatch).GetMethod(postfix, System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.NonPublic)));
            return 1;
        }

        static bool IsWatched(Component c) => c != null && watchedObjects.Contains(c.gameObject.GetInstanceID());

        static string EventName(FMODUnity.StudioEventEmitter e)
        {
            try
            {
                var desc = FMODUnity.RuntimeManager.GetEventDescription(e.EventReference.Guid);
                if (desc.getPath(out string p) == FMOD.RESULT.OK && !string.IsNullOrEmpty(p)) return p;
            }
            catch (Exception) { }
            return e.EventReference.Guid.ToString();
        }

        static void EmitterPlayPrefix(FMODUnity.StudioEventEmitter __instance, out bool __state)
        {
            __state = false;
            if (!IsWatched(__instance)) return;
            __state = true;
            Write("fmod Play " + PathOf(__instance.transform) + " event " + EventName(__instance) + " phase " + Phase +
                  " caller " + Caller(2));
        }

        static void EmitterPlayPostfix(FMODUnity.StudioEventEmitter __instance, bool __state)
        {
            if (__state) Write("fmod Play done " + PathOf(__instance.transform) + " playing " + __instance.IsPlaying());
        }

        static void OneShotPrefix(OneShotEmitter __instance)
        {
            if (IsWatched(__instance)) Write("fmod OneShot " + PathOf(__instance.transform) + " phase " + Phase);
        }

        static void HitPrefix(AttackTrigger __instance, Collider2D collider)
        {
            if (IsWatched(__instance))
                Write("hit " + PathOf(__instance.transform) + " -> " + (collider != null ? PathOf(collider.transform) : "null") + " phase " + Phase);
        }

        internal static void Toggle(PulseProbe p, bool on)
        {
            if (!On) return;
            Write("probe " + (on ? "OnEnable " : "OnDisable ") + p.Label + " phase " + Phase + " caller " + Caller(3));
        }

        // The first managed caller outside RefCapture and Harmony, or "native" (the Animator / the engine).
        static string Caller(int skip)
        {
            try
            {
                var st = new StackTrace(skip, false);
                for (int i = 0; i < st.FrameCount; i++)
                {
                    var m = st.GetFrame(i).GetMethod();
                    if (m == null) continue;
                    string ns = m.DeclaringType != null ? m.DeclaringType.FullName : "";
                    if (ns.StartsWith("RefCapture", StringComparison.Ordinal) || ns.StartsWith("HarmonyLib", StringComparison.Ordinal) ||
                        ns.StartsWith("UnityEngine.GameObject", StringComparison.Ordinal) || ns.StartsWith("UnityEngine.Behaviour", StringComparison.Ordinal))
                        continue;
                    return (m.DeclaringType != null ? m.DeclaringType.Name : "?") + "." + m.Name;
                }
            }
            catch (Exception) { }
            return "native";
        }

        static string PathOf(Transform t)
        {
            var sb = new StringBuilder(t.name);
            for (Transform p = t.parent; p != null; p = p.parent) sb.Insert(0, p.name + "/");
            return sb.ToString();
        }

        // The pulses of the clip with this name (and, when the list gives lengths, this length).
        static List<PulseSpec> PulsesOf(string clip, float length)
        {
            if (!byClip.TryGetValue(clip, out var list)) return null;
            var match = list.FindAll(s => s.Len < 0 || Math.Abs(s.Len - length) < 0.002f);
            return match.Count > 0 ? match : null;
        }

        // Find the Animators that play pulse clips and probe their targets; list Timeline clips holding pulses.
        internal static void Scan()
        {
            try { TimelineScan.Scan(PulsesOf, Write); }
            catch (Exception e) { Write("timeline scan failed: " + e.Message); }
            foreach (Animator a in UnityEngine.Object.FindObjectsByType<Animator>(FindObjectsInactive.Include, FindObjectsSortMode.None))
            {
                int id = a.GetInstanceID();
                RuntimeAnimatorController rac = a.runtimeAnimatorController;
                int racId = rac != null ? rac.GetInstanceID() : 0;
                if (watched.TryGetValue(id, out Watched have) && have.Rac == racId) continue;
                if (skipped.TryGetValue(id, out int was) && was == racId) continue;
                var clips = new HashSet<string>();
                if (rac != null)
                    foreach (AnimationClip c in rac.animationClips)
                        if (c != null && byClip.ContainsKey(c.name)) clips.Add(c.name);
                if (clips.Count == 0) { skipped[id] = racId; watched.Remove(id); continue; }
                var targets = new Dictionary<Transform, Target>();
                foreach (string clip in clips)
                    foreach (PulseSpec s in byClip[clip])
                    {
                        Transform t = s.Path.Length == 0 ? a.transform : a.transform.Find(s.Path);
                        if (t == null) continue;
                        if (!targets.TryGetValue(t, out Target tg))
                            targets[t] = tg = new Target { T = t, Label = PathOf(t) };
                        tg.Specs.Add(s);
                        if (s.Attr == "m_IsActive") tg.HasActive = true; else tg.HasEnabled = true;
                    }
                var w = new Watched
                {
                    A = a, Rac = racId, Path = PathOf(a.transform), Clips = clips, Targets = new List<Target>(targets.Values),
                    LastHash = new int[0], WasLogging = new bool[0], LastNt = new float[0], LastNextHash = new int[0], LastNextNt = new float[0]
                };
                watched[id] = w;
                var sb = new StringBuilder();
                foreach (Target tg in w.Targets)
                {
                    watchedObjects.Add(tg.T.gameObject.GetInstanceID());
                    if (tg.HasActive)
                    {
                        var probe = tg.T.gameObject.GetComponent<PulseProbe>() ?? tg.T.gameObject.AddComponent<PulseProbe>();
                        probe.Label = tg.Label;
                    }
                    tg.Last = State(tg);
                    sb.Append("\n\t  target ").Append(tg.Label).Append(" [").Append(tg.Last).Append("] ").Append(string.Join("; ", tg.Specs.ConvertAll(s => s.ToString()).ToArray()));
                }
                Write("watch " + w.Path + " controller '" + (rac != null ? rac.name : "") + "' updateMode " + a.updateMode + " culling " +
                      a.cullingMode + " speed " + a.speed.ToString("R", Inv) + " clips " + string.Join(",", new List<string>(clips).ToArray()) +
                      " targets " + w.Targets.Count + sb);
            }
        }

        // The target's state: activeSelf, activeInHierarchy, and the enabled flags of its Behaviours, Colliders and Renderers.
        static string State(Target tg)
        {
            if (tg.T == null) return "destroyed";
            GameObject go = tg.T.gameObject;
            var sb = new StringBuilder();
            sb.Append("self ").Append(go.activeSelf ? 1 : 0).Append(" hier ").Append(go.activeInHierarchy ? 1 : 0);
            foreach (Component c in go.GetComponents<Component>())
            {
                if (c is PulseProbe || c is Transform) continue;
                if (c is Behaviour b) sb.Append(' ').Append(c.GetType().Name).Append('=').Append(b.enabled ? 1 : 0);
                else if (c is Collider2D col) sb.Append(' ').Append(c.GetType().Name).Append('=').Append(col.enabled ? 1 : 0);
                else if (c is Renderer r) sb.Append(' ').Append(c.GetType().Name).Append('=').Append(r.enabled ? 1 : 0);
            }
            return sb.ToString();
        }

        static readonly List<int> gone = new List<int>();
        static readonly List<AnimatorClipInfo> clipInfo = new List<AnimatorClipInfo>();

        static string ClipNames(Animator a, int layer, bool next, HashSet<string> interesting, out bool hit)
        {
            hit = false;
            clipInfo.Clear();
            if (next) a.GetNextAnimatorClipInfo(layer, clipInfo); else a.GetCurrentAnimatorClipInfo(layer, clipInfo);
            var sb = new StringBuilder();
            foreach (AnimatorClipInfo ci in clipInfo)
            {
                if (ci.clip == null) continue;
                if (sb.Length > 0) sb.Append('+');
                sb.Append(ci.clip.name);
                if (clipInfo.Count > 1) sb.Append('*').Append(ci.weight.ToString("F2", Inv));
                if (interesting.Contains(ci.clip.name)) hit = true;
            }
            return sb.Length == 0 ? "-" : sb.ToString();
        }

        static string StateText(AnimatorStateInfo s, string clips, float clipLen)
        {
            float nt = s.normalizedTime;
            return clips + " h " + s.shortNameHash + " nt " + nt.ToString("F4", Inv) + " t " + (nt * clipLen).ToString("F4", Inv) +
                   " len " + s.length.ToString("F4", Inv) + " spd " + (s.speed * s.speedMultiplier).ToString("R", Inv) +
                   (s.loop ? " loop" : "");
        }

        static float FirstClipLength(Animator a, int layer, bool next)
        {
            clipInfo.Clear();
            if (next) a.GetNextAnimatorClipInfo(layer, clipInfo); else a.GetCurrentAnimatorClipInfo(layer, clipInfo);
            float best = 0, w = -1;
            foreach (AnimatorClipInfo ci in clipInfo)
                if (ci.clip != null && ci.weight > w) { w = ci.weight; best = ci.clip.length; }
            return best;
        }

        // Whether the step [prevNt, nt] of a state playing these clips touches a pulse window (clip-local seconds).
        static bool TouchesPulse(Animator a, int layer, bool next, float prevNt, float nt)
        {
            clipInfo.Clear();
            if (next) a.GetNextAnimatorClipInfo(layer, clipInfo); else a.GetCurrentAnimatorClipInfo(layer, clipInfo);
            foreach (AnimatorClipInfo ci in clipInfo)
            {
                if (ci.clip == null || !byClip.TryGetValue(ci.clip.name, out var specs)) continue;
                float len = ci.clip.length;
                if (len <= 0) continue;
                float lo = Math.Min(prevNt, nt) * len - 0.0005f, hi = Math.Max(prevNt, nt) * len + 0.0005f;
                for (float k = (float)Math.Floor(lo / len) - 1; k <= Math.Floor(hi / len) + 1; k++)
                    foreach (PulseSpec sp in specs)
                        if (k * len + sp.T0 <= hi && k * len + sp.T1 >= lo) return true;
            }
            return false;
        }

        // After the Animators ran this frame. A layer is logged when it enters a state or starts a transition, on the
        // frame after, when the step since the last frame touches one of its clips' pulse windows, or when a target of
        // this Animator changed.
        internal static void LateTick()
        {
            gone.Clear();
            foreach (var kv in watched)
            {
                Watched w = kv.Value;
                if (w.A == null) { gone.Add(kv.Key); continue; }
                Animator a = w.A;
                bool changed = false;
                foreach (Target tg in w.Targets)
                {
                    string s = State(tg);
                    if (s != tg.Last) { Write("state " + tg.Label + " [" + tg.Last + "] -> [" + s + "]"); tg.Last = s; changed = true; }
                }
                if (!a.isActiveAndEnabled || !a.isInitialized || a.runtimeAnimatorController == null) continue;
                int layers = a.layerCount;
                if (w.LastHash.Length != layers)
                {
                    w.LastHash = new int[layers]; w.WasLogging = new bool[layers];
                    w.LastNt = new float[layers]; w.LastNextHash = new int[layers]; w.LastNextNt = new float[layers];
                }
                for (int l = 0; l < layers; l++)
                {
                    AnimatorStateInfo cur = a.GetCurrentAnimatorStateInfo(l);
                    string curClips = ClipNames(a, l, false, w.Clips, out bool hitCur);
                    bool inT = a.IsInTransition(l);
                    string nextText = "";
                    bool hitNext = false, enteredNext = false, touch = false;
                    int nextHash = 0;
                    float nextNt = 0;
                    if (inT)
                    {
                        AnimatorStateInfo nx = a.GetNextAnimatorStateInfo(l);
                        nextHash = nx.fullPathHash;
                        nextNt = nx.normalizedTime;
                        string nextClips = ClipNames(a, l, true, w.Clips, out hitNext);
                        AnimatorTransitionInfo ti = a.GetAnimatorTransitionInfo(l);
                        enteredNext = nextHash != w.LastNextHash[l];
                        if (hitNext) touch |= enteredNext || TouchesPulse(a, l, true, enteredNext ? 0f : w.LastNextNt[l], nextNt);
                        nextText = " | trans nt " + ti.normalizedTime.ToString("F4", Inv) + " dur " + ti.duration.ToString("F4", Inv) +
                                   (ti.durationUnit == DurationUnit.Fixed ? "s" : "n") + (enteredNext ? " NEW" : "") + " -> " +
                                   StateText(nx, nextClips, FirstClipLength(a, l, true));
                    }
                    // Entered as the current state without a transition (Play, CrossFade 0, a 0-length transition), or a
                    // transition finished: the "next" state became current.
                    bool entered = cur.fullPathHash != w.LastHash[l];
                    bool fromNext = entered && cur.fullPathHash == w.LastNextHash[l];
                    if (hitCur)
                    {
                        float prev = entered && !fromNext ? 0f : (fromNext ? w.LastNextNt[l] : w.LastNt[l]);
                        touch |= (entered && !fromNext) || TouchesPulse(a, l, false, prev, cur.normalizedTime);
                    }
                    w.LastHash[l] = cur.fullPathHash;
                    w.LastNt[l] = cur.normalizedTime;
                    w.LastNextHash[l] = nextHash;
                    w.LastNextNt[l] = nextNt;
                    bool logging = touch || ((hitCur || hitNext) && changed);
                    if (logging || w.WasLogging[l])
                        Write("anim " + w.Path + " L" + l + (entered ? (fromNext ? " FROMNEXT " : " ENTER ") : " ") +
                              StateText(cur, curClips, FirstClipLength(a, l, false)) + nextText + " w " + a.GetLayerWeight(l).ToString("F2", Inv));
                    w.WasLogging[l] = logging;
                }
            }
            foreach (int id in gone) watched.Remove(id);
        }
    }
}
