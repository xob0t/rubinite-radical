// PS Vita hot-script IL optimization helpers for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Behaviour is strictly identical to unpatched game scripts (same gameplay, hitboxes, ordering, and rendered frames).
// Portions adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Perf9.cs (SetLocalScaleIfChanged)
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_HOT_SCRIPTS       = 1|0  Master switch (Vita default 1, PC default 0)
//   RUBINITE_HOT_SPRITE_SYNC   = 1|0  SetSpriteByAnotherSpriteRenderer per-instance lookups, writes only on change (default: master)
//   RUBINITE_HOT_SORT_ORDER    = 1|0  SetSortOrderByAnotherSpriteRenderer + SortOrderSetter, writes only on change (default: master)
//   RUBINITE_HOT_INCONTROL     = 1|0  InControl RefreshActionSetPolling + mouse/unknown skip + Pad cache (default: master)
//   RUBINITE_HOT_GAMEPLAYCORE  = 1|0  GamePlayCore pause/SetActive + MenuCore.Instance + PushReciver + PlayerCore hashes (default: master)
//   RUBINITE_HOT_MASK_THROTTLE = 1|0  PlagueRootMaskCameraThrottle O(1) PoisonWaterLifecycle tracking (default: master)
//   RUBINITE_HOT_FMOD          = 1|0  FmodRuntime dirty buses + RuntimeUtils position-only 3D + Fmod_DistancePanObjects cache (default: master)
//   RUBINITE_HOT_PLAGUE_FLIP   = 1|0  PlagueRootBody.SetFlip write-on-change + UpdatePath position hoist (default: master)
//   RUBINITE_HOT_MIRROR        = 1|0  Mirror off-camera/out-of-range LateUpdate fast path + lazy downscaled RenderCameraToSprite + hashed Animator IDs (default: master)
//   RUBINITE_HOT_MAT_PROP      = 1|0  MaterialPropertyAnimator write-on-change + idle MaterialPropertyBlock clear/batching (default: master)
//   RUBINITE_MIRROR_SIZE       = 64..500  Mirror reflection capture resolution on Vita (default: 192)

