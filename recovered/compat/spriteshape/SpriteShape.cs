// Unity.2D.SpriteShape.Runtime replacement for Rubinite on Radical: the package's serialized classes, and a managed
// generator in place of its Burst jobs (Unity.Burst, Unity.Collections and Unity.Mathematics stay out of the build).
//
// The serialized types follow xob0t/rubinite-vita's tools/downgrade/standins/SpriteShape.cs (MIT, (c) 2026 xob0t);
// the field lists and their order are the shipped 10.x classes' (Radical reads the data by them). The generator is
// new: rubinite-vita's stand-in handed the spline to Unity 2018.2's native SpriteShapeUtility, which Radical has no
// counterpart of.
//
// Rubinite's shapes (109, in six of the surveyed scenes; MirrorRoom's OutsideBlackBlock that hides the rooms'
// surroundings among them) are closed, static, and drawn in flat colours over the default profile's white fill,
// edge and corner sprites. So the generator does what that needs: on enable, the closed spline (linear points
// straight, others as cubic Beziers in m_SplineDetail steps) filled by ear clipping (a self-crossing outline, or
// one ear clipping can't finish, by horizontal bands under the non-zero winding rule instead, matching Unity's
// LibTessDotNet tessellator), the fill's UVs tiling the fill
// texture at m_FillPixelPerUnit, and one band of the edge sprite along every side, its height the sprite's times the
// point's, centred on the spline, with the convex corners' wedges filled. It writes them into the SpriteShapeRenderer
// through the SpriteShapeModule's API (GetChannels, GetSegments, Prepare, SetLocalAABB); Radical draws segment 0
// (the fill) with the fill texture and the others with their sprites, each segment's indices counted from its own
// first vertex as in Unity. An open-ended shape, or one whose profile has no fill texture, gets its edge band and no
// fill. A controller generates once (Rubinite's shapes are static); spline edits at run time aren't picked up. Not generated: corner sprites, angle ranges past the first one with a sprite, adaptive UVs, colliders and
// shadows.
using System;
using System.Collections.Generic;
using Unity.Collections;
using Unity.Jobs;

#pragma warning disable 0169, 0414, 0649

namespace UnityEngine.U2D
{
    public enum ShapeTangentMode
    {
        Linear = 0,
        Continuous = 1,
        Broken = 2,
    }

    public enum CornerType
    {
        OuterTopLeft,
        OuterTopRight,
        OuterBottomLeft,
        OuterBottomRight,
        InnerTopLeft,
        InnerTopRight,
        InnerBottomLeft,
        InnerBottomRight,
    }

    public enum Corner
    {
        Disable = 0,
        Automatic = 1,
        Stretched = 2,
    }

    [Serializable]
    public class SplineControlPoint
    {
        public Vector3 position;
        public Vector3 leftTangent;
        public Vector3 rightTangent;
        public ShapeTangentMode mode;
        public float height = 1f;
        public int spriteIndex;
        public bool corner;
        [SerializeField] Corner m_CornerMode;

        public Corner cornerMode
        {
            get { return m_CornerMode; }
            set { m_CornerMode = value; }
        }
    }

    [Serializable]
    public class Spline
    {
        [SerializeField] bool m_IsOpenEnded;
        [SerializeField] List<SplineControlPoint> m_ControlPoints = new List<SplineControlPoint>();

        // As the shipped getter: fewer than three points can't close.
        public bool isOpenEnded
        {
            get { return m_ControlPoints.Count < 3 || m_IsOpenEnded; }
            set { m_IsOpenEnded = value; }
        }

        public int GetPointCount() { return m_ControlPoints.Count; }
        public Vector3 GetPosition(int index) { return m_ControlPoints[index].position; }
        public Vector3 GetLeftTangent(int index) { return m_ControlPoints[index].leftTangent; }
        public Vector3 GetRightTangent(int index) { return m_ControlPoints[index].rightTangent; }
        public ShapeTangentMode GetTangentMode(int index) { return m_ControlPoints[index].mode; }
        public float GetHeight(int index) { return m_ControlPoints[index].height; }
        public int GetSpriteIndex(int index) { return m_ControlPoints[index].spriteIndex; }
        public Corner GetCornerMode(int index) { return m_ControlPoints[index].cornerMode; }
    }

    [Serializable]
    public class AngleRange
    {
        [SerializeField] float m_Start;
        [SerializeField] float m_End;
        [SerializeField] int m_Order;
        [SerializeField] List<Sprite> m_Sprites = new List<Sprite>();

        public float start { get { return m_Start; } set { m_Start = value; } }
        public float end { get { return m_End; } set { m_End = value; } }
        public int order { get { return m_Order; } set { m_Order = value; } }
        public List<Sprite> sprites { get { return m_Sprites; } set { m_Sprites = value; } }
    }

