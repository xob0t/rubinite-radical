// "distort" part of the Vita Low preset, and a draw-coverage dump for finding what fills the screen.
//
// distort: an AllIn1SpriteShader sprite with DISTORT_ON that covers a large share of the main camera's view (water
// layers, the dark blurs under platforms, mist, reflections) draws without the distortion. On the Vita GPU the
// distortion is a second texture fetch plus a dependent read of the sprite texture for every pixel, and these sprites
// cover most of the screen. The renderer gets a copy of its material with DISTORT_ON off (one copy per material, so
// sprites that shared a material still share one); the sprite stops wobbling, nothing else changes. Revert puts the
// original material back on any renderer still showing our copy.
//
// RUBINITE_LOW_DUMP_DRAWS=<frame>[,<frame>...] (or RADICAL_GAME_LOW_DUMP_DRAWS): on those frames, log every enabled
// renderer the main camera, or an orthographic camera drawing into a texture (the slice screen's), can see whose
// bounds cover at least 2% of its view: share of the view, renderer type, path, material, shader, keywords, sorting
// layer and order, and for a sprite its texture and how far it is minified (texels per target pixel). Diagnostic
// only, off by default.

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using UnityEngine;

namespace RubCompat
{
    public static partial class VitaLowCuts
    {
        struct DistortSwap
        {
            public Renderer Renderer;
            public int Id;
            public Material Original;
            public Material Clone;
        }

        struct DistortGroupEntry
        {
            public Renderer Renderer;
            public int Id;
            public string Path;
        }

        sealed class DistortPendingGroup
        {
            public Material Material;
            public float TotalArea;
            public readonly List<DistortGroupEntry> Items = new List<DistortGroupEntry>(16);
        }

        static readonly List<DistortSwap> s_DistortSwaps = new List<DistortSwap>();
        static readonly HashSet<int> s_DistortSwapIds = new HashSet<int>();
        static readonly Dictionary<int, Material> s_DistortClones = new Dictionary<int, Material>();
        static readonly Dictionary<int, DistortPendingGroup> s_DistortPendingGroups = new Dictionary<int, DistortPendingGroup>();
        static Camera s_DistortCam;
        static float s_DistortViewArea;
        static int s_DistortCamMask;

        static int[] s_DumpDrawFrames;

        static void InitDistortDump()
        {
            string raw = VitaEnv.Get("RUBINITE_LOW_DUMP_DRAWS", "RADICAL_GAME_LOW_DUMP_DRAWS");
            if (string.IsNullOrEmpty(raw)) return;
            var frames = new List<int>();
            string[] parts = raw.Split(s_Comma);
            for (int i = 0; i < parts.Length; i++)
            {
                int f;
                if (int.TryParse(parts[i].Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out f) && f > 0)
                    frames.Add(f);
            }
            if (frames.Count > 0) s_DumpDrawFrames = frames.ToArray();
        }

        static bool HasDrawDump
        {
            get { return s_DumpDrawFrames != null; }
        }

        // Main camera view for the "distort" size rule, taken once per scan.
        static void PrepareDistortScan()
        {
            s_DistortPendingGroups.Clear();
            s_DistortCam = Camera.main;
            s_DistortViewArea = 0f;
            s_DistortCamMask = 0;
            if (s_DistortCam == null || !s_DistortCam.orthographic) return;
            float h = s_DistortCam.orthographicSize * 2f;
            s_DistortViewArea = h * h * s_DistortCam.aspect;
            s_DistortCamMask = s_DistortCam.cullingMask;
        }

        static void ClearDistortScanPending()
        {
            if (s_DistortPendingGroups.Count > 0)
                s_DistortPendingGroups.Clear();
        }

        static int DistortSwapCount()
        {
            return s_DistortSwaps.Count;
        }

        static bool AncestorMaskIsOnlySpriteMask(Transform t)
        {
            if (t == null) return false;
            bool sawSpriteMask = false;
            for (Transform cur = t.parent; cur != null; cur = cur.parent)
            {
                if (ContainsCI(cur.name, "mask"))
                {
                    if (cur.GetComponent<SpriteMask>() == null) return false;
                    sawSpriteMask = true;
                }
            }
            return sawSpriteMask;
        }

