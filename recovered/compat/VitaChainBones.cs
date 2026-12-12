// PS Vita: PinePie's ChainBones (QueenLevel's WhiteLine strings: chains of 89 bones, each parented under the one before)
// in linear time. The game's UpdateRig asks each bone for its world position, rotation and up vector and sets its world
// rotation twice, then does it all again for the pinned end bone's constraint. Each of those calls walks the bone's
// parents to the root, and bone i has i parents in the chain, so a chain of n bones costs some 10 n^2 parent steps a
// frame: the Queen's death on the Vita spends 39 ms a frame on the main thread, against 10.5 in her fight. The fast path
// does the same steps with the chain's world transforms carried down from bone to bone: one parent walk a frame, then
// only local reads and writes.
//
// The result is the game's within float rounding (the world transforms are composed in another order), so this isn't
// bit-identical: the chains are cosmetic (no collider, no script reads them), and the cut is on by default on the Vita
// only.
//
// Environment (RUBINITE_* or RADICAL_GAME_*):
//   RUBINITE_CHAIN_BONES = 1|0  the fast path, and SpriteSkin's bone matrices carried down a chain (Vita default 1, PC 0)
//
// The fast path covers the configurations the game's chains use: a 2D chain with each bone the parent of the next, no
// move-to-target, and a previous frame's pose; with or without the pinned end bone. Anything else runs the game's own
// UpdateRig.

using System;
using System.Collections.Generic;
using PinePie.ChainBones;
using UnityEngine;

namespace RubCompat
{
    public static class VitaChainBones
    {
        static int s_State;  // 0 unread, 1 on, 2 off
        static readonly List<Vector3> s_Positions = new List<Vector3>();
        static readonly HashSet<int> s_Skipped = new HashSet<int>();
        static Vector3[] s_Pin = new Vector3[0];
        static Vector3[] s_Targets = new Vector3[0];
        static Vector3[] s_Lp = new Vector3[0], s_Ls = new Vector3[0], s_Lp0 = new Vector3[0];
        static Quaternion[] s_Lr = new Quaternion[0], s_Lr0 = new Quaternion[0];
        static float[] s_Lengths = new float[0];

        static bool On()
        {
            if (s_State == 0)
            {
                bool vita = false;
                try { vita = string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase); }
                catch { vita = false; }
                string v = Environment.GetEnvironmentVariable("RUBINITE_CHAIN_BONES");
                if (string.IsNullOrEmpty(v)) v = Environment.GetEnvironmentVariable("RADICAL_GAME_CHAIN_BONES");
                bool on = vita;
                if (!string.IsNullOrEmpty(v))
                {
                    string s = v.Trim().ToLowerInvariant();
                    if (s == "1" || s == "on" || s == "true" || s == "yes") on = true;
                    else if (s == "0" || s == "off" || s == "false" || s == "no") on = false;
                }
                s_State = on ? 1 : 2;
                Debug.Log("RUB_CHAIN_BONES fast path " + (on ? "on" : "off"));
            }
            return s_State == 1;
        }

        // A chain the fast path leaves to the game's own UpdateRig, logged once per chain.
        static bool Skip(ChainBones self, string why)
        {
            if (s_Skipped.Add(self.GetInstanceID())) Debug.Log("RUB_CHAIN_BONES " + self.name + ": the game's own update (" + why + ")");
            return false;
        }

