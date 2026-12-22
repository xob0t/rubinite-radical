// FireFXController per-instance _Seed / _YStretch color-channel batching helpers for Rubinite on Radical.
// Partial of VitaSwitchCuts kept decoupled from scene/UI types so unit tests compile and exercise the exact
// production implementation directly (C# 5, zero reflection).

using System;
using UnityEngine;
using UnityEngine.Playables;

namespace RubCompat
{
    public static partial class VitaSwitchCuts
    {
        public static bool s_FireBatch;
        static bool s_FireBatchPropIdsReady;
        static int s_IdYStretch;
        static int s_IdSeed;
        static MaterialPropertyBlock s_FireScratchMpb;
        static int s_FireTimeFrame = -1;
        static float s_FireTimeNow;
        static float s_FireDeltaTime;

        static void EnsureFireBatchPropIds()
        {
            if (s_FireBatchPropIdsReady) return;
            s_FireBatchPropIdsReady = true;
            s_IdYStretch = Shader.PropertyToID("_YStretch");
            s_IdSeed = Shader.PropertyToID("_Seed");
        }

        sealed class FireBatchState
        {
            public SpriteRenderer LastSr;
            public GameObject SrGo;
            public Component LastController;
            public bool LastWithoutAnimator;
            public bool Resolved;
            public bool CheckedConflict;
            public bool HasConflict;
            public Material LastMat;
            public bool IsFireMat;
            public float BaseSeed;
            public float BaseYStretch;
            public bool CanPackYStretch;
            public float LastColorG = float.NaN;
            public bool ColorGDirty = true;
            public bool EndSent;
        }

        static partial void EnsureFireBatchInit();

        static bool IsFireShaderMaterial(Material m)
        {
            if (m == null) return false;
            Shader sh = m.shader;
            if (sh == null) return false;
            string n = sh.name;
            return n == "Shader Graphs/Fire_BakedNoise" || n == "Shader Graphs/Fire";
        }

        static void ApplyFireSeedColor(SpriteRenderer sr, float baseSeed, float seed)
        {
            Color c = sr.color;
            float r = ComputeFireColorRedForSeed(seed, baseSeed);
            if (c.r != r)
            {
                c.r = r;
                sr.color = c;
            }
        }

        static bool HasExternalAnimatorOrDirector(Transform start, Animator ownAnim, Transform stopAt)
        {
            Transform cur = start;
            while (cur != null && !ReferenceEquals(cur, stopAt))
            {
                if (cur.GetComponent<PlayableDirector>() != null)
                    return true;
                Animator a = cur.GetComponent<Animator>();
                if (a != null && !ReferenceEquals(a, ownAnim))
                    return true;
                cur = cur.parent;
            }
            return false;
        }

        // Excludes renderers whose color or MPB can be driven externally:
        // - MaterialPropertyAnimator / SpriteFlasher on the SpriteRenderer
        // - Any PlayableDirector on the SpriteRenderer, controller, or any ancestor
        // - Any Animator on the SpriteRenderer, controller, or any ancestor other than the
        //   FireFXController's own Animator (when withoutAnimator == true, ANY Animator is external;
        //   protects Timeline-driven fires such as level31 where an ancestor Animator writes _YStretch,
        //   _Size, and _DistortionStrength into the MPB alongside FireFXController's coroutine).
        static bool HasExternalFireAnimationConflict(SpriteRenderer sr, Component controller, bool withoutAnimator)
        {
            if (sr == null) return false;
            if (sr.GetComponent<MaterialPropertyAnimator>() != null ||
                sr.GetComponent<SpriteFlasher>() != null)
                return true;

            Animator ownAnim = (!withoutAnimator && controller != null)
                ? controller.GetComponent<Animator>()
                : null;

            Transform srTr = sr.transform;
            Transform ctrlTr = controller != null ? controller.transform : null;
            bool sawController = false;
            Transform cur = srTr;
            while (cur != null)
            {
                if (ReferenceEquals(cur, ctrlTr)) sawController = true;
                if (cur.GetComponent<PlayableDirector>() != null)
                    return true;
                Animator a = cur.GetComponent<Animator>();
                if (a != null && !ReferenceEquals(a, ownAnim))
                    return true;
                cur = cur.parent;
            }
            if (!sawController && ctrlTr != null && HasExternalAnimatorOrDirector(ctrlTr, ownAnim, null))
                return true;
            return false;
        }

