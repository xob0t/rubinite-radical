// "mesh-particles" part of the Vita Low preset: low-poly swirl substitute + triangle-budget emission cap
// for 3D Mesh ParticleSystems (ParticleSystemRenderMode.Mesh).
//
// CultLevel's Priest wind attack (WindSwirlsLeft/Right -> 3x WindSwirl/FX) emits extrudedSurface1 (612 verts,
// 1,010 tris) at rateOverTime=200 x 0.3s = 60 live meshes per swirl = 180 live meshes (110,160 verts,
// 181,800 triangles/frame), overflowing transient vertex/index rings and saturating SGX543. The same
// extrudedSurface1 mesh is also used by CultLevel's Tornado emitters (up to 120 live meshes) and 10 pooled
// player projectile prefabs (Needle, RoyKnife, TalismanProjectile).
//
// 1. Replaces ultra-dense extrudedSurface1 with a procedural 68-vert / 96-tri helical ribbon substitute
//    matching its exact bounds, radial taper, rise, UV mapping and winding (cached per original Mesh ID;
//    CPU data kept readable for Radical's particle mesh_template).
// 2. Caps steady-state emission rate and maxParticles generically whenever estLive * effectiveMeshTris
//    exceeds MeshPsMaxEffectiveTris (960 tris/system -> ~10 live rings per swirl, ~63x total triangle cut).
// 3. Covers both scene instances and loaded prefabs via Resources.FindObjectsOfTypeAll<ParticleSystemRenderer>(),
//    with full revert symmetry on RevertLow() (restoring prefabs, scene objects and any clones instantiated in between).

using System.Collections.Generic;
using System.Globalization;
using UnityEngine;

namespace RubCompat
{
    public static partial class VitaLowCuts
    {
        struct MeshPsSwap
        {
            public ParticleSystemRenderer Renderer;
            public int Id;
            public Mesh Original;
            public Mesh Substitute;
        }

        struct MeshPsCap
        {
            public ParticleSystem Ps;
            public int Id;
            public int OrigMax;
            public float OrigRate;
        }

        static readonly List<MeshPsSwap> s_MeshPsSwaps = new List<MeshPsSwap>();
        static readonly HashSet<int> s_MeshPsSwapIds = new HashSet<int>();
        static readonly Dictionary<int, Mesh> s_MeshPsSubstitutes = new Dictionary<int, Mesh>();
        static readonly Dictionary<int, Mesh> s_MeshPsSubToOrig = new Dictionary<int, Mesh>();
        static readonly List<MeshPsCap> s_MeshPsCaps = new List<MeshPsCap>();
        static readonly HashSet<int> s_MeshPsCapIds = new HashSet<int>();

        static Mesh GetOrCreateSwirlSubstitute(Mesh orig)
        {
            int origId = orig.GetInstanceID();
            Mesh sub;
            if (s_MeshPsSubstitutes.TryGetValue(origId, out sub) && sub != null)
                return sub;

            float[] posXyz;
            float[] uvXy;
            int[] tris;
            BuildExtrudedSurface1LowPolyData(out posXyz, out uvXy, out tris);

            Vector3[] verts = new Vector3[SwirlLowPolyVertexCount];
            Vector2[] uvs = new Vector2[SwirlLowPolyVertexCount];
            for (int i = 0; i < SwirlLowPolyVertexCount; i++)
            {
                int p = i * 3;
                int u = i * 2;
                verts[i] = new Vector3(posXyz[p], posXyz[p + 1], posXyz[p + 2]);
                uvs[i] = new Vector2(uvXy[u], uvXy[u + 1]);
            }

            sub = new Mesh();
            sub.name = orig.name + " (Vita low)";
            sub.hideFlags = HideFlags.DontUnloadUnusedAsset;
            sub.vertices = verts;
            sub.uv = uvs;
            sub.triangles = tris;
            sub.RecalculateNormals();
            sub.RecalculateBounds();
            // Keep CPU vertex/UV/index buffers readable for Radical's particle mesh_template.

            s_MeshPsSubstitutes[origId] = sub;
            s_MeshPsSubToOrig[sub.GetInstanceID()] = orig;
            return sub;
        }

        static int GetMeshTriangleCount(Mesh m)
        {
            if (m == null) return 0;
            int subCount = m.subMeshCount;
            uint totalIdx = 0u;
            for (int i = 0; i < subCount; i++)
                totalIdx += m.GetIndexCount(i);
            return (int)(totalIdx / 3u);
        }

