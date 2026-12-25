// A managed stand-in for com.unity.2d.animation's SpriteSkin (Unity.2D.Animation.Runtime), the port's replacement for
// that assembly. Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t) tools/downgrade/standins/SpriteSkin.cs.
//
// The package deforms skinned sprites in Burst jobs over Unity.Collections, which the port drops. Rubinite has 12
// SpriteSkins, all QueenLevel's WhiteLine: a 16 by 0.08 unit line (sprite Layer1) on a chain of 89 bones that the
// game's ChainBones swings every frame. This one deforms on the CPU in LateUpdate, after the scripts and animators
// moved the bones: each vertex is the weighted sum of its bones' (this transform's world-to-local x the bone's
// local-to-world x the bone's bind pose) applied to the vertex at rest, as the package's CPU path does.
//
// Fast paths:
// - When RubCompat.VitaChainBones ran its 2D planar fast path on the same frame and spot-checks confirm no Animator or
//   script altered the bones between Update and LateUpdate, SpriteSkin reuses those 2D world affine bone transforms
//   directly (adjusting in O(1) if the chain's root moved in between) with zero per-bone Transform icalls.
// - Planar 2D sprites use 6-float 2D affine bone poses and pre-bucketed 1-weight / 2-weight / N-weight skinning loops
//   (no per-vertex zero-weight branches, no 64-byte Matrix4x4 struct copies, zero per-frame allocations). Any non-planar
//   3D bone, bindpose, or transform falls back seamlessly to the full 4x4 Matrix4x4 3D path.
// - Mesh.vertices already recalculates bounds natively on upload (MeshUpdateFlags.Default), so the redundant
//   RecalculateBounds() icall is omitted. Mirror() caches Shader.PropertyToID("_MainTex") and gates MaterialPropertyBlock
//   and MeshRenderer property writes on actual change.
//
// The skin (rest vertices, UVs, triangles, bind poses and weights) is in the Sprite asset, which Radical's managed
// API doesn't expose: tools/spriteskin/skin_rules.py writes it at port build time to skins.tsv, read from
// RUBINITE_SPRITESKIN (a folder) or StreamingAssets/RubSpriteSkin. Without it the sprite draws as it is, undeformed.

using System;
using System.Collections.Generic;
using System.IO;
using RubCompat;

namespace UnityEngine.U2D.Animation
{
    [DisallowMultipleComponent]
    public sealed class SpriteSkin : MonoBehaviour
    {
        const float kPlanarEps = 1e-6f;
        const float kPlaneZEps = 1e-5f;
        const float kPoseEps = 1e-5f;

        static int s_MainTexId;

        [SerializeField] Transform m_RootBone;
        [SerializeField] Transform[] m_BoneTransforms = new Transform[0];
        [SerializeField] Bounds m_Bounds = new Bounds();
        [SerializeField] bool m_AlwaysUpdate = true;
        [SerializeField] bool m_AutoRebind;

        SpriteRenderer m_Renderer;
        Sprite m_BoundSprite;
        Skin m_Skin;

        // 2D affine pose buffers (6 floats per bone: [a, b, tx, c, d, ty]).
        float[] m_Pose2D;
        float[] m_LastPose2D;
        bool m_HasPose2D;
        float m_LastZConst;

        // Handoff fast-skip state (m_HandoffBoneMap maps m_BoneTransforms[b] -> ChainState.bones[idx]).
        int m_HandoffSlot = -1;
        int[] m_HandoffBoneMap;
        bool m_LastFromHandoff;
        int m_LastPoseVersion;
        float m_LastM0, m_LastM1, m_LastM2, m_LastM3, m_LastM4, m_LastM5;

        // 3D fallback pose buffers (allocated lazily only if a 3D fallback occurs).
        Matrix4x4[] m_Pose3D;
        Matrix4x4[] m_LastPose3D;
        bool m_HasPose3D;

        Vector3[] m_Deformed;
        bool m_LastFlipX;
        bool m_LastFlipY;
        bool m_TrianglesFlipped;
        Color32[] m_Colors;
        Color32 m_Color;
        bool m_HasColor;
        Mesh m_Mesh;
        GameObject m_Child;
        MeshRenderer m_MeshRenderer;
        MaterialPropertyBlock m_Block;

        // Cached Mirror() state to avoid redundant MeshRenderer / MaterialPropertyBlock icalls.
        bool m_MirrorValid;
        Material m_LastMaterial;
        Texture m_LastTexture;
        bool m_BlockInitialized;
        bool m_HadSourceBlock;
        int m_LastSortingLayer;
        int m_LastSortingOrder;
        int m_LastLayer;
        bool m_MeshEnabled;
        bool m_ForceOffSet;

