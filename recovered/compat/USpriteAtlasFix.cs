// Atlas-compaction fix for USprite (C# 5, zero steady-state GC allocations).
//
// USprite's shipped UpdateMeshAndUV() computes quad UVs from Sprite.rect / (texture.width, texture.height),
// assuming every Sprite occupies its uncompacted cell rect inside the original sheet. When build-time
// atlas-compact repacks sparse sprite sheets into smaller NPOT textures, Sprite.m_RD.{textureRect,
// textureRectOffset} are rewritten to the compacted atlas while Sprite.m_Rect stays in original cell space.
//
// This helper keeps USprite's quad geometry in original Sprite.rect space (matching pivot, skewX/skewY,
// rotatePerspective, and transform localScale flipping from SetUSpriteByAnotherSpriteRenderer /
// USpriteShadowByPointLight), bilinearly interpolates the 4 full-cell corners onto the tight sub-rectangle
// [textureRectOffset, textureRectOffset + textureRect.size] / rect.size, and computes UVs from
// Sprite.textureRect / (texture.width, texture.height). Both UpdateVertex() and UpdateMeshAndUV() share the
// exact same sub-quad computation so LateUpdate() vertex refreshes stay aligned with the tight UVs.

using UnityEngine;

namespace RubCompat
{
    public static class USpriteAtlasFix
    {
        const float Deg2Rad = 0.0174532924f;

        // Mesh.set_vertices / set_uv / set_triangles / set_colors copy immediately into native mesh storage,
        // so static 4-vertex scratch buffers avoid per-frame managed array allocations.
        static readonly Vector3[] s_Verts = new Vector3[4];
        static readonly Vector2[] s_UVs = new Vector2[4];
        static readonly Color[] s_Colors = new Color[4];
        static readonly int[] s_Triangles = new int[] { 0, 1, 2, 2, 3, 0 };
        static int s_PropMainTex = -1;
        // Monotonic generation bumped whenever an uncached UpdateVertex/UpdateMeshAndUV path writes
        // to a Mesh directly, so cached helpers never serve stale mesh state after uncached writes.
        static int s_UncachedGen;

        public sealed class USpriteCache
        {
            public Mesh LastMesh;
            public int SeenUncachedGen;
            public int SeenMainTexUncachedGen;
            public bool HasMeshInit;
            public bool HasVerts;
            public readonly Vector3[] LastVerts = new Vector3[4];
            public bool HasUVs;
            public readonly Vector2[] LastUVs = new Vector2[4];
            public bool HasColor;
            public Color LastColor;
            public Texture LastMainTex;
            public bool HasMainTex;
            public MeshRenderer CachedMr;
            public MeshFilter CachedMf;
            public Transform CachedTr;
        }

        public static void InvalidateAllCaches()
        {
            s_UncachedGen++;
        }

        static void SyncCacheMesh(USpriteCache c, Mesh mesh)
        {
            if (!ReferenceEquals(mesh, c.LastMesh) || c.SeenUncachedGen != s_UncachedGen)
            {
                c.LastMesh = mesh;
                c.SeenUncachedGen = s_UncachedGen;
                c.HasMeshInit = false;
                c.HasVerts = false;
                c.HasUVs = false;
                c.HasColor = false;
            }
        }

        static USpriteCache GetCache(ref object cacheObj)
        {
            var c = cacheObj as USpriteCache;
            if (c == null)
            {
                c = new USpriteCache();
                cacheObj = c;
            }
            return c;
        }

        static bool Vec3Exact(Vector3 a, Vector3 b)
        {
            return a.x == b.x && a.y == b.y && a.z == b.z;
        }

        static bool Vec2Exact(Vector2 a, Vector2 b)
        {
            return a.x == b.x && a.y == b.y;
        }

        static bool ColorExact(Color a, Color b)
        {
            return a.r == b.r && a.g == b.g && a.b == b.b && a.a == b.a;
        }

