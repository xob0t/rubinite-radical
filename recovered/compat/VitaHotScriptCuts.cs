// PS Vita hot-script IL optimization helpers for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Behaviour is strictly identical to unpatched game scripts (same gameplay, hitboxes, ordering, and rendered frames).
// Portions adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Perf9.cs (SetLocalScaleIfChanged)
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_HOT_SCRIPTS       = 1|0  Master switch (Vita default 1, PC default 0)
//   RUBINITE_HOT_SPRITE_SYNC   = 1|0  SetSpriteByAnotherSpriteRenderer per-instance lookups, writes only on change (default: master)
//   RUBINITE_HOT_SORT_ORDER    = 1|0  SetSortOrderByAnotherSpriteRenderer + SortOrderSetter + LightFlash, writes only on change (default: master)
//   RUBINITE_HOT_INCONTROL     = 1|0  InControl RefreshActionSetPolling + mouse/unknown skip + Pad cache (default: master)
//   RUBINITE_HOT_GAMEPLAYCORE  = 1|0  GamePlayCore pause/SetActive + MenuCore.Instance + PushReciver + PlayerCore hashes (default: master)
//   RUBINITE_HOT_MASK_THROTTLE = 1|0  PlagueRootMaskCameraThrottle O(1) PoisonWaterLifecycle tracking (default: master)
//   RUBINITE_HOT_FMOD          = 1|0  FmodRuntime dirty buses + RuntimeUtils position-only 3D + Fmod_DistancePanObjects cache (default: master)
//   RUBINITE_HOT_PLAGUE_FLIP   = 1|0  PlagueRootBody.SetFlip write-on-change + UpdatePath position hoist (default: master)