        public Transform rootBone { get { return m_RootBone; } set { m_RootBone = value; } }
        public Transform[] boneTransforms
        {
            get { return m_BoneTransforms; }
            set
            {
                m_BoneTransforms = value ?? new Transform[0];
                m_HandoffSlot = -1;
                m_HandoffBoneMap = null;
                m_HasPose2D = false;
                m_HasPose3D = false;
                m_LastFromHandoff = false;
            }
        }
        public bool alwaysUpdate { get { return m_AlwaysUpdate; } set { m_AlwaysUpdate = value; } }
        public bool autoRebind { get { return m_AutoRebind; } set { m_AutoRebind = value; } }
        // The serialized bounds of the deformed sprite (the package culls by them); the drawn mesh recomputes its own.
        public Bounds bounds { get { return m_Bounds; } }

        void OnEnable()
        {
            m_Renderer = GetComponent<SpriteRenderer>();
            m_BoundSprite = null;
            ResetMirrorCache();
        }

        void OnDisable()
        {
            if (m_MeshRenderer != null) m_MeshRenderer.enabled = false;
            if (m_Renderer != null) m_Renderer.forceRenderingOff = false;
            ResetMirrorCache();
        }

        void OnDestroy()
        {
            if (m_Child != null) Destroy(m_Child);
            if (m_Mesh != null) Destroy(m_Mesh);
        }

        void ResetMirrorCache()
        {
            m_MirrorValid = false;
            m_HasColor = false;
            m_LastMaterial = null;
            m_LastTexture = null;
            m_BlockInitialized = false;
            m_HadSourceBlock = false;
            m_MeshEnabled = false;
            m_ForceOffSet = false;
        }

        static bool MatrixExactEqual(ref Matrix4x4 a, ref Matrix4x4 b)
        {
            return a.m00 == b.m00 && a.m01 == b.m01 && a.m02 == b.m02 && a.m03 == b.m03 &&
                   a.m10 == b.m10 && a.m11 == b.m11 && a.m12 == b.m12 && a.m13 == b.m13 &&
                   a.m20 == b.m20 && a.m21 == b.m21 && a.m22 == b.m22 && a.m23 == b.m23 &&
                   a.m30 == b.m30 && a.m31 == b.m31 && a.m32 == b.m32 && a.m33 == b.m33;
        }

        void LateUpdate()
        {
            if (m_Renderer == null) return;
            Sprite sprite = m_Renderer.sprite;
            if (sprite != m_BoundSprite) Bind(sprite);
            if (m_Skin == null) return;
            if (!m_Renderer.enabled)
            {
                if (m_MeshRenderer != null && (m_MeshEnabled || !m_MirrorValid))
                {
                    m_MeshRenderer.enabled = false;
                    m_MeshEnabled = false;
                }
                return;
            }
            if (!m_AlwaysUpdate && (m_HasPose2D || m_HasPose3D) && !SeenByACamera())
            {
                Mirror(sprite);
                return;
            }

            int bones = m_Skin.bones;
            if (m_BoneTransforms == null || bones > m_BoneTransforms.Length)
            {
                Unbind();
                return;
            }

            Matrix4x4 toLocal = transform.worldToLocalMatrix;
            bool carry = VitaChainBones.IsEnabled();
            bool flipX = m_Renderer.flipX;
            bool flipY = m_Renderer.flipY;

            if (m_Skin.isPlanar2D && RubCompat.VitaChainBones.IsPlanarMatrix(ref toLocal))
            {
                if (carry && TryUpdateFromHandoff2D(bones, ref toLocal, flipX, flipY))
                {
                    Mirror(sprite);
                    return;
                }
                int res2D = TryUpdateWalk2D(bones, ref toLocal, carry, flipX, flipY);
                if (res2D > 0)
                {
                    Mirror(sprite);
                    return;
                }
                if (res2D < 0) return; // destroyed bone -> Unbind() already called
            }

            if (!UpdatePose3D(bones, ref toLocal, carry, flipX, flipY)) return;
            Mirror(sprite);
        }

        void SyncFlipTriangles(bool flipX, bool flipY)
        {
            bool wantFlipped = flipX != flipY;
            if (wantFlipped == m_TrianglesFlipped) return;
            m_TrianglesFlipped = wantFlipped;
            m_Mesh.triangles = wantFlipped ? m_Skin.FlippedTriangles() : m_Skin.triangles;
        }

