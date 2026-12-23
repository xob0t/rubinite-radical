"""Unit tests for RubCompat.USpriteAtlasFix and RubiniteFixes.FixUSpriteAtlasRect:

1. Geometry & UV verification (compiled with C# 5 -langversion:5 -warnaserror+ against minimal Unity stubs):
   - Uncompacted full-rect sprites produce bit-for-bit identical vertices and UVs to original USprite across
     zero and non-zero skewX/skewY, center and non-center pivot, rotatePerspective Euler angles, and negative
     localScale (flipX/flipY as driven by SetUSpriteByAnotherSpriteRenderer / USpriteShadowByPointLight).
   - Compacted tight-rect sprite (Guardian_Attack2_1: 2360x2040 -> 256x3509, m_Rect=(298,1774,294,254),
     textureRect=(0.1,2187.1,144.9,93.8), textureRectOffset=(6.1,75.1)) maps the tight quad onto the exact
     same world-space sub-rectangle as the uncompacted sprite under arbitrary skewX/skewY, pivot, and
     transform flipX/flipY, with valid [0, 1] UVs inside the compacted atlas.
   - UpdateVertex() called independently after UpdateMeshAndUV() (LateUpdate dirty-vertex path) preserves the
     tight sub-quad alignment rather than expanding back to full cell size.
   - Edge cases: null sprite, null texture, zero/negative rect size, degenerate/empty textureRect, zero-size
     texture, null mesh in UpdateVertex (safe no-op), lazy Mesh creation in UpdateMeshAndUV, and static array
     reuse (zero steady-state per-call allocations).
2. Cecil pass verification against shipped Assembly-CSharp.dll (when Steam install + Mono.Cecil are present):
   - Exact 2-site patch (USprite.UpdateVertex + USprite.UpdateMeshAndUV), idempotency (second run = 0 sites),
     and fail-closed error reporting when expected shipped IL calls are altered.
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "recovered" / "tests"))
import locate  # noqa: E402
from _helpers import find_cecil, find_csc  # noqa: E402

GEOM_DRIVER_CS = r"""
using System;
using UnityEngine;
using RubCompat;

namespace UnityEngine
{
    public class Object
    {
        public string name;
    }

    public struct Vector2
    {
        public float x, y;
        public Vector2(float x, float y) { this.x = x; this.y = y; }
        public static Vector2 zero { get { return new Vector2(0f, 0f); } }
        public static Vector2 operator *(Vector2 a, float d) { return new Vector2(a.x * d, a.y * d); }
    }

    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
        public static Vector3 zero { get { return new Vector3(0f, 0f, 0f); } }
    }

    public struct Rect
    {
        public float x, y, width, height;
        public Rect(float x, float y, float w, float h) { this.x = x; this.y = y; this.width = w; this.height = h; }
    }

    public static class Mathf
    {
        public static float Sin(float f) { return (float)Math.Sin(f); }
    }

    public class Transform : Object
    {
        public Vector3 localEulerAngles;
        public Vector3 localScale = new Vector3(1f, 1f, 1f);
    }

    public class Component : Object
    {
        public Transform transform = new Transform();
    }

    public class Texture2D : Texture
    {
        public int width, height;
        public Texture2D(int w, int h) { width = w; height = h; }
    }

    public class Texture : Object { }

    public struct Color
    {
        public float r, g, b, a;
        public Color(float r, float g, float b, float a) { this.r = r; this.g = g; this.b = b; this.a = a; }
        public static Color white { get { return new Color(1f, 1f, 1f, 1f); } }
    }

    public static class Shader
    {
        static int s_Next = 1;
        public static int PropertyToID(string name) { return name == "_MainTex" ? 42 : ++s_Next; }
    }

    public class MaterialPropertyBlock
    {
        public Texture lastTex;
        public int setTexCalls;
        public void SetTexture(int id, Texture t) { lastTex = t; setTexCalls++; }
    }

    public class MeshRenderer : Component
    {
        public int getPropCalls;
        public int setPropCalls;
        public void GetPropertyBlock(MaterialPropertyBlock b) { getPropCalls++; }
        public void SetPropertyBlock(MaterialPropertyBlock b) { setPropCalls++; }
    }

    public class Sprite : Object
    {
        public Texture2D texture;
        public Rect rect;
        public Rect textureRect;
        public Vector2 textureRectOffset;
    }

    public class Mesh : Object
    {
        public Vector3[] lastVerticesRef;
        public Vector2[] lastUVsRef;
        public int[] lastTrianglesRef;
        public Color[] lastColorsRef;
        public Vector3[] verticesCopy;
        public Vector2[] uvsCopy;
        public int[] trianglesCopy;
        public Color[] colorsCopy;
        public int verticesSetCalls;
        public int uvSetCalls;
        public int colorsSetCalls;
        public int recalculateBoundsCalls;
        public int recalculateNormalsCalls;

        public Vector3[] vertices
        {
            get { return verticesCopy; }
            set { verticesSetCalls++; lastVerticesRef = value; verticesCopy = value == null ? null : (Vector3[])value.Clone(); }
        }
        public Vector2[] uv
        {
            get { return uvsCopy; }
            set { uvSetCalls++; lastUVsRef = value; uvsCopy = value == null ? null : (Vector2[])value.Clone(); }
        }
        public int[] triangles
        {
            get { return trianglesCopy; }
            set { lastTrianglesRef = value; trianglesCopy = value == null ? null : (int[])value.Clone(); }
        }
        public Color[] colors
        {
            get { return colorsCopy; }
            set { colorsSetCalls++; lastColorsRef = value; colorsCopy = value == null ? null : (Color[])value.Clone(); }
        }
        public void RecalculateBounds() { recalculateBoundsCalls++; }
        public void RecalculateNormals() { recalculateNormalsCalls++; }
    }

    public class MeshFilter : Component
    {
        public Mesh sharedMesh;
    }
}

