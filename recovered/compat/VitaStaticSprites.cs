// PS Vita static sprite meshes for Rubinite on Radical (C# 5, zero reflection, Vita-only default).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Render.cs (-rub-static-sprites)
//
// Radical culls, sorts and batches every active SpriteRenderer each frame, whether or not it ever changes. Levels hold
// hundreds of sprites that never do: NestlingLevel's 211 candle flames and ~100 skeleton/candle sprites are 520 of its
// 633 active sprites, and on the console they cost ~2.6 ms of its 17 ms fight frame (render: scene_sprites and
// cull_and_sort). In each scene's load frame (sceneLoaded: after its Awake and OnEnable, before Start and before
// its first visible frame, so the work hides behind the load), sprites that nothing can move or change are drawn as
// one mesh per group instead (a MeshRenderer with the same material, texture, layer, sorting layer and order), and
// their SpriteRenderers are turned off. Sprites VitaLowCuts' scan will turn off a few frames later
// (VitaLowCuts.WillHide) stay sprites and don't count as drawing. Whatever only becomes static after the load stays a
// sprite until the next load.
//
// Which sprites: enabled, active, Simple draw mode, no mask interaction, no property block, one transparent material,
// no alpha-split texture, in a loaded scene (not DontDestroyOnLoad), and nothing on them or above them but Transforms,
// SpriteRenderers and 2D colliders: no Animator, Animation, script, Rigidbody2D, SortingGroup,
// PlayableDirector or anything else that could move, recolour or reorder them.
//
// Draw order is kept where it shows. Radical draws transparent renderers of one sorting layer and order at one distance
// in creation order, and a mesh made now is newer than every renderer there is, so in each (sorting layer, order)
// bucket the meshes draw after everything that stays, in the order they are made (PlanBucket). Members must be newer
// than every renderer of the bucket that draws and isn't a candidate (it could move); a candidate left out (too few of
// its kind) that is newer than members may only stay where it overlaps none of them; groups whose members interleave
// in creation order may only where they don't overlap. All of this only between layers some camera (on or off) draws
// together; other pairs never meet in one draw order. Scene objects' instance ids grow with creation on Radical;
// runtime objects' (negative) ids count as older than the scene's when they are in DontDestroyOnLoad and as newer
// otherwise. Renderers of the bucket that don't draw now and are newer than a member are watched: one that starts
// drawing puts the bucket's groups back as sprites. A group's quads follow its sprites' creation order, and its mesh is
// a child of their deepest common ancestor, so turning that ancestor (or one above it) off or moving it carries the mesh
// along.
//
// Changes are still seen: once the scene has settled (its Starts have run, SceneTransition is gone, VitaLowCuts'
// scan is done), every member and watched renderer is checked once, at most 1.5 ms a frame; after that a few a frame
// (renderer turned back on, object turned off, moved, another sprite, colour, flip, sorting or material; a watched one
// drawing). Any change puts the group back as sprites for the rest of the scene.
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_STATIC_SPRITES = 1|0       on by default on the PS Vita, off on PC
//   RUBINITE_STATIC_SPRITES_MIN = <n>   smallest group merged (default 8)
//   RUBINITE_STATIC_SPRITES_WORTH = <n> static sprites a (sorting layer, order) needs before its renderers are
//                                       looked at at all (default 48; the full scan is ~13 ms on PC in NestlingLevel)
//   RUBINITE_STATIC_SPRITES_CHECK = <n> members checked a frame (default 3: ~0.05 ms on the console, where 8 cost
//                                       0.15 ms; NestlingLevel's 422 members are each looked at every ~2.4 s)

using System;
using System.Collections.Generic;
using System.Diagnostics;
using UnityEngine;
using UnityEngine.SceneManagement;
using Debug = UnityEngine.Debug;

namespace RubCompat
{
    public static class VitaStaticSprites
    {
        static bool s_Installed;
        static bool s_On;
        static int s_MinGroup = 8;
        static int s_MinWorth = 48;
        static int s_CheckPerFrame = 3;
        // After a load: every member and watched renderer is checked once, in slices, when the scene has settled.
        static bool s_SweepPending;
        static int s_SweepGroup, s_SweepIndex;
        const double SweepSliceMs = 1.5;
        // Renderers VitaLowCuts' coming scan turns off (VitaLowCuts.WillHide): watched, but allowed to draw until then.
        static readonly HashSet<int> s_PendingHide = new HashSet<int>();
        static bool s_SettledNow = true;