        unsafe bool TryUpdateFromHandoff2D(int bones, ref Matrix4x4 toLocal, bool flipX, bool flipY)
        {
            float[] world2D;
            Transform handoffRoot;
            Matrix4x4 handoffRootWorld;
            float planeZ;
            int poseVersion;
            bool boneMapChanged;
            if (!VitaChainBones.TryGetPose2D(m_BoneTransforms, bones, ref m_HandoffSlot, ref m_HandoffBoneMap,
                                             out world2D, out handoffRoot, out handoffRootWorld,
                                             out planeZ, out poseVersion, out boneMapChanged))
            {
                return false;
            }

            // Compute M = toLocal2D * curRoot2D * inv(handoffRoot2D) in 2D affine form.
            float ma = toLocal.m00, mb = toLocal.m01, mtx = toLocal.m03;
            float mc = toLocal.m10, md = toLocal.m11, mty = toLocal.m13;
            float curPlaneZ = planeZ;

            if (handoffRoot != null)
            {
                Matrix4x4 curRootWorld = handoffRoot.localToWorldMatrix;
                if (!MatrixExactEqual(ref curRootWorld, ref handoffRootWorld))
                {
                    if (!RubCompat.VitaChainBones.IsPlanarMatrix(ref curRootWorld)) return false;
                    float ha = handoffRootWorld.m00, hb = handoffRootWorld.m01, htx = handoffRootWorld.m03;
                    float hc = handoffRootWorld.m10, hd = handoffRootWorld.m11, hty = handoffRootWorld.m13;
                    float det = ha * hd - hb * hc;
                    if (Mathf.Abs(det) <= 1e-10f) return false;
                    float invDet = 1f / det;
                    float ia = hd * invDet, ib = -hb * invDet;
                    float ic = -hc * invDet, id = ha * invDet;
                    float itx = -(ia * htx + ib * hty);
                    float ity = -(ic * htx + id * hty);

                    float ca = curRootWorld.m00, cb = curRootWorld.m01, ctx = curRootWorld.m03;
                    float cc = curRootWorld.m10, cd = curRootWorld.m11, cty = curRootWorld.m13;
                    float da = ca * ia + cb * ic;
                    float db = ca * ib + cb * id;
                    float dtx = ca * itx + cb * ity + ctx;
                    float dc = cc * ia + cd * ic;
                    float dd = cc * ib + cd * id;
                    float dty = cc * itx + cd * ity + cty;

                    float nma = ma * da + mb * dc;
                    float nmb = ma * db + mb * dd;
                    float nmtx = ma * dtx + mb * dty + mtx;
                    float nmc = mc * da + md * dc;
                    float nmd = mc * db + md * dd;
                    float nmty = mc * dtx + md * dty + mty;
                    ma = nma; mb = nmb; mtx = nmtx;
                    mc = nmc; md = nmd; mty = nmty;
                    curPlaneZ = curRootWorld.m23;
                }
            }

            float zConst = toLocal.m22 * curPlaneZ + toLocal.m23;
            bool flipChanged = (flipX != m_LastFlipX || flipY != m_LastFlipY);

            // O(1) sleep check: neither the chain's world poses, bone permutation, flip state, nor root-to-local transform changed.
            if (!boneMapChanged && !flipChanged && m_HasPose2D && m_LastFromHandoff && poseVersion == m_LastPoseVersion &&
                Mathf.Abs(zConst - m_LastZConst) <= kPoseEps &&
                Mathf.Abs(ma - m_LastM0) <= kPoseEps && Mathf.Abs(mb - m_LastM1) <= kPoseEps &&
                Mathf.Abs(mtx - m_LastM2) <= kPoseEps && Mathf.Abs(mc - m_LastM3) <= kPoseEps &&
                Mathf.Abs(md - m_LastM4) <= kPoseEps && Mathf.Abs(mty - m_LastM5) <= kPoseEps)
            {
                return true;
            }

            bool changed = boneMapChanged || flipChanged || !m_HasPose2D || Mathf.Abs(zConst - m_LastZConst) > kPoseEps;

            fixed (float* pose = m_Pose2D, last = m_LastPose2D, bp = m_Skin.bindPoses2D, w2 = world2D)
            fixed (int* bmap = m_HandoffBoneMap)
            {
                for (int b = 0; b < bones; b++)
                {
                    int wo = bmap[b] * 6;
                    float wa = w2[wo], wb = w2[wo + 1], wtx = w2[wo + 2];
                    float wc = w2[wo + 3], wd = w2[wo + 4], wty = w2[wo + 5];

                    // localBone = M * world2D[bmap[b]]
                    float la = ma * wa + mb * wc;
                    float lb = ma * wb + mb * wd;
                    float ltx = ma * wtx + mb * wty + mtx;
                    float lc = mc * wa + md * wc;
                    float ld = mc * wb + md * wd;
                    float lty = mc * wtx + md * wty + mty;

                    // pose[b] = localBone * bindPose2D[b]
                    int o = b * 6;
                    float ba = bp[o], bb = bp[o + 1], btx = bp[o + 2];
                    float bc = bp[o + 3], bd = bp[o + 4], bty = bp[o + 5];

                    float pa = la * ba + lb * bc;
                    float pb = la * bb + lb * bd;
                    float ptx = la * btx + lb * bty + ltx;
                    float pc = lc * ba + ld * bc;
                    float pd = lc * bb + ld * bd;
                    float pty = lc * btx + ld * bty + lty;

                    pose[o] = pa; pose[o + 1] = pb; pose[o + 2] = ptx;
                    pose[o + 3] = pc; pose[o + 4] = pd; pose[o + 5] = pty;

                    if (!changed)
                    {
                        float d0 = pa - last[o], d1 = pb - last[o + 1], d2 = ptx - last[o + 2];
                        float d3 = pc - last[o + 3], d4 = pd - last[o + 4], d5 = pty - last[o + 5];
                        if (d0 > kPoseEps || d0 < -kPoseEps || d1 > kPoseEps || d1 < -kPoseEps ||
                            d2 > kPoseEps || d2 < -kPoseEps || d3 > kPoseEps || d3 < -kPoseEps ||
                            d4 > kPoseEps || d4 < -kPoseEps || d5 > kPoseEps || d5 < -kPoseEps)
                        {
                            changed = true;
                        }
                    }
                }
            }

            m_LastFromHandoff = true;
            m_LastPoseVersion = poseVersion;
            m_LastM0 = ma; m_LastM1 = mb; m_LastM2 = mtx;
            m_LastM3 = mc; m_LastM4 = md; m_LastM5 = mty;

            if (!changed) return true;

            CommitSkin2D(bones, zConst, flipX, flipY);
            return true;
        }

