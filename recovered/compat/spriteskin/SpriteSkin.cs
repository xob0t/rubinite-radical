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
// the scripts and clips that animate it still do.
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
            int bones = m_Skin.bones;
            Matrix4x4 toLocal = transform.worldToLocalMatrix;
            for (int b = 0; b < bones; b++)
            {
                Transform bone = m_BoneTransforms[b];
                if (bone == null) { Unbind(); return; }
                m_Pose[b] = toLocal * bone.localToWorldMatrix * m_Skin.bindPoses[b];
            }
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