        public static void ComputeVertices(
            Rect rect,
            Rect textureRect,
            Vector2 textureRectOffset,
            Vector2 pivot,
            float skewX,
            float skewY,
            bool rotatePerspective,
            float perspectiveRange,
            Vector3 localEulerAngles,
            Vector3[] outVerts)
        {
            float rw = rect.width;
            float rh = rect.height;
            if (rw <= 0f || rh <= 0f || textureRect.width <= 0f || textureRect.height <= 0f)
            {
                outVerts[0] = Vector3.zero;
                outVerts[1] = Vector3.zero;
                outVerts[2] = Vector3.zero;
                outVerts[3] = Vector3.zero;
                return;
            }

            Vector2 size = new Vector2(rw, rh) * 0.01f;
            float skewXTop = skewX * size.x * (1f - pivot.y);
            float skewXBottom = skewX * size.x * pivot.y;
            float skewYLeft = skewY * size.y * pivot.x;
            float skewYRight = skewY * size.y * (1f - pivot.x);
            float pivX = size.x * pivot.x;
            float pivY = size.y * pivot.y;
            float perspX = 0f;
            float perspY = 0f;
            if (rotatePerspective)
            {
                float sinY = Mathf.Sin(localEulerAngles.y * Deg2Rad);
                float sinX = Mathf.Sin(localEulerAngles.x * Deg2Rad);
                perspY = sinY * size.y * 0.05f * perspectiveRange;
                perspX = sinX * size.x * 0.05f * perspectiveRange;
            }

            // Full-cell corners matching original USprite.UpdateVertex() bit-for-bit:
            //   c0 = Top-Right    (s=1, t=1)
            //   c1 = Bottom-Right (s=1, t=0)
            //   c2 = Bottom-Left  (s=0, t=0)
            //   c3 = Top-Left     (s=0, t=1)
            float c0x = size.x + skewXTop - pivX - perspX;
            float c0y = size.y + skewYRight - pivY + perspY;
            float c1x = size.x - skewXBottom - pivX + perspX;
            float c1y = skewYRight - pivY - perspY;
            float c2x = -skewXBottom - pivX - perspX;
            float c2y = -skewYLeft - pivY + perspY;
            float c3x = skewXTop - pivX + perspX;
            float c3y = size.y - skewYLeft - pivY - perspY;

            // Fast path for uncompacted full-rect sprites: bit-identical to original USprite.
            if (textureRectOffset.x == 0f && textureRectOffset.y == 0f &&
                textureRect.width == rw && textureRect.height == rh)
            {
                outVerts[0] = new Vector3(c0x, c0y, 0f);
                outVerts[1] = new Vector3(c1x, c1y, 0f);
                outVerts[2] = new Vector3(c2x, c2y, 0f);
                outVerts[3] = new Vector3(c3x, c3y, 0f);
                return;
            }

            float s0 = textureRectOffset.x / rw;
            float s1 = (textureRectOffset.x + textureRect.width) / rw;
            float t0 = textureRectOffset.y / rh;
            float t1 = (textureRectOffset.y + textureRect.height) / rh;

            outVerts[0] = Bilerp(c0x, c0y, c1x, c1y, c2x, c2y, c3x, c3y, s1, t1);
            outVerts[1] = Bilerp(c0x, c0y, c1x, c1y, c2x, c2y, c3x, c3y, s1, t0);
            outVerts[2] = Bilerp(c0x, c0y, c1x, c1y, c2x, c2y, c3x, c3y, s0, t0);
            outVerts[3] = Bilerp(c0x, c0y, c1x, c1y, c2x, c2y, c3x, c3y, s0, t1);
        }

        public static void ComputeUVs(Rect textureRect, int texWidth, int texHeight, Vector2[] outUVs)
        {
            if (texWidth <= 0 || texHeight <= 0 || textureRect.width <= 0f || textureRect.height <= 0f)
            {
                outUVs[0] = Vector2.zero;
                outUVs[1] = Vector2.zero;
                outUVs[2] = Vector2.zero;
                outUVs[3] = Vector2.zero;
                return;
            }

            float tw = (float)texWidth;
            float th = (float)texHeight;
            float u0 = textureRect.x / tw;
            float u1 = (textureRect.x + textureRect.width) / tw;
            float v0 = textureRect.y / th;
            float v1 = (textureRect.y + textureRect.height) / th;

            outUVs[0] = new Vector2(u1, v1); // Top-Right
            outUVs[1] = new Vector2(u1, v0); // Bottom-Right
            outUVs[2] = new Vector2(u0, v0); // Bottom-Left
            outUVs[3] = new Vector2(u0, v1); // Top-Left
        }

