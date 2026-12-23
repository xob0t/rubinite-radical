// PS Vita: PinePie's ChainBones (QueenLevel's WhiteLine strings: chains of 89 bones, each parented under the one before)
// in linear time with a pure-managed 2D affine fast path.
//
// The game's UpdateRig asks each bone for its world position, rotation and up vector and sets its world rotation twice,
// then does it all again for the pinned end bone's constraint. Each of those calls walks the bone's parents to the root
// (O(n^2)). Even with world transforms carried down in linear time, calling Quaternion.LookRotation / eulerAngles /
// Euler / Inverse and 4x4 Matrix4x4 multiplies for every bone twice per frame costs ~1,500+ Quaternion icalls/f and
// ~500+ Transform.GetParent icalls/f (~590-825 us/f on PC, ~9-11 ms/f on PS Vita).
//
// When the chain is planar in XY (root and all bones have pure-Z rotations, zero local Z offsets, and targets lie on
// the root's Z plane), this fast path:
//   - Verifies full parent-chain topology every frame and caches precomputed offset rotation matrix columns.
//   - Computes AimAt and FABRIK in pure managed 2D affine math via pinned pointers (6 floats per bone, zero Quaternion
//     icalls, zero trig, zero dn2cpp bounds checks, exact FABRIK convergence early-exit).
//   - Guards the LookRotation/FromToRotation near-parallel threshold (|crossZ| < 1e-4) by falling back seamlessly to
//     the exact 3D Quaternion path for that frame so threshold parity never flips 180 deg.
//   - Converts only changed local Z rotations back to Quaternion via exact half-angle Sqrt and skips unchanged writes.
//   - Publishes the frame's computed 2D world affine transforms for SpriteSkin.LateUpdate to reuse (supporting permuted
//     m_BoneTransforms orderings such as QueenLevel's WhiteLine) after verifying every bone's parent, localPosition,
//     localRotation, and localScale are unchanged between Update and LateUpdate.
//
// Any non-planar 3D chain (non-Z ancestor/bone rotation or non-planar Z offset) falls back seamlessly to the full 3D
// linear-time path.
//
// Environment (RUBINITE_* or RADICAL_GAME_*):
//   RUBINITE_CHAIN_BONES = 1|0  the fast path, and SpriteSkin's chain/handoff reuse (Vita default 1, PC 0)

using System;
using System.Collections.Generic;
using PinePie.ChainBones;
using UnityEngine;

namespace RubCompat
{
    public static class VitaChainBones
    {
        sealed class ChainState
        {
            public int id;
            public ChainBones owner;
            public int n;
            public Transform[] bones;
            public Transform root;

            // Precomputed row 1-relevant entries (o10, o20, o11, o21) of each OffsetRotations[i] 3x3 matrix.
            public Quaternion[] cachedOffsets;
            public float[] o10, o20, o11, o21;

            // Handoff to SpriteSkin (world 2D affine per bone: [a, b, tx, c, d, ty]).
            public float[] world2D;
            public float[] prevWorld2D;
            public bool hasWorld2D;
            public int lastFrame;
            public int poseVersion;
            public Matrix4x4 rootWorld;
            public float planeZ;

            // Final local poses left on bones at the end of Update, for exact SpriteSkin verification.
            public Vector3[] finalLp;
            public Quaternion[] finalLr;
            public Vector3[] finalLs;
        }

        const float kPlanarEps = 1e-6f;
        const float kPlaneZEps = 1e-5f;
        const float kNearParallelGuard = 1e-4f;
        const float kRotWriteEps = 1e-6f;
        const float kWorldChangeEps = 1e-5f;
        const float kVerifyRotCompEps = 2e-7f;
        const float kFabrikEndEpsSq = 1e-8f;
        const float kFabrikStepEpsSq = 1e-10f;

        static int s_State;  // 0 unread, 1 on, 2 off
        static readonly HashSet<int> s_Skipped = new HashSet<int>();
        static ChainState[] s_States = new ChainState[16];
        static int s_StateCount;

        // Shared main-thread scratch buffers (zero per-frame heap allocation after warm-up).
        static Vector3[] s_Lp = new Vector3[0];
        static Vector3[] s_Ls = new Vector3[0];
        static Vector3[] s_Lp0 = new Vector3[0];
        static Quaternion[] s_Lr = new Quaternion[0];
        static Quaternion[] s_Lr0 = new Quaternion[0];

        // 2D fast-path scratch buffers.
        static float[] s_Lc = new float[0];
        static float[] s_Ls2 = new float[0];
        static float[] s_Lc0 = new float[0];
        static float[] s_Ls20 = new float[0];
        static float[] s_LocX = new float[0];
        static float[] s_LocY = new float[0];
        static float[] s_TgtX = new float[0];
        static float[] s_TgtY = new float[0];
        static float[] s_PosX = new float[0];
        static float[] s_PosY = new float[0];
        static float[] s_PinX = new float[0];
        static float[] s_PinY = new float[0];
        static float[] s_Lengths = new float[0];