        static float EstimateCurveAverage(ParticleSystem.MinMaxCurve c)
        {
            switch (c.mode)
            {
                case ParticleSystemCurveMode.Constant:
                    return c.constant;
                case ParticleSystemCurveMode.TwoConstants:
                    return 0.5f * (c.constantMin + c.constantMax);
                default:
                    return c.curveMultiplier;
            }
        }

        static bool HasUnsafeMeshPsHierarchy(ParticleSystem ps)
        {
            if (ps.gameObject.layer == 5) return true;
            Transform self = ps.transform;
            string parentName = self.parent != null ? self.parent.name : "";
            string rootName;
            string ancestorPath = BuildPathScratch(self, out rootName);
            if (IsTelegraphParticlePath(ps.name, parentName, ancestorPath))
                return true;

            for (Transform t = self; t != null; t = t.parent)
            {
                if (t.GetComponent<Canvas>() != null) return true;
                if (t.GetComponent<DoThingMatchParticle>() != null ||
                    t.GetComponent<SoundMatchParticle>() != null ||
                    t.GetComponent<Combustion_Debuff>() != null ||
                    t.GetComponent<EllipseParticleCountControl>() != null ||
                    t.GetComponent<ParticleLimiter>() != null ||
                    t.GetComponent<PoisonSmoke>() != null)
                    return true;
            }
            return false;
        }

        static void TryCutMeshParticleSystem(ParticleSystem ps, ParticleSystemRenderer psr)
        {
            if (ps == null || psr == null) return;
            if (psr.renderMode != ParticleSystemRenderMode.Mesh) return;
            Mesh orig = psr.mesh;
            if (orig == null) return;
            if (HasUnsafeMeshPsHierarchy(ps)) return;

            Mesh effectiveMesh = orig;
            int psrId = psr.GetInstanceID();
            if (!s_MeshPsSwapIds.Contains(psrId) && !s_MeshPsSubToOrig.ContainsKey(orig.GetInstanceID()))
            {
                if (ShouldReplaceSwirlParticleMesh(orig.name, orig.vertexCount))
                {
                    Mesh sub = GetOrCreateSwirlSubstitute(orig);
                    psr.mesh = sub;
                    effectiveMesh = sub;
                    s_MeshPsSwapIds.Add(psrId);
                    s_MeshPsSwaps.Add(new MeshPsSwap
                    {
                        Renderer = psr,
                        Id = psrId,
                        Original = orig,
                        Substitute = sub,
                    });
                    if (s_DumpGlow)
                    {
                        Debug.Log("RUB_LOW_MESH_PS swap " + psr.gameObject.scene.name + " | " +
                            FullPath(psr.transform) + " | " + orig.name +
                            " (" + orig.vertexCount + "v -> " + sub.vertexCount + "v)");
                    }
                }
            }

            // Restrict emission capping to scene instances so prefab mutation stays mesh-swap only
            // (reverting a prefab can't undo emission edits copied onto clones instantiated post-scan).
            if (!ps.gameObject.scene.IsValid())
                return;

            int psId = ps.GetInstanceID();
            if (s_MeshPsCapIds.Contains(psId) || s_CutPsIds.Contains(psId) || s_StoppedPsIds.Contains(psId))
                return;

            ParticleSystem.EmissionModule emission = ps.emission;
            if (!emission.enabled) return;

            ParticleSystem.MainModule main = ps.main;
            float estRate = EstimateCurveAverage(emission.rateOverTime);
            float estLife = EstimateCurveAverage(main.startLifetime);
            float estLive = estRate * estLife;
            int effTris = GetMeshTriangleCount(effectiveMesh);

            int targetLive = ComputeMeshParticleTargetLive(estLive, effTris);
            if (targetLive <= 0) return;

            float scale = ComputeMeshParticleRateScale(estLive, effTris);
            int origMax = main.maxParticles;
            float origRate = emission.rateOverTimeMultiplier;

            int cappedMax = origMax > targetLive ? targetLive : origMax;
            if (cappedMax < 1) cappedMax = 1;
            main.maxParticles = cappedMax;
            emission.rateOverTimeMultiplier = origRate * scale;

            s_MeshPsCapIds.Add(psId);
            s_MeshPsCaps.Add(new MeshPsCap
            {
                Ps = ps,
                Id = psId,
                OrigMax = origMax,
                OrigRate = origRate,
            });
            if (s_DumpGlow)
            {
                CultureInfo inv = CultureInfo.InvariantCulture;
                Debug.Log("RUB_LOW_MESH_PS cap " + ps.gameObject.scene.name + " | " +
                    FullPath(ps.transform) + " | tris=" + effTris +
                    " estLive=" + estLive.ToString("0.0", inv) + " -> " + targetLive +
                    " rate=" + origRate.ToString("0.#", inv) + " -> " + (origRate * scale).ToString("0.#", inv) +
                    " max=" + origMax + " -> " + cappedMax);
            }
        }

