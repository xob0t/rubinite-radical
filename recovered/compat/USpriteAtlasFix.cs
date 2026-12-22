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

        // Mesh.set_vertices / set_uv / set_triangles copy immediately into native mesh storage,
        // so static 4-vertex scratch buffers avoid per-frame managed array allocations.
        static readonly Vector3[] s_Verts = new Vector3[4];
        static readonly Vector2[] s_UVs = new Vector2[4];
        static readonly int[] s_Triangles = new int[] { 0, 1, 2, 2, 3, 0 };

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
    }
}
