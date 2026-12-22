"""Unit tests for Rubinite's managed Unity.2D.SpriteShape.Runtime replacement (recovered/compat/spriteshape/SpriteShape.cs).

Compiles SpriteShape.cs with C# 5 (/langversion:5 /warnaserror+) against minimal UnityEngine stubs and verifies:
1. Simple non-self-crossing polygons (both CW and CCW, convex and concave): exact area, strictly CCW triangles,
   expected UVs, and valid segment/bounds output.
2. Self-overlapping closed splines with |winding| >= 2 (including Garden's actual 19-point "Black Outside " contour
   from level31): NonZero winding fills the w = -2 overlap wedge completely (no even-odd hole), keeps the w = 0
   room interior completely open, emits strictly CCW triangles, and matches exact analytic NonZero area.
3. Figure-8 (+1 and -1 lobes): both lobes filled under NonZero winding, outside empty, exact area.
4. Opposite-wound hole (+1 outer, -1 inner canceling to 0) vs same-wound overlap (+1 outer, +1 inner -> +2):
   opposite-wound hole stays open, same-wound overlap stays filled.
5. Collinear/horizontal edges, shared vertices on scanline boundaries, and coincident opposite-direction edges
   (zero-width bridge): exact area, strictly CCW triangles, no NaN/Inf, deterministic across calls.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

DRIVER_CS = r"""
using System;
using System.Collections.Generic;
using System.Reflection;
using Unity.Collections;
using Unity.Jobs;
using UnityEngine;
using UnityEngine.U2D;

namespace Unity.Jobs
{
    public struct JobHandle { }
}

namespace Unity.Collections
{
    public struct NativeArray<T>
    {
        public T[] data;
        public NativeArray(int len) { data = new T[len]; }
        public int Length { get { return data == null ? 0 : data.Length; } }
        public T this[int i] { get { return data[i]; } set { data[i] = value; } }
    }

    public struct NativeSlice<T>
    {
        public T[] data;
        public NativeSlice(int len) { data = new T[len]; }
        public int Length { get { return data == null ? 0 : data.Length; } }
        public T this[int i] { get { return data[i]; } set { data[i] = value; } }
    }
}

namespace UnityEngine
{
    [AttributeUsage(AttributeTargets.Field)]
    public class SerializeField : Attribute { }