    [Serializable]
    public class CornerSprite
    {
        [SerializeField] CornerType m_CornerType;
        [SerializeField] List<Sprite> m_Sprites = new List<Sprite>();

        public CornerType cornerType { get { return m_CornerType; } set { m_CornerType = value; } }
        public List<Sprite> sprites { get { return m_Sprites; } set { m_Sprites = value; } }
    }

    public class SpriteShape : ScriptableObject
    {
        [SerializeField] List<AngleRange> m_Angles = new List<AngleRange>();
        [SerializeField] Texture2D m_FillTexture;
        [SerializeField] List<CornerSprite> m_CornerSprites = new List<CornerSprite>();
        [SerializeField] float m_FillOffset;
        [SerializeField] bool m_UseSpriteBorders = true;

        public List<AngleRange> angleRanges { get { return m_Angles; } set { m_Angles = value; } }
        public Texture2D fillTexture { get { return m_FillTexture; } set { m_FillTexture = value; } }
        public List<CornerSprite> cornerSprites { get { return m_CornerSprites; } set { m_CornerSprites = value; } }
        public float fillOffset { get { return m_FillOffset; } set { m_FillOffset = value; } }
        public bool useSpriteBorders { get { return m_UseSpriteBorders; } set { m_UseSpriteBorders = value; } }
    }

    // The package's geometry creators and modifiers: assets the controllers name; nothing here runs them.
    public class SpriteShapeGeometryCreator : ScriptableObject
    {
    }

    public class SpriteShapeGeometryModifier : ScriptableObject
    {
    }

    public class SpriteShapeController : MonoBehaviour
    {
        // The shipped class's serialized fields, in its order.
        [SerializeField] Spline m_Spline = new Spline();
        [SerializeField] SpriteShape m_SpriteShape;
        [SerializeField] float m_FillPixelPerUnit = 100f;
        [SerializeField] float m_StretchTiling = 1f;
        [SerializeField] int m_SplineDetail = 16;
        [SerializeField] bool m_AdaptiveUV = true;
        [SerializeField] bool m_StretchUV;
        [SerializeField] bool m_WorldSpaceUV;
        [SerializeField] float m_CornerAngleThreshold = 30f;
        [SerializeField] int m_ColliderDetail;
        [SerializeField] float m_ColliderOffset;
        [SerializeField] bool m_UpdateCollider = true;
        [SerializeField] bool m_EnableTangents;
        [SerializeField] bool m_GeometryCached;
        [SerializeField] bool m_UTess2D;
        [SerializeField] bool m_UpdateShadow;
        [SerializeField] int m_ShadowDetail;
        [SerializeField] float m_ShadowOffset;
        [SerializeField] float m_BoundsScale = 1f;
        [SerializeField] bool m_UpdateGeometry = true;
        [SerializeField] SpriteShapeGeometryCreator m_Creator;
        [SerializeField] List<SpriteShapeGeometryModifier> m_Modifiers = new List<SpriteShapeGeometryModifier>();
        [SerializeField] List<Vector2> m_ColliderSegment = new List<Vector2>();
        [SerializeField] List<Vector2> m_ShadowSegment = new List<Vector2>();

        public Spline spline { get { return m_Spline; } }
        public SpriteShape spriteShape { get { return m_SpriteShape; } set { m_SpriteShape = value; } }
        public float fillPixelsPerUnit { get { return m_FillPixelPerUnit; } set { m_FillPixelPerUnit = value; } }
        public int splineDetail { get { return m_SplineDetail; } set { m_SplineDetail = value; } }

        // Set once this controller has filled its renderer. Not serialized: an Instantiate copy starts without it, and its
        // renderer without geometry, so it generates its own.
        [NonSerialized] bool m_Generated;

        void OnEnable()
        {
            // Once: Rubinite's shapes are static. A later OnEnable regenerates only if the renderer has no geometry (a
            // copy's); spline or profile edits at run time aren't picked up.
            SpriteShapeRenderer renderer = GetComponent<SpriteShapeRenderer>();
            if (renderer == null || (m_Generated && renderer.GetSplineMeshCount() > 0))
                return;
            Generate(renderer);
            m_Generated = true;
        }

        public JobHandle BakeMesh()
        {
            SpriteShapeRenderer renderer = GetComponent<SpriteShapeRenderer>();
            if (renderer != null)
            {
                Generate(renderer);
                m_Generated = true;
            }
            return default(JobHandle);
        }

        // --- the generator ---------------------------------------------------------------------------------------

        static readonly List<Vector2> s_Outline = new List<Vector2>();
        static readonly List<float> s_Heights = new List<float>();
        static readonly List<int> s_Fill = new List<int>();
        static readonly List<Vector3> s_Pos = new List<Vector3>();
        static readonly List<Vector2> s_Uv = new List<Vector2>();
        static readonly List<int> s_EdgeIdx = new List<int>();
        static readonly List<double> s_BandYs = new List<double>();
        static readonly List<BandCrossing> s_BandXs = new List<BandCrossing>();
        static readonly BandCrossingComparer s_BandCrossingComparer = new BandCrossingComparer();