        static FireBatchState ResolveFireBatchState(
            SpriteRenderer sr,
            Component controller,
            bool withoutAnimator,
            ref object cacheObj)
        {
            var st = cacheObj as FireBatchState;
            if (st == null)
            {
                st = new FireBatchState();
                cacheObj = st;
            }
            if (!ReferenceEquals(sr, st.LastSr) ||
                !ReferenceEquals(controller, st.LastController) ||
                withoutAnimator != st.LastWithoutAnimator)
            {
                st.LastSr = sr;
                st.SrGo = sr != null ? sr.gameObject : null;
                st.LastController = controller;
                st.LastWithoutAnimator = withoutAnimator;
                st.Resolved = false;
                st.CheckedConflict = false;
                st.HasConflict = false;
                st.LastMat = null;
                st.IsFireMat = false;
                st.BaseSeed = 0f;
                st.BaseYStretch = 1f;
                st.CanPackYStretch = false;
                st.LastColorG = float.NaN;
                st.ColorGDirty = true;
            }
            if (sr == null) return st;
            Material mat = sr.sharedMaterial;
            if (!ReferenceEquals(mat, st.LastMat))
            {
                st.LastMat = mat;
                st.IsFireMat = IsFireShaderMaterial(mat);
                if (st.IsFireMat)
                {
                    EnsureFireBatchPropIds();
                    st.BaseSeed = mat.HasProperty(s_IdSeed) ? mat.GetFloat(s_IdSeed) : 0f;
                    st.BaseYStretch = mat.HasProperty(s_IdYStretch) ? mat.GetFloat(s_IdYStretch) : 1f;
                    st.CanPackYStretch = CanPackFireYStretchInColor(st.BaseYStretch);
                }
                else
                {
                    st.BaseSeed = 0f;
                    st.BaseYStretch = 1f;
                    st.CanPackYStretch = false;
                }
            }
            if (!st.CheckedConflict && st.IsFireMat)
            {
                st.CheckedConflict = true;
                st.HasConflict = HasExternalFireAnimationConflict(sr, controller, withoutAnimator);
            }
            st.Resolved = true;
            return st;
        }

        static void ResetFireBatchState(ref object cacheObj)
        {
            var st = cacheObj as FireBatchState;
            if (st != null)
            {
                st.EndSent = false;
                st.Resolved = false;
                st.CheckedConflict = false;
                st.LastColorG = float.NaN;
                st.ColorGDirty = true;
            }
        }

        // Prepended to FireFXController.Update() by the VitaSwitchCuts pass (guarded by s_FireBatch).
        // Caches Time.time once per frame and avoids redundant SetEnd() / Animator.SetBool(End, true) calls
        // on every frame after endTime has elapsed (FireOnGround stays alive in the pool for 8s past endTime).
        public static bool FireShouldSkipUpdate(
            float startTime,
            float endTime,
            bool isNoEndTime,
            bool withoutAnimator,
            ref object cacheObj)
        {
            if (isNoEndTime) return true;
            var st = cacheObj as FireBatchState;
            if (!withoutAnimator && st != null && st.EndSent) return true;
            int f = FrameClock.Count;
            if (f != s_FireTimeFrame)
            {
                s_FireTimeFrame = f;
                s_FireTimeNow = Time.time;
                s_FireDeltaTime = Time.deltaTime;
            }
            if (s_FireTimeNow <= startTime + endTime) return true;
            if (!withoutAnimator)
            {
                if (st == null)
                {
                    st = new FireBatchState();
                    cacheObj = st;
                }
                st.EndSent = true;
            }
            return false;
        }

        // Prepended to FireFXController.SetFloat(int propertyId, float value) by the VitaSwitchCuts pass.
        // Carries _Seed in SpriteRenderer.color.r and _YStretch scale (value / sharedMaterial._YStretch) in
        // SpriteRenderer.color.g (unused for RGB output by Fire/Fire_BakedNoise; preserves color.a) without
        // allocating or setting a MaterialPropertyBlock, so Radical batches identical-material fire sprites
        // even while _YStretch animates. Externally animated / Timeline-driven fires are excluded so color.g
        // stays 1.0 and their MPB properties (_YStretch, _Size, _DistortionStrength) are preserved untouched.
        public static bool FireSetFloat(
            SpriteRenderer sr,
            Component controller,
            bool withoutAnimator,
            ref MaterialPropertyBlock propertyBlock,
            int seedId,
            int yStretchId,
            float yStretchMin,
            int propertyId,
            float value,
            ref object cacheObj)
        {
            EnsureFireBatchInit();
            if (!s_FireBatch || sr == null) return false;
            FireBatchState st = ResolveFireBatchState(sr, controller, withoutAnimator, ref cacheObj);
            if (!st.IsFireMat) return false;
            if (propertyId == seedId)
            {
                ApplyFireSeedColor(sr, st.BaseSeed, value);
                return true;
            }
            if (propertyId == yStretchId)
            {
                if (st.HasConflict || !st.CanPackYStretch) return false;
                float g = ComputeFireColorGreenForYStretch(value, st.BaseYStretch);
                if (g != st.LastColorG)
                {
                    Color c = sr.color;
                    if (c.g != g)
                    {
                        c.g = g;
                        sr.color = c;
                    }
                    st.LastColorG = g;
                }
                st.ColorGDirty = (g != 1f);
                if (sr.HasPropertyBlock())
                {
                    if (propertyBlock != null) propertyBlock.Clear();
                    sr.SetPropertyBlock(null);
                }
                return true;
            }
            return false;
        }