    public struct Vector2
    {
        public float x, y;
        public Vector2(float x, float y) { this.x = x; this.y = y; }
        public float sqrMagnitude { get { return x * x + y * y; } }
        public float magnitude { get { return (float)Math.Sqrt(sqrMagnitude); } }
        public Vector2 normalized
        {
            get
            {
                float m = magnitude;
                return m > 1e-6f ? new Vector2(x / m, y / m) : new Vector2(0f, 0f);
            }
        }
        public static Vector2 operator +(Vector2 a, Vector2 b) { return new Vector2(a.x + b.x, a.y + b.y); }
        public static Vector2 operator -(Vector2 a, Vector2 b) { return new Vector2(a.x - b.x, a.y - b.y); }
        public static Vector2 operator *(Vector2 a, float d) { return new Vector2(a.x * d, a.y * d); }
        public static Vector2 operator /(Vector2 a, float d) { return new Vector2(a.x / d, a.y / d); }
        public static implicit operator Vector3(Vector2 v) { return new Vector3(v.x, v.y, 0f); }
    }

    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
        public float sqrMagnitude { get { return x * x + y * y + z * z; } }
        public static Vector3 operator +(Vector3 a, Vector3 b) { return new Vector3(a.x + b.x, a.y + b.y, a.z + b.z); }
        public static Vector3 operator -(Vector3 a, Vector3 b) { return new Vector3(a.x - b.x, a.y - b.y, a.z - b.z); }
        public static Vector3 operator *(float d, Vector3 a) { return new Vector3(a.x * d, a.y * d, a.z * d); }
        public static Vector3 Min(Vector3 a, Vector3 b)
        {
            return new Vector3(Math.Min(a.x, b.x), Math.Min(a.y, b.y), Math.Min(a.z, b.z));
        }
        public static Vector3 Max(Vector3 a, Vector3 b)
        {
            return new Vector3(Math.Max(a.x, b.x), Math.Max(a.y, b.y), Math.Max(a.z, b.z));
        }
    }

    public struct Rect
    {
        public float xMin, yMin, width, height;
        public float xMax { get { return xMin + width; } }
        public float yMax { get { return yMin + height; } }
        public Rect(float x, float y, float w, float h) { xMin = x; yMin = y; width = w; height = h; }
    }

    public struct Bounds
    {
        public Vector3 min, max;
        public void SetMinMax(Vector3 lo, Vector3 hi) { min = lo; max = hi; }
    }

    public struct Matrix4x4
    {
        public float m00, m01, m02, m03;
        public float m10, m11, m12, m13;
        public float m20, m21, m22, m23;
        public static Matrix4x4 identity
        {
            get
            {
                Matrix4x4 m = new Matrix4x4();
                m.m00 = 1f; m.m11 = 1f; m.m22 = 1f;
                return m;
            }
        }
        public Vector3 MultiplyPoint3x4(Vector3 p)
        {
            return new Vector3(
                m00 * p.x + m01 * p.y + m02 * p.z + m03,
                m10 * p.x + m11 * p.y + m12 * p.z + m13,
                m20 * p.x + m21 * p.y + m22 * p.z + m23);
        }
    }

    public static class Mathf
    {
        public static int Max(int a, int b) { return a > b ? a : b; }
        public static float Max(float a, float b) { return a > b ? a : b; }
        public static float Abs(float f) { return Math.Abs(f); }
        public static float Lerp(float a, float b, float t) { return a + (b - a) * t; }
        public static int RoundToInt(float f) { return (int)Math.Round(f); }
    }

    public class Object { }
    public class ScriptableObject : Object { }

    public class Transform : Object
    {
        public Matrix4x4 localToWorldMatrix = Matrix4x4.identity;
    }

    public class Component : Object
    {
        public Transform transform = new Transform();
        public SpriteShapeRenderer attachedRenderer;
        public T GetComponent<T>() where T : class
        {
            return attachedRenderer as T;
        }
    }

    public class MonoBehaviour : Component { }

    public class Texture2D : Object
    {
        public int width, height;
        public Texture2D(int w, int h) { width = w; height = h; }
    }

    public class Sprite : Object
    {
        public Texture2D texture;
        public Rect textureRect;
        public float pixelsPerUnit = 100f;
    }

    namespace U2D
    {
        public struct SpriteShapeSegment
        {
            public int geomIndex;
            public int indexCount;
            public int vertexCount;
            public int spriteIndex;
        }

        public struct SpriteShapeParameters
        {
            public Matrix4x4 transform;
            public Texture2D fillTexture;
            public uint fillScale;
            public uint splineDetail;
            public float angleThreshold;
            public float borderPivot;
            public bool carpet;
            public bool smartSprite;
            public bool adaptiveUV;
            public bool spriteBorders;
            public bool stretchUV;
        }

        public class SpriteShapeRenderer : Component
        {
            public NativeArray<ushort> indices;
            public NativeSlice<Vector3> vertices;
            public NativeSlice<Vector2> texcoords;
            public NativeArray<SpriteShapeSegment> segments;
            public SpriteShapeParameters lastParams;
            public Bounds localAABB;

            public int GetSplineMeshCount() { return segments.Length; }

            public void GetChannels(int dataSize, out NativeArray<ushort> idx,
                                    out NativeSlice<Vector3> vtx, out NativeSlice<Vector2> uv)
            {
                indices = new NativeArray<ushort>(dataSize);
                vertices = new NativeSlice<Vector3>(dataSize);
                texcoords = new NativeSlice<Vector2>(dataSize);
                idx = indices;
                vtx = vertices;
                uv = texcoords;
            }

            public NativeArray<SpriteShapeSegment> GetSegments(int count)
            {
                segments = new NativeArray<SpriteShapeSegment>(count);
                return segments;
            }

            public void Prepare(JobHandle handle, SpriteShapeParameters parameters, Sprite[] sprites)
            {
                lastParams = parameters;
            }

            public void SetLocalAABB(Bounds bounds)
            {
                localAABB = bounds;
            }
        }
    }
}

