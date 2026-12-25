// PS Vita boss-scene hot-script IL optimization helpers for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Behaviour is strictly identical to unpatched game scripts (same gameplay, hitboxes, ordering, and rendered frames).
// Targeted from real-console per-class profiling on EyesTreeLevel and WitchLevel.
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_BOSS_SCRIPTS     = 1|0  Master switch (Vita default 1, PC default 0)
//   RUBINITE_BOSS_LIGHT_FLASH = 1|0  LightFlash managed curve eval + alpha written when the renderer's differs + shared hub dt (default: master)
//   RUBINITE_BOSS_FOCUS_ITEM  = 1|0  FocusItem SetAlpha/SetDistanceWarningArrowAngle/HandleDistanceWarningInput fast paths (default: master)
//   RUBINITE_BOSS_TREE_LINE   = 1|0  TreeRootLine.LateUpdate layout cache + loop hoisting (default: master)
//   RUBINITE_BOSS_EYE_MOVE    = 1|0  EyeMoveController.Update shared target/bounds cache + write-on-change (default: master)
//   RUBINITE_BOSS_PARALLAX    = 1|0  ParallaxObject.LateUpdate cached Camera.main + one position write, when the transform's differs (default: master)
//   RUBINITE_BOSS_PLAYER_UI   = 1|0  PlayerUI setHPBarWithAttrMaxHP maxHP cache + SetActive guard (default: master)
//   RUBINITE_BOSS_COMBUSTION  = 1|0  Combustion_Debuff SetActive guards + cached Camera.main screenFX sync (current-value compare) (default: master)
//   RUBINITE_BOSS_TEXT_SIZE   = 1|0  TextAutoSetRectSize.LateUpdate skip preferredWidth/Height on unchanged text (default: master)
//   RUBINITE_BOSS_MISC        = 1|0  RenderTextureResizeWithScreen + ChangeAllInOneValue + ShootAction SetActive (default: master)

using System;
using PugTool.Unity.Singleton;
using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

namespace RubCompat
{
    public static partial class VitaBossScriptCuts
    {
        // Public static flags checked directly in Cecil-injected IL BEFORE evaluating helper arguments,
        // keeping PC default builds (all false) completely untouched with zero overhead.
        public static bool s_LightFlash;
        public static bool s_FocusItem;
        public static bool s_TreeRootLine;
        public static bool s_EyeMove;
        public static bool s_Parallax;
        public static bool s_PlayerUI;
        public static bool s_Combustion;
        public static bool s_TextSize;
        public static bool s_Misc;

        static bool s_Installed;
        static bool s_IsVita;

        // Shared per-frame hub deltaTime (sampled once per FrameCallbackHub.Runner.Update).
        static bool s_HubActive;
        static float s_HubDt;

        // Shared per-frame player position cache (for FocusItem).
        static int s_PlayerPosFrame = -1;
        static PlayerCore s_CachedPlayer;
        static Transform s_CachedPlayerTr;
        static Vector3 s_CachedPlayerPos;

        // Shared per-frame EyeMoveController target cache.
        static int s_EyeTargetFrame = -1;
        static Transform s_EyeTargetTr;
        static Vector3 s_EyeTargetPos;
        static float s_EyeDt;

        // Shared per-frame screen/renderScale cache (for RenderTextureResizeWithScreen).
        static int s_RtFrame = -1;
        static int s_ScreenW;
        static int s_ScreenH;
        static float s_RenderScale;

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            s_IsVita = VitaEnv.IsVita();

            bool master = VitaEnv.GetBool("RUBINITE_BOSS_SCRIPTS", "RADICAL_GAME_BOSS_SCRIPTS", s_IsVita);
            s_LightFlash = VitaEnv.GetBool("RUBINITE_BOSS_LIGHT_FLASH", "RADICAL_GAME_BOSS_LIGHT_FLASH", master);
            s_FocusItem = VitaEnv.GetBool("RUBINITE_BOSS_FOCUS_ITEM", "RADICAL_GAME_BOSS_FOCUS_ITEM", master);
            s_TreeRootLine = VitaEnv.GetBool("RUBINITE_BOSS_TREE_LINE", "RADICAL_GAME_BOSS_TREE_LINE", master);
            s_EyeMove = VitaEnv.GetBool("RUBINITE_BOSS_EYE_MOVE", "RADICAL_GAME_BOSS_EYE_MOVE", master);
            s_Parallax = VitaEnv.GetBool("RUBINITE_BOSS_PARALLAX", "RADICAL_GAME_BOSS_PARALLAX", master);
            s_PlayerUI = VitaEnv.GetBool("RUBINITE_BOSS_PLAYER_UI", "RADICAL_GAME_BOSS_PLAYER_UI", master);
            s_Combustion = VitaEnv.GetBool("RUBINITE_BOSS_COMBUSTION", "RADICAL_GAME_BOSS_COMBUSTION", master);
            s_TextSize = VitaEnv.GetBool("RUBINITE_BOSS_TEXT_SIZE", "RADICAL_GAME_BOSS_TEXT_SIZE", master);
            s_Misc = VitaEnv.GetBool("RUBINITE_BOSS_MISC", "RADICAL_GAME_BOSS_MISC", master);

            bool any = s_LightFlash || s_FocusItem || s_TreeRootLine || s_EyeMove ||
                       s_Parallax || s_PlayerUI || s_Combustion ||
                       s_TextSize || s_Misc;
            if (!any) return;