        // 3D fallback scratch buffers.
        static readonly List<Vector3> s_Positions3D = new List<Vector3>();
        static Vector3[] s_Targets3D = new Vector3[0];
        static Vector3[] s_Pin3D = new Vector3[0];

        public static bool IsEnabled()
        {
            if (s_State == 0)
            {
                bool on = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_CHAIN_BONES", "RADICAL_GAME_CHAIN_BONES"), VitaEnv.IsVita());
                s_State = on ? 1 : 2;
                Debug.Log("RUB_CHAIN_BONES fast path " + (on ? "on" : "off"));
            }
            return s_State == 1;
        }

        // Resets cached per-chain state and re-reads the environment toggle (used by unit tests).
        public static void ResetForTests(int forcedState)
        {
            s_State = forcedState;
            s_StateCount = 0;
            for (int i = 0; i < s_States.Length; i++) s_States[i] = null;
            s_Skipped.Clear();
        }

        static bool Skip(ChainBones self, string why)
        {
            if (s_Skipped.Add(self.GetInstanceID()))
                Debug.Log("RUB_CHAIN_BONES " + self.name + ": the game's own update (" + why + ")");
            return false;
        }

        static ChainState GetOrCreateState(ChainBones self)
        {
            int id = self.GetInstanceID();
            int write = 0;
            ChainState found = null;
            ChainState[] states = s_States;
            int count = s_StateCount;
            for (int i = 0; i < count; i++)
            {
                ChainState st = states[i];
                if (st.id == id)
                {
                    st.owner = self;
                    found = st;
                    states[write++] = st;
                }
                else if (st.owner != null)
                {
                    states[write++] = st;
                }
            }
            for (int i = write; i < count; i++) states[i] = null;
            s_StateCount = write;
            if (found != null) return found;

            if (write == states.Length)
            {
                var grown = new ChainState[states.Length * 2];
                Array.Copy(states, grown, write);
                states = grown;
                s_States = grown;
            }
            found = new ChainState { id = id, owner = self };
            states[s_StateCount++] = found;
            return found;
        }

        static void EnsureScratch(int n)
        {
            if (s_Lp.Length >= n) return;
            s_Lp = new Vector3[n];
            s_Ls = new Vector3[n];
            s_Lp0 = new Vector3[n];
            s_Lr = new Quaternion[n];
            s_Lr0 = new Quaternion[n];
            s_Lc = new float[n];
            s_Ls2 = new float[n];
            s_Lc0 = new float[n];
            s_Ls20 = new float[n];
            s_LocX = new float[n];
            s_LocY = new float[n];
            s_TgtX = new float[n];
            s_TgtY = new float[n];
            s_PosX = new float[n];
            s_PosY = new float[n];
            s_PinX = new float[n];
            s_PinY = new float[n];
            s_Lengths = new float[n];
        }

        static void EnsureStateBuffers(ChainState st, int n)
        {
            if (st.bones == null || st.bones.Length != n)
            {
                st.bones = new Transform[n];
                st.cachedOffsets = new Quaternion[n - 1];
                st.o10 = new float[n - 1];
                st.o20 = new float[n - 1];
                st.o11 = new float[n - 1];
                st.o21 = new float[n - 1];
                // Sentinel NaN forces initial precompute of all offsets.
                for (int i = 0; i < n - 1; i++) st.cachedOffsets[i] = new Quaternion(float.NaN, 0f, 0f, 0f);
                st.world2D = new float[n * 6];
                st.prevWorld2D = new float[n * 6];
                st.finalLp = new Vector3[n];
                st.finalLr = new Quaternion[n];
                st.finalLs = new Vector3[n];
                st.n = n;
                st.hasWorld2D = false;
            }
        }

        static void SyncOffsets(ChainState st, List<Quaternion> offsets, int m)
        {
            Quaternion[] cached = st.cachedOffsets;
            float[] o10 = st.o10, o20 = st.o20;
            float[] o11 = st.o11, o21 = st.o21;
            for (int i = 0; i < m; i++)
            {
                Quaternion q = offsets[i];
                Quaternion c = cached[i];
                if (q.x == c.x && q.y == c.y && q.z == c.z && q.w == c.w) continue;
                cached[i] = q;
                float n2 = q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w;
                float qx, qy, qz, qw;
                if (n2 > 1e-10f)
                {
                    float inv = 1f / (float)Math.Sqrt(n2);
                    qx = q.x * inv; qy = q.y * inv; qz = q.z * inv; qw = q.w * inv;
                }
                else
                {
                    qx = 0f; qy = 0f; qz = 0f; qw = 1f;
                }
                float x2 = qx + qx, y2 = qy + qy, z2 = qz + qz;
                float xx = qx * x2, zz = qz * z2;
                float xy = qx * y2, xz = qx * z2, yz = qy * z2;
                float wx = qw * x2, wy = qw * y2, wz = qw * z2;
                o10[i] = xy + wz;
                o20[i] = xz - wy;
                o11[i] = 1f - (xx + zz);
                o21[i] = yz + wx;
            }
        }