using System;
using System.Collections.Generic;
using PugTool.Unity.Singleton;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static partial class VitaHotScriptCuts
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
        public static bool s_Mirror;
        public static bool s_MaterialPropAnim;

        static bool s_Installed;
        static bool s_IsVita;
        static int s_MirrorSize = VitaMirrorRules.DefaultVitaSize;
        static bool s_MirrorLog;

        // Per-frame cached camera frustum, player state, and capture budget for Mirror cuts.
        static int s_MirrorCamFrame = -1;
        static bool s_MirrorHasCam;
        static float s_MirrorCamX;
        static float s_MirrorCamY;
        static float s_MirrorCamHalfW;
        static float s_MirrorCamHalfH;
        static int s_MirrorCapturesThisFrame;
        static bool s_MirrorHasPlayer;
        static PlayerCore s_MirrorPlayer;
        static Vector3 s_MirrorPlayerPos;
        static bool s_MirrorPlayerActive;
        static bool s_MirrorHasPlayerAnim;
        static Vector2 s_MirrorPlayerDir;
        static PlayerAnimationType s_MirrorPlayerAnim;
        static float s_MirrorPlayerMoveSpeed;
        static float s_MirrorPlayerScaleX;
        static int s_MirrorLogLastFrame = -1;
        static int s_MirrorLogActiveTicks;
        static int s_MirrorLogCulledTicks;
        static int s_MirrorLogCaptures;

        // Per-frame cached state for SortOrderSetter.HubUpdate + static-target follower epoch/stagger.
        static int s_SortFrame = -1;
        static bool s_SortCanRun;
        static Transform s_SortPlayerTransform;
        static bool s_SortHasPlayerPos;
        static Vector2 s_SortPlayerPos;
        static int s_StaticSortEpoch;
        static int s_NextSortStagger;

        // Per-frame cached player position for Fmod_DistancePanObjects.Update and ProjectileCore.Update.
        static int s_FmodPlayerPosFrame = -1;
        static Vector2 s_FmodPlayerPos;

        // Per-frame cached Time.deltaTime and Time.fixedDeltaTime (shared across PlagueRoot / PoisonWater cuts).
        static int s_DeltaTimeFrame = -1;
        static float s_DeltaTime;
        static int s_FixedDeltaTimeFrame = -1;
        static float s_FixedDeltaTime;

        // Active PoisonWaterLifecycle instance IDs (cleared on scene load).
        static readonly HashSet<int> s_ActivePoisonWater = new HashSet<int>();

        // Pre-hashed Animator parameter IDs for PlayerCore, Mirror, and PlagueRootBody.
        static readonly int k_MoveX4D = Animator.StringToHash("MoveX4D");
        static readonly int k_MoveY4D = Animator.StringToHash("MoveY4D");
        static readonly int k_MoveX8D = Animator.StringToHash("MoveX8D");
        static readonly int k_MoveY8D = Animator.StringToHash("MoveY8D");
        static readonly int k_MoveSpeed = Animator.StringToHash("MoveSpeed");
        static readonly int k_MoveX = Animator.StringToHash("MoveX");
        static readonly int k_MoveY = Animator.StringToHash("MoveY");
        static readonly int k_GlitchAmountId = Shader.PropertyToID("_GlitchAmount");
        static readonly int k_GlitchSizeId = Shader.PropertyToID("_GlitchSize");

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            s_IsVita = VitaEnv.IsVita();

            bool master = VitaEnv.GetBool("RUBINITE_HOT_SCRIPTS", "RADICAL_GAME_HOT_SCRIPTS", s_IsVita);
            s_SpriteSync = VitaEnv.GetBool("RUBINITE_HOT_SPRITE_SYNC", "RADICAL_GAME_HOT_SPRITE_SYNC", master);
            s_SortOrder = VitaEnv.GetBool("RUBINITE_HOT_SORT_ORDER", "RADICAL_GAME_HOT_SORT_ORDER", master);
            s_InControl = VitaEnv.GetBool("RUBINITE_HOT_INCONTROL", "RADICAL_GAME_HOT_INCONTROL", master);
            s_GamePlayCore = VitaEnv.GetBool("RUBINITE_HOT_GAMEPLAYCORE", "RADICAL_GAME_HOT_GAMEPLAYCORE", master);
            s_MaskThrottle = VitaEnv.GetBool("RUBINITE_HOT_MASK_THROTTLE", "RADICAL_GAME_HOT_MASK_THROTTLE", master);
            s_Fmod = VitaEnv.GetBool("RUBINITE_HOT_FMOD", "RADICAL_GAME_HOT_FMOD", master);
            s_PlagueFlip = VitaEnv.GetBool("RUBINITE_HOT_PLAGUE_FLIP", "RADICAL_GAME_HOT_PLAGUE_FLIP", master);
            s_Mirror = VitaEnv.GetBool("RUBINITE_HOT_MIRROR", "RADICAL_GAME_HOT_MIRROR", master);
            s_MaterialPropAnim = VitaEnv.GetBool("RUBINITE_HOT_MAT_PROP", "RADICAL_GAME_HOT_MAT_PROP", master);
            s_MirrorSize = VitaMirrorRules.ResolveMirrorSize(
                s_IsVita || s_Mirror, VitaEnv.Get("RUBINITE_MIRROR_SIZE", "RADICAL_GAME_MIRROR_SIZE"));
            s_MirrorLog = VitaEnv.GetBool("RUBINITE_MIRROR_LOG", "RADICAL_GAME_MIRROR_LOG", false);

            bool any = s_SpriteSync || s_SortOrder || s_InControl || s_GamePlayCore ||
                       s_MaskThrottle || s_Fmod || s_PlagueFlip || s_Mirror || s_MaterialPropAnim;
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
                " flip=" + (s_PlagueFlip ? "1" : "0") +
                " mirror=" + (s_Mirror ? s_MirrorSize.ToString() : "0") +
                " matprop=" + (s_MaterialPropAnim ? "1" : "0"));
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return;
            s_SortFrame = -1;
            s_SortCanRun = false;
            s_SortPlayerTransform = null;
            s_SortHasPlayerPos = false;
            s_StaticSortEpoch++;
            s_FmodPlayerPosFrame = -1;
            s_DeltaTimeFrame = -1;
            s_FixedDeltaTimeFrame = -1;
            s_MirrorCamFrame = -1;
            s_MirrorHasCam = false;
            s_MirrorHasPlayer = false;
            s_MirrorPlayer = null;
            s_MirrorHasPlayerAnim = false;
            s_MirrorCapturesThisFrame = 0;
            s_MirrorLogLastFrame = -1;
            s_MirrorLogActiveTicks = 0;
            s_MirrorLogCulledTicks = 0;
            s_MirrorLogCaptures = 0;
            if (mode == LoadSceneMode.Single)
            {
                if (s_ActivePoisonWater.Count > 0)
                    s_ActivePoisonWater.Clear();
                ClearIdleGlitchClones();
            }
            PruneMpaRegistry();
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
            public SpriteRenderer LastTarget;
            public int LastOffset;
            public bool TargetStaticChecked;
            public bool CanSettle;
            public bool Settled;
            public int SettleOrder;
            public int SettleFrame;
            public int StableFrames;
            public int SettledEpoch;
            public int StaggerSlot;
        }

        public static void ResetSortOrderCache(object cacheObj)
        {
            var c = cacheObj as SetSortOrderCache;
            if (c == null) return;
            c.TargetStaticChecked = false;
            c.CanSettle = false;
            c.Settled = false;
            c.SettleFrame = -1;
            c.StableFrames = 0;
        }

        public static void NotifySortOrderSetterEnabled(SortOrderSetter self)
        {
            s_StaticSortEpoch++;
        }

        static bool IsStaticSortTarget(SetSortOrderByAnotherSpriteRenderer self, SpriteRenderer target)
        {
            SortOrderSetter targetSetter = target.GetComponent<SortOrderSetter>();
            if (targetSetter == null || !targetSetter.OnlySetOnStart) return false;
            if (target.GetComponent<SetSortOrderByAnotherSpriteRenderer>() != null) return false;
            if (target.GetComponent<SortOrderSetterByLineSegment>() != null) return false;
            SortOrderSetter selfSetter = self.GetComponent<SortOrderSetter>();
            if (selfSetter != null && !selfSetter.OnlySetOnStart) return false;
            if (self.GetComponent<SortOrderSetterByLineSegment>() != null) return false;
            return true;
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
                c.SettleFrame = -1;
                c.StaggerSlot = s_NextSortStagger++;
                cacheObj = c;
            }
            else if (c.Settled && ReferenceEquals(target, c.LastTarget) && self.offset == c.LastOffset)
            {
                if (!VitaMirrorRules.ShouldPollStaticSortThisFrame(
                        true, FrameClock.Count, c.StaggerSlot, s_StaticSortEpoch, c.SettledEpoch))
                {
                    return;
                }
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

            if (!ReferenceEquals(target, c.LastTarget) || self.offset != c.LastOffset)
            {
                c.LastTarget = target;
                c.LastOffset = self.offset;
                c.TargetStaticChecked = false;
                c.CanSettle = false;
                c.Settled = false;
                c.SettleFrame = -1;
                c.StableFrames = 0;
            }

            int order = target.sortingOrder + self.offset;
            bool wrote = false;

            if (c.HasSr)
            {
                if ((bool)sr)
                {
                    if (sr.sortingOrder != order)
                    {
                        sr.sortingOrder = order;
                        wrote = true;
                    }
                }
                else c.HasSr = false;
            }
            if (self.forParticleSystem && c.HasPsr)
            {
                if ((bool)psr)
                {
                    if (psr.sortingOrder != order)
                    {
                        psr.sortingOrder = order;
                        wrote = true;
                    }
                }
                else c.HasPsr = false;
            }

            if (!self.OnlySetOnStart)
            {
                if (!c.TargetStaticChecked)
                {
                    c.TargetStaticChecked = true;
                    c.CanSettle = IsStaticSortTarget(self, target);
                }
                if (c.CanSettle)
                {
                    c.CanSettle = VitaMirrorRules.UpdateStaticSortState(
                        true,
                        wrote,
                        order,
                        FrameClock.Count,
                        s_StaticSortEpoch,
                        ref c.Settled,
                        ref c.SettleOrder,
                        ref c.SettleFrame,
                        ref c.StableFrames,
                        ref c.SettledEpoch);
                }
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

        public static float GetFrameDeltaTime()
        {
            int f = FrameClock.Count;
            if (s_DeltaTimeFrame != f)
            {
                s_DeltaTimeFrame = f;
                s_DeltaTime = Time.deltaTime;
            }
            return s_DeltaTime;
        }

        static float GetFixedDeltaTime()
        {
            int f = FrameClock.Count;
            if (s_FixedDeltaTimeFrame != f)
            {
                s_FixedDeltaTimeFrame = f;
                s_FixedDeltaTime = Time.fixedDeltaTime;
            }
            return s_FixedDeltaTime;
        }

        sealed class PoisonWaterCache
        {
            public Transform SelfTransform;
            public AnimationCurve ScaleCurve;
            public Keyframe[] ScaleKeys;
            public int ScalePreWrap;
            public int ScalePostWrap;
            public AnimationCurve AlphaCurve;
            public Keyframe[] AlphaKeys;
            public int AlphaPreWrap;
            public int AlphaPostWrap;
        }

        static void SetActiveIfChangedLive(GameObject go, bool active)
        {
            if (go != null && go.activeSelf != active)
                go.SetActive(active);
        }

        // Managed curve evaluation + cached Transform + live current-value comparisons (port#153 compliant)
        // for PoisonWaterLifecycle.Update(). Cuts 2x native AnimationCurve.Evaluate + Time.deltaTime +
        // get_transform + redundant set_localScale/set_color writes during the puddle's flat plateau.
        public static void HandlePoisonWaterUpdate(
            PoisonWaterLifecycle self,
            SpriteRenderer mask,
            GameObject poisonTrigger,
            GameObject particle,
            AnimationCurve scaleCurve,
            AnimationCurve maskAlphaCurve,
            float triggerOnTime,
            float triggerOffTime,
            float particleOnTime,
            float particleOffTime,
            float clipLength,
            ref float timer,
            ref bool finished,
            ref object cacheObj)
        {
            if (finished) return;
            timer += GetFrameDeltaTime();
            if (timer >= clipLength)
            {
                timer = clipLength;
                finished = true;
            }
            float t = timer;

            var c = cacheObj as PoisonWaterCache;
            if (c == null)
            {
                c = new PoisonWaterCache { SelfTransform = self.transform };
                cacheObj = c;
            }
            else if ((object)c.SelfTransform == null)
            {
                c.SelfTransform = self.transform;
            }

            if (!ReferenceEquals(scaleCurve, c.ScaleCurve))
            {
                c.ScaleCurve = scaleCurve;
                if (scaleCurve != null)
                {
                    c.ScaleKeys = scaleCurve.keys;
                    c.ScalePreWrap = (int)scaleCurve.preWrapMode;
                    c.ScalePostWrap = (int)scaleCurve.postWrapMode;
                }
                else
                {
                    c.ScaleKeys = null;
                }
            }
            if (!ReferenceEquals(maskAlphaCurve, c.AlphaCurve))
            {
                c.AlphaCurve = maskAlphaCurve;
                if (maskAlphaCurve != null)
                {
                    c.AlphaKeys = maskAlphaCurve.keys;
                    c.AlphaPreWrap = (int)maskAlphaCurve.preWrapMode;
                    c.AlphaPostWrap = (int)maskAlphaCurve.postWrapMode;
                }
                else
                {
                    c.AlphaKeys = null;
                }
            }

            float s = VitaBossScriptCuts.EvaluateCurveManaged(c.ScaleKeys, c.ScalePreWrap, c.ScalePostWrap, t);
            Vector3 wantScale = new Vector3(s, s, s);
            if (c.SelfTransform.localScale != wantScale)
                c.SelfTransform.localScale = wantScale;

            if (mask != null)
            {
                float a = VitaBossScriptCuts.EvaluateCurveManaged(c.AlphaKeys, c.AlphaPreWrap, c.AlphaPostWrap, t);
                Color col = mask.color;
                if (col.a != a)
                {
                    col.a = a;
                    mask.color = col;
                }
            }

            SetActiveIfChangedLive(poisonTrigger, t >= triggerOnTime && t < triggerOffTime);
            SetActiveIfChangedLive(particle, t >= particleOnTime && t < particleOffTime);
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

        // Fast pre-check before touching StudioEventEmitter.EventInstance or Transform.position:
        // after the initial forced update, updates stereo pan/distance at staggered 30 Hz.
        public static bool ShouldSkipFmodPanStagger(bool forceNextUpdate, int stagger, object cacheObj)
        {
            var c = cacheObj as FmodPanCache;
            return c != null && ShouldSkipFmodPanFrame(forceNextUpdate, c.HasCached, FrameClock.Count, stagger);
        }

        // Returns true if Fmod_DistancePanObjects.Update() can return immediately with equivalent effect:
        //   - Emitter has no valid EventInstance handle AND !emitterIsActive (SetParameter is a guaranteed no-op)
        //   - Same valid handle, !forceNextUpdate, and neither self nor player moved by >= 0.05 world units.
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

            if (ShouldSkipFmodPanMove(
                    forced,
                    c.HasCached,
                    handle != IntPtr.Zero && c.LastHandle == handle,
                    selfPos.x - c.LastSelfPos.x,
                    selfPos.y - c.LastSelfPos.y,
                    playerPos.x - c.LastPlayerPos.x,
                    playerPos.y - c.LastPlayerPos.y))
            {
                return true;
            }

            c.LastHandle = handle;
            c.LastSelfPos = selfPos;
            c.LastPlayerPos = playerPos;
            c.HasCached = (handle != IntPtr.Zero);
            return false;
        }

        // ------------------------------------------------------------ 7. PlagueRoot, MoveOnWaterFX, ProjectileCore

        public static void SetLocalScaleIfChanged(Transform t, Vector3 value)
        {
            if (s_PlagueFlip && t != null && t.localScale == value) return;
            t.localScale = value;
        }

        sealed class PlagueManagerCache
        {
            public PlagueRootBody HeadBody;
            public Transform HeadTransform;
        }

        public static void PlagueUpdatePath(PlagueRootBodyManager mgr, ref Vector2 lastPos, ref object cacheObj)
        {
            PlagueRootBody head = mgr.bodies[0];
            var c = cacheObj as PlagueManagerCache;
            if (c == null)
            {
                c = new PlagueManagerCache { HeadBody = head, HeadTransform = head.transform };
                cacheObj = c;
            }
            else if (!ReferenceEquals(c.HeadBody, head) || (object)c.HeadTransform == null)
            {
                c.HeadBody = head;
                c.HeadTransform = head.transform;
            }
            Vector3 headPos = c.HeadTransform.position;
            float dx = headPos.x - lastPos.x;
            float dy = headPos.y - lastPos.y;
            if (dx * dx + dy * dy > PlaguePathStepThresholdSqr)
            {
                mgr.pathPositions.AddFirst(headPos);
                lastPos = new Vector2(headPos.x, headPos.y);
            }
        }

        // Single-pass walk of CircularBuffer<Vector3> pathPositions across all worm segments:
        // carries prev -> next across iterations instead of indexing pathPositions[i] and [i+1] 4x per segment.
        public static void HandlePlagueUpdateBodies(PlagueRootBodyManager mgr)
        {
            List<PlagueRootBody> bodies = mgr.bodies;
            int bodyCount = bodies.Count;
            if (bodyCount <= 0) return;

            bodies[0].SetMovePoint(mgr.targetPoint);
            if (bodyCount == 1) return;

            CircularBuffer<Vector3> path = mgr.pathPositions;
            int pathCount = path.Count;
            if (pathCount <= 0) return;
            int lastPathIdx = pathCount - 1;

            float totalSpacing = 0f;
            int searchIndex = 0;
            float searchDist = 0f;
            Vector2 prev = path[0];
            Vector2 next = lastPathIdx > 0 ? (Vector2)path[1] : prev;
            float segLen = lastPathIdx > 0 ? Vector2.Distance(prev, next) : 0f;

            for (int i = 1; i < bodyCount; i++)
            {
                PlagueRootBody body = bodies[i];
                totalSpacing += body.currentBodySpacing * (i == 1 ? 0.5f : 1f);

                Vector2 point;
                if (searchIndex >= lastPathIdx)
                {
                    point = prev;
                }
                else
                {
                    while (true)
                    {
                        if (searchDist + segLen > totalSpacing)
                        {
                            float t = (totalSpacing - searchDist) / segLen;
                            point = Vector2.Lerp(prev, next, t);
                            break;
                        }
                        searchDist += segLen;
                        searchIndex++;
                        prev = next;
                        if (searchIndex >= lastPathIdx)
                        {
                            point = prev;
                            break;
                        }
                        next = path[searchIndex + 1];
                        segLen = Vector2.Distance(prev, next);
                    }
                }
                body.SetMovePoint(point);
            }
        }

        sealed class PlagueBodyCache
        {
            public Transform SelfTransform;
            public Transform CenterTransform;
            public bool CenterIsSelf;
            public Animator LastAnimator;
            public Transform AnimatorTransform;
            public SpriteRenderer LastDefaultShadow;
            public GameObject DefaultShadowGo;
        }

        static PlagueBodyCache GetPlagueBodyCache(PlagueRootBody self, ref object cacheObj)
        {
            var c = cacheObj as PlagueBodyCache;
            if (c == null)
            {
                Transform selfTr = self.transform;
                Transform centerTr = self.center;
                c = new PlagueBodyCache
                {
                    SelfTransform = selfTr,
                    CenterTransform = centerTr,
                    CenterIsSelf = ReferenceEquals(centerTr, selfTr),
                };
                cacheObj = c;
            }
            else
            {
                if ((object)c.SelfTransform == null) c.SelfTransform = self.transform;
                Transform centerTr = self.center;
                if (!ReferenceEquals(c.CenterTransform, centerTr))
                {
                    c.CenterTransform = centerTr;
                    c.CenterIsSelf = ReferenceEquals(centerTr, c.SelfTransform);
                }
            }
            return c;
        }

        static void SetPlagueBodyFlipCached(PlagueRootBody self, PlagueBodyCache c, float x)
        {
            int sign = ComputePlagueFlipSign(x);
            if (sign == 0) return;
            Animator anim = self.animator;
            if (!ReferenceEquals(anim, c.LastAnimator) || (object)c.AnimatorTransform == null)
            {
                c.LastAnimator = anim;
                c.AnimatorTransform = anim != null ? anim.transform : null;
            }
            Transform at = c.AnimatorTransform;
            if (at == null) return;
            Vector3 target = sign > 0 ? new Vector3(1f, 1f, 1f) : new Vector3(-1f, 1f, 1f);
            if (at.localScale != target)
                at.localScale = target;
        }

        static void WakePlagueBodyAnimator(PlagueRootBody self, ref int animatorWakeFrame)
        {
            animatorWakeFrame = FrameClock.Count;
            Animator anim = self.animator;
            if (anim != null && !anim.enabled)
                anim.enabled = true;
        }

        public static void HandlePlagueBodyFixedUpdate(
            PlagueRootBody self,
            bool isMoveing,
            Vector3 movePoint,
            ref object cacheObj)
        {
            if (!isMoveing) return;
            float moveSpeed = self.bodyManager.moveSpeed;
            if (moveSpeed == 0f || self.bodyType == PlagueRootBody.BodyType.Head) return;

            PlagueBodyCache c = GetPlagueBodyCache(self, ref cacheObj);
            Rigidbody2D rb = self.rigidbody;
            Vector2 pos = rb.position;
            if (!c.CenterIsSelf && c.CenterTransform != null)
            {
                Vector2 cp = c.CenterTransform.position;
                Vector2 sp = c.SelfTransform.position;
                pos += (cp - sp);
            }

            Vector2 diff = new Vector2(movePoint.x - pos.x, movePoint.y - pos.y);
            float sqr = diff.x * diff.x + diff.y * diff.y;
            if (sqr > PlagueBodyStopThresholdSqr)
            {
                float dist = Mathf.Sqrt(sqr);
                float speed = Mathf.Min(dist * moveSpeed * 2.2f, dist / GetFixedDeltaTime());
                float inv = speed / dist;
                rb.linearVelocity = new Vector2(diff.x * inv, diff.y * inv);
            }
            else
            {
                rb.linearVelocity = Vector2.zero;
            }
        }

        public static void HandlePlagueBodySetAnimatorDirection(
            PlagueRootBody self,
            Vector2 direction,
            bool distanceCheck,
            ref int animatorWakeFrame,
            ref Vector3 lastPos,
            ref Vector2 lastAnimatorDirection,
            ref object cacheObj)
        {
            PlagueBodyCache c = GetPlagueBodyCache(self, ref cacheObj);
            Vector3 curPos = c.SelfTransform.position;
            if (distanceCheck)
            {
                float dx = curPos.x - lastPos.x;
                float dy = curPos.y - lastPos.y;
                if (dx * dx + dy * dy < PlagueAnimDirThresholdSqr)
                    return;

                Vector3 delta = curPos - lastPos;
                Vector2 dir = delta.normalized;
                WakePlagueBodyAnimator(self, ref animatorWakeFrame);
                Animator anim = self.animator;
                anim.SetFloat(k_MoveX, dir.x);
                anim.SetFloat(k_MoveY, dir.y);
                lastAnimatorDirection = dir;
                SetPlagueBodyFlipCached(self, c, dir.x);
            }
            else
            {
                if (direction != lastAnimatorDirection)
                {
                    WakePlagueBodyAnimator(self, ref animatorWakeFrame);
                    Animator anim = self.animator;
                    anim.SetFloat(k_MoveX, direction.x);
                    anim.SetFloat(k_MoveY, direction.y);
                    lastAnimatorDirection = direction;
                }
                SetPlagueBodyFlipCached(self, c, direction.x);
            }
            lastPos = curPos;
        }

        public static void HandlePlagueBodyUpdate(
            PlagueRootBody self,
            ref bool isMoveing,
            Vector3 movePoint,
            float bodySpacing,
            ref Vector2 lastDirection,
            ref int animatorWakeFrame,
            ref Vector3 lastPos,
            ref Vector2 lastAnimatorDirection,
            ref object cacheObj)
        {
            float moveSpeed = 0f;
            if (!isMoveing || (moveSpeed = self.bodyManager.moveSpeed) == 0f)
            {
                isMoveing = false;
                self.rigidbody.linearVelocity = Vector2.zero;
                return;
            }

            PlagueBodyCache c = GetPlagueBodyCache(self, ref cacheObj);
            float dt = GetFrameDeltaTime();
            bool isHead = (self.bodyType == PlagueRootBody.BodyType.Head);

            if (isHead)
            {
                if (self.pathDriven)
                {
                    self.rigidbody.linearVelocity = Vector2.zero;
                    SetPlagueBodyFlipCached(self, c, self.currentDirection.x);
                }
                else
                {
                    Vector3 centerPos = c.CenterTransform.position;
                    Vector2 centerPos2 = centerPos;
                    Vector2 movePoint2 = movePoint;
                    float dist = Vector2.Distance(centerPos2, movePoint2);
                    float clampedSpeed = Mathf.Clamp(dist * moveSpeed, 1f, moveSpeed);
                    Vector2 ahead = new Vector2(centerPos.x + self.currentDirection.x, centerPos.y + self.currentDirection.y);
                    float side = PugTool.Unity.Math2D.IsOnSegment(movePoint2, centerPos2, ahead);
                    float turnSign = side > 0f ? 1f : -1f;
                    self.currentGlobalAngle += self.bodyManager.rotateSpeed * dt * turnSign;
                    float rad = self.currentGlobalAngle * 0.017453292f;
                    Vector2 dir2 = new Vector2(Mathf.Cos(rad), Mathf.Sin(rad));
                    self.currentDirection = dir2;
                    Vector2 vel = new Vector2(dir2.x * clampedSpeed, dir2.y * clampedSpeed);
                    self.rigidbody.linearVelocity = vel;
                    SetPlagueBodyFlipCached(self, c, vel.x);
                }
            }
            else
            {
                Vector3 centerPos = c.CenterTransform.position;
                float dx = movePoint.x - centerPos.x;
                float dy = movePoint.y - centerPos.y;
                if (dx * dx + dy * dy > PlagueBodyStopThresholdSqr)
                {
                    Vector3 d3 = movePoint - centerPos;
                    self.currentDirection = d3.normalized;
                }
            }

            Vector2 dir8 = self.Get8Direction();
            self.currentBodySpacing = Mathf.MoveTowards(self.currentBodySpacing, bodySpacing * self.bodySpacingScale, 1.5f * dt);

            Vector2 curDir2 = self.currentDirection;
            float angleThresh = isHead ? 25f : 6f;
            if (Vector2.Angle(curDir2, lastDirection) > angleThresh || lastDirection.Equals(Vector2.zero))
            {
                lastDirection = curDir2;
                HandlePlagueBodySetAnimatorDirection(self, dir8, false, ref animatorWakeFrame, ref lastPos, ref lastAnimatorDirection, ref cacheObj);
            }

            self.animatorController.Process();

            SpriteRenderer defShadow = self.DefaultBody_WaterShadow;
            if (!ReferenceEquals(defShadow, c.LastDefaultShadow) || (object)c.DefaultShadowGo == null)
            {
                c.LastDefaultShadow = defShadow;
                c.DefaultShadowGo = defShadow != null ? defShadow.gameObject : null;
            }
            if (c.DefaultShadowGo != null && c.DefaultShadowGo.activeInHierarchy)
                self.SpriteForTail_WaterShadow.target = defShadow;
            else
                self.SpriteForTail_WaterShadow.target = self.BodyInWater_WaterShadow;
        }

        public static void HandlePlagueBodyLateUpdate(PlagueRootBody self, int animatorWakeFrame)
        {
            if (self.bodyType == PlagueRootBody.BodyType.Head || self.keepAnimatorAwake)
                return;
            if (!ShouldSleepPlagueAnimator(FrameClock.Count, animatorWakeFrame))
                return;
            Animator anim = self.animator;
            if (anim != null && anim.enabled)
                anim.enabled = false;
        }

        public static void HandleMoveOnWaterFXUpdate(MoveOnWaterFX self, ref Vector3 lastPos, ref object cacheObj)
        {
            Transform tr = cacheObj as Transform;
            if ((object)tr == null)
            {
                tr = self.transform;
                cacheObj = tr;
            }
            Vector3 pos = tr.position;
            float degZ;
            if (ComputeMoveOnWaterRotationZ(pos.x - lastPos.x, pos.y - lastPos.y, out degZ))
            {
                tr.rotation = Quaternion.Euler(0f, 0f, degZ);
                lastPos = pos;
            }
        }

        public static bool IsProjectileFarFromPlayer(ProjectileCore self, ref object cacheObj)
        {
            Transform tr = cacheObj as Transform;
            if ((object)tr == null)
            {
                tr = self.transform;
                cacheObj = tr;
            }
            Vector2 pPos = GetCachedPlayerPos();
            Vector3 sPos = tr.position;
            float dx = pPos.x - sPos.x;
            float dy = pPos.y - sPos.y;
            return (dx * dx + dy * dy) > ProjectileDespawnDistSqr;
        }

        // ------------------------------------------------------------ 8. Mirror (off-camera/out-of-range cull, lazy downscaled capture, hashed Animator IDs)

        sealed class MirrorCache
        {
            public Transform PivotTransform;
            public BoxCollider2D LastRange;
            public Transform RangeTransform;
            public Transform AnimTransform;
            public GameObject AnimGo;
            public Transform ReflTransform;
            public GameObject ReflGo;
        }

        static void RefreshMirrorFrame()
        {
            int frame = FrameClock.Count;
            if (s_MirrorLog && s_MirrorCamFrame >= 0 && frame - s_MirrorLogLastFrame >= 60)
            {
                if (s_MirrorLogActiveTicks > 0 || s_MirrorLogCulledTicks > 0 || s_MirrorLogCaptures > 0)
                {
                    Debug.Log("RUB_MIRROR frame=" + frame +
                        " active_ticks=" + s_MirrorLogActiveTicks +
                        " culled_ticks=" + s_MirrorLogCulledTicks +
                        " captures=" + s_MirrorLogCaptures +
                        " size=" + s_MirrorSize);
                }
                s_MirrorLogLastFrame = frame;
                s_MirrorLogActiveTicks = 0;
                s_MirrorLogCulledTicks = 0;
                s_MirrorLogCaptures = 0;
            }
            s_MirrorCamFrame = frame;
            s_MirrorCapturesThisFrame = 0;
            s_MirrorHasPlayerAnim = false;

            Camera cam = Camera.main;
            if (cam != null && cam.isActiveAndEnabled && cam.orthographic)
            {
                Vector3 p = cam.transform.position;
                float hh = cam.orthographicSize;
                float aspect = cam.aspect;
                if (aspect <= 0.01f) aspect = 16f / 9f;
                s_MirrorHasCam = true;
                s_MirrorCamX = p.x;
                s_MirrorCamY = p.y;
                s_MirrorCamHalfH = hh;
                s_MirrorCamHalfW = hh * aspect;
            }
            else
            {
                s_MirrorHasCam = false;
            }

            GamePlayCore gp = GamePlayCore.Instance;
            PlayerCore player = gp != null ? gp.player : null;
            if (player != null)
            {
                s_MirrorHasPlayer = true;
                s_MirrorPlayer = player;
                s_MirrorPlayerPos = player.transform.position;
                s_MirrorPlayerActive = player.gameObject.activeSelf;
            }
            else
            {
                s_MirrorHasPlayer = false;
                s_MirrorPlayer = null;
            }
        }

        static void EnsureMirrorPlayerAnimCached()
        {
            if (s_MirrorHasPlayerAnim || !s_MirrorHasPlayer) return;
            s_MirrorHasPlayerAnim = true;
            PlayerCore player = s_MirrorPlayer;
            s_MirrorPlayerDir = player.currentDirection;
            s_MirrorPlayerAnim = player.animatorController.CurrentAnimation(0);
            Animator panim = player.animator;
            s_MirrorPlayerMoveSpeed = panim.GetFloat(k_MoveSpeed);
            s_MirrorPlayerScaleX = panim.transform.localScale.x;
        }

        static bool IsDescendantOf(Transform child, Transform ancestor)
        {
            for (Transform t = child; t != null; t = t.parent)
                if (ReferenceEquals(t, ancestor)) return true;
            return false;
        }

        static void ParkMirrorAnim(MirrorCache c)
        {
            if (c.AnimGo != null && c.AnimGo.activeSelf)
                c.AnimGo.SetActive(false);
        }

        public static void HandleMirrorLateUpdate(
            Mirror self,
            ref bool initCameraRender,
            ref Texture2D reflectionTexture,
            ref Sprite reflectionSprite,
            Sprite originalBGSprite,
            ref object cacheObj)
        {
            if (s_MirrorCamFrame != FrameClock.Count) RefreshMirrorFrame();

            var c = cacheObj as MirrorCache;
            if (c == null)
            {
                c = new MirrorCache();
                c.PivotTransform = self.pivot != null ? self.pivot : self.transform;
                c.LastRange = self.range;
                c.RangeTransform = self.range != null ? self.range.transform : null;
                if (self.playerReflectionAnimator != null)
                {
                    c.AnimTransform = self.playerReflectionAnimator.transform;
                    c.AnimGo = self.playerReflectionAnimator.gameObject;
                }
                c.ReflTransform = self.playerReflection;
                c.ReflGo = self.playerReflection != null ? self.playerReflection.gameObject : null;
                cacheObj = c;
            }

            Vector3 pivotPos = c.PivotTransform != null ? c.PivotTransform.position : Vector3.zero;
            int vis = VitaMirrorRules.VisibilityOnScreen;
            if (s_MirrorHasCam && c.PivotTransform != null)
            {
                vis = VitaMirrorRules.ClassifyMirrorVisibility(
                    pivotPos.x, pivotPos.y, s_MirrorCamX, s_MirrorCamY, s_MirrorCamHalfW, s_MirrorCamHalfH);
            }

            if (vis == VitaMirrorRules.VisibilityOffCamera)
            {
                ParkMirrorAnim(c);
                if (s_MirrorLog) s_MirrorLogCulledTicks++;
                return;
            }

            if (!initCameraRender)
            {
                if (self.disableCameraRender)
                {
                    initCameraRender = true;
                }
                else
                {
                    if (!VitaMirrorRules.CanCaptureMirror(vis, s_MirrorCapturesThisFrame))
                    {
                        if (vis == VitaMirrorRules.VisibilityWarmMargin)
                            ParkMirrorAnim(c);
                        if (s_MirrorLog) s_MirrorLogCulledTicks++;
                        return;
                    }
                    s_MirrorCapturesThisFrame++;
                    initCameraRender = true;
                    HandleMirrorRenderCameraToSprite(self, ref reflectionTexture, ref reflectionSprite, originalBGSprite);
                }
            }

            // Already captured in the off-screen warm-up margin: skip per-frame Animator sync until approaching view.
            if (vis == VitaMirrorRules.VisibilityWarmMargin)
            {
                ParkMirrorAnim(c);
                if (s_MirrorLog) s_MirrorLogCulledTicks++;
                return;
            }

            if (!s_MirrorHasPlayer) return;

            // Always read live range transform/offset/size (matching original IL, no lossyScale) so independent
            // movement or collider resizing of range relative to pivot is never stale.
            BoxCollider2D range = self.range;
            if (!ReferenceEquals(range, c.LastRange))
            {
                c.LastRange = range;
                c.RangeTransform = range != null ? range.transform : null;
            }

            float reflX = s_MirrorPlayerPos.x;
            float reflY = pivotPos.y + pivotPos.y - s_MirrorPlayerPos.y;
            bool inRange = false;
            Transform centerT = self.playerReflection_center;
            if (range != null && c.RangeTransform != null && centerT != null && c.ReflTransform != null)
            {
                Vector2 rangeCenter = (Vector2)c.RangeTransform.position + range.offset;
                Vector2 rangeSize = range.size;
                float halfW = rangeSize.x * 0.5f;
                float halfH = rangeSize.y * 0.5f;
                if (IsDescendantOf(centerT, c.ReflTransform))
                {
                    Vector3 cOff = centerT.position - c.ReflTransform.position;
                    inRange = VitaMirrorRules.ComputeMirrorInRange(
                        reflX, s_MirrorPlayerPos.y, pivotPos.y,
                        cOff.x, cOff.y,
                        rangeCenter.x, rangeCenter.y,
                        halfW, halfH);
                }
                else
                {
                    Vector3 p = new Vector3(reflX, reflY, 0f);
                    if (c.ReflTransform.position != p) c.ReflTransform.position = p;
                    Vector3 cp = centerT.position;
                    inRange = Mathf.Abs(cp.x - rangeCenter.x) < halfW &&
                              Mathf.Abs(cp.y - rangeCenter.y) < halfH;
                }
            }

            if (!inRange)
            {
                ParkMirrorAnim(c);
                if (c.ReflGo != null && c.ReflGo.activeSelf != s_MirrorPlayerActive)
                    c.ReflGo.SetActive(s_MirrorPlayerActive);
                if (s_MirrorLog) s_MirrorLogCulledTicks++;
                return;
            }

            if (s_MirrorLog) s_MirrorLogActiveTicks++;
            EnsureMirrorPlayerAnimCached();

            AnimatorController<PlayerAnimationType> reflCtrl = self.playerReflectionAnimatorController;
            reflCtrl.Process();
            if (reflCtrl.CurrentAnimation(0) != s_MirrorPlayerAnim)
            {
                reflCtrl.ChangeAnimation(
                    s_MirrorPlayerAnim,
                    s_MirrorPlayer.animatorController.GetCurrentNormalizedTime(0),
                    0);
            }

            self.SetDirection(s_MirrorPlayerDir, true);
            if (self.playerReflectionAnimator != null)
                self.playerReflectionAnimator.SetFloat(k_MoveSpeed, s_MirrorPlayerMoveSpeed);

            if (c.AnimTransform != null)
            {
                float angle = Vector2.Angle(self.currentDirection, Vector2.right);
                float sx = ((double)angle > 67.5 && (double)angle < 112.5) ? -s_MirrorPlayerScaleX : s_MirrorPlayerScaleX;
                Vector3 desiredScale = new Vector3(sx, 1f, 1f);
                if (c.AnimTransform.localScale != desiredScale)
                    c.AnimTransform.localScale = desiredScale;
            }

            if (c.ReflTransform != null)
            {
                Vector3 desiredPos = new Vector3(reflX, reflY, 0f);
                if (c.ReflTransform.position != desiredPos)
                    c.ReflTransform.position = desiredPos;
            }

            if (c.AnimGo != null && !c.AnimGo.activeSelf)
            {
                c.AnimGo.SetActive(true);
                reflCtrl.ChangeAnimation(
                    s_MirrorPlayerAnim,
                    s_MirrorPlayer.animatorController.GetCurrentNormalizedTime(0),
                    0);
                if (self.playerReflectionAnimator != null)
                    self.playerReflectionAnimator.Update(0f);
            }

            if (c.ReflGo != null && c.ReflGo.activeSelf != s_MirrorPlayerActive)
                c.ReflGo.SetActive(s_MirrorPlayerActive);
        }

        public static void HandleMirrorRenderCameraToSprite(
            Mirror self,
            ref Texture2D reflectionTexture,
            ref Sprite reflectionSprite,
            Sprite originalBGSprite)
        {
            if (self.disableCameraRender) return;
            Camera cam = self.targetCamera;
            SpriteRenderer bgsr = self.BGSR;
            if (cam == null || bgsr == null) return;

            int size = s_MirrorSize;
            int cropW, cropH, x0, y0;
            float ppu;
            VitaMirrorRules.ComputeMirrorCrop(self.BGSize.x, self.BGSize.y, size, out cropW, out cropH, out x0, out y0, out ppu);

            if (reflectionTexture != null &&
                (!reflectionTexture.isReadable || reflectionTexture.width != cropW || reflectionTexture.height != cropH))
            {
                if (reflectionSprite != null && bgsr.sprite == reflectionSprite)
                    bgsr.sprite = originalBGSprite;
                if (reflectionSprite != null) UnityEngine.Object.Destroy(reflectionSprite);
                UnityEngine.Object.Destroy(reflectionTexture);
                reflectionSprite = null;
                reflectionTexture = null;
            }

            RenderTexture prevCamTarget = cam.targetTexture;
            RenderTexture prevActive = RenderTexture.active;
            RenderTexture temp = RenderTexture.GetTemporary(size, size, 24);
            if (temp == null) return;
            Texture2D createdTex = null;
            try
            {
                cam.targetTexture = temp;
                cam.Render();
                RenderTexture.active = temp;

                Texture2D tex = reflectionTexture;
                if (tex == null)
                {
                    createdTex = new Texture2D(cropW, cropH, TextureFormat.RGBA32, false);
                    createdTex.wrapMode = TextureWrapMode.Clamp;
                    createdTex.name = "MirrorReflection";
                    tex = createdTex;
                }
                tex.ReadPixels(new Rect((float)x0, (float)y0, (float)cropW, (float)cropH), 0, 0, false);
                tex.Apply(false, true);
                reflectionTexture = tex;
                createdTex = null;
            }
            finally
            {
                cam.targetTexture = prevCamTarget;
                RenderTexture.active = prevActive;
                RenderTexture.ReleaseTemporary(temp);
                if (createdTex != null)
                    UnityEngine.Object.Destroy(createdTex);
            }

            if (reflectionSprite == null)
            {
                reflectionSprite = Sprite.Create(
                    reflectionTexture,
                    new Rect(0f, 0f, (float)cropW, (float)cropH),
                    new Vector2(0.5f, 0.5f),
                    ppu,
                    0u,
                    SpriteMeshType.FullRect,
                    Vector4.zero,
                    false);
                reflectionSprite.name = "MirrorReflection";
            }
            bgsr.sprite = reflectionSprite;
            if (s_MirrorLog) s_MirrorLogCaptures++;
        }

        public static void HandleMirrorSetAnimatorDirection(Mirror self)
        {
            Animator anim = self.playerReflectionAnimator;
            if (anim == null) return;
            Vector2 d4 = self.Get4Direction();
            Vector2 d8 = self.Get8Direction();
            anim.SetFloat(k_MoveX4D, d4.x);
            anim.SetFloat(k_MoveY4D, d4.y);
            anim.SetFloat(k_MoveX8D, d8.x);
            anim.SetFloat(k_MoveY8D, d8.y);
        }

        // ------------------------------------------------------------ 9. MaterialPropertyAnimator (write-on-change + idle MPB clear/batching)

        sealed class MatPropAnimCache
        {
            public MaterialPropertyAnimator Owner;
            public bool HasApplied;
            public bool LastIsGraphic;
            public Renderer LastRenderer;
            public int RegisteredRendererId;
            public Material LastGraphicMat;
            public Material BaseSharedMat;
            public Material ActiveIdleClone;
            public bool CheckedOwnership;
            public bool BlockOwned;
            public bool BlockCleared;
            public bool InIdleUserList;
            public int LastMask;
            public readonly string[] FloatNames = new string[5];
            public readonly int[] FloatIds = new int[5];
            public readonly float[] FloatVals = new float[5];
            public readonly string[] ColorNames = new string[5];
            public readonly int[] ColorIds = new int[5];
            public readonly Color[] ColorVals = new Color[5];
            public readonly string[] VecNames = new string[3];
            public readonly int[] VecIds = new int[3];
            public readonly Vector4[] VecVals = new Vector4[3];
        }

        static readonly Dictionary<int, Material> s_IdleGlitchClones = new Dictionary<int, Material>();
        static readonly HashSet<int> s_IdleGlitchCloneIds = new HashSet<int>();
        static readonly List<MatPropAnimCache> s_IdleCloneUsers = new List<MatPropAnimCache>();
        static readonly Dictionary<int, List<MatPropAnimCache>> s_MpasByRendererId =
            new Dictionary<int, List<MatPropAnimCache>>();

        static bool IsIdleGlitchClone(Material mat)
        {
            return mat != null && s_IdleGlitchCloneIds.Contains(mat.GetInstanceID());
        }

        static Material GetOrCreateIdleGlitchClone(Material baseMat)
        {
            int id = baseMat.GetInstanceID();
            Material clone;
            if (!s_IdleGlitchClones.TryGetValue(id, out clone) || clone == null)
            {
                clone = new Material(baseMat);
                clone.name = baseMat.name + " (Vita idle)";
                clone.DisableKeyword("GLITCH_ON");
                if (clone.HasProperty(k_GlitchAmountId)) clone.SetFloat(k_GlitchAmountId, 0f);
                if (clone.HasProperty(k_GlitchSizeId)) clone.SetFloat(k_GlitchSizeId, 0f);
                s_IdleGlitchClones[id] = clone;
                s_IdleGlitchCloneIds.Add(clone.GetInstanceID());
            }
            return clone;
        }

        static void RemoveFromIdleUserList(MatPropAnimCache c)
        {
            if (!c.InIdleUserList) return;
            int idx = s_IdleCloneUsers.IndexOf(c);
            if (idx >= 0)
            {
                int last = s_IdleCloneUsers.Count - 1;
                if (idx != last) s_IdleCloneUsers[idx] = s_IdleCloneUsers[last];
                s_IdleCloneUsers.RemoveAt(last);
            }
            c.InIdleUserList = false;
        }

        static void RestoreIdleCloneOnCache(MatPropAnimCache c)
        {
            if (c.ActiveIdleClone != null && c.LastRenderer != null &&
                ReferenceEquals(c.LastRenderer.sharedMaterial, c.ActiveIdleClone))
            {
                c.LastRenderer.sharedMaterial = c.BaseSharedMat;
            }
            c.ActiveIdleClone = null;
            RemoveFromIdleUserList(c);
        }

        static void UnregisterMpaRenderer(MatPropAnimCache c)
        {
            int rid = c.RegisteredRendererId;
            if (rid == 0) return;
            List<MatPropAnimCache> list;
            if (s_MpasByRendererId.TryGetValue(rid, out list))
            {
                list.Remove(c);
                if (list.Count == 0) s_MpasByRendererId.Remove(rid);
            }
            c.RegisteredRendererId = 0;
        }

        static int RegisterMpaRenderer(MatPropAnimCache c, Renderer r)
        {
            int rid = r.GetInstanceID();
            if (c.RegisteredRendererId != rid)
            {
                UnregisterMpaRenderer(c);
                List<MatPropAnimCache> list;
                if (!s_MpasByRendererId.TryGetValue(rid, out list))
                {
                    list = new List<MatPropAnimCache>(1);
                    s_MpasByRendererId[rid] = list;
                }
                list.Add(c);
                c.RegisteredRendererId = rid;
                return list.Count;
            }
            List<MatPropAnimCache> cur;
            return s_MpasByRendererId.TryGetValue(rid, out cur) ? cur.Count : 1;
        }

        static void DemoteRendererMpasToNonExclusive(int rid)
        {
            List<MatPropAnimCache> list;
            if (!s_MpasByRendererId.TryGetValue(rid, out list)) return;
            for (int i = 0; i < list.Count; i++)
            {
                MatPropAnimCache other = list[i];
                if (other == null) continue;
                RestoreIdleCloneOnCache(other);
                other.CheckedOwnership = true;
                other.BlockOwned = false;
                other.HasApplied = false;
                other.BlockCleared = false;
            }
        }

        static void PruneMpaRegistry()
        {
            if (s_MpasByRendererId.Count == 0) return;
            List<int> emptyKeys = null;
            foreach (KeyValuePair<int, List<MatPropAnimCache>> kv in s_MpasByRendererId)
            {
                List<MatPropAnimCache> list = kv.Value;
                for (int i = list.Count - 1; i >= 0; i--)
                {
                    MatPropAnimCache c = list[i];
                    if (c == null || c.LastRenderer == null)
                    {
                        if (c != null)
                        {
                            c.RegisteredRendererId = 0;
                            c.ActiveIdleClone = null;
                            c.InIdleUserList = false;
                            c.LastRenderer = null;
                            c.BaseSharedMat = null;
                        }
                        list.RemoveAt(i);
                    }
                }
                if (list.Count == 0)
                {
                    if (emptyKeys == null) emptyKeys = new List<int>();
                    emptyKeys.Add(kv.Key);
                }
            }
            if (emptyKeys != null)
            {
                for (int i = 0; i < emptyKeys.Count; i++)
                    s_MpasByRendererId.Remove(emptyKeys[i]);
            }
        }

        // Lets VitaLowDistort inspect and clone from the renderer's true base material (with GLITCH_ON intact)
        // even if MaterialPropertyAnimator has temporarily swapped in a GLITCH_ON-disabled idle clone.
        internal static Material ResolveBaseMaterialForRenderer(Renderer r, Material currentShared)
        {
            if (r == null || currentShared == null || !IsIdleGlitchClone(currentShared))
                return currentShared;
            List<MatPropAnimCache> list;
            if (s_MpasByRendererId.TryGetValue(r.GetInstanceID(), out list))
            {
                for (int i = 0; i < list.Count; i++)
                {
                    MatPropAnimCache c = list[i];
                    if (c != null && ReferenceEquals(c.ActiveIdleClone, currentShared) && c.BaseSharedMat != null)
                        return c.BaseSharedMat;
                }
            }
            return currentShared;
        }

        // Keeps MaterialPropertyAnimator's base material synchronized when VitaLowDistort replaces or reverts a
        // renderer's sharedMaterial (preserving GLITCH_ON on the new base material and synchronously reapplying any
        // active MPA idle-clone/MPB overrides so there is no 1-frame flash of un-overridden material defaults).
        internal static void NotifyRendererBaseMaterialReplaced(Renderer r, Material newBaseMat)
        {
            if (r == null || newBaseMat == null || IsIdleGlitchClone(newBaseMat)) return;
            List<MatPropAnimCache> list;
            if (!s_MpasByRendererId.TryGetValue(r.GetInstanceID(), out list)) return;
            for (int i = 0; i < list.Count; i++)
            {
                MatPropAnimCache c = list[i];
                if (c == null) continue;
                RemoveFromIdleUserList(c);
                c.ActiveIdleClone = null;
                c.BaseSharedMat = newBaseMat;
                c.HasApplied = false;
                c.BlockCleared = false;
            }
            // Reapply synchronously after updating every cache entry on this renderer.
            for (int i = 0; i < list.Count; i++)
            {
                MatPropAnimCache c = list[i];
                if (c == null || c.Owner == null || !c.Owner.isActiveAndEnabled) continue;
                if (ReferenceEquals(c.Owner.targetRenderer, r))
                    c.Owner.ApplyProperties();
            }
        }

        // Destroys a single cached idle-glitch clone whose base material (e.g. a VitaLowDistort clone) is being
        // destroyed, leaving unrelated renderers' idle clones completely intact.
        internal static void DisposeIdleGlitchCloneForBase(int baseMatId)
        {
            Material idleClone;
            if (!s_IdleGlitchClones.TryGetValue(baseMatId, out idleClone)) return;
            s_IdleGlitchClones.Remove(baseMatId);
            if (idleClone != null)
            {
                s_IdleGlitchCloneIds.Remove(idleClone.GetInstanceID());
                UnityEngine.Object.Destroy(idleClone);
            }
        }

        static void ClearIdleGlitchClones()
        {
            for (int i = 0; i < s_IdleCloneUsers.Count; i++)
            {
                MatPropAnimCache c = s_IdleCloneUsers[i];
                if (c == null) continue;
                if (c.ActiveIdleClone != null && c.LastRenderer != null &&
                    ReferenceEquals(c.LastRenderer.sharedMaterial, c.ActiveIdleClone))
                {
                    c.LastRenderer.sharedMaterial = c.BaseSharedMat;
                }
                c.ActiveIdleClone = null;
                c.InIdleUserList = false;
                c.HasApplied = false;
                c.BlockCleared = false;
            }
            s_IdleCloneUsers.Clear();
            foreach (KeyValuePair<int, Material> kv in s_IdleGlitchClones)
                if (kv.Value != null) UnityEngine.Object.Destroy(kv.Value);
            s_IdleGlitchClones.Clear();
            s_IdleGlitchCloneIds.Clear();
        }

        public static void ResetMaterialPropertyAnimatorCache(ref object cacheObj)
        {
            var c = cacheObj as MatPropAnimCache;
            if (c == null) return;
            RestoreIdleCloneOnCache(c);
            UnregisterMpaRenderer(c);
            c.HasApplied = false;
            c.BlockCleared = false;
            c.CheckedOwnership = false;
            c.BlockOwned = false;
            c.LastRenderer = null;
            c.Owner = null;
            c.BaseSharedMat = null;
            c.LastGraphicMat = null;
        }

        static int ResolvePropId(string[] names, int[] ids, int idx, string name)
        {
            if (string.IsNullOrEmpty(name)) return 0;
            if (!string.Equals(names[idx], name, StringComparison.Ordinal))
            {
                names[idx] = name;
                ids[idx] = Shader.PropertyToID(name);
            }
            return ids[idx];
        }

        static bool SameFloatSlot(bool en, string name, float val, MatPropAnimCache c, int idx)
        {
            if (!en) return true;
            return c.FloatVals[idx] == val && string.Equals(c.FloatNames[idx], name, StringComparison.Ordinal);
        }

        static bool SameColorSlot(bool en, string name, Color val, MatPropAnimCache c, int idx)
        {
            if (!en) return true;
            return c.ColorVals[idx] == val && string.Equals(c.ColorNames[idx], name, StringComparison.Ordinal);
        }

        static bool SameVecSlot(bool en, string name, Vector4 val, MatPropAnimCache c, int idx)
        {
            if (!en) return true;
            return c.VecVals[idx] == val && string.Equals(c.VecNames[idx], name, StringComparison.Ordinal);
        }

        static void CheckFloatMatch(
            Material baseMat, bool en, int id, float val,
            ref bool allMatchBase, ref bool nonGlitchAllMatch, ref bool hasZeroGlitchAmount)
        {
            if (!en || id == 0) return;
            bool match = baseMat.HasProperty(id) && baseMat.GetFloat(id) == val;
            if (!match) allMatchBase = false;
            if (id == k_GlitchAmountId)
            {
                if (Mathf.Abs(val) <= 0.0001f) hasZeroGlitchAmount = true;
                else nonGlitchAllMatch = false;
            }
            else if (id != k_GlitchSizeId)
            {
                if (!match) nonGlitchAllMatch = false;
            }
        }

        static void CheckColorMatch(
            Material baseMat, bool en, int id, Color val,
            ref bool allMatchBase, ref bool nonGlitchAllMatch)
        {
            if (!en || id == 0) return;
            if (!baseMat.HasProperty(id) || baseMat.GetColor(id) != val)
            {
                allMatchBase = false;
                nonGlitchAllMatch = false;
            }
        }

        static void CheckVecMatch(
            Material baseMat, bool en, int id, Vector4 val,
            ref bool allMatchBase, ref bool nonGlitchAllMatch)
        {
            if (!en || id == 0) return;
            if (!baseMat.HasProperty(id) || baseMat.GetVector(id) != val)
            {
                allMatchBase = false;
                nonGlitchAllMatch = false;
            }
        }

        // Returns true if the fast path handled ApplyProperties; returns false when the target Renderer is not
        // proven exclusively owned (multiple MPAs, external MPB, SpriteFlasher, FireFXController) so the caller
        // falls through to the original unmodified MaterialPropertyAnimator.ApplyProperties() body.
        public static bool HandleMaterialPropertyAnimatorApply(
            MaterialPropertyAnimator self,
            ref MaterialPropertyBlock propertyBlock,
            bool isGraphic,
            Material graphicMaterialInstance,
            ref object cacheObj)
        {
            if (!isGraphic)
            {
                if (self.targetRenderer == null) return true;
            }
            else
            {
                if (self.targetGraphic == null) return true;
            }

            var c = cacheObj as MatPropAnimCache;
            if (c == null)
            {
                c = new MatPropAnimCache();
                cacheObj = c;
            }
            c.Owner = self;

            int mask =
                (self.float1Enabled ? 1 : 0) |
                (self.float2Enabled ? 2 : 0) |
                (self.float3Enabled ? 4 : 0) |
                (self.float4Enabled ? 8 : 0) |
                (self.float5Enabled ? 16 : 0) |
                (self.color1Enabled ? 32 : 0) |
                (self.color2Enabled ? 64 : 0) |
                (self.color3Enabled ? 128 : 0) |
                (self.color4Enabled ? 256 : 0) |
                (self.color5Enabled ? 512 : 0) |
                (self.vector1Enabled ? 1024 : 0) |
                (self.vector2Enabled ? 2048 : 0) |
                (self.vector3Enabled ? 4096 : 0);

            if (!isGraphic)
            {
                Renderer r = self.targetRenderer;
                if (!ReferenceEquals(r, c.LastRenderer))
                {
                    RestoreIdleCloneOnCache(c);
                    UnregisterMpaRenderer(c);
                    c.LastRenderer = r;
                    c.BaseSharedMat = null;
                    c.CheckedOwnership = false;
                    c.BlockOwned = false;
                    c.HasApplied = false;
                    c.BlockCleared = false;
                }

                int activeCount = RegisterMpaRenderer(c, r);
                if (activeCount > 1)
                {
                    DemoteRendererMpasToNonExclusive(c.RegisteredRendererId);
                    return false;
                }

                if (!c.CheckedOwnership)
                {
                    c.CheckedOwnership = true;
                    int compCount = r.GetComponents<MaterialPropertyAnimator>().Length;
                    bool hasOtherMpbWriter =
                        r.GetComponentInParent<ToJ.Mask>(true) != null ||
                        r.GetComponent<ParticleFollowCanvasGroupAlpha>() != null ||
                        r.GetComponent<USprite>() != null ||
                        r.GetComponent<SlicedSprite>() != null;
                    c.BlockOwned = VitaMirrorRules.IsMaterialPropertyAnimatorExclusive(
                        activeCount,
                        compCount,
                        r.HasPropertyBlock(),
                        r.GetComponentInParent<SpriteFlasher>(true) != null,
                        r.GetComponentInParent<FireFXController>(true) != null,
                        hasOtherMpbWriter);
                }

                if (!c.BlockOwned)
                {
                    RestoreIdleCloneOnCache(c);
                    c.HasApplied = false;
                    c.BlockCleared = false;
                    return false;
                }

                if (c.BlockCleared && r.HasPropertyBlock())
                {
                    c.BlockOwned = false;
                    RestoreIdleCloneOnCache(c);
                    c.HasApplied = false;
                    c.BlockCleared = false;
                    return false;
                }

                Material curShared = r.sharedMaterial;
                Material expectedShared = c.ActiveIdleClone != null ? c.ActiveIdleClone : c.BaseSharedMat;

                if (c.HasApplied &&
                    !c.LastIsGraphic &&
                    ReferenceEquals(curShared, expectedShared) &&
                    c.LastMask == mask &&
                    SameFloatSlot(self.float1Enabled, self.float1Name, self.float1Value, c, 0) &&
                    SameFloatSlot(self.float2Enabled, self.float2Name, self.float2Value, c, 1) &&
                    SameFloatSlot(self.float3Enabled, self.float3Name, self.float3Value, c, 2) &&
                    SameFloatSlot(self.float4Enabled, self.float4Name, self.float4Value, c, 3) &&
                    SameFloatSlot(self.float5Enabled, self.float5Name, self.float5Value, c, 4) &&
                    SameColorSlot(self.color1Enabled, self.color1Name, self.color1Value, c, 0) &&
                    SameColorSlot(self.color2Enabled, self.color2Name, self.color2Value, c, 1) &&
                    SameColorSlot(self.color3Enabled, self.color3Name, self.color3Value, c, 2) &&
                    SameColorSlot(self.color4Enabled, self.color4Name, self.color4Value, c, 3) &&
                    SameColorSlot(self.color5Enabled, self.color5Name, self.color5Value, c, 4) &&
                    SameVecSlot(self.vector1Enabled, self.vector1Name, self.vector1Value, c, 0) &&
                    SameVecSlot(self.vector2Enabled, self.vector2Name, self.vector2Value, c, 1) &&
                    SameVecSlot(self.vector3Enabled, self.vector3Name, self.vector3Value, c, 2))
                {
                    return true;
                }

                if (c.ActiveIdleClone == null || !ReferenceEquals(curShared, c.ActiveIdleClone))
                {
                    // Never adopt a GLITCH_ON-disabled idle clone as the base material.
                    if (!IsIdleGlitchClone(curShared))
                    {
                        c.BaseSharedMat = curShared;
                        c.ActiveIdleClone = null;
                        RemoveFromIdleUserList(c);
                    }
                    else if (c.BaseSharedMat == null)
                    {
                        // Unknown idle clone with no recorded base: fall back to unmodified MPA update.
                        return false;
                    }
                }

                int f1 = self.float1Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 0, self.float1Name) : 0;
                int f2 = self.float2Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 1, self.float2Name) : 0;
                int f3 = self.float3Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 2, self.float3Name) : 0;
                int f4 = self.float4Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 3, self.float4Name) : 0;
                int f5 = self.float5Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 4, self.float5Name) : 0;
                int c1 = self.color1Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 0, self.color1Name) : 0;
                int c2 = self.color2Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 1, self.color2Name) : 0;
                int c3 = self.color3Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 2, self.color3Name) : 0;
                int c4 = self.color4Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 3, self.color4Name) : 0;
                int c5 = self.color5Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 4, self.color5Name) : 0;
                int v1 = self.vector1Enabled ? ResolvePropId(c.VecNames, c.VecIds, 0, self.vector1Name) : 0;
                int v2 = self.vector2Enabled ? ResolvePropId(c.VecNames, c.VecIds, 1, self.vector2Name) : 0;
                int v3 = self.vector3Enabled ? ResolvePropId(c.VecNames, c.VecIds, 2, self.vector3Name) : 0;

                Material baseMat = c.BaseSharedMat;
                bool useClearedBlock = false;
                bool useIdleGlitchClone = false;
                if (baseMat != null)
                {
                    bool allMatchBase = true;
                    bool nonGlitchAllMatch = true;
                    bool hasZeroGlitchAmount = false;
                    CheckFloatMatch(baseMat, self.float1Enabled, f1, self.float1Value, ref allMatchBase, ref nonGlitchAllMatch, ref hasZeroGlitchAmount);
                    CheckFloatMatch(baseMat, self.float2Enabled, f2, self.float2Value, ref allMatchBase, ref nonGlitchAllMatch, ref hasZeroGlitchAmount);
                    CheckFloatMatch(baseMat, self.float3Enabled, f3, self.float3Value, ref allMatchBase, ref nonGlitchAllMatch, ref hasZeroGlitchAmount);
                    CheckFloatMatch(baseMat, self.float4Enabled, f4, self.float4Value, ref allMatchBase, ref nonGlitchAllMatch, ref hasZeroGlitchAmount);
                    CheckFloatMatch(baseMat, self.float5Enabled, f5, self.float5Value, ref allMatchBase, ref nonGlitchAllMatch, ref hasZeroGlitchAmount);
                    CheckColorMatch(baseMat, self.color1Enabled, c1, self.color1Value, ref allMatchBase, ref nonGlitchAllMatch);
                    CheckColorMatch(baseMat, self.color2Enabled, c2, self.color2Value, ref allMatchBase, ref nonGlitchAllMatch);
                    CheckColorMatch(baseMat, self.color3Enabled, c3, self.color3Value, ref allMatchBase, ref nonGlitchAllMatch);
                    CheckColorMatch(baseMat, self.color4Enabled, c4, self.color4Value, ref allMatchBase, ref nonGlitchAllMatch);
                    CheckColorMatch(baseMat, self.color5Enabled, c5, self.color5Value, ref allMatchBase, ref nonGlitchAllMatch);
                    CheckVecMatch(baseMat, self.vector1Enabled, v1, self.vector1Value, ref allMatchBase, ref nonGlitchAllMatch);
                    CheckVecMatch(baseMat, self.vector2Enabled, v2, self.vector2Value, ref allMatchBase, ref nonGlitchAllMatch);
                    CheckVecMatch(baseMat, self.vector3Enabled, v3, self.vector3Value, ref allMatchBase, ref nonGlitchAllMatch);

                    if (allMatchBase)
                    {
                        useClearedBlock = true;
                    }
                    else if (hasZeroGlitchAmount && nonGlitchAllMatch && baseMat.IsKeywordEnabled("GLITCH_ON"))
                    {
                        useClearedBlock = true;
                        useIdleGlitchClone = true;
                    }
                }

                if (useClearedBlock)
                {
                    if (useIdleGlitchClone)
                    {
                        Material idleClone = GetOrCreateIdleGlitchClone(baseMat);
                        if (!ReferenceEquals(curShared, idleClone))
                            r.sharedMaterial = idleClone;
                        if (!c.InIdleUserList)
                        {
                            c.InIdleUserList = true;
                            s_IdleCloneUsers.Add(c);
                        }
                        c.ActiveIdleClone = idleClone;
                    }
                    else if (c.ActiveIdleClone != null)
                    {
                        r.sharedMaterial = baseMat;
                        c.ActiveIdleClone = null;
                        RemoveFromIdleUserList(c);
                    }
                    if (!c.BlockCleared)
                    {
                        r.SetPropertyBlock(null);
                        c.BlockCleared = true;
                    }
                }
                else
                {
                    if (c.ActiveIdleClone != null)
                    {
                        r.sharedMaterial = baseMat;
                        c.ActiveIdleClone = null;
                        RemoveFromIdleUserList(c);
                    }
                    if (propertyBlock == null)
                        propertyBlock = new MaterialPropertyBlock();
                    propertyBlock.Clear();

                    if (f1 != 0) propertyBlock.SetFloat(f1, self.float1Value);
                    if (f2 != 0) propertyBlock.SetFloat(f2, self.float2Value);
                    if (f3 != 0) propertyBlock.SetFloat(f3, self.float3Value);
                    if (f4 != 0) propertyBlock.SetFloat(f4, self.float4Value);
                    if (f5 != 0) propertyBlock.SetFloat(f5, self.float5Value);
                    if (c1 != 0) propertyBlock.SetColor(c1, self.color1Value);
                    if (c2 != 0) propertyBlock.SetColor(c2, self.color2Value);
                    if (c3 != 0) propertyBlock.SetColor(c3, self.color3Value);
                    if (c4 != 0) propertyBlock.SetColor(c4, self.color4Value);
                    if (c5 != 0) propertyBlock.SetColor(c5, self.color5Value);
                    if (v1 != 0) propertyBlock.SetVector(v1, self.vector1Value);
                    if (v2 != 0) propertyBlock.SetVector(v2, self.vector2Value);
                    if (v3 != 0) propertyBlock.SetVector(v3, self.vector3Value);

                    r.SetPropertyBlock(propertyBlock);
                    c.BlockCleared = false;
                }
            }
            else
            {
                if (c.RegisteredRendererId != 0)
                {
                    RestoreIdleCloneOnCache(c);
                    UnregisterMpaRenderer(c);
                }

                Material mat = Application.isPlaying ? graphicMaterialInstance : self.targetGraphic.material;
                if (mat == null) return true;

                if (c.HasApplied &&
                    c.LastIsGraphic &&
                    ReferenceEquals(mat, c.LastGraphicMat) &&
                    c.LastMask == mask &&
                    SameFloatSlot(self.float1Enabled, self.float1Name, self.float1Value, c, 0) &&
                    SameFloatSlot(self.float2Enabled, self.float2Name, self.float2Value, c, 1) &&
                    SameFloatSlot(self.float3Enabled, self.float3Name, self.float3Value, c, 2) &&
                    SameFloatSlot(self.float4Enabled, self.float4Name, self.float4Value, c, 3) &&
                    SameFloatSlot(self.float5Enabled, self.float5Name, self.float5Value, c, 4) &&
                    SameColorSlot(self.color1Enabled, self.color1Name, self.color1Value, c, 0) &&
                    SameColorSlot(self.color2Enabled, self.color2Name, self.color2Value, c, 1) &&
                    SameColorSlot(self.color3Enabled, self.color3Name, self.color3Value, c, 2) &&
                    SameColorSlot(self.color4Enabled, self.color4Name, self.color4Value, c, 3) &&
                    SameColorSlot(self.color5Enabled, self.color5Name, self.color5Value, c, 4) &&
                    SameVecSlot(self.vector1Enabled, self.vector1Name, self.vector1Value, c, 0) &&
                    SameVecSlot(self.vector2Enabled, self.vector2Name, self.vector2Value, c, 1) &&
                    SameVecSlot(self.vector3Enabled, self.vector3Name, self.vector3Value, c, 2))
                {
                    return true;
                }

                c.LastGraphicMat = mat;
                int f1 = self.float1Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 0, self.float1Name) : 0;
                int f2 = self.float2Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 1, self.float2Name) : 0;
                int f3 = self.float3Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 2, self.float3Name) : 0;
                int f4 = self.float4Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 3, self.float4Name) : 0;
                int f5 = self.float5Enabled ? ResolvePropId(c.FloatNames, c.FloatIds, 4, self.float5Name) : 0;
                int c1 = self.color1Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 0, self.color1Name) : 0;
                int c2 = self.color2Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 1, self.color2Name) : 0;
                int c3 = self.color3Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 2, self.color3Name) : 0;
                int c4 = self.color4Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 3, self.color4Name) : 0;
                int c5 = self.color5Enabled ? ResolvePropId(c.ColorNames, c.ColorIds, 4, self.color5Name) : 0;
                int v1 = self.vector1Enabled ? ResolvePropId(c.VecNames, c.VecIds, 0, self.vector1Name) : 0;
                int v2 = self.vector2Enabled ? ResolvePropId(c.VecNames, c.VecIds, 1, self.vector2Name) : 0;
                int v3 = self.vector3Enabled ? ResolvePropId(c.VecNames, c.VecIds, 2, self.vector3Name) : 0;

                if (f1 != 0) mat.SetFloat(f1, self.float1Value);
                if (f2 != 0) mat.SetFloat(f2, self.float2Value);
                if (f3 != 0) mat.SetFloat(f3, self.float3Value);
                if (f4 != 0) mat.SetFloat(f4, self.float4Value);
                if (f5 != 0) mat.SetFloat(f5, self.float5Value);
                if (c1 != 0) mat.SetColor(c1, self.color1Value);
                if (c2 != 0) mat.SetColor(c2, self.color2Value);
                if (c3 != 0) mat.SetColor(c3, self.color3Value);
                if (c4 != 0) mat.SetColor(c4, self.color4Value);
                if (c5 != 0) mat.SetColor(c5, self.color5Value);
                if (v1 != 0) mat.SetVector(v1, self.vector1Value);
                if (v2 != 0) mat.SetVector(v2, self.vector2Value);
                if (v3 != 0) mat.SetVector(v3, self.vector3Value);
            }

            c.HasApplied = true;
            c.LastIsGraphic = isGraphic;
            c.LastMask = mask;
            c.FloatVals[0] = self.float1Value;
            c.FloatVals[1] = self.float2Value;
            c.FloatVals[2] = self.float3Value;
            c.FloatVals[3] = self.float4Value;
            c.FloatVals[4] = self.float5Value;
            c.ColorVals[0] = self.color1Value;
            c.ColorVals[1] = self.color2Value;
            c.ColorVals[2] = self.color3Value;
            c.ColorVals[3] = self.color4Value;
            c.ColorVals[4] = self.color5Value;
            c.VecVals[0] = self.vector1Value;
            c.VecVals[1] = self.vector2Value;
            c.VecVals[2] = self.vector3Value;
            return true;
        }
    }
}