        // Called first in ChainBones.UpdateRig (the IL pass adds the call). True: the frame's update is done.
        public static bool TryUpdate(ChainBones self, List<Vector3> lastPositions, List<Vector3> lastLocalPositions,
                                     List<Quaternion> offsets, bool is2D, Vector3 pinnedPosition)
        {
            if (!On() || self == null) return false;
            if (!is2D) return Skip(self, "not 2D");
            if (self.startBone == null || self.endBone == null) return false;
            if (self.moveToTarget != null && self.moveToTarget.enableMoving && self.moveToTarget.Target != null)
                return Skip(self, "moves to a target");
            List<Transform> bones = self.Transforms;
            int n = bones != null ? bones.Count : 0;
            if (n < 2 || offsets == null || offsets.Count != n - 1) return false;
            // The game's first frame records the pose; the fast path starts on the next.
            if (lastPositions == null || lastPositions.Count != n || lastLocalPositions == null) return false;
            for (int i = 0; i < n; i++)
            {
                if (bones[i] == null) return false;
                if (i > 0 && bones[i].parent != bones[i - 1]) return Skip(self, "bone " + i + " isn't the child of bone " + (i - 1));
            }
            // The pin pass restores every bone's local position from the last frame's list, unchecked.
            if (self.pinEndBone && lastLocalPositions.Count < n - 1) return false;

            Transform root = bones[0].parent;
            Matrix4x4 rootWorld = root != null ? root.localToWorldMatrix : Matrix4x4.identity;
            Quaternion rootRot = root != null ? root.rotation : Quaternion.identity;

            // The chain's local pose, read once: the passes below work on it, and only what changed is written back.
            if (s_Lp.Length < n)
            {
                s_Lp = new Vector3[n];
                s_Lr = new Quaternion[n];
                s_Ls = new Vector3[n];
                s_Lr0 = new Quaternion[n];
                s_Lp0 = new Vector3[n];
            }
            for (int i = 0; i < n; i++)
            {
                Transform t = bones[i];
                s_Lp0[i] = s_Lp[i] = t.localPosition;
                s_Lr0[i] = s_Lr[i] = t.localRotation;
                s_Ls[i] = t.localScale;
            }

            // UpdateRig's loop: each bone but the last aims at where the next bone was last frame.
            if (s_Targets.Length < n) s_Targets = new Vector3[n];
            for (int i = 0; i < n; i++) s_Targets[i] = lastPositions[i];
            AimAt(n, s_Targets, offsets, lastLocalPositions, lastLocalPositions.Count, rootWorld, rootRot);

            if (self.pinEndBone)
            {
                // ApplyPinConstraint: FABRIK between the root bone and the pin, on this frame's positions, then the
                // same aim at the solved positions.
                if (s_Pin.Length < n) s_Pin = new Vector3[n];
                if (s_Lengths.Length < n) s_Lengths = new float[n];
                Vector3[] p = s_Pin;
                float[] len = s_Lengths;
                Vector3 target = self.pinTarget != null ? self.pinTarget.position : pinnedPosition;
                for (int i = 0; i < n; i++) p[i] = s_Positions[i];
                Vector3 start = p[0];
                for (int j = 0; j < n - 1; j++) len[j] = Vector3.Distance(p[j], p[j + 1]);
                for (int k = 0; k < self.pinIterations; k++)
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
                AimAt(n, p, offsets, lastLocalPositions, n, rootWorld, rootRot);
            }

            for (int i = 0; i < n - 1; i++)
            {
                Transform t = bones[i];
                // Exact compares: Unity's == on these types is approximate, and the game writes every frame.
                Quaternion r = s_Lr[i], r0 = s_Lr0[i];
                if (r.x != r0.x || r.y != r0.y || r.z != r0.z || r.w != r0.w) t.localRotation = r;
                Vector3 v = s_Lp[i], v0 = s_Lp0[i];
                if (v.x != v0.x || v.y != v0.y || v.z != v0.z) t.localPosition = v;
            }
            lastPositions.Clear();
            lastPositions.AddRange(s_Positions);
            lastLocalPositions.Clear();
            for (int i = 0; i < n; i++) lastLocalPositions.Add(s_Lp[i]);
            return true;
        }

        // For each bone but the last, as ChainBones.LookToPositionByOffsetApplied and the 2D flattening do: aim it at
        // targets[i + 1] with its offset, keep only the rotation about z, and put its local position back (not the root
        // bone's). Works on the pose in s_Lp / s_Lr / s_Ls; leaves every bone's world position in s_Positions.
        static void AimAt(int n, Vector3[] targets, List<Quaternion> offsets, List<Vector3> locals, int keepLocals,
                          Matrix4x4 parentWorld, Quaternion parentRot)
        {
            s_Positions.Clear();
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
                s_Positions.Add(new Vector3(parentWorld.m03, parentWorld.m13, parentWorld.m23));
            }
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
    }
}