        static Vector3 Bilerp(
            float c0x, float c0y,
            float c1x, float c1y,
            float c2x, float c2y,
            float c3x, float c3y,
            float s, float t)
        {
            float oms = 1f - s;
            float omt = 1f - t;
            float bx = oms * c2x + s * c1x;
            float by = oms * c2y + s * c1y;
            float tx = oms * c3x + s * c0x;
            float ty = oms * c3y + s * c0y;
            return new Vector3(omt * bx + t * tx, omt * by + t * ty, 0f);
        }

        public static void UpdateVertex(
            Component self,
            Sprite sprite,
            Mesh mesh,
            Vector2 pivot,
            float skewX,
            float skewY,
            bool rotatePerspective,
            float perspectiveRange)
        {
            if (mesh == null) return;
            s_UncachedGen++;
            if (sprite == null)
            {
                s_Verts[0] = Vector3.zero;
                s_Verts[1] = Vector3.zero;
                s_Verts[2] = Vector3.zero;
                s_Verts[3] = Vector3.zero;
                mesh.vertices = s_Verts;
                return;
            }

            Vector3 euler = (rotatePerspective && self != null) ? self.transform.localEulerAngles : Vector3.zero;
            ComputeVertices(
                sprite.rect,
                sprite.textureRect,
                sprite.textureRectOffset,
                pivot,
                skewX,
                skewY,
                rotatePerspective,
                perspectiveRange,
                euler,
                s_Verts);
            mesh.vertices = s_Verts;
        }

        public static Mesh UpdateMeshAndUV(
            Component self,
            Sprite sprite,
            Mesh mesh,
            MeshFilter meshFilter,
            Vector2 pivot,
            float skewX,
            float skewY,
            bool rotatePerspective,
            float perspectiveRange)
        {
            if (mesh == null) mesh = new Mesh();
            UpdateVertex(self, sprite, mesh, pivot, skewX, skewY, rotatePerspective, perspectiveRange);
            if (sprite != null)
            {
                Texture2D tex = sprite.texture;
                if (tex != null)
                    ComputeUVs(sprite.textureRect, tex.width, tex.height, s_UVs);
                else
                {
                    s_UVs[0] = Vector2.zero;
                    s_UVs[1] = Vector2.zero;
                    s_UVs[2] = Vector2.zero;
                    s_UVs[3] = Vector2.zero;
                }
                mesh.uv = s_UVs;
            }
            mesh.triangles = s_Triangles;
            mesh.RecalculateBounds();
            mesh.RecalculateNormals();
            if (meshFilter != null) meshFilter.sharedMesh = mesh;
            return mesh;
        }

        // Write-on-change vertex update: skips Mesh.set_vertices when all 4 computed vertices are
        // bit-identical to the last upload on this Mesh. Returns true when mesh.vertices was written.
        public static bool UpdateVertexCached(
            Component self,
            Sprite sprite,
            Mesh mesh,
            Vector2 pivot,
            float skewX,
            float skewY,
            bool rotatePerspective,
            float perspectiveRange,
            ref object cacheObj)
        {
            if (mesh == null) return false;
            USpriteCache c = GetCache(ref cacheObj);
            SyncCacheMesh(c, mesh);

            if (sprite == null)
            {
                s_Verts[0] = Vector3.zero;
                s_Verts[1] = Vector3.zero;
                s_Verts[2] = Vector3.zero;
                s_Verts[3] = Vector3.zero;
            }
            else
            {
                Vector3 euler = Vector3.zero;
                if (rotatePerspective && self != null)
                {
                    if (c.CachedTr == null) c.CachedTr = self.transform;
                    euler = c.CachedTr.localEulerAngles;
                }
                ComputeVertices(
                    sprite.rect,
                    sprite.textureRect,
                    sprite.textureRectOffset,
                    pivot,
                    skewX,
                    skewY,
                    rotatePerspective,
                    perspectiveRange,
                    euler,
                    s_Verts);
            }

            if (c.HasVerts &&
                Vec3Exact(s_Verts[0], c.LastVerts[0]) &&
                Vec3Exact(s_Verts[1], c.LastVerts[1]) &&
                Vec3Exact(s_Verts[2], c.LastVerts[2]) &&
                Vec3Exact(s_Verts[3], c.LastVerts[3]))
            {
                return false;
            }

            c.LastVerts[0] = s_Verts[0];
            c.LastVerts[1] = s_Verts[1];
            c.LastVerts[2] = s_Verts[2];
            c.LastVerts[3] = s_Verts[3];
            c.HasVerts = true;
            mesh.vertices = s_Verts;
            return true;
        }