            SceneManager.sceneLoaded += OnSceneLoaded;

            Debug.Log(
                "RUB_BOSS_SCRIPTS target=" + (s_IsVita ? "vita" : "pc") +
                " light=" + (s_LightFlash ? "1" : "0") +
                " focus=" + (s_FocusItem ? "1" : "0") +
                " tline=" + (s_TreeRootLine ? "1" : "0") +
                " eye=" + (s_EyeMove ? "1" : "0") +
                " parallax=" + (s_Parallax ? "1" : "0") +
                " pui=" + (s_PlayerUI ? "1" : "0") +
                " comb=" + (s_Combustion ? "1" : "0") +
                " text=" + (s_TextSize ? "1" : "0") +
                " misc=" + (s_Misc ? "1" : "0"));
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return;
            if (mode == LoadSceneMode.Single)
                s_HubActive = false;
            FrameClock.ClearMainCamera();
            s_PlayerPosFrame = -1;
            s_CachedPlayer = null;
            s_CachedPlayerTr = null;
            s_EyeTargetFrame = -1;
            s_EyeTargetTr = null;
            s_RtFrame = -1;
        }

        static bool TryGetMainCam(out Camera cam, out Transform tr)
        {
            cam = FrameClock.MainCamera(out tr);
            return !ReferenceEquals(tr, null);
        }

        static PlayerCore ResolvePlayer(ref PlayerCore mPlayer)
        {
            if (ReferenceEquals(mPlayer, null) || !(bool)mPlayer)
            {
                mPlayer = GamePlayCore.Instance.player;
            }
            return mPlayer;
        }

        static Vector3 GetPlayerPosCached(PlayerCore player)
        {
            int f = FrameClock.Count;
            if (s_PlayerPosFrame != f || !ReferenceEquals(player, s_CachedPlayer) || ReferenceEquals(s_CachedPlayerTr, null))
            {
                s_PlayerPosFrame = f;
                s_CachedPlayer = player;
                s_CachedPlayerTr = player.transform;
                s_CachedPlayerPos = s_CachedPlayerTr.position;
            }
            return s_CachedPlayerPos;
        }

        // ------------------------------------------------------------ 1. LightFlash + FrameCallbackHub

        public static void BeginHubUpdate()
        {
            s_HubActive = true;
            s_HubDt = Time.deltaTime;
        }

        // A handler in this file may skip a write only when the target already holds the value: it compares with the
        // target's CURRENT value, never with what it wrote last or with the inputs it last wrote from (the rule
        // VitaHotScriptCuts gives, port#153). Another writer may change the target between two calls: an Animator (a
        // light's m_Color.a in 481 LightFlash objects' clips), another script, or, for anything set in world space, any
        // ancestor that moves, turns or scales (a boss's or the player's Rigidbody2D, an animated parent). The game's
        // script puts its value back every frame; a handler that trusted its last write would leave the other value
        // standing.
        sealed class LightFlashCache
        {
            public AnimationCurve Curve;
            public Keyframe[] Keys;
            public int PreWrap;
            public int PostWrap;
            public VariableFloat CachedIntensity;
            public bool HasIntensity;
        }

        static float WrapCurveTime(float t, float t0, float t1, float span, int mode)
        {
            if (mode == 2) // WrapMode.Loop
            {
                float r = (t - t0) % span;
                if (r < 0f) r += span;
                return t0 + r;
            }
            if (mode == 4) // WrapMode.PingPong
            {
                float twoSpan = 2f * span;
                float r = (t - t0) % twoSpan;
                if (r < 0f) r += twoSpan;
                return t0 + (r <= span ? r : twoSpan - r);
            }
            return t < t0 ? t0 : t1;
        }

