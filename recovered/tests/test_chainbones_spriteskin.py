"""Unit, parity, and regression tests for VitaChainBones and SpriteSkin 2D fast paths.

Compiles recovered/compat/VitaEnv.cs, recovered/compat/VitaChainBones.cs, and
recovered/compat/spriteskin/SpriteSkin.cs together under C# 5 (/langversion:5 /warnaserror+) against a faithful
UnityEngine math/Transform/Mesh/Renderer stub (matching Radical's runtime/core/unity_math.h conventions) and tests:

1. VitaChainBones 2D fast path vs exact 3D Quaternion / 4x4 Matrix reference:
   - Unpinned and pinned (FABRIK, pinTarget & pinnedPosition) chains over 20 frames, including >90/180 deg flips.
   - Flipped/negative scales (-1, 1), (1, -1), (-1.5, 0.75), non-uniform bone scales, rotated Z ancestors (37, 135,
     -90, 180 deg), and non-zero constant Z planes (planeZ = -5.25).
   - Degenerate up-parallel-to-forward direction (LookRotation -> FromToRotation branch).
   - Zero Quaternion icalls (LookRotation, ToEulerRad, FromEulerRad, Inverse) on the 2D fast path.
   - Topology caching (2 GetParent icalls/f on an 89-bone chain) and safe dynamic reparenting invalidation.
   - Non-planar 3D fallback (non-Z ancestor rotation, non-zero localPosition.z, off-plane pinTarget).
   - Unchanged-write elision on settled chains.

2. SpriteSkin 2D fast path, VitaChainBones handoff, and Mirror() gating:
   - Multi-weight skinning parity (1-weight unit, 1-weight non-unit, 2-weight, 3-weight, 4-weight, 0-weight)
     against exact 4x4 Matrix4x4 reference.
   - Same-frame VitaChainBones -> SpriteSkin handoff on an 89-bone, 202-vertex chain: zero per-bone localToWorld /
     localScale icalls, only 3 spot-check GetLocalPositionAndRotation icalls, exact vertex parity.
   - Handoff with root moved/rotated/scaled between Update and LateUpdate (simulating Animator moving WhiteLine).
   - Handoff rejection when an Animator/script modifies a bone's local pose or reparents bone 0 between Update and
     LateUpdate, falling back cleanly to exact bone walk.
   - Sleep-on-static-bones (0 vertex uploads when settled, immediate wake on movement).
   - Non-planar 3D fallback (non-planar bone, non-planar toLocal, non-planar bindpose).
   - Destroyed bone safety (clean Unbind without throwing).
   - Shader.PropertyToID("_MainTex") cached once, MaterialPropertyBlock / MeshRenderer Mirror() gating (including
     HasPropertyBlock transitions), and zero redundant Mesh.RecalculateBounds() calls.
   - Zero managed heap allocations in the steady-state 89-bone, 202-vertex hot loop.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

HARNESS_CS = r"""
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using PinePie.ChainBones;
using RubCompat;
using UnityEngine;
using UnityEngine.U2D.Animation;

namespace Radical
{
    public static class Runtime
    {
        public static string Target() { return "vita"; }
    }
}

namespace UnityEngine
{
    public static class TestCounters
    {
        public static int LookRotationCalls;
        public static int ToEulerCalls;
        public static int FromEulerCalls;
        public static int InverseCalls;
        public static int GetParentCalls;
        public static int GetLocalPosRotCalls;
        public static int GetLocalScaleCalls;
        public static int SetLocalRotCalls;
        public static int SetLocalPosCalls;
        public static int LocalToWorldCalls;
        public static int PropertyToIdCalls;
        public static int GetPropertyBlockCalls;
        public static int SetPropertyBlockCalls;
        public static int MeshVerticesSetCalls;
        public static int MeshRecalculateBoundsCalls;

        public static void Reset()
        {
            LookRotationCalls = 0;
            ToEulerCalls = 0;
            FromEulerCalls = 0;
            InverseCalls = 0;
            GetParentCalls = 0;
            GetLocalPosRotCalls = 0;
            GetLocalScaleCalls = 0;
            SetLocalRotCalls = 0;
            SetLocalPosCalls = 0;
            LocalToWorldCalls = 0;
            PropertyToIdCalls = 0;
            GetPropertyBlockCalls = 0;
            SetPropertyBlockCalls = 0;
            MeshVerticesSetCalls = 0;
            MeshRecalculateBoundsCalls = 0;
        }
    }

    public static class Time
    {
        public static int frameCount = 1;
    }

    public static class Application
    {
        public static string streamingAssetsPath = "";
    }

    public static class Debug
    {
        public static void Log(object msg) { }
    }

    [AttributeUsage(AttributeTargets.Field)]
    public class SerializeField : Attribute { }

    [AttributeUsage(AttributeTargets.Class)]
    public class DisallowMultipleComponent : Attribute { }

    public static class Mathf
    {
        public const float PI = 3.14159265358979323846f;
        public const float Deg2Rad = PI / 180f;
        public const float Rad2Deg = 180f / PI;

        public static float Abs(float f) { return f < 0f ? -f : f; }
        public static float Sqrt(float f) { return (float)Math.Sqrt(f); }
        public static float Sin(float f) { return (float)Math.Sin(f); }
        public static float Cos(float f) { return (float)Math.Cos(f); }
        public static float Atan2(float y, float x) { return (float)Math.Atan2(y, x); }
        public static float Min(float a, float b) { return a < b ? a : b; }
        public static float Max(float a, float b) { return a > b ? a : b; }
    }

    public struct Color32
    {
        public byte r, g, b, a;
        public Color32(byte r, byte g, byte b, byte a) { this.r = r; this.g = g; this.b = b; this.a = a; }
    }

