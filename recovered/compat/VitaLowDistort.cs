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
using UnityEngine.Playables;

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
            public int StripMask;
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
        static readonly Dictionary<int, int> s_DistortSwapIndex = new Dictionary<int, int>();
        static readonly Dictionary<long, Material> s_DistortClones = new Dictionary<long, Material>();
        static readonly Dictionary<int, DistortPendingGroup> s_DistortPendingGroups = new Dictionary<int, DistortPendingGroup>();
        static readonly HashSet<int> s_DissolveRendererIds = new HashSet<int>();
        static readonly int k_FadeAmountId = Shader.PropertyToID("_FadeAmount");
        static Camera s_DistortCam;
        static float s_DistortViewArea;
        static int s_DistortCamMask;

        static int[] s_DumpDrawFrames;

        static void InitDistortDump()
        {
            string raw = GetEnv("RUBINITE_LOW_DUMP_DRAWS", "RADICAL_GAME_LOW_DUMP_DRAWS");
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

        // Main camera view for the "distort" size rule, taken once per scan, plus SetDissolveFX targets.
        static void PrepareDistortScan()
        {
            s_DistortPendingGroups.Clear();
            s_DissolveRendererIds.Clear();
            SetDissolveFX[] dissolves = UnityEngine.Object.FindObjectsByType<SetDissolveFX>(
                FindObjectsInactive.Include, FindObjectsSortMode.None);
            for (int i = 0; i < dissolves.Length; i++)
            {
                SetDissolveFX fx = dissolves[i];
                if (fx == null) continue;
                if (fx.after != null)
                {
                    for (int j = 0; j < fx.after.Count; j++)
                        if (fx.after[j] != null) s_DissolveRendererIds.Add(fx.after[j].GetInstanceID());
                }
                if (fx.befort != null)
                {
                    for (int j = 0; j < fx.befort.Count; j++)
                        if (fx.befort[j] != null) s_DissolveRendererIds.Add(fx.befort[j].GetInstanceID());
                }
            }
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
            if (s_DissolveRendererIds.Count > 0)
                s_DissolveRendererIds.Clear();
        }

        static int DistortSwapCount()
        {
            return s_DistortSwaps.Count;
        }

        static Material GetOrCreateKeywordStripClone(Material orig, int stripMask)
        {
            long key = ((long)orig.GetInstanceID() << 4) | (uint)(stripMask & 0xF);
            Material clone;
            if (!s_DistortClones.TryGetValue(key, out clone) || clone == null)
            {
                clone = new Material(orig);
                clone.name = orig.name + " (Vita static)";
                if ((stripMask & DeadKwDistort) != 0) clone.DisableKeyword("DISTORT_ON");
                if ((stripMask & DeadKwFade) != 0) clone.DisableKeyword("FADE_ON");
                s_DistortClones[key] = clone;
            }
            return clone;
        }

        static void ApplyKeywordStrip(Renderer r, int id, Material origMat, int stripMask, string path, float areaOrGroupArea, bool fromGroup)
        {
            if (r == null || origMat == null || stripMask == 0) return;
            int idx;
            if (s_DistortSwapIndex.TryGetValue(id, out idx))
            {
                DistortSwap existing = s_DistortSwaps[idx];
                int combined = existing.StripMask | stripMask;
                if (combined == existing.StripMask) return;
                if (r.sharedMaterial != existing.Clone) return;
                Material upgraded = GetOrCreateKeywordStripClone(existing.Original, combined);
                r.sharedMaterial = upgraded;
                existing.Clone = upgraded;
                existing.StripMask = combined;
                s_DistortSwaps[idx] = existing;
                if (s_DumpGlow)
                {
                    Debug.Log("RUB_LOW_DISTORT " + r.gameObject.scene.name + " | " + path + " | " + existing.Original.name +
                              " | mask=" + combined +
                              (fromGroup && s_DistortViewArea > 0f
                                  ? " | group_share=" + (areaOrGroupArea / s_DistortViewArea).ToString("0.00", CultureInfo.InvariantCulture)
                                  : ""));
                }
                return;
            }

            Material clone = GetOrCreateKeywordStripClone(origMat, stripMask);
            r.sharedMaterial = clone;
            s_DistortSwapIndex[id] = s_DistortSwaps.Count;
            s_DistortSwaps.Add(new DistortSwap
            {
                Renderer = r,
                Id = id,
                Original = origMat,
                Clone = clone,
                StripMask = stripMask,
            });
            if (s_DumpGlow)
            {
                Debug.Log("RUB_LOW_DISTORT " + r.gameObject.scene.name + " | " + path + " | " + origMat.name +
                          " | mask=" + stripMask +
                          (areaOrGroupArea > 0f && s_DistortViewArea > 0f
                              ? (fromGroup ? " | group_share=" : " | share=") +
                                (areaOrGroupArea / s_DistortViewArea).ToString("0.00", CultureInfo.InvariantCulture)
                              : ""));
            }
        }

        static bool HasAnimatorOrDirectorInParents(Transform t)
        {
            for (Transform p = t; p != null; p = p.parent)
            {
                if (p.GetComponent<Animator>() != null || p.GetComponent<PlayableDirector>() != null)
                    return true;
            }
            return false;
        }

        static bool MpaDrivesProperty(MaterialPropertyAnimator mpa, string propName)
        {
            if (mpa == null) return false;
            return (mpa.float1Enabled && string.Equals(mpa.float1Name, propName, StringComparison.Ordinal)) ||
                   (mpa.float2Enabled && string.Equals(mpa.float2Name, propName, StringComparison.Ordinal)) ||
                   (mpa.float3Enabled && string.Equals(mpa.float3Name, propName, StringComparison.Ordinal)) ||
                   (mpa.float4Enabled && string.Equals(mpa.float4Name, propName, StringComparison.Ordinal)) ||
                   (mpa.float5Enabled && string.Equals(mpa.float5Name, propName, StringComparison.Ordinal));
        }

        static void TryStaticDistort(Renderer r, int id, Material m, string shader)
        {
            if (m == null) return;
            if (!(r is SpriteRenderer)) return;
            if (!shader.StartsWith("AllIn1SpriteShader/", StringComparison.Ordinal)) return;

            bool hasDistort = m.IsKeywordEnabled("DISTORT_ON");
            bool hasFade = m.IsKeywordEnabled("FADE_ON");
            if (!hasDistort && !hasFade) return;

            bool excludedHierarchy = IsExcludedRendererHierarchy(r);
            int deadMask = 0;
            if (!excludedHierarchy && hasFade && !s_DistortSwapIndex.ContainsKey(id))
            {
                float fadeAmt = m.HasProperty(k_FadeAmountId) ? m.GetFloat(k_FadeAmountId) : 0f;
                if (fadeAmt <= -0.099f)
                {
                    bool hasDissolve = s_DissolveRendererIds.Contains(id);
                    bool hasChangeVal = r.GetComponent<ChangeAllInOneValue>() != null;
                    MaterialPropertyAnimator mpa = r.GetComponent<MaterialPropertyAnimator>();
                    bool hasMpa = mpa != null;
                    bool mpaFade = hasMpa && MpaDrivesProperty(mpa, "_FadeAmount");
                    bool hasAnimParent = !hasMpa && HasAnimatorOrDirectorInParents(r.transform);
                    deadMask = ComputeDeadAllIn1KeywordMask(
                        shader,
                        true, fadeAmt,
                        hasDissolve,
                        hasChangeVal,
                        hasMpa, mpaFade,
                        hasAnimParent);
                }
            }

            if (deadMask != 0)
            {
                string rootUnused;
                string deadPath = s_DumpGlow ? BuildPathScratch(r.transform, out rootUnused) : "";
                ApplyKeywordStrip(r, id, m, deadMask, deadPath, 0f, false);
            }

            if (!hasDistort || s_DistortViewArea <= 0f) return;
            int existingIdx;
            if (s_DistortSwapIndex.TryGetValue(id, out existingIdx) &&
                (s_DistortSwaps[existingIdx].StripMask & DeadKwDistort) != 0)
                return;

            int layer = r.gameObject.layer;
            bool mainDraws = (s_DistortCamMask & (1 << layer)) != 0;
            if (!mainDraws || layer == 5 || layer == 27) return;
            Bounds b = r.bounds;
            float area = b.size.x * b.size.y;
            if (area <= 0f)
            {
                SpriteRenderer sr = (SpriteRenderer)r;
                Sprite sp = sr.sprite;
                if (sp != null)
                {
                    Vector3 sb = sp.bounds.size;
                    Vector3 ls = sr.transform.lossyScale;
                    area = Mathf.Abs(sb.x * ls.x * sb.y * ls.y);
                }
            }
            if (area <= 0f) return;
            string rootName;
            string path = BuildPathScratch(r.transform, out rootName);
            if (!IsStaticDistortEligible(shader, true, r.name, path, layer,
                                         excludedHierarchy, mainDraws, m.name))
                return;
            if (area >= DistortMinViewShare * s_DistortViewArea)
            {
                ApplyKeywordStrip(r, id, m, DeadKwDistort, path, area, false);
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
                    int existingIdx;
                    bool matches = item.Renderer.sharedMaterial == group.Material ||
                        (s_DistortSwapIndex.TryGetValue(item.Id, out existingIdx) &&
                         s_DistortSwaps[existingIdx].Original == group.Material &&
                         item.Renderer.sharedMaterial == s_DistortSwaps[existingIdx].Clone);
                    if (!matches) continue;
                    ApplyKeywordStrip(item.Renderer, item.Id, group.Material, DeadKwDistort, item.Path ?? "", group.TotalArea, true);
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
                    int removedId = s_DistortSwaps[i].Id;
                    int last = s_DistortSwaps.Count - 1;
                    if (i != last)
                    {
                        DistortSwap moved = s_DistortSwaps[last];
                        s_DistortSwaps[i] = moved;
                        s_DistortSwapIndex[moved.Id] = i;
                    }
                    s_DistortSwaps.RemoveAt(last);
                    s_DistortSwapIndex.Remove(removedId);
                }
            }
        }

        static void RevertDistort()
        {
            VitaHotScriptCuts.RevertMaterialPropertyAnimatorClones();
            for (int i = 0; i < s_DistortSwaps.Count; i++)
            {
                DistortSwap s = s_DistortSwaps[i];
                if (s.Renderer != null && ShouldRestoreMaterialOnRevert(s.Renderer.sharedMaterial == s.Clone))
                    s.Renderer.sharedMaterial = s.Original;
            }
            s_DistortSwaps.Clear();
            s_DistortSwapIndex.Clear();
            foreach (KeyValuePair<long, Material> kv in s_DistortClones)
                if (kv.Value != null) UnityEngine.Object.Destroy(kv.Value);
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
