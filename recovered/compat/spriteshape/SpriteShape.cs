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
// straight, others as cubic Beziers in m_SplineDetail steps) filled by ear clipping (an outline that crosses itself,
// which ear clipping can't finish, by horizontal bands under the even-odd rule instead), the fill's UVs tiling the fill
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
                for (int i = 0; i < s_Outline.Count; i++)
                    addFillVertex(s_Outline[i]);
                if (!EarClip(s_Outline, s_Fill))
                {
                    // Not a simple polygon (Garden's "Black Outside" crosses itself):
                    // ear clipping stops part way and left the rest unfilled. Unity's tessellator fills such an
                    // outline; bands do the same here.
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

        // The package's ValidateSpline: two points at least, no two neighbours closer than 0.001 squared.
        bool ValidSpline()
        {
            int count = m_Spline.GetPointCount();
            if (count < 2)
                return false;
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
            float a = 0f;
            for (int i = 0, n = p.Count; i < n; i++)
            {
                Vector2 u = p[i], v = p[(i + 1) % n];
                a += u.x * v.y - v.x * u.y;
            }
            return a * 0.5f;
        }

        // Triangles of a simple counter-clockwise polygon by ear clipping, as indices into it.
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
                tris.Add(v[0]);
                tris.Add(v[1]);
                tris.Add(v[2]);
            }
            return v.Count <= 3;
        }

        // Fills any closed outline, self-crossing ones included, under the even-odd rule: cut at every vertex's and
        // every edge crossing's height, so no two edges cross inside a band, each band is the trapezoids between
        // the 1st and 2nd, 3rd and 4th... edges across it, left to right. Adds the corners through addVertex.
        static void BandFill(List<Vector2> p, Action<Vector2> addVertex, List<int> tris)
        {
            int n = p.Count;
            var ys = new List<float>(n * 2);
            for (int i = 0; i < n; i++)
                ys.Add(p[i].y);
            for (int i = 0; i < n; i++)
                for (int j = i + 2; j < n; j++)
                {
                    if (i == 0 && j == n - 1)
                        continue;  // neighbours through the closing edge
                    float y;
                    if (Crossing(p[i], p[(i + 1) % n], p[j], p[(j + 1) % n], out y))
                        ys.Add(y);
                }
            ys.Sort();
            var xs = new List<KeyValuePair<float, int>>();
            int vertex = 0;
            for (int b = 0; b + 1 < ys.Count; b++)
            {
                float y0 = ys[b], y1 = ys[b + 1];
                if (y1 - y0 <= 1e-5f)
                    continue;
                float ym = (y0 + y1) * 0.5f;
                xs.Clear();
                for (int i = 0; i < n; i++)
                {
                    Vector2 a = p[i], c = p[(i + 1) % n];
                    if ((a.y <= ym) == (c.y <= ym))
                        continue;  // doesn't span this band (horizontal edges never do)
                    xs.Add(new KeyValuePair<float, int>(a.x + (ym - a.y) / (c.y - a.y) * (c.x - a.x), i));
                }
                xs.Sort((l, r) => l.Key.CompareTo(r.Key));
                for (int k = 0; k + 1 < xs.Count; k += 2)
                {
                    int el = xs[k].Value, er = xs[k + 1].Value;
                    addVertex(new Vector2(XAt(p, el, y0), y0));
                    addVertex(new Vector2(XAt(p, er, y0), y0));
                    addVertex(new Vector2(XAt(p, er, y1), y1));
                    addVertex(new Vector2(XAt(p, el, y1), y1));
                    tris.Add(vertex); tris.Add(vertex + 1); tris.Add(vertex + 2);
                    tris.Add(vertex); tris.Add(vertex + 2); tris.Add(vertex + 3);
                    vertex += 4;
                }
            }
        }

        // The x of edge i (p[i] to the next point) at height y.
        static float XAt(List<Vector2> p, int i, float y)
        {
            Vector2 a = p[i], c = p[(i + 1) % p.Count];
            return a.x + (y - a.y) / (c.y - a.y) * (c.x - a.x);
        }

        // Whether segments ab and cd cross at one point strictly inside both, and that point's height.
        static bool Crossing(Vector2 a, Vector2 b, Vector2 c, Vector2 d, out float y)
        {
            y = 0f;
            float den = (b.x - a.x) * (d.y - c.y) - (b.y - a.y) * (d.x - c.x);
            if (Mathf.Abs(den) < 1e-12f)
                return false;
            float t = ((c.x - a.x) * (d.y - c.y) - (c.y - a.y) * (d.x - c.x)) / den;
            float u = ((c.x - a.x) * (b.y - a.y) - (c.y - a.y) * (b.x - a.x)) / den;
            if (t <= 0f || t >= 1f || u <= 0f || u >= 1f)
                return false;
            y = a.y + t * (b.y - a.y);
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