        // Exact managed equivalent of Radical's NativeAnimationCurve::evaluate_unlocked (runtime/core/object.cpp).
        internal static float EvaluateCurveManaged(Keyframe[] keys, int preWrap, int postWrap, float time)
        {
            if (keys == null || keys.Length == 0) return 0f;
            if (keys.Length == 1) return keys[0].value;
            int last = keys.Length - 1;
            float t0 = keys[0].time;
            float t1 = keys[last].time;
            float span = t1 - t0;
            if (span <= 0f) return keys[0].value;

            if (time < t0)
            {
                if (preWrap != 2 && preWrap != 4) return keys[0].value;
                time = WrapCurveTime(time, t0, t1, span, preWrap);
            }
            else if (time > t1)
            {
                if (postWrap != 2 && postWrap != 4) return keys[last].value;
                time = WrapCurveTime(time, t0, t1, span, postWrap);
            }

            if (time <= t0) return keys[0].value;
            if (time >= t1) return keys[last].value;

            int idx = 0;
            while (idx + 1 < keys.Length && keys[idx + 1].time <= time) idx++;
            if (idx + 1 >= keys.Length) return keys[last].value;

            Keyframe k0 = keys[idx];
            Keyframe k1 = keys[idx + 1];
            if (time == k0.time) return k0.value;
            float dt = k1.time - k0.time;
            if (dt <= 0f) return k0.value;
            if (float.IsInfinity(k0.outTangent) || float.IsInfinity(k1.inTangent)) return k0.value;

            int wm0 = (int)k0.weightedMode;
            int wm1 = (int)k1.weightedMode;
            bool k0Weighted = (wm0 == 2 || wm0 == 3);
            bool k1Weighted = (wm1 == 1 || wm1 == 3);
            if (k0Weighted || k1Weighted)
            {
                const double kDefaultWeight = 1.0 / 3.0;
                double w0 = k0Weighted ? Clamp01Double(k0.outWeight) : kDefaultWeight;
                double w1 = k1Weighted ? Clamp01Double(k1.inWeight) : kDefaultWeight;
                double x = Clamp01Double((double)(time - k0.time) / (double)dt);
                double a = 3.0 * w0 + 3.0 * w1 - 2.0;
                double b = 3.0 * (1.0 - 2.0 * w0 - w1);
                double c = 3.0 * w0;
                double lo = 0.0, hi = 1.0, s = x;
                for (int iter = 0; iter < 32; iter++)
                {
                    double f = ((a * s + b) * s + c) * s - x;
                    if (Math.Abs(f) < 1e-9) break;
                    if (f < 0.0) lo = s;
                    else hi = s;
                    double df = (3.0 * a * s + 2.0 * b) * s + c;
                    double next = (df > 1e-9) ? (s - f / df) : 0.5 * (lo + hi);
                    if (next <= lo || next >= hi) next = 0.5 * (lo + hi);
                    if (Math.Abs(next - s) < 1e-9)
                    {
                        s = next;
                        break;
                    }
                    s = next;
                }
                double y0 = k0.value;
                double y1 = k1.value;
                double p1y = y0 + w0 * (double)dt * (double)k0.outTangent;
                double p2y = y1 - w1 * (double)dt * (double)k1.inTangent;
                double omt = 1.0 - s;
                double y = omt * omt * omt * y0 + 3.0 * omt * omt * s * p1y + 3.0 * omt * s * s * p2y + s * s * s * y1;
                return (float)y;
            }

            float u = (time - k0.time) / dt;
            float u2 = u * u;
            float u3 = u2 * u;
            float h00 = 2f * u3 - 3f * u2 + 1f;
            float h10 = u3 - 2f * u2 + u;
            float h01 = -2f * u3 + 3f * u2;
            float h11 = u3 - u2;
            return h00 * k0.value + h10 * dt * k0.outTangent + h01 * k1.value + h11 * dt * k1.inTangent;
        }

        static double Clamp01Double(double v)
        {
            if (v < 0.0) return 0.0;
            if (v > 1.0) return 1.0;
            return v;
        }

        public static void HandleLightFlashHubUpdate(
            LightFlash self,
            SpriteRenderer lightRenderer,
            bool started,
            ref float delayTimer,
            ref float timer,
            float originAlpha,
            float curveEndTime,
            ref float currentAlphaScale,
            ref object cacheObj)
        {
            if (!started) return;
            float dt = s_HubActive ? s_HubDt : Time.deltaTime;
            if (delayTimer < self.delay)
            {
                delayTimer += dt;
                return;
            }

            var c = cacheObj as LightFlashCache;
            if (c == null)
            {
                c = new LightFlashCache();
                cacheObj = c;
            }

            AnimationCurve curve = self.curve;
            if (!ReferenceEquals(curve, c.Curve))
            {
                c.Curve = curve;
                if (curve != null)
                {
                    c.Keys = curve.keys;
                    c.PreWrap = (int)curve.preWrapMode;
                    c.PostWrap = (int)curve.postWrapMode;
                }
                else
                {
                    c.Keys = null;
                }
            }

            currentAlphaScale = EvaluateCurveManaged(c.Keys, c.PreWrap, c.PostWrap, timer);

            if (!self.IsUsprite)
            {
                VariableFloat intensity = self.intensity;
                if (!ReferenceEquals(intensity, c.CachedIntensity))
                {
                    c.CachedIntensity = intensity;
                    c.HasIntensity = (bool)intensity;
                }

                float a = originAlpha * currentAlphaScale;
                if (c.HasIntensity) a *= intensity.GetValue();

                // The game writes (current r, g, b, a) every frame: the colour keeps whatever else wrote its r, g, b,
                // and the alpha is put back over an Animator's (write defaults) or another script's.
                Color col = lightRenderer.color;
                if (col.a != a)
                {
                    col.a = a;
                    lightRenderer.color = col;
                }
            }

            timer += dt;
            if (timer > curveEndTime) timer = 0f;
        }

        // ------------------------------------------------------------ 2. FocusItem

        sealed class FocusItemCache
        {
            public float LastDistY;
            public bool HasDistY;
            public bool CanvasSearched;
            public Canvas WorldCanvas;
        }

        sealed class BossUiCanvasCache
        {
            public bool CanvasSearched;
            public Canvas WorldCanvas;
        }