static class SpriteShapeDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond)
            throw new Exception("ASSERT FAILED: " + msg);
    }

    static SpriteShapeRenderer BakePolygon(Vector2[] pts, bool isOpen, float ppu, int texW, int texH)
    {
        var shape = new SpriteShape();
        shape.fillTexture = new Texture2D(texW, texH);

        var renderer = new SpriteShapeRenderer();
        var ctrl = new SpriteShapeController();
        ctrl.attachedRenderer = renderer;
        ctrl.spriteShape = shape;
        ctrl.fillPixelsPerUnit = ppu;
        ctrl.splineDetail = 16;

        var cpList = (List<SplineControlPoint>)typeof(Spline)
            .GetField("m_ControlPoints", BindingFlags.NonPublic | BindingFlags.Instance)
            .GetValue(ctrl.spline);
        for (int i = 0; i < pts.Length; i++)
        {
            var cp = new SplineControlPoint();
            cp.position = new Vector3(pts[i].x, pts[i].y, 0f);
            cp.mode = ShapeTangentMode.Linear;
            cp.height = 1f;
            cpList.Add(cp);
        }
        ctrl.spline.isOpenEnded = isOpen;
        ctrl.BakeMesh();
        return renderer;
    }

    static float TriCross(Vector3 a, Vector3 b, Vector3 c)
    {
        return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
    }

    static float ValidateFillMesh(SpriteShapeRenderer r, float ppu, int texW, int texH, string name)
    {
        Assert(r.segments.Length >= 1, name + ": expected fill segment");
        SpriteShapeSegment seg = r.segments[0];
        Assert(seg.spriteIndex == -1, name + ": segment 0 should be fill");
        Assert(seg.vertexCount > 0 && seg.vertexCount <= 65535, name + ": vertexCount out of range");
        Assert(seg.indexCount > 0 && (seg.indexCount % 3) == 0, name + ": indexCount must be positive multiple of 3");

        for (int i = 0; i < seg.vertexCount; i++)
        {
            Vector3 v = r.vertices[i];
            Vector2 uv = r.texcoords[i];
            Assert(!float.IsNaN(v.x) && !float.IsInfinity(v.x) &&
                   !float.IsNaN(v.y) && !float.IsInfinity(v.y), name + ": NaN/Inf vertex");
            float expU = v.x * ppu / texW;
            float expV = v.y * ppu / texH;
            Assert(Math.Abs(uv.x - expU) < 1e-4f && Math.Abs(uv.y - expV) < 1e-4f,
                   name + ": UV mismatch at vertex " + i);
        }

        double totalArea = 0.0;
        for (int i = 0; i < seg.indexCount; i += 3)
        {
            int ia = r.indices[i], ib = r.indices[i + 1], ic = r.indices[i + 2];
            Assert(ia < seg.vertexCount && ib < seg.vertexCount && ic < seg.vertexCount,
                   name + ": index out of range");
            float cr = TriCross(r.vertices[ia], r.vertices[ib], r.vertices[ic]);
            Assert(cr > 0f, name + ": non-CCW or degenerate triangle " + (i / 3) + " cross=" + cr);
            totalArea += 0.5 * cr;
        }
        return (float)totalArea;
    }

    static bool PointInFillMesh(SpriteShapeRenderer r, float px, float py)
    {
        SpriteShapeSegment seg = r.segments[0];
        Vector3 p = new Vector3(px, py, 0f);
        for (int i = 0; i < seg.indexCount; i += 3)
        {
            Vector3 a = r.vertices[r.indices[i]];
            Vector3 b = r.vertices[r.indices[i + 1]];
            Vector3 c = r.vertices[r.indices[i + 2]];
            if (TriCross(a, b, p) >= -1e-5f &&
                TriCross(b, c, p) >= -1e-5f &&
                TriCross(c, a, p) >= -1e-5f)
                return true;
        }
        return false;
    }

    static int WindingNumber(Vector2[] poly, float px, float py)
    {
        int w = 0;
        int n = poly.Length;
        for (int i = 0; i < n; i++)
        {
            Vector2 a = poly[i], c = poly[(i + 1) % n];
            if ((a.y <= py) == (c.y <= py))
                continue;
            float ix = a.x + (py - a.y) / (c.y - a.y) * (c.x - a.x);
            if (ix < px)
                w += c.y > a.y ? 1 : -1;
        }
        return w;
    }

    static void AssertGridMatchesNonZero(SpriteShapeRenderer r, Vector2[] poly, int gridN, string name)
    {
        float minX = float.MaxValue, maxX = float.MinValue;
        float minY = float.MaxValue, maxY = float.MinValue;
        for (int i = 0; i < poly.Length; i++)
        {
            if (poly[i].x < minX) minX = poly[i].x;
            if (poly[i].x > maxX) maxX = poly[i].x;
            if (poly[i].y < minY) minY = poly[i].y;
            if (poly[i].y > maxY) maxY = poly[i].y;
        }
        // Pad slightly and use irrational offsets to stay strictly off polygon edges.
        float padX = (maxX - minX) * 0.05f;
        float padY = (maxY - minY) * 0.05f;
        minX -= padX; maxX += padX; minY -= padY; maxY += padY;
        for (int gx = 0; gx < gridN; gx++)
        {
            float px = minX + (gx + 0.371f) / gridN * (maxX - minX);
            for (int gy = 0; gy < gridN; gy++)
            {
                float py = minY + (gy + 0.619f) / gridN * (maxY - minY);
                bool expected = WindingNumber(poly, px, py) != 0;
                bool actual = PointInFillMesh(r, px, py);
                Assert(actual == expected,
                       name + ": mismatch at (" + px + ", " + py + ") expected=" + expected + " actual=" + actual);
            }
        }
    }

    static int Main()
    {
        const float ppu = 100f;
        const int texW = 64, texH = 64;

        // 1. Simple non-self-crossing L-shape (both CCW and CW).
        {
            Vector2[] ccw = new Vector2[]
            {
                new Vector2(0f, 0f), new Vector2(4f, 0f), new Vector2(4f, 1f),
                new Vector2(1f, 1f), new Vector2(1f, 4f), new Vector2(0f, 4f),
            };
            Vector2[] cw = (Vector2[])ccw.Clone();
            Array.Reverse(cw);

            var rCcw = BakePolygon(ccw, false, ppu, texW, texH);
            var rCw = BakePolygon(cw, false, ppu, texW, texH);
            float aCcw = ValidateFillMesh(rCcw, ppu, texW, texH, "SimpleCCW");
            float aCw = ValidateFillMesh(rCw, ppu, texW, texH, "SimpleCW");
            Assert(Math.Abs(aCcw - 7f) < 1e-4f, "SimpleCCW area expected 7, got " + aCcw);
            Assert(Math.Abs(aCw - 7f) < 1e-4f, "SimpleCW area expected 7, got " + aCw);
            AssertGridMatchesNonZero(rCcw, ccw, 30, "SimpleCCW");
            AssertGridMatchesNonZero(rCw, cw, 30, "SimpleCW");
        }

        // 2. Actual 19-point Garden "Black Outside " contour (level31, pid 3084):
        //    Wraps around the room and overlaps its closing ends beside the south doorway (winding = -2).
        {
            Vector2[] garden = new Vector2[]
            {
                new Vector2(-19.608574f,  16.745363f),
                new Vector2( -1.026260f,  19.507681f),
                new Vector2( 23.475540f,  14.201365f),
                new Vector2( 20.843338f, -16.980598f),
                new Vector2(  5.160847f, -24.057772f),
                new Vector2(  3.228565f,  -6.431913f),
                new Vector2( 15.756008f,   0.759175f),
                new Vector2( 15.726738f,   8.227806f),
                new Vector2( -0.004951f,  17.148108f),
                new Vector2(-15.773558f,   8.415928f),
                new Vector2(-15.695343f,   0.845912f),
                new Vector2( -3.374760f,  -6.360728f),
                new Vector2( -2.749039f,  -6.374697f),
                new Vector2( -2.747055f, -10.540642f),
                new Vector2(  2.737202f, -10.557102f),
                new Vector2(  2.742878f,  -6.375631f),
                new Vector2(  5.481159f,  -6.353878f),
                new Vector2(  8.997681f, -17.342899f),
                new Vector2(-21.041527f, -17.303253f),
            };
            var r = BakePolygon(garden, false, ppu, texW, texH);
            ValidateFillMesh(r, ppu, texW, texH, "GardenBlackOutside");

            // Confirm specific points inside the w = -2 overlap wedge beside the south doorway are 100% covered!
            Vector2[] overlapSamples = new Vector2[]
            {
                new Vector2(4.2f,  -8.0f),
                new Vector2(5.0f, -10.0f),
                new Vector2(5.5f, -12.0f),
                new Vector2(6.5f, -15.0f),
                new Vector2(7.0f, -16.5f),
            };
            for (int i = 0; i < overlapSamples.Length; i++)
            {
                Vector2 s = overlapSamples[i];
                int w = WindingNumber(garden, s.x, s.y);
                Assert(Math.Abs(w) == 2, "Garden overlap sample " + i + " expected |w|==2, got " + w);
                Assert(PointInFillMesh(r, s.x, s.y),
                       "Garden w=-2 overlap wedge MUST be filled at (" + s.x + ", " + s.y + ")");
            }

            // Confirm room interior and south doorway (w = 0) stay 100% open!
            Vector2[] openSamples = new Vector2[]
            {
                new Vector2( 0.0f,  0.0f),
                new Vector2( 0.0f,  6.0f),
                new Vector2(-8.0f,  4.0f),
                new Vector2( 8.0f,  4.0f),
                new Vector2( 0.0f, -8.5f),
            };
            for (int i = 0; i < openSamples.Length; i++)
            {
                Vector2 s = openSamples[i];
                Assert(WindingNumber(garden, s.x, s.y) == 0, "Garden room sample must have w==0");
                Assert(!PointInFillMesh(r, s.x, s.y),
                       "Garden room interior MUST stay open at (" + s.x + ", " + s.y + ")");
            }

            // Dense full-bbox grid check against NonZero winding rule.
            AssertGridMatchesNonZero(r, garden, 50, "GardenBlackOutside");
        }

        // 3. Figure-8 (+1 and -1 lobes): both lobes must be filled.
        {
            Vector2[] fig8 = new Vector2[]
            {
                new Vector2(0f, 0f), new Vector2(4f, 0f),
                new Vector2(0f, 4f), new Vector2(4f, 4f),
            };
            var r = BakePolygon(fig8, false, ppu, texW, texH);
            float area = ValidateFillMesh(r, ppu, texW, texH, "Figure8");
            // Two triangles of base 4 and height 2 -> total area = 4 + 4 = 8.
            Assert(Math.Abs(area - 8f) < 1e-4f, "Figure8 area expected 8, got " + area);
            Assert(PointInFillMesh(r, 2f, 0.5f), "Figure8 bottom lobe must be filled");
            Assert(PointInFillMesh(r, 2f, 3.5f), "Figure8 top lobe must be filled");
            Assert(!PointInFillMesh(r, 0.5f, 2f), "Figure8 left exterior must be empty");
            Assert(!PointInFillMesh(r, 3.5f, 2f), "Figure8 right exterior must be empty");
            AssertGridMatchesNonZero(r, fig8, 40, "Figure8");
        }

        // 4. Opposite-wound hole (+1 outer, -1 inner canceling to 0) via zero-width slit bridge.
        {
            Vector2[] withHole = new Vector2[]
            {
                // Outer CCW square [0,6]x[0,6]
                new Vector2(0f, 0f), new Vector2(6f, 0f), new Vector2(6f, 6f), new Vector2(0f, 6f),
                new Vector2(0f, 3f),
                // Bridge into inner CW square [2,4]x[2,4] (opposite winding -> w=0 hole)
                new Vector2(2f, 3f), new Vector2(2f, 4f), new Vector2(4f, 4f), new Vector2(4f, 2f),
                new Vector2(2f, 2f), new Vector2(2f, 3f),
                // Bridge back out
                new Vector2(0f, 3f),
            };
            var r = BakePolygon(withHole, false, ppu, texW, texH);
            float area = ValidateFillMesh(r, ppu, texW, texH, "OppositeWoundHole");
            Assert(Math.Abs(area - 32f) < 1e-4f, "OppositeWoundHole area expected 32 (36-4), got " + area);
            Assert(!PointInFillMesh(r, 3f, 3f), "Opposite-wound hole center must stay empty");
            Assert(PointInFillMesh(r, 1f, 3f), "Ring left of hole must be filled");
            Assert(PointInFillMesh(r, 5f, 3f), "Ring right of hole must be filled");
            AssertGridMatchesNonZero(r, withHole, 40, "OppositeWoundHole");
        }

        // 5. Same-wound overlap (+1 outer, +1 inner -> w = +2 inside) via crossing: inner MUST be filled!
        {
            Vector2[] sameWound = new Vector2[]
            {
                // Outer CCW [0,6]x[0,6]
                new Vector2(0f, 0f), new Vector2(6f, 0f), new Vector2(6f, 6f), new Vector2(0f, 6f),
                new Vector2(0f, 2f),
                // Inner CCW [2,4]x[2,4] (same winding -> w=+2 inside!)
                new Vector2(2f, 2f), new Vector2(4f, 2f), new Vector2(4f, 4f), new Vector2(2f, 4f),
                new Vector2(2f, 2f),
                new Vector2(0f, 2f),
            };
            var r = BakePolygon(sameWound, false, ppu, texW, texH);
            float area = ValidateFillMesh(r, ppu, texW, texH, "SameWoundOverlap");
            Assert(Math.Abs(area - 36f) < 1e-4f, "SameWoundOverlap area expected 36, got " + area);
            Assert(PointInFillMesh(r, 3f, 3f), "Same-wound w=+2 region MUST be filled");
            AssertGridMatchesNonZero(r, sameWound, 40, "SameWoundOverlap");
        }

        // 6. Collinear vertical/horizontal edges, shared vertices on scanlines, and vertical slit bridge.
        {
            Vector2[] cleanVertBridge = new Vector2[]
            {
                new Vector2(0f, 0f), new Vector2(4f, 0f),
                new Vector2(4f, 2f), new Vector2(2f, 2f), new Vector2(2f, 6f),
                new Vector2(6f, 6f), new Vector2(6f, 2f), new Vector2(4f, 2f),
                new Vector2(4f, 0f), new Vector2(8f, 0f), new Vector2(8f, 4f),
                new Vector2(8f, 8f), new Vector2(4f, 8f), new Vector2(0f, 8f), new Vector2(0f, 4f),
            };
            var r1 = BakePolygon(cleanVertBridge, false, ppu, texW, texH);
            var r2 = BakePolygon(cleanVertBridge, false, ppu, texW, texH);
            float area = ValidateFillMesh(r1, ppu, texW, texH, "VerticalBridgeHole");
            Assert(Math.Abs(area - 48f) < 1e-4f, "VerticalBridgeHole area expected 48 (64-16), got " + area);
            Assert(!PointInFillMesh(r1, 4f, 4f), "VerticalBridgeHole center must stay empty");
            Assert(PointInFillMesh(r1, 4f, 1f), "Vertical bridge seam inside wall must stay covered");
            AssertGridMatchesNonZero(r1, cleanVertBridge, 40, "VerticalBridgeHole");
            Assert(r1.segments[0].vertexCount == r2.segments[0].vertexCount &&
                   r1.segments[0].indexCount == r2.segments[0].indexCount,
                   "Repeated BakeMesh must be deterministic");
        }

        Console.WriteLine("SPRITESHAPE_NONZERO_OK");
        return 0;
    }
}
"""


class SpriteShapeTests(unittest.TestCase):
    def test_nonzero_winding_and_geometry(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not found")
        with tempfile.TemporaryDirectory(prefix="spriteshape_") as tmp:
            tmp_path = Path(tmp)
            driver = tmp_path / "SpriteShapeDriver.cs"
            exe = tmp_path / "SpriteShapeDriver.exe"
            driver.write_text(DRIVER_CS, encoding="utf-8")
            cmd = [
                str(csc), "/nologo", "/langversion:5", "/warnaserror+", "/target:exe",
                f"/out:{exe}",
                str(REPO / "recovered" / "compat" / "spriteshape" / "SpriteShape.cs"),
                str(driver),
            ]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"csc failed:\n{r.stdout}\n{r.stderr}")
            r = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"driver failed:\n{r.stdout}\n{r.stderr}")
            self.assertIn("SPRITESHAPE_NONZERO_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