        static void ApplyStaticDistort(Renderer r, int id, Material m, string path, float areaOrGroupArea, bool fromGroup)
        {
            if (r == null || m == null || s_DistortSwapIds.Contains(id)) return;
            int mid = m.GetInstanceID();
            Material clone;
            if (!s_DistortClones.TryGetValue(mid, out clone) || clone == null)
            {
                string[] toDisable;
                if (!PlanStaticDistortKeywords(m.shaderKeywords, out toDisable)) return;
                clone = new Material(m);
                clone.name = m.name + " (Vita static)";
                for (int i = 0; i < toDisable.Length; i++)
                    clone.DisableKeyword(toDisable[i]);
                s_DistortClones[mid] = clone;
            }
            r.sharedMaterial = clone;
            VitaHotScriptCuts.NotifyRendererBaseMaterialReplaced(r, clone);
            s_DistortSwapIds.Add(id);
            s_DistortSwaps.Add(new DistortSwap { Renderer = r, Id = id, Original = m, Clone = clone });
            if (s_DumpGlow)
            {
                Debug.Log("RUB_LOW_DISTORT " + r.gameObject.scene.name + " | " + path + " | " + m.name +
                          (fromGroup ? " | group_share=" : " | share=") +
                          (areaOrGroupArea / s_DistortViewArea).ToString("0.00", CultureInfo.InvariantCulture));
            }
        }

        static void TryStaticDistort(Renderer r, int id, Material m, string shader)
        {
            m = VitaHotScriptCuts.ResolveBaseMaterialForRenderer(r, m);
            if (m == null || s_DistortViewArea <= 0f) return;
            if (s_DistortSwapIds.Contains(id)) return;
            if (!(r is SpriteRenderer)) return;
            if (!shader.StartsWith("AllIn1SpriteShader/", StringComparison.Ordinal)) return;
            if (!m.IsKeywordEnabled("DISTORT_ON")) return;
            int layer = r.gameObject.layer;
            bool mainDraws = (s_DistortCamMask & (1 << layer)) != 0;
            if (!mainDraws || layer == 5 || layer == 27) return;
            Bounds b = r.bounds;
            SpriteRenderer sr = (SpriteRenderer)r;
            Sprite sp = sr.sprite;
            Vector3 sb = sp != null ? sp.bounds.size : Vector3.zero;
            Vector3 ls = sp != null ? sr.transform.lossyScale : Vector3.zero;
            float area = ComputeDistortSpriteArea(
                b.size.x, b.size.y, sb.x, sb.y, ls.x, ls.y, r.gameObject.activeInHierarchy);
            if (area <= 0f) return;
            string rootName;
            string path = BuildPathScratch(r.transform, out rootName);
            bool ancestorMaskIsSpriteMaskOnly = !ContainsCI(r.name, "mask") &&
                                                ContainsCI(path, "mask") &&
                                                AncestorMaskIsOnlySpriteMask(r.transform);
            if (!IsStaticDistortEligible(shader, true, r.name, path, layer,
                                         IsExcludedRendererHierarchy(r), mainDraws, m.name,
                                         ancestorMaskIsSpriteMaskOnly))
                return;
            string[] plannedDisable;
            if (!PlanStaticDistortKeywords(m.shaderKeywords, out plannedDisable))
                return;
            if (area >= DistortMinViewShare * s_DistortViewArea)
            {
                ApplyStaticDistort(r, id, m, path, area, false);
                return;
            }
            // Scene-level shared-material grouping: sums bounds across all eligible sprites sharing one Material
            // (including spatially separated subtrees/rooms such as Memory4_AlcinaWatcher and Mira_InfiniteCorridor).
            // Excluded hierarchies/players/bosses are already filtered by IsStaticDistortEligible above.
            int mid = m.GetInstanceID();
            DistortPendingGroup group;
            if (!s_DistortPendingGroups.TryGetValue(mid, out group))
            {
                group = new DistortPendingGroup { Material = m };
                s_DistortPendingGroups[mid] = group;
            }
            group.TotalArea += area;
            group.Items.Add(new DistortGroupEntry { Renderer = r, Id = id, Path = s_DumpGlow ? path : null });
        }