        public static void HandleFocusItemSetAlpha(
            FocusItem self,
            SpriteRenderer icon,
            SwitchFocusBarThrottle focusBarThrottle,
            ref float alpha,
            float iconOriginAlpha,
            float countIconOriginAlpha,
            ref object cacheObj)
        {
            if (!self.hideRing)
            {
                bool pauseActive = self.needlePasue;
                if (self.pause.activeSelf != pauseActive) self.pause.SetActive(pauseActive);
                if (self.normal.activeSelf == pauseActive) self.normal.SetActive(!pauseActive);
                if (alpha < 1f)
                {
                    alpha += Time.deltaTime * 5f;
                    if (alpha > 1f) alpha = 1f;
                }
            }
            else if (alpha > 0f)
            {
                alpha -= Time.deltaTime * 5f;
                if (alpha < 0f) alpha = 0f;
            }
            alpha = Mathf.Clamp01(alpha);

            bool wantDec = alpha > 0.5f;
            if (self.Dec_PaintParticle.activeSelf != wantDec) self.Dec_PaintParticle.SetActive(wantDec);

            var c = cacheObj as FocusItemCache;
            if (c == null)
            {
                c = new FocusItemCache();
                cacheObj = c;
            }
            if (!c.CanvasSearched)
            {
                c.CanvasSearched = true;
                Canvas found = self.GetComponentInChildren<Canvas>(true);
                if (!ReferenceEquals(found, null) && (bool)found && found.renderMode == RenderMode.WorldSpace)
                {
                    c.WorldCanvas = found;
                    VitaScriptCuts.TryFreezeCanvasScaler(found);
                }
            }
            if (!ReferenceEquals(c.WorldCanvas, null) && (bool)c.WorldCanvas)
            {
                bool finishActive = !ReferenceEquals(self.finish, null) && (bool)self.finish && self.finish.activeSelf;
                bool wantCanvas = ShouldFocusItemCanvasBeEnabled(alpha, self.focusFillAmount, (int)self.RingState, finishActive);
                if (c.WorldCanvas.enabled != wantCanvas)
                    c.WorldCanvas.enabled = wantCanvas;
            }

            bool hasThrottle = focusBarThrottle != null;
            ImageColorSetter[] setters = self.ImageColorSetters;
            for (int i = 0; i < setters.Length; i++)
            {
                if (!hasThrottle || !focusBarThrottle.OwnsSetterAlpha(i))
                {
                    setters[i].alpha = alpha;
                }
            }

            Image[] images = self.setImageColorAlphaImages;
            for (int j = 0; j < images.Length; j++)
            {
                if (!hasThrottle || !focusBarThrottle.OwnsImageAlpha(j))
                {
                    Image img = images[j];
                    Color col = img.color;
                    if (col.a != alpha)
                    {
                        col.a = alpha;
                        img.color = col;
                    }
                }
            }

            float mult = alpha * self.forAnimationIconAlpha.GetValue();
            float iconA = Mathf.Lerp(0f, iconOriginAlpha, mult);
            Color ic = icon.color;
            if (ic.a != iconA)
            {
                ic.a = iconA;
                icon.color = ic;
            }

            float countA = Mathf.Lerp(0f, countIconOriginAlpha, mult);
            SpriteRenderer countSr = self.FocusCountInIcon;
            Color cc = countSr.color;
            if (cc.a != countA)
            {
                cc.a = countA;
                countSr.color = cc;
            }
        }

        // ImageColorSetter.LateUpdate(): compares against the Image's CURRENT color before writing so
        // unchanged UI graphics on WorldSpace Canvases do not dirty Canvas meshes every frame.
        public static void HandleImageColorSetterLateUpdate(ImageColorSetter self, Image image)
        {
            if (ReferenceEquals(image, null) || !(bool)image) return;
            Color src = self.color;
            float wantA = src.a * self.alpha;
            Color cur = image.color;
            if (ShouldWriteImageColor(cur.r, cur.g, cur.b, cur.a, src.r, src.g, src.b, wantA))
            {
                image.color = new Color(src.r, src.g, src.b, wantA);
            }
        }

        // BossUI.Update(): sleeps inactive WorldSpace BossUI Canvases (alwaysHide or animator-faded alpha <= 0)
        // and freezes late-spawned WorldSpace CanvasScalers while keeping visible world-space HP bars untouched.
        public static void HandleBossUIUpdateCanvas(
            BossUI self,
            Animator animator,
            bool alwaysHide,
            float alpha,
            float hideSpeed,
            ref object cacheObj)
        {
            var c = cacheObj as BossUiCanvasCache;
            if (c == null)
            {
                c = new BossUiCanvasCache();
                cacheObj = c;
            }
            if (!c.CanvasSearched)
            {
                c.CanvasSearched = true;
                Canvas found = self.GetComponentInParent<Canvas>();
                if (ReferenceEquals(found, null) || !(bool)found)
                    found = self.GetComponentInChildren<Canvas>(true);
                if (!ReferenceEquals(found, null) && (bool)found && found.renderMode == RenderMode.WorldSpace)
                {
                    c.WorldCanvas = found;
                    VitaScriptCuts.TryFreezeCanvasScaler(found);
                }
            }
            if (!ReferenceEquals(c.WorldCanvas, null) && (bool)c.WorldCanvas)
            {
                bool hasAnim = !ReferenceEquals(animator, null) && (bool)animator;
                bool want = ShouldWorldBossUiCanvasBeEnabled(true, alwaysHide, hasAnim, alpha, hideSpeed);
                if (c.WorldCanvas.enabled != want)
                    c.WorldCanvas.enabled = want;
            }
        }

        public static void HandleFocusItemDistanceArrow(
            FocusItem self,
            ref PlayerCore mPlayer,
            Transform pivot,
            Transform display,
            ref object cacheObj)
        {
            PlayerCore p = ResolvePlayer(ref mPlayer);
            Vector3 playerPos = GetPlayerPosCached(p);
            Vector2 to = playerPos - pivot.position;
            float z = Vector2.SignedAngle(Vector2.down, to);
            Quaternion q = Quaternion.Euler(new Vector3(0f, 0f, z));
            if (pivot.rotation != q)
            {
                pivot.rotation = q;
            }

            var c = cacheObj as FocusItemCache;
            if (c == null)
            {
                c = new FocusItemCache();
                cacheObj = c;
            }
            float wantY = 0f - (p.criticalStrikeAction.maxDistance + p.Attr.addCriticalStrikeDistance + self.addCriticalStrikeDistance);
            if (!c.HasDistY || wantY != c.LastDistY)
            {
                display.localPosition = new Vector3(0f, wantY, 0f);
                c.LastDistY = wantY;
                c.HasDistY = true;
            }
        }