    public struct Vector2
    {
        public float x, y;
        public Vector2(float x, float y) { this.x = x; this.y = y; }
    }

    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
        public static Vector3 zero { get { return new Vector3(0f, 0f, 0f); } }
        public static Vector3 one { get { return new Vector3(1f, 1f, 1f); } }
        public static Vector3 up { get { return new Vector3(0f, 1f, 0f); } }
        public static Vector3 right { get { return new Vector3(1f, 0f, 0f); } }
        public float sqrMagnitude { get { return x * x + y * y + z * z; } }
        public float magnitude { get { return Mathf.Sqrt(sqrMagnitude); } }
        public Vector3 normalized
        {
            get
            {
                float m = magnitude;
                return m > 1e-12f ? new Vector3(x / m, y / m, z / m) : zero;
            }
        }
        public static float Distance(Vector3 a, Vector3 b) { return (a - b).magnitude; }
        public static float Dot(Vector3 a, Vector3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
        public static Vector3 Cross(Vector3 a, Vector3 b)
        {
            return new Vector3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x);
        }
        public static Vector3 operator +(Vector3 a, Vector3 b) { return new Vector3(a.x + b.x, a.y + b.y, a.z + b.z); }
        public static Vector3 operator -(Vector3 a, Vector3 b) { return new Vector3(a.x - b.x, a.y - b.y, a.z - b.z); }
        public static Vector3 operator *(Vector3 a, float d) { return new Vector3(a.x * d, a.y * d, a.z * d); }
        public static Vector3 operator *(float d, Vector3 a) { return new Vector3(a.x * d, a.y * d, a.z * d); }
    }

    public struct Quaternion
    {
        public float x, y, z, w;
        public Quaternion(float x, float y, float z, float w) { this.x = x; this.y = y; this.z = z; this.w = w; }
        public static Quaternion identity { get { return new Quaternion(0f, 0f, 0f, 1f); } }

        static Quaternion Normalize(Quaternion q)
        {
            float n = Mathf.Sqrt(q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w);
            if (n < 1e-5f) return identity;
            return new Quaternion(q.x / n, q.y / n, q.z / n, q.w / n);
        }

        static Quaternion AxisAngle(Vector3 axis, float rad)
        {
            float len = axis.magnitude;
            if (len <= 1e-6f) return identity;
            float s = Mathf.Sin(rad * 0.5f) / len;
            return new Quaternion(axis.x * s, axis.y * s, axis.z * s, Mathf.Cos(rad * 0.5f));
        }

        static Quaternion FromTo(Vector3 from, Vector3 to)
        {
            float lf = from.magnitude, lt = to.magnitude;
            if (lf < 1e-6f || lt < 1e-6f) return identity;
            Vector3 f = from * (1f / lf), t = to * (1f / lt);
            float d = Vector3.Dot(f, t);
            if (d <= -1f + 1e-6f)
            {
                Vector3 ax = Vector3.Cross(new Vector3(1f, 0f, 0f), f);
                if (ax.magnitude < 1e-6f) ax = Vector3.Cross(new Vector3(0f, 1f, 0f), f);
                return AxisAngle(ax, Mathf.PI);
            }
            Vector3 c = Vector3.Cross(f, t);
            return Normalize(new Quaternion(c.x, c.y, c.z, 1f + d));
        }

        public static Quaternion Euler(float xDeg, float yDeg, float zDeg)
        {
            TestCounters.FromEulerCalls++;
            return FromEulerNoCount(xDeg, yDeg, zDeg);
        }

        public static Quaternion FromEulerNoCount(float xDeg, float yDeg, float zDeg)
        {
            return AxisAngle(new Vector3(0f, 1f, 0f), yDeg * Mathf.Deg2Rad) *
                   AxisAngle(new Vector3(1f, 0f, 0f), xDeg * Mathf.Deg2Rad) *
                   AxisAngle(new Vector3(0f, 0f, 1f), zDeg * Mathf.Deg2Rad);
        }

        public Vector3 eulerAngles
        {
            get
            {
                TestCounters.ToEulerCalls++;
                return ToEulerDegNoCount(this);
            }
        }

        public static Vector3 ToEulerDegNoCount(Quaternion qin)
        {
            Quaternion q = Normalize(qin);
            float m12 = 2f * (q.y * q.z - q.w * q.x);
            float m10 = 2f * (q.x * q.y + q.w * q.z);
            float m11 = 1f - 2f * (q.x * q.x + q.z * q.z);
            float sx = -m12;
            if (sx > 1f) sx = 1f;
            if (sx < -1f) sx = -1f;
            float cx = Mathf.Sqrt(m10 * m10 + m11 * m11);
            float rx = Mathf.Atan2(sx, cx);
            float ry, rz;
            if (cx > 1e-6f)
            {
                float m02 = 2f * (q.x * q.z + q.w * q.y);
                float m22 = 1f - 2f * (q.x * q.x + q.y * q.y);
                ry = Mathf.Atan2(m02, m22);
                rz = Mathf.Atan2(m10, m11);
            }
            else
            {
                float m20 = 2f * (q.x * q.z - q.w * q.y);
                float m00 = 1f - 2f * (q.y * q.y + q.z * q.z);
                ry = Mathf.Atan2(-m20, m00);
                rz = 0f;
            }
            Func<float, float> wrap = r => {
                float d = r * Mathf.Rad2Deg;
                d %= 360f;
                if (d < 0f) d += 360f;
                return d;
            };
            return new Vector3(wrap(rx), wrap(ry), wrap(rz));
        }

        public static Quaternion Inverse(Quaternion q)
        {
            TestCounters.InverseCalls++;
            return InverseNoCount(q);
        }

        public static Quaternion InverseNoCount(Quaternion q)
        {
            float n = q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w;
            if (n == 0f) return new Quaternion(0f, 0f, 0f, 0f);
            float s = 1f / n;
            return new Quaternion(-q.x * s, -q.y * s, -q.z * s, q.w * s);
        }

        public static Quaternion LookRotation(Vector3 forward, Vector3 up)
        {
            TestCounters.LookRotationCalls++;
            return LookRotationNoCount(forward, up);
        }

        public static Quaternion LookRotationNoCount(Vector3 forward, Vector3 up)
        {
            float lf = forward.magnitude;
            if (lf < 1e-6f) return identity;
            Vector3 z = new Vector3(forward.x / lf, forward.y / lf, forward.z / lf);
            Vector3 x = Vector3.Cross(up, z);
            float lx = x.magnitude;
            if (lx < 1e-6f) return FromTo(new Vector3(0f, 0f, 1f), z);
            x = new Vector3(x.x / lx, x.y / lx, x.z / lx);
            Vector3 y = Vector3.Cross(z, x);
            float tr = x.x + y.y + z.z;
            Quaternion q;
            if (tr > 0f)
            {
                float r = Mathf.Sqrt(tr + 1f), s = 0.5f / r;
                q = new Quaternion((y.z - z.y) * s, (z.x - x.z) * s, (x.y - y.x) * s, 0.5f * r);
            }
            else if (x.x >= y.y && x.x >= z.z)
            {
                float r = Mathf.Sqrt(x.x - y.y - z.z + 1f), s = 0.5f / r;
                q = new Quaternion(0.5f * r, (y.x + x.y) * s, (z.x + x.z) * s, (y.z - z.y) * s);
            }
            else if (y.y >= z.z)
            {
                float r = Mathf.Sqrt(y.y - z.z - x.x + 1f), s = 0.5f / r;
                q = new Quaternion((y.x + x.y) * s, 0.5f * r, (z.y + y.z) * s, (z.x - x.z) * s);
            }
            else
            {
                float r = Mathf.Sqrt(z.z - x.x - y.y + 1f), s = 0.5f / r;
                q = new Quaternion((z.x + x.z) * s, (z.y + y.z) * s, 0.5f * r, (x.y - y.x) * s);
            }
            return Normalize(q);
        }

        public static Quaternion operator *(Quaternion a, Quaternion b)
        {
            return new Quaternion(
                a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
                a.w * b.y + a.y * b.w + a.z * b.x - a.x * b.z,
                a.w * b.z + a.z * b.w + a.x * b.y - a.y * b.x,
                a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z);
        }

        public static Vector3 operator *(Quaternion q, Vector3 v)
        {
            float x2 = q.x * 2f, y2 = q.y * 2f, z2 = q.z * 2f;
            float xx = q.x * x2, yy = q.y * y2, zz = q.z * z2;
            float xy = q.x * y2, xz = q.x * z2, yz = q.y * z2;
            float wx = q.w * x2, wy = q.w * y2, wz = q.w * z2;
            return new Vector3(
                (1f - (yy + zz)) * v.x + (xy - wz) * v.y + (xz + wy) * v.z,
                (xy + wz) * v.x + (1f - (xx + zz)) * v.y + (yz - wx) * v.z,
                (xz - wy) * v.x + (yz + wx) * v.y + (1f - (xx + yy)) * v.z);
        }
    }

    public struct Matrix4x4
    {
        public float m00, m10, m20, m30;
        public float m01, m11, m21, m31;
        public float m02, m12, m22, m32;
        public float m03, m13, m23, m33;

        public static Matrix4x4 identity
        {
            get
            {
                var m = new Matrix4x4();
                m.m00 = m.m11 = m.m22 = m.m33 = 1f;
                return m;
            }
        }

        public float this[int row, int col]
        {
            get
            {
                switch (row * 4 + col)
                {
                    case 0: return m00; case 1: return m01; case 2: return m02; case 3: return m03;
                    case 4: return m10; case 5: return m11; case 6: return m12; case 7: return m13;
                    case 8: return m20; case 9: return m21; case 10: return m22; case 11: return m23;
                    case 12: return m30; case 13: return m31; case 14: return m32; case 15: return m33;
                    default: throw new IndexOutOfRangeException();
                }
            }
            set
            {
                switch (row * 4 + col)
                {
                    case 0: m00 = value; break; case 1: m01 = value; break; case 2: m02 = value; break; case 3: m03 = value; break;
                    case 4: m10 = value; break; case 5: m11 = value; break; case 6: m12 = value; break; case 7: m13 = value; break;
                    case 8: m20 = value; break; case 9: m21 = value; break; case 10: m22 = value; break; case 11: m23 = value; break;
                    case 12: m30 = value; break; case 13: m31 = value; break; case 14: m32 = value; break; case 15: m33 = value; break;
                    default: throw new IndexOutOfRangeException();
                }
            }
        }

        public static Matrix4x4 TRS(Vector3 t, Quaternion q, Vector3 s)
        {
            float x2 = q.x + q.x, y2 = q.y + q.y, z2 = q.z + q.z;
            float xx = q.x * x2, yy = q.y * y2, zz = q.z * z2;
            float xy = q.x * y2, xz = q.x * z2, yz = q.y * z2;
            float wx = q.w * x2, wy = q.w * y2, wz = q.w * z2;
            Matrix4x4 m;
            m.m00 = (1f - (yy + zz)) * s.x; m.m01 = (xy - wz) * s.y; m.m02 = (xz + wy) * s.z; m.m03 = t.x;
            m.m10 = (xy + wz) * s.x; m.m11 = (1f - (xx + zz)) * s.y; m.m12 = (yz - wx) * s.z; m.m13 = t.y;
            m.m20 = (xz - wy) * s.x; m.m21 = (yz + wx) * s.y; m.m22 = (1f - (xx + yy)) * s.z; m.m23 = t.z;
            m.m30 = 0f; m.m31 = 0f; m.m32 = 0f; m.m33 = 1f;
            return m;
        }

        public Vector3 MultiplyPoint3x4(Vector3 p)
        {
            return new Vector3(
                m00 * p.x + m01 * p.y + m02 * p.z + m03,
                m10 * p.x + m11 * p.y + m12 * p.z + m13,
                m20 * p.x + m21 * p.y + m22 * p.z + m23);
        }

        public static Matrix4x4 operator *(Matrix4x4 a, Matrix4x4 b)
        {
            Matrix4x4 r = new Matrix4x4();
            for (int row = 0; row < 4; row++)
                for (int col = 0; col < 4; col++)
                    r[row, col] = a[row, 0] * b[0, col] + a[row, 1] * b[1, col] +
                                  a[row, 2] * b[2, col] + a[row, 3] * b[3, col];
            return r;
        }

        static readonly double[,] s_InvBuf = new double[4, 8];

        public Matrix4x4 inverse
        {
            get
            {
                // General 4x4 Gauss-Jordan inverse using a static scratch buffer (zero alloc).
                double[,] a = s_InvBuf;
                for (int r = 0; r < 4; r++)
                {
                    for (int c = 0; c < 4; c++) { a[r, c] = this[r, c]; a[r, 4 + c] = 0.0; }
                    a[r, 4 + r] = 1.0;
                }
                for (int col = 0; col < 4; col++)
                {
                    int piv = col;
                    for (int r = col + 1; r < 4; r++)
                        if (Math.Abs(a[r, col]) > Math.Abs(a[piv, col])) piv = r;
                    if (Math.Abs(a[piv, col]) < 1e-12) return new Matrix4x4();
                    for (int c = 0; c < 8; c++) { double tmp = a[col, c]; a[col, c] = a[piv, c]; a[piv, c] = tmp; }
                    double div = a[col, col];
                    for (int c = 0; c < 8; c++) a[col, c] /= div;
                    for (int r = 0; r < 4; r++)
                    {
                        if (r == col) continue;
                        double f = a[r, col];
                        for (int c = 0; c < 8; c++) a[r, c] -= f * a[col, c];
                    }
                }
                Matrix4x4 o = new Matrix4x4();
                for (int r = 0; r < 4; r++)
                    for (int c = 0; c < 4; c++)
                        o[r, c] = (float)a[r, 4 + c];
                return o;
            }
        }

        public static bool operator ==(Matrix4x4 a, Matrix4x4 b)
        {
            for (int r = 0; r < 4; r++)
                for (int c = 0; c < 4; c++)
                    if (Mathf.Abs(a[r, c] - b[r, c]) > 1e-5f) return false;
            return true;
        }
        public static bool operator !=(Matrix4x4 a, Matrix4x4 b) { return !(a == b); }
        public override bool Equals(object o) { return o is Matrix4x4 && this == (Matrix4x4)o; }
        public override int GetHashCode() { return 0; }
    }

    public struct Bounds
    {
        public Vector3 center, extents;
        public Vector3 min { get { return center - extents; } }
        public Vector3 max { get { return center + extents; } }
    }

    public class Object
    {
        static int s_NextId = 1;
        readonly int m_Id;
        public string name = "";
        public bool _destroyed;

        public Object() { m_Id = s_NextId++; }
        public int GetInstanceID() { return m_Id; }
        public static void Destroy(Object obj) { if (obj != null) obj._destroyed = true; }

        public static bool operator ==(Object a, Object b)
        {
            bool an = object.ReferenceEquals(a, null) || a._destroyed;
            bool bn = object.ReferenceEquals(b, null) || b._destroyed;
            if (an && bn) return true;
            if (an || bn) return false;
            return object.ReferenceEquals(a, b);
        }
        public static bool operator !=(Object a, Object b) { return !(a == b); }
        public override bool Equals(object o) { return this == (o as Object); }
        public override int GetHashCode() { return m_Id; }
    }

    public class Texture : Object { }
    public class Material : Object { }

    public class Sprite : Object
    {
        public Texture texture;
    }

    public static class Shader
    {
        static readonly Dictionary<string, int> s_Ids = new Dictionary<string, int>();
        static int s_Next = 100;
        public static int PropertyToID(string name)
        {
            TestCounters.PropertyToIdCalls++;
            int id;
            if (!s_Ids.TryGetValue(name, out id)) { id = s_Next++; s_Ids[name] = id; }
            return id;
        }
    }

    public class MaterialPropertyBlock
    {
        public readonly Dictionary<int, Texture> textures = new Dictionary<int, Texture>();
        public readonly Dictionary<int, float> floats = new Dictionary<int, float>();

        public void Clear() { textures.Clear(); floats.Clear(); }
        public void SetTexture(int id, Texture t) { textures[id] = t; }
        public void SetTexture(string name, Texture t) { SetTexture(Shader.PropertyToID(name), t); }
        public void SetFloat(int id, float v) { floats[id] = v; }
        public void CopyFrom(MaterialPropertyBlock o)
        {
            Clear();
            if (o == null) return;
            foreach (var kv in o.textures) textures[kv.Key] = kv.Value;
            foreach (var kv in o.floats) floats[kv.Key] = kv.Value;
        }
    }

    public class Mesh : Object
    {
        Vector3[] m_Verts = new Vector3[0];
        public Vector3[] vertices
        {
            get { return m_Verts; }
            set
            {
                TestCounters.MeshVerticesSetCalls++;
                if (value == null) { m_Verts = new Vector3[0]; return; }
                if (m_Verts == null || m_Verts.Length != value.Length) m_Verts = new Vector3[value.Length];
                Array.Copy(value, m_Verts, value.Length);
            }
        }
        public Vector2[] uv;
        public Color32[] colors32;
        public int[] triangles;
        public void MarkDynamic() { }
        public void Clear() { m_Verts = new Vector3[0]; }
        public void RecalculateBounds() { TestCounters.MeshRecalculateBoundsCalls++; }
    }

    public class Component : Object
    {
        public GameObject gameObject;
        public Transform transform { get { return gameObject.transform; } }
        public T GetComponent<T>() where T : Component { return gameObject.GetComponent<T>(); }
    }

    public class Behaviour : Component { public bool enabled = true; }
    public class MonoBehaviour : Behaviour { }

    public class Transform : Component
    {
        Transform m_Parent;
        Vector3 m_LocalPos = Vector3.zero;
        Quaternion m_LocalRot = Quaternion.identity;
        Vector3 m_LocalScale = Vector3.one;

        public Transform parent
        {
            get { TestCounters.GetParentCalls++; return m_Parent; }
            set { m_Parent = value; }
        }
        public void SetParentNoCount(Transform p) { m_Parent = p; }
        public void SetParent(Transform p, bool worldPosStays) { m_Parent = p; }

        public Vector3 localPosition
        {
            get { return m_LocalPos; }
            set { TestCounters.SetLocalPosCalls++; m_LocalPos = value; }
        }
        public Quaternion localRotation
        {
            get { return m_LocalRot; }
            set
            {
                TestCounters.SetLocalRotCalls++;
                // Mirror Radical's Transform::set_local_rotation normalization.
                float n = Mathf.Sqrt(value.x * value.x + value.y * value.y + value.z * value.z + value.w * value.w);
                m_LocalRot = n > 1e-15f ? new Quaternion(value.x / n, value.y / n, value.z / n, value.w / n) : Quaternion.identity;
            }
        }
        public Vector3 localScale
        {
            get { TestCounters.GetLocalScaleCalls++; return m_LocalScale; }
            set { m_LocalScale = value; }
        }

        public void SetLocalNoCount(Vector3 p, Quaternion r, Vector3 s)
        {
            m_LocalPos = p;
            float n = Mathf.Sqrt(r.x * r.x + r.y * r.y + r.z * r.z + r.w * r.w);
            m_LocalRot = n > 1e-15f ? new Quaternion(r.x / n, r.y / n, r.z / n, r.w / n) : Quaternion.identity;
            m_LocalScale = s;
        }

        public void GetLocalPositionAndRotation(out Vector3 lp, out Quaternion lr)
        {
            TestCounters.GetLocalPosRotCalls++;
            lp = m_LocalPos;
            lr = m_LocalRot;
        }

        public Matrix4x4 ComputeLocalToWorldNoCount()
        {
            Matrix4x4 l = Matrix4x4.TRS(m_LocalPos, m_LocalRot, m_LocalScale);
            return m_Parent != null ? m_Parent.ComputeLocalToWorldNoCount() * l : l;
        }

        public Matrix4x4 localToWorldMatrix
        {
            get { TestCounters.LocalToWorldCalls++; return ComputeLocalToWorldNoCount(); }
        }

        public Matrix4x4 worldToLocalMatrix { get { return ComputeLocalToWorldNoCount().inverse; } }

        public Vector3 position
        {
            get { Matrix4x4 m = ComputeLocalToWorldNoCount(); return new Vector3(m.m03, m.m13, m.m23); }
        }

        public Quaternion rotation
        {
            get { return m_Parent != null ? m_Parent.rotation * m_LocalRot : m_LocalRot; }
        }

        public Vector3 up { get { return rotation * Vector3.up; } }
    }

    public class GameObject : Object
    {
        public Transform transform;
        public int layer;
        readonly List<Component> m_Comps = new List<Component>();

        public GameObject(string n = "")
        {
            name = n;
            transform = new Transform { gameObject = this, name = n };
            m_Comps.Add(transform);
        }

        public T AddComponent<T>() where T : Component, new()
        {
            var c = new T { gameObject = this, name = name };
            m_Comps.Add(c);
            return c;
        }

        public T GetComponent<T>() where T : Component
        {
            for (int i = 0; i < m_Comps.Count; i++)
                if (m_Comps[i] is T) return (T)m_Comps[i];
            return null;
        }
    }

    public class Renderer : Component
    {
        public bool enabled = true;
        public bool forceRenderingOff;
        public Material sharedMaterial;
        public int sortingLayerID;
        public int sortingOrder;
        public Bounds bounds;
        MaterialPropertyBlock m_OwnBlock;

        public bool HasPropertyBlock() { return m_OwnBlock != null && (m_OwnBlock.textures.Count > 0 || m_OwnBlock.floats.Count > 0); }
        public void GetPropertyBlock(MaterialPropertyBlock dst)
        {
            TestCounters.GetPropertyBlockCalls++;
            dst.CopyFrom(m_OwnBlock);
        }
        public void SetPropertyBlock(MaterialPropertyBlock src)
        {
            TestCounters.SetPropertyBlockCalls++;
            if (src == null) { m_OwnBlock = null; return; }
            if (m_OwnBlock == null) m_OwnBlock = new MaterialPropertyBlock();
            m_OwnBlock.CopyFrom(src);
        }
        public MaterialPropertyBlock DebugBlock { get { return m_OwnBlock; } }
    }

    public class SpriteRenderer : Renderer
    {
        public Sprite sprite;
        public Color32 color = new Color32(255, 255, 255, 255);
        public bool flipX;
        public bool flipY;
    }

    public class MeshFilter : Component { public Mesh sharedMesh; }
    public class MeshRenderer : Renderer { }

    public class Camera : Behaviour
    {
        public static Camera[] allCameras = new Camera[0];
        public int cullingMask = -1;
        public Vector3 WorldToViewportPoint(Vector3 p) { return new Vector3(0.5f, 0.5f, 1f); }
    }
}