        // Write-on-change mesh/UV update: sets triangles + normals once per Mesh instance,
        // and only uploads vertices, UVs, bounds, and sharedMesh when they actually changed.
        public static Mesh UpdateMeshAndUVCached(
            Component self,
            Sprite sprite,
            Mesh mesh,
            MeshFilter meshFilter,
            Vector2 pivot,
            float skewX,
            float skewY,
            bool rotatePerspective,
            float perspectiveRange,
            ref object cacheObj)
        {
            if (mesh == null) mesh = new Mesh();
            USpriteCache c = GetCache(ref cacheObj);
            SyncCacheMesh(c, mesh);

            bool vertsChanged = UpdateVertexCached(
                self, sprite, mesh, pivot, skewX, skewY, rotatePerspective, perspectiveRange, ref cacheObj);

            if (sprite != null)
            {
                Texture2D tex = sprite.texture;
                if (tex != null)
                    ComputeUVs(sprite.textureRect, tex.width, tex.height, s_UVs);
                else
                {
                    s_UVs[0] = Vector2.zero;
                    s_UVs[1] = Vector2.zero;
                    s_UVs[2] = Vector2.zero;
                    s_UVs[3] = Vector2.zero;
                }

                if (!c.HasUVs ||
                    !Vec2Exact(s_UVs[0], c.LastUVs[0]) ||
                    !Vec2Exact(s_UVs[1], c.LastUVs[1]) ||
                    !Vec2Exact(s_UVs[2], c.LastUVs[2]) ||
                    !Vec2Exact(s_UVs[3], c.LastUVs[3]))
                {
                    c.LastUVs[0] = s_UVs[0];
                    c.LastUVs[1] = s_UVs[1];
                    c.LastUVs[2] = s_UVs[2];
                    c.LastUVs[3] = s_UVs[3];
                    c.HasUVs = true;
                    mesh.uv = s_UVs;
                }
            }

            bool firstInit = !c.HasMeshInit;
            if (firstInit)
            {
                c.HasMeshInit = true;
                mesh.triangles = s_Triangles;
                mesh.RecalculateNormals();
            }
            if (vertsChanged || firstInit)
                mesh.RecalculateBounds();
            if (meshFilter != null && !ReferenceEquals(meshFilter.sharedMesh, mesh))
                meshFilter.sharedMesh = mesh;
            return mesh;
        }

        // Zero-allocation write-on-change vertex color upload: avoids Mesh.get_colors() allocations
        // and skips Mesh.set_colors() completely when the Mesh already holds the exact same RGBA.
        public static bool UpdateVertexColorCached(Mesh mesh, Color color, ref object cacheObj)
        {
            if (mesh == null) return false;
            USpriteCache c = GetCache(ref cacheObj);
            SyncCacheMesh(c, mesh);
            if (c.HasColor && ColorExact(color, c.LastColor))
                return false;

            s_Colors[0] = color;
            s_Colors[1] = color;
            s_Colors[2] = color;
            s_Colors[3] = color;
            mesh.colors = s_Colors;
            c.LastColor = color;
            c.HasColor = true;
            return true;
        }

        public static bool HasAppliedColor(object cacheObj, Mesh mesh, Color color)
        {
            var c = cacheObj as USpriteCache;
            return c != null && c.HasColor &&
                   c.SeenUncachedGen == s_UncachedGen &&
                   ReferenceEquals(mesh, c.LastMesh) &&
                   ColorExact(color, c.LastColor);
        }

        public static bool ApplyMainTexIfChanged(
            MeshRenderer mr,
            ref MaterialPropertyBlock block,
            Texture tex,
            ref object cacheObj)
        {
            if (mr == null) return false;
            USpriteCache c = GetCache(ref cacheObj);
            if (c.SeenMainTexUncachedGen != s_UncachedGen)
            {
                c.SeenMainTexUncachedGen = s_UncachedGen;
                c.HasMainTex = false;
            }
            if (c.HasMainTex && block != null && ReferenceEquals(c.LastMainTex, tex))
                return false;
            if (block == null) block = new MaterialPropertyBlock();
            if (s_PropMainTex < 0) s_PropMainTex = Shader.PropertyToID("_MainTex");
            block.SetTexture(s_PropMainTex, tex);
            mr.SetPropertyBlock(block);
            c.LastMainTex = tex;
            c.HasMainTex = true;
            return true;
        }
    }
}