using System;
using System.Collections.Generic;
using PugTool.Unity.Singleton;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaHotScriptCuts
    {
        // Public static flags checked directly in Cecil-injected IL BEFORE evaluating helper arguments,
        // keeping PC default builds (all false) completely untouched with zero overhead.
        public static bool s_SpriteSync;
        public static bool s_SortOrder;
        public static bool s_InControl;
        public static bool s_GamePlayCore;
        public static bool s_MaskThrottle;
        public static bool s_Fmod;
        public static bool s_PlagueFlip;

        static bool s_Installed;
        static bool s_IsVita;

        // Per-frame cached state for SortOrderSetter.HubUpdate.
        static int s_SortFrame = -1;
        static bool s_SortCanRun;
        static Transform s_SortPlayerTransform;
        static bool s_SortHasPlayerPos;
        static Vector2 s_SortPlayerPos;

        // Per-frame cached player position for Fmod_DistancePanObjects.Update.
        static int s_FmodPlayerPosFrame = -1;
        static Vector2 s_FmodPlayerPos;

        // Active PoisonWaterLifecycle instance IDs (cleared on scene load).
        static readonly HashSet<int> s_ActivePoisonWater = new HashSet<int>();

        // Pre-hashed Animator parameter IDs for PlayerCore.SetAnimatorDirection.
        static readonly int k_MoveX4D = Animator.StringToHash("MoveX4D");
        static readonly int k_MoveY4D = Animator.StringToHash("MoveY4D");
        static readonly int k_MoveX8D = Animator.StringToHash("MoveX8D");
        static readonly int k_MoveY8D = Animator.StringToHash("MoveY8D");

        static string GetEnv(string rubName, string radName)
        {
            string v = Environment.GetEnvironmentVariable(rubName);
            if (!string.IsNullOrEmpty(v)) return v.Trim();
            v = Environment.GetEnvironmentVariable(radName);
            return string.IsNullOrEmpty(v) ? null : v.Trim();
        }

        static bool ParseBool(string raw, bool fallback)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            string s = raw.ToLowerInvariant();
            if (s == "1" || s == "on" || s == "true" || s == "yes") return true;
            if (s == "0" || s == "off" || s == "false" || s == "no") return false;
            return fallback;
        }

        static bool DetectVita()
        {
            try
            {
                return string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase);
            }
            catch
            {
                return false;
            }
        }

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            s_IsVita = DetectVita();

            bool master = ParseBool(GetEnv("RUBINITE_HOT_SCRIPTS", "RADICAL_GAME_HOT_SCRIPTS"), s_IsVita);
            s_SpriteSync = ParseBool(GetEnv("RUBINITE_HOT_SPRITE_SYNC", "RADICAL_GAME_HOT_SPRITE_SYNC"), master);
            s_SortOrder = ParseBool(GetEnv("RUBINITE_HOT_SORT_ORDER", "RADICAL_GAME_HOT_SORT_ORDER"), master);
            s_InControl = ParseBool(GetEnv("RUBINITE_HOT_INCONTROL", "RADICAL_GAME_HOT_INCONTROL"), master);
            s_GamePlayCore = ParseBool(GetEnv("RUBINITE_HOT_GAMEPLAYCORE", "RADICAL_GAME_HOT_GAMEPLAYCORE"), master);
            s_MaskThrottle = ParseBool(GetEnv("RUBINITE_HOT_MASK_THROTTLE", "RADICAL_GAME_HOT_MASK_THROTTLE"), master);
            s_Fmod = ParseBool(GetEnv("RUBINITE_HOT_FMOD", "RADICAL_GAME_HOT_FMOD"), master);
            s_PlagueFlip = ParseBool(GetEnv("RUBINITE_HOT_PLAGUE_FLIP", "RADICAL_GAME_HOT_PLAGUE_FLIP"), master);

            bool any = s_SpriteSync || s_SortOrder || s_InControl || s_GamePlayCore ||
                       s_MaskThrottle || s_Fmod || s_PlagueFlip;
            if (!any) return;

            SceneManager.sceneLoaded += OnSceneLoaded;

            Debug.Log(
                "RUB_HOT_SCRIPTS target=" + (s_IsVita ? "vita" : "pc") +
                " sprite=" + (s_SpriteSync ? "1" : "0") +
                " sort=" + (s_SortOrder ? "1" : "0") +
                " incontrol=" + (s_InControl ? "1" : "0") +
                " gp=" + (s_GamePlayCore ? "1" : "0") +
                " mask=" + (s_MaskThrottle ? "1" : "0") +
                " fmod=" + (s_Fmod ? "1" : "0") +
                " flip=" + (s_PlagueFlip ? "1" : "0"));
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            s_SortFrame = -1;
            s_SortCanRun = false;
            s_SortPlayerTransform = null;
            s_SortHasPlayerPos = false;
            s_FmodPlayerPosFrame = -1;
            if (s_ActivePoisonWater.Count > 0)
                s_ActivePoisonWater.Clear();
        }

        // ------------------------------------------------------------ 1. SetSpriteByAnotherSpriteRenderer

        // Compares with the synced renderer's and transform's CURRENT values (see SetSortOrderCache below): the game's
        // script re-syncs every frame, so another writer's value never stands for more than a frame there either.
        sealed class SpriteSyncCache
        {
            public Transform SelfTransform;
            public SpriteRenderer CachedTarget;
            public GameObject CachedTargetGo;
            public PlayerCore CachedPlayer;
            public Transform CachedPlayerAnimTransform;
        }

        public static void ResetSpriteSyncCache(object cacheObj)
        {
            // Nothing to reset: only lookups are cached, and they are checked against the live objects on every call.
        }

        public static void HandleSpriteSync(
            SetSpriteByAnotherSpriteRenderer self,
            SpriteRenderer sr,
            Quaternion lockedRotation,
            ref object cacheObj)
        {
            var c = cacheObj as SpriteSyncCache;
            if (c == null)
            {
                c = new SpriteSyncCache();
                c.SelfTransform = self.transform;
                cacheObj = c;
            }

            if (self.isForPlayer && Application.isPlaying)
            {
                GamePlayCore gp = GamePlayCore.Instance;
                if (!gp.disablePlayer)
                {
                    PlayerCore p = gp.player;
                    self.target = p.spriteRenderer;
                    if (!ReferenceEquals(p, c.CachedPlayer) || ReferenceEquals(c.CachedPlayerAnimTransform, null))
                    {
                        c.CachedPlayer = p;
                        c.CachedPlayerAnimTransform = p.animator.transform;
                    }
                    self.parentTransform = c.CachedPlayerAnimTransform;
                }
                else if ((bool)gp.dummyPlayer)
                {
                    self.target = gp.dummyPlayer.spriteRenderer;
                    var dp = gp.dummyPlayer as DummyPlayer;
                    if (!(bool)dp) return;
                    self.parentTransform = dp.animator.transform;
                }
            }

            SpriteRenderer target = self.target;
            if (!target)
            {
                if (sr.sprite != null) sr.sprite = null;
                return;
            }

            if (!ReferenceEquals(target, c.CachedTarget) || ReferenceEquals(c.CachedTargetGo, null))
            {
                c.CachedTarget = target;
                c.CachedTargetGo = target.gameObject;
            }

            if (!c.CachedTargetGo.activeInHierarchy)
            {
                if (sr.sprite != null) sr.sprite = null;
                return;
            }

            Sprite targetSprite = target.sprite;
            if (sr.sprite != targetSprite) sr.sprite = targetSprite;

            bool targetFlipX = target.flipX;
            if (sr.flipX != targetFlipX) sr.flipX = targetFlipX;

            bool targetFlipY = target.flipY;
            if (sr.flipY != targetFlipY) sr.flipY = targetFlipY;

            if (self.rotationFlip && c.SelfTransform.rotation != lockedRotation)
            {
                c.SelfTransform.rotation = lockedRotation;
            }

            if (self.enableMaskInteractionFollow)
            {
                SpriteMaskInteraction targetMask = target.maskInteraction;
                if (sr.maskInteraction != targetMask) sr.maskInteraction = targetMask;
            }

            Transform pt = self.parentTransform;
            if (!self.disableHighOffset && !ReferenceEquals(pt, null) && (bool)pt)
            {
                Vector3 v = new Vector3(0f, (0f - pt.localPosition.y) * 2f, 0f);
                if (c.SelfTransform.localPosition != v) c.SelfTransform.localPosition = v;
            }
        }

        // ------------------------------------------------------------ 2. SortOrderSetter & SetSortOrderByAnotherSpriteRenderer & LightFlash

        // A handler here may skip a write only when the target already holds the value: it compares with the target's
        // CURRENT value, never with what it wrote last. Something else may write the same property between two calls
        // (an Animator with write defaults puts its captured default back every frame for a property only another
        // state animates; other scripts; clips), and the game's script puts it right again every frame. A handler that
        // trusted its own last write would leave the other writer's value standing: the treasure chests' lid
        // (Art/Cover, ordered above the box by SetSortOrderByAnotherSpriteRenderer, its m_SortingOrder animated by the
        // Open/ToOpen clips) sorted behind the open box, and closed chests looked opened.
        sealed class SetSortOrderCache
        {
            public bool CheckedSr;
            public bool HasSr;
            public bool CheckedPsr;
            public bool HasPsr;
        }

        public static void ResetSortOrderCache(object cacheObj)
        {
            // Nothing to reset: the component lookups stay valid, and no written value is cached.
        }

        public static void HandleSetSortOrder(
            SetSortOrderByAnotherSpriteRenderer self,
            ref SpriteRenderer sr,
            ref ParticleSystemRenderer psr,
            ref object cacheObj)
        {
            SpriteRenderer target = self.target;
            if (!target) return;

            var c = cacheObj as SetSortOrderCache;
            if (c == null)
            {
                c = new SetSortOrderCache();
                cacheObj = c;
            }

            if (!c.CheckedSr)
            {
                if (!sr) sr = self.GetComponent<SpriteRenderer>();
                c.HasSr = (bool)sr;
                c.CheckedSr = true;
            }

            if (self.forParticleSystem && !c.CheckedPsr)
            {
                if (!psr)
                {
                    ParticleSystem ps = self.GetComponent<ParticleSystem>();
                    if ((bool)ps) psr = ps.GetComponent<ParticleSystemRenderer>();
                }
                c.HasPsr = (bool)psr;
                c.CheckedPsr = true;
            }

            int order = target.sortingOrder + self.offset;

            if (c.HasSr)
            {
                if ((bool)sr)
                {
                    if (sr.sortingOrder != order) sr.sortingOrder = order;
                }
                else c.HasSr = false;
            }
            if (self.forParticleSystem && c.HasPsr)
            {
                if ((bool)psr)
                {
                    if (psr.sortingOrder != order) psr.sortingOrder = order;
                }
                else c.HasPsr = false;
            }
        }

        sealed class SortSetterCache
        {
            public Transform SelfTransform;
            public bool HasSr;
        }

        static readonly Comparison<Transform> s_PivotCompare = ComparePivots;

        static int ComparePivots(Transform x, Transform y)
        {
            return Vector2.Distance((Vector2)x.position, s_SortPlayerPos)
                .CompareTo(Vector2.Distance((Vector2)y.position, s_SortPlayerPos));
        }

        static void RefreshSortFrame()
        {
            s_SortFrame = FrameClock.Count;
            s_SortHasPlayerPos = false;
            s_SortCanRun = false;
            s_SortPlayerTransform = null;

            ApplicationCore core = SingletonPrefab<ApplicationCore>.Instance;
            if (!(bool)core || core.currentState != Game.Application.ApplicationStateEnum.GamePlay) return;
            GamePlayCore gp = core.GamePlayCore;
            if (!(bool)gp) return;
            PlayerCore player = gp.player;
            if (!(bool)player) return;

            s_SortCanRun = true;
            s_SortPlayerTransform = player.transform;
        }

        public static void HandleSortOrderSetterHubUpdate(
            SortOrderSetter self,
            ref SpriteRenderer sr,
            ref int lastSortingOrder,
            ref Comparison<Transform> pivotComparison,
            ref Vector2 playerPosForSort,
            ref object cacheObj)
        {
            if (self.OnlySetOnStart) return;
            if (s_SortFrame != FrameClock.Count) RefreshSortFrame();
            if (!s_SortCanRun) return;

            var c = cacheObj as SortSetterCache;
            if (c == null)
            {
                c = new SortSetterCache();
                c.SelfTransform = self.transform;
                cacheObj = c;
            }

            if (!c.HasSr)
            {
                if (!sr) sr = self.GetComponent<SpriteRenderer>();
                c.HasSr = (bool)sr;
                if (!c.HasSr) return;
            }

            List<Transform> pivots = self.anotherPivots;
            int num;
            if (pivots != null && pivots.Count > 0)
            {
                if (pivots.Count > 1)
                {
                    if (!s_SortHasPlayerPos)
                    {
                        s_SortPlayerPos = s_SortPlayerTransform.position;
                        s_SortHasPlayerPos = true;
                    }
                    playerPosForSort = s_SortPlayerPos;
                    if (Vector2.Distance((Vector2)c.SelfTransform.position, playerPosForSort) < 10f)
                    {
                        if (pivotComparison == null)
                        {
                            pivotComparison = s_PivotCompare;
                        }
                        pivots.Sort(pivotComparison);
                    }
                }
                num = (int)(pivots[0].position.y * -100f) + self.offset;
            }
            else
            {
                num = (int)(c.SelfTransform.position.y * -100f) + self.offset;
            }

            if (num != lastSortingOrder)
            {
                sr.sortingOrder = num;
                lastSortingOrder = num;
            }
        }

        public static void HandleLightFlashHubUpdate(
            LightFlash self,
            SpriteRenderer lightRenderer,
            bool started,
            ref float delayTimer,
            ref float timer,
            float originAlpha,
            float curveEndTime,
            ref float currentAlphaScale)
        {
            if (!started) return;
            float dt = Time.deltaTime;
            if (delayTimer < self.delay)
            {
                delayTimer += dt;
                return;
            }
            currentAlphaScale = self.curve.Evaluate(timer);
            if (!self.IsUsprite)
            {
                Color col = lightRenderer.color;
                float a = originAlpha * currentAlphaScale;
                if ((bool)self.intensity) a *= self.intensity.GetValue();
                col.a = a;
                lightRenderer.color = col;
            }
            timer += dt;
            if (timer > curveEndTime) timer = 0f;
        }

        // ------------------------------------------------------------ 3. InControl

        public static bool SkipMouseProvider()
        {
            return s_InControl && Pad.NoKeyboard();
        }

        public static bool SkipUnknownDeviceCheck()
        {
            return s_InControl && Pad.NativeDevice();
        }

        // ------------------------------------------------------------ 4. GamePlayCore / MenuCore / PushReciver / PlayerCore

        public static void SetActiveFast(GameObject go, bool active)
        {
            if (s_GamePlayCore)
            {
                if (go.activeSelf != active) go.SetActive(active);
                return;
            }
            go.SetActive(active);
        }

        public static MenuCore GetMenuCore()
        {
            ApplicationCore core = SingletonPrefab<ApplicationCore>.Instance;
            return (bool)core ? core.menuCore : null;
        }

        public static bool ShouldPauseForMenu(MissionFailedMenu failedBoss, MissionFailedMenu failedNormal)
        {
            MenuCore mc = GetMenuCore();
            MenuBase cur = mc.currentMenu;
            CollectMenu cm = mc.collectMenu;
            if (cur == mc.option ||
                cur == cm.statesMenu ||
                cur == cm.skillTreeMenu ||
                cur == cm.talismanCollectMenu ||
                cur == cm.ItemCollectMenu ||
                cur == cm.informationMenu)
                return true;
            if ((bool)(cur as WarningWindow)) return true;
            if (cur == failedBoss || cur == failedNormal) return true;
            if (ReferenceEquals(cur, null)) return false;
            return (bool)(cur as SimpleTipsMenu) ||
                   (bool)(cur as BugReportUI) ||
                   (bool)(cur as GameSettingPaper) ||
                   (bool)(cur as AudioSettingPaper) ||
                   (bool)(cur as GraphSettingPaper) ||
                   (bool)(cur as ControlSetting);
        }

        public static void PushReciverProcess(PushReciver self)
        {
            GamePlayCore gp = GamePlayCore.Instance;
            List<Pusher> list = gp.pusherList;
            int count = list.Count;
            Vector2 total = Vector2.zero;
            if (count > 0)
            {
                Vector3 pos = self.center.position;
                List<Pusher> ignores = self.ignores;
                bool hasIgnores = ignores != null && ignores.Count > 0;
                for (int i = 0; i < count; i++)
                {
                    Pusher p = list[i];
                    if (!hasIgnores || !ignores.Contains(p))
                        total += p.GetPushVelocity(pos);
                }
            }
            self.rigidbody.SetPushVelocity(total);
        }

        public static void SetPlayerAnimatorDirection(PlayerCore player)
        {
            Animator anim = player.animator;
            Vector2 d4 = player.Get4Direction();
            Vector2 d8 = player.Get8Direction();
            anim.SetFloat(k_MoveX4D, d4.x);
            anim.SetFloat(k_MoveY4D, d4.y);
            anim.SetFloat(k_MoveX8D, d8.x);
            anim.SetFloat(k_MoveY8D, d8.y);
        }

        // ------------------------------------------------------------ 5. PlagueRootMaskCameraThrottle (O(1) PoisonWaterLifecycle)

        public static void OnPoisonWaterEnable(MonoBehaviour self)
        {
            if (self != null) s_ActivePoisonWater.Add(self.GetInstanceID());
        }

        public static void OnPoisonWaterDisable(MonoBehaviour self)
        {
            if (self != null) s_ActivePoisonWater.Remove(self.GetInstanceID());
        }

        public static bool MaskThrottleHasContent(
            Transform contentRoot,
            string prefix,
            ref int cachedChildCount,
            List<GameObject> contentObjects,
            ref bool allTracked)
        {
            if (contentRoot == null || string.IsNullOrEmpty(prefix)) return true;
            int childCount = contentRoot.childCount;
            if (childCount != cachedChildCount)
            {
                cachedChildCount = childCount;
                contentObjects.Clear();
                bool tracked = true;
                for (int i = 0; i < childCount; i++)
                {
                    GameObject go = contentRoot.GetChild(i).gameObject;
                    if (go.name.StartsWith(prefix, StringComparison.Ordinal))
                    {
                        contentObjects.Add(go);
                        if (tracked)
                        {
                            PoisonWaterLifecycle pwl = go.GetComponent<PoisonWaterLifecycle>();
                            if (pwl == null)
                            {
                                tracked = false;
                            }
                            else if (go.activeSelf)
                            {
                                s_ActivePoisonWater.Add(pwl.GetInstanceID());
                            }
                        }
                    }
                }
                allTracked = tracked && contentObjects.Count > 0;
            }
            if (allTracked)
            {
                return s_ActivePoisonWater.Count > 0;
            }
            for (int i = 0; i < contentObjects.Count; i++)
            {
                GameObject go = contentObjects[i];
                if (go != null && go.activeSelf) return true;
            }
            return false;
        }

        // ------------------------------------------------------------ 7. Fmod_DistancePanObjects

        sealed class FmodPanCache
        {
            public Transform SelfTransform;
            public IntPtr LastHandle;
            public Vector2 LastSelfPos;
            public Vector2 LastPlayerPos;
            public bool HasCached;
        }

        public static Vector2 GetCachedPlayerPos()
        {
            int f = FrameClock.Count;
            if (s_FmodPlayerPosFrame != f)
            {
                s_FmodPlayerPosFrame = f;
                s_FmodPlayerPos = GamePlayCore.Instance.player.transform.position;
            }
            return s_FmodPlayerPos;
        }

        public static Vector2 GetCachedSelfPos(Component self, ref object cacheObj)
        {
            var c = cacheObj as FmodPanCache;
            if (c == null)
            {
                c = new FmodPanCache();
                c.SelfTransform = self.transform;
                cacheObj = c;
            }
            return c.SelfTransform.position;
        }

        // Returns true if Fmod_DistancePanObjects.Update() can return immediately with identical effect:
        //   - Emitter has no valid EventInstance handle AND !emitterIsActive (SetParameter is a guaranteed no-op)
        //   - Same valid handle, !forceNextUpdate, and neither self position nor player position changed.
        public static bool ShouldSkipFmodPan(
            Component self,
            IntPtr handle,
            bool emitterIsActive,
            ref bool forceNextUpdate,
            ref IntPtr sentInstanceHandle,
            ref float sentAxisCount,
            ref float sentFarNear,
            ref object cacheObj,
            out Vector2 selfPos,
            out Vector2 playerPos)
        {
            bool forced = forceNextUpdate;
            forceNextUpdate = false;
            if (handle == IntPtr.Zero && !emitterIsActive)
            {
                if (sentInstanceHandle != IntPtr.Zero)
                {
                    sentInstanceHandle = IntPtr.Zero;
                    sentAxisCount = float.NaN;
                    sentFarNear = float.NaN;
                }
                selfPos = Vector2.zero;
                playerPos = Vector2.zero;
                var c0 = cacheObj as FmodPanCache;
                if (c0 != null) c0.HasCached = false;
                return true;
            }

            var c = cacheObj as FmodPanCache;
            if (c == null)
            {
                c = new FmodPanCache();
                c.SelfTransform = self.transform;
                cacheObj = c;
            }

            selfPos = c.SelfTransform.position;
            playerPos = GetCachedPlayerPos();

            if (!forced && handle != IntPtr.Zero && c.HasCached &&
                c.LastHandle == handle &&
                c.LastSelfPos == selfPos &&
                c.LastPlayerPos == playerPos)
            {
                return true;
            }

            c.LastHandle = handle;
            c.LastSelfPos = selfPos;
            c.LastPlayerPos = playerPos;
            c.HasCached = (handle != IntPtr.Zero);
            return false;
        }

        // ------------------------------------------------------------ 7. PlagueRoot (FlipOnlyOnChange, UpdatePath)

        public static void SetLocalScaleIfChanged(Transform t, Vector3 value)
        {
            if (s_PlagueFlip && t != null && t.localScale == value) return;
            t.localScale = value;
        }

        public static void PlagueUpdatePath(PlagueRootBodyManager mgr, ref Vector2 lastPos)
        {
            Vector3 headPos = mgr.bodies[0].transform.position;
            Vector2 headPos2 = headPos;
            if (Vector2.Distance(headPos2, lastPos) > 0.08f)
            {
                mgr.pathPositions.AddFirst(headPos);
                lastPos = headPos2;
            }
        }
    }
}