        struct BandCrossing
        {
            public double xMid;
            public double xLo;
            public double xHi;
            public int dir;
        }

        sealed class BandCrossingComparer : IComparer<BandCrossing>
        {
            public int Compare(BandCrossing l, BandCrossing r)
            {
                int c = l.xMid.CompareTo(r.xMid);
                if (c != 0)
                    return c;
                c = l.xLo.CompareTo(r.xLo);
                if (c != 0)
                    return c;
                c = l.xHi.CompareTo(r.xHi);
                if (c != 0)
                    return c;
                return l.dir.CompareTo(r.dir);
            }
        }

        // Fills the renderer; false (and nothing drawn) when there's nothing to generate.
        bool Generate(SpriteShapeRenderer renderer)
        {
            // The package draws nothing without a profile.
            if (m_SpriteShape == null || m_Spline == null || !ValidSpline())
            {
                Clear(renderer);
                return false;
            }
            bool closed = !m_Spline.isOpenEnded;
            Outline(closed);
            if (s_Outline.Count < 2)
            {
                Clear(renderer);
                return false;
            }
            s_Pos.Clear();
            s_Uv.Clear();
            s_Fill.Clear();
            s_EdgeIdx.Clear();

            // Fill: closed shapes ("carpets") only, the outline counter-clockwise.
            if (closed && s_Outline.Count >= 3 && SignedArea(s_Outline) < 0f)
            {
                s_Outline.Reverse();
                s_Heights.Reverse();
            }
            Texture2D fillTexture = m_SpriteShape.fillTexture;
            if (closed && s_Outline.Count >= 3 && m_FillPixelPerUnit > 0f && fillTexture != null)
            {
                float tw = fillTexture.width, th = fillTexture.height;
                Matrix4x4 uvSpace = m_WorldSpaceUV ? transform.localToWorldMatrix : Matrix4x4.identity;
                float ppu = m_FillPixelPerUnit;
                Action<Vector2> addFillVertex = p =>
                {
                    Vector3 w = uvSpace.MultiplyPoint3x4(p);
                    s_Pos.Add(new Vector3(p.x, p.y, 0f));
                    s_Uv.Add(new Vector2(w.x * ppu / tw, w.y * ppu / th));
                };
                bool simple = !HasCrossing(s_Outline);
                if (simple)
                {
                    for (int i = 0; i < s_Outline.Count; i++)
                        addFillVertex(s_Outline[i]);
                    simple = EarClip(s_Outline, s_Fill);
                }
                if (!simple)
                {
                    // Not a simple polygon (e.g. Garden's "Black Outside" wraps around and overlaps itself):
                    // ear clipping only applies to simple polygons. Unity's tessellator fills closed shapes
                    // under the non-zero winding rule; BandFill does the same here.
                    s_Pos.Clear();
                    s_Uv.Clear();
                    s_Fill.Clear();
                    BandFill(s_Outline, addFillVertex, s_Fill);
                }
                if (s_Fill.Count == 0)
                {
                    s_Pos.Clear();
                    s_Uv.Clear();
                }
            }
            int fillVertices = s_Pos.Count;

            // Edges: the first angle range with a sprite (Rubinite's profile has one, -180..180).
            Sprite edge = EdgeSprite();
            if (edge != null)
                Edges(edge, closed);
            if (s_Pos.Count - fillVertices > 65535)
            {
                s_Pos.RemoveRange(fillVertices, s_Pos.Count - fillVertices);
                s_Uv.RemoveRange(fillVertices, s_Uv.Count - fillVertices);
                s_EdgeIdx.Clear();
            }
            int vertexCount = s_Pos.Count, fillIndices = s_Fill.Count, edgeIndices = s_EdgeIdx.Count;
            if (vertexCount == 0 || fillVertices > 65535 || fillIndices + edgeIndices == 0)
            {
                Clear(renderer);
                return false;
            }

            int dataSize = Mathf.Max(vertexCount, fillIndices + edgeIndices);
            NativeArray<ushort> indices;
            NativeSlice<Vector3> vertices;
            NativeSlice<Vector2> texcoords;
            renderer.GetChannels(dataSize, out indices, out vertices, out texcoords);
            Vector3 lo = new Vector3(float.MaxValue, float.MaxValue, 0f), hi = new Vector3(float.MinValue, float.MinValue, 0f);
            for (int i = 0; i < vertexCount; i++)
            {
                Vector3 p = s_Pos[i];
                vertices[i] = p;
                texcoords[i] = s_Uv[i];
                lo = Vector3.Min(lo, p);
                hi = Vector3.Max(hi, p);
            }
            for (int i = 0; i < fillIndices; i++)
                indices[i] = (ushort)s_Fill[i];
            // Each segment's indices count from its own first vertex (Unity's layout): the band's from fillVertices.
            for (int i = 0; i < edgeIndices; i++)
                indices[fillIndices + i] = (ushort)(s_EdgeIdx[i] - fillVertices);

            int segmentCount = (fillIndices > 0 ? 1 : 0) + (edgeIndices > 0 ? 1 : 0);
            NativeArray<SpriteShapeSegment> segments = renderer.GetSegments(segmentCount);
            int s = 0;
            if (fillIndices > 0)
            {
                SpriteShapeSegment fill = new SpriteShapeSegment();
                fill.geomIndex = 0;
                fill.indexCount = fillIndices;
                fill.vertexCount = fillVertices;
                fill.spriteIndex = -1;
                segments[s++] = fill;
            }
            if (edgeIndices > 0)
            {
                SpriteShapeSegment band = new SpriteShapeSegment();
                band.geomIndex = 1;
                band.indexCount = edgeIndices;
                band.vertexCount = vertexCount - fillVertices;
                band.spriteIndex = 0;
                segments[s++] = band;
            }

            SpriteShapeParameters parameters = new SpriteShapeParameters();
            parameters.transform = m_WorldSpaceUV ? transform.localToWorldMatrix : Matrix4x4.identity;
            parameters.fillTexture = fillTexture;
            parameters.fillScale = (uint)Mathf.Max(0f, m_FillPixelPerUnit);
            parameters.splineDetail = (uint)Mathf.Max(1, m_SplineDetail);
            parameters.angleThreshold = m_CornerAngleThreshold;
            parameters.borderPivot = m_SpriteShape.fillOffset;
            parameters.carpet = closed;
            parameters.smartSprite = m_SpriteShape.cornerSprites.Count == 0;
            parameters.adaptiveUV = m_AdaptiveUV;
            parameters.spriteBorders = m_SpriteShape.useSpriteBorders;
            parameters.stretchUV = m_StretchUV;
            renderer.Prepare(default(JobHandle), parameters, new Sprite[] { edge });
            Bounds bounds = new Bounds();
            bounds.SetMinMax(lo, hi);
            renderer.SetLocalAABB(bounds);
            return true;
        }