        sealed class Member
        {
            public SpriteRenderer R;
            public Transform T;
            public GameObject Go;
            public int Id;
            public Matrix4x4 L2W;
            public Sprite Sprite;
            public Color Color;
            public bool FlipX, FlipY;
            public int SortingLayer, SortingOrder;
            public Material Mat;
        }

        sealed class Group
        {
            public readonly List<Member> Members = new List<Member>();
            public List<Renderer> Watched;  // the bucket's renderers in the tail that don't draw now
            public int NextWatched;
            public GameObject Host;
            public Mesh Mesh;
            public Transform Parent;
            public Matrix4x4 ParentL2W;
            public int Next;
            public bool Dead;
            public string Name;
        }

        struct Key : IEquatable<Key>
        {
            public int Root, Layer, SortingLayer, SortingOrder, Mat, Tex;
            public float Z;

            public bool Equals(Key o)
            {
                return Root == o.Root && Layer == o.Layer && SortingLayer == o.SortingLayer &&
                       SortingOrder == o.SortingOrder && Mat == o.Mat && Tex == o.Tex && Z == o.Z;
            }

            public override bool Equals(object o) { return o is Key && Equals((Key)o); }

            public override int GetHashCode()
            {
                int h = Root;
                h = h * 31 + Layer;
                h = h * 31 + SortingLayer;
                h = h * 31 + SortingOrder;
                h = h * 31 + Mat;
                h = h * 31 + Tex;
                return h * 31 + Z.GetHashCode();
            }
        }

        struct BucketEntry
        {
            public long Order;  // creation order (OrderOf)
            public SpriteRenderer Candidate;  // null: a renderer that stays as it is
            public Renderer Idle;  // a renderer that stays and doesn't draw now
            public int Layer;
            public Key Key;
        }

        static readonly List<Group> s_Groups = new List<Group>();
        static int s_CheckGroup;
        static int s_PropMainTex = -1;

        static string GetEnv(string rubName, string radName)
        {
            string v = Environment.GetEnvironmentVariable(rubName);
            if (!string.IsNullOrEmpty(v)) return v.Trim();
            v = Environment.GetEnvironmentVariable(radName);
            return string.IsNullOrEmpty(v) ? null : v.Trim();
        }

        static bool ParseBool(string raw, bool fallback)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            string s = raw.ToLowerInvariant();
            if (s == "1" || s == "on" || s == "true" || s == "yes") return true;
            if (s == "0" || s == "off" || s == "false" || s == "no") return false;
            return fallback;
        }