        static void FinishDistortScan()
        {
            if (s_DistortPendingGroups.Count == 0 || s_DistortViewArea <= 0f) return;
            foreach (KeyValuePair<int, DistortPendingGroup> kv in s_DistortPendingGroups)
            {
                DistortPendingGroup group = kv.Value;
                if (group.Material == null) continue;
                if (!ShouldStaticDistortGroup(group.Items.Count, group.TotalArea, s_DistortViewArea)) continue;
                for (int i = 0; i < group.Items.Count; i++)
                {
                    DistortGroupEntry item = group.Items[i];
                    if (item.Renderer == null) continue;
                    Material currentBase = VitaHotScriptCuts.ResolveBaseMaterialForRenderer(
                        item.Renderer, item.Renderer.sharedMaterial);
                    if (currentBase != group.Material) continue;
                    ApplyStaticDistort(item.Renderer, item.Id, group.Material, item.Path ?? "", group.TotalArea, true);
                }
            }
            s_DistortPendingGroups.Clear();
        }

        static void PruneDistortSwaps()
        {
            for (int i = s_DistortSwaps.Count - 1; i >= 0; i--)
            {
                if (s_DistortSwaps[i].Renderer == null)
                {
                    s_DistortSwapIds.Remove(s_DistortSwaps[i].Id);
                    s_DistortSwaps.RemoveAt(i);
                }
            }
            if (s_DistortClones.Count == 0) return;
            HashSet<int> liveCloneIds = null;
            for (int i = 0; i < s_DistortSwaps.Count; i++)
            {
                Material clone = s_DistortSwaps[i].Clone;
                if (clone == null) continue;
                if (liveCloneIds == null) liveCloneIds = new HashSet<int>();
                liveCloneIds.Add(clone.GetInstanceID());
            }
            List<int> deadKeys = null;
            foreach (KeyValuePair<int, Material> kv in s_DistortClones)
            {
                Material clone = kv.Value;
                if (clone == null || liveCloneIds == null || !liveCloneIds.Contains(clone.GetInstanceID()))
                {
                    if (deadKeys == null) deadKeys = new List<int>();
                    deadKeys.Add(kv.Key);
                }
            }
            if (deadKeys != null)
            {
                for (int i = 0; i < deadKeys.Count; i++)
                {
                    int key = deadKeys[i];
                    Material clone;
                    if (s_DistortClones.TryGetValue(key, out clone))
                    {
                        s_DistortClones.Remove(key);
                        if (clone != null)
                        {
                            VitaHotScriptCuts.DisposeIdleGlitchCloneForBase(clone.GetInstanceID());
                            UnityEngine.Object.Destroy(clone);
                        }
                    }
                }
            }
        }

        static void RevertDistort()
        {
            for (int i = 0; i < s_DistortSwaps.Count; i++)
            {
                DistortSwap s = s_DistortSwaps[i];
                if (s.Renderer == null) continue;
                Material currentBase = VitaHotScriptCuts.ResolveBaseMaterialForRenderer(
                    s.Renderer, s.Renderer.sharedMaterial);
                if (ShouldRestoreMaterialOnRevert(currentBase == s.Clone))
                {
                    s.Renderer.sharedMaterial = s.Original;
                    VitaHotScriptCuts.NotifyRendererBaseMaterialReplaced(s.Renderer, s.Original);
                }
            }
            s_DistortSwaps.Clear();
            s_DistortSwapIds.Clear();
            foreach (KeyValuePair<int, Material> kv in s_DistortClones)
            {
                if (kv.Value != null)
                {
                    VitaHotScriptCuts.DisposeIdleGlitchCloneForBase(kv.Value.GetInstanceID());
                    UnityEngine.Object.Destroy(kv.Value);
                }
            }
            s_DistortClones.Clear();
        }