        static bool IsPlanarMatrix(ref Matrix4x4 m)
        {
            return Mathf.Abs(m.m02) <= kPlanarEps && Mathf.Abs(m.m12) <= kPlanarEps &&
                   Mathf.Abs(m.m20) <= kPlanarEps && Mathf.Abs(m.m21) <= kPlanarEps &&
                   m.m30 == 0f && m.m31 == 0f && m.m32 == 0f && Mathf.Abs(m.m33 - 1f) <= kPlanarEps;
        }

        static bool IsPureZRotation(ref Quaternion q)
        {
            return Mathf.Abs(q.x) <= kPlanarEps && Mathf.Abs(q.y) <= kPlanarEps;
        }

        static void PureZCosSin(ref Quaternion q, out float c, out float s)
        {
            float z = q.z, w = q.w;
            float n2 = z * z + w * w;
            if (n2 > 1e-10f)
            {
                float inv = 1f / n2;
                c = (w * w - z * z) * inv;
                s = (2f * z * w) * inv;
            }
            else
            {
                c = 1f;
                s = 0f;
            }
        }

        // Called first in ChainBones.UpdateRig (the IL pass adds the call). True: the frame's update is done.
        public static bool TryUpdate(ChainBones self, List<Vector3> lastPositions, List<Vector3> lastLocalPositions,
                                     List<Quaternion> offsets, bool is2D, Vector3 pinnedPosition)
        {
            if (!IsEnabled() || self == null) return false;
            if (!is2D) return Skip(self, "not 2D");
            if (self.startBone == null || self.endBone == null) return false;
            if (self.moveToTarget != null && self.moveToTarget.enableMoving && self.moveToTarget.Target != null)
                return Skip(self, "moves to a target");
            List<Transform> bonesList = self.Transforms;
            int n = bonesList != null ? bonesList.Count : 0;
            if (n < 2 || offsets == null || offsets.Count != n - 1) return false;
            // The game's first frame records the pose; the fast path starts on the next.
            if (lastPositions == null || lastPositions.Count != n || lastLocalPositions == null) return false;
            // The pin pass restores every bone's local position from the last frame's list, unchecked.
            if (self.pinEndBone && lastLocalPositions.Count < n - 1) return false;

            ChainState st = GetOrCreateState(self);
            bool listChanged = st.n != n || st.bones == null;
            if (listChanged) EnsureStateBuffers(st, n);

            // Validate bone references AND full parent-chain topology every frame (zero stale-hierarchy window).
            Transform[] bones = st.bones;
            Transform prev = null;
            for (int i = 0; i < n; i++)
            {
                Transform b = bonesList[i];
                if (b == null)
                {
                    st.hasWorld2D = false;
                    return false;
                }
                if (i > 0 && !ReferenceEquals(b.parent, prev))
                {
                    st.hasWorld2D = false;
                    return Skip(self, "bone " + i + " isn't the child of bone " + (i - 1));
                }
                if (!ReferenceEquals(bones[i], b))
                {
                    bones[i] = b;
                    listChanged = true;
                }
                prev = b;
            }
            if (listChanged) st.hasWorld2D = false;

            Transform root = bones[0].parent;
            st.root = root;
            Matrix4x4 rootWorld = root != null ? root.localToWorldMatrix : Matrix4x4.identity;
            Quaternion rootRot = root != null ? root.rotation : Quaternion.identity;

            EnsureScratch(n);
            float planeZ = rootWorld.m23;
            bool planar = IsPlanarMatrix(ref rootWorld) && IsPureZRotation(ref rootRot);
            int localCount = lastLocalPositions.Count;

            Vector3[] lpArr = s_Lp, lp0Arr = s_Lp0, lsArr = s_Ls;
            Quaternion[] lrArr = s_Lr, lr0Arr = s_Lr0;
            float[] locX = s_LocX, locY = s_LocY;
            float[] tgtX = s_TgtX, tgtY = s_TgtY;

            for (int i = 0; i < n; i++)
            {
                Transform t = bones[i];
                Vector3 lp;
                Quaternion lr;
                t.GetLocalPositionAndRotation(out lp, out lr);
                lp0Arr[i] = lpArr[i] = lp;
                lr0Arr[i] = lrArr[i] = lr;
                lsArr[i] = t.localScale;
                Vector3 lastP = lastPositions[i];
                tgtX[i] = lastP.x;
                tgtY[i] = lastP.y;
                if (i < localCount)
                {
                    Vector3 ll = lastLocalPositions[i];
                    locX[i] = ll.x;
                    locY[i] = ll.y;
                    if (planar && i > 0 && Mathf.Abs(ll.z) > kPlanarEps) planar = false;
                }
                if (planar)
                {
                    if (Mathf.Abs(lp.z) > kPlanarEps || !IsPureZRotation(ref lr) ||
                        Mathf.Abs(lastP.z - planeZ) > kPlaneZEps)
                    {
                        planar = false;
                    }
                }
            }

            Vector3 pinTargetPos = Vector3.zero;
            if (self.pinEndBone)
            {
                pinTargetPos = self.pinTarget != null ? self.pinTarget.position : pinnedPosition;
                if (planar && Mathf.Abs(pinTargetPos.z - planeZ) > kPlaneZEps) planar = false;
            }

            if (planar && Update2D(st, self, n, localCount, lastPositions, lastLocalPositions, offsets,
                                   ref rootWorld, ref rootRot, planeZ, pinTargetPos))
            {
                return true;
            }

            // Restore scratch pose in case Update2D bailed on a near-parallel LookRotation threshold guard.
            if (planar)
            {
                for (int i = 0; i < n; i++)
                {
                    lpArr[i] = lp0Arr[i];
                    lrArr[i] = lr0Arr[i];
                }
            }

            st.hasWorld2D = false;
            Update3D(bones, self, n, lastPositions, lastLocalPositions, offsets, ref rootWorld, rootRot, pinTargetPos);
            return true;
        }