        static void Clear(SpriteShapeRenderer renderer)
        {
            renderer.GetSegments(0);
        }

        static bool IsFinite(Vector3 v)
        {
            return !float.IsNaN(v.x) && !float.IsInfinity(v.x) &&
                   !float.IsNaN(v.y) && !float.IsInfinity(v.y) &&
                   !float.IsNaN(v.z) && !float.IsInfinity(v.z);
        }

        // The package's ValidateSpline: two points at least, finite coordinates, no two neighbours closer than 0.001 squared.
        bool ValidSpline()
        {
            int count = m_Spline.GetPointCount();
            if (count < 2)
                return false;
            for (int i = 0; i < count; i++)
            {
                if (!IsFinite(m_Spline.GetPosition(i)))
                    return false;
                if (m_Spline.GetTangentMode(i) != ShapeTangentMode.Linear &&
                    (!IsFinite(m_Spline.GetLeftTangent(i)) || !IsFinite(m_Spline.GetRightTangent(i))))
                    return false;
            }
            for (int i = 0; i < count - 1; i++)
            {
                if ((m_Spline.GetPosition(i) - m_Spline.GetPosition(i + 1)).sqrMagnitude < 0.001f)
                    return false;
            }
            return true;
        }

        // The spline as points (and each point's height): a side between two linear points is straight; any other
        // is a cubic Bezier through the points' tangents, in m_SplineDetail steps.
        void Outline(bool closed)
        {
            s_Outline.Clear();
            s_Heights.Clear();
            int n = m_Spline.GetPointCount();
            int sides = closed ? n : n - 1;
            int detail = Mathf.Max(1, m_SplineDetail);
            for (int i = 0; i < sides; i++)
            {
                int j = (i + 1) % n;
                Vector3 p0 = m_Spline.GetPosition(i), p3 = m_Spline.GetPosition(j);
                float h0 = m_Spline.GetHeight(i), h1 = m_Spline.GetHeight(j);
                bool curved = m_Spline.GetTangentMode(i) != ShapeTangentMode.Linear || m_Spline.GetTangentMode(j) != ShapeTangentMode.Linear;
                if (!curved)
                {
                    Add(p0, h0);
                    continue;
                }
                Vector3 p1 = m_Spline.GetTangentMode(i) == ShapeTangentMode.Linear ? p0 : p0 + m_Spline.GetRightTangent(i);
                Vector3 p2 = m_Spline.GetTangentMode(j) == ShapeTangentMode.Linear ? p3 : p3 + m_Spline.GetLeftTangent(j);
                for (int k = 0; k < detail; k++)
                {
                    float t = (float)k / detail, u = 1f - t;
                    Vector3 p = u * u * u * p0 + 3f * u * u * t * p1 + 3f * u * t * t * p2 + t * t * t * p3;
                    Add(p, Mathf.Lerp(h0, h1, t));
                }
            }
            if (!closed)
                Add(m_Spline.GetPosition(n - 1), m_Spline.GetHeight(n - 1));
        }