        public static bool ShouldSkipFocusDistanceInput(
            FocusItem self,
            ref PlayerCore mPlayer,
            Animator distanceWarningArcAnimator)
        {
            PlayerCore p = ResolvePlayer(ref mPlayer);
            if (p.currentAction == p.criticalStrikeAction)
            {
                distanceWarningArcAnimator.Play("Hide", 0);
                return true;
            }
            if (self.currentFocusCount == 0)
            {
                return true;
            }
            if (!SingletonPrefab<ApplicationCore>.Instance.controller.CriticalStrikeButtonDown())
            {
                return true;
            }
            return false;
        }

        // ------------------------------------------------------------ 3. TreeRootLine

        sealed class TreeRootLineCache
        {
            public Animator[] CachedParts;
            public GameObject[] PartGo;
            public Transform[] PartTr;
            public bool[] PartActive;
            public TreeRootPartEye CachedEye;
            public GameObject EyeGo;
            public Transform EyeTr;
            public bool EyeActive;
            public Vector3 LastPosA;
            public Vector3 LastPosB;
            public float LastOffset;
            public int LastEyePosIndex;
            public Quaternion LastRot;
            public bool HasLayout;
        }

        public static void ResetTreeRootLineCache(object cacheObj)
        {
            var c = cacheObj as TreeRootLineCache;
            if (c != null)
            {
                c.HasLayout = false;
            }
        }

        public static bool HandleTreeRootLineLateUpdate(
            TreeRootLine self,
            SpriteRenderer[] partSpriteRenderer,
            ref object cacheObj)
        {
            var c = cacheObj as TreeRootLineCache;
            if (self.isDestory)
            {
                if (c != null) c.HasLayout = false;
                return false;
            }

            if (self.baseSpriteRenderer != null && self.baseSpriteRenderer.sortingOrder != self.sortOrder)
            {
                self.SetSortOrder(self.baseSpriteRenderer.sortingOrder);
            }

            if (self.length <= 0) return true;

            if (c == null)
            {
                c = new TreeRootLineCache();
                cacheObj = c;
            }

            Animator[] parts = self.part;
            int len = parts.Length;
            if (!ReferenceEquals(parts, c.CachedParts))
            {
                c.CachedParts = parts;
                c.PartGo = new GameObject[len];
                c.PartTr = new Transform[len];
                c.PartActive = new bool[len];
                for (int i = 0; i < len; i++)
                {
                    c.PartGo[i] = parts[i].gameObject;
                    c.PartTr[i] = parts[i].transform;
                }
                c.HasLayout = false;
            }

            if (!ReferenceEquals(self.eye, c.CachedEye))
            {
                c.CachedEye = self.eye;
                c.EyeGo = self.eye.gameObject;
                c.EyeTr = self.eye.transform;
                c.HasLayout = false;
            }

            Vector3 posA = self.pointA.position;
            Vector3 posB = self.pointB.position;
            float offset = self.offset;
            int eyeIdx = self.eyePosIndex;

            if (c.HasLayout &&
                posA == c.LastPosA &&
                posB == c.LastPosB &&
                offset == c.LastOffset &&
                eyeIdx == c.LastEyePosIndex)
            {
                return true;
            }

            Vector3 normalized = (posB - posA).normalized;
            float num = Vector2.Distance((Vector2)posA, (Vector2)posB);
            Quaternion rot = Quaternion.FromToRotation((Vector3)Vector2.right, normalized);
            Vector3 normOffset = normalized * offset;
            bool rotChanged = !c.HasLayout || rot != c.LastRot;

            if (!c.HasLayout)
            {
                for (int i = 0; i < len; i++) c.PartActive[i] = c.PartGo[i].activeSelf;
                c.EyeActive = c.EyeGo.activeSelf;
            }

            for (int i = 0; i < len; i++)
            {
                if (num + 1f < (float)i || num == 0f)
                {
                    if (c.PartActive[i])
                    {
                        c.PartGo[i].SetActive(false);
                        c.PartActive[i] = false;
                    }
                    if (i == eyeIdx && c.EyeActive)
                    {
                        c.EyeGo.SetActive(false);
                        c.EyeActive = false;
                    }
                    continue;
                }
                bool wasActive = c.PartActive[i];
                if (!wasActive)
                {
                    c.PartGo[i].SetActive(true);
                    c.PartActive[i] = true;
                }
                if (rotChanged || !wasActive)
                {
                    c.PartTr[i].rotation = rot;
                }
                c.PartTr[i].position = Vector3.Lerp(posB, posA, (float)i / num) + normOffset;
                if (i == eyeIdx && !c.EyeActive)
                {
                    c.EyeGo.SetActive(true);
                    c.EyeActive = true;
                }
            }

            c.EyeTr.position = partSpriteRenderer[eyeIdx].transform.position - 0.5f * normalized;
            c.LastPosA = posA;
            c.LastPosB = posB;
            c.LastOffset = offset;
            c.LastEyePosIndex = eyeIdx;
            c.LastRot = rot;
            c.HasLayout = true;
            return true;
        }

        // ------------------------------------------------------------ 4. EyeMoveController

