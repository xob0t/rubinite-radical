"""Unit tests for Rubinite's managed Unity.2D.SpriteShape.Runtime replacement (recovered/compat/spriteshape/SpriteShape.cs).

Compiles SpriteShape.cs with C# 5 (/langversion:5 /warnaserror+) against minimal UnityEngine stubs and verifies:
1. Simple non-self-crossing polygons (both CW and CCW, convex and concave): exact area, strictly CCW float
   triangles, expected UVs, and valid segment/bounds output.
2. Self-overlapping closed splines with |winding| >= 2 (including Garden's actual 19-point "Black Outside " contour
   from level31): NonZero winding fills the w = -2 overlap wedge completely (no even-odd hole), keeps the w = 0
   room interior completely open, emits strictly CCW triangles, and matches exact analytic NonZero area.
3. Figure-8 (+1 and -1 lobes): both lobes filled under NonZero winding, outside empty, exact area.
4. Opposite-wound hole (+1 outer, -1 inner canceling to 0) vs same-wound overlap (+1 outer, +1 inner -> +2):
   opposite-wound hole stays open, same-wound overlap stays filled.
5. Collinear/horizontal edges, shared vertices on scanlines, coincident vertical bridge edges, and bit-for-bit
   vertex/UV/index determinism across repeated calls.
6. Regression tests for tricky self-touching / numerical edge cases:
   - T-junction / vertex-on-edge contour (0,0),(4,0),(4,4),(2,0),(2,-2) (routes to BandFill, exact area = 6).
   - High-offset bow tie at y = 1048576..1048576.25 (exact area = 0.5) and narrow bow tie at y = 0..0.000018.
   - Self-retracing contour (0,0),(1,3),(2,1),(1,3) -> empty fill (0 triangles, 0 segments).
   - Crossing apex (0,0),(1,11),(0,9),(1,0) -> strictly positive float cross product on all triangles, area = 4.95.
   - Multi-edge crossing tie-breaker, non-finite coordinate rejection, and >65535 fill vertex fail-closed clear.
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

    static bool ExactFloat(float a, float b)
    {
        return BitConverter.ToInt32(BitConverter.GetBytes(a), 0) ==
               BitConverter.ToInt32(BitConverter.GetBytes(b), 0);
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

    static float TriCrossFloat(Vector3 a, Vector3 b, Vector3 c)
    {
        return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
    }

    static double TriCrossDouble(double ax, double ay, double bx, double by, double cx, double cy)
    {
        return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
    }

    static double ValidateFillMesh(SpriteShapeRenderer r, float ppu, int texW, int texH, string name)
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
            float uvTolU = Math.Max(1e-4f, Math.Abs(expU) * 1e-6f);
            float uvTolV = Math.Max(1e-4f, Math.Abs(expV) * 1e-6f);
            Assert(Math.Abs(uv.x - expU) <= uvTolU && Math.Abs(uv.y - expV) <= uvTolV,
                   name + ": UV mismatch at vertex " + i);
        }

        double totalArea = 0.0;
        for (int i = 0; i < seg.indexCount; i += 3)
        {
            int ia = r.indices[i], ib = r.indices[i + 1], ic = r.indices[i + 2];
            Assert(ia < seg.vertexCount && ib < seg.vertexCount && ic < seg.vertexCount,
                   name + ": index out of range");
            Vector3 va = r.vertices[ia], vb = r.vertices[ib], vc = r.vertices[ic];
            float crFloat = TriCrossFloat(va, vb, vc);
            Assert(crFloat > 0f, name + ": non-CCW or zero-area float triangle " + (i / 3) + " cross=" + crFloat);
            double crDouble = TriCrossDouble(va.x, va.y, vb.x, vb.y, vc.x, vc.y);
            Assert(crDouble > 0.0, name + ": non-CCW double triangle " + (i / 3));
            totalArea += 0.5 * crDouble;
        }
        return totalArea;
    }

    // Exact double-precision point-in-triangle check (zero spurious tolerance outside thin triangles).
    static bool PointInFillMesh(SpriteShapeRenderer r, double px, double py)
    {
        SpriteShapeSegment seg = r.segments[0];
        for (int i = 0; i < seg.indexCount; i += 3)
        {
            Vector3 a = r.vertices[r.indices[i]];
            Vector3 b = r.vertices[r.indices[i + 1]];
            Vector3 c = r.vertices[r.indices[i + 2]];
            if (TriCrossDouble(a.x, a.y, b.x, b.y, px, py) >= 0.0 &&
                TriCrossDouble(b.x, b.y, c.x, c.y, px, py) >= 0.0 &&
                TriCrossDouble(c.x, c.y, a.x, a.y, px, py) >= 0.0)
                return true;
        }
        return false;
    }

    static int WindingNumber(Vector2[] poly, double px, double py)
    {
        int w = 0;
        int n = poly.Length;
        for (int i = 0; i < n; i++)
        {
            Vector2 a = poly[i], c = poly[(i + 1) % n];
            if (((double)a.y <= py) == ((double)c.y <= py))
                continue;
            double ix = (double)a.x + (py - a.y) / ((double)c.y - a.y) * ((double)c.x - a.x);
            if (ix < px)
                w += c.y > a.y ? 1 : -1;
        }
        return w;
    }

    // Independent double-precision NonZero area reference via exact vertical slab decomposition.
    static double AnalyticNonZeroArea(Vector2[] poly)
    {
        int n = poly.Length;
        var ys = new List<double>();
        for (int i = 0; i < n; i++)
            ys.Add(poly[i].y);
        for (int i = 0; i < n; i++)
        {
            Vector2 a = poly[i], b = poly[(i + 1) % n];
            for (int j = i + 2; j < n; j++)
            {
                if (i == 0 && j == n - 1) continue;
                Vector2 c = poly[j], d = poly[(j + 1) % n];
                double abx = (double)b.x - a.x, aby = (double)b.y - a.y;
                double cdx = (double)d.x - c.x, cdy = (double)d.y - c.y;
                double den = abx * cdy - aby * cdx;
                if (Math.Abs(den) <= 1e-12 * (Math.Abs(abx) + Math.Abs(aby)) * (Math.Abs(cdx) + Math.Abs(cdy)))
                    continue;
                double t = (((double)c.x - a.x) * cdy - ((double)c.y - a.y) * cdx) / den;
                double u = (((double)c.x - a.x) * aby - ((double)c.y - a.y) * abx) / den;
                if (t > 0.0 && t < 1.0 && u > 0.0 && u < 1.0)
                    ys.Add((double)a.y + t * aby);
            }
        }
        ys.Sort();
        double area = 0.0;
        for (int b = 0; b + 1 < ys.Count; b++)
        {
            double y0 = ys[b], y1 = ys[b + 1];
            if (y1 - y0 <= 1e-12 * Math.Max(1.0, Math.Abs(y0))) continue;
            double ym = y0 + (y1 - y0) * 0.5;
            var xs = new List<KeyValuePair<double, int>>();
            for (int i = 0; i < n; i++)
            {
                Vector2 a = poly[i], c = poly[(i + 1) % n];
                if (((double)a.y <= ym) == ((double)c.y <= ym)) continue;
                double xm = (double)a.x + (ym - a.y) / ((double)c.y - a.y) * ((double)c.x - a.x);
                xs.Add(new KeyValuePair<double, int>(xm, c.y > a.y ? 1 : -1));
            }
            xs.Sort((l, r) => l.Key.CompareTo(r.Key));
            int w = 0;
            for (int k = 0; k + 1 < xs.Count; k++)
            {
                w += xs[k].Value;
                if (w != 0)
                    area += (xs[k + 1].Key - xs[k].Key) * (y1 - y0);
            }
        }
        return area;
    }

    static void AssertGridMatchesNonZero(SpriteShapeRenderer r, Vector2[] poly, int gridN, string name)
    {
        double minX = double.MaxValue, maxX = double.MinValue;
        double minY = double.MaxValue, maxY = double.MinValue;
        for (int i = 0; i < poly.Length; i++)
        {
            if (poly[i].x < minX) minX = poly[i].x;
            if (poly[i].x > maxX) maxX = poly[i].x;
            if (poly[i].y < minY) minY = poly[i].y;
            if (poly[i].y > maxY) maxY = poly[i].y;
        }
        double padX = (maxX - minX) * 0.05;
        double padY = (maxY - minY) * 0.05;
        minX -= padX; maxX += padX; minY -= padY; maxY += padY;
        for (int gx = 0; gx < gridN; gx++)
        {
            double px = minX + (gx + 0.371) / gridN * (maxX - minX);
            for (int gy = 0; gy < gridN; gy++)
            {
                double py = minY + (gy + 0.619) / gridN * (maxY - minY);
                bool expected = WindingNumber(poly, px, py) != 0;
                bool actual = PointInFillMesh(r, px, py);
                Assert(actual == expected,
                       name + ": mismatch at (" + px + ", " + py + ") expected=" + expected + " actual=" + actual);
            }
        }
    }

    static void AssertMeshesBitIdentical(SpriteShapeRenderer a, SpriteShapeRenderer b, string name)
    {
        Assert(a.segments.Length == b.segments.Length && a.segments.Length >= 1, name + ": segment count mismatch");
        SpriteShapeSegment sa = a.segments[0], sb = b.segments[0];
        Assert(sa.vertexCount == sb.vertexCount && sa.indexCount == sb.indexCount, name + ": count mismatch");
        for (int i = 0; i < sa.vertexCount; i++)
        {
            Assert(ExactFloat(a.vertices[i].x, b.vertices[i].x) &&
                   ExactFloat(a.vertices[i].y, b.vertices[i].y) &&
                   ExactFloat(a.vertices[i].z, b.vertices[i].z),
                   name + ": vertex " + i + " differs");
            Assert(ExactFloat(a.texcoords[i].x, b.texcoords[i].x) &&
                   ExactFloat(a.texcoords[i].y, b.texcoords[i].y),
                   name + ": uv " + i + " differs");
        }
        for (int i = 0; i < sa.indexCount; i++)
            Assert(a.indices[i] == b.indices[i], name + ": index " + i + " differs");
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
            double aCcw = ValidateFillMesh(rCcw, ppu, texW, texH, "SimpleCCW");
            double aCw = ValidateFillMesh(rCw, ppu, texW, texH, "SimpleCW");
            Assert(Math.Abs(aCcw - 7.0) < 1e-4, "SimpleCCW area expected 7, got " + aCcw);
            Assert(Math.Abs(aCw - 7.0) < 1e-4, "SimpleCW area expected 7, got " + aCw);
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
            double area = ValidateFillMesh(r, ppu, texW, texH, "GardenBlackOutside");
            double expectedArea = AnalyticNonZeroArea(garden);
            Assert(Math.Abs(area - expectedArea) < 1e-3,
                   "Garden area mismatch: got " + area + ", expected " + expectedArea);

            // Confirm specific points inside the w = -2 overlap wedge beside the south doorway are 100% covered.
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

            // Confirm room interior and south doorway (w = 0) stay 100% open.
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
            double area = ValidateFillMesh(r, ppu, texW, texH, "Figure8");
            Assert(Math.Abs(area - 8.0) < 1e-4, "Figure8 area expected 8, got " + area);
            Assert(PointInFillMesh(r, 2.0, 0.5), "Figure8 bottom lobe must be filled");
            Assert(PointInFillMesh(r, 2.0, 3.5), "Figure8 top lobe must be filled");
            Assert(!PointInFillMesh(r, 0.5, 2.0), "Figure8 left exterior must be empty");
            Assert(!PointInFillMesh(r, 3.5, 2.0), "Figure8 right exterior must be empty");
            AssertGridMatchesNonZero(r, fig8, 40, "Figure8");
        }

        // 4. Opposite-wound hole (+1 outer, -1 inner canceling to 0) via zero-width slit bridge.
        {
            Vector2[] withHole = new Vector2[]
            {
                new Vector2(0f, 0f), new Vector2(6f, 0f), new Vector2(6f, 6f), new Vector2(0f, 6f),
                new Vector2(0f, 3f),
                new Vector2(2f, 3f), new Vector2(2f, 4f), new Vector2(4f, 4f), new Vector2(4f, 2f),
                new Vector2(2f, 2f), new Vector2(2f, 3f),
                new Vector2(0f, 3f),
            };
            var r = BakePolygon(withHole, false, ppu, texW, texH);
            double area = ValidateFillMesh(r, ppu, texW, texH, "OppositeWoundHole");
            Assert(Math.Abs(area - 32.0) < 1e-4, "OppositeWoundHole area expected 32 (36-4), got " + area);
            Assert(!PointInFillMesh(r, 3.0, 3.0), "Opposite-wound hole center must stay empty");
            Assert(PointInFillMesh(r, 1.0, 3.0), "Ring left of hole must be filled");
            Assert(PointInFillMesh(r, 5.0, 3.0), "Ring right of hole must be filled");
            AssertGridMatchesNonZero(r, withHole, 40, "OppositeWoundHole");
        }

        // 5. Same-wound overlap (+1 outer, +1 inner -> w = +2 inside): inner MUST be filled.
        {
            Vector2[] sameWound = new Vector2[]
            {
                new Vector2(0f, 0f), new Vector2(6f, 0f), new Vector2(6f, 6f), new Vector2(0f, 6f),
                new Vector2(0f, 2f),
                new Vector2(2f, 2f), new Vector2(4f, 2f), new Vector2(4f, 4f), new Vector2(2f, 4f),
                new Vector2(2f, 2f),
                new Vector2(0f, 2f),
            };
            var r = BakePolygon(sameWound, false, ppu, texW, texH);
            double area = ValidateFillMesh(r, ppu, texW, texH, "SameWoundOverlap");
            Assert(Math.Abs(area - 36.0) < 1e-4, "SameWoundOverlap area expected 36, got " + area);
            Assert(PointInFillMesh(r, 3.0, 3.0), "Same-wound w=+2 region MUST be filled");
            AssertGridMatchesNonZero(r, sameWound, 40, "SameWoundOverlap");
        }

        // 6. Collinear vertical/horizontal edges, shared vertices, vertical bridge, and bit-identical determinism.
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
            double area = ValidateFillMesh(r1, ppu, texW, texH, "VerticalBridgeHole");
            Assert(Math.Abs(area - 48.0) < 1e-4, "VerticalBridgeHole area expected 48 (64-16), got " + area);
            Assert(!PointInFillMesh(r1, 4.0, 4.0), "VerticalBridgeHole center must stay empty");
            Assert(PointInFillMesh(r1, 4.0, 1.0), "Vertical bridge seam inside wall must stay covered");
            AssertGridMatchesNonZero(r1, cleanVertBridge, 40, "VerticalBridgeHole");
            AssertMeshesBitIdentical(r1, r2, "VerticalBridgeDeterminism");
        }

        // 7. Regression: T-junction / vertex-on-edge contour (0,0),(4,0),(4,4),(2,0),(2,-2).
        //    Must not slip through HasCrossing into EarClip (which would emit a CW triangle).
        {
            Vector2[] tJunction = new Vector2[]
            {
                new Vector2(0f, 0f),
                new Vector2(4f, 0f),
                new Vector2(4f, 4f),
                new Vector2(2f, 0f),
                new Vector2(2f, -2f),
            };
            var r = BakePolygon(tJunction, false, ppu, texW, texH);
            double area = ValidateFillMesh(r, ppu, texW, texH, "TJunction");
            Assert(Math.Abs(area - 6.0) < 1e-4, "TJunction area expected 6, got " + area);
            Assert(!PointInFillMesh(r, 2.5, -0.5), "TJunction winding-0 (2.5,-0.5) must stay uncovered");
            Assert(PointInFillMesh(r, 1.0, -0.5), "TJunction winding!=0 (1,-0.5) must be covered");
            Assert(PointInFillMesh(r, 3.5, 1.0), "TJunction upper triangle (3.5,1) must be covered");
            AssertGridMatchesNonZero(r, tJunction, 40, "TJunction");
        }

        // 8. Regression: high-offset bow tie where float midpoint would round to an endpoint.
        {
            Vector2[] highBowTie = new Vector2[]
            {
                new Vector2(0f, 1048576f),
                new Vector2(4f, 1048576f),
                new Vector2(0f, 1048576.25f),
                new Vector2(4f, 1048576.25f),
            };
            var r = BakePolygon(highBowTie, false, ppu, texW, texH);
            double area = ValidateFillMesh(r, ppu, texW, texH, "HighOffsetBowTie");
            Assert(Math.Abs(area - 0.5) < 1e-5, "HighOffsetBowTie area expected 0.5, got " + area);
            AssertGridMatchesNonZero(r, highBowTie, 30, "HighOffsetBowTie");
        }

        // 9. Regression: narrow bow tie whose bands fall below the old 1e-5 absolute cutoff.
        {
            Vector2[] narrowBowTie = new Vector2[]
            {
                new Vector2(0f, 0f),
                new Vector2(4f, 0f),
                new Vector2(0f, 0.000018f),
                new Vector2(4f, 0.000018f),
            };
            var r = BakePolygon(narrowBowTie, false, ppu, texW, texH);
            double area = ValidateFillMesh(r, ppu, texW, texH, "NarrowBowTie");
            Assert(Math.Abs(area - 0.000036) < 1e-8, "NarrowBowTie area expected 3.6e-5, got " + area);
            AssertGridMatchesNonZero(r, narrowBowTie, 30, "NarrowBowTie");
        }

        // 10. Regression: completely self-retracing contour must produce empty fill (0 triangles / 0 segments).
        {
            Vector2[] retrace = new Vector2[]
            {
                new Vector2(0f, 0f),
                new Vector2(1f, 3f),
                new Vector2(2f, 1f),
                new Vector2(1f, 3f),
            };
            var r = BakePolygon(retrace, false, ppu, texW, texH);
            Assert(r.segments.Length == 0, "SelfRetracing contour must yield 0 segments, got " + r.segments.Length);
        }

        // 11. Regression: crossing apex (0,0),(1,11),(0,9),(1,0) must emit only strictly positive float triangles.
        {
            Vector2[] apex = new Vector2[]
            {
                new Vector2(0f, 0f),
                new Vector2(1f, 11f),
                new Vector2(0f, 9f),
                new Vector2(1f, 0f),
            };
            var r = BakePolygon(apex, false, ppu, texW, texH);
            double area = ValidateFillMesh(r, ppu, texW, texH, "CrossingApex");
            Assert(Math.Abs(area - 4.95) < 1e-4, "CrossingApex area expected 4.95, got " + area);
            AssertGridMatchesNonZero(r, apex, 40, "CrossingApex");
        }

        // 12. Multi-edge crossing tie-breaker (triple crossing with shared xMid and mixed directions) +
        //     collinear empty-fill contour + non-finite coordinate guard + >65535 fill vertex fail-closed clear.
        {
            // Two overlapping same-wound squares sharing left edge x=0 (tie on xMid, xLo, xHi, dir).
            Vector2[] tiedEdges = new Vector2[]
            {
                new Vector2(0f, 0f), new Vector2(4f, 0f), new Vector2(4f, 4f), new Vector2(0f, 4f),
                new Vector2(0f, 0f), new Vector2(2f, 0f), new Vector2(2f, 4f), new Vector2(0f, 4f),
            };
            var rTied = BakePolygon(tiedEdges, false, ppu, texW, texH);
            double aTied = ValidateFillMesh(rTied, ppu, texW, texH, "TiedCoincidentEdges");
            Assert(Math.Abs(aTied - 16.0) < 1e-4, "TiedCoincidentEdges area expected 16, got " + aTied);
            AssertGridMatchesNonZero(rTied, tiedEdges, 30, "TiedCoincidentEdges");

            // Collinear zero-area polygon -> empty fill (0 segments).
            Vector2[] collinear = new Vector2[]
            {
                new Vector2(0f, 0f), new Vector2(2f, 0f), new Vector2(4f, 0f),
            };
            var rCol = BakePolygon(collinear, false, ppu, texW, texH);
            Assert(rCol.segments.Length == 0, "Collinear contour must yield 0 segments");

            // Non-finite coordinate -> safely cleared (0 segments, no exception).
            Vector2[] nanPoly = new Vector2[]
            {
                new Vector2(0f, 0f), new Vector2(float.NaN, 0f), new Vector2(1f, 1f),
            };
            var rNan = BakePolygon(nanPoly, false, ppu, texW, texH);
            Assert(rNan.segments.Length == 0, "NaN contour must yield 0 segments");

            // Vertex-limit fail-closed check (>65535 fill vertices must clear cleanly instead of overflowing ushort).
            // 50 vertical zigzags crossing 50 horizontal zigzags exceeds 65535 fill vertices.
            var densePts = new List<Vector2>();
            for (int k = 0; k < 50; k++)
            {
                float x = k * 0.5f;
                densePts.Add(new Vector2(x, (k % 2 == 0) ? 0f : 25f));
            }
            for (int k = 0; k < 50; k++)
            {
                float y = 25f - k * 0.5f;
                densePts.Add(new Vector2((k % 2 == 0) ? 25f : -1f, y));
            }
            var rDense = BakePolygon(densePts.ToArray(), false, ppu, texW, texH);
            Assert(rDense.segments.Length == 0, "Contour exceeding 65535 fill vertices must fail closed with 0 segments");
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