        static void Add(Vector3 p, float h)
        {
            Vector2 q = new Vector2(p.x, p.y);
            if (s_Outline.Count > 0 && (s_Outline[s_Outline.Count - 1] - q).sqrMagnitude < 1e-10f)
                return;
            s_Outline.Add(q);
            s_Heights.Add(h);
        }

        static float SignedArea(List<Vector2> p)
        {
            int n = p.Count;
            if (n < 3)
                return 0f;
            double ox = p[0].x, oy = p[0].y;
            double a = 0.0;
            for (int i = 0; i < n; i++)
            {
                Vector2 u = p[i], v = p[(i + 1) % n];
                a += (u.x - ox) * (v.y - oy) - (v.x - ox) * (u.y - oy);
            }
            return (float)(a * 0.5);
        }

        // Ear clipping of a simple counter-clockwise polygon; false when it can't finish (the polygon isn't simple).
        static bool EarClip(List<Vector2> p, List<int> tris)
        {
            List<int> v = new List<int>(p.Count);
            for (int i = 0; i < p.Count; i++)
                v.Add(i);
            int guard = 0;
            while (v.Count > 3 && guard < p.Count * p.Count)
            {
                guard++;
                bool clipped = false;
                for (int i = 0; i < v.Count; i++)
                {
                    int a = v[(i + v.Count - 1) % v.Count], b = v[i], c = v[(i + 1) % v.Count];
                    if (Cross(p[a], p[b], p[c]) <= 1e-12f)
                        continue;  // reflex or flat
                    bool inside = false;
                    for (int k = 0; k < v.Count && !inside; k++)
                    {
                        int q = v[k];
                        if (q == a || q == b || q == c)
                            continue;
                        inside = InTriangle(p[q], p[a], p[b], p[c]);
                    }
                    if (inside)
                        continue;
                    tris.Add(a);
                    tris.Add(b);
                    tris.Add(c);
                    v.RemoveAt(i);
                    clipped = true;
                    break;
                }
                if (!clipped)
                    return false;  // not a simple polygon
            }
            if (v.Count == 3)
            {
                if (Cross(p[v[0]], p[v[1]], p[v[2]]) <= 1e-12f)
                    return false;
                tris.Add(v[0]);
                tris.Add(v[1]);
                tris.Add(v[2]);
            }
            return v.Count <= 3;
        }

        static double Orient(Vector2 a, Vector2 b, Vector2 c)
        {
            return ((double)b.x - a.x) * ((double)c.y - a.y) - ((double)b.y - a.y) * ((double)c.x - a.x);
        }

        static bool NearZeroOrient(double orient, Vector2 a, Vector2 b, Vector2 c)
        {
            double scale = (Math.Abs((double)b.x - a.x) + Math.Abs((double)b.y - a.y)) *
                           (Math.Abs((double)c.x - a.x) + Math.Abs((double)c.y - a.y));
            return Math.Abs(orient) <= 1e-12 * scale;
        }

        static bool OnSegmentBox(Vector2 a, Vector2 b, Vector2 p)
        {
            double minX = a.x < b.x ? a.x : b.x, maxX = a.x > b.x ? a.x : b.x;
            double minY = a.y < b.y ? a.y : b.y, maxY = a.y > b.y ? a.y : b.y;
            return p.x >= minX && p.x <= maxX && p.y >= minY && p.y <= maxY;
        }

        // Whether closed segments ab and cd intersect in any way: proper crossing, T-junction / endpoint touch,
        // shared vertex, or collinear overlap.
        static bool SegmentsIntersect(Vector2 a, Vector2 b, Vector2 c, Vector2 d)
        {
            double d1 = Orient(a, b, c);
            double d2 = Orient(a, b, d);
            double d3 = Orient(c, d, a);
            double d4 = Orient(c, d, b);
            bool z1 = NearZeroOrient(d1, a, b, c);
            bool z2 = NearZeroOrient(d2, a, b, d);
            bool z3 = NearZeroOrient(d3, c, d, a);
            bool z4 = NearZeroOrient(d4, c, d, b);
            if (!z1 && !z2 && !z3 && !z4 &&
                ((d1 > 0.0) != (d2 > 0.0)) && ((d3 > 0.0) != (d4 > 0.0)))
                return true;
            if (z1 && OnSegmentBox(a, b, c))
                return true;
            if (z2 && OnSegmentBox(a, b, d))
                return true;
            if (z3 && OnSegmentBox(c, d, a))
                return true;
            if (z4 && OnSegmentBox(c, d, b))
                return true;
            return false;
        }

