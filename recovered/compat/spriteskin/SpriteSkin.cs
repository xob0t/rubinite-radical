// A managed stand-in for com.unity.2d.animation's SpriteSkin (Unity.2D.Animation.Runtime), the port's replacement for
// that assembly. Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t) tools/downgrade/standins/SpriteSkin.cs.
//
// The package deforms skinned sprites in Burst jobs over Unity.Collections, which the port drops. Rubinite has 12
// SpriteSkins, all QueenLevel's WhiteLine: a 16 by 0.08 unit line (sprite Layer1) on a chain of 89 bones that the
// game's ChainBones swings every frame. This one deforms on the CPU in LateUpdate, after the scripts and animators
// moved the bones: each vertex is the weighted sum of its bones' (this transform's world-to-local x the bone's
// local-to-world x the bone's bind pose) applied to the vertex at rest, as the package's CPU path does.
//
// Radical has no deformable buffer for a SpriteRenderer, so the deformed mesh is drawn by a MeshRenderer on a child
// ("SpriteSkin mesh"), which takes the SpriteRenderer's material, property block, sprite texture, colour, sorting
// layer and order, layer and enabled state every frame; the SpriteRenderer itself is kept on but not drawn (forceRenderingOff), so
// the scripts and clips that animate it still do. Not copied: the SpriteRenderer's flipX/flipY and its mask
// interaction (SpriteMask); none of Rubinite's 12 skinned renderers uses either.
//
// The mesh is deformed again only when a bone matrix changed since the last deform (ChainBones swings the strings
// every frame while they move, but they hang still for long stretches). With m_AlwaysUpdate off, as in the package,
// a skin no camera sees isn't deformed (its last deformed bounds against each camera's view); Rubinite's are all on.
//
// The skin (rest vertices, UVs, triangles, bind poses and weights) is in the Sprite asset, which Radical's managed
// API doesn't expose: tools/spriteskin/skin_rules.py writes it at port build time to skins.tsv, read from
// RUBINITE_SPRITESKIN (a folder) or StreamingAssets/RubSpriteSkin. Without it the sprite draws as it is, undeformed.

using System;
using System.Collections.Generic;
using System.IO;

namespace UnityEngine.U2D.Animation
{
    [DisallowMultipleComponent]
    public sealed class SpriteSkin : MonoBehaviour
    {
        [SerializeField] Transform m_RootBone;
        [SerializeField] Transform[] m_BoneTransforms = new Transform[0];
        [SerializeField] Bounds m_Bounds = new Bounds();
        [SerializeField] bool m_AlwaysUpdate = true;
        [SerializeField] bool m_AutoRebind;

        SpriteRenderer m_Renderer;
        Sprite m_BoundSprite;
        Skin m_Skin;
        Matrix4x4[] m_Pose;
        Matrix4x4[] m_LastPose;
        bool m_HasPose;
        Vector3[] m_Deformed;
        Color32[] m_Colors;
        Color32 m_Color;
        Mesh m_Mesh;
        GameObject m_Child;
        MeshRenderer m_MeshRenderer;
        MaterialPropertyBlock m_Block;

        public Transform rootBone { get { return m_RootBone; } set { m_RootBone = value; } }
        public Transform[] boneTransforms { get { return m_BoneTransforms; } set { m_BoneTransforms = value ?? new Transform[0]; } }
        public bool alwaysUpdate { get { return m_AlwaysUpdate; } set { m_AlwaysUpdate = value; } }
        public bool autoRebind { get { return m_AutoRebind; } set { m_AutoRebind = value; } }
        // The serialized bounds of the deformed sprite (the package culls by them); the drawn mesh recomputes its own.
        public Bounds bounds { get { return m_Bounds; } }

        void OnEnable()
        {
            m_Renderer = GetComponent<SpriteRenderer>();
            m_BoundSprite = null;
        }

        void OnDisable()
        {
            if (m_MeshRenderer != null) m_MeshRenderer.enabled = false;
            if (m_Renderer != null) m_Renderer.forceRenderingOff = false;
        }

        void OnDestroy()
        {
            if (m_Child != null) Destroy(m_Child);
            if (m_Mesh != null) Destroy(m_Mesh);
        }