        // Prepended to FireFXController.GetFloat(int propertyId) by the VitaSwitchCuts pass (guarded by s_FireBatch).
        // Decodes _YStretch from SpriteRenderer.color.g (and _Seed from color.r) when no MPB is present so
        // NoAnimatorStart/NoAnimatorEnd coroutines read the exact current value.
        public static bool FireGetFloat(
            SpriteRenderer sr,
            Component controller,
            bool withoutAnimator,
            int seedId,
            int yStretchId,
            int propertyId,
            ref object cacheObj,
            out float value)
        {
            value = 0f;
            if (sr == null || sr.HasPropertyBlock()) return false;
            FireBatchState st = ResolveFireBatchState(sr, controller, withoutAnimator, ref cacheObj);
            if (!st.IsFireMat || st.HasConflict) return false;
            if (propertyId == yStretchId && st.CanPackYStretch)
            {
                value = DecodeFireYStretchFromColorGreen(sr.color.g, st.BaseYStretch);
                return true;
            }
            if (propertyId == seedId)
            {
                value = st.BaseSeed + sr.color.r - 1f;
                return true;
            }
            return false;
        }

        // Added as FireFXController.LateUpdate() by the VitaSwitchCuts pass (guarded by s_FireBatch).
        // FireOnGround's Animator clips animate Fire:material._YStretch directly via Radical's native material
        // curve, which writes into the SpriteRenderer's MaterialPropertyBlock between Update and LateUpdate.
        // Drains that _YStretch into SpriteRenderer.color.g and clears the MPB before rendering so all active
        // ground fires batch into a single draw call even while growing/shrinking.
        public static void FireLateUpdate(
            SpriteRenderer sr,
            Component controller,
            Animator animator,
            bool withoutAnimator,
            int yStretchId,
            ref object cacheObj)
        {
            if (withoutAnimator || sr == null) return;
            var st = cacheObj as FireBatchState;
            if (st == null || !st.Resolved || !ReferenceEquals(sr, st.LastSr) ||
                !ReferenceEquals(controller, st.LastController) || withoutAnimator != st.LastWithoutAnimator)
                st = ResolveFireBatchState(sr, controller, withoutAnimator, ref cacheObj);
            if (!st.IsFireMat || st.HasConflict || !st.CanPackYStretch) return;

            if (sr.HasPropertyBlock())
            {
                if (s_FireScratchMpb == null) s_FireScratchMpb = new MaterialPropertyBlock();
                sr.GetPropertyBlock(s_FireScratchMpb);
                float ys = s_FireScratchMpb.GetFloat(yStretchId);
                if (ys == 0f && !s_FireScratchMpb.HasFloat(yStretchId)) return;
                float g = ComputeFireColorGreenForYStretch(ys, st.BaseYStretch);
                if (g != st.LastColorG)
                {
                    Color c = sr.color;
                    if (c.g != g)
                    {
                        c.g = g;
                        sr.color = c;
                    }
                    st.LastColorG = g;
                }
                st.ColorGDirty = (g != 1f);
                sr.SetPropertyBlock(null);
                return;
            }

            // When the Animator's curve returns to sharedMaterial._YStretch after we cleared the MPB on the
            // previous frame, Radical's native animator sees cur == sharedMaterial._YStretch == v[0] and does
            // not re-create an MPB. Reset color.g back to 1.0 once whenever the Animator actively ticked.
            if (!st.ColorGDirty) return;
            if (st.SrGo == null || !st.SrGo.activeInHierarchy) return;
            int f = FrameClock.Count;
            if (f != s_FireTimeFrame)
            {
                s_FireTimeFrame = f;
                s_FireTimeNow = Time.time;
                s_FireDeltaTime = Time.deltaTime;
            }
            if (animator != null && animator.isActiveAndEnabled &&
                (s_FireDeltaTime > 0f || animator.updateMode == AnimatorUpdateMode.UnscaledTime))
            {
                Color c = sr.color;
                if (c.g != 1f)
                {
                    c.g = 1f;
                    sr.color = c;
                }
                st.LastColorG = 1f;
                st.ColorGDirty = false;
            }
        }
    }
}