        // True when the closed outline is not strictly simple: any non-adjacent edges cross, touch at a vertex/T-junction,
        // or overlap collinearly, or any adjacent edges fold back 180 degrees onto each other.
        static bool HasCrossing(List<Vector2> p)
        {
            int n = p.Count;
            for (int i = 0; i < n; i++)
            {
                Vector2 prev = p[(i + n - 1) % n], cur = p[i], next = p[(i + 1) % n];
                if (NearZeroOrient(Orient(prev, cur, next), prev, cur, next))
                {
                    double dot = ((double)prev.x - cur.x) * ((double)next.x - cur.x) +
                                 ((double)prev.y - cur.y) * ((double)next.y - cur.y);
                    if (dot > 0.0)
                        return true;  // 180-degree fold-back (spike / retraced edge)
                }
            }
            for (int i = 0; i < n; i++)
            {
                Vector2 a = p[i], b = p[(i + 1) % n];
                double aMinX = a.x < b.x ? a.x : b.x, aMaxX = a.x > b.x ? a.x : b.x;
                double aMinY = a.y < b.y ? a.y : b.y, aMaxY = a.y > b.y ? a.y : b.y;
                for (int j = i + 2; j < n; j++)
                {
                    if (i == 0 && j == n - 1)
                        continue;  // neighbours through the closing edge
                    Vector2 c = p[j], d = p[(j + 1) % n];
                    if ((c.x < aMinX && d.x < aMinX) || (c.x > aMaxX && d.x > aMaxX) ||
                        (c.y < aMinY && d.y < aMinY) || (c.y > aMaxY && d.y > aMaxY))
                        continue;
                    if (SegmentsIntersect(a, b, c, d))
                        return true;
                }
            }
            return false;
        }

        static void EmitTri(Vector2 v0, Vector2 v1, Vector2 v2, Action<Vector2> addVertex, List<int> tris, ref int vertex)
        {
            if (Cross(v0, v1, v2) <= 0f)
                return;
            addVertex(v0);
            addVertex(v1);
            addVertex(v2);
            tris.Add(vertex);
            tris.Add(vertex + 1);
            tris.Add(vertex + 2);
            vertex += 3;
        }