        void LateUpdate()
        {
            if (m_Renderer == null) return;
            Sprite sprite = m_Renderer.sprite;
            if (sprite != m_BoundSprite) Bind(sprite);
            if (m_Skin == null) return;
            if (!m_Renderer.enabled)
            {
                m_MeshRenderer.enabled = false;
                return;
            }
            if (!m_AlwaysUpdate && m_HasPose && !SeenByACamera())
            {
                Mirror(sprite);
                return;
            }
            int bones = m_Skin.bones;
            Matrix4x4 toLocal = transform.worldToLocalMatrix;
            bool changed = !m_HasPose;
            bool carry = CarryChain();
            Matrix4x4 world = Matrix4x4.identity;
            for (int b = 0; b < bones; b++)
            {
                Transform bone = m_BoneTransforms[b];
                if (bone == null) { Unbind(); return; }
                // A bone whose parent is the bone before it: its world matrix is that one's times its local TRS, not
                // another walk to the root (the chain's bones are nested 89 deep). Same matrix within float rounding.
                if (carry && b > 0 && bone.parent == m_BoneTransforms[b - 1])
                    world = world * Trs(bone.localPosition, bone.localRotation, bone.localScale);
                else
                    world = bone.localToWorldMatrix;
                m_Pose[b] = toLocal * world * m_Skin.bindPoses[b];
                if (!changed && m_Pose[b] != m_LastPose[b]) changed = true;
            }
            if (!changed)
            {
                Mirror(sprite);
                return;
            }
            Array.Copy(m_Pose, m_LastPose, bones);
            m_HasPose = true;
            Vector3[] rest = m_Skin.positions;
            float[] weights = m_Skin.weights;
            int[] indices = m_Skin.boneIndices;
            for (int i = 0; i < rest.Length; i++)
            {
                int k = i * 4;
                Vector3 sum = Vector3.zero;
                for (int j = 0; j < 4; j++)
                {
                    float w = weights[k + j];
                    if (w > 0f) sum += m_Pose[indices[k + j]].MultiplyPoint3x4(rest[i]) * w;
                }
                m_Deformed[i] = sum;
            }
            m_Mesh.vertices = m_Deformed;
            m_Mesh.RecalculateBounds();
            Mirror(sprite);
        }

        // Matrix4x4.TRS in managed code (Unity's is an engine call): translation, then rotation, then scale.
        static Matrix4x4 Trs(Vector3 t, Quaternion q, Vector3 s)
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

        // RUBINITE_CHAIN_BONES (RADICAL_GAME_CHAIN_BONES), on by default on the Vita only, as RubCompat.VitaChainBones:
        // the bone matrices carried down a chain of nested bones instead of one walk to the root per bone.
        static int s_Carry;
        static bool CarryChain()
        {
            if (s_Carry == 0)
            {
                bool on = false;
                try { on = string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase); }
                catch { on = false; }
                string v = Environment.GetEnvironmentVariable("RUBINITE_CHAIN_BONES");
                if (string.IsNullOrEmpty(v)) v = Environment.GetEnvironmentVariable("RADICAL_GAME_CHAIN_BONES");
                if (!string.IsNullOrEmpty(v))
                {
                    string t = v.Trim().ToLowerInvariant();
                    if (t == "1" || t == "on" || t == "true" || t == "yes") on = true;
                    else if (t == "0" || t == "off" || t == "false" || t == "no") on = false;
                }
                s_Carry = on ? 1 : 2;
            }
            return s_Carry == 1;
        }

        // Whether the last deformed mesh's bounds overlap the view of a camera that draws this layer.
        bool SeenByACamera()
        {
            Bounds b = m_MeshRenderer.bounds;
            Vector3 min = b.min, max = b.max;
            foreach (Camera cam in Camera.allCameras)
            {
                if (cam == null || (cam.cullingMask & (1 << gameObject.layer)) == 0) continue;
                float x0 = float.MaxValue, y0 = float.MaxValue, x1 = float.MinValue, y1 = float.MinValue, z1 = float.MinValue;
                for (int i = 0; i < 8; i++)
                {
                    var corner = new Vector3((i & 1) != 0 ? max.x : min.x, (i & 2) != 0 ? max.y : min.y, (i & 4) != 0 ? max.z : min.z);
                    Vector3 v = cam.WorldToViewportPoint(corner);
                    x0 = Mathf.Min(x0, v.x); x1 = Mathf.Max(x1, v.x);
                    y0 = Mathf.Min(y0, v.y); y1 = Mathf.Max(y1, v.y);
                    z1 = Mathf.Max(z1, v.z);
                }
                if (z1 > 0f && x1 >= 0f && x0 <= 1f && y1 >= 0f && y0 <= 1f) return true;
            }
            return false;
        }

        // The MeshRenderer draws as the SpriteRenderer would: same material, block, texture, colour, sorting, layer.
        void Mirror(Sprite sprite)
        {
            Color32 color = m_Renderer.color;
            if (color.r != m_Color.r || color.g != m_Color.g || color.b != m_Color.b || color.a != m_Color.a)
            {
                m_Color = color;
                for (int i = 0; i < m_Colors.Length; i++) m_Colors[i] = color;
                m_Mesh.colors32 = m_Colors;
            }
            m_MeshRenderer.sharedMaterial = m_Renderer.sharedMaterial;
            m_Renderer.GetPropertyBlock(m_Block);
            if (sprite.texture != null) m_Block.SetTexture("_MainTex", sprite.texture);
            m_MeshRenderer.SetPropertyBlock(m_Block);
            m_MeshRenderer.sortingLayerID = m_Renderer.sortingLayerID;
            m_MeshRenderer.sortingOrder = m_Renderer.sortingOrder;
            m_Child.layer = gameObject.layer;
            m_MeshRenderer.enabled = true;
            m_Renderer.forceRenderingOff = true;
        }