        // Returns 1 on 2D success, 0 to fall back to 3D, -1 if a bone was destroyed (Unbind already called).
        unsafe int TryUpdateWalk2D(int bones, ref Matrix4x4 toLocal, bool carry, bool flipX, bool flipY)
        {
            Transform[] bt = m_BoneTransforms;
            float ta = toLocal.m00, tb = toLocal.m01, ttx = toLocal.m03;
            float tc = toLocal.m10, td = toLocal.m11, tty = toLocal.m13;

            float wa = 1f, wb = 0f, wtx = 0f;
            float wc = 0f, wd = 1f, wty = 0f;
            float planeZ = 0f;
            bool hasPlaneZ = false;
            bool changed = !m_HasPose2D || flipX != m_LastFlipX || flipY != m_LastFlipY;

            fixed (float* pose = m_Pose2D, last = m_LastPose2D, bp = m_Skin.bindPoses2D)
            {
                Transform prevBone = null;
                for (int b = 0; b < bones; b++)
                {
                    Transform bone = bt[b];
                    if (bone == null) { Unbind(); return -1; }

                    if (carry && b > 0 && ReferenceEquals(bone.parent, prevBone))
                    {
                        Vector3 lp;
                        Quaternion lr;
                        bone.GetLocalPositionAndRotation(out lp, out lr);
                        if (Mathf.Abs(lp.z) > kPlanarEps || !RubCompat.VitaChainBones.IsPureZRotation(ref lr)) return 0;
                        Vector3 ls = bone.localScale;
                        float z = lr.z, wq = lr.w;
                        float n2 = z * z + wq * wq;
                        float rc = 1f, rs = 0f;
                        if (n2 > 1e-10f)
                        {
                            float inv = 1f / n2;
                            rc = (wq * wq - z * z) * inv;
                            rs = (2f * z * wq) * inv;
                        }
                        float ntx = wa * lp.x + wb * lp.y + wtx;
                        float nty = wc * lp.x + wd * lp.y + wty;
                        float l00 = rc * ls.x, l10 = rs * ls.x;
                        float l01 = -rs * ls.y, l11 = rc * ls.y;
                        float na = wa * l00 + wb * l10;
                        float nb = wa * l01 + wb * l11;
                        float nc = wc * l00 + wd * l10;
                        float nd = wc * l01 + wd * l11;
                        wa = na; wb = nb; wtx = ntx;
                        wc = nc; wd = nd; wty = nty;
                    }
                    else
                    {
                        Matrix4x4 world = bone.localToWorldMatrix;
                        if (!RubCompat.VitaChainBones.IsPlanarMatrix(ref world)) return 0;
                        if (!hasPlaneZ) { planeZ = world.m23; hasPlaneZ = true; }
                        else if (Mathf.Abs(world.m23 - planeZ) > kPlaneZEps) return 0;
                        wa = world.m00; wb = world.m01; wtx = world.m03;
                        wc = world.m10; wd = world.m11; wty = world.m13;
                    }
                    prevBone = bone;

                    // localBone = toLocal2D * world2D
                    float la = ta * wa + tb * wc;
                    float lb = ta * wb + tb * wd;
                    float ltx = ta * wtx + tb * wty + ttx;
                    float lc = tc * wa + td * wc;
                    float ld = tc * wb + td * wd;
                    float lty = tc * wtx + td * wty + tty;

                    int o = b * 6;
                    float ba = bp[o], bb = bp[o + 1], btx = bp[o + 2];
                    float bc = bp[o + 3], bd = bp[o + 4], bty = bp[o + 5];

                    float pa = la * ba + lb * bc;
                    float pb = la * bb + lb * bd;
                    float ptx = la * btx + lb * bty + ltx;
                    float pc = lc * ba + ld * bc;
                    float pd = lc * bb + ld * bd;
                    float pty = lc * btx + ld * bty + lty;

                    pose[o] = pa; pose[o + 1] = pb; pose[o + 2] = ptx;
                    pose[o + 3] = pc; pose[o + 4] = pd; pose[o + 5] = pty;

                    if (!changed)
                    {
                        float d0 = pa - last[o], d1 = pb - last[o + 1], d2 = ptx - last[o + 2];
                        float d3 = pc - last[o + 3], d4 = pd - last[o + 4], d5 = pty - last[o + 5];
                        if (d0 > kPoseEps || d0 < -kPoseEps || d1 > kPoseEps || d1 < -kPoseEps ||
                            d2 > kPoseEps || d2 < -kPoseEps || d3 > kPoseEps || d3 < -kPoseEps ||
                            d4 > kPoseEps || d4 < -kPoseEps || d5 > kPoseEps || d5 < -kPoseEps)
                        {
                            changed = true;
                        }
                    }
                }
            }

            m_LastFromHandoff = false;
            float zConst = toLocal.m22 * planeZ + toLocal.m23;
            if (!changed && Mathf.Abs(zConst - m_LastZConst) <= kPoseEps) return 1;

            CommitSkin2D(bones, zConst, flipX, flipY);
            return 1;
        }