        // Returns false if any bone came within kNearParallelGuard of up || forward, so caller falls back to Update3D.
        static unsafe bool Update2D(ChainState st, ChainBones self, int n, int localCount,
                                    List<Vector3> lastPositions, List<Vector3> lastLocalPositions,
                                    List<Quaternion> offsets, ref Matrix4x4 rootWorld, ref Quaternion rootRot,
                                    float planeZ, Vector3 pinTargetPos)
        {
            SyncOffsets(st, offsets, n - 1);

            float rootCos, rootSin;
            PureZCosSin(ref rootRot, out rootCos, out rootSin);

            float ra = rootWorld.m00, rb = rootWorld.m01, rtx = rootWorld.m03;
            float rc = rootWorld.m10, rd = rootWorld.m11, rty = rootWorld.m13;
            bool pin = self.pinEndBone;

            fixed (Vector3* pLp = s_Lp, pLp0 = s_Lp0, pLs = s_Ls)
            fixed (Quaternion* pLr = s_Lr, pLr0 = s_Lr0)
            fixed (float* pLc = s_Lc, pLs2 = s_Ls2, pLc0 = s_Lc0, pLs20 = s_Ls20)
            fixed (float* pLocX = s_LocX, pLocY = s_LocY, pTgtX = s_TgtX, pTgtY = s_TgtY)
            fixed (float* pPosX = s_PosX, pPosY = s_PosY, pPinX = s_PinX, pPinY = s_PinY, pLen = s_Lengths)
            fixed (float* pO10 = st.o10, pO20 = st.o20, pO11 = st.o11, pO21 = st.o21)
            fixed (float* pW2 = st.world2D, pPrevW2 = st.prevWorld2D)
            {
                for (int i = 0; i < n; i++)
                {
                    float z = pLr[i].z, w = pLr[i].w;
                    float n2 = z * z + w * w;
                    float c, s;
                    if (n2 > 1e-10f)
                    {
                        float inv = 1f / n2;
                        c = (w * w - z * z) * inv;
                        s = (2f * z * w) * inv;
                    }
                    else { c = 1f; s = 0f; }
                    pLc0[i] = pLc[i] = c;
                    pLs20[i] = pLs2[i] = s;
                }

                if (!AimAt2D(n, pLp, pLs, pLc, pLs2, pTgtX, pTgtY, pLocX, pLocY, localCount,
                             pO10, pO20, pO11, pO21, pPosX, pPosY,
                             pin ? (float*)null : pW2,
                             ra, rb, rtx, rc, rd, rty, rootCos, rootSin))
                {
                    return false;
                }

                if (pin)
                {
                    for (int i = 0; i < n; i++) { pPinX[i] = pPosX[i]; pPinY[i] = pPosY[i]; }
                    float startX = pPinX[0], startY = pPinY[0];
                    float targetX = pinTargetPos.x, targetY = pinTargetPos.y;
                    int lastIdx = n - 1;
                    float endDx = pPinX[lastIdx] - targetX, endDy = pPinY[lastIdx] - targetY;
                    int iters = self.pinIterations;

                    if (iters > 0 && endDx * endDx + endDy * endDy > kFabrikEndEpsSq)
                    {
                        float prevX = pPinX[0], prevY = pPinY[0];
                        for (int j = 0; j < lastIdx; j++)
                        {
                            float nx = pPinX[j + 1], ny = pPinY[j + 1];
                            float dx = nx - prevX, dy = ny - prevY;
                            pLen[j] = (float)Math.Sqrt(dx * dx + dy * dy);
                            prevX = nx; prevY = ny;
                        }

                        for (int k = 0; k < iters; k++)
                        {
                            float curX = targetX, curY = targetY;
                            pPinX[lastIdx] = curX;
                            pPinY[lastIdx] = curY;
                            for (int m = n - 2; m >= 0; m--)
                            {
                                float dx = pPinX[m] - curX, dy = pPinY[m] - curY;
                                float sq = dx * dx + dy * dy;
                                float lm = pLen[m];
                                if (sq > 0.0001f)
                                {
                                    float inv = lm / (float)Math.Sqrt(sq);
                                    curX += dx * inv;
                                    curY += dy * inv;
                                }
                                else
                                {
                                    curX += lm;
                                }
                                pPinX[m] = curX;
                                pPinY[m] = curY;
                            }

                            curX = startX; curY = startY;
                            pPinX[0] = curX;
                            pPinY[0] = curY;
                            float maxMoveSq = 0f;
                            for (int l = 1; l < n; l++)
                            {
                                float ox = pPinX[l], oy = pPinY[l];
                                float dx = ox - curX, dy = oy - curY;
                                float sq = dx * dx + dy * dy;
                                float lm = pLen[l - 1];
                                if (sq > 0.0001f)
                                {
                                    float inv = lm / (float)Math.Sqrt(sq);
                                    curX += dx * inv;
                                    curY += dy * inv;
                                }
                                else
                                {
                                    curX += lm;
                                }
                                float mx = curX - ox, my = curY - oy;
                                float msq = mx * mx + my * my;
                                if (msq > maxMoveSq) maxMoveSq = msq;
                                pPinX[l] = curX;
                                pPinY[l] = curY;
                            }

                            endDx = curX - targetX; endDy = curY - targetY;
                            if (endDx * endDx + endDy * endDy <= kFabrikEndEpsSq || maxMoveSq <= kFabrikStepEpsSq)
                                break;
                        }
                    }

                    if (!AimAt2D(n, pLp, pLs, pLc, pLs2, pPinX, pPinY, pLocX, pLocY, n,
                                 pO10, pO20, pO11, pO21, pPosX, pPosY,
                                 pW2,
                                 ra, rb, rtx, rc, rd, rty, rootCos, rootSin))
                    {
                        return false;
                    }
                }

                Transform[] bones = st.bones;
                Vector3[] finalLp = st.finalLp;
                Quaternion[] finalLr = st.finalLr;
                Vector3[] finalLs = st.finalLs;
                for (int i = 0; i < n - 1; i++)
                {
                    Transform t = bones[i];
                    float lc = pLc[i], ls = pLs2[i];
                    Quaternion r = pLr0[i];
                    float dc = lc - pLc0[i], ds = ls - pLs20[i];
                    if (dc > kRotWriteEps || dc < -kRotWriteEps || ds > kRotWriteEps || ds < -kRotWriteEps)
                    {
                        float sz, cw;
                        if (lc >= 0f)
                        {
                            cw = (float)Math.Sqrt(0.5f * (1f + lc));
                            sz = cw > 1e-6f ? ls / (2f * cw) : 0f;
                        }
                        else
                        {
                            float sAbs = (float)Math.Sqrt(0.5f * (1f - lc));
                            sz = ls >= 0f ? sAbs : -sAbs;
                            cw = sAbs > 1e-6f ? ls / (2f * sz) : 0f;
                        }
                        if (sz * r.z + cw * r.w < 0f) { sz = -sz; cw = -cw; }
                        r = new Quaternion(0f, 0f, sz, cw);
                        t.localRotation = r;
                    }
                    finalLr[i] = r;

                    Vector3 v = pLp[i], v0 = pLp0[i];
                    if (v.x != v0.x || v.y != v0.y || v.z != v0.z) t.localPosition = v;
                    finalLp[i] = v;
                    finalLs[i] = pLs[i];
                }
                finalLp[n - 1] = pLp[n - 1];
                finalLr[n - 1] = pLr0[n - 1];
                finalLs[n - 1] = pLs[n - 1];

                // Overwrite lastPositions and lastLocalPositions in place to avoid Clear+AddRange overhead.
                for (int i = 0; i < n; i++) lastPositions[i] = new Vector3(pPosX[i], pPosY[i], planeZ);
                if (localCount == n)
                {
                    for (int i = 0; i < n; i++) lastLocalPositions[i] = pLp[i];
                }
                else
                {
                    lastLocalPositions.Clear();
                    for (int i = 0; i < n; i++) lastLocalPositions.Add(pLp[i]);
                }

                // Detect whether any bone's 2D world affine changed since last frame for SpriteSkin handoff.
                int total = n * 6;
                bool worldChanged = !st.hasWorld2D;
                if (!worldChanged)
                {
                    for (int i = 0; i < total; i++)
                    {
                        float d = pW2[i] - pPrevW2[i];
                        if (d > kWorldChangeEps || d < -kWorldChangeEps) { worldChanged = true; break; }
                    }
                }
                if (worldChanged)
                {
                    for (int i = 0; i < total; i++) pPrevW2[i] = pW2[i];
                    st.poseVersion++;
                }
                st.hasWorld2D = true;
                st.lastFrame = Time.frameCount;
                st.rootWorld = rootWorld;
                st.planeZ = planeZ;
                return true;
            }
        }