        void Bind(Sprite sprite)
        {
            m_BoundSprite = sprite;
            Unbind();
            if (sprite == null) return;
            Skin skin = Skin.For(sprite);
            if (skin == null || skin.bones > m_BoneTransforms.Length) return;
            m_Skin = skin;
            m_Pose = new Matrix4x4[skin.bones];
            m_LastPose = new Matrix4x4[skin.bones];
            m_HasPose = false;
            m_Deformed = new Vector3[skin.positions.Length];
            m_Colors = new Color32[skin.positions.Length];
            m_Color = new Color32(0, 0, 0, 0);
            if (m_Mesh == null)
            {
                m_Mesh = new Mesh();
                m_Mesh.name = "SpriteSkin " + sprite.name;
                m_Mesh.MarkDynamic();
            }
            m_Mesh.Clear();
            m_Mesh.vertices = skin.positions;
            m_Mesh.uv = skin.uvs;
            m_Mesh.colors32 = m_Colors;
            m_Mesh.triangles = skin.triangles;
            if (m_Child == null)
            {
                m_Child = new GameObject("SpriteSkin mesh");
                m_Child.transform.SetParent(transform, false);
                m_Child.AddComponent<MeshFilter>().sharedMesh = m_Mesh;
                m_MeshRenderer = m_Child.AddComponent<MeshRenderer>();
                m_Block = new MaterialPropertyBlock();
            }
            m_MeshRenderer.enabled = false;
        }

        void Unbind()
        {
            m_Skin = null;
            if (m_MeshRenderer != null) m_MeshRenderer.enabled = false;
            if (m_Renderer != null) m_Renderer.forceRenderingOff = false;
        }

        // A skinned sprite's skin from skins.tsv, by sprite name and vertex count.
        sealed class Skin
        {
            public int bones;
            public Vector3[] positions;
            public Vector2[] uvs;
            public int[] triangles;
            public Matrix4x4[] bindPoses;
            public float[] weights;
            public int[] boneIndices;

            static Dictionary<string, Skin> s_Skins;

            public static Skin For(Sprite sprite)
            {
                if (s_Skins == null) s_Skins = Load();
                Skin s;
                return s_Skins.TryGetValue(sprite.name, out s) ? s : null;
            }

            static Dictionary<string, Skin> Load()
            {
                var skins = new Dictionary<string, Skin>(StringComparer.Ordinal);
                string folder = Environment.GetEnvironmentVariable("RUBINITE_SPRITESKIN");
                if (string.IsNullOrEmpty(folder) || !File.Exists(System.IO.Path.Combine(folder, "skins.tsv")))
                    folder = System.IO.Path.Combine(Application.streamingAssetsPath, "RubSpriteSkin");
                string table = System.IO.Path.Combine(folder, "skins.tsv");
                if (!File.Exists(table))
                {
                    Debug.Log("SpriteSkin: no skins (skins.tsv): skinned sprites draw undeformed");
                    return skins;
                }
                foreach (string line in File.ReadAllLines(table))
                {
                    string[] f = line.Split('\t');
                    if (f.Length < 10 || f[0] != "sprite") continue;
                    int vertices = int.Parse(f[2]);
                    var s = new Skin { bones = int.Parse(f[3]) };
                    float[] p = Floats(f[4]), uv = Floats(f[5]), bp = Floats(f[7]);
                    s.positions = new Vector3[vertices];
                    s.uvs = new Vector2[vertices];
                    for (int i = 0; i < vertices; i++)
                    {
                        s.positions[i] = new Vector3(p[3 * i], p[3 * i + 1], p[3 * i + 2]);
                        s.uvs[i] = new Vector2(uv[2 * i], uv[2 * i + 1]);
                    }
                    s.triangles = Ints(f[6]);
                    s.bindPoses = new Matrix4x4[s.bones];
                    for (int b = 0; b < s.bones; b++)
                    {
                        var m = new Matrix4x4();
                        for (int r = 0; r < 4; r++)
                            for (int c = 0; c < 4; c++)
                                m[r, c] = bp[b * 16 + r * 4 + c];
                        s.bindPoses[b] = m;
                    }
                    s.weights = Floats(f[8]);
                    s.boneIndices = Ints(f[9]);
                    if (s.weights.Length != vertices * 4 || s.boneIndices.Length != vertices * 4) continue;
                    bool ok = true;
                    foreach (int b in s.boneIndices) if (b < 0 || b >= s.bones) { ok = false; break; }
                    if (ok) skins[f[1]] = s;
                }
                Debug.Log("SpriteSkin: " + skins.Count + " skinned sprites from " + table);
                return skins;
            }

            static float[] Floats(string s)
            {
                string[] parts = s.Split(',');
                var v = new float[parts.Length];
                for (int i = 0; i < parts.Length; i++)
                    v[i] = float.Parse(parts[i], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture);
                return v;
            }

            static int[] Ints(string s)
            {
                string[] parts = s.Split(',');
                var v = new int[parts.Length];
                for (int i = 0; i < parts.Length; i++) v[i] = int.Parse(parts[i]);
                return v;
            }
        }
    }
}

namespace Radical
{
    // The engine's target ("vita", "pc", ...): Radical's icall, as RubCompat declares it.
    static class Runtime
    {
        [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.InternalCall)]
        public static extern string Target();
    }
}