        unsafe void CommitSkin2D(int bones, float zConst, bool flipX, bool flipY)
        {
            Array.Copy(m_Pose2D, m_LastPose2D, bones * 6);
            m_HasPose2D = true;
            m_HasPose3D = false;
            m_LastZConst = zConst;

            Skin s = m_Skin;
            Vector3[] dstArr = m_Deformed;
            int n1 = s.v1Idx.Length;
            int n2 = s.v2Idx.Length;
            int nN = s.vNIdx.Length;

            fixed (float* p = m_Pose2D, rx = s.restX, ry = s.restY)
            fixed (Vector3* dst = dstArr)
            {
                // 1-weight vertices (152/202 in Rubinite's WhiteLine).
                if (n1 > 0)
                {
                    fixed (int* v1Idx = s.v1Idx, v1Bone = s.v1Bone)
                    {
                        if (s.v1UnitWeight)
                        {
                            for (int k = 0; k < n1; k++)
                            {
                                int vi = v1Idx[k];
                                int bo = v1Bone[k] * 6;
                                float vx = rx[vi], vy = ry[vi];
                                dst[vi].x = p[bo] * vx + p[bo + 1] * vy + p[bo + 2];
                                dst[vi].y = p[bo + 3] * vx + p[bo + 4] * vy + p[bo + 5];
                                dst[vi].z = zConst;
                            }
                        }
                        else
                        {
                            fixed (float* v1W = s.v1Weight)
                            {
                                for (int k = 0; k < n1; k++)
                                {
                                    int vi = v1Idx[k];
                                    int bo = v1Bone[k] * 6;
                                    float vx = rx[vi], vy = ry[vi], w = v1W[k];
                                    dst[vi].x = (p[bo] * vx + p[bo + 1] * vy + p[bo + 2]) * w;
                                    dst[vi].y = (p[bo + 3] * vx + p[bo + 4] * vy + p[bo + 5]) * w;
                                    dst[vi].z = zConst * w;
                                }
                            }
                        }
                    }
                }

                // 2-weight vertices (50/202 in Rubinite's WhiteLine).
                if (n2 > 0)
                {
                    fixed (int* v2Idx = s.v2Idx, v2B0 = s.v2Bone0, v2B1 = s.v2Bone1)
                    fixed (float* v2W0 = s.v2W0, v2W1 = s.v2W1)
                    {
                        for (int k = 0; k < n2; k++)
                        {
                            int vi = v2Idx[k];
                            int bo0 = v2B0[k] * 6, bo1 = v2B1[k] * 6;
                            float w0 = v2W0[k], w1 = v2W1[k];
                            float vx = rx[vi], vy = ry[vi];
                            dst[vi].x = (p[bo0] * vx + p[bo0 + 1] * vy + p[bo0 + 2]) * w0 +
                                        (p[bo1] * vx + p[bo1 + 1] * vy + p[bo1 + 2]) * w1;
                            dst[vi].y = (p[bo0 + 3] * vx + p[bo0 + 4] * vy + p[bo0 + 5]) * w0 +
                                        (p[bo1 + 3] * vx + p[bo1 + 4] * vy + p[bo1 + 5]) * w1;
                            dst[vi].z = zConst * (w0 + w1);
                        }
                    }
                }

                // 3/4-weight (or 0-weight) vertices fallback.
                if (nN > 0)
                {
                    fixed (int* vNIdx = s.vNIdx, indices = s.boneIndices)
                    fixed (float* weights = s.weights)
                    {
                        for (int k = 0; k < nN; k++)
                        {
                            int vi = vNIdx[k];
                            int baseK = vi * 4;
                            float vx = rx[vi], vy = ry[vi];
                            float sx = 0f, sy = 0f, sw = 0f;
                            for (int j = 0; j < 4; j++)
                            {
                                float w = weights[baseK + j];
                                if (w > 0f)
                                {
                                    int bo = indices[baseK + j] * 6;
                                    sx += (p[bo] * vx + p[bo + 1] * vy + p[bo + 2]) * w;
                                    sy += (p[bo + 3] * vx + p[bo + 4] * vy + p[bo + 5]) * w;
                                    sw += w;
                                }
                            }
                            dst[vi].x = sx;
                            dst[vi].y = sy;
                            dst[vi].z = zConst * sw;
                        }
                    }
                }

                if (flipX || flipY)
                {
                    float fx = flipX ? -1f : 1f;
                    float fy = flipY ? -1f : 1f;
                    int nv = dstArr.Length;
                    for (int i = 0; i < nv; i++)
                    {
                        dst[i].x *= fx;
                        dst[i].y *= fy;
                    }
                }
            }

            // Mesh.vertices (MeshUpdateFlags.Default) recalculates bounds natively on upload.
            m_Mesh.vertices = dstArr;
            SyncFlipTriangles(flipX, flipY);
            m_LastFlipX = flipX;
            m_LastFlipY = flipY;
        }