        // Pure managed 2D AimAt: algebraically identical to LookRotation(forward, up) * offset followed by
        // Quaternion.Euler(0, 0, world.eulerAngles.z), without any Quaternion icalls, trig, or array bounds checks.
        // Returns false if any bone enters the narrow near-parallel band |crossZ| < kNearParallelGuard so the caller
        // runs the exact native 3D LookRotation threshold.
        static unsafe bool AimAt2D(
            int n, Vector3* pLp, Vector3* pLs, float* pLc, float* pLs2,
            float* tgtX, float* tgtY, float* locX, float* locY, int keepLocals,
            float* o10, float* o20, float* o11, float* o21,
            float* posX, float* posY, float* w2,
            float a, float b, float tx, float c, float d, float ty,
            float pc, float ps)
        {
            int lastIdx = n - 1;
            for (int i = 0; i < n; i++)
            {
                float lpx = pLp[i].x, lpy = pLp[i].y;
                float lc = pLc[i], ls = pLs2[i];

                if (i < lastIdx)
                {
                    float wc = pc * lc - ps * ls;
                    float ws = ps * lc + pc * ls;

                    float bx = a * lpx + b * lpy + tx;
                    float by = c * lpx + d * lpy + ty;
                    float fx = tgtX[i + 1] - bx;
                    float fy = tgtY[i + 1] - by;
                    float sq = fx * fx + fy * fy;

                    float wcNew = wc, wsNew = ws;
                    if (sq > 0.0001f)
                    {
                        float invLf = 1f / (float)Math.Sqrt(sq);
                        float nx = fx * invLf;
                        float ny = fy * invLf;
                        float crossZ = -ws * ny - wc * nx;
                        if (crossZ <= kNearParallelGuard && crossZ >= -kNearParallelGuard)
                            return false;

                        float sign = crossZ > 0f ? 1f : -1f;
                        float m10 = ny * o20[i] - sign * nx * o10[i];
                        float m11 = ny * o21[i] - sign * nx * o11[i];
                        float cxSq = m10 * m10 + m11 * m11;
                        if (cxSq > 1e-12f)
                        {
                            float invCx = 1f / (float)Math.Sqrt(cxSq);
                            wsNew = m10 * invCx;
                            wcNew = m11 * invCx;
                        }
                        else
                        {
                            wsNew = 0f;
                            wcNew = 1f;
                        }
                    }

                    lc = wcNew * pc + wsNew * ps;
                    ls = wsNew * pc - wcNew * ps;
                    pLc[i] = lc;
                    pLs2[i] = ls;
                    pc = wcNew;
                    ps = wsNew;

                    if (i != 0 && i < keepLocals)
                    {
                        lpx = locX[i];
                        lpy = locY[i];
                        pLp[i].x = lpx;
                        pLp[i].y = lpy;
                    }
                }

                float ntx = a * lpx + b * lpy + tx;
                float nty = c * lpx + d * lpy + ty;
                float scx = pLs[i].x, scy = pLs[i].y;
                float l00 = lc * scx, l10 = ls * scx;
                float l01 = -ls * scy, l11 = lc * scy;
                float na = a * l00 + b * l10;
                float nb = a * l01 + b * l11;
                float nc = c * l00 + d * l10;
                float nd = c * l01 + d * l11;
                a = na; b = nb; tx = ntx;
                c = nc; d = nd; ty = nty;

                posX[i] = tx;
                posY[i] = ty;
                if (w2 != null)
                {
                    int o = i * 6;
                    w2[o] = a; w2[o + 1] = b; w2[o + 2] = tx;
                    w2[o + 3] = c; w2[o + 4] = d; w2[o + 5] = ty;
                }
            }
            return true;
        }