        // Covers scene instances (active & inactive) AND loaded prefab assets (e.g. pooled Needle/RoyKnife/TalismanProjectile).
        static void ScanAllMeshParticles()
        {
            ParticleSystemRenderer[] all = Resources.FindObjectsOfTypeAll<ParticleSystemRenderer>();
            for (int i = 0; i < all.Length; i++)
            {
                ParticleSystemRenderer psr = all[i];
                if (psr == null || psr.renderMode != ParticleSystemRenderMode.Mesh || psr.mesh == null)
                    continue;
                ParticleSystem ps = psr.GetComponent<ParticleSystem>();
                if (ps != null)
                    TryCutMeshParticleSystem(ps, psr);
            }
        }

        static void PruneMeshParticles()
        {
            for (int i = s_MeshPsSwaps.Count - 1; i >= 0; i--)
            {
                if (s_MeshPsSwaps[i].Renderer == null)
                {
                    s_MeshPsSwapIds.Remove(s_MeshPsSwaps[i].Id);
                    s_MeshPsSwaps.RemoveAt(i);
                }
            }
            for (int i = s_MeshPsCaps.Count - 1; i >= 0; i--)
            {
                if (s_MeshPsCaps[i].Ps == null)
                {
                    s_MeshPsCapIds.Remove(s_MeshPsCaps[i].Id);
                    s_MeshPsCaps.RemoveAt(i);
                }
            }
        }

        static void RevertMeshParticles()
        {
            for (int i = 0; i < s_MeshPsSwaps.Count; i++)
            {
                MeshPsSwap s = s_MeshPsSwaps[i];
                if (s.Renderer != null && ShouldRestoreMeshOnRevert(s.Renderer.mesh == s.Substitute))
                    s.Renderer.mesh = s.Original;
            }
            // Also restore any pooled clones instantiated from a swapped prefab between ScanAll and RevertLow
            // (regardless of current renderMode, so no live renderer references a substitute mesh before Destroy).
            if (s_MeshPsSubToOrig.Count > 0)
            {
                ParticleSystemRenderer[] all = Resources.FindObjectsOfTypeAll<ParticleSystemRenderer>();
                for (int i = 0; i < all.Length; i++)
                {
                    ParticleSystemRenderer psr = all[i];
                    if (psr == null) continue;
                    Mesh cur = psr.mesh;
                    if (cur == null) continue;
                    Mesh orig;
                    if (s_MeshPsSubToOrig.TryGetValue(cur.GetInstanceID(), out orig) && orig != null)
                        psr.mesh = orig;
                }
            }
            s_MeshPsSwaps.Clear();
            s_MeshPsSwapIds.Clear();
            s_MeshPsSubToOrig.Clear();

            for (int i = 0; i < s_MeshPsCaps.Count; i++)
            {
                MeshPsCap c = s_MeshPsCaps[i];
                if (c.Ps == null) continue;
                ParticleSystem.MainModule main = c.Ps.main;
                ParticleSystem.EmissionModule emission = c.Ps.emission;
                main.maxParticles = c.OrigMax;
                emission.rateOverTimeMultiplier = c.OrigRate;
            }
            s_MeshPsCaps.Clear();
            s_MeshPsCapIds.Clear();

            foreach (KeyValuePair<int, Mesh> kv in s_MeshPsSubstitutes)
                if (kv.Value != null) UnityEngine.Object.Destroy(kv.Value);
            s_MeshPsSubstitutes.Clear();
        }

        static int MeshParticlesCount()
        {
            return s_MeshPsSwaps.Count + s_MeshPsCaps.Count;
        }
    }
}