        sealed class EyeMoveCache
        {
            public bool HasLocalBounds;
            public float LeftX;
            public float RightX;
            public float BottomY;
            public float TopY;
            public bool HasWorldBounds;
            public Vector3 LastCenterPos;
            public float FarY;
            public float NearY;
        }

        static void GetEyeTargetAndDt(Transform target, out Vector3 pos, out float dt)
        {
            int f = FrameClock.Count;
            if (s_EyeTargetFrame != f)
            {
                s_EyeTargetFrame = f;
                s_EyeDt = Time.deltaTime;
                s_EyeTargetTr = target;
                s_EyeTargetPos = target.position;
            }
            else if (!ReferenceEquals(target, s_EyeTargetTr))
            {
                pos = target.position;
                dt = s_EyeDt;
                return;
            }
            pos = s_EyeTargetPos;
            dt = s_EyeDt;
        }

        public static void HandleEyeMoveUpdate(
            EyeMoveController self,
            float toFarLeftAngle,
            float toFarRightAngle,
            ref object cacheObj)
        {
            var c = cacheObj as EyeMoveCache;
            if (c == null)
            {
                c = new EyeMoveCache();
                cacheObj = c;
            }

            if (!c.HasLocalBounds)
            {
                c.LeftX = self.leftPoint.localPosition.x;
                c.RightX = self.rightPoint.localPosition.x;
                c.BottomY = self.bottomPoint.localPosition.y;
                c.TopY = self.topPoint.localPosition.y;
                c.HasLocalBounds = true;
            }

            Vector3 cp = self.centerPoint.position;
            if (!c.HasWorldBounds || cp != c.LastCenterPos)
            {
                c.LastCenterPos = cp;
                c.FarY = self.farPoint.position.y;
                c.NearY = self.nearPoint.position.y;
                c.HasWorldBounds = true;
            }

            Vector3 targetPos;
            float dt;
            GetEyeTargetAndDt(self.target, out targetPos, out dt);

            float dx = cp.x - targetPos.x;
            float dy = cp.y - targetPos.y;
            float angle = Mathf.Atan2(dy, dx) * 57.29578f;
            float x = Mathf.Lerp(c.LeftX, c.RightX, (angle - toFarLeftAngle) / (toFarRightAngle - toFarLeftAngle));
            float y = Mathf.Lerp(c.BottomY, c.TopY, 1f - (targetPos.y - c.FarY) / (c.NearY - c.FarY));

            Transform pupil = self.pupil;
            Vector3 cur = pupil.localPosition;
            Vector3 next = cur + (new Vector3(x, y, 0f) - cur) * dt * self.speed;
            if (next != cur)
            {
                pupil.localPosition = next;
            }
        }

        // ------------------------------------------------------------ 5. ParallaxObject

        // The position is a world position: compared with the transform's current one, since a parent that moves, turns
        // or scales moves it too (30 ParallaxObjects sit under Sanctuary_Art_DefaultOff, whose scale a clip animates).
        sealed class ParallaxCache
        {
            public Transform SelfTr;
        }

        public static void HandleParallaxLateUpdate(ParallaxObject self, ref object cacheObj)
        {
            var c = cacheObj as ParallaxCache;
            if (c == null)
            {
                c = new ParallaxCache();
                c.SelfTr = self.transform;
                cacheObj = c;
            }

            if (!self.enableEditorMode && !Application.isPlaying)
            {
                self.originPos = c.SelfTr.position;
                return;
            }

            Camera cam;
            Transform camTr;
            if (!TryGetMainCam(out cam, out camTr)) return;

            Vector3 pos = camTr.position;
            Vector3 v = pos;
            if (self.useCameraMaxY && pos.y > self.cameraMaxY)
            {
                v.y = self.cameraMaxY;
            }
            Vector3 v2 = (v - self.pivot) * self.z / 10f;
            float x = ((double)(10f - self.parallaxScale.x * self.z) < 0.01)
                ? (self.originPos.x + pos.x)
                : (self.originPos.x + self.parallaxScale.x * v2.x);
            float y = self.originPos.y + self.parallaxScale.y * v2.y;
            Vector3 want = new Vector3(x, y, self.z) + self.offset;

            if (!Vec3Exact(c.SelfTr.position, want)) c.SelfTr.position = want;
        }

        static bool Vec3Exact(Vector3 a, Vector3 b)
        {
            return a.x == b.x && a.y == b.y && a.z == b.z;
        }

        static bool Vec2Exact(Vector2 a, Vector2 b)
        {
            return a.x == b.x && a.y == b.y;
        }

        // ------------------------------------------------------------ 7. PlayerUI

        sealed class PlayerUICache
        {
            public int LastMaxHP;
            public bool HasMaxHP;
        }

        public static void SetActivePlayerUI(GameObject go, bool active)
        {
            if (s_PlayerUI && go.activeSelf == active) return;
            go.SetActive(active);
        }

        public static bool ShouldSkipPlayerUIHPBar(ref float calcMultipleValue, ref object cacheObj)
        {
            var c = cacheObj as PlayerUICache;
            if (c == null)
            {
                c = new PlayerUICache();
                cacheObj = c;
            }
            int maxHP = GamePlayCore.Instance.player.Attr.maxHP;
            if (c.HasMaxHP && maxHP == c.LastMaxHP)
            {
                return true;
            }
            c.LastMaxHP = maxHP;
            c.HasMaxHP = true;
            return false;
        }