        // Handoff for SpriteSkin.LateUpdate: reuses this frame's 2D world bone transforms when boneTransforms
        // contains the same set of bones (in identical or permuted order, mapped via boneMap) and EVERY bone's
        // parent, localPosition, localRotation, and localScale still match what ChainBones.Update left on them.
        public static bool TryGetPose2D(
            Transform[] boneTransforms, int count, ref int cachedSlot, ref int[] boneMap,
            out float[] world2D, out Transform root, out Matrix4x4 handoffRootWorld,
            out float planeZ, out int poseVersion, out bool boneMapChanged)
        {
            world2D = null;
            root = null;
            handoffRootWorld = Matrix4x4.identity;
            planeZ = 0f;
            poseVersion = 0;
            boneMapChanged = false;

            if (!IsEnabled() || boneTransforms == null || count < 2 || count > boneTransforms.Length) return false;
            Transform b0 = boneTransforms[0];
            if (b0 == null) return false;

            int frame = Time.frameCount;
            int prevSlot = cachedSlot;
            ChainState st = null;
            ChainState[] states = s_States;
            int stateCount = s_StateCount;

            if (cachedSlot >= 0 && cachedSlot < stateCount)
            {
                ChainState cand = states[cachedSlot];
                if (cand != null && cand.hasWorld2D && cand.lastFrame == frame && cand.n == count && cand.owner != null)
                {
                    if (boneMap != null && boneMap.Length == count && ReferenceEquals(cand.bones[boneMap[0]], b0))
                        st = cand;
                    else if (ReferenceEquals(cand.bones[0], b0))
                        st = cand;
                }
            }
            if (st == null)
            {
                for (int i = 0; i < stateCount; i++)
                {
                    ChainState cand = states[i];
                    if (cand != null && cand.hasWorld2D && cand.lastFrame == frame && cand.n == count &&
                        cand.owner != null && ReferenceEquals(cand.bones[0], b0))
                    {
                        st = cand;
                        cachedSlot = i;
                        break;
                    }
                }
                if (st == null)
                {
                    for (int i = 0; i < stateCount && st == null; i++)
                    {
                        ChainState cand = states[i];
                        if (cand == null || !cand.hasWorld2D || cand.lastFrame != frame || cand.n != count || cand.owner == null)
                            continue;
                        Transform[] cb0 = cand.bones;
                        for (int j = 0; j < count; j++)
                        {
                            if (ReferenceEquals(cb0[j], b0)) { st = cand; cachedSlot = i; break; }
                        }
                    }
                }
            }
            if (st == null) return false;
            if (cachedSlot != prevSlot) boneMapChanged = true;

            Transform[] cb = st.bones;

            // Validate or rebuild the permutation map: boneTransforms[i] == cb[boneMap[i]].
            bool mapOk = boneMap != null && boneMap.Length == count;
            if (mapOk)
            {
                for (int i = 0; i < count; i++)
                {
                    int ci = boneMap[i];
                    Transform bt = boneTransforms[i];
                    if (bt == null || !ReferenceEquals(cb[ci], bt)) { mapOk = false; break; }
                }
            }
            if (!mapOk)
            {
                int[] map = (boneMap != null && boneMap.Length == count) ? boneMap : new int[count];
                for (int i = 0; i < count; i++)
                {
                    Transform bt = boneTransforms[i];
                    if (bt == null) return false;
                    if (ReferenceEquals(cb[i], bt))
                    {
                        map[i] = i;
                        continue;
                    }
                    int found = -1;
                    for (int j = 0; j < count; j++)
                    {
                        if (ReferenceEquals(cb[j], bt)) { found = j; break; }
                    }
                    if (found < 0) return false;
                    map[i] = found;
                }
                boneMap = map;
                boneMapChanged = true;
            }

            // Full-chain verification: confirm no Animator or script mutated ANY bone's parent, localPosition,
            // localRotation, or localScale between ChainBones.Update and SpriteSkin.LateUpdate.
            Vector3[] expLp = st.finalLp;
            Quaternion[] expLr = st.finalLr;
            Vector3[] expLs = st.finalLs;
            Transform expectedParent = st.root;
            for (int i = 0; i < count; i++)
            {
                Transform b = cb[i];
                if (!ReferenceEquals(b.parent, expectedParent)) return false;
                if (!BoneMatches(b, ref expLp[i], ref expLr[i], ref expLs[i])) return false;
                expectedParent = b;
            }

            world2D = st.world2D;
            root = st.root;
            handoffRootWorld = st.rootWorld;
            planeZ = st.planeZ;
            poseVersion = st.poseVersion;
            return true;
        }