        static void TickDrawDump(int frame)
        {
            int[] frames = s_DumpDrawFrames;
            bool due = false;
            for (int i = 0; i < frames.Length; i++)
                if (frames[i] == frame) { due = true; break; }
            if (!due) return;

            Camera main = Camera.main;
            if (main == null || !main.orthographic)
                Debug.Log("RUB_DRAWS f=" + frame + " no orthographic main camera");
            Camera[] cams = Camera.allCameras;
            Renderer[] all = UnityEngine.Object.FindObjectsByType<Renderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None);
            for (int ci = 0; ci < cams.Length; ci++)
            {
                Camera cam = cams[ci];
                // The main camera and every orthographic camera that draws into a texture (the slice screen's).
                if (cam == null || !cam.orthographic || (cam != main && cam.targetTexture == null)) continue;
                DumpCameraDraws(frame, cam, all);
            }
        }

        static void DumpCameraDraws(int frame, Camera cam, Renderer[] all)
        {
            CultureInfo inv = CultureInfo.InvariantCulture;
            float h = cam.orthographicSize * 2f;
            float w = h * cam.aspect;
            Vector3 c = cam.transform.position;
            float vx0 = c.x - w * 0.5f, vx1 = c.x + w * 0.5f, vy0 = c.y - h * 0.5f, vy1 = c.y + h * 0.5f;
            float view = w * h;
            // Pixels of the camera's target per world unit: a sprite's texels per unit over this is how much it is
            // minified (above 1) or magnified.
            float pxPerUnit = cam.pixelHeight / h;
            int mask = cam.cullingMask;
            double total = 0;
            int listed = 0;
            var sb = new StringBuilder(256);
            for (int i = 0; i < all.Length; i++)
            {
                Renderer r = all[i];
                if (r == null || !r.enabled || (mask & (1 << r.gameObject.layer)) == 0) continue;
                Bounds b = r.bounds;
                float x0 = Mathf.Max(vx0, b.min.x), x1 = Mathf.Min(vx1, b.max.x);
                float y0 = Mathf.Max(vy0, b.min.y), y1 = Mathf.Min(vy1, b.max.y);
                if (x1 <= x0 || y1 <= y0) continue;
                float share = (x1 - x0) * (y1 - y0) / view;
                total += share;
                if (share < 0.02f) continue;
                listed++;
                Material m = r.sharedMaterial;
                sb.Length = 0;
                sb.Append("RUB_DRAWS f=").Append(frame)
                  .Append(" cam=").Append(cam.name)
                  .Append(" share=").Append(share.ToString("0.00", inv))
                  .Append(" type=").Append(r.GetType().Name)
                  .Append(" path=").Append(FullPath(r.transform))
                  .Append(" layer=").Append(r.gameObject.layer)
                  .Append(" sort=").Append(r.sortingLayerName).Append('/').Append(r.sortingOrder)
                  .Append(" mat=").Append(m != null ? m.name : "null")
                  .Append(" shader=").Append(GetShaderName(m));
                if (m != null)
                {
                    string[] kws = m.shaderKeywords;
                    if (kws != null && kws.Length > 0) sb.Append(" kw=").Append(string.Join("+", kws));
                }
                SpriteRenderer sr = r as SpriteRenderer;
                if (sr != null)
                {
                    sb.Append(" maskint=").Append((int)sr.maskInteraction);
                    Sprite sp = sr.sprite;
                    if (sp != null && sp.texture != null)
                    {
                        Vector3 s = sr.transform.lossyScale;
                        float scale = Mathf.Max(1e-6f, Mathf.Min(Mathf.Abs(s.x), Mathf.Abs(s.y)));
                        sb.Append(" tex=").Append(sp.texture.name).Append(' ')
                          .Append(sp.texture.width).Append('x').Append(sp.texture.height)
                          .Append(" minify=").Append((sp.pixelsPerUnit / scale / pxPerUnit).ToString("0.00", inv));
                    }
                }
                Debug.Log(sb.ToString());
            }
            Debug.Log("RUB_DRAWS f=" + frame + " scene=" + CurrentSceneName() + " listed=" + listed +
                      " covered_views=" + total.ToString("0.00", inv) + " cam=" + cam.name +
                      " px_per_unit=" + pxPerUnit.ToString("0.0", inv) + " target=" +
                      (cam.targetTexture != null ? cam.targetTexture.name + " " + cam.pixelWidth + "x" + cam.pixelHeight
                                                 : "screen"));
        }
    }
}