namespace PinePie.ChainBones
{
    public class MoveToTarget
    {
        public bool enableMoving;
        public Transform Target;
    }

    public class ChainBones : MonoBehaviour
    {
        public Transform startBone;
        public Transform endBone;
        public List<Transform> Transforms = new List<Transform>();
        public MoveToTarget moveToTarget;
        public bool pinEndBone;
        public Transform pinTarget;
        public int pinIterations = 10;
    }
}

static class Driver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static void AssertNear(float a, float b, float eps, string msg)
    {
        if (Mathf.Abs(a - b) > eps)
            throw new Exception(msg + ": " + a + " vs " + b + " (diff " + Mathf.Abs(a - b) + " > " + eps + ")");
    }

    static void AssertVecNear(Vector3 a, Vector3 b, float eps, string msg)
    {
        float d = (a - b).magnitude;
        if (d > eps)
            throw new Exception(msg + ": (" + a.x + "," + a.y + "," + a.z + ") vs (" + b.x + "," + b.y + "," + b.z + "), dist=" + d);
    }

    static void AssertRotNear(Quaternion a, Quaternion b, float eps, string msg)
    {
        float dot = Mathf.Abs(a.x * b.x + a.y * b.y + a.z * b.z + a.w * b.w);
        if (1f - dot > eps)
            throw new Exception(msg + ": quat dot=" + dot);
    }

    // Exact 3D reference matching the original Unity ChainBones / VitaChainBones 3D math.
    static void ReferenceUpdateRig(ChainBones cb, List<Vector3> lastPos, List<Vector3> lastLocal,
                                   List<Quaternion> offsets, Vector3 pinnedPos)
    {
        int n = cb.Transforms.Count;
        Transform root = cb.Transforms[0].parent;
        Matrix4x4 rootWorld = root != null ? root.ComputeLocalToWorldNoCount() : Matrix4x4.identity;
        Quaternion rootRot = root != null ? root.rotation : Quaternion.identity;

        Vector3[] lp = new Vector3[n], ls = new Vector3[n], pos = new Vector3[n];
        Quaternion[] lr = new Quaternion[n];
        for (int i = 0; i < n; i++)
        {
            lp[i] = cb.Transforms[i].localPosition;
            lr[i] = cb.Transforms[i].localRotation;
            ls[i] = cb.Transforms[i].localScale;
        }

        Action<Vector3[], int> aim = (targets, keepLocals) => {
            Matrix4x4 pw = rootWorld;
            Quaternion pr = rootRot;
            for (int i = 0; i < n; i++)
            {
                if (i < n - 1)
                {
                    Quaternion w = pr * lr[i];
                    Vector3 fwd = targets[i + 1] - pw.MultiplyPoint3x4(lp[i]);
                    if (fwd.sqrMagnitude > 0.0001f)
                        w = Quaternion.LookRotationNoCount(fwd, w * Vector3.up) * offsets[i];
                    w = Quaternion.FromEulerNoCount(0f, 0f, Quaternion.ToEulerDegNoCount(w).z);
                    lr[i] = Quaternion.InverseNoCount(pr) * w;
                    if (i != 0 && i < keepLocals) lp[i] = lastLocal[i];
                }
                pw = pw * Matrix4x4.TRS(lp[i], lr[i], ls[i]);
                pr = pr * lr[i];
                pos[i] = new Vector3(pw.m03, pw.m13, pw.m23);
            }
        };

        aim(lastPos.ToArray(), lastLocal.Count);

        if (cb.pinEndBone)
        {
            Vector3[] p = (Vector3[])pos.Clone();
            float[] len = new float[n - 1];
            Vector3 target = cb.pinTarget != null ? cb.pinTarget.position : pinnedPos;
            Vector3 start = p[0];
            for (int j = 0; j < n - 1; j++) len[j] = Vector3.Distance(p[j], p[j + 1]);
            for (int k = 0; k < cb.pinIterations; k++)
            {
                p[n - 1] = target;
                for (int m = n - 2; m >= 0; m--)
                {
                    Vector3 d = p[m] - p[m + 1];
                    p[m] = p[m + 1] + (d.sqrMagnitude > 0.0001f ? d.normalized * len[m] : Vector3.right * len[m]);
                }
                p[0] = start;
                for (int l = 1; l < n; l++)
                {
                    Vector3 d = p[l] - p[l - 1];
                    p[l] = p[l - 1] + (d.sqrMagnitude > 0.0001f ? d.normalized * len[l - 1] : Vector3.right * len[l - 1]);
                }
            }
            aim(p, n);
        }

        for (int i = 0; i < n - 1; i++)
            cb.Transforms[i].SetLocalNoCount(lp[i], lr[i], ls[i]);
        lastPos.Clear(); lastPos.AddRange(pos);
        lastLocal.Clear(); lastLocal.AddRange(lp);
    }

    static List<Quaternion> ComputeOffsets(List<Transform> bones)
    {
        var offs = new List<Quaternion>();
        for (int i = 0; i < bones.Count - 1; i++)
        {
            Vector3 fwd = bones[i + 1].position - bones[i].position;
            Quaternion q = Quaternion.InverseNoCount(Quaternion.LookRotationNoCount(fwd, bones[i].up)) * bones[i].rotation;
            offs.Add(q);
        }
        return offs;
    }

    static void BuildChain(int n, Vector3 rootPos, Quaternion rootRot, Vector3 rootScale,
                           Vector3 boneStep, float initialDeg, Vector3 boneScale,
                           out GameObject rootGo, out ChainBones cb, out List<Vector3> lastPos,
                           out List<Vector3> lastLocal, out List<Quaternion> offsets)
    {
        rootGo = new GameObject("Root");
        rootGo.transform.SetLocalNoCount(rootPos, rootRot, rootScale);
        cb = rootGo.AddComponent<ChainBones>();
        cb.Transforms = new List<Transform>();
        Transform prev = rootGo.transform;
        for (int i = 0; i < n; i++)
        {
            var go = new GameObject("Bone_" + i);
            go.transform.SetParentNoCount(prev);
            go.transform.SetLocalNoCount(
                i == 0 ? Vector3.zero : boneStep,
                Quaternion.FromEulerNoCount(0f, 0f, i == 0 ? initialDeg : 0f),
                boneScale);
            cb.Transforms.Add(go.transform);
            prev = go.transform;
        }
        cb.startBone = cb.Transforms[0];
        cb.endBone = cb.Transforms[n - 1];
        offsets = ComputeOffsets(cb.Transforms);
        lastPos = new List<Vector3>();
        lastLocal = new List<Vector3>();
        for (int i = 0; i < n; i++)
        {
            lastPos.Add(cb.Transforms[i].position);
            lastLocal.Add(cb.Transforms[i].localPosition);
        }
    }

    static void TestChainParityCase(string label, int n, Vector3 rootPos, Quaternion rootRot, Vector3 rootScale,
                                    Vector3 boneStep, float initialDeg, Vector3 boneScale, bool pin,
                                    bool expectPlanar2D, Vector3 pinOffset, float moveAmpZ)
    {
        VitaChainBones.ResetForTests(1);
        GameObject rootA, rootB;
        ChainBones cbA, cbB;
        List<Vector3> lpA, llA, lpB, llB;
        List<Quaternion> offA, offB;
        BuildChain(n, rootPos, rootRot, rootScale, boneStep, initialDeg, boneScale,
                   out rootA, out cbA, out lpA, out llA, out offA);
        BuildChain(n, rootPos, rootRot, rootScale, boneStep, initialDeg, boneScale,
                   out rootB, out cbB, out lpB, out llB, out offB);

        cbA.pinEndBone = cbB.pinEndBone = pin;
        cbA.pinIterations = cbB.pinIterations = 10;
        Vector3 pinPos = lpA[n - 1] + pinOffset;

        TestCounters.Reset();
        for (int f = 0; f < 20; f++)
        {
            Time.frameCount++;
            float ang = f * 0.35f;
            Vector3 delta = new Vector3(Mathf.Sin(ang) * 2.5f, Mathf.Cos(ang * 0.7f) * 2.0f, moveAmpZ * Mathf.Sin(ang));
            Quaternion newRot = rootRot * Quaternion.FromEulerNoCount(0f, 0f, Mathf.Sin(ang * 0.5f) * 45f);
            rootA.transform.SetLocalNoCount(rootPos + delta, newRot, rootScale);
            rootB.transform.SetLocalNoCount(rootPos + delta, newRot, rootScale);

            Vector3 framePin = pinPos + new Vector3(Mathf.Cos(ang) * 1.2f, Mathf.Sin(ang * 1.3f) * 1.1f, moveAmpZ);

            bool ok = VitaChainBones.TryUpdate(cbA, lpA, llA, offA, true, framePin);
            Assert(ok, label + ": TryUpdate returned false");
            ReferenceUpdateRig(cbB, lpB, llB, offB, framePin);

            for (int i = 0; i < n; i++)
            {
                AssertVecNear(lpA[i], lpB[i], 2e-3f, label + " f=" + f + " pos[" + i + "]");
                AssertRotNear(cbA.Transforms[i].localRotation, cbB.Transforms[i].localRotation, 2e-4f,
                              label + " f=" + f + " rot[" + i + "]");
            }
        }

        if (expectPlanar2D)
        {
            Assert(TestCounters.LookRotationCalls == 0, label + ": expected 0 LookRotation calls, got " + TestCounters.LookRotationCalls);
            Assert(TestCounters.ToEulerCalls == 0, label + ": expected 0 ToEuler calls, got " + TestCounters.ToEulerCalls);
            Assert(TestCounters.FromEulerCalls == 0, label + ": expected 0 FromEuler calls, got " + TestCounters.FromEulerCalls);
            Assert(TestCounters.InverseCalls == 0, label + ": expected 0 Inverse calls, got " + TestCounters.InverseCalls);
        }
        else
        {
            Assert(TestCounters.LookRotationCalls > 0, label + ": expected 3D fallback LookRotation calls");
        }
        Console.WriteLine("  OK " + label);
    }

    static void TestChainTopologyAndSleep()
    {
        VitaChainBones.ResetForTests(1);
        GameObject rootGo;
        ChainBones cb;
        List<Vector3> lp, ll;
        List<Quaternion> off;
        BuildChain(89, Vector3.zero, Quaternion.identity, Vector3.one,
                   new Vector3(0.18f, 0f, 0f), 0f, Vector3.one,
                   out rootGo, out cb, out lp, out ll, out off);
        cb.pinEndBone = true;
        Vector3 pinPos = lp[88];

        // Warm-up frame builds topology cache.
        Time.frameCount++;
        Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "89-bone warmup failed");

        // Steady-state frame: full parent verification (89 GetParent calls), 0 Quaternion icalls, 0 writes on settled chain.
        TestCounters.Reset();
        Time.frameCount++;
        Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "89-bone steady failed");
        Assert(TestCounters.GetParentCalls == 89, "expected 89 GetParent calls on 89-bone chain, got " + TestCounters.GetParentCalls);
        Assert(TestCounters.LookRotationCalls == 0, "expected 0 LookRotation calls");
        Assert(TestCounters.SetLocalRotCalls == 0, "settled chain must write 0 localRotations, got " + TestCounters.SetLocalRotCalls);
        Assert(TestCounters.SetLocalPosCalls == 0, "settled chain must write 0 localPositions, got " + TestCounters.SetLocalPosCalls);

        // Regression #2 (Astra): reparenting interior bone 43 on an 89-bone chain directly to root with unchanged
        // locals must be detected on the VERY NEXT frame (zero rolling gap!).
        cb.Transforms[43].SetParentNoCount(rootGo.transform);
        Time.frameCount++;
        Assert(!VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "reparented bone 43 on 89-bone chain must skip on the very next frame");

        // Regression #3 (Astra): near-parallel LookRotation threshold on 2-bone unit-X chain with
        // rootRot=(0, 0, 0.70710677, 0.70710677) and target=(-1, 1.03e-6, 0) must not flip 180 deg!
        {
            VitaChainBones.ResetForTests(1);
            Quaternion r90 = new Quaternion(0f, 0f, 0.70710677f, 0.70710677f);
            GameObject rA, rB;
            ChainBones cA, cB;
            List<Vector3> pA, lA, pB, lB;
            List<Quaternion> oA, oB;
            BuildChain(2, Vector3.zero, r90, Vector3.one, new Vector3(1f, 0f, 0f), 0f, Vector3.one,
                       out rA, out cA, out pA, out lA, out oA);
            BuildChain(2, Vector3.zero, r90, Vector3.one, new Vector3(1f, 0f, 0f), 0f, Vector3.one,
                       out rB, out cB, out pB, out lB, out oB);
            pA[1] = pB[1] = new Vector3(-1f, 1.03e-6f, 0f);
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cA, pA, lA, oA, true, Vector3.zero), "near-parallel TryUpdate");
            ReferenceUpdateRig(cB, pB, lB, oB, Vector3.zero);
            AssertVecNear(pA[1], pB[1], 1e-5f, "near-parallel endpoint must match reference (no 180 flip)");
            AssertRotNear(cA.Transforms[0].localRotation, cB.Transforms[0].localRotation, 1e-5f, "near-parallel rot");
        }

        Console.WriteLine("  OK full topology verification, settled write elision, reparent-43, and near-parallel parity");
    }

    static string FormatFloats(float[] a)
    {
        var parts = new string[a.Length];
        for (int i = 0; i < a.Length; i++) parts[i] = a[i].ToString("R", CultureInfo.InvariantCulture);
        return string.Join(",", parts);
    }

    static string FormatInts(int[] a)
    {
        var parts = new string[a.Length];
        for (int i = 0; i < a.Length; i++) parts[i] = a[i].ToString(CultureInfo.InvariantCulture);
        return string.Join(",", parts);
    }

    static void WriteTestSkinsTsv(string dir)
    {
        Directory.CreateDirectory(dir);
        var lines = new List<string>();

        // 1. Planar 2D 4-bone sprite with 1-weight unit, 1-weight non-unit, 2-weight, 3-weight, 4-weight, and 0-weight verts.
        {
            int nb = 4, nv = 6;
            float[] pos = {
                0.1f, 0.2f, 0f,
                1.0f, -0.3f, 0f,
                1.5f, 0.4f, 0f,
                2.2f, -0.1f, 0f,
                2.8f, 0.5f, 0f,
                0.5f, 0.5f, 0f,
            };
            float[] uvs = { 0f,0f, 1f,0f, 0f,1f, 1f,1f, 0.5f,0.5f, 0.2f,0.2f };
            int[] tris = { 0,1,2, 2,1,3, 2,3,4, 0,2,5 };
            float[] bp = new float[nb * 16];
            for (int b = 0; b < nb; b++)
            {
                Matrix4x4 m = Matrix4x4.TRS(new Vector3(-b * 1.0f, 0f, 0f), Quaternion.identity, Vector3.one);
                for (int r = 0; r < 4; r++)
                    for (int c = 0; c < 4; c++)
                        bp[b * 16 + r * 4 + c] = m[r, c];
            }
            float[] w = {
                1f, 0f, 0f, 0f,             // 1-weight unit
                0.8f, 0f, 0f, 0f,           // 1-weight non-unit
                0.6f, 0.4f, 0f, 0f,         // 2-weight
                0.5f, 0.3f, 0.2f, 0f,       // 3-weight
                0.25f, 0.25f, 0.25f, 0.25f, // 4-weight
                0f, 0f, 0f, 0f,             // 0-weight
            };
            int[] bi = {
                0, 0, 0, 0,
                1, 0, 0, 0,
                1, 2, 0, 0,
                0, 1, 2, 0,
                0, 1, 2, 3,
                0, 0, 0, 0,
            };
            lines.Add(string.Join("\t", "sprite", "MultiWeight2D", nv.ToString(), nb.ToString(),
                FormatFloats(pos), FormatFloats(uvs), FormatInts(tris), FormatFloats(bp), FormatFloats(w), FormatInts(bi)));
        }

        // 2. Non-planar 3D sprite (non-zero z and 3D bindpose).
        {
            int nb = 2, nv = 3;
            float[] pos = { 0f, 0f, 0.5f, 1f, 0.2f, -0.3f, 2f, -0.4f, 0.25f };
            float[] uvs = { 0f,0f, 1f,0f, 0.5f,1f };
            int[] tris = { 0,1,2 };
            float[] bp = new float[nb * 16];
            for (int b = 0; b < nb; b++)
            {
                Matrix4x4 m = Matrix4x4.TRS(new Vector3(-b, 0f, 0.1f * b), Quaternion.FromEulerNoCount(15f * b, 0f, 0f), Vector3.one);
                for (int r = 0; r < 4; r++)
                    for (int c = 0; c < 4; c++)
                        bp[b * 16 + r * 4 + c] = m[r, c];
            }
            float[] w = { 1f,0f,0f,0f, 0.5f,0.5f,0f,0f, 0f,1f,0f,0f };
            int[] bi = { 0,0,0,0, 0,1,0,0, 0,1,0,0 };
            lines.Add(string.Join("\t", "sprite", "NonPlanar3D", nv.ToString(), nb.ToString(),
                FormatFloats(pos), FormatFloats(uvs), FormatInts(tris), FormatFloats(bp), FormatFloats(w), FormatInts(bi)));
        }

        // 3. 89-bone, 202-vertex WhiteLine-shaped planar 2D sprite (152 1-weight unit + 50 2-weight).
        {
            int nb = 89, nv = 202;
            float[] pos = new float[nv * 3];
            float[] uvs = new float[nv * 2];
            int[] tris = new int[(nv - 2) * 3];
            float[] bp = new float[nb * 16];
            float[] w = new float[nv * 4];
            int[] bi = new int[nv * 4];
            for (int b = 0; b < nb; b++)
            {
                Matrix4x4 m = Matrix4x4.TRS(new Vector3(-b * 0.18f, 0f, 0f), Quaternion.identity, Vector3.one);
                for (int r = 0; r < 4; r++)
                    for (int c = 0; c < 4; c++)
                        bp[b * 16 + r * 4 + c] = m[r, c];
            }
            for (int i = 0; i < nv; i++)
            {
                float x = (i / 2) * 0.16f;
                float y = (i % 2 == 0) ? -0.04f : 0.04f;
                pos[3 * i] = x; pos[3 * i + 1] = y; pos[3 * i + 2] = 0f;
                uvs[2 * i] = x / 16f; uvs[2 * i + 1] = (i % 2 == 0) ? 0f : 1f;
                int b0 = Math.Min(nb - 1, (int)(x / 0.18f));
                if (i < 152)
                {
                    w[4 * i] = 1f; bi[4 * i] = b0;
                }
                else
                {
                    int b1 = Math.Min(nb - 1, b0 + 1);
                    w[4 * i] = 0.65f; w[4 * i + 1] = 0.35f;
                    bi[4 * i] = b0; bi[4 * i + 1] = b1;
                }
            }
            for (int i = 0; i < nv - 2; i++) { tris[3 * i] = i; tris[3 * i + 1] = i + 1; tris[3 * i + 2] = i + 2; }
            lines.Add(string.Join("\t", "sprite", "WhiteLine89", nv.ToString(), nb.ToString(),
                FormatFloats(pos), FormatFloats(uvs), FormatInts(tris), FormatFloats(bp), FormatFloats(w), FormatInts(bi)));
        }

        File.WriteAllText(Path.Combine(dir, "skins.tsv"), string.Join("\n", lines.ToArray()) + "\n");
    }

    static Vector3[] ReferenceSkin(Transform skinTransform, Transform[] bones, Matrix4x4[] bindPoses,
                                   Vector3[] rest, float[] weights, int[] indices)
    {
        Matrix4x4 toLocal = skinTransform.ComputeLocalToWorldNoCount().inverse;
        Matrix4x4[] pose = new Matrix4x4[bones.Length];
        for (int b = 0; b < bones.Length; b++)
            pose[b] = toLocal * bones[b].ComputeLocalToWorldNoCount() * bindPoses[b];
        Vector3[] outV = new Vector3[rest.Length];
        for (int i = 0; i < rest.Length; i++)
        {
            Vector3 sum = Vector3.zero;
            for (int j = 0; j < 4; j++)
            {
                float w = weights[i * 4 + j];
                if (w > 0f) sum += pose[indices[i * 4 + j]].MultiplyPoint3x4(rest[i]) * w;
            }
            outV[i] = sum;
        }
        return outV;
    }

    static void InvokePrivate(object obj, string name)
    {
        MethodInfo m = obj.GetType().GetMethod(name, BindingFlags.Instance | BindingFlags.NonPublic);
        if (m == null) throw new Exception("Missing method " + name);
        m.Invoke(obj, null);
    }

    static T GetField<T>(object obj, string name)
    {
        FieldInfo f = obj.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic);
        if (f == null) throw new Exception("Missing field " + name);
        return (T)f.GetValue(obj);
    }

    static void TestSpriteSkinFullSuite(string skinsDir)
    {
        Environment.SetEnvironmentVariable("RUBINITE_SPRITESKIN", skinsDir);
        Type skinType = typeof(SpriteSkin).GetNestedType("Skin", BindingFlags.NonPublic);
        skinType.GetMethod("ResetForTests", BindingFlags.Static | BindingFlags.Public).Invoke(null, null);

        // --- A. Multi-weight 2D parity (including flipped/rotated root + Animator without ChainBones) ---
        {
            VitaChainBones.ResetForTests(1);
            var rootGo = new GameObject("SkinRoot");
            rootGo.transform.SetLocalNoCount(new Vector3(3f, -2f, -4.5f), Quaternion.FromEulerNoCount(0f, 0f, 35f), new Vector3(-1.5f, 0.8f, 1f));
            var layerGo = new GameObject("Layer1");
            layerGo.transform.SetParentNoCount(rootGo.transform);
            layerGo.transform.SetLocalNoCount(new Vector3(0.25f, -0.1f, 0f), Quaternion.FromEulerNoCount(0f, 0f, -15f), Vector3.one);

            var sr = layerGo.AddComponent<SpriteRenderer>();
            var tex1 = new Texture { name = "Tex1" };
            var mat1 = new Material { name = "Mat1" };
            sr.sprite = new Sprite { name = "MultiWeight2D", texture = tex1 };
            sr.sharedMaterial = mat1;
            sr.sortingLayerID = 7;
            sr.sortingOrder = 42;

            Transform[] bones = new Transform[4];
            Transform prev = rootGo.transform;
            for (int b = 0; b < 4; b++)
            {
                var bg = new GameObject("B" + b);
                bg.transform.SetParentNoCount(prev);
                bg.transform.SetLocalNoCount(new Vector3(b == 0 ? 0f : 1f, 0f, 0f), Quaternion.FromEulerNoCount(0f, 0f, 12f * (b + 1)), Vector3.one);
                bones[b] = bg.transform;
                prev = bg.transform;
            }

            var ss = layerGo.AddComponent<SpriteSkin>();
            ss.boneTransforms = bones;
            InvokePrivate(ss, "OnEnable");
            TestCounters.Reset();
            Time.frameCount++;
            InvokePrivate(ss, "LateUpdate");

            Mesh mesh = GetField<Mesh>(ss, "m_Mesh");
            object skinObj = GetField<object>(ss, "m_Skin");
            Vector3[] rest = (Vector3[])skinType.GetField("positions").GetValue(skinObj);
            Matrix4x4[] bp = (Matrix4x4[])skinType.GetField("bindPoses").GetValue(skinObj);
            float[] wt = (float[])skinType.GetField("weights").GetValue(skinObj);
            int[] bi = (int[])skinType.GetField("boneIndices").GetValue(skinObj);

            Vector3[] expected = ReferenceSkin(layerGo.transform, bones, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 1e-4f, "MultiWeight2D v" + i);
            Assert(TestCounters.MeshRecalculateBoundsCalls == 0, "must never call redundant RecalculateBounds");
            Assert(TestCounters.PropertyToIdCalls == 1, "PropertyToID must be called once, got " + TestCounters.PropertyToIdCalls);
            Assert(TestCounters.GetPropertyBlockCalls == 1 && TestCounters.SetPropertyBlockCalls == 1, "initial Mirror MPB sync");

            // Frame 2 with no bone changes: sleep-on-static-bones + Mirror MPB gated!
            TestCounters.Reset();
            Time.frameCount++;
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.MeshVerticesSetCalls == 0, "static bones must upload 0 vertices");
            Assert(TestCounters.PropertyToIdCalls == 0, "PropertyToID must remain cached");
            Assert(TestCounters.GetPropertyBlockCalls == 0 && TestCounters.SetPropertyBlockCalls == 0, "unchanged Mirror must skip MPB");

            // Set an override MPB on SpriteRenderer -> Mirror must propagate; then clear -> resets once then sleeps!
            var ov = new MaterialPropertyBlock();
            ov.SetFloat(1, 0.5f);
            sr.SetPropertyBlock(ov);
            TestCounters.Reset();
            Time.frameCount++;
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.GetPropertyBlockCalls == 1 && TestCounters.SetPropertyBlockCalls == 1, "override MPB must sync");
            MeshRenderer mr = GetField<MeshRenderer>(ss, "m_MeshRenderer");
            Assert(mr.DebugBlock != null && mr.DebugBlock.floats.ContainsKey(1), "override float propagated");

            sr.SetPropertyBlock(null);
            TestCounters.Reset();
            Time.frameCount++;
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.SetPropertyBlockCalls == 1, "clearing MPB must sync once");
            TestCounters.Reset();
            Time.frameCount++;
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.GetPropertyBlockCalls == 0 && TestCounters.SetPropertyBlockCalls == 0, "cleared MPB must sleep again");

            // Regression #5 (Astra): clearing destination MeshRenderer's PropertyBlock externally while source
            // SpriteRenderer is unchanged must be detected and _MainTex immediately restored!
            mr.SetPropertyBlock(null);
            Assert(!mr.HasPropertyBlock(), "destination block cleared");
            TestCounters.Reset();
            Time.frameCount++;
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.SetPropertyBlockCalls == 1, "cleared dst block must re-apply _MainTex");
            Assert(mr.HasPropertyBlock() && mr.DebugBlock.textures.ContainsValue(tex1), "dst _MainTex restored");

            // Non-planar bone forces 3D fallback cleanly and matches reference!
            bones[2].SetLocalNoCount(new Vector3(1f, 0f, 0.75f), Quaternion.FromEulerNoCount(25f, -15f, 40f), Vector3.one);
            Time.frameCount++;
            InvokePrivate(ss, "LateUpdate");
            expected = ReferenceSkin(layerGo.transform, bones, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 1e-4f, "NonPlanar bone 3D fallback v" + i);

            // Destroyed bone cleanly unbinds without throwing!
            UnityEngine.Object.Destroy(bones[1]);
            Time.frameCount++;
            InvokePrivate(ss, "LateUpdate");
            Assert(!mr.enabled && !sr.forceRenderingOff, "destroyed bone must cleanly Unbind");

            Console.WriteLine("  OK SpriteSkin multi-weight 2D, sleep, MPB gating, 3D fallback, destroyed bone");
        }

        // --- B. Non-planar 3D sprite bindpose parity ---
        {
            VitaChainBones.ResetForTests(1);
            var go = new GameObject("Skin3D");
            var sr = go.AddComponent<SpriteRenderer>();
            sr.sprite = new Sprite { name = "NonPlanar3D", texture = new Texture() };
            Transform[] bones = new Transform[2];
            bones[0] = new GameObject("B0").transform;
            bones[1] = new GameObject("B1").transform;
            bones[1].SetParentNoCount(bones[0]);
            bones[0].SetLocalNoCount(new Vector3(0.5f, 0.2f, 0.1f), Quaternion.FromEulerNoCount(10f, 20f, 30f), Vector3.one);
            bones[1].SetLocalNoCount(new Vector3(1f, 0f, 0f), Quaternion.FromEulerNoCount(-5f, 15f, 20f), Vector3.one);

            var ss = go.AddComponent<SpriteSkin>();
            ss.boneTransforms = bones;
            InvokePrivate(ss, "OnEnable");
            Time.frameCount++;
            InvokePrivate(ss, "LateUpdate");

            Mesh mesh = GetField<Mesh>(ss, "m_Mesh");
            object skinObj = GetField<object>(ss, "m_Skin");
            Vector3[] rest = (Vector3[])skinType.GetField("positions").GetValue(skinObj);
            Matrix4x4[] bp = (Matrix4x4[])skinType.GetField("bindPoses").GetValue(skinObj);
            float[] wt = (float[])skinType.GetField("weights").GetValue(skinObj);
            int[] bi = (int[])skinType.GetField("boneIndices").GetValue(skinObj);
            Vector3[] expected = ReferenceSkin(go.transform, bones, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 1e-4f, "NonPlanar3D v" + i);
            Console.WriteLine("  OK SpriteSkin NonPlanar3D bindpose fallback");
        }

        // --- C. Full 89-bone, 202-vertex VitaChainBones <-> SpriteSkin handoff, root move, Animator override, zero-alloc ---
        {
            VitaChainBones.ResetForTests(1);
            GameObject rootGo;
            ChainBones cb;
            List<Vector3> lp, ll;
            List<Quaternion> off;
            BuildChain(89, new Vector3(1f, 2f, -3f), Quaternion.FromEulerNoCount(0f, 0f, 10f), Vector3.one,
                       new Vector3(0.18f, 0f, 0f), 0f, Vector3.one,
                       out rootGo, out cb, out lp, out ll, out off);
            cb.pinEndBone = true;
            Vector3 pinPos = lp[88];

            var layerGo = new GameObject("Layer1");
            layerGo.transform.SetParentNoCount(rootGo.transform);
            layerGo.transform.SetLocalNoCount(Vector3.zero, Quaternion.identity, Vector3.one);
            var sr = layerGo.AddComponent<SpriteRenderer>();
            sr.sprite = new Sprite { name = "WhiteLine89", texture = new Texture { name = "WL" } };
            sr.sharedMaterial = new Material();
            var ss = layerGo.AddComponent<SpriteSkin>();
            // Permute m_BoneTransforms exactly like QueenLevel's WhiteLine ([0..27, 29..88, 28]) to test boneMap handoff!
            Transform[] permBones = new Transform[89];
            for (int i = 0; i < 28; i++) permBones[i] = cb.Transforms[i];
            for (int i = 28; i < 88; i++) permBones[i] = cb.Transforms[i + 1];
            permBones[88] = cb.Transforms[28];
            ss.boneTransforms = permBones;
            InvokePrivate(ss, "OnEnable");

            // Warm-up frame.
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "WL89 warmup");
            InvokePrivate(ss, "LateUpdate");

            Mesh mesh = GetField<Mesh>(ss, "m_Mesh");
            object skinObj = GetField<object>(ss, "m_Skin");
            Vector3[] rest = (Vector3[])skinType.GetField("positions").GetValue(skinObj);
            Matrix4x4[] bp = (Matrix4x4[])skinType.GetField("bindPoses").GetValue(skinObj);
            float[] wt = (float[])skinType.GetField("weights").GetValue(skinObj);
            int[] bi = (int[])skinType.GetField("boneIndices").GetValue(skinObj);

            // Moving frame: ChainBones updates, then SpriteSkin uses handoff (full 89-bone verification, 0 bone localToWorld walks!).
            Time.frameCount++;
            rootGo.transform.SetLocalNoCount(new Vector3(1.8f, 2.3f, -3f), Quaternion.FromEulerNoCount(0f, 0f, 22f), Vector3.one);
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos + new Vector3(0.5f, -0.4f, 0f)), "WL89 move");
            TestCounters.Reset();
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.GetLocalPosRotCalls == 89, "handoff full verification checks all 89 bones, got " + TestCounters.GetLocalPosRotCalls);
            Assert(TestCounters.GetLocalScaleCalls == 89, "handoff full verification checks all 89 scales, got " + TestCounters.GetLocalScaleCalls);
            Assert(TestCounters.LocalToWorldCalls == 1, "handoff must do only 1 root localToWorld check (0 bone walks), got " + TestCounters.LocalToWorldCalls);
            Assert(TestCounters.GetParentCalls == 89, "handoff full verification checks all 89 parents, got " + TestCounters.GetParentCalls);
            Vector3[] expected = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 2e-4f, "WL89 handoff v" + i);

            // Root moved/rotated/scaled BETWEEN Update and LateUpdate (Animator moving WhiteLine)!
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos + new Vector3(0.5f, -0.4f, 0f)), "WL89 pre-anim");
            rootGo.transform.SetLocalNoCount(new Vector3(-4.2f, 5.1f, -3f), Quaternion.FromEulerNoCount(0f, 0f, -65f), new Vector3(-1f, 1.25f, 1f));
            TestCounters.Reset();
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.LocalToWorldCalls == 1, "root-moved handoff still 1 root localToWorld call, got " + TestCounters.LocalToWorldCalls);
            expected = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 2e-4f, "WL89 root-moved handoff v" + i);

            // Regression #1a (Astra): Animator rotates interior bone 43 (NOT 0/mid/last) by 55 deg between Update and LateUpdate!
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "WL89 pre-rot43");
            cb.Transforms[43].SetLocalNoCount(cb.Transforms[43].localPosition, Quaternion.FromEulerNoCount(0f, 0f, 55f), Vector3.one);
            TestCounters.Reset();
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.LocalToWorldCalls >= 2, "mutated interior bone 43 must reject handoff and walk bones");
            expected = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 2e-4f, "WL89 rot43 fallback v" + i);

            // Regression #1b (Astra): Script scales bone 44 to (2, 1, 1) between Update and LateUpdate!
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "WL89 pre-scale44");
            cb.Transforms[44].SetLocalNoCount(cb.Transforms[44].localPosition, cb.Transforms[44].localRotation, new Vector3(2f, 1f, 1f));
            TestCounters.Reset();
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.LocalToWorldCalls >= 2, "scaled bone 44 must reject handoff and walk bones");
            expected = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 2e-4f, "WL89 scale44 fallback v" + i);
            cb.Transforms[44].SetLocalNoCount(cb.Transforms[44].localPosition, cb.Transforms[44].localRotation, Vector3.one);

            // Regression #1c (Astra): Tiny single/accumulated mutations between Update and LateUpdate must reject handoff!
            // (i) Bone 43 rotated by just 0.1 deg.
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "WL89 pre-rot0.1");
            Quaternion orig43 = cb.Transforms[43].localRotation;
            cb.Transforms[43].SetLocalNoCount(cb.Transforms[43].localPosition, orig43 * Quaternion.FromEulerNoCount(0f, 0f, 0.1f), Vector3.one);
            TestCounters.Reset();
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.LocalToWorldCalls >= 2, "0.1 deg rotation on bone 43 must reject handoff");
            expected = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 2e-4f, "WL89 rot0.1-bone43 v" + i);
            cb.Transforms[43].SetLocalNoCount(cb.Transforms[43].localPosition, orig43, Vector3.one);

            // (ii) Accumulated 0.1 deg rotation across bones 43..82.
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "WL89 pre-rot0.1-accum");
            for (int b = 43; b <= 82; b++)
                cb.Transforms[b].SetLocalNoCount(cb.Transforms[b].localPosition,
                    cb.Transforms[b].localRotation * Quaternion.FromEulerNoCount(0f, 0f, 0.1f), Vector3.one);
            TestCounters.Reset();
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.LocalToWorldCalls >= 2, "accumulated 0.1 deg rotations on bones 43..82 must reject handoff");
            expected = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 2e-4f, "WL89 rot0.1-accum v" + i);

            // (iii) Accumulated 1.000009 X-scale across bones 1..87.
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "WL89 pre-scale-accum");
            for (int b = 1; b <= 87; b++)
                cb.Transforms[b].SetLocalNoCount(cb.Transforms[b].localPosition, cb.Transforms[b].localRotation, new Vector3(1.000009f, 1f, 1f));
            TestCounters.Reset();
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.LocalToWorldCalls >= 2, "1.000009 X-scale across bones 1..87 must reject handoff");
            expected = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 2e-4f, "WL89 scale-accum v" + i);
            for (int b = 1; b <= 87; b++)
                cb.Transforms[b].SetLocalNoCount(cb.Transforms[b].localPosition, cb.Transforms[b].localRotation, Vector3.one);

            // Confirm untouched bones still hit the handoff fast path (1 root localToWorld call, 0 bone walks).
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos), "WL89 untouched-check");
            TestCounters.Reset();
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.LocalToWorldCalls == 1, "untouched bones must still hit handoff, got " + TestCounters.LocalToWorldCalls);

            // Regression #4 (Astra): In-place permutation swap of boneTransforms[1] <-> [20] on a stationary sleeping chain!
            // Reset chain to a stationary pose so SpriteSkin enters O(1) handoff sleep.
            rootGo.transform.SetLocalNoCount(Vector3.zero, Quaternion.identity, Vector3.one);
            for (int i = 0; i < 89; i++)
                cb.Transforms[i].SetLocalNoCount(i == 0 ? Vector3.zero : new Vector3(0.18f, 0f, 0f), Quaternion.identity, Vector3.one);
            for (int i = 0; i < 89; i++) { lp[i] = cb.Transforms[i].position; ll[i] = cb.Transforms[i].localPosition; }
            Vector3 restPin = cb.Transforms[88].position;
            for (int f = 0; f < 3; f++) { Time.frameCount++; VitaChainBones.TryUpdate(cb, lp, ll, off, true, restPin); InvokePrivate(ss, "LateUpdate"); }
            // Verify it's actually sleeping (0 uploads).
            TestCounters.Reset();
            Time.frameCount++;
            VitaChainBones.TryUpdate(cb, lp, ll, off, true, restPin);
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.MeshVerticesSetCalls == 0, "chain must be sleeping before permutation swap test");
            // Swap entries 1 and 20 in place (without calling boneTransforms setter!).
            Transform tmpSwap = ss.boneTransforms[1];
            ss.boneTransforms[1] = ss.boneTransforms[20];
            ss.boneTransforms[20] = tmpSwap;
            TestCounters.Reset();
            Time.frameCount++;
            VitaChainBones.TryUpdate(cb, lp, ll, off, true, restPin);
            InvokePrivate(ss, "LateUpdate");
            Assert(TestCounters.MeshVerticesSetCalls == 1, "in-place boneTransforms permutation swap must wake from sleep and re-skin");
            expected = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 2e-4f, "WL89 perm-swap v" + i);
            // Restore permutation for zero-alloc check.
            ss.boneTransforms[20] = ss.boneTransforms[1];
            ss.boneTransforms[1] = tmpSwap;

            // Regression #2b (Astra): Reparent bone 43 directly to root between Update and LateUpdate -> immediate detection!
            Time.frameCount++;
            Assert(VitaChainBones.TryUpdate(cb, lp, ll, off, true, restPin), "WL89 pre-reparent43");
            cb.Transforms[43].SetParentNoCount(rootGo.transform);
            InvokePrivate(ss, "LateUpdate");
            expected = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
            for (int i = 0; i < rest.Length; i++)
                AssertVecNear(mesh.vertices[i], expected[i], 2e-4f, "WL89 reparent43 fallback v" + i);
            cb.Transforms[43].SetParentNoCount(cb.Transforms[42]);

            // Zero-allocation hot path check (20 actively moving frames, 89 bones, 202 verts, full ChainBones + SpriteSkin).
            Action lateUpdate = (Action)Delegate.CreateDelegate(
                typeof(Action), ss, typeof(SpriteSkin).GetMethod("LateUpdate", BindingFlags.Instance | BindingFlags.NonPublic));
            // Warm up delegate & buffers.
            Time.frameCount++;
            VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos);
            lateUpdate();
            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();
            long sm0 = GC.GetTotalMemory(false);
            for (int f = 0; f < 20; f++)
            {
                Time.frameCount++;
                rootGo.transform.SetLocalNoCount(new Vector3(Mathf.Sin(f * 0.2f), 2f, -3f), Quaternion.identity, Vector3.one);
                VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos);
                lateUpdate();
            }
            long sm1 = GC.GetTotalMemory(false);
            Assert(sm1 == sm0, "VitaChainBones+SpriteSkin moving hot path allocated " + (sm1 - sm0) + " bytes over 20 frames");

            // Regression #3: SpriteRenderer.flipX / flipY negates deformed vertex X/Y and swaps triangle winding iff flipX != flipY,
            // waking immediately from O(1) handoff sleep, 2D walk sleep, and 3D fallback!
            {
                // Run one handoff frame to establish the exact stationary pose, then verify a second LateUpdate sleeps.
                Time.frameCount++;
                VitaChainBones.TryUpdate(cb, lp, ll, off, true, pinPos);
                lateUpdate();
                int vertsBeforeSleep = TestCounters.MeshVerticesSetCalls;
                lateUpdate();
                Assert(TestCounters.MeshVerticesSetCalls == vertsBeforeSleep, "stationary pose entered O(1) handoff sleep");
                Vector3[] baseVerts = new Vector3[mesh.vertices.Length];
                Array.Copy(mesh.vertices, baseVerts, baseVerts.Length);
                int[] baseTris = new int[mesh.triangles.Length];
                Array.Copy(mesh.triangles, baseTris, baseTris.Length);

                // Toggle flipX = true while pose is stationary (same frame / same handoff poseVersion) -> wakes sleep, negates X, reverses winding!
                sr.flipX = true;
                sr.flipY = false;
                lateUpdate();
                Assert(TestCounters.MeshVerticesSetCalls == vertsBeforeSleep + 1, "flipX toggle woke O(1) handoff sleep");
                for (int i = 0; i < baseVerts.Length; i++)
                    AssertVecNear(mesh.vertices[i], new Vector3(-baseVerts[i].x, baseVerts[i].y, baseVerts[i].z), 1e-5f, "flipX v" + i);
                for (int i = 0; i + 2 < baseTris.Length; i += 3)
                    Assert(mesh.triangles[i] == baseTris[i] && mesh.triangles[i + 1] == baseTris[i + 2] && mesh.triangles[i + 2] == baseTris[i + 1],
                        "flipX must swap triangle winding at tri " + i);

                // Toggle flipY = true as well (both flipped -> even reflection) -> negates X & Y, restores original winding!
                sr.flipY = true;
                lateUpdate();
                for (int i = 0; i < baseVerts.Length; i++)
                    AssertVecNear(mesh.vertices[i], new Vector3(-baseVerts[i].x, -baseVerts[i].y, baseVerts[i].z), 1e-5f, "flipXY v" + i);
                for (int i = 0; i < baseTris.Length; i++)
                    Assert(mesh.triangles[i] == baseTris[i], "flipX+flipY must keep original winding at idx " + i);

                // Toggle flipX = false, flipY = true -> negates Y only, reverses winding!
                sr.flipX = false;
                lateUpdate();
                for (int i = 0; i < baseVerts.Length; i++)
                    AssertVecNear(mesh.vertices[i], new Vector3(baseVerts[i].x, -baseVerts[i].y, baseVerts[i].z), 1e-5f, "flipY v" + i);
                for (int i = 0; i + 2 < baseTris.Length; i += 3)
                    Assert(mesh.triangles[i] == baseTris[i] && mesh.triangles[i + 1] == baseTris[i + 2] && mesh.triangles[i + 2] == baseTris[i + 1],
                        "flipY must swap triangle winding at tri " + i);

                // Force 3D fallback path (non-planar root rotation) with flipX=true, flipY=false -> 3D path applies flip & winding too!
                sr.flipX = true;
                sr.flipY = false;
                rootGo.transform.SetLocalNoCount(new Vector3(0f, 2f, -3f), Quaternion.FromEulerNoCount(25f, 0f, 0f), Vector3.one);
                Time.frameCount++;
                lateUpdate();
                Vector3[] exp3d = ReferenceSkin(layerGo.transform, ss.boneTransforms, bp, rest, wt, bi);
                for (int i = 0; i < exp3d.Length; i++)
                    AssertVecNear(mesh.vertices[i], new Vector3(-exp3d[i].x, exp3d[i].y, exp3d[i].z), 2e-4f, "3D flipX v" + i);
                for (int i = 0; i + 2 < baseTris.Length; i += 3)
                    Assert(mesh.triangles[i] == baseTris[i] && mesh.triangles[i + 1] == baseTris[i + 2] && mesh.triangles[i + 2] == baseTris[i + 1],
                        "3D flipX must swap triangle winding at tri " + i);

                // Restore unflipped state.
                sr.flipX = false;
                sr.flipY = false;
                rootGo.transform.SetLocalNoCount(new Vector3(0f, 2f, -3f), Quaternion.identity, Vector3.one);
                Time.frameCount++;
                lateUpdate();
                for (int i = 0; i < baseTris.Length; i++)
                    Assert(mesh.triangles[i] == baseTris[i], "unflipped restores original winding");
            }

            Console.WriteLine("  OK WhiteLine89 handoff, root-move, Animator rejection, flipX/flipY winding, and zero-alloc hot path");
        }
    }

    public static int Main(string[] args)
    {
        string skinsDir = args[0];

        Console.WriteLine("=== VitaChainBones 2D vs 3D Parity ===");
        TestChainParityCase("planar_unpinned", 12, Vector3.zero, Quaternion.identity, Vector3.one,
                            new Vector3(0.5f, 0f, 0f), 0f, Vector3.one, false, true, Vector3.zero, 0f);
        TestChainParityCase("planar_pinned_fabrik", 16, new Vector3(1f, -2f, 0f), Quaternion.identity, Vector3.one,
                            new Vector3(0.4f, 0f, 0f), 15f, Vector3.one, true, true, new Vector3(-1.5f, 2.2f, 0f), 0f);
        TestChainParityCase("flipped_scale_negX", 10, new Vector3(-2f, 3f, 0f), Quaternion.FromEulerNoCount(0f, 0f, 37f),
                            new Vector3(-1f, 1f, 1f), new Vector3(0.5f, 0f, 0f), 0f, new Vector3(1.1f, 0.9f, 1f),
                            true, true, new Vector3(0.8f, -1.2f, 0f), 0f);
        TestChainParityCase("flipped_scale_negY_rot135", 10, new Vector3(0.5f, -1f, -5.25f), Quaternion.FromEulerNoCount(0f, 0f, 135f),
                            new Vector3(1.5f, -0.75f, 1f), new Vector3(0.35f, 0.1f, 0f), -90f, Vector3.one,
                            true, true, new Vector3(-1f, -0.5f, 0f), 0f);
        TestChainParityCase("vertical_up_parallel_deg", 8, Vector3.zero, Quaternion.FromEulerNoCount(0f, 0f, 180f),
                            Vector3.one, new Vector3(0f, 0.5f, 0f), 0f, Vector3.one,
                            false, false, Vector3.zero, 0f);
        TestChainParityCase("nonplanar_ancestor_rot3D", 8, Vector3.zero, Quaternion.FromEulerNoCount(30f, -20f, 15f),
                            Vector3.one, new Vector3(0.5f, 0f, 0f), 0f, Vector3.one,
                            true, false, new Vector3(0f, 1f, 0f), 0f);
        TestChainParityCase("nonplanar_localZ", 8, Vector3.zero, Quaternion.identity,
                            Vector3.one, new Vector3(0.5f, 0f, 0.2f), 0f, Vector3.one,
                            false, false, Vector3.zero, 0f);
        TestChainParityCase("nonplanar_pinTargetZ", 8, Vector3.zero, Quaternion.identity,
                            Vector3.one, new Vector3(0.5f, 0f, 0f), 0f, Vector3.one,
                            true, false, new Vector3(0f, 0f, 1.5f), 0.5f);

        TestChainTopologyAndSleep();

        Console.WriteLine("=== SpriteSkin 2D / Handoff / Mirror Suite ===");
        WriteTestSkinsTsv(skinsDir);
        TestSpriteSkinFullSuite(skinsDir);

        Console.WriteLine("CHAINBONES_SPRITESKIN_ALL_OK");
        return 0;
    }
}
"""


class ChainBonesSpriteSkinTest(unittest.TestCase):
    def test_parity_handoff_and_regressions(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")

        vita_env = REPO / "recovered" / "compat" / "VitaEnv.cs"
        vita_cb = REPO / "recovered" / "compat" / "VitaChainBones.cs"
        sprite_skin = REPO / "recovered" / "compat" / "spriteskin" / "SpriteSkin.cs"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            harness = tmp_path / "Harness.cs"
            exe = tmp_path / "Harness.exe"
            skins_dir = tmp_path / "skins"
            harness.write_text(HARNESS_CS, encoding="utf-8")

            cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/unsafe+",
                "/optimize+",
                "/warnaserror+",
                f"/out:{exe}",
                str(vita_env),
                str(vita_cb),
                str(sprite_skin),
                str(harness),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")

            run = subprocess.run([str(exe), str(skins_dir)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"Harness failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("CHAINBONES_SPRITESKIN_ALL_OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