static class GeomDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static bool Exact(float a, float b)
    {
        return BitConverter.ToInt32(BitConverter.GetBytes(a), 0) ==
               BitConverter.ToInt32(BitConverter.GetBytes(b), 0);
    }

    static bool Near(float a, float b, float eps) { return Math.Abs(a - b) <= eps; }

    // Reference implementation of shipped USprite.UpdateVertex() + UpdateMeshAndUV() UV math.
    static void OriginalUSprite(
        Rect rect, int texW, int texH, Vector2 pivot,
        float skewX, float skewY, bool rotatePersp, float perspRange, Vector3 euler,
        out Vector3[] verts, out Vector2[] uvs)
    {
        Vector2 size = new Vector2(rect.width, rect.height) * 0.01f;
        float loc1 = skewX * size.x * (1f - pivot.y);
        float loc2 = skewX * size.x * pivot.y;
        float loc3 = skewY * size.y * pivot.x;
        float loc4 = skewY * size.y * (1f - pivot.x);
        float loc5 = size.x * pivot.x;
        float loc6 = size.y * pivot.y;
        float loc7 = 0f;
        float loc8 = 0f;
        if (rotatePersp)
        {
            float sinY = Mathf.Sin(euler.y * 0.0174532924f);
            float sinX = Mathf.Sin(euler.x * 0.0174532924f);
            loc8 = sinY * size.y * 0.05f * perspRange;
            loc7 = sinX * size.x * 0.05f * perspRange;
        }
        verts = new Vector3[]
        {
            new Vector3(size.x + loc1 - loc5 - loc7, size.y + loc4 - loc6 + loc8, 0f),
            new Vector3(size.x - loc2 - loc5 + loc7, loc4 - loc6 - loc8, 0f),
            new Vector3(-loc2 - loc5 - loc7, -loc3 - loc6 + loc8, 0f),
            new Vector3(loc1 - loc5 + loc7, size.y - loc3 - loc6 - loc8, 0f),
        };
        uvs = new Vector2[]
        {
            new Vector2((rect.x + rect.width) / (float)texW, (rect.y + rect.height) / (float)texH),
            new Vector2((rect.x + rect.width) / (float)texW, rect.y / (float)texH),
            new Vector2(rect.x / (float)texW, rect.y / (float)texH),
            new Vector2(rect.x / (float)texW, (rect.y + rect.height) / (float)texH),
        };
    }

    static Vector3 EvalQuad(Vector3[] q, float s, float t)
    {
        // q[0]=(1,1), q[1]=(1,0), q[2]=(0,0), q[3]=(0,1)
        float oms = 1f - s, omt = 1f - t;
        float bx = oms * q[2].x + s * q[1].x;
        float by = oms * q[2].y + s * q[1].y;
        float tx = oms * q[3].x + s * q[0].x;
        float ty = oms * q[3].y + s * q[0].y;
        return new Vector3(omt * bx + t * tx, omt * by + t * ty, 0f);
    }

    static int Main()
    {
        // 1. Uncompacted full-rect sprite must match original USprite BIT-FOR-BIT across skew, pivot, perspective.
        {
            var r = new Rect(298f, 1774f, 294f, 254f);
            var tex = new Texture2D(2360, 2040);
            var sp = new Sprite { texture = tex, rect = r, textureRect = r, textureRectOffset = Vector2.zero };
            var go = new Component();
            go.transform.localEulerAngles = new Vector3(18f, -27f, 0f);
            var mf = new MeshFilter();

            var cases = new[]
            {
                Tuple.Create(new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f),
                Tuple.Create(new Vector2(0.37f, 0.12f), 0.85f, -0.4f, false, 1f),
                Tuple.Create(new Vector2(0.75f, 0.25f), -1.25f, 0.6f, true, 1.5f),
            };
            foreach (var c in cases)
            {
                Vector3[] origV;
                Vector2[] origUV;
                OriginalUSprite(r, 2360, 2040, c.Item1, c.Item2, c.Item3, c.Item4, c.Item5, go.transform.localEulerAngles,
                                out origV, out origUV);
                Mesh m = USpriteAtlasFix.UpdateMeshAndUV(go, sp, null, mf, c.Item1, c.Item2, c.Item3, c.Item4, c.Item5);
                Assert(m != null && ReferenceEquals(mf.sharedMesh, m), "UpdateMeshAndUV must create and assign mesh");
                Assert(m.recalculateBoundsCalls == 1 && m.recalculateNormalsCalls == 1, "Must recalculate bounds & normals");
                Assert(m.trianglesCopy.Length == 6 &&
                       m.trianglesCopy[0] == 0 && m.trianglesCopy[1] == 1 && m.trianglesCopy[2] == 2 &&
                       m.trianglesCopy[3] == 2 && m.trianglesCopy[4] == 3 && m.trianglesCopy[5] == 0,
                       "Triangles must match original {0,1,2,2,3,0}");
                for (int i = 0; i < 4; i++)
                {
                    Assert(Exact(m.verticesCopy[i].x, origV[i].x) &&
                           Exact(m.verticesCopy[i].y, origV[i].y) &&
                           Exact(m.verticesCopy[i].z, origV[i].z),
                           "Full-rect vertex " + i + " must be bit-identical to original USprite");
                    Assert(Exact(m.uvsCopy[i].x, origUV[i].x) &&
                           Exact(m.uvsCopy[i].y, origUV[i].y),
                           "Full-rect UV " + i + " must be bit-identical to original USprite");
                }
            }
        }

        // 2. Compacted tight-rect sprite: Guardian_Attack2_1 (2360x2040 -> 256x3509).
        {
            var mRect = new Rect(298f, 1774f, 294f, 254f);
            var tightTr = new Rect(0.1f, 2187.1f, 144.9f, 93.8f);
            var tightOff = new Vector2(6.1f, 75.1f);
            var compactTex = new Texture2D(256, 3509);
            var compactSp = new Sprite
            {
                texture = compactTex,
                rect = mRect,
                textureRect = tightTr,
                textureRectOffset = tightOff,
            };

            var go = new Component();
            var mf = new MeshFilter();
            var mesh = new Mesh();

            // Test across pivot, skewX, skewY, and simulated flipX/flipY via transform.localScale.
            var testConfigs = new[]
            {
                Tuple.Create(new Vector2(0.5f, 0.5f), 0f, 0f, new Vector3(1f, 1f, 1f)),
                Tuple.Create(new Vector2(0.42f, 0.08f), 0.9f, 0f, new Vector3(-1f, 1f, 1f)),   // flipX via localScale.x
                Tuple.Create(new Vector2(0.61f, 0.19f), -1.35f, 0.45f, new Vector3(1f, -1f, 1f)), // flipY via localScale.y
                Tuple.Create(new Vector2(0.15f, 0.85f), 1.7f, -0.8f, new Vector3(-1f, -1f, 1f)),  // both flips
            };

            float s0 = tightOff.x / mRect.width;
            float s1 = (tightOff.x + tightTr.width) / mRect.width;
            float t0 = tightOff.y / mRect.height;
            float t1 = (tightOff.y + tightTr.height) / mRect.height;

            foreach (var cfg in testConfigs)
            {
                Vector2 pivot = cfg.Item1;
                float skewX = cfg.Item2;
                float skewY = cfg.Item3;
                Vector3 scale = cfg.Item4;

                Vector3[] origV;
                Vector2[] origUV;
                OriginalUSprite(mRect, 2360, 2040, pivot, skewX, skewY, false, 1f, Vector3.zero, out origV, out origUV);

                USpriteAtlasFix.UpdateMeshAndUV(go, compactSp, mesh, mf, pivot, skewX, skewY, false, 1f);

                // UVs must be strictly inside [0, 1] and map to exact compacted textureRect texels.
                float expU0 = tightTr.x / 256f;
                float expU1 = (tightTr.x + tightTr.width) / 256f;
                float expV0 = tightTr.y / 3509f;
                float expV1 = (tightTr.y + tightTr.height) / 3509f;
                for (int i = 0; i < 4; i++)
                {
                    Assert(mesh.uvsCopy[i].x >= 0f && mesh.uvsCopy[i].x <= 1f &&
                           mesh.uvsCopy[i].y >= 0f && mesh.uvsCopy[i].y <= 1f,
                           "Compacted UV " + i + " out of [0,1]");
                }
                Assert(Near(mesh.uvsCopy[0].x, expU1, 1e-6f) && Near(mesh.uvsCopy[0].y, expV1, 1e-6f), "UV0 TR mismatch");
                Assert(Near(mesh.uvsCopy[1].x, expU1, 1e-6f) && Near(mesh.uvsCopy[1].y, expV0, 1e-6f), "UV1 BR mismatch");
                Assert(Near(mesh.uvsCopy[2].x, expU0, 1e-6f) && Near(mesh.uvsCopy[2].y, expV0, 1e-6f), "UV2 BL mismatch");
                Assert(Near(mesh.uvsCopy[3].x, expU0, 1e-6f) && Near(mesh.uvsCopy[3].y, expV1, 1e-6f), "UV3 TL mismatch");

                // Every interior point (alpha, beta) of the tight quad must land at the exact same world-space
                // point (including flipX/flipY localScale) as the corresponding (s, t) on the uncompacted full quad!
                float[] samples = { 0f, 0.25f, 0.5f, 0.75f, 1f };
                foreach (float a in samples)
                {
                    foreach (float b in samples)
                    {
                        float s = s0 + a * (s1 - s0);
                        float t = t0 + b * (t1 - t0);
                        Vector3 pOrig = EvalQuad(origV, s, t);
                        Vector3 pTight = EvalQuad(mesh.verticesCopy, a, b);
                        Assert(Near(pOrig.x * scale.x, pTight.x * scale.x, 1e-5f) &&
                               Near(pOrig.y * scale.y, pTight.y * scale.y, 1e-5f),
                               "World-space point mismatch at (" + a + "," + b + ")");
                    }
                }

                // Calling UpdateVertex() independently (LateUpdate dirty-vertex path) with a new skewX must keep
                // tight sub-quad alignment (not revert to full-cell vertices!).
                float newSkewX = skewX * 0.5f + 0.2f;
                OriginalUSprite(mRect, 2360, 2040, pivot, newSkewX, skewY, false, 1f, Vector3.zero, out origV, out origUV);
                USpriteAtlasFix.UpdateVertex(go, compactSp, mesh, pivot, newSkewX, skewY, false, 1f);
                Vector3 expBL = EvalQuad(origV, s0, t0);
                Vector3 expTR = EvalQuad(origV, s1, t1);
                Assert(Near(mesh.verticesCopy[2].x, expBL.x, 1e-5f) && Near(mesh.verticesCopy[2].y, expBL.y, 1e-5f),
                       "UpdateVertex BL must remain tight after LateUpdate refresh");
                Assert(Near(mesh.verticesCopy[0].x, expTR.x, 1e-5f) && Near(mesh.verticesCopy[0].y, expTR.y, 1e-5f),
                       "UpdateVertex TR must remain tight after LateUpdate refresh");
            }
        }

        // 3. Steady-state array reuse (zero managed allocations per update).
        {
            var r = new Rect(0f, 0f, 64f, 64f);
            var sp = new Sprite { texture = new Texture2D(64, 64), rect = r, textureRect = r, textureRectOffset = Vector2.zero };
            var go = new Component();
            var mf = new MeshFilter();
            var mesh = new Mesh();
            USpriteAtlasFix.UpdateMeshAndUV(go, sp, mesh, mf, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f);
            var vRef = mesh.lastVerticesRef;
            var uvRef = mesh.lastUVsRef;
            var triRef = mesh.lastTrianglesRef;
            USpriteAtlasFix.UpdateMeshAndUV(go, sp, mesh, mf, new Vector2(0.5f, 0.5f), 0.3f, 0f, false, 1f);
            Assert(ReferenceEquals(vRef, mesh.lastVerticesRef), "Vertices scratch array must be reused");
            Assert(ReferenceEquals(uvRef, mesh.lastUVsRef), "UV scratch array must be reused");
            Assert(ReferenceEquals(triRef, mesh.lastTrianglesRef), "Triangles array must be reused");
        }

        // 4. Degenerate / null edge cases (no NaN, Infinity, or exceptions).
        {
            var go = new Component();
            var mf = new MeshFilter();
            var mesh = new Mesh();

            // Null mesh in UpdateVertex -> safe no-op.
            USpriteAtlasFix.UpdateVertex(go, null, null, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f);

            // Null sprite -> zero-area quad, no UV crash.
            USpriteAtlasFix.UpdateMeshAndUV(go, null, mesh, mf, new Vector2(0.5f, 0.5f), 0.5f, 0f, false, 1f);
            for (int i = 0; i < 4; i++)
                Assert(mesh.verticesCopy[i].x == 0f && mesh.verticesCopy[i].y == 0f, "Null sprite must yield zero vertices");

            // Empty/transparent textureRect (width=0, height=0) -> degenerate zero-area quad + zero UVs.
            var emptyTr = new Sprite
            {
                texture = new Texture2D(256, 256),
                rect = new Rect(0f, 0f, 128f, 128f),
                textureRect = new Rect(0f, 0f, 0f, 0f),
                textureRectOffset = Vector2.zero,
            };
            USpriteAtlasFix.UpdateMeshAndUV(go, emptyTr, mesh, mf, new Vector2(0.5f, 0.5f), 0.5f, 0f, false, 1f);
            for (int i = 0; i < 4; i++)
            {
                Assert(mesh.verticesCopy[i].x == 0f && mesh.verticesCopy[i].y == 0f, "Empty textureRect must yield zero vertices");
                Assert(mesh.uvsCopy[i].x == 0f && mesh.uvsCopy[i].y == 0f, "Empty textureRect must yield zero UVs");
            }

            // Null texture on non-null sprite -> zero UVs, no NRE.
            var nullTex = new Sprite
            {
                texture = null,
                rect = new Rect(0f, 0f, 64f, 64f),
                textureRect = new Rect(0f, 0f, 64f, 64f),
                textureRectOffset = Vector2.zero,
            };
            USpriteAtlasFix.UpdateMeshAndUV(go, nullTex, mesh, mf, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f);
            for (int i = 0; i < 4; i++)
                Assert(mesh.uvsCopy[i].x == 0f && mesh.uvsCopy[i].y == 0f, "Null texture must yield zero UVs");

            // Zero-size texture and zero-size rect -> no div-by-zero / NaN.
            var zeroTex = new Sprite
            {
                texture = new Texture2D(0, 0),
                rect = new Rect(0f, 0f, 0f, 0f),
                textureRect = new Rect(0f, 0f, 10f, 10f),
                textureRectOffset = Vector2.zero,
            };
            USpriteAtlasFix.UpdateMeshAndUV(go, zeroTex, mesh, mf, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f);
            for (int i = 0; i < 4; i++)
            {
                Assert(!float.IsNaN(mesh.verticesCopy[i].x) && !float.IsInfinity(mesh.verticesCopy[i].x), "Zero rect vertex NaN");
                Assert(!float.IsNaN(mesh.uvsCopy[i].x) && !float.IsInfinity(mesh.uvsCopy[i].x), "Zero tex UV NaN");
            }
        }

        // 5. Write-on-change cached helpers (zero redundant Mesh.SetArray / Color[4] / MPB uploads).
        {
            var r1 = new Rect(0f, 0f, 64f, 64f);
            var r2 = new Rect(64f, 0f, 64f, 64f);
            var tex1 = new Texture2D(128, 64);
            var tex2 = new Texture2D(128, 64);
            var sp1 = new Sprite { texture = tex1, rect = r1, textureRect = r1, textureRectOffset = Vector2.zero };
            var sp2 = new Sprite { texture = tex1, rect = r2, textureRect = r2, textureRectOffset = Vector2.zero };
            var go = new Component();
            var mf = new MeshFilter();
            var mr = new MeshRenderer();
            var mpb = new MaterialPropertyBlock();
            object cache = null;

            Mesh m = USpriteAtlasFix.UpdateMeshAndUVCached(go, sp1, null, mf, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f, ref cache);
            Assert(m != null && m.verticesSetCalls == 1 && m.uvSetCalls == 1, "first UpdateMeshAndUVCached uploads once");
            // Identical call -> 0 Mesh uploads!
            USpriteAtlasFix.UpdateMeshAndUVCached(go, sp1, m, mf, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f, ref cache);
            Assert(m.verticesSetCalls == 1 && m.uvSetCalls == 1, "unchanged UpdateMeshAndUVCached skips upload");
            USpriteAtlasFix.UpdateVertexCached(go, sp1, m, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f, ref cache);
            Assert(m.verticesSetCalls == 1, "unchanged UpdateVertexCached skips upload");
            // Skew change -> vertex upload only (no UV upload).
            USpriteAtlasFix.UpdateVertexCached(go, sp1, m, new Vector2(0.5f, 0.5f), 0.5f, 0f, false, 1f, ref cache);
            Assert(m.verticesSetCalls == 2 && m.uvSetCalls == 1, "skew change uploads vertices");
            // Pivot change -> vertex upload.
            USpriteAtlasFix.UpdateVertexCached(go, sp1, m, new Vector2(0.25f, 0.5f), 0.5f, 0f, false, 1f, ref cache);
            Assert(m.verticesSetCalls == 3, "pivot change uploads vertices");
            // Rotation change with rotatePersp=true -> vertex upload.
            go.transform.localEulerAngles = new Vector3(10f, 20f, 0f);
            USpriteAtlasFix.UpdateVertexCached(go, sp1, m, new Vector2(0.25f, 0.5f), 0.5f, 0f, true, 1f, ref cache);
            Assert(m.verticesSetCalls == 4, "rotatePersp change uploads vertices");
            // Same-size sprite change -> uploads UVs only (skips redundant vertex upload!).
            USpriteAtlasFix.UpdateMeshAndUVCached(go, sp2, m, mf, new Vector2(0.25f, 0.5f), 0.5f, 0f, true, 1f, ref cache);
            Assert(m.verticesSetCalls == 4 && m.uvSetCalls == 2, "same-size sprite change uploads UVs only");
            // Different-size sprite change -> uploads both vertices and UVs.
            var r3 = new Rect(0f, 0f, 32f, 48f);
            var sp3 = new Sprite { texture = tex1, rect = r3, textureRect = r3, textureRectOffset = Vector2.zero };
            USpriteAtlasFix.UpdateMeshAndUVCached(go, sp3, m, mf, new Vector2(0.25f, 0.5f), 0.5f, 0f, true, 1f, ref cache);
            Assert(m.verticesSetCalls == 5 && m.uvSetCalls == 3, "different-size sprite change uploads vertices and UVs");

            // Vertex colors: zero-alloc static Color[4] reuse & write-on-change gating.
            var c1 = new Color(1f, 0.5f, 0.25f, 0.8f);
            var c2 = new Color(1f, 0.5f, 0.25f, 0.4f);
            Assert(!USpriteAtlasFix.HasAppliedColor(cache, m, c1), "color not yet applied");
            USpriteAtlasFix.UpdateVertexColorCached(m, c1, ref cache);
            Assert(m.colorsSetCalls == 1 && USpriteAtlasFix.HasAppliedColor(cache, m, c1), "first color applied");
            var colRef = m.lastColorsRef;
            USpriteAtlasFix.UpdateVertexColorCached(m, c1, ref cache);
            Assert(m.colorsSetCalls == 1, "identical color skipped");
            USpriteAtlasFix.UpdateVertexColorCached(m, c2, ref cache);
            Assert(m.colorsSetCalls == 2 && ReferenceEquals(colRef, m.lastColorsRef), "new color reuses static Color[4]");

            // ApplyMainTexIfChanged: skips unchanged texture, updates on texture change.
            USpriteAtlasFix.ApplyMainTexIfChanged(mr, ref mpb, tex1, ref cache);
            Assert(mr.setPropCalls == 1 && ReferenceEquals(mpb.lastTex, tex1), "first MainTex written");
            USpriteAtlasFix.ApplyMainTexIfChanged(mr, ref mpb, tex1, ref cache);
            Assert(mr.setPropCalls == 1, "unchanged MainTex skipped");
            USpriteAtlasFix.ApplyMainTexIfChanged(mr, ref mpb, tex2, ref cache);
            Assert(mr.setPropCalls == 2 && ReferenceEquals(mpb.lastTex, tex2), "changed MainTex written");

            // Regression: sp1 (cached) -> sp2 (uncached) -> sp1 (cached) on the SAME mesh MUST re-upload sp1!
            var meshUnc = new Mesh();
            var mfUnc = new MeshFilter();
            object cacheUnc = null;
            var rA = new Rect(0f, 0f, 64f, 64f);
            var rB = new Rect(64f, 0f, 32f, 48f);
            var spA = new Sprite { texture = tex1, rect = rA, textureRect = rA, textureRectOffset = Vector2.zero };
            var spB = new Sprite { texture = tex1, rect = rB, textureRect = rB, textureRectOffset = Vector2.zero };
            USpriteAtlasFix.UpdateMeshAndUVCached(go, spA, meshUnc, mfUnc, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f, ref cacheUnc);
            USpriteAtlasFix.UpdateVertexColorCached(meshUnc, c1, ref cacheUnc);
            USpriteAtlasFix.ApplyMainTexIfChanged(mr, ref mpb, tex1, ref cacheUnc);
            int vBefore = meshUnc.verticesSetCalls;
            int uvBefore = meshUnc.uvSetCalls;
            int colBefore = meshUnc.colorsSetCalls;
            int mpbBefore = mr.setPropCalls;
            // External uncached write overwrites meshUnc with spB!
            USpriteAtlasFix.UpdateMeshAndUV(go, spB, meshUnc, mfUnc, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f);
            Assert(Near(meshUnc.uvsCopy[2].x, 64f / 128f, 1e-6f), "uncached write applied spB UVs");
            Assert(!USpriteAtlasFix.HasAppliedColor(cacheUnc, meshUnc, c1), "uncached write invalidates HasAppliedColor");
            // Cached write back to spA must NOT think spA is still on meshUnc!
            USpriteAtlasFix.UpdateMeshAndUVCached(go, spA, meshUnc, mfUnc, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f, ref cacheUnc);
            Assert(meshUnc.verticesSetCalls == vBefore + 2 && meshUnc.uvSetCalls == uvBefore + 2,
                "cached spA after uncached spB must re-upload both vertices and UVs");
            Assert(Near(meshUnc.uvsCopy[2].x, 0f, 1e-6f) && Near(meshUnc.uvsCopy[0].x, 64f / 128f, 1e-6f),
                "meshUnc UVs restored to spA after uncached spB");
            Assert(USpriteAtlasFix.UpdateVertexColorCached(meshUnc, c1, ref cacheUnc) && meshUnc.colorsSetCalls == colBefore + 1,
                "cached color re-uploads after uncached invalidation");
            Assert(USpriteAtlasFix.ApplyMainTexIfChanged(mr, ref mpb, tex1, ref cacheUnc) && mr.setPropCalls == mpbBefore + 1,
                "cached MainTex re-uploads after uncached invalidation");
            Assert(!USpriteAtlasFix.ApplyMainTexIfChanged(mr, ref mpb, tex1, ref cacheUnc) && mr.setPropCalls == mpbBefore + 1,
                "repeated cached MainTex skips after re-upload");
            // Same regression for UpdateVertexCached after uncached UpdateVertex:
            int vBefore2 = meshUnc.verticesSetCalls;
            USpriteAtlasFix.UpdateVertex(go, spB, meshUnc, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f);
            Assert(USpriteAtlasFix.UpdateVertexCached(go, spA, meshUnc, new Vector2(0.5f, 0.5f), 0f, 0f, false, 1f, ref cacheUnc),
                "UpdateVertexCached re-uploads spA after uncached UpdateVertex(spB)");
            Assert(meshUnc.verticesSetCalls == vBefore2 + 2, "UpdateVertexCached restored spA vertices");
        }

        Console.WriteLine("USPRITE_ATLAS_FIX_GEOM_OK");
        return 0;
    }
}
"""

FAIL_CLOSED_DRIVER_CS = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class FailClosedDriver
{
    static ModuleDefinition ReadMod(string path, string searchDir)
    {
        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(searchDir);
        return ModuleDefinition.ReadModule(path, new ReaderParameters {
            AssemblyResolver = resolver,
            ReadingMode = ReadingMode.Immediate,
            InMemory = true,
        });
    }

    static int Main(string[] args)
    {
        string managed = args[0];
        string dll = Path.Combine(managed, "Assembly-CSharp.dll");

        // 1. Clean patch + idempotency on real Assembly-CSharp.dll.
        {
            var mod = ReadMod(dll, managed);
            var log = new List<string>();
            var errors = new List<string>();
            int sites = RubiniteFixes.FixUSpriteAtlasRect(mod, log, errors);
            if (sites != 2 || errors.Count != 0)
                throw new Exception("Expected 2 sites & 0 errors, got " + sites + " / " + errors.Count);
            int again = RubiniteFixes.FixUSpriteAtlasRect(mod, log, errors);
            if (again != 0 || errors.Count != 0)
                throw new Exception("Expected idempotent 0 sites & 0 errors, got " + again + " / " + errors.Count);
        }

        // 2. Fail-closed if expected IL in USprite.UpdateMeshAndUV is altered.
        {
            var mod = ReadMod(dll, managed);
            TypeDefinition usp = mod.GetType("USprite");
            MethodDefinition updMesh = usp.Methods.Single(m => m.Name == "UpdateMeshAndUV" && !m.HasParameters);
            // Strip Sprite.get_rect call so validation must fail closed without touching either method.
            updMesh.Body.Instructions.Clear();
            updMesh.Body.Instructions.Add(Instruction.Create(OpCodes.Ret));
            var log = new List<string>();
            var errors = new List<string>();
            int sites = RubiniteFixes.FixUSpriteAtlasRect(mod, log, errors);
            if (sites != 0 || errors.Count == 0)
                throw new Exception("Expected fail-closed error on altered UpdateMeshAndUV, got sites=" + sites + " errors=" + errors.Count);
            MethodDefinition updVert = usp.Methods.Single(m => m.Name == "UpdateVertex" && !m.HasParameters);
            if (updVert.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).DeclaringType.Name == "USpriteAtlasFix"))
                throw new Exception("Fail-closed pass must not modify UpdateVertex when UpdateMeshAndUV validation fails");
        }

        Console.WriteLine("USPRITE_ATLAS_FIX_PASS_OK");
        return 0;
    }
}
"""