        static bool BoneMatches(Transform t, ref Vector3 expLp, ref Quaternion expLr, ref Vector3 expLs)
        {
            Vector3 lp;
            Quaternion lr;
            t.GetLocalPositionAndRotation(out lp, out lr);
            if (lp.x != expLp.x || lp.y != expLp.y || lp.z != expLp.z) return false;

            // Sign-aware component-wise check (2e-7f ~= 0.000023 deg, allows float32 normalization ULP on writeback
            // while rejecting tiny accumulated mutations such as 0.1 deg rotations).
            float sign = (lr.x * expLr.x + lr.y * expLr.y + lr.z * expLr.z + lr.w * expLr.w) < 0f ? -1f : 1f;
            float rx = lr.x - sign * expLr.x;
            float ry = lr.y - sign * expLr.y;
            float rz = lr.z - sign * expLr.z;
            float rw = lr.w - sign * expLr.w;
            if (rx > kVerifyRotCompEps || rx < -kVerifyRotCompEps ||
                ry > kVerifyRotCompEps || ry < -kVerifyRotCompEps ||
                rz > kVerifyRotCompEps || rz < -kVerifyRotCompEps ||
                rw > kVerifyRotCompEps || rw < -kVerifyRotCompEps)
            {
                return false;
            }

            Vector3 ls = t.localScale;
            return ls.x == expLs.x && ls.y == expLs.y && ls.z == expLs.z;
        }