        bool UpdatePose3D(int bones, ref Matrix4x4 toLocal, bool carry, bool flipX, bool flipY)
        {
            if (m_Pose3D == null || m_Pose3D.Length != bones)
            {
                m_Pose3D = new Matrix4x4[bones];
                m_LastPose3D = new Matrix4x4[bones];
                m_HasPose3D = false;
            }
            Transform[] bt = m_BoneTransforms;
            Matrix4x4[] bp = m_Skin.bindPoses;
            bool changed = !m_HasPose3D || flipX != m_LastFlipX || flipY != m_LastFlipY;
            Matrix4x4 world = Matrix4x4.identity;
            Transform prevBone = null;
            for (int b = 0; b < bones; b++)
            {
                Transform bone = bt[b];
                if (bone == null) { Unbind(); return false; }
                if (carry && b > 0 && ReferenceEquals(bone.parent, prevBone))
                {
                    Vector3 lp;
                    Quaternion lr;
                    bone.GetLocalPositionAndRotation(out lp, out lr);
                    world = world * Trs(lp, lr, bone.localScale);
                }
                else
                {
                    world = bone.localToWorldMatrix;
                }
                prevBone = bone;
                m_Pose3D[b] = toLocal * world * bp[b];
                if (!changed && m_Pose3D[b] != m_LastPose3D[b]) changed = true;
            }

            m_LastFromHandoff = false;
            if (!changed) return true;

            Array.Copy(m_Pose3D, m_LastPose3D, bones);
            m_HasPose3D = true;
            m_HasPose2D = false;

            Skin s = m_Skin;
            Vector3[] rest = s.positions;
            Vector3[] dst = m_Deformed;
            Matrix4x4[] pose = m_Pose3D;

            int[] v1Idx = s.v1Idx, v1Bone = s.v1Bone;
            float[] v1W = s.v1Weight;
            int n1 = v1Idx.Length;
            for (int k = 0; k < n1; k++)
            {
                int vi = v1Idx[k];
                dst[vi] = pose[v1Bone[k]].MultiplyPoint3x4(rest[vi]) * v1W[k];
            }

            int[] v2Idx = s.v2Idx, v2B0 = s.v2Bone0, v2B1 = s.v2Bone1;
            float[] v2W0 = s.v2W0, v2W1 = s.v2W1;
            int n2 = v2Idx.Length;
            for (int k = 0; k < n2; k++)
            {
                int vi = v2Idx[k];
                Vector3 v = rest[vi];
                dst[vi] = pose[v2B0[k]].MultiplyPoint3x4(v) * v2W0[k] +
                          pose[v2B1[k]].MultiplyPoint3x4(v) * v2W1[k];
            }

            int[] vNIdx = s.vNIdx;
            int nN = vNIdx.Length;
            if (nN > 0)
            {
                float[] weights = s.weights;
                int[] indices = s.boneIndices;
                for (int k = 0; k < nN; k++)
                {
                    int vi = vNIdx[k];
                    int baseK = vi * 4;
                    Vector3 v = rest[vi];
                    Vector3 sum = Vector3.zero;
                    for (int j = 0; j < 4; j++)
                    {
                        float w = weights[baseK + j];
                        if (w > 0f) sum += pose[indices[baseK + j]].MultiplyPoint3x4(v) * w;
                    }
                    dst[vi] = sum;
                }
            }

            if (flipX || flipY)
            {
                float fx = flipX ? -1f : 1f;
                float fy = flipY ? -1f : 1f;
                for (int i = 0; i < dst.Length; i++)
                {
                    dst[i].x *= fx;
                    dst[i].y *= fy;
                }
            }

            m_Mesh.vertices = dst;
            SyncFlipTriangles(flipX, flipY);
            m_LastFlipX = flipX;
            m_LastFlipY = flipY;
            return true;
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
        // Every setter and MaterialPropertyBlock copy is gated on actual change.
        void Mirror(Sprite sprite)
        {
            Color32 color = m_Renderer.color;
            if (!m_HasColor || color.r != m_Color.r || color.g != m_Color.g || color.b != m_Color.b || color.a != m_Color.a)
            {
                m_Color = color;
                m_HasColor = true;
                for (int i = 0; i < m_Colors.Length; i++) m_Colors[i] = color;
                m_Mesh.colors32 = m_Colors;
            }

            Material mat = m_Renderer.sharedMaterial;
            if (!m_MirrorValid || !ReferenceEquals(mat, m_LastMaterial))
            {
                m_MeshRenderer.sharedMaterial = mat;
                m_LastMaterial = mat;
            }

            bool srcHasBlock = m_Renderer.HasPropertyBlock();
            Texture tex = sprite.texture;
            bool dstMissingBlock = tex != null && !m_MeshRenderer.HasPropertyBlock();
            if (srcHasBlock || m_HadSourceBlock || dstMissingBlock || !m_BlockInitialized || !ReferenceEquals(tex, m_LastTexture))
            {
                if (s_MainTexId == 0) s_MainTexId = Shader.PropertyToID("_MainTex");
                m_Renderer.GetPropertyBlock(m_Block);
                if (tex != null) m_Block.SetTexture(s_MainTexId, tex);
                m_MeshRenderer.SetPropertyBlock(m_Block);
                m_HadSourceBlock = srcHasBlock;
                m_LastTexture = tex;
                m_BlockInitialized = true;
            }

            int sl = m_Renderer.sortingLayerID;
            if (!m_MirrorValid || sl != m_LastSortingLayer)
            {
                m_MeshRenderer.sortingLayerID = sl;
                m_LastSortingLayer = sl;
            }
            int so = m_Renderer.sortingOrder;
            if (!m_MirrorValid || so != m_LastSortingOrder)
            {
                m_MeshRenderer.sortingOrder = so;
                m_LastSortingOrder = so;
            }
            int layer = gameObject.layer;
            if (!m_MirrorValid || layer != m_LastLayer)
            {
                m_Child.layer = layer;
                m_LastLayer = layer;
            }
            if (!m_MirrorValid || !m_MeshEnabled)
            {
                m_MeshRenderer.enabled = true;
                m_MeshEnabled = true;
            }
            if (!m_MirrorValid || !m_ForceOffSet)
            {
                m_Renderer.forceRenderingOff = true;
                m_ForceOffSet = true;
            }
            m_MirrorValid = true;
        }

        void Bind(Sprite sprite)
        {
            m_BoundSprite = sprite;
            Unbind();
            if (sprite == null) return;
            Skin skin = Skin.For(sprite);
            if (skin == null || m_BoneTransforms == null || skin.bones > m_BoneTransforms.Length) return;
            m_Skin = skin;
            m_Pose2D = new float[skin.bones * 6];
            m_LastPose2D = new float[skin.bones * 6];
            m_HasPose2D = false;
            m_HasPose3D = false;
            m_LastFromHandoff = false;
            m_HandoffSlot = -1;
            m_HandoffBoneMap = null;
            m_Deformed = new Vector3[skin.positions.Length];
            m_LastFlipX = false;
            m_LastFlipY = false;
            m_TrianglesFlipped = false;
            m_Colors = new Color32[skin.positions.Length];
            ResetMirrorCache();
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
            m_MeshEnabled = false;
        }

        void Unbind()
        {
            m_Skin = null;
            m_HasPose2D = false;
            m_HasPose3D = false;
            m_LastFromHandoff = false;
            if (m_MeshRenderer != null) m_MeshRenderer.enabled = false;
            if (m_Renderer != null) m_Renderer.forceRenderingOff = false;
            ResetMirrorCache();
        }

        // A skinned sprite's skin from skins.tsv, with pre-classified 1/2/N-weight tables and 2D bindposes.
        sealed class Skin
        {
            public int bones;
            public Vector3[] positions;
            public Vector2[] uvs;
            public int[] triangles;
            int[] m_FlippedTriangles;
            public Matrix4x4[] bindPoses;

            public int[] FlippedTriangles()
            {
                if (m_FlippedTriangles == null)
                {
                    int n = triangles.Length;
                    var f = new int[n];
                    for (int i = 0; i + 2 < n; i += 3)
                    {
                        f[i] = triangles[i];
                        f[i + 1] = triangles[i + 2];
                        f[i + 2] = triangles[i + 1];
                    }
                    m_FlippedTriangles = f;
                }
                return m_FlippedTriangles;
            }
            public float[] weights;
            public int[] boneIndices;

            public bool isPlanar2D;
            public float[] restX;
            public float[] restY;
            public float[] bindPoses2D;

            public int[] v1Idx;
            public int[] v1Bone;
            public float[] v1Weight;
            public bool v1UnitWeight;

            public int[] v2Idx;
            public int[] v2Bone0;
            public int[] v2Bone1;
            public float[] v2W0;
            public float[] v2W1;

            public int[] vNIdx;

            static Dictionary<string, Skin> s_Skins;

            public static void ResetForTests()
            {
                s_Skins = null;
            }

            public static Skin For(Sprite sprite)
            {
                if (s_Skins == null) s_Skins = Load();
                Skin s;
                return s_Skins.TryGetValue(sprite.name, out s) ? s : null;
            }

            void Precompute()
            {
                int nv = positions.Length;
                bool planar = true;
                restX = new float[nv];
                restY = new float[nv];
                for (int i = 0; i < nv; i++)
                {
                    restX[i] = positions[i].x;
                    restY[i] = positions[i].y;
                    if (Mathf.Abs(positions[i].z) > kPlanarEps) planar = false;
                }

                bindPoses2D = new float[bones * 6];
                for (int b = 0; b < bones; b++)
                {
                    Matrix4x4 m = bindPoses[b];
                    if (Mathf.Abs(m.m02) > kPlanarEps || Mathf.Abs(m.m12) > kPlanarEps ||
                        Mathf.Abs(m.m20) > kPlanarEps || Mathf.Abs(m.m21) > kPlanarEps ||
                        Mathf.Abs(m.m23) > kPlanarEps || Mathf.Abs(m.m22 - 1f) > kPlanarEps ||
                        m.m30 != 0f || m.m31 != 0f || m.m32 != 0f || Mathf.Abs(m.m33 - 1f) > kPlanarEps)
                    {
                        planar = false;
                    }
                    int o = b * 6;
                    bindPoses2D[o] = m.m00; bindPoses2D[o + 1] = m.m01; bindPoses2D[o + 2] = m.m03;
                    bindPoses2D[o + 3] = m.m10; bindPoses2D[o + 4] = m.m11; bindPoses2D[o + 5] = m.m13;
                }
                isPlanar2D = planar;

                int c1 = 0, c2 = 0, cN = 0;
                for (int i = 0; i < nv; i++)
                {
                    int k = i * 4, nz = 0;
                    for (int j = 0; j < 4; j++) if (weights[k + j] > 0f) nz++;
                    if (nz == 1) c1++;
                    else if (nz == 2) c2++;
                    else cN++;
                }

                v1Idx = new int[c1]; v1Bone = new int[c1]; v1Weight = new float[c1];
                v2Idx = new int[c2]; v2Bone0 = new int[c2]; v2Bone1 = new int[c2];
                v2W0 = new float[c2]; v2W1 = new float[c2];
                vNIdx = new int[cN];

                int i1 = 0, i2 = 0, iN = 0;
                bool unit1 = true;
                for (int i = 0; i < nv; i++)
                {
                    int k = i * 4, nz = 0;
                    int b0 = 0, b1 = 0;
                    float w0 = 0f, w1 = 0f;
                    for (int j = 0; j < 4; j++)
                    {
                        float w = weights[k + j];
                        if (w > 0f)
                        {
                            if (nz == 0) { b0 = boneIndices[k + j]; w0 = w; }
                            else if (nz == 1) { b1 = boneIndices[k + j]; w1 = w; }
                            nz++;
                        }
                    }
                    if (nz == 1)
                    {
                        v1Idx[i1] = i; v1Bone[i1] = b0; v1Weight[i1] = w0;
                        if (Mathf.Abs(w0 - 1f) > 1e-6f) unit1 = false;
                        i1++;
                    }
                    else if (nz == 2)
                    {
                        v2Idx[i2] = i; v2Bone0[i2] = b0; v2Bone1[i2] = b1; v2W0[i2] = w0; v2W1[i2] = w1;
                        i2++;
                    }
                    else
                    {
                        vNIdx[iN++] = i;
                    }
                }
                v1UnitWeight = unit1;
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
                    if (ok)
                    {
                        s.Precompute();
                        if (skins.ContainsKey(f[1]))
                            Debug.Log("SpriteSkin: WARNING duplicate sprite name '" + f[1] + "' in " + table + " (overwriting previous skin)");
                        skins[f[1]] = s;
                    }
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