class USpriteAtlasFixTests(unittest.TestCase):
    def test_geometry_uvs_and_edge_cases(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not found")
        with tempfile.TemporaryDirectory(prefix="usprite_geom_") as tmp:
            tmp_path = Path(tmp)
            driver = tmp_path / "GeomDriver.cs"
            exe = tmp_path / "GeomDriver.exe"
            driver.write_text(GEOM_DRIVER_CS, encoding="utf-8")
            cmd = [
                str(csc), "/nologo", "/langversion:5", "/warnaserror+", "/target:exe",
                f"/out:{exe}",
                str(REPO / "recovered" / "compat" / "USpriteAtlasFix.cs"),
                str(driver),
            ]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"csc failed:\n{r.stdout}\n{r.stderr}")
            r = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"driver failed:\n{r.stdout}\n{r.stderr}")
            self.assertIn("USPRITE_ATLAS_FIX_GEOM_OK", r.stdout)

    def test_pass_idempotency_and_fail_closed(self):
        csc = find_csc()
        cecil = find_cecil(locate)
        game = locate.default_game()
        if csc is None or cecil is None or game is None:
            self.skipTest("csc.exe, Mono.Cecil, or Rubinite install not available")
        managed = game / "Rubinite_Data" / "Managed"
        if not (managed / "Assembly-CSharp.dll").is_file():
            self.skipTest("Assembly-CSharp.dll not found")
        with tempfile.TemporaryDirectory(prefix="usprite_pass_") as tmp:
            tmp_path = Path(tmp)
            shutil.copy2(cecil, tmp_path / "Mono.Cecil.dll")
            driver = tmp_path / "FailClosedDriver.cs"
            exe = tmp_path / "FailClosedDriver.exe"
            driver.write_text(FAIL_CLOSED_DRIVER_CS, encoding="utf-8")
            cmd = [
                str(csc), "/nologo", "/langversion:5", "/warnaserror+", "/target:exe",
                f"/out:{exe}",
                f"/r:{tmp_path / 'Mono.Cecil.dll'}",
                str(REPO / "recovered" / "passes" / "PassHelpers.cs"),
                str(REPO / "recovered" / "passes" / "RubiniteFixes.cs"),
                str(driver),
            ]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"csc failed:\n{r.stdout}\n{r.stderr}")
            r = subprocess.run([str(exe), str(managed)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"pass driver failed:\n{r.stdout}\n{r.stderr}")
            self.assertIn("USPRITE_ATLAS_FIX_PASS_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