        // ------------------------------------------------------------ 8. Combustion_Debuff

        // The screen fire is a child of the player (GamePlayCore/Player/Debuffs/Combustion/ScreenFX, under the player's
        // Rigidbody2D): when the player walks and the camera stays (an arena's confiner edge), the player carries it off
        // the camera. Compared with its current position and scale, as the game puts both back every frame.
        sealed class CombustionCache
        {
            public GameObject CachedScreenFx;
            public Transform ScreenFxTr;
        }

        public static void SetActiveCombustion(GameObject go, bool active)
        {
            if (s_Combustion && go.activeSelf == active) return;
            go.SetActive(active);
        }

        public static void SyncCombustionScreenFX(GameObject screenFX, ref object cacheObj)
        {
            Camera cam;
            Transform camTr;
            if (!TryGetMainCam(out cam, out camTr)) return;

            var c = cacheObj as CombustionCache;
            if (c == null)
            {
                c = new CombustionCache();
                cacheObj = c;
            }
            if (!ReferenceEquals(screenFX, c.CachedScreenFx))
            {
                c.CachedScreenFx = screenFX;
                c.ScreenFxTr = screenFX.transform;
            }

            Vector3 camPos = camTr.position;
            Vector3 wantPos = new Vector3(camPos.x, camPos.y, 0f);
            float s = cam.orthographicSize / 5f;
            Vector3 wantScale = new Vector3(s, s, 1f);

            Transform tr = c.ScreenFxTr;
            if (!Vec3Exact(tr.position, wantPos)) tr.position = wantPos;
            if (!Vec3Exact(tr.localScale, wantScale)) tr.localScale = wantScale;
        }

        // ------------------------------------------------------------ 9. TextAutoSetRectSize

        sealed class TextSizeCache
        {
            public TMP_Text LastTmp;
            public RectTransform TextRt;
            public string LastStr;
            public float LastFontSize;
            public FontStyles LastFontStyle;
            public TMP_FontAsset LastFont;
            public bool LastSetWidth;
            public bool LastSetHeight;
            public Vector2 LastOffset;
            public RectTransform LastAnotherTarget;
            public Vector2 LastApplied;
            public Vector2 LastTextRtSize;
            public int StableFrames;
        }

        public static void ResetTextAutoSizeCache(object cacheObj)
        {
            var c = cacheObj as TextSizeCache;
            if (c != null) c.StableFrames = 0;
        }

        public static void HandleTextAutoSizeLateUpdate(TextAutoSetRectSize self, ref object cacheObj)
        {
            TMP_Text txt = self._text;
            if (ReferenceEquals(txt, null) || !(bool)txt) return;

            var c = cacheObj as TextSizeCache;
            if (c == null)
            {
                c = new TextSizeCache();
                cacheObj = c;
            }

            bool sameTmp = ReferenceEquals(txt, c.LastTmp);
            if (!sameTmp)
            {
                c.LastTmp = txt;
                c.TextRt = txt.rectTransform;
                c.StableFrames = 0;
            }

            string curStr = txt.text;
            bool sameStr = ReferenceEquals(curStr, c.LastStr) || string.Equals(curStr, c.LastStr, StringComparison.Ordinal);

            // The skip keeps the measuring (preferredWidth/Height) off steady text; the size itself is compared with the
            // target's CURRENT sizeDelta, since other scripts size the same rects (ControlTipSpacingSet.Update sets its
            // texts to their bare preferred size, DialogueBox, TalkingChoice, SetRectTransformSizeByAnotherOne) and the
            // game's LateUpdate puts its own size back every frame.
            if (c.StableFrames >= 2 &&
                sameTmp &&
                sameStr &&
                !txt.havePropertiesChanged &&
                txt.fontSize == c.LastFontSize &&
                txt.fontStyle == c.LastFontStyle &&
                ReferenceEquals(txt.font, c.LastFont) &&
                self.setWidth == c.LastSetWidth &&
                self.setHeight == c.LastSetHeight &&
                self.offset == c.LastOffset &&
                ReferenceEquals(self.anotherTarget, c.LastAnotherTarget))
            {
                RectTransform target = (!ReferenceEquals(c.LastAnotherTarget, null) && (bool)c.LastAnotherTarget)
                    ? c.LastAnotherTarget : c.TextRt;
                if (((self.setWidth && self.setHeight) || c.TextRt.sizeDelta == c.LastTextRtSize) &&
                    Vec2Exact(target.sizeDelta, c.LastApplied))
                {
                    return;
                }
            }

            float x;
            float y;
            if (curStr == "")
            {
                x = self.setWidth ? 0.01f : c.TextRt.sizeDelta.x;
                y = self.setHeight ? 0.01f : c.TextRt.sizeDelta.y;
            }
            else
            {
                x = self.setWidth ? (txt.preferredWidth + self.offset.x) : c.TextRt.sizeDelta.x;
                y = self.setHeight ? (txt.preferredHeight + self.offset.y) : c.TextRt.sizeDelta.y;
            }

            RectTransform rt = (!ReferenceEquals(self.anotherTarget, null) && (bool)self.anotherTarget) ? self.anotherTarget : c.TextRt;
            Vector2 want = new Vector2(x, y);
            if (rt.sizeDelta != want)
            {
                rt.sizeDelta = want;
            }

            bool matchedPrev = sameTmp && sameStr && want == c.LastApplied &&
                txt.fontSize == c.LastFontSize &&
                txt.fontStyle == c.LastFontStyle &&
                ReferenceEquals(txt.font, c.LastFont) &&
                self.setWidth == c.LastSetWidth &&
                self.setHeight == c.LastSetHeight &&
                self.offset == c.LastOffset &&
                ReferenceEquals(self.anotherTarget, c.LastAnotherTarget);

            c.LastStr = curStr;
            c.LastFontSize = txt.fontSize;
            c.LastFontStyle = txt.fontStyle;
            c.LastFont = txt.font;
            c.LastSetWidth = self.setWidth;
            c.LastSetHeight = self.setHeight;
            c.LastOffset = self.offset;
            c.LastAnotherTarget = self.anotherTarget;
            c.LastApplied = want;
            if (!self.setWidth || !self.setHeight)
            {
                c.LastTextRtSize = c.TextRt.sizeDelta;
            }
            c.StableFrames = matchedPrev ? (c.StableFrames + 1) : 0;
        }