        static int ParseInt(string raw, int fallback, int min)
        {
            int v;
            if (string.IsNullOrEmpty(raw) || !int.TryParse(raw, out v)) return fallback;
            return v < min ? min : v;
        }

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            bool vita = false;
            try { vita = string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase); }
            catch { vita = false; }
            s_On = ParseBool(GetEnv("RUBINITE_STATIC_SPRITES", "RADICAL_GAME_STATIC_SPRITES"), vita);
            s_MinGroup = ParseInt(GetEnv("RUBINITE_STATIC_SPRITES_MIN", "RADICAL_GAME_STATIC_SPRITES_MIN"), 8, 2);
            s_MinWorth = ParseInt(GetEnv("RUBINITE_STATIC_SPRITES_WORTH", "RADICAL_GAME_STATIC_SPRITES_WORTH"), 48, 2);
            s_CheckPerFrame = ParseInt(GetEnv("RUBINITE_STATIC_SPRITES_CHECK", "RADICAL_GAME_STATIC_SPRITES_CHECK"), 3, 1);
            Debug.Log("RubCompat.VitaStaticSprites: on=" + (s_On ? 1 : 0) + " min=" + s_MinGroup + " worth=" + s_MinWorth +
                      " check=" + s_CheckPerFrame);
            if (!s_On) return;
            SceneManager.sceneLoaded += OnSceneLoaded;
            var host = new GameObject("RubVitaStaticSprites");
            UnityEngine.Object.DontDestroyOnLoad(host);
            host.AddComponent<StaticSpritesRunner>();
        }

        // In the scene's load frame (after its Awake and OnEnable), so the merge's cost hides behind the load.
        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase)) return;
            try { MergeScenes(); }
            catch (Exception e) { Debug.Log("RUB_STATIC_SPRITES merge failed: " + e); }
            s_SweepPending = s_Groups.Count > 0;
            s_SettledNow = !s_SweepPending;
            s_SweepGroup = s_SweepIndex = 0;
        }

        static bool Settled()
        {
            Scene trans = SceneManager.GetSceneByName("SceneTransition");
            return !(trans.IsValid() && trans.isLoaded) && !VitaLowCuts.ScanBusy;
        }

        sealed class StaticSpritesRunner : MonoBehaviour
        {
            void LateUpdate() { Tick(); }
        }

        static void Tick()
        {
            if (s_Groups.Count == 0) return;
            s_SettledNow = !s_SweepPending || Settled();
            if (s_SweepPending && s_SettledNow) Sweep();
            Check();
        }

        // Once the scene has settled (its Starts have run, SceneTransition is gone, VitaLowCuts' scan is done), every
        // member and watched renderer is checked once, at most SweepSliceMs a frame, to catch what changed after the
        // load-frame merge.
        static void Sweep()
        {
            long t0 = Stopwatch.GetTimestamp();
            long budget = (long)(SweepSliceMs * Stopwatch.Frequency / 1000.0);
            while (s_SweepGroup < s_Groups.Count)
            {
                Group g = s_Groups[s_SweepGroup];
                if (g.Dead || g.Host == null) { s_SweepGroup++; s_SweepIndex = 0; continue; }
                int total = g.Members.Count + (g.Watched != null ? g.Watched.Count : 0);
                string why = null;
                while (s_SweepIndex < total && why == null)
                {
                    int i = s_SweepIndex++;
                    why = i < g.Members.Count ? Changed(g.Members[i]) : WatchedDraws(g.Watched[i - g.Members.Count]);
                    if ((s_SweepIndex & 7) == 0 && Stopwatch.GetTimestamp() - t0 > budget) break;
                }
                if (why != null) Revert(g, why + " (settle sweep)");
                if (why != null || s_SweepIndex >= total) { s_SweepGroup++; s_SweepIndex = 0; }
                if (Stopwatch.GetTimestamp() - t0 > budget) return;
            }
            s_SweepPending = false;
            s_PendingHide.Clear();
        }

        static string WatchedDraws(Renderer w)
        {
            if (w == null || !w.enabled || !w.gameObject.activeInHierarchy) return null;
            if (!s_SettledNow && s_PendingHide.Contains(w.GetInstanceID())) return null;  // VitaLowCuts hides it soon
            return "watched " + w.name + " draws";
        }

        // ------------------------------------------------------------------ eligibility

        static readonly Dictionary<int, bool> s_StaticNode = new Dictionary<int, bool>();
        static readonly List<Component> s_Comps = new List<Component>();
        static readonly Dictionary<string, int> s_Rejects = new Dictionary<string, int>();

        static void Reject(string why)
        {
            int n;
            s_Rejects.TryGetValue(why, out n);
            s_Rejects[why] = n + 1;
        }

        // Whether nothing on this object can move, recolour or reorder a sprite on it or below it.
        static bool NodeIsStatic(Transform t, bool self, out string why)
        {
            why = null;
            int id = t.GetInstanceID();
            bool cached;
            if (!self && s_StaticNode.TryGetValue(id, out cached))
            {
                if (!cached) why = "ancestor";
                return cached;
            }
            t.GetComponents(s_Comps);
            bool ok = true;
            for (int i = 0; i < s_Comps.Count && ok; i++)
            {
                Component c = s_Comps[i];
                if (c == null) { ok = false; why = "missing script"; break; }
                if (c is Transform) continue;
                if (c is Collider2D && !(c is CompositeCollider2D)) continue;
                if (c is SpriteRenderer) continue;  // draws, moves nothing
                ok = false;
                why = c.GetType().Name;
            }
            s_Comps.Clear();
            if (!self) s_StaticNode[id] = ok;
            return ok;
        }

        static readonly Dictionary<int, bool> s_SceneOk = new Dictionary<int, bool>();

        static bool IsCandidate(SpriteRenderer sr)
        {
            if (!sr.enabled) return false;
            if (sr.sprite == null) { Reject("no sprite"); return false; }
            if (sr.drawMode != SpriteDrawMode.Simple) { Reject("draw mode"); return false; }
            if (sr.maskInteraction != SpriteMaskInteraction.None) { Reject("mask"); return false; }
            if (sr.HasPropertyBlock()) { Reject("property block"); return false; }
            Material m = sr.sharedMaterial;
            if (m == null || sr.sharedMaterials.Length != 1) { Reject("materials"); return false; }
            if (m.renderQueue <= 2500) { Reject("opaque queue"); return false; }
            Sprite sp = sr.sprite;
            if (sp.texture == null || sp.associatedAlphaSplitTexture != null) { Reject("texture"); return false; }
            Scene sc = sr.gameObject.scene;
            bool sceneOk;
            if (!s_SceneOk.TryGetValue(sc.handle, out sceneOk))
            {
                sceneOk = sc.IsValid() && sc.isLoaded && sc.name != "DontDestroyOnLoad";
                s_SceneOk[sc.handle] = sceneOk;
            }
            if (!sceneOk) { Reject("scene"); return false; }
            string why;
            Transform t = sr.transform;
            if (!NodeIsStatic(t, true, out why)) { Reject("self " + why); return false; }
            for (Transform p = t.parent; p != null; p = p.parent)
            {
                if (!NodeIsStatic(p, false, out why)) { Reject("above " + why); return false; }
            }
            return true;
        }

        static Key KeyOf(SpriteRenderer sr)
        {
            Key k;
            k.Root = sr.transform.root.GetInstanceID();
            k.Layer = sr.gameObject.layer;
            k.SortingLayer = sr.sortingLayerID;
            k.SortingOrder = sr.sortingOrder;
            k.Mat = sr.sharedMaterial.GetInstanceID();
            k.Tex = sr.sprite.texture.GetInstanceID();
            k.Z = sr.transform.position.z;
            return k;
        }

        static long BucketOf(Renderer r)
        {
            return ((long)r.sortingLayerID << 32) ^ (uint)r.sortingOrder;
        }

        // Creation order: scene objects' ids grow with it; runtime ids are negative and shrink with it, and a runtime
        // object in DontDestroyOnLoad is taken to be older than the scene, any other newer.
        static long OrderOf(Renderer r)
        {
            int id = r.GetInstanceID();
            if (id > 0) return id;
            const long Span = 1L << 40;
            return r.gameObject.scene.name == "DontDestroyOnLoad" ? -Span + (-(long)id) : Span + (-(long)id);
        }

        // ------------------------------------------------------------------ merge

        static void MergeScenes()
        {
            long t0 = Stopwatch.GetTimestamp();
            for (int i = s_Groups.Count - 1; i >= 0; i--)
                if (s_Groups[i].Dead || s_Groups[i].Host == null) DropGroup(i);
            s_StaticNode.Clear();
            s_SceneOk.Clear();
            s_Rejects.Clear();
            s_PendingHide.Clear();

            // Cheap first: only (sorting layer, order) buckets with at least s_MinWorth static sprites are worth a mesh;
            // the full scan below (every renderer, inactive ones too) runs only when there are some.
            SpriteRenderer[] active = UnityEngine.Object.FindObjectsByType<SpriteRenderer>(FindObjectsSortMode.None);
            var counts = new Dictionary<long, int>();
            for (int i = 0; i < active.Length; i++)
            {
                SpriteRenderer sr = active[i];
                if (sr == null || !sr.enabled) continue;
                long bk = BucketOf(sr);
                int n;
                counts.TryGetValue(bk, out n);
                counts[bk] = n + 1;
            }
            var candidateIds = new Dictionary<int, SpriteRenderer>();
            var worth = new Dictionary<long, int>();
            for (int i = 0; i < active.Length; i++)
            {
                SpriteRenderer sr = active[i];
                if (sr == null || !sr.enabled) continue;
                long bk = BucketOf(sr);
                if (counts[bk] < s_MinWorth || VitaLowCuts.WillHide(sr) || !IsCandidate(sr)) continue;
                candidateIds[sr.GetInstanceID()] = sr;
                int n;
                worth.TryGetValue(bk, out n);
                worth[bk] = n + 1;
            }
            long tCands = Stopwatch.GetTimestamp();
            var keepBuckets = new HashSet<long>();
            foreach (KeyValuePair<long, int> kv in worth)
                if (kv.Value >= s_MinWorth) keepBuckets.Add(kv.Key);
            int candidates = candidateIds.Count;
            int scanned = 0;

            // Every renderer of those buckets: the candidates and those that stay.
            var buckets = new Dictionary<long, List<BucketEntry>>();
            if (keepBuckets.Count > 0)
            {
                Renderer[] all = UnityEngine.Object.FindObjectsByType<Renderer>(FindObjectsInactive.Include, FindObjectsSortMode.None);
                scanned = all.Length;
                for (int i = 0; i < all.Length; i++)
                {
                    Renderer r = all[i];
                    if (r == null) continue;
                    long bk = BucketOf(r);
                    if (!keepBuckets.Contains(bk)) continue;
                    List<BucketEntry> list;
                    if (!buckets.TryGetValue(bk, out list))
                    {
                        list = new List<BucketEntry>();
                        buckets[bk] = list;
                    }
                    var sr = r as SpriteRenderer;
                    if (sr != null && !sr.enabled && IsMember(sr)) continue;  // drawn by a group's mesh, in the bucket too
                    var e = new BucketEntry();
                    e.Order = OrderOf(r);
                    e.Layer = r.gameObject.layer;
                    SpriteRenderer cand;
                    if (!r.enabled || !r.gameObject.activeInHierarchy)
                    {
                        e.Idle = r;
                    }
                    else if (VitaLowCuts.WillHide(r))
                    {
                        e.Idle = r;  // drawing for a few more frames, then off: watched, not in the way
                        s_PendingHide.Add(r.GetInstanceID());
                    }
                    else if (sr != null && candidateIds.TryGetValue(r.GetInstanceID(), out cand))
                    {
                        e.Candidate = sr;
                        e.Key = KeyOf(sr);
                    }
                    list.Add(e);
                }
            }

            long tScan = Stopwatch.GetTimestamp();
            // Which layers share a camera (any camera, on or off): order only matters between those.
            for (int l = 0; l < 32; l++) s_LayerPeers[l] = 1u << l;
            Camera[] cams = UnityEngine.Object.FindObjectsByType<Camera>(FindObjectsInactive.Include, FindObjectsSortMode.None);
            for (int c = 0; c < cams.Length; c++)
            {
                if (cams[c] == null) continue;
                uint mask = (uint)cams[c].cullingMask;
                for (int l = 0; l < 32; l++)
                    if (((mask >> l) & 1u) != 0) s_LayerPeers[l] |= mask;
            }

            int groupsMade = 0, merged = 0, tails = 0;
            foreach (KeyValuePair<long, List<BucketEntry>> kv in buckets)
            {
                List<Group> made = PlanBucket(kv.Value);
                if (made == null) continue;
                tails++;
                for (int j = 0; j < made.Count; j++)
                {
                    s_Groups.Add(made[j]);
                    groupsMade++;
                    merged += made[j].Members.Count;
                }
                if (made.Count > 0)
                    Debug.Log("RUB_STATIC_SPRITES   " + made.Count + " group(s) in sorting " + kv.Key + ", watching " +
                              made[0].Watched.Count + " idle renderers there");
            }
            long tEnd = Stopwatch.GetTimestamp();
            double ms = (tEnd - t0) * 1000.0 / Stopwatch.Frequency;
            double f = 1000.0 / Stopwatch.Frequency;
            var sb = new System.Text.StringBuilder();
            foreach (KeyValuePair<string, int> kv in s_Rejects)
            {
                if (sb.Length > 0) sb.Append(", ");
                sb.Append(kv.Key).Append(' ').Append(kv.Value);
            }
            Debug.Log("RUB_STATIC_SPRITES scene=" + SceneManager.GetActiveScene().name + " f=" + Time.frameCount +
                      " sprites=" + active.Length + " candidates=" + candidates + " buckets=" + keepBuckets.Count +
                      " renderers=" + scanned + " tails=" + tails + " groups=" +
                      groupsMade + " merged=" + merged + " in " + ms.ToString("F1") + " ms (candidates " +
                      ((tCands - t0) * f).ToString("F1") + ", scan " + ((tScan - tCands) * f).ToString("F1") +
                      ", plan and meshes " + ((tEnd - tScan) * f).ToString("F1") + "); not static: " + sb);
            s_StaticNode.Clear();
        }

        sealed class Plan
        {
            public Key Key;
            public readonly List<int> Members = new List<int>();  // indices into the bucket, in creation order
            public long MinOrder;
            public bool Out;
        }

        static readonly uint[] s_LayerPeers = new uint[32];

        static bool Shared(int la, int lb)
        {
            return ((s_LayerPeers[la & 31] >> (lb & 31)) & 1u) != 0;
        }

        static bool Overlap(Bounds a, Bounds b)
        {
            const float Pad = 0.01f;
            return a.min.x <= b.max.x + Pad && b.min.x <= a.max.x + Pad && a.min.y <= b.max.y + Pad &&
                   b.min.y <= a.max.y + Pad;
        }

        // Which candidates of one (sorting layer, order) bucket become meshes, made in what order, so that nothing
        // drawn changes order where it overlaps. The meshes draw after every renderer of the bucket that stays (they are
        // the newest), in the order they are made. A renderer that stays and draws (a) older than every member keeps its
        // place; (b) newer than a member would now draw under it: allowed only for a static candidate left out whose
        // bounds overlap none of the members older than it, and never for anything that can move, so members must be
        // newer than every moving renderer. Two groups whose members interleave in creation order may do so only where
        // they don't overlap. Renderers that don't draw now and are newer than a member are watched.
        static List<Group> PlanBucket(List<BucketEntry> list)
        {
            list.Sort((a, b) => a.Order.CompareTo(b.Order));
            // The newest renderer that draws and could move, per layer it shares a camera with.
            var movingMax = new long[32];
            for (int l = 0; l < 32; l++) movingMax[l] = long.MinValue;
            bool any = false;
            for (int i = 0; i < list.Count; i++)
            {
                if (list[i].Candidate != null) { any = true; continue; }
                if (list[i].Idle != null) continue;
                for (int l = 0; l < 32; l++)
                    if (Shared(list[i].Layer, l)) movingMax[l] = list[i].Order;
            }
            if (!any) return null;
            var byKey = new Dictionary<Key, Plan>();
            var plans = new List<Plan>();
            for (int i = 0; i < list.Count; i++)
            {
                if (list[i].Candidate == null || list[i].Order <= movingMax[list[i].Layer & 31]) continue;
                Plan p;
                if (!byKey.TryGetValue(list[i].Key, out p))
                {
                    p = new Plan();
                    p.Key = list[i].Key;
                    p.MinOrder = list[i].Order;
                    byKey[list[i].Key] = p;
                    plans.Add(p);
                }
                p.Members.Add(i);
            }
            var bounds = new Dictionary<int, Bounds>();
            Func<int, Bounds> B = i =>
            {
                Bounds b;
                if (!bounds.TryGetValue(i, out b))
                {
                    b = list[i].Candidate.bounds;
                    bounds[i] = b;
                }
                return b;
            };
            for (int pi = 0; pi < plans.Count; pi++)
                if (plans[pi].Members.Count < s_MinGroup) plans[pi].Out = true;

            for (int round = 0; round < 64; round++)
            {
                bool changed = false;
                var inSet = new HashSet<int>();
                for (int pi = 0; pi < plans.Count; pi++)
                    if (!plans[pi].Out)
                        for (int k = 0; k < plans[pi].Members.Count; k++) inSet.Add(plans[pi].Members[k]);
                // (b) static candidates left out, newer than members they overlap.
                for (int pi = 0; pi < plans.Count && !changed; pi++)
                {
                    Plan g = plans[pi];
                    if (g.Out) continue;
                    for (int i = 0; i < list.Count && !g.Out; i++)
                    {
                        if (list[i].Candidate == null || inSet.Contains(i) || list[i].Order <= g.MinOrder ||
                            !Shared(list[i].Layer, g.Key.Layer))
                            continue;
                        for (int k = 0; k < g.Members.Count; k++)
                        {
                            int m = g.Members[k];
                            if (list[m].Order >= list[i].Order) break;
                            if (Overlap(B(m), B(i))) { g.Out = true; changed = true; break; }
                        }
                    }
                }
                if (changed) continue;
                // Groups interleaving: made in order of their oldest member; a member of a later-made group older than
                // a member of an earlier-made one would now draw over it.
                var live = new List<Plan>();
                for (int pi = 0; pi < plans.Count; pi++)
                    if (!plans[pi].Out) live.Add(plans[pi]);
                live.Sort((a, b) => a.MinOrder.CompareTo(b.MinOrder));
                for (int x = 0; x < live.Count && !changed; x++)
                {
                    for (int y = x + 1; y < live.Count && !changed; y++)
                    {
                        Plan early = live[x], later = live[y];
                        if (!Shared(early.Key.Layer, later.Key.Layer)) continue;
                        // Members of `later` older than the newest of `early`.
                        long earlyMax = list[early.Members[early.Members.Count - 1]].Order;
                        for (int a = 0; a < later.Members.Count && !changed; a++)
                        {
                            int ma = later.Members[a];
                            if (list[ma].Order >= earlyMax) break;
                            for (int b = early.Members.Count - 1; b >= 0; b--)
                            {
                                int mb = early.Members[b];
                                if (list[mb].Order <= list[ma].Order) break;
                                if (Overlap(B(ma), B(mb)))
                                {
                                    Plan drop = early.Members.Count < later.Members.Count ? early : later;
                                    drop.Out = true;
                                    changed = true;
                                    break;
                                }
                            }
                        }
                    }
                }
                if (!changed) break;
            }

            var keep = new List<Plan>();
            long oldest = long.MaxValue;
            for (int pi = 0; pi < plans.Count; pi++)
            {
                if (plans[pi].Out) continue;
                keep.Add(plans[pi]);
                if (plans[pi].MinOrder < oldest) oldest = plans[pi].MinOrder;
            }
            if (keep.Count == 0) return new List<Group>();
            keep.Sort((a, b) => a.MinOrder.CompareTo(b.MinOrder));
            var watched = new List<Renderer>();
            for (int i = 0; i < list.Count; i++)
            {
                if (list[i].Idle == null || list[i].Order <= oldest) continue;
                bool shares = false;
                for (int pi = 0; pi < keep.Count && !shares; pi++) shares = Shared(list[i].Layer, keep[pi].Key.Layer);
                if (shares) watched.Add(list[i].Idle);
            }
            var made = new List<Group>();
            for (int pi = 0; pi < keep.Count; pi++)
            {
                var members = new List<SpriteRenderer>(keep[pi].Members.Count);
                for (int k = 0; k < keep[pi].Members.Count; k++) members.Add(list[keep[pi].Members[k]].Candidate);
                Group g = MakeGroup(members);
                if (g == null)
                {
                    for (int j = 0; j < made.Count; j++) Revert(made[j], "a group of its bucket couldn't be made");
                    return new List<Group>();
                }
                g.Watched = watched;
                made.Add(g);
            }
            return made;
        }

        static readonly HashSet<int> s_MemberIds = new HashSet<int>();

        static bool IsMember(SpriteRenderer sr)
        {
            return s_MemberIds.Contains(sr.GetInstanceID());
        }

        static readonly List<Vector3> s_Verts = new List<Vector3>();
        static readonly List<Vector2> s_Uvs = new List<Vector2>();
        static readonly List<Color32> s_Cols = new List<Color32>();
        static readonly List<int> s_Tris = new List<int>();

        static Transform CommonAncestor(Transform a, Transform b)
        {
            for (Transform x = a; x != null; x = x.parent)
                for (Transform y = b; y != null; y = y.parent)
                    if (ReferenceEquals(x, y)) return x;
            return null;
        }

        static Group MakeGroup(List<SpriteRenderer> sprites)
        {
            SpriteRenderer first = sprites[0];
            Transform parent = first.transform.parent;
            for (int i = 1; i < sprites.Count && parent != null; i++)
                parent = CommonAncestor(parent, sprites[i].transform);
            if (parent == null) return null;

            Matrix4x4 toParent = parent.worldToLocalMatrix;
            s_Verts.Clear();
            s_Uvs.Clear();
            s_Cols.Clear();
            s_Tris.Clear();
            var g = new Group();
            for (int i = 0; i < sprites.Count; i++)
            {
                SpriteRenderer sr = sprites[i];
                Sprite sp = sr.sprite;
                Vector2[] v = sp.vertices;
                Vector2[] uv = sp.uv;
                ushort[] tri = sp.triangles;
                if (v == null || uv == null || tri == null || v.Length != uv.Length) return null;
                if (s_Verts.Count + v.Length > 65000) return null;
                Transform t = sr.transform;
                Matrix4x4 m = toParent * t.localToWorldMatrix;
                float fx = sr.flipX ? -1f : 1f, fy = sr.flipY ? -1f : 1f;
                Color32 c = sr.color;
                int baseIndex = s_Verts.Count;
                for (int k = 0; k < v.Length; k++)
                {
                    s_Verts.Add(m.MultiplyPoint3x4(new Vector3(v[k].x * fx, v[k].y * fy, 0f)));
                    s_Uvs.Add(uv[k]);
                    s_Cols.Add(c);
                }
                for (int k = 0; k < tri.Length; k++) s_Tris.Add(baseIndex + tri[k]);

                var mb = new Member();
                mb.R = sr;
                mb.T = t;
                mb.Go = sr.gameObject;
                mb.Id = sr.GetInstanceID();
                mb.L2W = t.localToWorldMatrix;
                mb.Sprite = sp;
                mb.Color = sr.color;
                mb.FlipX = sr.flipX;
                mb.FlipY = sr.flipY;
                mb.SortingLayer = sr.sortingLayerID;
                mb.SortingOrder = sr.sortingOrder;
                mb.Mat = sr.sharedMaterial;
                g.Members.Add(mb);
            }
            if (g.Members.Count < s_MinGroup) return null;

            var mesh = new Mesh();
            mesh.name = "RubStaticSprites";
            mesh.SetVertices(s_Verts);
            mesh.SetUVs(0, s_Uvs);
            mesh.SetColors(s_Cols);
            mesh.SetTriangles(s_Tris, 0);
            mesh.RecalculateBounds();
            mesh.UploadMeshData(true);

            var host = new GameObject("RubStaticSprites");
            host.layer = first.gameObject.layer;
            host.transform.SetParent(parent, false);
            host.AddComponent<MeshFilter>().sharedMesh = mesh;
            var mr = host.AddComponent<MeshRenderer>();
            mr.sharedMaterial = first.sharedMaterial;
            mr.sortingLayerID = first.sortingLayerID;
            mr.sortingOrder = first.sortingOrder;
            if (s_PropMainTex < 0) s_PropMainTex = Shader.PropertyToID("_MainTex");
            var mpb = new MaterialPropertyBlock();
            mpb.SetTexture(s_PropMainTex, first.sprite.texture);
            mr.SetPropertyBlock(mpb);

            for (int i = 0; i < g.Members.Count; i++)
            {
                g.Members[i].R.enabled = false;
                s_MemberIds.Add(g.Members[i].Id);
            }
            g.Host = host;
            g.Mesh = mesh;
            g.Parent = parent;
            g.ParentL2W = parent.localToWorldMatrix;
            g.Name = parent.name + "/" + first.sharedMaterial.name + "/" + first.sprite.texture.name;
            Debug.Log("RUB_STATIC_SPRITES group " + g.Name + ": " + g.Members.Count + " sprites, " + s_Verts.Count +
                      " vertices, sorting " + first.sortingLayerID + "/" + first.sortingOrder + ", layer " +
                      first.gameObject.layer + ", mesh id " + host.GetInstanceID());
            return g;
        }

        // ------------------------------------------------------------------ change checks

        static void Check()
        {
            int budget = s_CheckPerFrame;
            int groups = s_Groups.Count;
            for (int n = 0; n < groups && budget > 0; n++)
            {
                if (s_CheckGroup >= s_Groups.Count) s_CheckGroup = 0;
                Group g = s_Groups[s_CheckGroup];
                if (g.Dead || g.Host == null)
                {
                    DropGroup(s_CheckGroup);
                    groups--;
                    n--;
                    continue;
                }
                int take = Math.Min(budget, g.Members.Count);
                string why = null;
                for (int k = 0; k < take && why == null; k++)
                {
                    if (g.Next >= g.Members.Count) g.Next = 0;
                    why = Changed(g.Members[g.Next]);
                    g.Next++;
                    budget--;
                }
                // Watched renderers are cheap to check: one each frame on top of the members.
                if (why == null && g.Watched != null && g.Watched.Count > 0)
                {
                    if (g.NextWatched >= g.Watched.Count) g.NextWatched = 0;
                    why = WatchedDraws(g.Watched[g.NextWatched++]);
                }
                if (why != null) Revert(g, why);
                s_CheckGroup++;
            }
        }

        // A group whose scene went away (or that was put back): forget it.
        static void DropGroup(int index)
        {
            Group g = s_Groups[index];
            for (int i = 0; i < g.Members.Count; i++) s_MemberIds.Remove(g.Members[i].Id);
            s_Groups.RemoveAt(index);
        }

        static string Changed(Member m)
        {
            if (m.R == null || m.Go == null) return "destroyed";
            if (m.R.enabled) return "renderer turned on";
            if (!m.Go.activeInHierarchy) return "turned off";
            if (m.T.localToWorldMatrix != m.L2W) return "moved";
            if (!ReferenceEquals(m.R.sprite, m.Sprite)) return "sprite";
            if (m.R.color != m.Color) return "colour";
            if (m.R.flipX != m.FlipX || m.R.flipY != m.FlipY) return "flip";
            if (m.R.sortingLayerID != m.SortingLayer || m.R.sortingOrder != m.SortingOrder) return "sorting";
            if (!ReferenceEquals(m.R.sharedMaterial, m.Mat)) return "material";
            return null;
        }

        static void Revert(Group g, string why)
        {
            g.Dead = true;
            int back = 0;
            for (int i = 0; i < g.Members.Count; i++)
            {
                s_MemberIds.Remove(g.Members[i].Id);
                SpriteRenderer r = g.Members[i].R;
                if (r != null) { r.enabled = true; back++; }
            }
            if (g.Host != null) UnityEngine.Object.Destroy(g.Host);
            if (g.Mesh != null) UnityEngine.Object.Destroy(g.Mesh);
            g.Host = null;
            g.Mesh = null;
            Debug.Log("RUB_STATIC_SPRITES revert " + g.Name + " (" + why + "): " + back + " sprites back at f=" + Time.frameCount);
        }
    }
}
