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
        static int s_IdBatchColor;
        static int s_IdBatchColorAdd;
        static int s_IdBatchNoiseScale;
        static int s_IdBatchSize;
        static int s_IdBatchScale;
        static int s_IdBatchOffset;
        static int s_IdBatchCircleMaskOffset;
        static int s_IdBatchAngle;
        static int s_IdBatchDistortion;
        static int s_IdBatchBottomOffset;
        static int s_IdBatchPixelate;
        static int s_IdBatchNoiseTex;
        static int s_IdBatchMainTex;
        static int s_IdBatchWorldToMask;
        static int s_IdBatchAlphaTex;
        static int s_IdBatchAlpha;
        static int s_IdBatchBrightnessFade;
        static int s_IdBatchHitEffectBlend;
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
            s_IdBatchColor = Shader.PropertyToID("_Color");
            s_IdBatchColorAdd = Shader.PropertyToID("_ColorAdd");
            s_IdBatchNoiseScale = Shader.PropertyToID("_NoiseScale");
            s_IdBatchSize = Shader.PropertyToID("_Size");
            s_IdBatchScale = Shader.PropertyToID("_Scale");
            s_IdBatchOffset = Shader.PropertyToID("_Offset");
            s_IdBatchCircleMaskOffset = Shader.PropertyToID("_CircleMaskOffset");
            s_IdBatchAngle = Shader.PropertyToID("_Angle");
            s_IdBatchDistortion = Shader.PropertyToID("_DistortionStrength");
            s_IdBatchBottomOffset = Shader.PropertyToID("_FireBottomOffset");
            s_IdBatchPixelate = Shader.PropertyToID("_PixelateAmount");
            s_IdBatchNoiseTex = Shader.PropertyToID("_NoiseTex");
            s_IdBatchMainTex = Shader.PropertyToID("_MainTex");
            s_IdBatchWorldToMask = Shader.PropertyToID("_WorldToMask");
            s_IdBatchAlphaTex = Shader.PropertyToID("_AlphaTex");
            s_IdBatchAlpha = Shader.PropertyToID("_Alpha");
            s_IdBatchBrightnessFade = Shader.PropertyToID("_Brightness_Fade_1");
            s_IdBatchHitEffectBlend = Shader.PropertyToID("_HitEffectBlend");
        }

        static bool HasExternalFireMpbProperties(MaterialPropertyBlock mpb)
        {
            if (mpb == null) return false;
            EnsureFireBatchPropIds();
            return mpb.HasProperty(s_IdBatchColor) ||
                   mpb.HasProperty(s_IdBatchColorAdd) ||
                   mpb.HasProperty(s_IdBatchNoiseScale) ||
                   mpb.HasProperty(s_IdBatchSize) ||
                   mpb.HasProperty(s_IdBatchScale) ||
                   mpb.HasProperty(s_IdBatchOffset) ||
                   mpb.HasProperty(s_IdBatchCircleMaskOffset) ||
                   mpb.HasProperty(s_IdBatchAngle) ||
                   mpb.HasProperty(s_IdBatchDistortion) ||
                   mpb.HasProperty(s_IdBatchBottomOffset) ||
                   mpb.HasProperty(s_IdBatchPixelate) ||
                   mpb.HasProperty(s_IdBatchNoiseTex) ||
                   mpb.HasProperty(s_IdBatchMainTex) ||
                   mpb.HasProperty(s_IdBatchWorldToMask) ||
                   mpb.HasProperty(s_IdBatchAlphaTex) ||
                   mpb.HasProperty(s_IdBatchAlpha) ||
                   mpb.HasProperty(s_IdBatchBrightnessFade) ||
                   mpb.HasProperty(s_IdBatchHitEffectBlend);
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
            public float MatSizeY;
            public float MatScaleY;
            public float MatOffsetY;
            public float MatAngle;
            public float MatDistortion;
            public float MatBottomOffset;
            public float MatPixelate;
            public float LastColorG = float.NaN;
            public float LastYStretch = float.NaN;
            public bool ColorGDirty = true;
            public bool EndSent;
            public bool HasPreEndHash;
            public int PreEndStateHash;
            public bool SawEndPlaying;
            public int EndDoneTicks;
            public bool EndParked;
            public Animator ParkedAnim;
            public SpriteRenderer HiddenSr;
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

        static bool IsConflictingExternalAnimator(Animator a, Animator ownAnim, bool withoutAnimator)
        {
            if (a == null || ReferenceEquals(a, ownAnim)) return false;
            // When withoutAnimator == true (e.g., level31 Timeline-driven fires) or the fire has no own
            // Animator, ANY Animator on the SpriteRenderer, controller, or ancestor is a conflict.
            if (withoutAnimator || ownAnim == null) return true;
            // When the fire has its own Animator driving Fire:material._YStretch (e.g., RandomDownArrow's
            // FireOnGroundNoEndTime under DownArrowWithFire), an ancestor Animator with a null
            // RuntimeAnimatorController could be Timeline-driven (conflict), whereas a prefab's own
            // non-Timeline RuntimeAnimatorController (with no PlayableDirector ancestor) does not conflict.
            return a.runtimeAnimatorController == null;
        }

        static bool HasExternalAnimatorOrDirector(Transform start, Animator ownAnim, bool withoutAnimator, Transform stopAt)
        {
            Transform cur = start;
            while (cur != null && !ReferenceEquals(cur, stopAt))
            {
                if (cur.GetComponent<PlayableDirector>() != null)
                    return true;
                Animator a = cur.GetComponent<Animator>();
                if (IsConflictingExternalAnimator(a, ownAnim, withoutAnimator))
                    return true;
                cur = cur.parent;
            }
            return false;
        }

        // Excludes renderers whose color or MPB can be driven externally:
        // - MaterialPropertyAnimator / SpriteFlasher on the SpriteRenderer
        // - Any PlayableDirector on the SpriteRenderer, controller, or any ancestor
        // - Any Animator on the SpriteRenderer, controller, or any ancestor that could drive fire material
        //   properties (when withoutAnimator == true, ANY Animator is external, protecting all 17 level31
        //   Timeline fires; when withoutAnimator == false and ownAnim != null, any null-controller Animator
        //   is still treated as potentially Timeline-driven, while a non-Timeline prefab ancestor controller
        //   such as RandomDownArrow/Animator is allowed).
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
                if (cur.GetComponent<PlayableDirector>() != null ||
                    cur.GetComponent<SpriteFlasher>() != null ||
                    cur.GetComponent<ToJ.Mask>() != null)
                    return true;
                Animator a = cur.GetComponent<Animator>();
                if (IsConflictingExternalAnimator(a, ownAnim, withoutAnimator))
                    return true;
                cur = cur.parent;
            }
            if (!sawController && ctrlTr != null && HasExternalAnimatorOrDirector(ctrlTr, ownAnim, withoutAnimator, null))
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
                st.LastYStretch = float.NaN;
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
                    st.MatSizeY = mat.HasProperty(s_IdBatchSize) ? mat.GetVector(s_IdBatchSize).y : 1f;
                    st.MatScaleY = mat.HasProperty(s_IdBatchScale) ? mat.GetVector(s_IdBatchScale).y : 1f;
                    st.MatOffsetY = mat.HasProperty(s_IdBatchOffset) ? mat.GetVector(s_IdBatchOffset).y : 0f;
                    st.MatAngle = mat.HasProperty(s_IdBatchAngle) ? mat.GetFloat(s_IdBatchAngle) : 0f;
                    st.MatDistortion = mat.HasProperty(s_IdBatchDistortion) ? mat.GetFloat(s_IdBatchDistortion) : 1f;
                    st.MatBottomOffset = mat.HasProperty(s_IdBatchBottomOffset) ? mat.GetFloat(s_IdBatchBottomOffset) : 1.3f;
                    st.MatPixelate = mat.HasProperty(s_IdBatchPixelate) ? mat.GetFloat(s_IdBatchPixelate) : 32f;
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

        internal static void ResetFireBatchState(ref object cacheObj)
        {
            var st = cacheObj as FireBatchState;
            if (st != null)
            {
                if (st.ParkedAnim != null)
                {
                    st.ParkedAnim.enabled = true;
                    st.ParkedAnim = null;
                }
                if (st.HiddenSr != null)
                {
                    st.HiddenSr.enabled = true;
                    st.HiddenSr = null;
                }
                st.EndSent = false;
                st.HasPreEndHash = false;
                st.PreEndStateHash = 0;
                st.SawEndPlaying = false;
                st.EndDoneTicks = 0;
                st.EndParked = false;
                st.Resolved = false;
                st.CheckedConflict = false;
                st.LastColorG = float.NaN;
                st.LastYStretch = float.NaN;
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
        // even while _YStretch animates. Externally animated / Timeline-driven fires keep color.g = 1.0 and
        // leave their MaterialPropertyBlock untouched so unrelated MPB properties (_Color, _Size,
        // _DistortionStrength, etc.) are never cleared.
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
                if (st.HasConflict || !st.CanPackYStretch)
                    return false;
                bool hadMpb = sr.HasPropertyBlock();
                if (hadMpb)
                {
                    if (s_FireScratchMpb == null) s_FireScratchMpb = new MaterialPropertyBlock();
                    sr.GetPropertyBlock(s_FireScratchMpb);
                    if (HasExternalFireMpbProperties(s_FireScratchMpb))
                    {
                        Color curC = sr.color;
                        if (curC.g != 1f)
                        {
                            curC.g = 1f;
                            sr.color = curC;
                        }
                        st.LastColorG = 1f;
                        st.ColorGDirty = false;
                        st.HasConflict = true;
                        return false;
                    }
                }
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
                st.LastYStretch = value;
                st.ColorGDirty = (g != 1f);
                if (hadMpb)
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

        static void TryParkEndedFireAnimator(FireBatchState st, SpriteRenderer sr, Animator animator)
        {
            if (!st.EndSent || st.EndParked || animator == null || !animator.isActiveAndEnabled) return;
            if (animator.IsInTransition(0))
            {
                st.SawEndPlaying = true;
                st.EndDoneTicks = 0;
                return;
            }
            AnimatorStateInfo info = animator.GetCurrentAnimatorStateInfo(0);
            if (!st.HasPreEndHash)
            {
                st.HasPreEndHash = true;
                st.PreEndStateHash = info.shortNameHash;
                // If already in the non-looping end state with normalizedTime < 1, mark end as playing.
                if (!info.loop && info.normalizedTime < 1f)
                    st.SawEndPlaying = true;
                return;
            }
            if (info.shortNameHash != st.PreEndStateHash || (!info.loop && info.normalizedTime < 1f))
                st.SawEndPlaying = true;
            if (!st.SawEndPlaying || info.loop || info.normalizedTime < 1f)
            {
                st.EndDoneTicks = 0;
                return;
            }
            // Wait one full settled frame at normalizedTime >= 1.0 so final keyframes have been applied and drained.
            if (st.EndDoneTicks < 1)
            {
                st.EndDoneTicks++;
                return;
            }
            animator.enabled = false;
            st.ParkedAnim = animator;
            st.EndParked = true;

            // FireOnGround_End leaves the Fire child active at _YStretch=2.50 (mathematically 0 alpha everywhere)
            // for 7.58s until the pool returns it; hide the invisible quad until pool reuse in FireOnEnable.
            if (sr != null && sr.enabled)
            {
                bool srInactive = (st.SrGo == null || !st.SrGo.activeInHierarchy);
                float finalYs = !float.IsNaN(st.LastYStretch)
                    ? st.LastYStretch
                    : DecodeFireYStretchFromColorGreen(sr.color.g, st.BaseYStretch);
                if (srInactive || IsFireFullyInvisibleAtYStretch(
                        finalYs, st.MatSizeY, st.MatScaleY, st.MatOffsetY, st.MatAngle,
                        st.MatDistortion, st.MatBottomOffset, st.MatPixelate))
                {
                    sr.enabled = false;
                    st.HiddenSr = sr;
                }
            }
        }

        // Added as FireFXController.LateUpdate() by the VitaSwitchCuts pass (guarded by s_FireBatch).
        // FireOnGround's Animator clips animate Fire:material._YStretch directly via Radical's native material
        // curve, which writes into the SpriteRenderer's MaterialPropertyBlock between Update and LateUpdate.
        // Drains that _YStretch into SpriteRenderer.color.g and clears the MPB before rendering so all active
        // ground fires batch into a single draw call even while growing/shrinking. Once the non-looping End
        // clip finishes, parks the zombie Animator and hides the mathematically-invisible flame quad until
        // pool reuse (FireOnEnable), eliminating 7.58s of per-frame Animator ticks, MPB ping-pong, and GPU fill.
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
            if (st != null && st.EndParked) return;
            if (st == null || !st.Resolved || !ReferenceEquals(sr, st.LastSr) ||
                !ReferenceEquals(controller, st.LastController) || withoutAnimator != st.LastWithoutAnimator)
                st = ResolveFireBatchState(sr, controller, withoutAnimator, ref cacheObj);
            if (!st.IsFireMat || st.HasConflict || !st.CanPackYStretch) return;

            bool srActive = (st.SrGo != null && st.SrGo.activeInHierarchy);
            if (!srActive)
            {
                TryParkEndedFireAnimator(st, sr, animator);
                return;
            }

            if (sr.HasPropertyBlock())
            {
                if (s_FireScratchMpb == null) s_FireScratchMpb = new MaterialPropertyBlock();
                sr.GetPropertyBlock(s_FireScratchMpb);
                if (HasExternalFireMpbProperties(s_FireScratchMpb))
                {
                    Color curC = sr.color;
                    if (curC.g != 1f)
                    {
                        curC.g = 1f;
                        sr.color = curC;
                    }
                    st.LastColorG = 1f;
                    st.ColorGDirty = false;
                    st.HasConflict = true;
                    return;
                }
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
                st.LastYStretch = ys;
                st.ColorGDirty = (g != 1f);
                sr.SetPropertyBlock(null);
                TryParkEndedFireAnimator(st, sr, animator);
                return;
            }

            // Check end-of-clip parking BEFORE resetting ColorGDirty so a settled final frame whose
            // Animator did not emit a new MPB still sees st.LastYStretch (e.g. 2.50) and parks cleanly
            // without reverting sr.color.g back to 1.0.
            if (st.EndSent)
            {
                TryParkEndedFireAnimator(st, sr, animator);
                if (st.EndParked) return;
            }

            // When the Animator's curve returns to sharedMaterial._YStretch after we cleared the MPB on the
            // previous frame, Radical's native animator sees cur == sharedMaterial._YStretch == v[0] and does
            // not re-create an MPB. Reset color.g back to 1.0 once whenever the Animator actively ticked.
            if (st.ColorGDirty)
            {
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
                    st.LastYStretch = st.BaseYStretch;
                    st.ColorGDirty = false;
                }
            }
        }
    }
}