        // ------------------------------------------------------------ 10. Misc (RenderTextureResizeWithScreen, ChangeAllInOneValue, ShootAction)

        sealed class RtResizeCache
        {
            public RenderTexture LastRt;
            public int LastW;
            public int LastH;
            public float LastScale;
            public RenderTextureExtraScale LastExtra;
            public bool LastIgnore;
            public bool HasApplied;
        }

        public static void ResetRtResizeCache(object cacheObj)
        {
            var c = cacheObj as RtResizeCache;
            if (c != null) c.HasApplied = false;
        }

        public static bool ShouldSkipRenderTextureResizeUpdate(
            RenderTextureResizeWithScreen self,
            bool effectiveIgnore,
            ref float cachedRenderScale,
            ref bool hasCachedRenderScale,
            ref object cacheObj)
        {
            int f = FrameClock.Count;
            if (s_RtFrame != f)
            {
                s_RtFrame = f;
                s_ScreenW = Screen.width;
                s_ScreenH = Screen.height;
                s_RenderScale = DataSaver.GetRenderScale();
            }

            if (!effectiveIgnore)
            {
                cachedRenderScale = s_RenderScale;
                hasCachedRenderScale = true;
            }

            var c = cacheObj as RtResizeCache;
            if (c == null)
            {
                c = new RtResizeCache();
                cacheObj = c;
            }

            float scale = effectiveIgnore ? 1f : cachedRenderScale;
            if (c.HasApplied &&
                ReferenceEquals(self.rt, c.LastRt) &&
                s_ScreenW == c.LastW &&
                s_ScreenH == c.LastH &&
                scale == c.LastScale &&
                self.extraScale == c.LastExtra &&
                effectiveIgnore == c.LastIgnore)
            {
                return true;
            }

            c.LastRt = self.rt;
            c.LastW = s_ScreenW;
            c.LastH = s_ScreenH;
            c.LastScale = scale;
            c.LastExtra = self.extraScale;
            c.LastIgnore = effectiveIgnore;
            c.HasApplied = true;
            return false;
        }

        sealed class ChangeAllCache
        {
            public string LastName;
            public int PropId;
            public float LastVal;
            public bool HasVal;
        }

        public static void HandleChangeAllInOneUpdate(
            ChangeAllInOneValue self,
            Material priMat,
            ref object cacheObj)
        {
            var c = cacheObj as ChangeAllCache;
            if (c == null)
            {
                c = new ChangeAllCache();
                cacheObj = c;
            }

            string name = self.valueString;
            if (!ReferenceEquals(name, c.LastName) && !string.Equals(name, c.LastName, StringComparison.Ordinal))
            {
                c.LastName = name;
                c.PropId = Shader.PropertyToID(name);
                c.HasVal = false;
            }

            float val = self.setValue;
            if (c.HasVal && val == c.LastVal) return;

            priMat.SetFloat(c.PropId, val);
            c.LastVal = val;
            c.HasVal = true;
        }

        public static void SetActiveMisc(GameObject go, bool active)
        {
            if (s_Misc && go.activeSelf == active) return;
            go.SetActive(active);
        }

        // GhostCore.LateUpdate(): reads each prototype SpriteRenderer's current color once (instead of 3x
        // get_color for r, g, b + unconditional set_color) and writes only when alpha actually changed.
        public static void HandleGhostCoreLateUpdate(
            GhostCore self,
            ref float mCurrentAlpha,
            float targetAlpha,
            float alphaChangeSpeed,
            SpriteRenderer[] renderers,
            float[] originAlphas)
        {
            float dt = s_HubActive ? s_HubDt : Time.deltaTime;
            float nextAlpha = mCurrentAlpha + (float)(targetAlpha - mCurrentAlpha).CompareTo(0f) * dt * alphaChangeSpeed;
            float minAlpha = self.focusItem.currentFocusCount > 0 ? 0.2f : 0f;
            nextAlpha = Mathf.Clamp(nextAlpha, minAlpha, 1f);
            mCurrentAlpha = nextAlpha;

            if (renderers != null && originAlphas != null)
            {
                int n = renderers.Length;
                for (int i = 0; i < n; i++)
                {
                    SpriteRenderer sr = renderers[i];
                    Color col = sr.color;
                    float wantA = nextAlpha * originAlphas[i];
                    if (col.a != wantA)
                    {
                        col.a = wantA;
                        sr.color = col;
                    }
                }
            }

            bool inv = (double)nextAlpha < 0.2;
            self.invisible = inv;
            self.focusItem.hideRing = inv;
        }
    }
}