        // Fills any closed outline, self-crossing ones included, under the non-zero winding rule (matching Unity's
        // LibTessDotNet WindingRule.NonZero): cut at every vertex's and every edge crossing's height in double so
        // no two edges cross inside a band, then sweep each band's crossings left-to-right accumulating signed
        // vertical winding and emitting a CCW trapezoid (or triangle at a shared apex) whenever winding transitions
        // out of and back to 0. Adds the corners through addVertex.
        static void BandFill(List<Vector2> p, Action<Vector2> addVertex, List<int> tris)
        {
            int n = p.Count;
            s_BandYs.Clear();
            for (int i = 0; i < n; i++)
                s_BandYs.Add((double)p[i].y);
            for (int i = 0; i < n; i++)
            {
                Vector2 a = p[i], b = p[(i + 1) % n];
                double aMinX = a.x < b.x ? a.x : b.x, aMaxX = a.x > b.x ? a.x : b.x;
                double aMinY = a.y < b.y ? a.y : b.y, aMaxY = a.y > b.y ? a.y : b.y;
                for (int j = i + 2; j < n; j++)
                {
                    if (i == 0 && j == n - 1)
                        continue;  // neighbours through the closing edge
                    Vector2 c = p[j], d = p[(j + 1) % n];
                    if ((c.x < aMinX && d.x < aMinX) || (c.x > aMaxX && d.x > aMaxX) ||
                        (c.y < aMinY && d.y < aMinY) || (c.y > aMaxY && d.y > aMaxY))
                        continue;
                    double y;
                    if (Crossing(a, b, c, d, out y))
                        s_BandYs.Add(y);
                }
            }
            s_BandYs.Sort();
            int uniqueYs = 0;
            for (int i = 0; i < s_BandYs.Count; i++)
            {
                double y = s_BandYs[i];
                if (uniqueYs == 0)
                {
                    s_BandYs[uniqueYs++] = y;
                    continue;
                }
                double prev = s_BandYs[uniqueYs - 1];
                double yEps = 1e-12 * Math.Max(1.0, Math.Max(Math.Abs(prev), Math.Abs(y)));
                if (y - prev > yEps)
                    s_BandYs[uniqueYs++] = y;
            }
            int vertex = 0;
            for (int b = 0; b + 1 < uniqueYs && vertex <= 65535; b++)
            {
                double y0 = s_BandYs[b], y1 = s_BandYs[b + 1];
                double ym = y0 + (y1 - y0) * 0.5;
                if (ym <= y0 || ym >= y1)
                    continue;
                float fy0 = (float)y0, fy1 = (float)y1;
                if (fy1 <= fy0)
                    continue;
                s_BandXs.Clear();
                for (int i = 0; i < n; i++)
                {
                    Vector2 a = p[i], c = p[(i + 1) % n];
                    if (((double)a.y <= ym) == ((double)c.y <= ym))
                        continue;  // doesn't span this band (horizontal edges never do)
                    BandCrossing bc;
                    bc.xMid = XAt(a, c, ym);
                    bc.xLo = XAt(a, c, y0);
                    bc.xHi = XAt(a, c, y1);
                    bc.dir = c.y > a.y ? 1 : -1;
                    s_BandXs.Add(bc);
                }
                s_BandXs.Sort(s_BandCrossingComparer);
                int winding = 0;
                double spanLo = 0.0, spanHi = 0.0;
                for (int k = 0; k < s_BandXs.Count; k++)
                {
                    BandCrossing c = s_BandXs[k];
                    int prev = winding;
                    winding += c.dir;
                    if (prev == 0 && winding != 0)
                    {
                        spanLo = c.xLo;
                        spanHi = c.xHi;
                    }
                    else if (prev != 0 && winding == 0)
                    {
                        double xLo0 = spanLo, xLo1 = c.xLo;
                        double xHi0 = spanHi, xHi1 = c.xHi;
                        double epsLo = 1e-12 * Math.Max(1.0, Math.Max(Math.Abs(xLo0), Math.Abs(xLo1)));
                        double epsHi = 1e-12 * Math.Max(1.0, Math.Max(Math.Abs(xHi0), Math.Abs(xHi1)));
                        if (xLo1 - xLo0 <= epsLo)
                            xLo1 = xLo0;
                        if (xHi1 - xHi0 <= epsHi)
                            xHi1 = xHi0;
                        float fxLo0 = (float)xLo0, fxLo1 = (float)xLo1;
                        float fxHi0 = (float)xHi0, fxHi1 = (float)xHi1;
                        if (fxLo1 < fxLo0)
                            fxLo1 = fxLo0;
                        if (fxHi1 < fxHi0)
                            fxHi1 = fxHi0;
                        Vector2 bl = new Vector2(fxLo0, fy0);
                        Vector2 br = new Vector2(fxLo1, fy0);
                        Vector2 tr = new Vector2(fxHi1, fy1);
                        Vector2 tl = new Vector2(fxHi0, fy1);
                        bool tri1 = fxLo1 > fxLo0 && Cross(bl, br, tr) > 0f;
                        bool tri2 = fxHi1 > fxHi0 && Cross(bl, tr, tl) > 0f;
                        if (tri1 && tri2)
                        {
                            addVertex(bl);
                            addVertex(br);
                            addVertex(tr);
                            addVertex(tl);
                            tris.Add(vertex); tris.Add(vertex + 1); tris.Add(vertex + 2);
                            tris.Add(vertex); tris.Add(vertex + 2); tris.Add(vertex + 3);
                            vertex += 4;
                        }
                        else if (tri1)
                        {
                            EmitTri(bl, br, tr, addVertex, tris, ref vertex);
                        }
                        else if (tri2)
                        {
                            EmitTri(bl, tr, tl, addVertex, tris, ref vertex);
                        }
                    }
                }
            }
        }

        // The x of segment ac at height y, canonicalized bottom-to-top in double so opposite-directed
        // coincident edges (a->c vs c->a) evaluate bit-identically.
        static double XAt(Vector2 a, Vector2 c, double y)
        {
            if (a.y > c.y)
            {
                Vector2 tmp = a;
                a = c;
                c = tmp;
            }
            if (y <= (double)a.y)
                return (double)a.x;
            if (y >= (double)c.y)
                return (double)c.x;
            double dy = (double)c.y - (double)a.y;
            return (double)a.x + ((y - (double)a.y) / dy) * ((double)c.x - (double)a.x);
        }

        // Whether segments ab and cd cross at one point strictly inside both, and that point's height in double.
        static bool Crossing(Vector2 a, Vector2 b, Vector2 c, Vector2 d, out double y)
        {
            y = 0.0;
            double abx = (double)b.x - a.x, aby = (double)b.y - a.y;
            double cdx = (double)d.x - c.x, cdy = (double)d.y - c.y;
            double den = abx * cdy - aby * cdx;
            double scale = (Math.Abs(abx) + Math.Abs(aby)) * (Math.Abs(cdx) + Math.Abs(cdy));
            if (Math.Abs(den) <= 1e-12 * scale)
                return false;
            double acx = (double)c.x - a.x, acy = (double)c.y - a.y;
            double t = (acx * cdy - acy * cdx) / den;
            double u = (acx * aby - acy * abx) / den;
            if (t <= 0.0 || t >= 1.0 || u <= 0.0 || u >= 1.0)
                return false;
            y = (double)a.y + t * aby;
            return true;
        }

        static float Cross(Vector2 a, Vector2 b, Vector2 c)
        {
            return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
        }