        // Full 3D fallback for non-planar ancestors/bones/targets and near-parallel LookRotation threshold cases.
        static void Update3D(Transform[] bones, ChainBones self, int n, List<Vector3> lastPositions,
                             List<Vector3> lastLocalPositions, List<Quaternion> offsets,
                             ref Matrix4x4 rootWorld, Quaternion rootRot, Vector3 pinTargetPos)
        {
            if (s_Targets3D.Length < n) s_Targets3D = new Vector3[n];
            for (int i = 0; i < n; i++) s_Targets3D[i] = lastPositions[i];
            AimAt3D(n, s_Targets3D, offsets, lastLocalPositions, lastLocalPositions.Count, rootWorld, rootRot);

            if (self.pinEndBone)
            {
                if (s_Pin3D.Length < n) s_Pin3D = new Vector3[n];
                Vector3[] p = s_Pin3D;
                float[] len = s_Lengths;
                for (int i = 0; i < n; i++) p[i] = s_Positions3D[i];
                Vector3 start = p[0];
                for (int j = 0; j < n - 1; j++) len[j] = Vector3.Distance(p[j], p[j + 1]);
                for (int k = 0; k < self.pinIterations; k++)
                {
                    p[n - 1] = pinTargetPos;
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
                AimAt3D(n, p, offsets, lastLocalPositions, n, rootWorld, rootRot);
            }

            for (int i = 0; i < n - 1; i++)
            {
                Transform t = bones[i];
                Quaternion r = s_Lr[i], r0 = s_Lr0[i];
                if (r.x != r0.x || r.y != r0.y || r.z != r0.z || r.w != r0.w) t.localRotation = r;
                Vector3 v = s_Lp[i], v0 = s_Lp0[i];
                if (v.x != v0.x || v.y != v0.y || v.z != v0.z) t.localPosition = v;
            }
            for (int i = 0; i < n; i++) lastPositions[i] = s_Positions3D[i];
            if (lastLocalPositions.Count == n)
            {
                for (int i = 0; i < n; i++) lastLocalPositions[i] = s_Lp[i];
            }
            else
            {
                lastLocalPositions.Clear();
                for (int i = 0; i < n; i++) lastLocalPositions.Add(s_Lp[i]);
            }
        }

        static void AimAt3D(int n, Vector3[] targets, List<Quaternion> offsets, List<Vector3> locals, int keepLocals,
                            Matrix4x4 parentWorld, Quaternion parentRot)
        {
            s_Positions3D.Clear();
            for (int i = 0; i < n; i++)
            {
                Vector3 lp = s_Lp[i];
                Quaternion lr = s_Lr[i];
                if (i < n - 1)
                {
                    Quaternion world = parentRot * lr;
                    Vector3 forward = targets[i + 1] - parentWorld.MultiplyPoint3x4(lp);
                    if (forward.sqrMagnitude > 0.0001f) world = Quaternion.LookRotation(forward, world * Vector3.up) * offsets[i];
                    world = Quaternion.Euler(0f, 0f, world.eulerAngles.z);
                    lr = Quaternion.Inverse(parentRot) * world;
                    s_Lr[i] = lr;
                    if (i != 0 && i < keepLocals)
                    {
                        lp = locals[i];
                        s_Lp[i] = lp;
                    }
                }
                parentWorld = parentWorld * Trs(lp, lr, s_Ls[i]);
                parentRot = parentRot * lr;
                s_Positions3D.Add(new Vector3(parentWorld.m03, parentWorld.m13, parentWorld.m23));
            }
        }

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
    }
}