        static bool InTriangle(Vector2 p, Vector2 a, Vector2 b, Vector2 c)
        {
            return Cross(a, b, p) >= 0f && Cross(b, c, p) >= 0f && Cross(c, a, p) >= 0f;
        }

        Sprite EdgeSprite()
        {
            List<AngleRange> ranges = m_SpriteShape.angleRanges;
            if (ranges == null)
                return null;
            for (int r = 0; r < ranges.Count; r++)
            {
                List<Sprite> sprites = ranges[r] != null ? ranges[r].sprites : null;
                if (sprites == null)
                    continue;
                for (int i = 0; i < sprites.Count; i++)
                    if (sprites[i] != null)
                        return sprites[i];
            }
            return null;
        }

        // A band of the edge sprite along every side of the outline: its height the sprite's (in units) times the
        // points', centred on the side, the sprite tiled along it at its width; and, at each convex corner of a
        // closed outline, the wedge between the two bands' outer ends.
        void Edges(Sprite sprite, bool closed)
        {
            Rect r = sprite.textureRect;
            Texture2D tex = sprite.texture;
            float tw = tex != null ? tex.width : r.width, th = tex != null ? tex.height : r.height;
            float ppu = sprite.pixelsPerUnit > 0f ? sprite.pixelsPerUnit : 100f;
            float spriteW = r.width / ppu, spriteH = r.height / ppu;
            float u0 = r.xMin / tw, u1 = r.xMax / tw, v0 = r.yMin / th, v1 = r.yMax / th;
            int n = s_Outline.Count;
            int sides = closed ? n : n - 1;
            float orient = closed && SignedArea(s_Outline) < 0f ? -1f : 1f;
            for (int i = 0; i < sides; i++)
            {
                Vector2 a = s_Outline[i], b = s_Outline[(i + 1) % n];
                Vector2 d = b - a;
                float len = d.magnitude;
                if (len < 1e-6f)
                    continue;
                Vector2 dir = d / len;
                Vector2 outward = new Vector2(dir.y, -dir.x) * orient;
                float ha = spriteH * s_Heights[i] * 0.5f, hb = spriteH * s_Heights[(i + 1) % n] * 0.5f;
                int tiles = Mathf.Max(1, Mathf.RoundToInt(len / Mathf.Max(spriteW, 1e-4f)));
                for (int k = 0; k < tiles; k++)
                {
                    float t0 = (float)k / tiles, t1 = (float)(k + 1) / tiles;
                    Vector2 pa = a + d * t0, pb = a + d * t1;
                    float h0 = Mathf.Lerp(ha, hb, t0), h1 = Mathf.Lerp(ha, hb, t1);
                    int base0 = s_Pos.Count;
                    s_Pos.Add(V3(pa - outward * h0));
                    s_Pos.Add(V3(pa + outward * h0));
                    s_Pos.Add(V3(pb + outward * h1));
                    s_Pos.Add(V3(pb - outward * h1));
                    s_Uv.Add(new Vector2(u0, v0));
                    s_Uv.Add(new Vector2(u0, v1));
                    s_Uv.Add(new Vector2(u1, v1));
                    s_Uv.Add(new Vector2(u1, v0));
                    Quad(base0);
                }
            }
            if (!closed)
                return;
            float um = (u0 + u1) * 0.5f, vm = (v0 + v1) * 0.5f;
            for (int i = 0; i < n; i++)
            {
                Vector2 prev = s_Outline[(i + n - 1) % n], p = s_Outline[i], next = s_Outline[(i + 1) % n];
                if (Cross(prev, p, next) * orient <= 0f)
                    continue;  // concave: the bands overlap there
                Vector2 d0 = (p - prev).normalized, d1 = (next - p).normalized;
                float h = spriteH * s_Heights[i] * 0.5f;
                Vector2 o0 = new Vector2(d0.y, -d0.x) * orient * h, o1 = new Vector2(d1.y, -d1.x) * orient * h;
                int base0 = s_Pos.Count;
                s_Pos.Add(V3(p));
                s_Pos.Add(V3(p + o0));
                s_Pos.Add(V3(p + o1));
                s_Uv.Add(new Vector2(um, vm));
                s_Uv.Add(new Vector2(um, v1));
                s_Uv.Add(new Vector2(um, v1));
                s_EdgeIdx.Add(base0);
                s_EdgeIdx.Add(base0 + 1);
                s_EdgeIdx.Add(base0 + 2);
            }
        }

        static Vector3 V3(Vector2 p)
        {
            return new Vector3(p.x, p.y, 0f);
        }

        static void Quad(int b)
        {
            s_EdgeIdx.Add(b);
            s_EdgeIdx.Add(b + 1);
            s_EdgeIdx.Add(b + 2);
            s_EdgeIdx.Add(b);
            s_EdgeIdx.Add(b + 2);
            s_EdgeIdx.Add(b + 3);
        }
    }
}
